"""The draft PDF report (``mrf report`` with a ``.pdf`` output, Qt ``QTextDocument``)."""

import hashlib
import html
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pytest
import trimesh
from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QSize
from PySide6.QtGui import QColor, QFont, QFontDatabase, QImage, QPdfWriter, QTextDocument
from PySide6.QtPdf import QPdfDocument
from PySide6.QtWidgets import QApplication

from mrfoundry.app import cli, report_pdf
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
    # The renderer prints the page number at the foot of every page: drop it, so that a block that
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
    for filler in range(24, 41):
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


A4_MM = (210, 297)
MARGIN_MM = 15.0
RENDER_DOTS_PER_MM = 10


def _ink_mm(document: QPdfDocument, page: int) -> np.ndarray:
    """The (x, y) positions in mm, from the top left corner of the page, of all printed dots."""
    size = QSize(A4_MM[0] * RENDER_DOTS_PER_MM, A4_MM[1] * RENDER_DOTS_PER_MM)
    image = document.render(page, size).convertToFormat(QImage.Format.Format_RGBA8888)
    dots = np.frombuffer(image.constBits(), np.uint8).reshape(size.height(), size.width(), 4)
    # The paper is transparent. The lightest ink is the row line of the tables, #ddd.
    rows, columns = np.nonzero((dots[..., 3] > 128) & (dots[..., :3].min(axis=2) < 235))
    return np.column_stack((columns, rows)) / RENDER_DOTS_PER_MM


def _split_page_number(ink: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """The dots above the bottom margin, and the dots in it (the page number)."""
    in_margin = ink[:, 1] > A4_MM[1] - MARGIN_MM + 0.5
    return ink[~in_margin], ink[in_margin]


@pytest.mark.usefixtures("pdf_fonts")
def test_pdf_text_fills_the_page_between_the_margins() -> None:
    # Qt's own ``QTextDocument.print_`` put 20 mm more on every side.
    document, buffer = _open_pdf_bytes(html_to_pdf_bytes(f"<p>{'word ' * 3000}</p>"))
    assert document.pageCount() >= 2
    text, _number = _split_page_number(_ink_mm(document, 0))
    left, top = text.min(axis=0)
    right, bottom = A4_MM - text.max(axis=0)
    # A glyph starts a little inside its line box; a line ends up to one word early, and the
    # last line of the page leaves less than one line free.
    assert MARGIN_MM - 0.2 <= left <= MARGIN_MM + 1, left
    assert MARGIN_MM - 0.2 <= top <= MARGIN_MM + 3, top
    assert MARGIN_MM - 0.2 <= right <= MARGIN_MM + 12, right
    assert MARGIN_MM - 0.2 <= bottom <= MARGIN_MM + 7, bottom
    buffer.close()


@pytest.mark.usefixtures("pdf_fonts")
def test_pdf_has_no_hidden_line_of_the_neighboring_page_on_the_sheet() -> None:
    # Qt also draws the line next to a page break on the other page, clipped. It must lie
    # outside the sheet: on it, search and copy would find the line twice.
    words = " ".join(f"w{i:04d}" for i in range(3000))
    document, buffer = _open_pdf_bytes(html_to_pdf_bytes(f"<p>{words}</p>"))
    assert document.pageCount() >= 2
    places: dict[str, list[tuple[int, int]]] = {}
    for page in range(document.pageCount()):
        for match in re.finditer(r"w\d{4}", document.getAllText(page).text()):
            places.setdefault(match.group(), []).append((page, match.start()))
    assert sorted(places) == words.split()
    for word, found in places.items():
        if len(found) == 1:
            continue
        on_sheet = 0
        for page, start in found:
            box = document.getSelectionAtIndex(page, start, len(word)).boundingRectangle()
            on_sheet += box.bottom() > 0 and box.top() < document.pagePointSize(page).height()
        assert on_sheet == 1, (word, found)
    buffer.close()


@pytest.mark.usefixtures("pdf_fonts")
def test_pdf_tables_reach_both_side_margins_and_every_page_has_its_number(
    project: Path, tmp_path: Path
) -> None:
    output = tmp_path / "report.pdf"
    assert cli.main(["report", str(project), "-o", str(output)]) == cli.EXIT_OK
    document, buffer = _open_pdf(output)
    assert document.pageCount() >= 2
    for page in range(document.pageCount()):
        # The row lines of the tables are the widest ink of every page of this report.
        content, number = _split_page_number(_ink_mm(document, page))
        assert content[:, 0].min() == pytest.approx(MARGIN_MM, abs=0.3), page
        assert A4_MM[0] - content[:, 0].max() == pytest.approx(MARGIN_MM, abs=0.3), page
        assert content[:, 1].min() >= MARGIN_MM - 0.3, page
        assert len(number), (page, "no page number")
        assert A4_MM[0] - number[:, 0].max() == pytest.approx(MARGIN_MM, abs=1), page
        assert document.getAllText(page).text().split()[-1] == str(page + 1)
    buffer.close()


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


GATING_INPUTS = """
gate_level_m = 0.0
metal_level_m = 0.17
gating_mass_kg = 1.0
mold_class = "sand"

[density_liquid_kg_per_m3]
value = 7000.0
source_keys = ["FakeLiquid2000"]

[density_solid_kg_per_m3]
value = 8000.0
source_keys = ["FakeSolid2000"]

[loss_coefficient]
value = 0.5
source_keys = ["FakeMu2000"]
effective_head_method = "fill_profile"

[gravity_m_per_s2]
value = 10.0
source_keys = ["FakeGravity2000"]

[pour_time.manual]
pour_time_s = 4.0

[gating_ratio]
ratio = [1, 2, 2]
system_type = "unpressurized"
source_keys = ["FakeRatio2000"]

[velocity_limit]
velocity_limit_m_per_s = { value = 0.5, source_keys = ["FakeLimit2000"] }
verified = true

[[ingates]]
point_m = [0.0, 0.04, 0.0]
"""
"""Fictitious round numbers, with source keys that name no real source."""


def _page_texts(raw: bytes) -> list[str]:
    """The text of every page without its number and without any white space.

    The text of a table cell is in one piece there; a line break in it depends on the font.
    """
    document, buffer = _open_pdf_bytes(raw)
    texts = []
    for page in range(document.pageCount()):
        text = document.getAllText(page).text()
        assert text.rstrip().endswith(str(page + 1))
        # PDFium marks a hyphen at the end of a line with U+0002 or U+FFFE.
        text = re.sub(r"[\x02\ufffe]", "-", text.rstrip().removesuffix(str(page + 1)))
        texts.append(re.sub(r"\s", "", text))
    buffer.close()
    return texts


def _fillers(count: int) -> str:
    return "".join(f"<p>filler{i}.</p>" for i in range(count))


TABLE_CSS = "<style>table{width:100%}th,td{padding:.25em .6em;border-bottom:1px solid #ddd}</style>"
WARNING = AnalysisWarning(code="out_of_range", message="the spacing is outside the range")
# What follows the heading; "Next" is a title too, and not the last line of a page either.
LONG_ROW = f"<tr><td>{'words ' * 90}</td><td>words</td></tr>"
AFTER_A_HEADING = {
    "paragraph": "<p>words</p>",
    "list": "<ul><li>some</li><li>words</li></ul>",
    "heading": "<h3>Next</h3><h4>Next</h4><p>words</p>",
    "table": "<table><tr><td>some</td><td>words</td></tr><tr><td>a</td><td>b</td></tr></table>",
    "table-with-header": (
        "<table><thead><tr><th>Next</th></tr></thead><tr><td>words</td></tr></table>"
    ),
    "header-above-a-long-row": (
        f"<table><thead><tr><th>Next</th><th>Next</th></tr></thead>{LONG_ROW}</table>"
    ),
    "header-without-thead": f"<table><tr><th>Next</th><th>Next</th></tr>{LONG_ROW}</table>",
    "empty-paragraph": "<p>&nbsp;</p><p>words</p>",
    "warnings": _warnings_block([WARNING]).replace("Warnings (1)", "Next"),
}


@pytest.mark.usefixtures("pdf_fonts")
@pytest.mark.parametrize("after", AFTER_A_HEADING.values(), ids=AFTER_A_HEADING.keys())
def test_pdf_heading_is_not_the_last_line_of_a_page(after: str) -> None:
    pages_of_heading = set()
    for filler in range(20, 50):
        body = f"{_fillers(filler)}<h2>Heading</h2>{after}<p>end</p>"
        pages = _page_texts(html_to_pdf_bytes(TABLE_CSS + body))
        page = next(i for i, text in enumerate(pages) if "Heading" in text)
        pages_of_heading.add(page)
        assert not pages[page].endswith(("Heading", "Next")), (filler, pages[page][-40:])
        assert all(pages), (filler, "an empty page")
        assert "".join(pages).count("Heading") == 1
    # Guard: the heading really slid over the page break.
    assert pages_of_heading == {0, 1}


@pytest.mark.usefixtures("pdf_fonts")
@pytest.mark.parametrize("header_rows", [0, 1, 2])
def test_pdf_table_row_is_not_cut_by_a_page_break(header_rows: int) -> None:
    header = "".join(f"<tr><th>Name{i}</th><th>Value{i}</th></tr>" for i in range(header_rows))
    cells = [
        (f"row{i:02d}.{'name' * 3}.", " ".join(f"w{i:02d}x{word}." for word in range(20 + 9 * i)))
        for i in range(25)
    ]
    rows = "".join(f"<tr><td>{name}</td><td>{value}</td></tr>" for name, value in cells)
    table = f"<table><thead>{header}</thead>{rows}</table>" if header else f"<table>{rows}</table>"
    for filler in range(6):
        body = f"{_fillers(filler)}<h2>Heading</h2>{table}<p>end</p>"
        pages = _page_texts(html_to_pdf_bytes(TABLE_CSS + body))
        assert len(pages) >= 3
        assert pages[-1].endswith("end")
        for name, value in cells:
            # The two cells of a row are on the same page, each in one piece.
            whole = [i for i, t in enumerate(pages) if name in t and value.replace(" ", "") in t]
            assert len(whole) == 1, (filler, name)
        for index in range(header_rows):
            assert all(f"Name{index}Value{index}" in text for text in pages if "row" in text)


@pytest.mark.usefixtures("pdf_fonts")
def test_pdf_table_row_longer_than_a_page_is_cut_without_losing_a_line() -> None:
    words = [f"w{i:04d}." for i in range(500)]
    long_row = f"<tr><td>long</td><td style='font-size:24pt'>{' '.join(words)}</td></tr>"
    table = (
        "<table><thead><tr><th>Name</th><th>Value</th></tr></thead>"
        f"<tr><td>before</td><td>x</td></tr>{long_row}<tr><td>after</td><td>x</td></tr></table>"
    )
    for filler in (0, 10, 20):
        body = f"{_fillers(filler)}<h2>Heading</h2>{table}<p>end</p>"
        document, buffer = _open_pdf_bytes(html_to_pdf_bytes(TABLE_CSS + body))
        on_sheet: list[tuple[int, str]] = []
        for page in range(document.pageCount()):
            height = document.pagePointSize(page).height()
            for match in re.finditer(r"w\d{4}\.|before|after", document.getAllText(page).text()):
                box = document.getSelectionAtIndex(page, match.start(), len(match.group()))
                # The line of the neighboring page lies outside the sheet.
                if 0 < box.boundingRectangle().center().y() < height:
                    on_sheet.append((page, match.group()))
        assert [word for _page, word in on_sheet] == ["before", *words, "after"], filler
        # The row starts under the row before it, not on a page of its own.
        assert [page for page, _word in on_sheet[:2]] == [0, 0], filler
        assert {page for page, _word in on_sheet} == set(range(document.pageCount()))
        buffer.close()


@pytest.mark.usefixtures("pdf_fonts")
@pytest.mark.parametrize("command", ["report", "gating"])
def test_pdf_pages_of_the_app_have_no_heading_as_last_line_and_no_cut_cell(
    project: Path, tmp_path: Path, command: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    pages_for_print: list[str] = []

    def keep(page: str) -> bytes:
        pages_for_print.append(page)
        return b"%PDF"

    monkeypatch.setattr(report_pdf, "html_to_pdf_bytes", keep)
    source, output = tmp_path / "block.mrcast", tmp_path / "out.pdf"
    shutil.copyfile(project, source)
    if command == "report":
        args = ["report", str(source), "-o", str(output)]
    else:
        assert cli.main(["set-mold", str(source), "--top", "+z"]) == cli.EXIT_OK
        inputs = tmp_path / "inputs.toml"
        inputs.write_text(GATING_INPUTS, encoding="utf-8")
        args = ["gating", str(source), "--inputs", str(inputs), "--pdf", str(output)]
    assert cli.main(args) == cli.EXIT_OK
    (page_html,) = pages_for_print

    def texts(pattern: str) -> set[str]:
        found = re.findall(pattern, page_html, re.S)
        plain = (html.unescape(re.sub(r"<[^>]*>", "", text)) for text in found)
        return {re.sub(r"\s", "", text) for text in plain} - {""}

    headings = tuple(texts(r"<h[1-4][^>]*>(.*?)</h[1-4]>"))
    # The column names of a table are not the last line of a page either.
    headings += tuple(texts(r"<tr>((?:<th[^>]*>[^<]*</th>){2,})</tr>"))
    cells = texts(r"<t[dh][^>]*>((?:(?!<h3>).)*?)</t[dh]>")  # without the frame of the warnings
    assert len(headings) >= 5
    assert len(cells) >= 20
    for filler in range(0, 30, 2):
        pages = _page_texts(
            html_to_pdf_bytes(page_html.replace("<body>", "<body>" + _fillers(filler)))
        )
        assert [text[-60:] for text in pages if text.endswith(headings)] == [], filler
        assert [cell for cell in cells if not any(cell in text for text in pages)] == [], filler


linux_only = pytest.mark.skipif(
    not sys.platform.startswith("linux"), reason="the offscreen platform is chosen only on Linux"
)


def _run_with_display(
    code: str, *args: str | Path, **variables: str
) -> subprocess.CompletedProcess[str]:
    """Run ``code`` in a new process whose only Qt platform variables are ``variables``."""
    names = ("QT_QPA_PLATFORM", "DISPLAY", "WAYLAND_DISPLAY")
    env = {key: value for key, value in os.environ.items() if key not in names}
    return subprocess.run(
        [sys.executable, "-c", code, *map(str, args)],
        env={**env, **variables},
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


@linux_only
@pytest.mark.usefixtures("pdf_fonts")
@pytest.mark.parametrize(
    "variables",
    [
        {"DISPLAY": ":99"},
        {"WAYLAND_DISPLAY": "wayland-99"},
        {"DISPLAY": ":99", "QT_QPA_PLATFORM": ""},
    ],
    ids=["x11", "wayland", "empty-platform"],
)
@pytest.mark.parametrize("command", ["report", "gating"])
def test_a_display_that_cannot_be_reached_does_not_stop_the_pdf(
    project: Path, tmp_path: Path, command: str, variables: dict[str, str]
) -> None:
    # Qt aborts the process when the platform of the display does not start (exit code 134).
    source = tmp_path / "block.mrcast"
    shutil.copyfile(project, source)
    output = tmp_path / "out.pdf"
    if command == "report":
        args: list[str | Path] = ["report", source, "-o", output]
    else:
        assert cli.main(["set-mold", str(source), "--top", "+z"]) == cli.EXIT_OK
        inputs = tmp_path / "inputs.toml"
        inputs.write_text(GATING_INPUTS, encoding="utf-8")
        args = ["gating", source, "--inputs", inputs, "--pdf", output]
    code = "import sys; from mrfoundry.app import cli; sys.exit(cli.main(sys.argv[1:]))"
    result = _run_with_display(code, *args, **variables)
    assert result.returncode == cli.EXIT_OK, result.stderr
    assert output.read_bytes().startswith(b"%PDF")


@linux_only
def test_an_entered_qt_platform_is_used_for_the_pdf() -> None:
    code = (
        "from PySide6.QtGui import QGuiApplication\n"
        "from mrfoundry.app.report_pdf import html_to_pdf_bytes\n"
        "try:\n"
        "    html_to_pdf_bytes('<p>x</p>')\n"
        "except RuntimeError:\n"
        "    pass  # no fonts on this platform: the app exists, the PDF is refused\n"
        "print(QGuiApplication.platformName())\n"
    )
    result = _run_with_display(code, DISPLAY=":99", QT_QPA_PLATFORM="minimal")
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "minimal"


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


CONTEXT_TEXT = "SHA-256 and 40 mm (0.04 m), Warnings (1)"
"""Inter replaces the hyphen and the parentheses here by glyphs with private-use codes."""
CONTEXT_ELEMENTS = {
    "normal": "<p>{}</p>",
    "bold": "<p><strong>{}</strong></p>",
    "heading-1": "<h1>{}</h1>",
    "heading-2": "<h2>{}</h2>",
    "heading-3": "<h3>{}</h3>",
    "list": "<ul><li>{}</li></ul>",
    "code": "<p><code>{}</code></p>",
    "table-header": "<table><thead><tr><th>{}</th></tr></thead><tr><td>x</td></tr></table>",
    "table-cell": "<table><tr><td>{}</td></tr></table>",
    "own-family": "<p style='font-family:Inter'>{}</p>",
    "own-family-in-table": "<table style='font-family:Inter'><tr><td>{}</td></tr></table>",
    "own-family-by-css": "<style>p{{font-family:Inter}}</style><p>{}</p>",
}


@pytest.mark.usefixtures("pdf_fonts")
@pytest.mark.parametrize("feature", ["calt", "liga"])
@pytest.mark.parametrize("element", CONTEXT_ELEMENTS.values(), ids=CONTEXT_ELEMENTS.keys())
def test_pdf_turns_the_font_feature_off_in_every_element(
    element: str, feature: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Needs no font with the feature: it reads the setting, not the text of the PDF.
    tag = QFont.Tag(feature)
    values: list[int | None] = []

    def read_fonts(document: QTextDocument, _writer: QPdfWriter) -> None:
        block = document.begin()
        while block.isValid():
            fragments = block.begin()
            while not fragments.atEnd():
                fragment = fragments.fragment()
                if CONTEXT_TEXT in fragment.text():
                    font = fragment.charFormat().font()
                    values.append(font.featureValue(tag) if font.isFeatureSet(tag) else None)
                fragments += 1
            block = block.next()

    monkeypatch.setattr(report_pdf, "_paint_pages", read_fonts)
    html_to_pdf_bytes(element.format(CONTEXT_TEXT))
    assert values == [0]


LIGATURE_TEXT = "casting, gating ratio, attribute, effective, profile, flow"
"""Lato and Carlito join "ti" and "tt" here into glyphs with control characters as codes."""


@pytest.fixture
def default_font(request: pytest.FixtureRequest, qapp: QApplication) -> Iterator[None]:
    family: str = request.param
    if family not in QFontDatabase.families():
        pytest.skip(f"the font {family} is not installed")
    before = qapp.font()
    qapp.setFont(QFont(family))
    yield
    qapp.setFont(before)


@pytest.mark.usefixtures("default_font")
@pytest.mark.parametrize("default_font", ["Inter", "Lato", "Carlito", "DejaVu Sans"], indirect=True)
@pytest.mark.parametrize("text", [CONTEXT_TEXT, LIGATURE_TEXT], ids=["context", "ligatures"])
@pytest.mark.parametrize("element", CONTEXT_ELEMENTS.values(), ids=CONTEXT_ELEMENTS.keys())
def test_pdf_text_is_complete_with_the_default_font(element: str, text: str) -> None:
    document, buffer = _open_pdf_bytes(html_to_pdf_bytes(element.format(text)))
    found = " ".join(document.getAllText(0).text().split())
    buffer.close()
    assert text in found, ascii(found)
