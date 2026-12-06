"""Draft: render the HTML report to PDF bytes with Qt (``QTextDocument`` and ``QPdfWriter``).

``QTextDocument`` understands only a subset of HTML and CSS 2.1 (no ``<details>``, no
``max-width``, no ``word-break``, no ``system-ui`` font), so the PDF is a plain rendering of
the same report content, not a pixel copy of the HTML. See ``docs/report.md``.

This module imports Qt, so it is imported lazily and only for PDF output. It needs no
display: without a running ``QGuiApplication`` it creates one (on Linux without ``DISPLAY`` or
``WAYLAND_DISPLAY``, on Qt's ``offscreen`` platform). Qt's ``offscreen`` platform on Windows
has no fonts, so it is not used there; a rendering without any font is refused, not written.
"""

from __future__ import annotations

import os
import sys

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QMarginsF
from PySide6.QtGui import (
    QFontDatabase,
    QGuiApplication,
    QPageLayout,
    QPageSize,
    QPdfWriter,
    QTextDocument,
)

__all__ = ["html_to_pdf_bytes"]

_MARGIN_MM = 15.0


def html_to_pdf_bytes(html: str, *, title: str = "mrFOUNDRY report") -> bytes:
    """Return the PDF (A4, portrait) of ``html``, rendered by ``QTextDocument``."""
    if QGuiApplication.instance() is None:
        headless = sys.platform.startswith("linux") and not (
            os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")
        )
        if headless:
            os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        _keep_alive.append(QGuiApplication(["mrf"]))
    if not QFontDatabase.families():
        raise RuntimeError("the PDF report needs fonts, and this Qt platform has none installed")
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    writer = QPdfWriter(buffer)
    writer.setPageSize(QPageSize(QPageSize.PageSizeId.A4))
    writer.setPageMargins(QMarginsF(*(_MARGIN_MM,) * 4), QPageLayout.Unit.Millimeter)
    writer.setTitle(title)
    writer.setCreator("mrFOUNDRY")
    document = QTextDocument()
    document.setHtml(html)
    document.print_(writer)
    buffer.close()
    data: QByteArray = buffer.data()
    return bytes(data.data())


_keep_alive: list[QGuiApplication] = []
