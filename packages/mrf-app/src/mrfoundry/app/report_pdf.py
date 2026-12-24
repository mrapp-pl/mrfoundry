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
    QTextDocument,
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


_keep_alive: list[QApplication] = []
