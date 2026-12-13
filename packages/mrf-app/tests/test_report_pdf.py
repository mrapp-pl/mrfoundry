"""The draft PDF report (``mrf report`` with a ``.pdf`` output, Qt ``QTextDocument``)."""

import hashlib
import html
import re
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pytest
import trimesh
from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QSize
from PySide6.QtGui import QColor, QFontDatabase
from PySide6.QtPdf import QPdfDocument

from mrfoundry.app import cli
from mrfoundry.app.report_export import report_format
from mrfoundry.app.report_pdf import html_to_pdf_bytes
from mrfoundry.project import (
    AnalysisInputRef,
    AnalysisRecord,
    AnalysisWarning,
    CastingModelRef,
    Project,
    save_project,
)
from mrfoundry.report.html import _warnings_block

BLOCK_M = np.array([0.12, 0.08, 0.04])

# The shared QApplication of conftest.py: the PDF renderer reuses it, as it must in a process
# that also runs the Qt window tests.
pytestmark = [pytest.mark.gui, pytest.mark.usefixtures("qapp")]


@pytest.fixture(scope="module")
def project(tmp_path_factory: pytest.TempPathFactory) -> Path:
    folder = tmp_path_factory.mktemp("pdf")
    block = trimesh.creation.box(extents=BLOCK_M)
    vertices = np.asarray(block.vertices) + BLOCK_M / 2
    stl = folder / "block.stl"
    trimesh.Trimesh(vertices, block.faces, process=False).export(stl, file_type="stl")
    path = folder / "block.mrcast"
    args = ["import", str(stl), "--unit", "m", "--name", "PDF test block", "-o", str(path)]
    assert cli.main(args) == cli.EXIT_OK
    assert cli.main(["analyze", str(path), "--thinnest-wall-mm", "40"]) == cli.EXIT_OK
    return path


def _open_pdf(path: Path) -> tuple[QPdfDocument, QBuffer]:
    return _open_pdf_bytes(path.read_bytes())


def _open_pdf_bytes(raw: bytes) -> tuple[QPdfDocument, QBuffer]:
    data = QByteArray(raw)
    buffer = QBuffer()
    buffer.setData(data)
    buffer.open(QIODevice.OpenModeFlag.ReadOnly)
    document = QPdfDocument()
    document.load(buffer)
    return document, buffer


@pytest.mark.usefixtures("pdf_fonts")
def test_pdf_suffix_writes_a_pdf_with_pages_and_the_project_name(
    project: Path, tmp_path: Path
) -> None:
    output = tmp_path / "report.pdf"
    assert cli.main(["report", str(project), "-o", str(output)]) == cli.EXIT_OK
    assert output.read_bytes().startswith(b"%PDF")
    document, buffer = _open_pdf(output)
    assert document.status() == QPdfDocument.Status.Ready
    assert document.pageCount() >= 1
    assert "PDF test block" in document.getAllText(0).text()
    buffer.close()


@pytest.mark.usefixtures("pdf_fonts")
def test_pdf_follows_the_overwrite_convention_of_the_html_report(
    project: Path, tmp_path: Path
) -> None:
    output = tmp_path / "report.pdf"
    assert cli.main(["report", str(project), "-o", str(output)]) == cli.EXIT_OK
    assert cli.main(["report", str(project), "-o", str(output)]) == cli.EXIT_ERROR
    assert cli.main(["report", str(project), "-o", str(output), "--force"]) == cli.EXIT_OK
    assert [p.name for p in tmp_path.iterdir()] == ["report.pdf"]


@pytest.mark.usefixtures("pdf_fonts")
def test_explicit_format_overrides_the_suffix_and_html_stays_the_default(
    project: Path, tmp_path: Path
) -> None:
    odd = tmp_path / "report.dat"
    assert cli.main(["report", str(project), "-o", str(odd), "--format", "pdf"]) == cli.EXIT_OK
    assert odd.read_bytes().startswith(b"%PDF")
    plain = tmp_path / "report.html"
    assert cli.main(["report", str(project), "-o", str(plain)]) == cli.EXIT_OK
    assert plain.read_text(encoding="utf-8").lstrip().lower().startswith("<!doctype html")
    as_html = tmp_path / "forced.pdf"
    args = ["report", str(project), "-o", str(as_html), "--format", "html"]
    assert cli.main(args) == cli.EXIT_OK
    assert as_html.read_text(encoding="utf-8").lstrip().lower().startswith("<!doctype html")


def test_report_format_rules() -> None:
    assert report_format(Path("a.PDF")) == "pdf"
    assert report_format(Path("a.html")) == "html"
    assert report_format(Path("a")) == "html"
    assert report_format(Path("a.pdf"), "html") == "html"


@pytest.mark.usefixtures("pdf_fonts")
def test_pdf_separates_labels_from_values_and_prints_exact_si(
    project: Path, tmp_path: Path
) -> None:
    output = tmp_path / "report.pdf"
    assert cli.main(["report", str(project), "-o", str(output)]) == cli.EXIT_OK
    document, buffer = _open_pdf(output)
    pages = (document.getAllText(page).text() for page in range(document.pageCount()))
    # A label may wrap onto two lines with the wider fonts of Linux: compare words only.
    text = " ".join(" ".join(pages).split())
    assert "Warnings in all analyses" in text
    index = text.index("Warnings in all analyses") + len("Warnings in all analyses")
    assert text[index] in " \t\r\n"
    assert "(0.04 m)" in text
    assert "data-si" not in text
    assert "Grid provenance (stored, SI)" in text
    buffer.close()


@pytest.mark.usefixtures("pdf_fonts")
def test_pdf_keeps_the_assumptions_and_the_sources_section(project: Path, tmp_path: Path) -> None:
    output = tmp_path / "report.pdf"
    assert cli.main(["report", str(project), "-o", str(output)]) == cli.EXIT_OK
    document, buffer = _open_pdf(output)
    assert document.status() == QPdfDocument.Status.Ready
    pages = (document.getAllText(page).text() for page in range(document.pageCount()))
    text = " ".join(" ".join(pages).split())
    assert "Assumptions" in text
    assert "Sources and validity ranges" in text
    # A row of the sources table: the validity-range column of every method result.
    assert "none recorded" in text
    assert "Software and schema versions" in text
    buffer.close()


@pytest.mark.usefixtures("pdf_fonts")
def test_pdf_renders_a_project_with_a_cad_solid(tmp_path: Path) -> None:
    now = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
    reference = CastingModelRef(path="input/part.stl", original_units="mm", scale_to_m=0.001)
    stored = Project(name="Cad PDF", casting_model=reference, created_at=now, modified_at=now)
    cad = b"ISO-10303-21; fake solid"
    source = tmp_path / "cad.mrcast"
    save_project(stored, source, {"input/part.stl": b"solid x\nendsolid x\n", "cad/part.step": cad})
    output = tmp_path / "cad.pdf"
    assert cli.main(["report", str(source), "-o", str(output)]) == cli.EXIT_OK
    document, buffer = _open_pdf(output)
    assert document.status() == QPdfDocument.Status.Ready
    pages = (document.getAllText(page).text() for page in range(document.pageCount()))
    text = " ".join(" ".join(pages).split())
    assert "cad/part.step" in text
    # The 64-hex digest may wrap in the PDF: compare without whitespace.
    assert hashlib.sha256(cad).hexdigest() in text.replace(" ", "")
    buffer.close()


@pytest.mark.usefixtures("pdf_fonts")
def test_pdf_prints_the_warning_block_of_an_analysis_with_a_warning(tmp_path: Path) -> None:
    now = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
    reference = CastingModelRef(path="input/part.stl", original_units="mm", scale_to_m=0.001)
    warning = AnalysisWarning(
        code="out_of_range",
        message="the voxel spacing is outside the validity range",
        quantity="spacing_m",
        value=0.0125,
        valid_min=0.0005,
        valid_max=0.01,
        unit="m",
    )
    record = AnalysisRecord(
        name="mrfoundry.analysis.distance_field",
        version="2",
        created_at=now,
        input_model=AnalysisInputRef(
            path="input/part.stl", sha256="a" * 64, source_unit="mm", scale_to_m=0.001
        ),
        grid={"shape": [3, 2, 1]},
        spacing_m=(0.0125, 0.0125, 0.0125),
        max_distance_m=0.02,
        thinnest_wall_m=0.04,
        thinnest_wall_source="estimated",
        voxels_across_thinnest_wall=3.2,
        min_voxels_across_wall=4.0,
        timings_s={"distance_field": 0.5},
        warnings=[warning],
    )
    stored = Project(
        name="Warned PDF",
        casting_model=reference,
        created_at=now,
        modified_at=now,
        analyses=[record],
    )
    source = tmp_path / "warned.mrcast"
    save_project(stored, source, {"input/part.stl": b"solid x\nendsolid x\n"})
    output = tmp_path / "warned.pdf"
    assert cli.main(["report", str(source), "-o", str(output)]) == cli.EXIT_OK
    document, buffer = _open_pdf(output)
    assert document.status() == QPdfDocument.Status.Ready
    # Qt prints the page number at the foot of every page: drop it, so that a block that
    # lands on a page break cannot get a number into the middle of the message.
    pages = (
        re.sub(r"\s*\d+\s*$", "", document.getAllText(page).text())
        for page in range(document.pageCount())
    )
    text = " ".join(" ".join(pages).split())
    # The heading with the count, the code, the message and the stored values (SI).
    assert "Warnings (1)" in text
    assert "out_of_range" in text
    assert "the voxel spacing is outside the validity range" in text
    assert "quantity spacing_m" in text
    assert "value 0.0125 m" in text
    assert "valid range [0.0005, 0.01] m" in text
    assert "No warnings." not in text
    # The frame: Qt draws it for a table cell, not for a div. Look for a long horizontal
    # run of the frame's red (#b00020) on page 1; the red heading text has no such run.
    image = document.render(0, QSize(1240, 1754))
    longest = 0
    for y in range(image.height()):
        run = 0
        for x in range(image.width()):
            color = image.pixelColor(x, y)
            is_red = color.red() > 140 and color.green() < 60 and color.blue() < 80
            run = run + 1 if is_red else 0
            longest = max(longest, run)
    assert longest > 300, longest
    buffer.close()


def _is_pink(color: QColor) -> bool:
    # The warning background, #fdecea.
    return color.red() > 245 and 225 < color.green() < 245 and 225 < color.blue() < 242


def _is_frame_red(color: QColor) -> bool:
    # The frame, #b00020.
    return color.red() > 140 and color.green() < 60 and color.blue() < 80


@pytest.mark.usefixtures("pdf_fonts")
def test_pdf_warning_block_at_a_page_break_stays_inside_its_frame() -> None:
    # Qt paints a background set on a table that breaks across pages down to the foot of the
    # page (and from the top of the next one), over the margin and the page number. Slide the
    # block over the page break with filler lines; on every page, the pink must stay between
    # the first and the last row of the red frame.
    warnings = [
        AnalysisWarning(
            code=f"out_of_range_{i}",
            message="the voxel spacing is outside the validity range " * 2,
            quantity="spacing_m",
            value=0.0125,
            valid_min=0.0005,
            valid_max=0.01,
            unit="m",
        )
        for i in range(4)
    ]
    size = QSize(620, 877)  # A4 at about 75 dpi
    split_seen = False
    for filler in range(24, 31):
        html = (
            "<html><body><h1>T</h1>"
            + "".join(f"<p>filler line {i}</p>" for i in range(filler))
            + _warnings_block(warnings)
            + "<p>after</p></body></html>"
        )
        document, buffer = _open_pdf_bytes(html_to_pdf_bytes(html))
        pages_with_block = 0
        for page in range(document.pageCount()):
            image = document.render(page, size)
            pink_rows: set[int] = set()
            red_rows: set[int] = set()
            for y in range(size.height()):
                for x in range(0, size.width(), 6):
                    color = image.pixelColor(x, y)
                    if _is_pink(color):
                        pink_rows.add(y)
                    elif _is_frame_red(color):
                        red_rows.add(y)
            if not red_rows:
                assert not pink_rows, (filler, page, "pink without a frame")
                continue
            pages_with_block += 1
            if pink_rows:
                assert min(red_rows) <= min(pink_rows), (filler, page, "pink above the frame")
                assert max(pink_rows) <= max(red_rows), (filler, page, "pink below the frame")
        split_seen = split_seen or pages_with_block >= 2
        buffer.close()
    # Guard: the filler range really put the frame on a page break at least once.
    assert split_seen


def test_a_pdf_without_a_running_app_leaves_a_qapplication_behind() -> None:
    # In a fresh process: when the renderer has to create the Qt application, it must be a
    # QApplication, so that a window created afterwards does not find a QGuiApplication.
    code = (
        "from PySide6.QtWidgets import QApplication\n"
        "from mrfoundry.app.report_pdf import html_to_pdf_bytes\n"
        "try:\n"
        "    html_to_pdf_bytes('<p>x</p>')\n"
        "except RuntimeError:\n"
        "    pass  # no fonts on this platform: the app exists, the PDF is refused\n"
        "app = QApplication.instance()\n"
        "assert type(app) is QApplication, type(app)\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, timeout=120, check=False
    )
    assert result.returncode == 0, result.stderr


def test_missing_fonts_give_a_clean_cli_error_and_no_file(
    project: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(QFontDatabase, "families", staticmethod(lambda *_a, **_k: []))
    output = tmp_path / "nofonts.pdf"
    assert cli.main(["report", str(project), "-o", str(output)]) == cli.EXIT_ERROR
    error = capsys.readouterr().err
    assert "needs fonts" in error
    assert "unexpected" not in error
    assert "Traceback" not in error
    assert not output.exists()


def _gap_between(document: QPdfDocument, first: str, second: str) -> float:
    """Horizontal gap (PDF points) between the last glyph of ``first`` and the first glyph of
    ``second`` where ``second`` follows ``first`` with only whitespace between them."""
    pattern = re.compile(re.escape(first) + r"\s*" + re.escape(second))
    for page in range(document.pageCount()):
        match = pattern.search(document.getAllText(page).text())
        if match is None:
            continue
        last = match.start() + len(first) - 1
        left = document.getSelectionAtIndex(page, last, 1).boundingRectangle()
        right = document.getSelectionAtIndex(page, match.end() - len(second), 1)
        return right.boundingRectangle().left() - left.right()
    raise AssertionError(f"{first!r} followed by {second!r} is not in the PDF")


@pytest.mark.usefixtures("pdf_fonts")
def test_pdf_table_cells_keep_their_padding(project: Path, tmp_path: Path) -> None:
    # Qt's QTextDocument reads a ``rem`` padding as zero: the columns of a table whose label
    # column has no fixed width then run together ("Applies toAssumption").
    output = tmp_path / "report.pdf"
    assert cli.main(["report", str(project), "-o", str(output)]) == cli.EXIT_OK
    document, buffer = _open_pdf(output)
    assert document.status() == QPdfDocument.Status.Ready
    # Two header cells of the Assumptions table. The cell padding (.6em on each side) puts
    # about 14 points between them; without it the gap is 0.
    gap = _gap_between(document, "Applies to", "Assumption")
    assert gap >= 6, gap
    buffer.close()


def _pdf_title(raw: bytes) -> str:
    document, buffer = _open_pdf_bytes(raw)
    assert document.status() == QPdfDocument.Status.Ready
    title = str(document.metaData(QPdfDocument.MetaDataField.Title))
    buffer.close()
    return title


@pytest.mark.usefixtures("pdf_fonts")
def test_pdf_document_title_is_the_html_title_of_the_project(project: Path, tmp_path: Path) -> None:
    # The HTML <title> is "<project name> - mrFOUNDRY report"; the PDF's document title (the
    # viewer's window or tab, the file's properties) must be the same, not one fixed string.
    output = tmp_path / "report.pdf"
    assert cli.main(["report", str(project), "-o", str(output)]) == cli.EXIT_OK
    assert _pdf_title(output.read_bytes()) == "PDF test block - mrFOUNDRY report"


@pytest.mark.usefixtures("pdf_fonts")
def test_pdf_document_title_keeps_markup_and_bidi_controls_of_the_name(tmp_path: Path) -> None:
    # An unterminated right-to-left override and markup characters in the name: the PDF title
    # is the HTML title as a browser reads it, with the name unescaped and the override closed.
    now = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
    reference = CastingModelRef(path="input/part.stl", original_units="mm", scale_to_m=0.001)
    name = "Bracket <b>&amp; ‮A\"'"
    stored = Project(name=name, casting_model=reference, created_at=now, modified_at=now)
    source = tmp_path / "odd.mrcast"
    save_project(stored, source, {"input/part.stl": b"solid x\nendsolid x\n"})
    output = tmp_path / "odd.pdf"
    assert cli.main(["report", str(source), "-o", str(output)]) == cli.EXIT_OK
    html_output = tmp_path / "odd.html"
    assert cli.main(["report", str(source), "-o", str(html_output)]) == cli.EXIT_OK
    match = re.search(r"<title>(.*?)</title>", html_output.read_text(encoding="utf-8"), re.S)
    assert match is not None
    expected = html.unescape(match.group(1))
    assert expected == name + "‬ - mrFOUNDRY report"
    assert _pdf_title(output.read_bytes()) == expected


def test_pdf_document_title_falls_back_without_an_html_title() -> None:
    assert _pdf_title(html_to_pdf_bytes("<p>x</p>")) == "mrFOUNDRY report"
    assert _pdf_title(html_to_pdf_bytes("<p>x</p>", title="Given")) == "Given"
