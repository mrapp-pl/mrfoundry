"""The offline user guide: Help > User guide shows ``docs/user/*.md`` in a window.

The pages are Markdown, rendered by ``QTextBrowser`` (no network, no extra dependency). The
viewer follows a link only to another page of the guide. A link that leaves ``docs/user/``
(for example ``../desktop-app.md``, a reference page for developers) is shown as not
available offline, and a link to the network is never opened: the viewer shows its address
instead. The guide folder is ``docs/user`` in the repository; the Windows bundle holds a copy
at the same relative path under its resource root (``installer/mrfoundry.spec``, ``datas``).
"""

import sys
from enum import Enum
from pathlib import Path
from typing import Final

from PySide6.QtCore import QEvent, Qt, QUrl
from PySide6.QtGui import QTextDocument
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

__all__ = [
    "USER_GUIDE_INDEX_NAME",
    "USER_GUIDE_RELATIVE_PATH",
    "HelpViewer",
    "LinkKind",
    "classify_link",
    "markdown_links",
    "user_guide_dir",
    "user_guide_index",
]

USER_GUIDE_RELATIVE_PATH: Final = Path("docs/user")
"""Location of the guide below the repository root or the bundle's resource root."""

USER_GUIDE_INDEX_NAME: Final = "README.md"
"""The page the viewer opens first."""

_PAGE_SUFFIX: Final = ".md"
_LOCAL_SCHEMES: Final = frozenset({"", "file"})
# This file is packages/mrf-app/src/mrfoundry/app/help_viewer.py: parents[5] is the repo root.
_REPO_ROOT_PARENT_INDEX: Final = 5
_DEFAULT_SIZE_PX: Final = (820, 640)


def user_guide_dir() -> Path:
    """Return the guide folder: in the bundle under its resource root, else in the repo."""
    bundle_root = getattr(sys, "_MEIPASS", None)
    if getattr(sys, "frozen", False) and bundle_root is not None:
        return Path(bundle_root) / USER_GUIDE_RELATIVE_PATH
    root = Path(__file__).resolve().parents[_REPO_ROOT_PARENT_INDEX]
    return root / USER_GUIDE_RELATIVE_PATH


def user_guide_index() -> Path:
    """Return the path of the guide's first page (it may be missing)."""
    return user_guide_dir() / USER_GUIDE_INDEX_NAME


class LinkKind(Enum):
    """Where a link of a guide page leads."""

    PAGE = "page"
    """Another page of the guide (or a place on the same page): the viewer opens it."""
    OUTSIDE = "outside"
    """A local file outside the guide folder: not available offline."""
    MISSING = "missing"
    """A page of the guide folder that does not exist."""
    EXTERNAL = "external"
    """An address on the network (``https:``, ``mailto:`` ...): never opened."""


def classify_link(current: QUrl, link: QUrl, guide_dir: Path) -> tuple[LinkKind, QUrl]:
    """Classify ``link`` of the page ``current``; return the kind and the resolved URL."""
    resolved = current.resolved(link)
    if resolved.scheme() not in _LOCAL_SCHEMES or not resolved.isLocalFile():
        return LinkKind.EXTERNAL, link
    target = Path(resolved.toLocalFile()).resolve()
    if not target.is_relative_to(guide_dir.resolve()):
        return LinkKind.OUTSIDE, resolved
    if target.suffix.lower() != _PAGE_SUFFIX or not target.is_file():
        return LinkKind.MISSING, resolved
    return LinkKind.PAGE, resolved


def markdown_links(markdown: str) -> list[str]:
    """Return the link targets of a Markdown text, in order, as ``QTextDocument`` reads them."""
    document = QTextDocument()
    document.setMarkdown(markdown)
    links: list[str] = []
    block = document.begin()
    while block.isValid():
        fragments = block.begin()
        while not fragments.atEnd():
            char_format = fragments.fragment().charFormat()
            if char_format.isAnchor() and char_format.anchorHref():
                links.append(char_format.anchorHref())
            fragments += 1
        block = block.next()
    return links


class HelpViewer(QWidget):
    """A window that shows the guide and follows the links between its pages."""

    def __init__(self, guide_dir: Path, parent: QWidget | None = None) -> None:
        super().__init__(parent, Qt.WindowType.Window)
        self.guide_dir = guide_dir
        self.back_button = QPushButton()
        self.forward_button = QPushButton()
        self.home_button = QPushButton()
        self.browser = QTextBrowser()
        self.browser.setOpenLinks(False)  # every link goes through open_link
        self.browser.setOpenExternalLinks(False)
        self.link_notice = QLabel()
        self.link_notice.setWordWrap(True)
        self.link_notice.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        self.back_button.setEnabled(False)
        self.forward_button.setEnabled(False)
        self.back_button.clicked.connect(self.browser.backward)
        self.forward_button.clicked.connect(self.browser.forward)
        self.home_button.clicked.connect(self.show_index)
        self.browser.backwardAvailable.connect(self.back_button.setEnabled)
        self.browser.forwardAvailable.connect(self.forward_button.setEnabled)
        self.browser.anchorClicked.connect(self.open_link)
        self.browser.sourceChanged.connect(lambda _url: self.link_notice.clear())

        buttons = QHBoxLayout()
        buttons.addWidget(self.back_button)
        buttons.addWidget(self.forward_button)
        buttons.addWidget(self.home_button)
        buttons.addStretch(1)
        layout = QVBoxLayout(self)
        layout.addLayout(buttons)
        layout.addWidget(self.browser, 1)
        layout.addWidget(self.link_notice)
        self.resize(*_DEFAULT_SIZE_PX)
        self.retranslate_ui()

    @property
    def index_path(self) -> Path:
        """The guide's first page."""
        return self.guide_dir / USER_GUIDE_INDEX_NAME

    def show_index(self) -> None:
        """Show the guide's first page."""
        self.browser.setSource(QUrl.fromLocalFile(str(self.index_path)))

    def current_page(self) -> Path | None:
        """Return the file of the page shown, or ``None`` before the first page."""
        source = self.browser.source()
        return Path(source.toLocalFile()) if source.isLocalFile() else None

    def open_link(self, link: QUrl) -> None:
        """Follow ``link`` when it leads to a page of the guide; otherwise say why not."""
        kind, resolved = classify_link(self.browser.source(), link, self.guide_dir)
        if kind is LinkKind.PAGE:
            self.browser.setSource(resolved)
            return
        if kind is LinkKind.EXTERNAL:
            text = self.tr(
                "This link leads to {address}. The guide does not open network addresses; "
                "copy the address into a web browser to see it."
            )
        elif kind is LinkKind.OUTSIDE:
            text = self.tr(
                "This link leads to {address}, a page outside the user guide. It is not "
                "available offline."
            )
        else:
            text = self.tr("This page of the user guide is missing: {address}")
        self.link_notice.setText(text.format(address=link.toString()))

    def retranslate_ui(self) -> None:
        """Set every visible text in the current language."""
        self.setWindowTitle(self.tr("User guide"))
        self.back_button.setText(self.tr("Back"))
        self.forward_button.setText(self.tr("Forward"))
        self.home_button.setText(self.tr("Contents"))

    def changeEvent(self, event: QEvent) -> None:
        """Retranslate when the application language changes."""
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)
