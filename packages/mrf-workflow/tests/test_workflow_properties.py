"""Property-based tests for the workflow (hypothesis).

Two contracts are checked on generated inputs:

* ``_safe_file_name`` turns any text into a name that the project's archive name check
  accepts under ``input/``, where :func:`create_project_from_import` stores the model.
  The generated names are short, like the file names a file system holds; a name longer
  than the archive limit of 65 535 bytes is not shortened, and the check rejects it.
* ``merge_stored_analyses`` keeps every analysis of the file on disk, adds every held one
  with a provenance step that names its (possibly renamed) results file, gives the same
  project when the same held project is merged into its result again, and keeps analyses
  and provenance steps ordered by time.

The merge inputs are two in-memory copies of one real project (imported and analyzed once
per module) that diverge: each adds its own synthetic analyses, named with
:func:`next_results_file` like a real analysis, so results file names collide as they do
when the desktop app and ``mrf analyze`` work on the same file.
"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from mrfoundry.geometry import t0
from mrfoundry.geometry.model_readers import ReaderRegistry, StlReader
from mrfoundry.project import LoadedProject, load_project
from mrfoundry.project.paths import (
    INPUT_DIR,
    MAX_PATH_COMPONENT_BYTES,
    validate_data_file_name,
)
from mrfoundry.workflow import (
    ANALYSIS_STEP_NAME,
    create_project_from_import,
    import_casting_model,
    merge_stored_analyses,
    run_distance_analysis,
)
from mrfoundry.workflow.distance_analysis import next_results_file
from mrfoundry.workflow.model_import import _safe_file_name

_SETTINGS = settings(
    max_examples=200,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
    database=None,
)

STL_ONLY = ReaderRegistry([StlReader()])
NOW = datetime(2026, 12, 5, 9, 0, tzinfo=UTC)
MM_PER_M = 1000.0
COARSE_SPACING_M = 0.004
SPACING_STEP_M = 0.001

# --- _safe_file_name -----------------------------------------------------------------------

_RESERVED_STEMS = ["CON", "prn", "Aux", "nul", "COM1", "lpt9", "COM¹", "LPT³"]
_TRICKY_PARTS = [".", "..", "/", "\\", ":", " ", "\x00", "\x1f", "<", ">", "|", "?", "*", '"']
_tricky_names = st.lists(
    st.one_of(
        st.sampled_from(_RESERVED_STEMS),
        st.sampled_from(_TRICKY_PARTS),
        st.sampled_from([".stl", ".STEP", ".tar.gz", ".", ". "]),
        st.text(max_size=4),
    ),
    max_size=6,
).map("".join)


@_SETTINGS
@given(name=st.one_of(st.text(), _tricky_names))
def test_a_safe_file_name_passes_the_archive_name_check(name: str) -> None:
    safe = _safe_file_name(name)

    validate_data_file_name(INPUT_DIR + safe)
    assert "/" not in safe


@pytest.mark.parametrize(
    "name",
    ["", ".", "..", "...", "CON", "con.stl", "aux.tar.gz", "COM¹.stl", "a/b.stl", "a. ", "\x00"],
)
def test_known_tricky_names_pass_the_archive_name_check(name: str) -> None:
    validate_data_file_name(INPUT_DIR + _safe_file_name(name))


@pytest.mark.parametrize(
    ("name", "suffix"),
    [
        ("a" * 251 + ".stl", ".stl"),
        ("a" * 300 + ".stl", ".stl"),
        ("CON." + "a" * 247 + ".stl", ".stl"),
        ("é" * 200 + ".step", ".step"),
        ("a." + "b" * 300, None),
        ("_." + "a" * 300, None),
        ("_." + "a" * 250, "." + "a" * 250),
    ],
)
def test_a_long_name_is_shortened_to_one_path_component(name: str, suffix: str | None) -> None:
    safe = _safe_file_name(name)

    validate_data_file_name(INPUT_DIR + safe)
    assert len(safe.encode("utf-8")) <= MAX_PATH_COMPONENT_BYTES
    if suffix is not None:
        assert safe.endswith(suffix)


@_SETTINGS
@given(
    stem=st.text(alphabet="._/\\:<>|?*\x00 ", max_size=8),
    # Safe characters, so the sanitized suffix keeps its length (a run of unsafe ones
    # collapses to one underscore).
    suffix=st.text(alphabet="abcXYZ0189_-", min_size=240, max_size=400),
)
def test_a_name_with_no_usable_stem_and_a_long_suffix_fits_one_path_component(
    stem: str, suffix: str
) -> None:
    safe = _safe_file_name(stem + "." + suffix)

    validate_data_file_name(INPUT_DIR + safe)
    assert len(safe.encode("utf-8")) <= MAX_PATH_COMPONENT_BYTES


@_SETTINGS
@given(
    stem=st.text(alphabet="abcdefXYZ0189_-", min_size=1, max_size=12).filter(str.isalnum),
    suffix=st.sampled_from([".stl", ".STL", ".step", ".STEP", ".stp", ".Stp"]),
)
def test_a_safe_name_keeps_the_suffix_that_selects_the_reader(stem: str, suffix: str) -> None:
    assert _safe_file_name(stem + suffix) == stem + suffix


# --- merge_stored_analyses -----------------------------------------------------------------


@pytest.fixture(scope="module")
def analyzed_project(tmp_path_factory: pytest.TempPathFactory) -> LoadedProject:
    """A real project of a small plate with one real distance analysis."""
    directory = tmp_path_factory.mktemp("merge_properties")
    stl = directory / "plate.stl"
    mesh = t0.plate(0.01, 0.06, 0.04).mesh.to_trimesh()
    mesh.vertices = mesh.vertices * MM_PER_M
    mesh.export(stl, file_type="stl")
    project = directory / "plate.mrcast"
    create_project_from_import(
        import_casting_model(stl, "mm", registry=STL_ONLY, now=NOW), project, now=NOW
    )
    run_distance_analysis(Path(project), COARSE_SPACING_M, registry=STL_ONLY, now=NOW)
    return load_project(project)


@dataclass(frozen=True)
class _Synthetic:
    """A synthetic analysis: when it ran (minutes after NOW) and which inputs and results."""

    minutes: int
    content: int


def _add(loaded: LoadedProject, template: LoadedProject, analysis: _Synthetic) -> LoadedProject:
    """``loaded`` with one more analysis, stored the way a real analysis stores it."""
    record = template.project.analyses[0]
    (step,) = [s for s in template.provenance.steps if s.name == ANALYSIS_STEP_NAME]
    created_at = NOW + timedelta(minutes=analysis.minutes)
    name = next_results_file(loaded.files)
    # The results of a real analysis are a function of its inputs, which the record holds:
    # the spacing stands for them, so two records that are equal hold equal bytes.
    spacing_m = COARSE_SPACING_M + analysis.content * SPACING_STEP_M
    new_record = record.model_copy(
        update={
            "created_at": created_at,
            "results_file": name,
            "spacing_m": (spacing_m, spacing_m, spacing_m),
        }
    )
    new_step = step.model_copy(update={"timestamp": created_at, "outputs": [name]})
    return LoadedProject(
        project=loaded.project.model_copy(
            update={
                "analyses": [*loaded.project.analyses, new_record],
                "modified_at": max(loaded.project.modified_at, created_at),
            }
        ),
        provenance=loaded.provenance.model_copy(
            update={"steps": [*loaded.provenance.steps, new_step]}
        ),
        files={**loaded.files, name: b"synthetic results %d" % analysis.content},
    )


def _add_all(
    loaded: LoadedProject, template: LoadedProject, analyses: list[_Synthetic]
) -> LoadedProject:
    for analysis in analyses:
        loaded = _add(loaded, template, analysis)
    return loaded


# Few distinct times and contents, so equal records and equal bytes under other names occur.
_analyses = st.lists(
    st.builds(_Synthetic, minutes=st.integers(0, 6), content=st.integers(0, 3)), max_size=4
)


@dataclass(frozen=True)
class _Pair:
    on_disk: LoadedProject
    held: LoadedProject


@st.composite
def _pairs(draw: st.DrawFn, template: LoadedProject) -> _Pair:
    """Two copies of one project with a shared history and then analyses of their own."""
    shared = _add_all(template, template, draw(_analyses))
    return _Pair(
        on_disk=_add_all(shared, template, draw(_analyses)),
        held=_add_all(shared, template, draw(_analyses)),
    )


def _assert_same(first: LoadedProject, second: LoadedProject) -> None:
    assert first.project == second.project
    assert dict(first.files) == dict(second.files)
    assert first.provenance == second.provenance


@_SETTINGS
@given(data=st.data())
def test_every_analysis_on_disk_is_kept_with_its_results(
    analyzed_project: LoadedProject, data: st.DataObject
) -> None:
    pair = data.draw(_pairs(analyzed_project))

    merged = merge_stored_analyses(pair.on_disk, pair.held)

    for record in pair.on_disk.project.analyses:
        assert record in merged.project.analyses
        assert record.results_file is not None
        assert merged.files[record.results_file] == pair.on_disk.files[record.results_file]
    for step in pair.on_disk.provenance.steps:
        assert step in merged.provenance.steps
    assert merged.project.modified_at == max(
        pair.on_disk.project.modified_at, pair.held.project.modified_at
    )


@_SETTINGS
@given(data=st.data())
def test_every_held_analysis_is_in_the_result_with_its_results(
    analyzed_project: LoadedProject, data: st.DataObject
) -> None:
    pair = data.draw(_pairs(analyzed_project))

    merged = merge_stored_analyses(pair.on_disk, pair.held)

    for record in pair.held.project.analyses:
        assert record.results_file is not None
        content = pair.held.files[record.results_file]
        assert any(
            stored.model_copy(update={"results_file": record.results_file}) == record
            and stored.results_file is not None
            and merged.files[stored.results_file] == content
            for stored in merged.project.analyses
        )


@_SETTINGS
@given(data=st.data())
def test_merging_the_held_project_again_gives_an_equal_project(
    analyzed_project: LoadedProject, data: st.DataObject
) -> None:
    pair = data.draw(_pairs(analyzed_project))
    merged = merge_stored_analyses(pair.on_disk, pair.held)

    _assert_same(merge_stored_analyses(merged, pair.held), merged)


@_SETTINGS
@given(data=st.data())
def test_analyses_and_steps_stay_ordered_by_time(
    analyzed_project: LoadedProject, data: st.DataObject
) -> None:
    pair = data.draw(_pairs(analyzed_project))

    merged = merge_stored_analyses(pair.on_disk, pair.held)

    times = [record.created_at for record in merged.project.analyses]
    assert times == sorted(times)
    step_times = [step.timestamp for step in merged.provenance.steps]
    assert step_times == sorted(step_times)


@_SETTINGS
@given(data=st.data())
def test_every_analysis_has_a_step_that_names_its_results_file(
    analyzed_project: LoadedProject, data: st.DataObject
) -> None:
    pair = data.draw(_pairs(analyzed_project))

    merged = merge_stored_analyses(pair.on_disk, pair.held)

    for record in merged.project.analyses:
        assert record.results_file in merged.files
        assert any(
            step.name == ANALYSIS_STEP_NAME
            and step.timestamp == record.created_at
            and record.results_file in step.outputs
            for step in merged.provenance.steps
        )
    for step in merged.provenance.steps:
        for output in step.outputs:
            assert output in merged.files
