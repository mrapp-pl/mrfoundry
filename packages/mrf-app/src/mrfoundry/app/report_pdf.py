"""Draft: render the HTML report to PDF bytes with Qt (``QTextDocument`` and ``QPdfWriter``).

``QTextDocument`` understands only a subset of HTML and CSS 2.1 (no ``<details>``, no
``max-width``, no ``word-break``, no ``system-ui`` font), so the PDF is a plain rendering of
the same report content, not a pixel copy of the HTML. See ``docs/report.md``.

This module imports Qt, so it is imported lazily and only for PDF output. It needs no
display: it reuses the running Qt application (``QCoreApplication.instance()``); without one it
creates a ``QApplication``, the type the desktop app and the tests use, so a PDF written first
never leaves a ``QGuiApplication`` behind that a later ``QApplication`` user would trip over
(Qt allows one application per process). On Linux without ``DISPLAY`` or ``WAYLAND_DISPLAY``
it runs on Qt's ``offscreen`` platform. Qt's ``offscreen`` platform on Windows has no fonts,
so it is not used there; a rendering without any font is refused, not written.
"""

from __future__ import annotations

import os
import sys

from PySide6.QtCore import QBuffer, QByteArray, QCoreApplication, QIODevice, QMarginsF
from PySide6.QtGui import (
    QFontDatabase,
    QPageLayout,
    QPageSize,
    QPdfWriter,
    QTextDocument,
)
from PySide6.QtWidgets import QApplication

from mrfoundry.app.report_export import PdfFontsMissingError

__all__ = ["html_to_pdf_bytes"]

_MARGIN_MM = 15.0
_DEFAULT_TITLE = "mrFOUNDRY report"


def html_to_pdf_bytes(html: str, *, title: str | None = None) -> bytes:
    """Return the PDF (A4, portrait) of ``html``, rendered by ``QTextDocument``.

    The PDF's document title is ``title`` when given; otherwise the ``<title>`` of ``html``
    (the HTML report's "<project name> - mrFOUNDRY report"), so the PDF and the HTML report
    carry the same title; "mrFOUNDRY report" only when ``html`` has no title.
    """
    if QCoreApplication.instance() is None:
        headless = sys.platform.startswith("linux") and not (
            os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")
        )
        if headless:
            os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        _keep_alive.append(QApplication(["mrf"]))
    if not QFontDatabase.families():
        raise PdfFontsMissingError(
            "the PDF report needs fonts, and this Qt platform has none installed"
        )
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    writer = QPdfWriter(buffer)
    writer.setPageSize(QPageSize(QPageSize.PageSizeId.A4))
    writer.setPageMargins(QMarginsF(*(_MARGIN_MM,) * 4), QPageLayout.Unit.Millimeter)
    document = QTextDocument()
    document.setHtml(html)
    if title is None:
        title = document.metaInformation(QTextDocument.MetaInformation.DocumentTitle)
        title = title or _DEFAULT_TITLE
    writer.setTitle(title)
    writer.setCreator("mrFOUNDRY")
    document.print_(writer)
    buffer.close()
    data: QByteArray = buffer.data()
    return bytes(data.data())


_keep_alive: list[QApplication] = []
