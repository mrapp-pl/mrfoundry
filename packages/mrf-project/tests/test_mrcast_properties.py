"""Property-based tests for ``.mrcast`` archives (hypothesis).

Two contracts are checked:

* ``load_project`` on damaged archives (flipped bytes, truncation, extra or duplicate
  members, bad JSON in the records) raises only the documented :class:`ProjectFileError`
  subclasses, never another exception type, and never writes files.
* save -> load -> save is byte-identical for generated valid projects.
"""

import contextlib
import json
import os
import tempfile
import warnings
import zipfile
from datetime import UTC, datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from typing import Any

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from pydantic import ValidationError

from mrfoundry.project import (
    AnalysisInputRef,
    AnalysisRecord,
    AnalysisWarning,
    CastingModelRef,
    CorruptedProjectError,
    ModulusRecord,
    Project,
    ProjectFileError,
    Provenance,
    ProvenanceStep,
    load_project,
    save_project,
)

# Hypothesis's per-example deadline is off: a single example can take seconds on a slow CI
# runner (4.5 s seen on windows-latest, #1701), which is not a property of the input. A real
# hang is still stopped by the timeout of the CI job.
_SETTINGS = settings(
    max_examples=60,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
    database=None,
)

_CREATED_AT = datetime(2027, 1, 15, 9, 30, tzinfo=UTC)
_BASE_FILES = {
    "input/part.stl": b"solid cube\nendsolid cube\n" * 4,
    "cad/riser_1.step": b"ISO-10303-21;\nEND-ISO-10303-21;\n" * 4,
    "results/field.npy": bytes(range(256)),
}

# --- strategies for valid projects ---------------------------------------------------------

_text = st.text(min_size=1, max_size=20)
_finite = st.floats(allow_nan=False, allow_infinity=False, min_value=-1e12, max_value=1e12)
_positive = st.floats(min_value=1e-9, max_value=1e9, allow_nan=False, allow_infinity=False)
_non_negative = st.floats(min_value=0.0, max_value=1e9, allow_nan=False, allow_infinity=False)
# A component that ends in a dot is not a valid name: Windows strips the dot (#623).
_file_part = st.text(alphabet="abcdefghij0123456789_-.", min_size=1, max_size=8).filter(
    lambda s: not s.endswith(".")
)
_utc_times = st.datetimes(
    min_value=datetime(2000, 1, 1), max_value=datetime(2100, 1, 1), timezones=st.just(UTC)
)
_minute_tz_times = st.datetimes(
    min_value=datetime(2000, 1, 1),
    max_value=datetime(2100, 1, 1),
    timezones=st.integers(-12 * 60, 14 * 60).map(lambda m: timezone(timedelta(minutes=m))),
)
# Whole-second offsets, about half of them not a whole number of minutes: the models must
# reject those (JSON drops the seconds of an offset) and round-trip the rest exactly.
_any_tz_times = st.datetimes(
    min_value=datetime(2000, 1, 1),
    max_value=datetime(2100, 1, 1),
    timezones=(
        st.integers(-12 * 60, 14 * 60).map(lambda m: m * 60) | st.integers(-12 * 3600, 14 * 3600)
    ).map(lambda s: timezone(timedelta(seconds=s))),
)


def _data_path(directory: str) -> st.SearchStrategy[str]:
    return st.lists(_file_part, min_size=1, max_size=3).map(lambda p: directory + "/".join(p))


@st.composite
def _file_sets(draw: st.DrawFn) -> dict[str, bytes]:
    names: list[str] = []
    for directory in ("input/", "cad/", "results/"):
        names += draw(st.lists(_data_path(directory), max_size=2, unique=True))
    # A name must not be both a file and a directory prefix of another name.
    names = [n for n in names if not any(o.startswith(n + "/") for o in names)]
    return {n: draw(st.binary(max_size=200)) for n in names}


@st.composite
def _warning(draw: st.DrawFn) -> AnalysisWarning:
    valid_min, valid_max = draw(st.none() | _finite), draw(st.none() | _finite)
    if valid_min is not None and valid_max is not None and valid_min > valid_max:
        # A range with both ends set is ordered (AnalysisWarning rejects swapped ends).
        valid_min, valid_max = valid_max, valid_min
    return AnalysisWarning(
        code=draw(_text),
        message=draw(_text),
        quantity=draw(st.none() | _text),
        value=draw(st.none() | _finite),
        valid_min=valid_min,
        valid_max=valid_max,
        unit=draw(st.none() | _text),
    )


@st.composite
def _analysis(draw: st.DrawFn, files: dict[str, bytes]) -> AnalysisRecord:
    inputs = [n for n in files if n.startswith("input/")]
    results = [n for n in files if n.startswith("results/")]
    path = draw(st.sampled_from(inputs)) if inputs else "input/model.stl"
    modulus = draw(
        st.none()
        | st.builds(
            ModulusRecord,
            method=_text,
            version=_text,
            modulus_m=st.none() | _positive,
            volume_m3=_non_negative,
            cooling_area_m2=_non_negative,
            contact_area_m2=_non_negative,
            unattributed_area_m2=_non_negative,
            reference_volume_m3=st.none() | _positive,
        )
    )
    return AnalysisRecord(
        name=draw(_text),
        version=draw(_text),
        created_at=draw(_utc_times),
        input_model=AnalysisInputRef(
            path=path,
            sha256=draw(st.text(alphabet="0123456789abcdef", min_size=64, max_size=64)),
            source_unit=draw(_text),
            scale_to_m=draw(_positive),
        ),
        grid=draw(st.dictionaries(_text, st.integers() | _text | st.booleans(), max_size=3)),
        spacing_m=(draw(_positive), draw(_positive), draw(_positive)),
        max_distance_m=draw(_non_negative),
        thinnest_wall_m=draw(st.none() | _positive),
        thinnest_wall_source=draw(st.sampled_from([None, "given", "estimated"])),
        thinnest_wall_uncertainty_m=draw(st.none() | _non_negative),
        voxels_across_thinnest_wall=draw(st.none() | _positive),
        min_voxels_across_wall=draw(_positive),
        timings_s=draw(st.dictionaries(_text, _non_negative, max_size=3)),
        warnings=draw(
            st.lists(
                _warning(),
                max_size=2,
            )
        ),
        results_file=draw(st.sampled_from([None, *results])),
        modulus=modulus,
    )


@st.composite
def _valid_projects(draw: st.DrawFn) -> tuple[Project, Provenance, dict[str, bytes]]:
    files = draw(_file_sets())
    inputs = [n for n in files if n.startswith("input/")]
    casting_model = None
    use_model = draw(st.booleans())
    if inputs and use_model:
        casting_model = CastingModelRef(
            path=draw(st.sampled_from(inputs)),
            original_units=draw(_text),
            scale_to_m=draw(_positive),
        )
    # modified_at is never earlier than created_at (#827).
    created_at, modified_at = sorted((draw(_minute_tz_times), draw(_minute_tz_times)))
    project = Project(
        name=draw(_text),
        casting_model=casting_model,
        alloy_id=draw(st.none() | _text),
        created_at=created_at,
        modified_at=modified_at,
        analyses=draw(st.lists(_analysis(files), max_size=2)),
    )
    provenance = Provenance(
        tool_versions=draw(st.dictionaries(_text, _text, max_size=3)),
        constants_hash=draw(st.none() | _text),
        steps=draw(
            st.lists(
                st.builds(
                    ProvenanceStep,
                    name=_text,
                    timestamp=_minute_tz_times,
                    parameters=st.dictionaries(
                        _text,
                        st.none() | st.booleans() | st.integers() | _finite | _text,
                        max_size=3,
                    ),
                    outputs=st.lists(
                        st.sampled_from(("input/", "cad/", "results/")).flatmap(_data_path),
                        max_size=3,
                    ),
                ),
                max_size=3,
            )
        ),
    )
    return project, provenance, files


# --- helpers for damaged archives ----------------------------------------------------------


def _base_project_json() -> dict[str, Any]:
    return {
        "schema_version": 2,
        "name": "Raw project",
        "units": "SI",
        "casting_model": {"path": "input/part.stl", "original_units": "mm", "scale_to_m": 0.001},
        "alloy_id": None,
        "created_at": _CREATED_AT.isoformat(),
        "modified_at": _CREATED_AT.isoformat(),
        "analyses": [],
    }


def _zip_bytes(entries: list[tuple[str, bytes]]) -> bytes:
    """A raw ZIP with exactly ``entries`` (duplicates allowed), bypassing all checks."""
    buffer = BytesIO()
    with warnings.catch_warnings(), zipfile.ZipFile(buffer, "w") as archive:
        warnings.simplefilter("ignore", UserWarning)  # duplicate names are the point
        for name, content in entries:
            info = zipfile.ZipInfo(name)
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, content)
    return buffer.getvalue()


def _valid_entries() -> list[tuple[str, bytes]]:
    project_json = json.dumps(_base_project_json()).encode()
    return [("project.json", project_json), ("provenance.json", b"{}"), *_BASE_FILES.items()]


_VALID_ARCHIVE = _zip_bytes(_valid_entries())

_member_names = st.one_of(
    st.sampled_from(
        [
            "project.json",
            "provenance.json",
            "input/part.stl",
            "cad/x",
            "results/y",
            "",
            "/abs",
            "../up",
            "a/../b",
            "C:/x",
            "dir/",
            "input/",
            "x\\y",
            "nul\x00",
            "other.txt",
            "input//a",
        ]
    ),
    st.text(max_size=12),
)
_json_values = st.recursive(
    st.none() | st.booleans() | st.integers() | st.floats() | st.text(max_size=8),
    lambda inner: (
        st.lists(inner, max_size=3) | st.dictionaries(st.text(max_size=8), inner, max_size=3)
    ),
    max_leaves=8,
)


def _assert_only_documented_errors(data: bytes, **kwargs: Any) -> None:
    """Load ``data``; any outcome but success or a ``ProjectFileError`` fails the test."""
    with tempfile.TemporaryDirectory() as tmp:
        directory = Path(tmp)
        path = directory / "p.mrcast"
        path.write_bytes(data)
        with contextlib.suppress(ProjectFileError):
            load_project(path, **kwargs)
        assert os.listdir(directory) == ["p.mrcast"], "load_project must not write files"
        assert path.read_bytes() == data


# --- load_project on damaged archives ------------------------------------------------------


@_SETTINGS
@given(
    flips=st.lists(
        st.tuples(st.integers(0, len(_VALID_ARCHIVE) - 1), st.integers(1, 255)),
        min_size=1,
        max_size=8,
    )
)
def test_byte_flips_raise_only_project_errors(flips: list[tuple[int, int]]) -> None:
    data = bytearray(_VALID_ARCHIVE)
    for index, mask in flips:
        data[index] ^= mask
    _assert_only_documented_errors(bytes(data))


@_SETTINGS
@given(keep=st.integers(0, len(_VALID_ARCHIVE) - 1))
def test_truncation_raises_only_project_errors(keep: int) -> None:
    _assert_only_documented_errors(_VALID_ARCHIVE[:keep])


@_SETTINGS
@given(data=st.binary(max_size=300))
def test_random_bytes_raise_only_project_errors(data: bytes) -> None:
    _assert_only_documented_errors(data)


@_SETTINGS
@given(
    extra=st.lists(st.tuples(_member_names, st.binary(max_size=40)), min_size=1, max_size=4),
    drop=st.sets(st.sampled_from(["project.json", "provenance.json", "input/part.stl"])),
    duplicate=st.booleans(),
)
def test_extra_duplicate_and_missing_members(
    extra: list[tuple[str, bytes]], drop: set[str], duplicate: bool
) -> None:
    entries = [(n, c) for n, c in _valid_entries() if n not in drop]
    if duplicate and entries:
        entries.append(entries[0])
    entries += extra
    try:
        data = _zip_bytes(entries)
    except (ValueError, OSError):  # the stdlib refuses to write this name; not an archive
        return
    _assert_only_documented_errors(data)


@_SETTINGS
@given(raw=st.binary(max_size=120), record=st.sampled_from(["project.json", "provenance.json"]))
def test_bad_json_bytes_in_a_record(raw: bytes, record: str) -> None:
    entries = dict(_valid_entries())
    entries[record] = raw
    _assert_only_documented_errors(_zip_bytes(list(entries.items())))


@_SETTINGS
@given(
    field=st.sampled_from(list(_base_project_json())),
    value=_json_values,
    record=st.sampled_from(["project.json", "provenance.json"]),
)
def test_valid_json_with_wrong_content(field: str, value: Any, record: str) -> None:
    document = _base_project_json() if record == "project.json" else {}
    document[field] = value
    entries = dict(_valid_entries())
    entries[record] = json.dumps(document).encode()
    _assert_only_documented_errors(_zip_bytes(list(entries.items())))


@_SETTINGS
@given(limit=st.integers(1, 2 * len(_VALID_ARCHIVE)))
def test_small_size_limit_raises_only_project_errors(limit: int) -> None:
    _assert_only_documented_errors(_VALID_ARCHIVE, max_uncompressed_bytes=limit)


# --- save -> load -> save ------------------------------------------------------------------


@_SETTINGS
@given(case=_valid_projects())
def test_save_load_save_is_byte_identical(
    case: tuple[Project, Provenance, dict[str, bytes]],
) -> None:
    project, provenance, files = case
    with tempfile.TemporaryDirectory() as tmp:
        first = Path(tmp) / "first.mrcast"
        second = Path(tmp) / "second.mrcast"
        save_project(project, first, files, provenance=provenance)
        loaded = load_project(first)
        assert loaded.project == project
        assert loaded.provenance == provenance
        assert dict(loaded.files) == files
        save_project(loaded.project, second, loaded.files, provenance=loaded.provenance)
        assert first.read_bytes() == second.read_bytes()


@_SETTINGS
@given(stamp=_any_tz_times)
def test_timestamps_are_rejected_or_round_trip_exactly(stamp: datetime) -> None:
    offset = stamp.utcoffset()
    assert offset is not None
    whole_minutes = offset % timedelta(minutes=1) == timedelta(0)
    try:
        project = Project(name="p", created_at=stamp, modified_at=stamp)
    except ValidationError:
        assert not whole_minutes
    else:
        assert whole_minutes
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "p.mrcast"
            save_project(project, path, {})
            loaded = load_project(path).project
        assert loaded.created_at == stamp
        assert loaded.created_at.utcoffset() == timedelta(0)  # stored in UTC (#827)
    try:
        step = ProvenanceStep(name="s", timestamp=stamp)
    except ValidationError:
        assert not whole_minutes
    else:
        assert whole_minutes
        assert ProvenanceStep.model_validate_json(step.model_dump_json()) == step


# --- regressions found by the properties above ---------------------------------------------


def _flipped(index: int, mask: int) -> bytes:
    data = bytearray(_VALID_ARCHIVE)
    data[index] ^= mask
    return bytes(data)


def test_regression_unknown_zip_version_is_a_corrupted_project_error() -> None:
    # Found by hypothesis: flipping one bit of "version needed to extract" (zip file
    # version 8.4) made ZipFile raise NotImplementedError instead of a project error.
    central = _VALID_ARCHIVE.find(b"PK\x01\x02")
    data = bytearray(_VALID_ARCHIVE)
    data[central + 6] = 84
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "p.mrcast"
        path.write_bytes(bytes(data))
        with pytest.raises(CorruptedProjectError, match="damaged ZIP archive"):
            load_project(path)


def test_regression_flipped_header_offset_is_a_corrupted_project_error() -> None:
    # Found by hypothesis: flipped byte 1033 of the archive made the stdlib seek to an
    # invalid position and raise OSError(EINVAL) from load_project. The match leaves out
    # the error text in parentheses, which comes from the OS and may differ by platform.
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "p.mrcast"
        path.write_bytes(_flipped(1033, 2))
        with pytest.raises(
            CorruptedProjectError,
            match=r"is damaged: cannot read archive entry 'project\.json' \(",
        ):
            load_project(path)
