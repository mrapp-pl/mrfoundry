"""``docs/report.md`` names every section, block and row title the report renders.

A sample report is rendered with every optional block switched on (import warnings, a
model hash that differs, analysis warnings, a modulus, a CAD solid, another CAD file,
workflow steps). Every heading, collapsed section and key/value row label it contains must
appear in the user documentation, so a new section or row cannot be added to ``html.py``
without describing it.
The example of the print variant in "PDF (draft)" must be the text that variant prints.
"""

import hashlib
import re
from datetime import UTC, datetime
from html import unescape
from pathlib import Path

import pytest

from mrfoundry.core.units import format_significant
from mrfoundry.project import (
    AnalysisInputRef,
    AnalysisRecord,
    AnalysisWarning,
    CastingModelRef,
    FeedingZonesRecord,
    HotSpotRecord,
    ModulusRecord,
    Project,
    Provenance,
    ProvenanceStep,
    load_project,
    save_project,
)
from mrfoundry.report import render_html, render_project_file

REPORT_DOC = Path(__file__).resolve().parents[3] / "docs" / "report.md"
NOW = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
MODEL_PATH = "input/part.step"
MODEL_BYTES = b"ISO-10303-21; fake model"
CAD_PATH = "cad/part.step"
OTHER_CAD_PATH = "cad/part.txt"
RESULTS_PATH = "results/distance_field_001.npz"

# Headings (h1 is the project name), the collapsed grid provenance, and the first cell of
# every row of a key/value table (a ``<th>`` followed by a ``<td>``).
_HEADING = re.compile(r"<h[2-4][^>]*>(.*?)</h[2-4]>|<summary>(.*?)</summary>", re.S)
_ROW_LABEL = re.compile(r"<tr><th[^>]*>([^<]*)</th><td")
_TAG = re.compile(r"<[^>]+>")
_COUNT = re.compile(r" \(\d+\)$")  # "Warnings (2)" is documented as "Warnings (n)"
_ZONES_TITLE = "Hot spots and feeding zones (analysis N)"
_ANALYSIS = re.compile(r"^Analysis \d+: .*$")  # documented as "Analysis N: name"
# Labels built from stored data: their fixed part is what the documentation names.
_DATA_LABEL = (
    (re.compile(r"^File .* SHA-256$"), "File ... SHA-256"),
    (re.compile(r"^Tool: .*$"), "Tool: ..."),
    (re.compile(r"^Analysis \d+ version$"), "Analysis N version"),
    (re.compile(r"^Hot spots and feeding zones \(analysis \d+\)$"), _ZONES_TITLE),
    (re.compile(r"^Warnings of zone \d+$"), "Warnings of zone N"),
)
# The rows of the grid provenance table are stored keys, not titles: only its summary counts.
_GRID_TABLE = re.compile(r"(<summary>[^<]*</summary>).*?</details>", re.S)


def _zones() -> FeedingZonesRecord:
    spot = HotSpotRecord(
        zone=1,
        position_m=(0.01, 0.01, 0.01),
        index=(1, 1, 0),
        peak_index=(1, 1, 0),
        core_centroid_m=(0.01, 0.01, 0.01),
        inscribed_radius_m=0.02,
        volume_m3=2.0e-4,
        cooling_area_m2=2.8e-2,
        warnings=[AnalysisWarning(code="out_of_range", message="sample zone warning")],
    )
    return FeedingZonesRecord(
        method="hot_spots",
        version="1",
        modulus_method="volume_over_area",
        modulus_version="1",
        min_prominence_m=0.002,
        hot_spots=[spot],
    )


def _sample_report(
    tmp_path: Path,
    *,
    modulus_m: float = 0.007,
    for_print: bool = False,
    zones: FeedingZonesRecord | None = None,
) -> str:
    record = AnalysisRecord(
        name="mrfoundry.analysis.distance_field",
        version="4",
        created_at=NOW,
        input_model=AnalysisInputRef(
            path=MODEL_PATH, sha256="b" * 64, source_unit="mm", scale_to_m=0.001
        ),
        grid={"shape": [3, 2, 1], "generation": {"spacing_mode": "explicit"}},
        spacing_m=(0.004, 0.004, 0.004),
        max_distance_m=0.02,
        thinnest_wall_m=0.04,
        thinnest_wall_source="estimated",
        thinnest_wall_uncertainty_m=0.004,
        voxels_across_thinnest_wall=10.0,
        min_voxels_across_wall=4.0,
        timings_s={"distance_field": 0.5},
        results_file=RESULTS_PATH,
        warnings=[AnalysisWarning(code="out_of_range", message="sample warning")],
        modulus=ModulusRecord(
            method="volume_over_area",
            version="1",
            modulus_m=modulus_m,
            volume_m3=2.0e-4,
            cooling_area_m2=2.8e-2,
            contact_area_m2=1.0e-3,
            unattributed_area_m2=2.0e-3,
            reference_volume_m3=1.9e-4,
        ),
        feeding_zones=zones,
    )
    project = Project(
        name="Sample",
        casting_model=CastingModelRef(path=MODEL_PATH, original_units="mm", scale_to_m=0.001),
        created_at=NOW,
        modified_at=NOW,
        analyses=[record],
    )
    provenance = Provenance(
        tool_versions={"numpy": "9.9.9"},
        steps=[
            ProvenanceStep(
                name="import",
                timestamp=NOW,
                parameters={"reader": "step", "warnings": "unit_unknown"},
            )
        ],
    )
    files = {
        MODEL_PATH: MODEL_BYTES,
        CAD_PATH: b"fake solid",
        OTHER_CAD_PATH: b"notes",
        RESULTS_PATH: b"fake field",
    }
    path = tmp_path / "sample.mrcast"
    save_project(project, path, files, provenance=provenance)
    # Newer versions than the stored ones, so the "Analysis note" and "Modulus note" rows are
    # rendered.
    return render_html(
        load_project(path),
        project_sha256=hashlib.sha256(b"").hexdigest(),
        for_print=for_print,
        current_modulus_version="2",
        current_analysis_version="99",
    )


def test_the_analysis_note_needs_the_current_version(tmp_path: Path) -> None:
    _sample_report(tmp_path)
    path = tmp_path / "sample.mrcast"
    assert "Analysis note" in render_project_file(path, current_analysis_version="99")
    assert "Analysis note" not in render_project_file(path)  # nothing is left of the last call


def test_the_note_about_turned_triangles_needs_the_check_of_the_caller(tmp_path: Path) -> None:
    _sample_report(tmp_path)
    path = tmp_path / "sample.mrcast"
    note = "stored before the program turned triangles that face the wrong way at import"
    assert note in render_project_file(path, predates_triangle_repair=lambda record: True)
    assert note not in render_project_file(path, predates_triangle_repair=lambda record: False)
    assert note not in render_project_file(path)


def test_the_note_about_grid_checks_needs_the_check_of_the_caller(tmp_path: Path) -> None:
    _sample_report(tmp_path)
    path = tmp_path / "sample.mrcast"
    note = "stored before a check of the voxel grid was added, so a warning can be missing"
    report = render_project_file(path, predates_grid_checks=lambda record: True)
    assert report.count(note) == 1
    assert "does not change the numbers; run the analysis again<" in report
    assert note not in render_project_file(path, predates_grid_checks=lambda record: False)
    assert note not in render_project_file(path)
    # A note about another version is enough.
    for version in ("0", "99"):
        assert note not in render_project_file(
            path, predates_grid_checks=lambda record: True, current_analysis_version=version
        )


def test_the_notes_name_the_current_analysis_that_the_caller_gives(tmp_path: Path) -> None:
    _sample_report(tmp_path)

    def notes(number: int | None) -> tuple[int, int]:
        report = render_project_file(
            tmp_path / "sample.mrcast",
            current_modulus_version="2",
            current_analysis_version="99",
            predates_triangle_repair=lambda record: True,
            current_analysis_number=number,
        )
        return report.count("run the analysis again"), report.count("; analysis 7 is current")

    assert notes(None) == (3, 0)
    assert notes(7) == (0, 3)
    assert notes(None) == (3, 0)  # nothing is left of the last call


@pytest.mark.parametrize("for_print", [False, True])
def test_the_note_names_what_the_project_does_not_store(tmp_path: Path, for_print: bool) -> None:
    note = (
        "The report holds only what the project stores: hot spots, feeding zones, necks, feeding "
        "routes, solidification times, riser sizes, gating results and the casting yield are not "
        "stored in the project and are therefore not in this report."
    )
    assert _sample_report(tmp_path, for_print=for_print).count(note) == 1
    assert note in " ".join(REPORT_DOC.read_text(encoding="utf-8").replace("\n> ", " ").split())


def test_the_project_has_no_place_for_what_the_note_names() -> None:
    # A schema that stores one of them changes a set below: shorten the note then.
    assert set(Project.model_fields) == {
        "schema_version",
        "name",
        "units",
        "casting_model",
        "alloy_id",
        "created_at",
        "modified_at",
        "analyses",
    }
    named = re.compile("hot_?spot|zone|neck|route|solidif|riser|gating|ingate|yield")
    # The note leaves out the hot spots, zones and necks when an analysis stores them
    # (test_feeding_zones_section.py).
    assert [name for name in AnalysisRecord.model_fields if named.search(name)] == ["feeding_zones"]


def _titles(report: str) -> set[str]:
    report = _GRID_TABLE.sub(r"\1", report)
    raw = [h or s for h, s in _HEADING.findall(report)]
    raw.extend(_ROW_LABEL.findall(report))
    titles = set()
    for item in raw:
        title = _COUNT.sub("", unescape(_TAG.sub("", item)).strip())
        if _ANALYSIS.match(title):
            title = "Analysis N: name"
        for pattern, fixed in _DATA_LABEL:
            if pattern.match(title):
                title = fixed
        titles.add(title)
    return titles


def test_the_sample_report_renders_every_optional_block(tmp_path: Path) -> None:
    titles = _titles(_sample_report(tmp_path))
    for title in (
        "Import warnings",
        "Model hash differs",
        "Analyses with a different model hash",
        "Warnings",
        "Workflow steps",
        "CAD solid",
        "CAD file",
        "Modulus note",
        "Grid provenance (stored, SI)",
    ):
        assert title in titles


def _named(title: str, doc: str) -> bool:
    """Whether ``doc`` names ``title`` as a title, not only as a word in a sentence.

    A title counts in a heading, in bold, in double quotes, or as a row of a table (alone in
    its first cell or in a list such as ``| Created, Modified |``).
    """
    t = re.escape(title)
    return any(
        re.search(pattern, doc, re.M)
        for pattern in (
            rf"^#+ {t}$",
            rf"\*\*{t}\*\*",
            rf'"{t}( \(n\)| \(1\))?"',
            rf"^\| (?:[^|]*, )?{t}(?:, [^|]*)? \|",
        )
    )


def test_a_title_in_a_sentence_does_not_count() -> None:
    assert _named("Alloy", "| Alloy | The alloy. |")
    assert _named("Modified", "| Created, Modified | Times. |")
    assert _named("Model hash differs", 'a box "Model hash differs (1)" appears')
    assert not _named("Model", "| Model file | The model. |")
    assert not _named("Alloy", "the alloy of the project and the Alloy of a part")


def test_docs_report_md_names_every_title_of_the_report(tmp_path: Path) -> None:
    doc = REPORT_DOC.read_text(encoding="utf-8")
    titles = _titles(_sample_report(tmp_path, zones=_zones()))
    assert {_ZONES_TITLE, "Warnings of zone N"} <= titles
    missing = sorted(t for t in titles if not _named(t, doc))
    assert not missing, f"docs/report.md does not name: {missing}"


# The PDF section's example of a converted number with its stored SI value, and the
# modulus of the example block that the analyses section states.
_PDF_EXAMPLE = re.compile(r'printed inline after it.*?"(([0-9.]+) mm \(([0-9.]+) m\))"', re.S)
_BLOCK_MODULUS = re.compile(r"The example block gives a modulus of ([0-9.]+) mm")


def test_the_pdf_example_is_what_the_print_variant_prints(tmp_path: Path) -> None:
    """The example in "PDF (draft)" is the print text of the block's stored modulus.

    The print variant writes the stored value in full (its ``repr``), so the example must not
    be a value rounded to the 6 significant digits of the shown number (#927).
    """
    doc = REPORT_DOC.read_text(encoding="utf-8")
    example = _PDF_EXAMPLE.search(doc)
    modulus = _BLOCK_MODULUS.search(doc)
    assert example is not None, 'no "X mm (Y m)" example in the PDF section'
    assert modulus is not None, "no modulus of the example block"
    text, shown_mm, stored_m = example.groups()
    assert shown_mm == modulus.group(1)
    assert repr(float(stored_m)) == stored_m
    assert format_significant(float(stored_m)) != stored_m, "the example SI value is rounded"
    report = _sample_report(tmp_path, modulus_m=float(stored_m), for_print=True)
    assert f"<td>{text}</td>" in report


_IMPORT_TABLE = re.compile(r"<h2>Model import</h2>\s*(<table.*?</table>)", re.S)
_DOC_IMPORT = re.compile(r"^### Model import$(.*?)^###? ", re.S | re.M)
_DOC_BULLET = re.compile(r"^- (.*)$", re.M)
_BOLD = re.compile(r"\*\*(.*?)\*\*")


def test_the_model_import_bullets_follow_the_row_order_of_the_report(tmp_path: Path) -> None:
    """The bullets of "Model import" explain its table rows in the order the report shows them.

    The page promises that order; the "CAD solid" and "CAD file" rows come after "Parting
    plane" (#1288).
    """
    table = _IMPORT_TABLE.search(_sample_report(tmp_path))
    section = _DOC_IMPORT.search(REPORT_DOC.read_text(encoding="utf-8"))
    assert table is not None, "the sample report has no Model import table"
    assert section is not None, 'docs/report.md has no "Model import" section'
    rows = list(dict.fromkeys(unescape(label) for label in _ROW_LABEL.findall(table.group(1))))
    named = [
        title
        for bullet in _DOC_BULLET.findall(section.group(1))
        for title in _BOLD.findall(bullet)
        if title in rows
    ]
    assert named == rows
