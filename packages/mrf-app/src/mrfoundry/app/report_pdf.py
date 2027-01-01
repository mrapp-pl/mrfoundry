"""Draft: render the HTML report to PDF bytes with Qt (``QTextDocument`` and ``QPdfWriter``).

``QTextDocument`` understands only a subset of HTML and CSS 2.1 (no ``<details>``, no
``max-width``, no ``word-break``, no ``system-ui`` font), so the PDF is a plain rendering of
the same report content, not a pixel copy of the HTML. See ``docs/report.md``.

This module imports Qt, so it is imported lazily and only for PDF output. It needs no
display: it reuses the running Qt application (``QCoreApplication.instance()``); without one it
creates a ``QApplication``, the type the desktop app and the tests use, so a PDF written first
never leaves a ``QGuiApplication`` behind that a later ``QApplication`` user would trip over
(Qt allows one application per process). On Linux the created application runs on Qt's
``offscreen`` platform, unless ``QT_QPA_PLATFORM`` names another one: ``DISPLAY`` and
``WAYLAND_DISPLAY`` do not say whether the display can be reached, and Qt aborts the process
when it cannot. Qt's ``offscreen`` platform on Windows has no fonts, so it is not used there; a
rendering without any font is refused, not written.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Callable
from dataclasses import dataclass

from PySide6.QtCore import (
    QBuffer,
    QByteArray,
    QCoreApplication,
    QIODevice,
    QMarginsF,
    QPointF,
    QRectF,
    QSizeF,
)
from PySide6.QtGui import (
    QAbstractTextDocumentLayout,
    QFont,
    QFontDatabase,
    QFontMetricsF,
    QGuiApplication,
    QPageLayout,
    QPageSize,
    QPainter,
    QPalette,
    QPdfWriter,
    QTextBlock,
    QTextBlockFormat,
    QTextCursor,
    QTextDocument,
    QTextFormat,
    QTextFrame,
    QTextLine,
    QTextTable,
    QTextTableCellFormat,
)
from PySide6.QtWidgets import QApplication

from mrfoundry.app.report_export import PdfFontsMissingError

__all__ = ["html_to_pdf_bytes"]

_MARGIN_MM = 15.0
"""Margin on all four sides of a page: the text and the tables start here."""
_PAGE_NUMBER_GAP_PT = 5.0
"""Gap between the text area and the top of the page number in the bottom margin."""
_POINTS_PER_INCH = 72.0
_MM_PER_INCH = 25.4
_DEFAULT_TITLE = "mrFOUNDRY report"
_CONTEXTUAL_ALTERNATES = "calt"
"""The OpenType feature with which a font replaces characters by their context."""
_STANDARD_LIGATURES = "liga"
"""The OpenType feature with which a font joins letters, such as "ti", into one glyph."""


def html_to_pdf_bytes(html: str, *, title: str | None = None) -> bytes:
    """Return the PDF (A4, portrait) of ``html``, rendered by ``QTextDocument``.

    The PDF's document title is ``title`` when given; otherwise the ``<title>`` of ``html``
    (the HTML report's "<project name> - mrFOUNDRY report"), so the PDF and the HTML report
    carry the same title; "mrFOUNDRY report" only when ``html`` has no title.
    """
    if QCoreApplication.instance() is None:
        # Qt reads an empty QT_QPA_PLATFORM as not set.
        if sys.platform.startswith("linux") and not os.environ.get("QT_QPA_PLATFORM"):
            os.environ["QT_QPA_PLATFORM"] = "offscreen"
        _keep_alive.append(QApplication(["mrf"]))
    if not QFontDatabase.families():
        raise PdfFontsMissingError(
            "the PDF report needs fonts, and this Qt platform has none installed"
        )
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    writer = QPdfWriter(buffer)
    writer.setPageSize(QPageSize(QPageSize.PageSizeId.A4))
    # The document has the margins, not the writer: see _paint_pages.
    writer.setPageMargins(QMarginsF(0, 0, 0, 0), QPageLayout.Unit.Millimeter)
    document = QTextDocument()
    # Contextual alternates off: Inter, for example, replaces the hyphen of "SHA-256" by a glyph
    # with a private-use code, and the text of the PDF can then not be searched or copied.
    # Standard ligatures off: Lato and Carlito join "ti" and "tt" into one glyph, for which the
    # PDF has a control character. All text takes both settings from the default font, also
    # where the HTML names another font family.
    font = document.defaultFont()
    font.setFeature(QFont.Tag(_CONTEXTUAL_ALTERNATES), 0)
    font.setFeature(QFont.Tag(_STANDARD_LIGATURES), 0)
    document.setDefaultFont(font)
    document.setHtml(html)
    if title is None:
        title = document.metaInformation(QTextDocument.MetaInformation.DocumentTitle)
        title = title or _DEFAULT_TITLE
    writer.setTitle(title)
    writer.setCreator("mrFOUNDRY")
    _paint_pages(document, writer)
    buffer.close()
    data: QByteArray = buffer.data()
    return bytes(data.data())


def _paint_pages(document: QTextDocument, writer: QPdfWriter) -> None:
    """Paint every page of ``document`` on the whole sheet of ``writer``, with its number.

    Not ``QTextDocument.print_``: without a page size it adds a 2 cm margin of its own, and
    with a page size it prints no page numbers.

    The margins are those of the document. At a page break Qt also draws the nearest line of
    the neighboring page, clipped: invisible, but still in the text of the PDF. With both
    margins inside the page of the document that line lies outside the sheet.
    """
    page = QSizeF(writer.width(), writer.height())  # the whole sheet, in dots
    margin = _MARGIN_MM / _MM_PER_INCH * writer.logicalDpiY()
    document.documentLayout().setPaintDevice(writer)
    # Qt takes the document margin in pixels of the screen and scales it to the writer.
    screen_dpi = round(QGuiApplication.primaryScreen().logicalDotsPerInchY())
    document.setDocumentMargin(_MARGIN_MM / _MM_PER_INCH * screen_dpi)
    document.setPageSize(page)
    _PageBreaks(document, margin, writer.logicalDpiY() / screen_dpi).improve()
    font = document.defaultFont()
    metrics = QFontMetricsF(font, writer)
    gap = _PAGE_NUMBER_GAP_PT * writer.logicalDpiY() / _POINTS_PER_INCH
    context = QAbstractTextDocumentLayout.PaintContext()
    # Black text whatever the color theme of the desktop is.
    palette = context.palette
    palette.setColor(QPalette.ColorRole.Text, "black")
    context.palette = palette
    painter = QPainter(writer)
    try:
        for index in range(document.pageCount()):
            if index:
                writer.newPage()
            view = QRectF(QPointF(0, index * page.height()), page)
            painter.save()
            painter.translate(0, -view.top())
            painter.setClipRect(view)
            context.clip = view
            document.documentLayout().draw(painter, context)
            painter.restore()
            number = str(index + 1)
            painter.setFont(font)
            painter.drawText(
                QPointF(
                    page.width() - margin - metrics.horizontalAdvance(number),
                    page.height() - margin + gap + metrics.ascent(),
                ),
                number,
            )
    finally:
        painter.end()


@dataclass(frozen=True)
class _Part:
    """A part of the document that the page breaks go around: a paragraph or a table row."""

    blocks: tuple[QTextBlock, ...]
    """Its text blocks; the ones of a table row are those of all its cells."""
    is_title: bool
    """Whether it announces what follows: a heading, or a header row above other rows."""
    table: QTextTable | None = None
    """The table that starts with this part, or that this row belongs to."""
    is_row: bool = False


class _PageBreaks:
    """Moves the page breaks that Qt chose for a document whose page size is set.

    Qt has no rule that keeps a heading with the text after it or a table row in one piece. So
    this goes through the laid out document from its start, and where a page break is in a wrong
    place, it moves the text before which the page should end to the next page. Every move changes
    only what comes after it, so one pass is enough.

    A one-cell table (the frame of the warnings) is a box around text, not a row: it may be cut.
    """

    def __init__(self, document: QTextDocument, margin: float, scale: float) -> None:
        self._document = document
        self._layout = document.documentLayout()
        self._page_height = document.pageSize().height()
        self._margin = margin
        self._scale = scale  # Qt multiplies the lengths of a format by it

    def improve(self) -> None:
        self._document.setUndoRedoEnabled(False)
        parts = _parts(self._document.rootFrame())
        start = 0
        while start < len(parts):
            end = start
            while end + 1 < len(parts) and (parts[end].is_title or _is_empty(parts[end])):
                end += 1
            self._keep_together(parts, start, end)
            start = end + 1

    def _keep_together(self, parts: list[_Part], start: int, end: int) -> None:
        """Keep the titles ``start`` to ``end - 1`` with the start of the part ``end``.

        A part that is a table row is kept in one piece, if it fits on a page.
        """
        while start < end and _is_empty(parts[start]):
            start += 1
        first, last = parts[start], parts[end]
        page = self._first_page(first)
        if start == 0 or self._last_page(parts[start - 1]) < page:
            return  # already at the top of a page
        titles_alone = self._first_page(last) > page
        if not titles_alone and not (last.is_row and self._last_page(last) > page):
            return
        undo = self._move_to_next_page(first)
        moved = self._first_page(first)
        # A row that is longer than a page is cut anyway: it then starts where Qt put it.
        if moved != page + 1 or (not titles_alone and self._last_page(last) > moved):
            undo()

    def _lines(self, part: _Part) -> list[tuple[float, QTextLine]]:
        """The lines of ``part``, each with its distance from the top of the document."""
        self._document.pageCount()  # lays out what a move has changed; otherwise Qt does it late
        lines = []
        for block in part.blocks:
            top = self._layout.blockBoundingRect(block).top()
            layout = block.layout()
            for index in range(layout.lineCount()):
                line = layout.lineAt(index)
                lines.append((top + line.y(), line))
        return lines

    def _first_page(self, part: _Part) -> int:
        return int(min(top for top, _line in self._lines(part)) // self._page_height)

    def _last_page(self, part: _Part) -> int:
        return int(max(top for top, _line in self._lines(part)) // self._page_height)

    def _move_to_next_page(self, part: _Part) -> Callable[[], None]:
        """Start a new page before ``part``; the returned function takes that back."""
        block, table = part.blocks[0], part.table
        cursor = QTextCursor(block)
        if table is None:
            block_format = block.blockFormat()
            block_format.setPageBreakPolicy(QTextFormat.PageBreakFlag.PageBreak_AlwaysBefore)
            cursor.setBlockFormat(block_format)
            block_format.setPageBreakPolicy(QTextFormat.PageBreakFlag.PageBreak_Auto)
            return lambda: cursor.setBlockFormat(block_format)
        row = table.cellAt(block.position()).row()
        if row == 0:
            table_format = table.format().toTableFormat()
            table_format.setPageBreakPolicy(QTextFormat.PageBreakFlag.PageBreak_AlwaysBefore)
            table.setFormat(table_format)
            table_format.setPageBreakPolicy(QTextFormat.PageBreakFlag.PageBreak_Auto)
            return lambda: table.setFormat(table_format)
        # Qt has no page break before a row, but it moves a row of which no line fits on the page.
        # An empty row without lines fills the page up to half a line. A page break before the
        # text of the cells instead moves the row by two pages.
        lines = self._lines(part)
        top = min(line_top for line_top, _line in lines)
        foot = (self._first_page(part) + 1) * self._page_height - self._margin
        height = foot - top - min(line.height() for _top, line in lines) / 2
        cursor.beginEditBlock()
        table.insertRows(row, 1)
        for column in range(table.columns()):
            cell = table.cellAt(row, column)
            cell.setFormat(_empty_cell_format())
            block_format = QTextBlockFormat()
            block_format.setLineHeight(
                height / self._scale, QTextBlockFormat.LineHeightTypes.FixedHeight.value
            )
            cell.firstCursorPosition().setBlockFormat(block_format)
        cursor.endEditBlock()
        return lambda: table.removeRows(row, 1)


def _empty_cell_format() -> QTextTableCellFormat:
    cell_format = QTextTableCellFormat()
    cell_format.setPadding(0)
    cell_format.setBorder(0)
    return cell_format


def _is_empty(part: _Part) -> bool:
    return not part.is_row and not part.blocks[0].text().strip()


def _parts(frame: QTextFrame) -> list[_Part]:
    """The parts of ``frame`` in the order of the document."""
    parts: list[_Part] = []
    position = frame.begin()
    while not position.atEnd():
        child = position.currentFrame()
        if isinstance(child, QTextTable):
            parts.extend(_table_parts(child))
        elif child is not None:
            parts.extend(_parts(child))
        else:
            parts.append(_paragraph(position.currentBlock()))
        position += 1
    return parts


def _paragraph(block: QTextBlock, table: QTextTable | None = None) -> _Part:
    return _Part((block,), block.blockFormat().headingLevel() > 0, table)


def _table_parts(table: QTextTable) -> list[_Part]:
    rows, columns = table.rows(), table.columns()
    if rows == columns == 1:
        blocks = _cell_blocks(table, 0, 0)
        return [_paragraph(blocks[0], table), *(_paragraph(block) for block in blocks[1:])]
    header_rows = table.format().toTableFormat().headerRowCount()
    if header_rows == 0 and rows > 1 and _is_bold_row(table, 0):
        header_rows = 1  # column names without a <thead>, which Qt does not count
    return [
        _Part(
            tuple(block for column in range(columns) for block in _cell_blocks(table, row, column)),
            is_title=row < header_rows,
            table=table,
            is_row=True,
        )
        for row in range(rows)
    ]


def _is_bold_row(table: QTextTable, row: int) -> bool:
    """Whether all text of ``row`` is bold, as in a row of ``<th>`` cells."""
    weights = []
    for column in range(table.columns()):
        for block in _cell_blocks(table, row, column):
            fragments = block.begin()
            while not fragments.atEnd():
                weights.append(fragments.fragment().charFormat().fontWeight())
                fragments += 1
    return bool(weights) and min(weights) >= QFont.Weight.DemiBold.value


def _cell_blocks(table: QTextTable, row: int, column: int) -> list[QTextBlock]:
    cell = table.cellAt(row, column)
    block, last = cell.firstCursorPosition().block(), cell.lastCursorPosition().block()
    blocks = [block]
    while block != last:
        block = block.next()
        blocks.append(block)
    return blocks


_keep_alive: list[QApplication] = []
