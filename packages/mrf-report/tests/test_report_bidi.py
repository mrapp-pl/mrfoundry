"""Unicode bidi controls in stored text must not reorder the report text after the field.

An unterminated override, embedding or isolate in a stored string (project name, analysis
name, unit, warning, step output, ...) would keep acting on the report text that follows it
in the same block, in the browser and in the PDF. The report keeps the stored text and closes
every scope the text leaves open, right after the field. A PDF or PDI that closes no scope
the stored text opened itself is dropped, so it cannot close a scope the report opened.
"""

import hashlib
import html
import re
from datetime import UTC, datetime
from pathlib import Path

import pytest

from mrfoundry.project import (
    AnalysisInputRef,
    AnalysisRecord,
    AnalysisWarning,
    CastingModelRef,
    Project,
    Provenance,
    ProvenanceStep,
    load_project,
    save_project,
)
from mrfoundry.report import render_html
from mrfoundry.report.html import _isolated, escape_bidi_closed

NOW = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
MODEL_BYTES = b"solid fake\nendsolid fake\n"

RLO = "\u202e"  # RIGHT-TO-LEFT OVERRIDE
RLE = "\u202b"  # RIGHT-TO-LEFT EMBEDDING
RLI = "\u2067"  # RIGHT-TO-LEFT ISOLATE
PDF = "\u202c"  # POP DIRECTIONAL FORMATTING
PDI = "\u2069"  # POP DIRECTIONAL ISOLATE

_OPENERS = {"\u202a": PDF, "\u202b": PDF, "\u202d": PDF, "\u202e": PDF}
_OPENERS |= {"\u2066": PDI, "\u2067": PDI, "\u2068": PDI}


def _open_scopes(text: str) -> list[str]:
    """The closers still missing at the end of ``text`` (UAX #9 matching, no depth limit)."""
    stack: list[str] = []
    for char in text:
        if char in _OPENERS:
            stack.append(_OPENERS[char])
        elif char == PDF and stack and stack[-1] == PDF:
            stack.pop()
        elif char == PDI and PDI in stack:
            while stack.pop() != PDI:
                pass
    return stack


def _report(tmp_path: Path, control: str, *, for_print: bool) -> str:
    record = AnalysisRecord(
        name=f"distance{control}",
        version="2",
        created_at=NOW,
        input_model=AnalysisInputRef(
            path="input/part.stl",
            sha256=hashlib.sha256(MODEL_BYTES).hexdigest(),
            source_unit=f"mm{control}",
            scale_to_m=0.001,
        ),
        grid={"shape": [30, 20, 10], f"gen{control}": {"spacing_m": 0.004}},
        spacing_m=(0.004, 0.004, 0.004),
        max_distance_m=0.02,
        thinnest_wall_m=0.04,
        thinnest_wall_source="estimated",
        voxels_across_thinnest_wall=10.0,
        min_voxels_across_wall=4.0,
        timings_s={"distance_field": 0.5},
        warnings=[
            AnalysisWarning(
                code="resolution",
                message=f"too coarse{control}",
                quantity=f"voxels_across_wall{control}",
                value=2.5,
                valid_min=4.0,
                unit="1",
            )
        ],
    )
    project = Project(
        name=f"Bracket{control}",
        casting_model=CastingModelRef(path="input/part.stl", original_units="mm", scale_to_m=0.001),
        created_at=NOW,
        modified_at=NOW,
        analyses=[record],
    )
    provenance = Provenance(
        steps=[
            ProvenanceStep(
                name="import",
                timestamp=NOW,
                parameters={"unit": "mm"},
                outputs=[f"input/part.stl{control}", "input/other.stl"],
            )
        ],
    )
    path = tmp_path / "p.mrcast"
    files = {"input/part.stl": MODEL_BYTES, f"input/x{control}.bin": b"1"}
    save_project(project, path, files, provenance=provenance)
    return render_html(load_project(path), project_sha256="0" * 64, for_print=for_print)


@pytest.mark.parametrize("for_print", [False, True])
@pytest.mark.parametrize("control", [RLO, RLI], ids=["RLO", "RLI"])
def test_stored_bidi_controls_are_closed_after_their_field(
    tmp_path: Path, control: str, for_print: bool
) -> None:
    report = _report(tmp_path, control, for_print=for_print)
    closer = _OPENERS[control]
    # The stored text is kept, and its scope ends right after the field.
    assert f"<title>Bracket{control}{closer} - mrFOUNDRY report</title>" in report
    assert f"distance{control}{closer} v2</td>" in report  # the "Analysis" row
    assert f"mm{control}{closer} (scale to meters" in report  # the "Input length unit" row
    assert f"distance{control}{closer} v2, thinnest wall estimated" in report  # sources
    assert f"quantity voxels_across_wall{control}{closer}; value 2.5" in report
    assert f"input/part.stl{control}{closer}, input/other.stl" in report
    assert f"too coarse{control}{closer}" in report
    assert f"File input/x{control}.bin{closer} SHA-256" in report  # hashes table
    # A grid key shows the control as an escape in quotes (#1260): nothing to close.
    assert f"&quot;gen\\u{ord(control):04x}&quot;.spacing_m" in report
    # No text between two tags leaves a scope open, so nothing after a field is reordered.
    for text in re.split(r"<[^>]*>", report):
        assert _open_scopes(html.unescape(text)) == [], repr(text)


@pytest.mark.parametrize("for_print", [False, True])
def test_nested_scopes_are_closed_innermost_first(tmp_path: Path, for_print: bool) -> None:
    # An isolate with an override inside it, then an embedding closed by the text itself.
    control = f"{RLI}a{RLO}b{RLE}c{PDF}"
    report = _report(tmp_path, control, for_print=for_print)
    assert f"distance{control}{PDF}{PDI} v2</td>" in report


@pytest.mark.parametrize("for_print", [False, True])
def test_balanced_bidi_text_is_left_unchanged(tmp_path: Path, for_print: bool) -> None:
    control = f"{RLI}x{PDI}{RLO}y{PDF}"
    report = _report(tmp_path, control, for_print=for_print)
    assert f"distance{control} v2</td>" in report


FSI = "\u2068"  # FIRST STRONG ISOLATE


def _report_with_names(
    tmp_path: Path,
    stages: list[str],
    parameters: list[str],
    *,
    for_print: bool,
    values: tuple[str | int | float | None, ...] = (5, 7, "x"),
) -> str:
    """A report whose stages take 1.5, 2.25, 3.0 s and whose parameters hold ``values``."""
    record = AnalysisRecord(
        name="distance",
        version="2",
        created_at=NOW,
        input_model=AnalysisInputRef(
            path="input/part.stl",
            sha256=hashlib.sha256(MODEL_BYTES).hexdigest(),
            source_unit="mm",
            scale_to_m=0.001,
        ),
        grid={"shape": [30, 20, 10]},
        spacing_m=(0.004, 0.004, 0.004),
        max_distance_m=0.02,
        thinnest_wall_m=0.04,
        thinnest_wall_source="estimated",
        voxels_across_thinnest_wall=10.0,
        min_voxels_across_wall=4.0,
        timings_s=dict(zip(stages, [1.5, 2.25, 3.0], strict=True)),
    )
    project = Project(
        name="Bracket",
        casting_model=CastingModelRef(path="input/part.stl", original_units="mm", scale_to_m=0.001),
        created_at=NOW,
        modified_at=NOW,
        analyses=[record],
    )
    provenance = Provenance(
        steps=[
            ProvenanceStep(
                name="import",
                timestamp=NOW,
                parameters=dict(zip(parameters, values, strict=True)),
                outputs=[],
            )
        ],
    )
    path = tmp_path / "p.mrcast"
    save_project(project, path, {"input/part.stl": MODEL_BYTES}, provenance=provenance)
    return render_html(load_project(path), project_sha256="0" * 64, for_print=for_print)


def _shown_names(report: str) -> tuple[list[str], list[str]]:
    """The stage names of the Timings row and the parameter names of the import step."""
    timings = re.search(r"Timings</th><td>(.*?)</td>", report)
    step = re.search(r"<td>import</td><td>[^<]*</td><td>(.*?)</td>", report)
    assert timings is not None
    assert step is not None
    stages = [part.split(" ", 1)[0] for part in timings.group(1).split(", ")]
    parameters = [part.split("=", 1)[0] for part in step.group(1).split(", ")]
    return stages, parameters


@pytest.mark.parametrize("for_print", [False, True])
def test_right_to_left_names_are_isolated_from_their_numbers(
    tmp_path: Path, for_print: bool
) -> None:
    # Hebrew names; left alone, each would take the number after it into its run and show
    # it before the name and away from its unit.
    stages = ["שלב", "mesh", "סוף"]
    parameters = ["עובי", "count", "שם"]
    report = _report_with_names(tmp_path, stages, parameters, for_print=for_print)
    assert _shown_names(report) == (
        [f"{FSI}{stages[0]}{PDI}", "mesh", f"{FSI}{stages[2]}{PDI}"],
        [f"{FSI}{parameters[0]}{PDI}", "count", f"{FSI}{parameters[2]}{PDI}"],
    )
    assert f"{FSI}{parameters[2]}{PDI}=&#x27;x&#x27;" in report


@pytest.mark.parametrize("for_print", [False, True])
def test_an_open_right_to_left_control_is_closed_inside_the_isolate(
    tmp_path: Path, for_print: bool
) -> None:
    # Arabic, an unterminated override and an unterminated RLI.
    stages = ["مرحلة", f"stage{RLO}", f"end{RLI}"]
    parameters = [f"a{RLE}b", "count", "x<y"]
    report = _report_with_names(tmp_path, stages, parameters, for_print=for_print)
    assert _shown_names(report) == (
        [f"{FSI}{stages[0]}{PDI}", f"{FSI}stage{RLO}{PDF}{PDI}", f"{FSI}end{RLI}{PDI}{PDI}"],
        [f"{FSI}a{RLE}b{PDF}{PDI}", "count", "x&lt;y"],
    )
    for text in re.split(r"<[^>]*>", report):
        assert _open_scopes(html.unescape(text)) == [], repr(text)


@pytest.mark.parametrize("for_print", [False, True])
def test_latin_names_are_written_as_before(tmp_path: Path, for_print: bool) -> None:
    report = _report_with_names(
        tmp_path,
        ["distance_field", "mesh", "total"],
        ["unit", "count", "size_m"],
        for_print=for_print,
    )
    assert FSI not in report
    assert _shown_names(report) == (
        ["distance_field", "mesh", "total"],
        ["unit", "count", "size_m"],
    )


@pytest.mark.parametrize("for_print", [False, True])
def test_a_right_to_left_value_is_isolated_from_the_next_parameter(
    tmp_path: Path, for_print: bool
) -> None:
    # Left alone, a right-to-left string value would take the number of the next parameter
    # into its run and show it inside the quotes of the value.
    value = "\u05e2\u05d1\u05e8\u05d9\u05ea"
    report = _report_with_names(
        tmp_path,
        ["a", "b", "c"],
        ["x", "\u05e2\u05d5\u05d1\u05d9", "z"],
        for_print=for_print,
        values=(value, 5, "plain"),
    )
    assert f"x={FSI}&#x27;{value}&#x27;{PDI}, {FSI}\u05e2\u05d5\u05d1\u05d9{PDI}=" in report
    assert "z=&#x27;plain&#x27;" in report  # a Latin value is written as before


def test_an_unmatched_pdi_in_a_name_does_not_end_the_isolate_early() -> None:
    # The stray PDI would match the FSI the report adds and leave "tail" outside it.
    assert _isolated(f"\u05d0{PDI}tail") == f"{FSI}\u05d0tail{PDI}"


@pytest.mark.parametrize(
    ("stored", "closed"),
    [
        (f"a{PDI}b", "ab"),
        (f"a{PDF}b", "ab"),
        (f"{PDI}{PDF}", ""),
        # A PDF inside an isolate cannot close the embedding outside it.
        (f"{RLE}a{RLI}b{PDF}c{PDI}d{PDF}", f"{RLE}a{RLI}bc{PDI}d{PDF}"),
        # A PDI after its isolate was closed has nothing left to close.
        (f"{RLI}a{PDI}b{PDI}", f"{RLI}a{PDI}b"),
        # A PDI closes the embeddings opened inside its isolate; a later PDF is unmatched.
        (f"{RLI}a{RLO}b{PDI}c{PDF}", f"{RLI}a{RLO}b{PDI}c"),
    ],
)
def test_unmatched_closers_are_dropped(stored: str, closed: str) -> None:
    assert escape_bidi_closed(stored) == closed


@pytest.mark.parametrize("for_print", [False, True])
@pytest.mark.parametrize("closer", [PDI, PDF], ids=["PDI", "PDF"])
def test_an_unmatched_closer_in_a_stored_name_is_dropped(
    tmp_path: Path, closer: str, for_print: bool
) -> None:
    stages = [f"\u05e9\u05dc{closer}\u05d1", "mesh", "end"]
    parameters = [f"\u05e2\u05d5{closer}\u05d1\u05d9", "count", f"x{closer}y"]
    report = _report_with_names(tmp_path, stages, parameters, for_print=for_print)
    assert _shown_names(report) == (
        [f"{FSI}\u05e9\u05dc\u05d1{PDI}", "mesh", "end"],
        [f"{FSI}\u05e2\u05d5\u05d1\u05d9{PDI}", "count", "xy"],
    )
    report_with_title = _report(tmp_path, closer, for_print=for_print)
    assert "<title>Bracket - mrFOUNDRY report</title>" in report_with_title
    assert "<td>distance v2</td>" in report_with_title
