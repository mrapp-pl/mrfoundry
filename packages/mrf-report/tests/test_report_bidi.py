"""Unicode bidi controls in stored text must not reorder the report text after the field.

An unterminated override, embedding or isolate in a stored string (project name, analysis
name, unit, warning, step output, ...) would keep acting on the report text that follows it
in the same block, in the browser and in the PDF. The report keeps the stored text and closes
every scope the text leaves open, right after the field.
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
    assert f"gen{control}{closer}.spacing_m" in report  # grid provenance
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
