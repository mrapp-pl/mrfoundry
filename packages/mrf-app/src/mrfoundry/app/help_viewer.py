"""The offline user guide: Help > User guide shows ``docs/user/*.md`` in a window.

The pages are Markdown, rendered by ``QTextBrowser`` (no network, no extra dependency). The
viewer follows a link only to another page of the guide. A link that leaves ``docs/user/``
(for example ``../desktop-app.md``, a reference page for developers) is shown as not
available offline, and a link to the network is never opened: the viewer shows its address
instead. The guide folder is ``docs/user`` in the repository; the Windows bundle holds a copy
at the same relative path under its resource root (``installer/mrfoundry.spec``, ``datas``).
"""

import re
import sys
from collections.abc import Callable
from enum import Enum
from pathlib import Path
from typing import Final

from PySide6.QtCore import QEvent, QPoint, QRect, QSize, Qt, QUrl, Signal
from PySide6.QtGui import QKeySequence, QShortcut, QTextCharFormat, QTextCursor, QTextDocument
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
    "add_heading_anchors",
    "classify_link",
    "escape_angle_brackets",
    "heading_slug",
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
# Room for the window frame when the size is limited to the screen: the borders left and right,
# and the title bar with the lower border. The frame's own size is not known until the window
# is shown.
_FRAME_SIZE_PX: Final = (16, 40)
# Heading anchors as GitHub makes them: lower case, punctuation dropped, spaces to hyphens.
_SLUG_DROP_RE: Final = re.compile(r"[^\w\- ]")
_FENCE_RE: Final = re.compile(r"^ {0,3}(`{3,}|~{3,})")
_FENCE_CLOSE_RE: Final = re.compile(r"^ {0,3}(`{3,}|~{3,})[ \t]*$")
# A ``<`` after an even number of backslashes (none included) is not escaped yet.
_UNESCAPED_LT_RE: Final = re.compile(r"(?<!\\)((?:\\\\)*)<")
_BACKTICKS_RE: Final = re.compile(r"`+")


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
    # A path the system cannot resolve or check (for example one with an embedded NUL) is a
    # page the guide does not have: the viewer shows the usual notice instead of raising.
    try:
        target = Path(resolved.toLocalFile()).resolve()
        if not target.is_relative_to(guide_dir.resolve()):
            return LinkKind.OUTSIDE, resolved
        is_page = target.suffix.lower() == _PAGE_SUFFIX and target.is_file()
    except (OSError, ValueError):
        return LinkKind.MISSING, resolved
    if not is_page:
        return LinkKind.MISSING, resolved
    return LinkKind.PAGE, resolved


def escape_angle_brackets(markdown: str) -> str:
    """Return ``markdown`` with every ``<`` outside code escaped as ``\\<``.

    The guide writes placeholders such as ``"Log file: <path>"`` in running text. Qt's
    Markdown import reads them as HTML tags and drops the rest of the page, so the viewer
    escapes them. Fenced code blocks and code spans (which may wrap to the next line of a
    paragraph) are left as they are: a backslash would show there. A ``<`` that is already
    escaped stays as it is, and a fence closes only on a line that holds nothing but the
    fence characters and optional whitespace, as in CommonMark.
    """
    out: list[str] = []
    prose: list[str] = []  # lines of the current run outside fenced code

    def flush_prose() -> None:
        out.append(_escape_outside_code_spans("".join(prose)))
        prose.clear()

    fence: str | None = None
    for line in markdown.splitlines(keepends=True):
        match = _FENCE_RE.match(line)
        if fence is None and match:
            flush_prose()
            fence = match.group(1)
            out.append(line)
        elif fence is not None:
            out.append(line)
            closing = _FENCE_CLOSE_RE.match(line.rstrip("\r\n"))
            if closing and closing.group(1)[0] == fence[0] and len(closing.group(1)) >= len(fence):
                fence = None
        else:
            prose.append(line)
    flush_prose()
    return "".join(out)


def _escape_outside_code_spans(text: str) -> str:
    """Escape ``<`` in ``text`` except inside code spans (a backtick run closed by an equal one).

    A ``<`` that a backslash already escapes is left alone.

    A run with no equal closing run before the end of its paragraph is literal text, as in
    CommonMark.
    """
    pieces: list[str] = []
    position = 0
    while True:
        opening = _BACKTICKS_RE.search(text, position)
        if opening is None:
            break
        paragraph_end = text.find("\n\n", opening.end())
        limit = len(text) if paragraph_end < 0 else paragraph_end
        closing = None
        for candidate in _BACKTICKS_RE.finditer(text, opening.end(), limit):
            if len(candidate.group()) == len(opening.group()):
                closing = candidate
                break
        if closing is None:
            pieces.append(_escape_lt(text[position : opening.end()]))
            position = opening.end()
            continue
        pieces.append(_escape_lt(text[position : opening.start()]))
        pieces.append(text[opening.start() : closing.end()])
        position = closing.end()
    pieces.append(_escape_lt(text[position:]))
    return "".join(pieces)


def _escape_lt(text: str) -> str:
    """Escape every ``<`` in ``text`` that no backslash escapes yet."""
    return _UNESCAPED_LT_RE.sub(r"\1\\<", text)


class _GuideBrowser(QTextBrowser):
    """A ``QTextBrowser`` that loads guide pages through :func:`escape_angle_brackets`.

    It also opens no page file that is gone. Only a clicked link is checked before the
    viewer calls ``setSource``; a page file can disappear while the window is open (the
    install folder was updated, the guide folder renamed). ``setSource`` and ``home`` pass
    through ``doSetSource``, which ``backward`` and ``forward`` skip, so those two are
    checked as well. A page that is gone keeps the page shown and emits
    :attr:`page_missing` instead of showing an empty page.
    """

    page_missing = Signal(object, QUrl)
    """A page to be shown is not a page of the guide (any more): its :class:`LinkKind`, URL."""

    def __init__(self, guide_dir: Path) -> None:
        super().__init__()
        self.guide_dir = guide_dir

    def _refuse_missing(self, url: QUrl) -> bool:
        """Emit :attr:`page_missing` and return ``True`` when ``url`` is not a guide page."""
        if not url.isLocalFile():
            return False
        kind, _resolved = classify_link(QUrl(), url, self.guide_dir)
        if kind is LinkKind.PAGE:
            return False
        self.page_missing.emit(kind, url)
        return True

    def doSetSource(
        self,
        name: QUrl | str,
        resource_type: QTextDocument.ResourceType = QTextDocument.ResourceType.UnknownResource,
    ) -> None:
        """Show ``name`` unless it is a guide page that is gone (``setSource``, ``home``)."""
        if not self._refuse_missing(QUrl(name)):
            super().doSetSource(name, resource_type)

    def backward(self) -> None:
        """Show the previous page unless its file is gone."""
        if self.isBackwardAvailable() and self._refuse_missing(self.historyUrl(-1)):
            return
        super().backward()

    def forward(self) -> None:
        """Show the next page unless its file is gone."""
        if self.isForwardAvailable() and self._refuse_missing(self.historyUrl(1)):
            return
        super().forward()

    def loadResource(self, resource_type: int, name: QUrl | str) -> object:
        """Return a Markdown page with its placeholders escaped; other resources as Qt does."""
        url = QUrl(name)
        if resource_type == QTextDocument.ResourceType.MarkdownResource.value and url.isLocalFile():
            try:
                text = Path(url.toLocalFile()).read_text(encoding="utf-8")
            except (OSError, ValueError):  # ValueError: not UTF-8, or a NUL in the path
                return None
            return escape_angle_brackets(text)
        return super().loadResource(resource_type, name)


def heading_slug(heading: str) -> str:
    """Return the anchor of a Markdown heading the way GitHub makes it (``#the-anchor``)."""
    return _SLUG_DROP_RE.sub("", heading.strip().lower()).replace(" ", "-")


def add_heading_anchors(document: QTextDocument) -> None:
    """Give every heading of ``document`` its GitHub anchor name (calling it again is harmless).

    Qt's Markdown import makes no anchors for headings, so a link such as
    ``troubleshooting.md#analysis`` would otherwise open the page at its top. A repeated
    heading gets ``-1``, ``-2`` ... as on GitHub. ``QTextBrowser`` reuses one document for
    every page, so this runs on every page change.

    The whole page is laid out first. Qt lays out a long page in steps, and a format change
    that comes before the last step leaves paragraphs below it with a height of 0: they are
    not drawn until the window is resized.
    """
    document.documentLayout().documentSize()  # asking for the size finishes the layout
    seen: dict[str, int] = {}
    block = document.begin()
    while block.isValid():
        text = block.text()
        if block.blockFormat().headingLevel() > 0 and text.strip():
            slug = heading_slug(text)
            count = seen.get(slug, 0)
            seen[slug] = count + 1
            anchor_format = QTextCharFormat()
            anchor_format.setAnchor(True)
            anchor_format.setAnchorNames([slug if count == 0 else f"{slug}-{count}"])
            cursor = QTextCursor(block)
            cursor.movePosition(
                QTextCursor.MoveOperation.NextCharacter, QTextCursor.MoveMode.KeepAnchor
            )
            cursor.mergeCharFormat(anchor_format)
        block = block.next()


def markdown_links(markdown: str) -> list[str]:
    """Return the link targets of a Markdown text, in order, as ``QTextDocument`` reads them."""
    document = QTextDocument()
    document.setMarkdown(escape_angle_brackets(markdown))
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
        self.back_button = QPushButton()
        self.forward_button = QPushButton()
        self.home_button = QPushButton()
        self.browser = _GuideBrowser(guide_dir)
        self.browser.setOpenLinks(False)  # every link goes through open_link
        self.browser.setOpenExternalLinks(False)
        self.link_notice = QLabel()
        self.link_notice.setWordWrap(True)
        # Selectable by keyboard as well, so that a keyboard-only user can copy the address
        # the notice asks them to copy. Qt gives such a label click focus only, so the notice
        # takes Tab focus while it shows something (see _show_notice) and none while empty.
        self.link_notice.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
            | Qt.TextInteractionFlag.TextSelectableByKeyboard
        )
        self.link_notice.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        self.back_button.setEnabled(False)
        self.forward_button.setEnabled(False)
        self.back_button.clicked.connect(self.browser.backward)
        self.forward_button.clicked.connect(self.browser.forward)
        self.home_button.clicked.connect(self.show_index)
        self.browser.backwardAvailable.connect(self.back_button.setEnabled)
        self.browser.forwardAvailable.connect(self.forward_button.setEnabled)
        self.browser.anchorClicked.connect(self.open_link)
        self.browser.sourceChanged.connect(self._page_shown)
        self.browser.page_missing.connect(self._page_missing)
        # Window-wide keys: they work whichever widget of the window has the focus (a button,
        # the notice), not only the text browser. Backspace is deliberately not bound.
        self.close_shortcut = self._window_shortcut(QKeySequence(Qt.Key.Key_Escape), self.close)
        self.back_shortcut = self._window_shortcut(
            QKeySequence(Qt.KeyboardModifier.AltModifier | Qt.Key.Key_Left), self._go_back
        )
        self.forward_shortcut = self._window_shortcut(
            QKeySequence(Qt.KeyboardModifier.AltModifier | Qt.Key.Key_Right), self._go_forward
        )
        self._notice: tuple[LinkKind, QUrl] | None = None

        buttons = QHBoxLayout()
        buttons.addWidget(self.back_button)
        buttons.addWidget(self.forward_button)
        buttons.addWidget(self.home_button)
        buttons.addStretch(1)
        layout = QVBoxLayout(self)
        layout.addLayout(buttons)
        layout.addWidget(self.browser, 1)
        layout.addWidget(self.link_notice)
        self._fit_to_screen()
        self.retranslate_ui()

    def _fit_to_screen(self) -> None:
        """Set the default size, or less where the screen has no room, and center on the parent.

        Qt centers only dialogs on their parent. Without a position of its own this window could
        open on another screen than the one it was fitted to, or reach below its lower edge.
        """
        parent = self.parentWidget()
        available = (parent or self).screen().availableGeometry()
        frame = QSize(*_FRAME_SIZE_PX)
        size = QSize(*_DEFAULT_SIZE_PX).boundedTo(available.size() - frame)
        self.resize(size)
        if parent is None:
            return
        outer = QRect(QPoint(0, 0), size + frame)
        outer.moveCenter(parent.window().frameGeometry().center())
        outer.moveRight(min(outer.right(), available.right()))
        outer.moveBottom(min(outer.bottom(), available.bottom()))
        outer.moveLeft(max(outer.left(), available.left()))
        outer.moveTop(max(outer.top(), available.top()))
        self.move(outer.topLeft())

    def _window_shortcut(self, keys: QKeySequence, slot: Callable[[], object]) -> QShortcut:
        shortcut = QShortcut(keys, self)
        shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
        shortcut.activated.connect(slot)
        return shortcut

    def _go_back(self) -> None:
        """Show the previous page; do nothing on the first page of the history."""
        if self.browser.isBackwardAvailable():
            self.browser.backward()

    def _go_forward(self) -> None:
        """Show the next page; do nothing on the last page of the history."""
        if self.browser.isForwardAvailable():
            self.browser.forward()

    @property
    def guide_dir(self) -> Path:
        """The guide folder."""
        return self.browser.guide_dir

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
            self._scroll_to_fragment(resolved)
            return
        self._notice = (kind, link)
        self._show_notice()

    def _page_missing(self, kind: LinkKind, url: QUrl) -> None:
        """Say why the page ``url`` (Contents, Back or Forward) is not shown; keep the page."""
        self._notice = (kind, url)
        self._show_notice()

    def _page_shown(self, url: QUrl) -> None:
        """Anchor the headings of the new page, go to the place in ``url``, drop the notice."""
        self._notice = None
        self.link_notice.clear()
        self.link_notice.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._scroll_to_fragment(url)

    def _scroll_to_fragment(self, url: QUrl) -> None:
        add_heading_anchors(self.browser.document())
        if url.hasFragment() and url.fragment():
            self.browser.scrollToAnchor(url.fragment())

    def _show_notice(self) -> None:
        """Show why the last link or page was not shown, in the current language."""
        if self._notice is None:
            return
        kind, link = self._notice
        if kind is LinkKind.EXTERNAL:
            text = self.tr(
                "This link leads to {address}, which is not part of the offline user guide. "
                "The guide does not open it; copy the address into a web browser to see it."
            )
        elif kind is LinkKind.OUTSIDE:
            text = self.tr(
                "This link leads to {address}, a page outside the user guide. It is not "
                "available offline."
            )
        else:
            text = self.tr("This page of the user guide is missing: {address}")
        self.link_notice.setText(text.format(address=link.toString()))
        self.link_notice.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def retranslate_ui(self) -> None:
        """Set every visible text in the current language."""
        self.setWindowTitle(self.tr("User guide"))
        # The mnemonics must not repeat a letter within this window in any language.
        self.back_button.setText(self.tr("&Back"))
        self.forward_button.setText(self.tr("&Forward"))
        self.home_button.setText(self.tr("&Contents"))
        self._show_notice()

    def changeEvent(self, event: QEvent) -> None:
        """Retranslate when the application language changes."""
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)
