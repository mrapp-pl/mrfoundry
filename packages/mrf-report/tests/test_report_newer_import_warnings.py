"""The box "Import warnings" after a newer analysis read the model again (issue #2754).

All values are fictitious.
"""

import hashlib
import re
from datetime import UTC, datetime, timedelta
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

IMPORTED = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
MODEL_PATH = "input/part.stl"
MODEL_BYTES = b"solid fake\nendsolid fake\n"
MODEL_SHA = hashlib.sha256(MODEL_BYTES).hexdigest()
TURNED = "fictitious: 3 of the 48 triangles were turned"


def _warning(code: str, message: str = "fictitious", quantity: str = "import") -> AnalysisWarning:
    return AnalysisWarning(code=code, message=message, quantity=quantity)


def _analysis(
    *warnings: AnalysisWarning, hours: float = 1.0, sha256: str = MODEL_SHA
) -> AnalysisRecord:
    """An analysis that ran ``hours`` after the import."""
    return AnalysisRecord(
        name="mrfoundry.analysis.distance_field",
        version="5",
        created_at=IMPORTED + timedelta(hours=hours),
        input_model=AnalysisInputRef(
            path=MODEL_PATH, sha256=sha256, source_unit="mm", scale_to_m=0.001
        ),
        grid={"shape": [3, 2, 1]},
        spacing_m=(0.004, 0.004, 0.004),
        max_distance_m=0.02,
        min_voxels_across_wall=4.0,
        warnings=list(warnings),
    )


def _report(
    tmp_path: Path,
    codes: str | None,
    *analyses: AnalysisRecord,
    old: AnalysisRecord | None = None,
    for_print: bool = False,
) -> str:
    """The report of a project whose import step recorded ``codes`` (``None``: no step).

    ``old`` is the analysis that was stored before the import turned triangles.
    """
    steps = (
        []
        if codes is None
        else [ProvenanceStep(name="import", timestamp=IMPORTED, parameters={"warnings": codes})]
    )
    project = Project(
        name="Bracket",
        casting_model=CastingModelRef(path=MODEL_PATH, original_units="mm", scale_to_m=0.001),
        created_at=IMPORTED,
        modified_at=IMPORTED,
        analyses=list(analyses),
    )
    path = tmp_path / "p.mrcast"
    save_project(project, path, {MODEL_PATH: MODEL_BYTES}, provenance=Provenance(steps=steps))
    return render_html(
        load_project(path),
        project_sha256="0" * 64,
        for_print=for_print,
        predates_triangle_repair=lambda record: record == old,
    )


def _text(html: str) -> str:
    return re.sub(r"<[^>]*>", "", html)


def _import_part(report: str) -> str:
    """The section "Model import" before the table of the stored steps."""
    section = report.split("<h2>Model import</h2>")[1]
    return section.split("<h3>Workflow steps</h3>")[0].split("<h2")[0]


def _count_row(report: str) -> str | None:
    found = re.search(r"<th[^>]*>Import warnings</th><td>(.*?)</td>", report)
    return None if found is None else _text(found[1])


@pytest.mark.parametrize("for_print", [False, True])
def test_a_repaired_model_shows_the_warning_of_the_new_analysis(
    tmp_path: Path, for_print: bool
) -> None:
    old = _analysis(_warning("inconsistent_winding"))
    new = _analysis(_warning("triangles_turned", TURNED), _warning("coarse", "x", "q"), hours=2)
    report = _report(tmp_path, "inconsistent_winding", old, new, old=old, for_print=for_print)
    part = _import_part(report)
    item = f"<li><strong>triangles_turned</strong>: {TURNED}</li>"
    assert "Import warnings (1)" in part
    assert item in part
    assert "<li><strong>inconsistent_winding" not in part
    assert "coarse" not in part  # not a warning of the import
    assert (
        "Analysis 2 (2026-01-02T05:04:05+00:00) is newer than the import and read the stored model "
        "again. The warnings above are from that analysis. The import step recorded: "
        "inconsistent_winding."
    ) in part
    assert (_count_row(report) or "").endswith("(read again by analysis 2)")
    assert (_count_row(report) or "").startswith("1 (")
    # The notice of the old analysis (#2752) stays, and only that analysis has it.
    note = "stored before the program turned triangles that face the wrong way at import"
    assert report.count(note) == 1
    assert note in report.split('id="analysis-1"')[1].split('id="analysis-2"')[0]


def test_a_warning_that_the_import_did_not_know_gets_a_box(tmp_path: Path) -> None:
    report = _report(tmp_path, "", _analysis(_warning("self_crossing", "fictitious <crossing>")))
    part = _import_part(report)
    assert "Import warnings (1)" in part
    assert "<li><strong>self_crossing</strong>: fictitious &lt;crossing&gt;</li>" in part
    assert "The import step recorded: no warning." in part
    assert _count_row(report) == "1 (read again by analysis 1)"


def test_a_warning_that_is_gone_is_not_dropped_without_a_word(tmp_path: Path) -> None:
    report = _report(tmp_path, "inconsistent_winding", _analysis())
    part = _import_part(report)
    assert 'class="warnings"' not in part
    assert (
        "Import warnings: none. Analysis 1 (2026-01-02T04:04:05+00:00) is newer than the import "
        "and read the stored model again. It found no import warning. The import step recorded: "
        "inconsistent_winding."
    ) in _text(part)
    assert _count_row(report) == "0 (read again by analysis 1)"


def test_the_newest_analysis_counts_whatever_the_order(tmp_path: Path) -> None:
    newest = _analysis(_warning("triangles_turned", TURNED), hours=3)
    older = _analysis(_warning("self_crossing"), hours=2)
    report = _report(tmp_path, "inconsistent_winding", newest, older)
    assert TURNED in _import_part(report)
    assert "self_crossing" not in _import_part(report)
    assert _count_row(report) == "1 (read again by analysis 1)"


@pytest.mark.parametrize(
    "analysis",
    [
        pytest.param(_analysis(_warning("triangles_turned"), sha256="b" * 64), id="other model"),
        pytest.param(_analysis(_warning("triangles_turned"), hours=-1), id="older"),
        pytest.param(_analysis(_warning("triangles_turned"), hours=0), id="same time"),
        pytest.param(_analysis(_warning("inconsistent_winding")), id="same warnings"),
    ],
)
def test_the_box_of_the_import_step_stays(tmp_path: Path, analysis: AnalysisRecord) -> None:
    alone = _report(tmp_path, "inconsistent_winding")
    report = _report(tmp_path, "inconsistent_winding", analysis)
    assert "Import warnings (1)" in _import_part(alone)
    assert _import_part(report) == _import_part(alone)
    assert _count_row(report) == _count_row(alone) == "1"


def test_an_analysis_of_another_model_does_not_hide_an_older_one(tmp_path: Path) -> None:
    turned = _analysis(_warning("triangles_turned", TURNED))
    other = _analysis(_warning("self_crossing"), hours=2, sha256="b" * 64)
    report = _report(tmp_path, "inconsistent_winding", turned, other)
    assert _count_row(report) == "1 (read again by analysis 1)"


def test_the_order_of_the_same_codes_does_not_matter(tmp_path: Path) -> None:
    analysis = _analysis(_warning("overlapping_shells"), _warning("not_watertight"))
    report = _report(tmp_path, "not_watertight,overlapping_shells", analysis)
    assert "read again" not in report
    assert "is newer than the import" not in report


@pytest.mark.parametrize("codes", ["", None])
def test_no_warning_at_all_adds_nothing(tmp_path: Path, codes: str | None) -> None:
    assert "Import warnings" not in _report(tmp_path, codes, _analysis())


def test_a_project_without_an_import_step_has_no_box(tmp_path: Path) -> None:
    report = _report(tmp_path, None, _analysis(_warning("self_crossing")))
    assert "Import warnings" not in report


def test_the_ignored_unit_is_kept_because_an_analysis_cannot_find_it(tmp_path: Path) -> None:
    same = _report(tmp_path, "unit_ignored", _analysis())
    assert "Import warnings (1)" in same
    assert "is newer than the import" not in same
    assert _count_row(same) == "1"

    gone = _report(tmp_path, "unit_ignored,inconsistent_winding", _analysis())
    part = _import_part(gone)
    assert "Import warnings (1)" in part
    assert "<li><strong>unit_ignored</strong>: The file declares its own length unit" in part
    assert "It found no import warning; the warning above is about the import itself." in part

    turned = _analysis(_warning("triangles_turned", TURNED))
    both = _report(tmp_path, "unit_ignored,inconsistent_winding", turned)
    part = _import_part(both)
    assert "Import warnings (2)" in part
    assert TURNED in part
    assert "from that analysis; unit_ignored is about the import itself." in part
    assert _count_row(both) == "2 (read again by analysis 1)"


def test_outdated_advice_is_corrected_in_the_box_too(tmp_path: Path) -> None:
    analysis = _analysis(_warning("overlapping_shells", "fictitious old advice"))
    part = _import_part(_report(tmp_path, "", analysis))
    assert "fictitious old advice" not in part
    assert "do not merge it" in part


def test_a_hostile_code_is_escaped(tmp_path: Path) -> None:
    report = _report(tmp_path, "<b>x</b>", _analysis(_warning("<i>y</i>", "<u>z</u>")))
    assert "<b>x</b>" not in report
    assert "<i>y</i>" not in report
    assert "<u>z</u>" not in report
    assert "The import step recorded: &lt;b&gt;x&lt;/b&gt;." in report
