"""The offline user guide: the Markdown pages of ``docs/user`` in a window (Help menu).

The guide is shown with ``QTextBrowser`` (its own Markdown reader), so it needs no network
connection and no extra dependency. The pages live at ``docs/user`` in the repository; the
Windows bundle holds a copy at the same relative path under its resource root
(``installer/mrfoundry.spec``, ``datas``), as for ``docs/theory/refs.bib``.

Links are followed by the viewer itself, never by the system browser:

* a link to another ``.md`` page of the guide opens that page (with its heading, when the
  link names one: ``page.md#heading``); Back and Forward step through the pages seen;
* a link to a heading of the same page scrolls to it;
* a link to a file outside the guide directory (for example ``../desktop-app.md``, a
  reference page of the source repository) is not followed: the viewer says that the page is
  not part of the offline guide. Those reference pages link on to many more pages of the
  repository (measurements, the installer, the source code), so bundling them would bundle
  most of ``docs`` and still leave links that cannot be followed;
* a link with a scheme (``https:``, ``mailto:``, ...) is not opened either: the viewer says
  that it does not open links to the network.

Qt's Markdown reader takes an unescaped ``<name>`` in a paragraph for an HTML tag and drops the
text after it (and sometimes the next heading); the pages write ``<path>`` and ``<name>`` in
many places. So each page is read with raw HTML turned off (:func:`page_html`), which shows such
text as written, and handed to the browser as HTML.

A heading anchor of a link is the GitHub one (lower case, punctuation dropped, spaces turned
into hyphens), since the pages are written for GitHub; Qt's Markdown reader gives headings no
anchors of its own, so :func:`heading_anchor` computes them.
"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Literal
from urllib.parse import unquote, urlsplit

from PySide6.QtCore import QEvent, QUrl
from PySide6.QtGui import QTextBlock, QTextDocument
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

__all__ = [
    "USER_GUIDE_INDEX",
    "USER_GUIDE_RELATIVE_PATH",
    "GuideLink",
    "HelpViewer",
    "classify_link",
    "heading_anchor",
    "page_document",
    "page_html",
    "page_links",
    "user_guide_dir",
]

USER_GUIDE_RELATIVE_PATH: Final = Path("docs/user")
"""Location of the guide below the repository root or the bundle's resource root."""

USER_GUIDE_INDEX: Final = "README.md"
"""The page the guide opens at."""

_REPO_ROOT_PARENT_INDEX: Final = 5
"""This module is in ``packages/mrf-app/src/mrfoundry/app``; its fifth parent is the root."""

_PAGE_SUFFIX: Final = ".md"
_MARKDOWN_FEATURES: Final = (
    QTextDocument.MarkdownFeature.MarkdownDialectGitHub
    | QTextDocument.MarkdownFeature.MarkdownNoHTML
)
_ANCHOR_DROPPED = re.compile(r"[^\w\- ]")
_DEFAULT_SIZE_PX: Final = (820, 700)

LinkKind = Literal["page", "anchor", "outside", "network"]
"""``page``: a page of the guide. ``anchor``: a heading of the current page. ``outside``: a
file that is not a page of the guide. ``network``: a link with a scheme (not followed)."""


@dataclass(frozen=True)
class GuideLink:
    """Where a link of a guide page leads."""

    kind: LinkKind
    href: str
    """The link as written in the page."""
    path: Path | None = None
    """The resolved file of a ``page`` or ``outside`` link."""
    fragment: str = ""
    """The heading anchor after ``#``, if any."""


def user_guide_dir() -> Path:
    """Return the guide directory: in the bundle under its resource root, else the repo."""
    bundle_root = getattr(sys, "_MEIPASS", None)
    if getattr(sys, "frozen", False) and bundle_root is not None:
        return Path(bundle_root) / USER_GUIDE_RELATIVE_PATH
    root = Path(__file__).resolve().parents[_REPO_ROOT_PARENT_INDEX]
    return root / USER_GUIDE_RELATIVE_PATH


def classify_link(href: str, current_page: Path, guide_dir: Path) -> GuideLink:
    """Say where ``href``, a link of ``current_page``, leads (see the module docstring)."""
    parts = urlsplit(href)
    fragment = unquote(parts.fragment)
    # A one-letter scheme is a Windows drive ("C:/..."): a local file, not the network.
    is_drive = len(parts.scheme) == 1
    if parts.netloc or (parts.scheme and parts.scheme != "file" and not is_drive):
        return GuideLink("network", href)
    if parts.scheme:  # an absolute file link or path: never a page of the guide
        return GuideLink("outside", href, None, fragment)
    if not parts.path:
        return GuideLink("anchor", href, current_page, fragment)
    target = (current_page.parent / unquote(parts.path)).resolve()
    if target.suffix.lower() == _PAGE_SUFFIX and target.parent == guide_dir.resolve():
        return GuideLink("page", href, target, fragment)
    return GuideLink("outside", href, target, fragment)


def page_document(path: Path) -> QTextDocument:
    """Read a page of the guide into a document, raw HTML shown as text; raise ``OSError``."""
    document = QTextDocument()
    document.setMarkdown(path.read_text(encoding="utf-8"), _MARKDOWN_FEATURES)
    return document


def page_html(path: Path) -> str:
    """Return a page of the guide as HTML (see the module docstring); raise ``OSError``."""
    return page_document(path).toHtml()


def page_links(document: QTextDocument) -> list[str]:
    """Return the link targets of a loaded page, in order, without repeats."""
    links: list[str] = []
    block = document.begin()
    while block.isValid():
        iterator = block.begin()
        while not iterator.atEnd():
            fragment = iterator.fragment()
            href = fragment.charFormat().anchorHref() if fragment.isValid() else ""
            if href and href not in links:
                links.append(href)
            iterator += 1
        block = block.next()
    return links


def heading_anchor(text: str) -> str:
    """Return the GitHub anchor of a heading text (without the ``-1`` of a repeat)."""
    return _ANCHOR_DROPPED.sub("", text.strip().lower()).replace(" ", "-")


def _heading_blocks(document: QTextDocument) -> dict[str, QTextBlock]:
    """Return the heading blocks of a page by anchor; repeats get ``-1``, ``-2``, ..."""
    headings: dict[str, QTextBlock] = {}
    seen: dict[str, int] = {}
    block = document.begin()
    while block.isValid():
        if block.blockFormat().headingLevel() > 0:
            anchor = heading_anchor(block.text())
            count = seen.get(anchor, 0)
            seen[anchor] = count + 1
            headings[anchor if count == 0 else f"{anchor}-{count}"] = block
        block = block.next()
    return headings


_HTML_RESOURCE: Final = QTextDocument.ResourceType.HtmlResource.value


def _resource_type_value(resource_type: object) -> object:
    """Return the number of a resource type, given as a number or as the enum member."""
    return getattr(resource_type, "value", resource_type)


class _GuideBrowser(QTextBrowser):
    """A ``QTextBrowser`` that also scrolls to GitHub heading anchors."""

    def doSetSource(
        self,
        name: QUrl | str,
        resource_type: QTextDocument.ResourceType = QTextDocument.ResourceType.UnknownResource,
    ) -> None:
        super().doSetSource(name, resource_type)
        url = QUrl(name)
        if url.hasFragment():
            self.scroll_to_heading(url.fragment())

    def loadResource(self, resource_type: int, name: QUrl | str) -> Any:
        """Give a guide page (``.md``, asked for as HTML) as HTML; other resources as Qt does."""
        url = QUrl(name)
        path = Path(url.toLocalFile()) if url.isLocalFile() else None
        if (
            path is not None
            and path.suffix.lower() == _PAGE_SUFFIX
            and _resource_type_value(resource_type) == _HTML_RESOURCE
        ):
            try:
                return page_html(path)
            except OSError:
                return ""
        return super().loadResource(resource_type, name)

    def scroll_to_heading(self, anchor: str) -> bool:
        """Scroll the heading with this anchor to the top; return whether it was found."""
        block = _heading_blocks(self.document()).get(anchor)
        if block is None:
            return False
        top = self.document().documentLayout().blockBoundingRect(block).top()
        self.verticalScrollBar().setValue(int(top))
        return True


class HelpViewer(QWidget):
    """The window of the offline user guide."""

    def __init__(self, guide_dir: Path, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.guide_dir = guide_dir
        self.browser = _GuideBrowser(self)
        self.browser.setOpenLinks(False)  # every link goes through follow_link
        self.browser.setOpenExternalLinks(False)
        self.browser.setSearchPaths([str(guide_dir)])
        self.browser.anchorClicked.connect(self.follow_link)
        self.back_button = QPushButton(self)
        self.back_button.clicked.connect(self.browser.backward)
        self.back_button.setEnabled(False)
        self.browser.backwardAvailable.connect(self.back_button.setEnabled)
        self.forward_button = QPushButton(self)
        self.forward_button.clicked.connect(self.browser.forward)
        self.forward_button.setEnabled(False)
        self.browser.forwardAvailable.connect(self.forward_button.setEnabled)
        self.contents_button = QPushButton(self)
        self.contents_button.clicked.connect(self.show_index)
        self._notice_link: GuideLink | None = None
        self.notice_label = QLabel(self)
        self.notice_label.setWordWrap(True)
        self.notice_label.hide()
        self.browser.sourceChanged.connect(lambda _url: self.clear_notice())

        buttons = QHBoxLayout()
        buttons.addWidget(self.back_button)
        buttons.addWidget(self.forward_button)
        buttons.addWidget(self.contents_button)
        buttons.addStretch(1)
        layout = QVBoxLayout(self)
        layout.addLayout(buttons)
        layout.addWidget(self.browser, 1)
        layout.addWidget(self.notice_label)
        self.resize(*_DEFAULT_SIZE_PX)
        self.retranslate_ui()
        self.show_index()

    @property
    def current_page(self) -> Path:
        """The file of the page shown."""
        return Path(self.browser.source().toLocalFile())

    def show_index(self) -> None:
        """Show the first page of the guide."""
        self.show_page(self.guide_dir / USER_GUIDE_INDEX)

    def show_page(self, path: Path, fragment: str = "") -> None:
        """Show a page of the guide, scrolled to the heading ``fragment`` when given."""
        url = QUrl.fromLocalFile(str(path))
        if fragment:
            url.setFragment(fragment)
        self.browser.setSource(url, QTextDocument.ResourceType.HtmlResource)

    def follow_link(self, url: QUrl) -> None:
        """Follow a link of the page shown, or say why it is not followed."""
        link = classify_link(url.toString(), self.current_page, self.guide_dir)
        if link.kind == "anchor":
            self.clear_notice()
            if link.fragment:
                self.browser.scroll_to_heading(link.fragment)
        elif link.kind == "page" and link.path is not None and link.path.is_file():
            self.show_page(link.path, link.fragment)
        else:
            self.show_notice(link)

    def notice_text(self, link: GuideLink) -> str:
        """Return why ``link`` is not followed, in the current language."""
        if link.kind == "page":
            return self.tr("This page of the user guide is missing: {target}").format(
                target=link.href
            )
        if link.kind == "outside":
            return self.tr(
                "This page is not part of the offline user guide: {target}. It is in the "
                "documentation of the source code."
            ).format(target=link.href)
        return self.tr("The user guide does not open links to the network: {target}").format(
            target=link.href
        )

    def show_notice(self, link: GuideLink) -> None:
        """Show why a link was not followed, below the page."""
        self._notice_link = link
        self.notice_label.setText(self.notice_text(link))
        self.notice_label.show()

    def clear_notice(self) -> None:
        """Hide the notice of the last link."""
        self._notice_link = None
        self.notice_label.clear()
        self.notice_label.hide()

    def changeEvent(self, event: QEvent) -> None:
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)

    def retranslate_ui(self) -> None:
        """Set every user-visible string in the current language."""
        self.setWindowTitle(self.tr("User guide"))
        self.back_button.setText(self.tr("&Back"))
        self.forward_button.setText(self.tr("&Forward"))
        self.contents_button.setText(self.tr("&Contents"))
        if self._notice_link is not None:
            self.notice_label.setText(self.notice_text(self._notice_link))
