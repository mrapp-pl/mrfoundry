"""The offline user guide window: pages, links between them, links it does not follow."""

import errno
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from mrfoundry.app.help_viewer import (
    USER_GUIDE_INDEX_NAME,
    USER_GUIDE_RELATIVE_PATH,
    user_guide_dir,
    user_guide_index,
)

if TYPE_CHECKING:
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication, QWidget

    from mrfoundry.app.help_viewer import HelpViewer

pytestmark = pytest.mark.gui

_REPO_GUIDE = Path(__file__).resolve().parents[3] / USER_GUIDE_RELATIVE_PATH


@pytest.fixture
def viewer(
    qapp: "QApplication", dispose_window: Callable[["QApplication", "QWidget"], None]
) -> Iterator["HelpViewer"]:
    from mrfoundry.app.help_viewer import HelpViewer

    help_viewer = HelpViewer(user_guide_dir())
    help_viewer.show_index()
    help_viewer.show()
    qapp.processEvents()
    yield help_viewer
    dispose_window(qapp, help_viewer)


def _click(viewer: "HelpViewer", href: str) -> None:
    """Click a link the way ``QTextBrowser`` reports it: its ``anchorClicked`` signal."""
    from PySide6.QtCore import QUrl

    viewer.browser.anchorClicked.emit(QUrl(href))


def _first_line(viewer: "HelpViewer") -> str:
    return viewer.browser.toPlainText().splitlines()[0]


def test_the_guide_is_found_in_a_source_checkout() -> None:
    assert user_guide_dir() == _REPO_GUIDE
    assert user_guide_index() == _REPO_GUIDE / USER_GUIDE_INDEX_NAME
    assert user_guide_index().is_file()


def test_the_guide_is_found_in_the_frozen_bundle(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    assert user_guide_dir() == tmp_path / "docs" / "user"
    assert user_guide_index() == tmp_path / "docs" / "user" / "README.md"


def test_the_guide_opens_at_its_index_and_follows_a_link(viewer: "HelpViewer") -> None:
    assert viewer.current_page() == _REPO_GUIDE / "README.md"
    assert _first_line(viewer) == "User guide"
    assert not viewer.back_button.isEnabled()

    _click(viewer, "getting-started.md")

    assert viewer.current_page() == _REPO_GUIDE / "getting-started.md"
    assert _first_line(viewer) == "Getting started: your first session"
    assert viewer.link_notice.text() == ""
    assert viewer.back_button.isEnabled()


@pytest.mark.parametrize(
    ("available_px", "expected_px"),
    [
        ((1920, 1040), (820, 640)),
        ((836, 680), (820, 640)),  # the default size just fits with the window frame
        ((1092, 574), (820, 534)),  # 1366 x 768 at 125 %, less a taskbar of 40
        ((700, 1040), (684, 640)),
        ((640, 480), (624, 440)),
    ],
)
def test_the_window_opens_no_larger_than_the_screen_of_its_parent(
    qapp: "QApplication",
    monkeypatch: pytest.MonkeyPatch,
    available_px: tuple[int, int],
    expected_px: tuple[int, int],
    dispose_window: Callable[["QApplication", "QWidget"], None],
) -> None:
    from PySide6.QtCore import QRect
    from PySide6.QtWidgets import QWidget

    from mrfoundry.app.help_viewer import HelpViewer

    class Screen:
        def availableGeometry(self) -> QRect:
            return QRect(0, 0, *available_px)

    parent = QWidget()
    monkeypatch.setattr(parent, "screen", Screen)
    help_viewer = HelpViewer(user_guide_dir(), parent)
    try:
        assert help_viewer.size().toTuple() == expected_px
        # No minimum of the content makes the window larger than that.
        minimum = help_viewer.minimumSizeHint()
        assert minimum.width() <= expected_px[0]
        assert minimum.height() <= expected_px[1]
    finally:
        monkeypatch.undo()  # before the parent is deleted, not on a deleted object
        dispose_window(qapp, help_viewer)
        dispose_window(qapp, parent)


@pytest.mark.parametrize(
    ("parent_px", "expected_px"),
    [
        ((2100, 150, 900, 600), (2132, 110)),  # centered
        ((2300, 500, 900, 600), (2184, 160)),  # beyond the right and the lower edge
        ((1900, 50, 400, 300), (2000, 100)),  # beyond the left and the upper edge
        ((2200, 700, 600, 100), (2082, 160)),  # below the lower edge
        ((2200, 350, 600, 100), (2082, 100)),  # above the upper edge
    ],
)
def test_the_window_opens_over_its_parent_and_within_the_screen(
    qapp: "QApplication",
    monkeypatch: pytest.MonkeyPatch,
    parent_px: tuple[int, int, int, int],
    expected_px: tuple[int, int],
    dispose_window: Callable[["QApplication", "QWidget"], None],
) -> None:
    """The screen of the parent is right of another one, with a taskbar at its upper edge."""
    from PySide6.QtCore import QPoint, QRect, QSize
    from PySide6.QtWidgets import QWidget

    from mrfoundry.app.help_viewer import HelpViewer

    available = QRect(2000, 100, 1020, 740)

    class Screen:
        def availableGeometry(self) -> QRect:
            return QRect(available)

    parent = QWidget()
    parent.setGeometry(*parent_px)
    monkeypatch.setattr(parent, "screen", Screen)
    help_viewer = HelpViewer(user_guide_dir(), parent)
    try:
        assert help_viewer.pos() == QPoint(*expected_px)
        room_for_frame = QSize(16, 40)
        assert available.contains(QRect(help_viewer.pos(), help_viewer.size() + room_for_frame))
    finally:
        monkeypatch.undo()  # before the parent is deleted, not on a deleted object
        dispose_window(qapp, help_viewer)
        dispose_window(qapp, parent)


def test_back_and_contents_return_to_the_index(viewer: "HelpViewer") -> None:
    _click(viewer, "troubleshooting.md")
    viewer.back_button.click()
    assert viewer.current_page() == _REPO_GUIDE / "README.md"
    assert viewer.forward_button.isEnabled()
    viewer.forward_button.click()
    assert viewer.current_page() == _REPO_GUIDE / "troubleshooting.md"
    viewer.home_button.click()
    assert viewer.current_page() == _REPO_GUIDE / "README.md"


def test_the_browser_itself_follows_no_link(viewer: "HelpViewer") -> None:
    """Every click goes through ``open_link``; ``QTextBrowser`` opens nothing on its own."""
    assert not viewer.browser.openLinks()
    assert not viewer.browser.openExternalLinks()


def _scroll_position(viewer: "HelpViewer") -> int:
    return viewer.browser.verticalScrollBar().value()


def test_a_link_with_a_place_on_another_page_scrolls_there(viewer: "HelpViewer") -> None:
    viewer.resize(400, 300)  # short enough that the page must scroll
    _click(viewer, "troubleshooting.md#analysis")
    assert viewer.current_page() == _REPO_GUIDE / "troubleshooting.md"
    assert viewer.browser.source().fragment() == "analysis"
    assert _scroll_position(viewer) > 0


def test_a_link_to_a_place_on_the_same_page_scrolls_there(viewer: "HelpViewer") -> None:
    viewer.resize(400, 300)
    _click(viewer, "hot-spots-and-feeding-zones.md")
    assert _scroll_position(viewer) == 0
    _click(viewer, "#not-yet")
    assert viewer.current_page() == _REPO_GUIDE / "hot-spots-and-feeding-zones.md"
    assert _scroll_position(viewer) > 0


def test_headings_get_their_github_anchors(qapp: "QApplication") -> None:
    from PySide6.QtGui import QTextDocument

    from mrfoundry.app.help_viewer import add_heading_anchors, heading_slug

    assert heading_slug("Getting started: your first session") == (
        "getting-started-your-first-session"
    )
    assert heading_slug("Not yet") == "not-yet"
    document = QTextDocument()
    document.setMarkdown("# Top\n\ntext\n\n## Not yet\n\nmore\n\n## Not yet\n")
    add_heading_anchors(document)
    add_heading_anchors(document)  # a second call changes nothing
    names: list[str] = []
    block = document.begin()
    while block.isValid():
        fragments = block.begin()
        while not fragments.atEnd():
            names += fragments.fragment().charFormat().anchorNames()
            fragments += 1
        block = block.next()
    assert names == ["top", "not-yet", "not-yet-1"]


def test_a_link_outside_the_guide_is_not_available_offline(viewer: "HelpViewer") -> None:
    _click(viewer, "../desktop-app.md")
    assert viewer.current_page() == _REPO_GUIDE / "README.md"
    assert viewer.link_notice.text() == (
        "This link leads to ../desktop-app.md, a page outside the user guide. "
        "It is not available offline."
    )


def test_a_network_link_is_never_opened(
    viewer: "HelpViewer", monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QDesktopServices

    opened: list[QUrl] = []

    def fake_open(url: QUrl) -> bool:
        opened.append(url)
        return True

    monkeypatch.setattr(QDesktopServices, "openUrl", fake_open)
    _click(viewer, "https://example.com/page")
    assert opened == []
    assert viewer.current_page() == _REPO_GUIDE / "README.md"
    assert viewer.link_notice.text().startswith(
        "This link leads to https://example.com/page, which is not part of the offline user guide."
    )


def test_a_missing_page_of_the_guide_is_reported(viewer: "HelpViewer") -> None:
    _click(viewer, "no-such-page.md")
    assert viewer.current_page() == _REPO_GUIDE / "README.md"
    assert viewer.link_notice.text() == "This page of the user guide is missing: no-such-page.md"


def test_a_link_with_a_nul_is_a_missing_page(viewer: "HelpViewer") -> None:
    _click(viewer, "a%00b.md")
    assert viewer.current_page() == _REPO_GUIDE / "README.md"
    assert viewer.link_notice.text() == "This page of the user guide is missing: a%00b.md"


def test_a_path_with_a_nul_is_classified_missing(tmp_path: Path) -> None:
    from PySide6.QtCore import QUrl

    from mrfoundry.app.help_viewer import LinkKind, classify_link

    readme = QUrl.fromLocalFile(str(tmp_path / USER_GUIDE_INDEX_NAME))
    kind, resolved = classify_link(readme, QUrl("a%00b.md"), tmp_path)
    assert kind is LinkKind.MISSING
    assert resolved == readme.resolved(QUrl("a%00b.md"))


def test_a_page_that_is_not_utf8_is_not_shown_and_raises_nothing(
    qapp: "QApplication",
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    dispose_window: Callable[["QApplication", "QWidget"], None],
    caplog: pytest.LogCaptureFixture,
) -> None:
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QTextDocument

    from mrfoundry.app.help_viewer import HelpViewer

    reported: list[object] = []
    monkeypatch.setattr(sys, "excepthook", lambda *args: reported.append(args))
    page = tmp_path / USER_GUIDE_INDEX_NAME
    page.write_bytes(b"# T\xff\xfe [x](a.md)\n")
    help_viewer = HelpViewer(tmp_path)
    resource = help_viewer.browser.loadResource(
        QTextDocument.ResourceType.MarkdownResource.value, QUrl.fromLocalFile(str(page))
    )
    [message] = caplog.messages  # loadResource itself logs the reason
    assert "codec can't decode byte 0xff" in message
    help_viewer.show_index()
    qapp.processEvents()
    dispose_window(qapp, help_viewer)
    assert resource is None
    assert reported == []


@pytest.fixture
def copied_viewer(
    qapp: "QApplication",
    tmp_path: Path,
    dispose_window: Callable[["QApplication", "QWidget"], None],
) -> Iterator["HelpViewer"]:
    """A viewer of a copy of the guide, whose page files a test may remove."""
    import shutil

    from mrfoundry.app.help_viewer import HelpViewer

    guide = tmp_path / "guide"
    shutil.copytree(_REPO_GUIDE, guide)
    help_viewer = HelpViewer(guide)
    help_viewer.show_index()
    help_viewer.show()
    qapp.processEvents()
    yield help_viewer
    dispose_window(qapp, help_viewer)


def _missing_notice(page: Path) -> str:
    from PySide6.QtCore import QUrl

    address = QUrl.fromLocalFile(str(page)).toString()
    return f"This page of the user guide is missing: {address}"


def test_contents_to_a_removed_index_keeps_the_page_and_says_so(
    copied_viewer: "HelpViewer",
) -> None:
    guide = copied_viewer.guide_dir
    _click(copied_viewer, "troubleshooting.md")
    (guide / USER_GUIDE_INDEX_NAME).unlink()

    copied_viewer.home_button.click()

    assert copied_viewer.current_page() == guide / "troubleshooting.md"
    assert _first_line(copied_viewer) == "Troubleshooting"
    assert copied_viewer.link_notice.text() == _missing_notice(guide / USER_GUIDE_INDEX_NAME)


def test_back_to_a_removed_page_keeps_the_page_and_says_so(copied_viewer: "HelpViewer") -> None:
    guide = copied_viewer.guide_dir
    _click(copied_viewer, "troubleshooting.md")
    (guide / USER_GUIDE_INDEX_NAME).unlink()

    copied_viewer.back_button.click()

    assert copied_viewer.current_page() == guide / "troubleshooting.md"
    assert _first_line(copied_viewer) == "Troubleshooting"
    assert copied_viewer.link_notice.text() == _missing_notice(guide / USER_GUIDE_INDEX_NAME)
    assert copied_viewer.back_button.isEnabled()  # the history is kept as it was
    assert not copied_viewer.forward_button.isEnabled()


def test_forward_to_a_removed_page_keeps_the_page_and_says_so(
    copied_viewer: "HelpViewer",
) -> None:
    guide = copied_viewer.guide_dir
    _click(copied_viewer, "troubleshooting.md")
    copied_viewer.back_button.click()
    (guide / "troubleshooting.md").unlink()

    copied_viewer.forward_button.click()

    assert copied_viewer.current_page() == guide / USER_GUIDE_INDEX_NAME
    assert _first_line(copied_viewer) == "User guide"
    assert copied_viewer.link_notice.text() == _missing_notice(guide / "troubleshooting.md")


def test_the_browser_keys_to_a_removed_page_keep_the_page_and_say_so(
    copied_viewer: "HelpViewer",
) -> None:
    """Alt+Up (the browser's own Home key) and Alt+Left check the page file as well."""
    from PySide6.QtCore import Qt

    guide = copied_viewer.guide_dir
    _click(copied_viewer, "troubleshooting.md")
    (guide / USER_GUIDE_INDEX_NAME).unlink()

    for key in (Qt.Key.Key_Up, Qt.Key.Key_Left):
        copied_viewer.link_notice.clear()
        _press(copied_viewer, copied_viewer.browser, key, alt=True)
        assert copied_viewer.current_page() == guide / "troubleshooting.md"
        assert copied_viewer.link_notice.text() == _missing_notice(guide / USER_GUIDE_INDEX_NAME)


def _damage(page: Path) -> None:
    """Make ``page`` a file that is not UTF-8, so that it is there but cannot be read."""
    page.write_bytes(page.read_bytes()[:40] + b"\xff\xfe")


def _unreadable_notice(address: str) -> str:
    return f"This page of the user guide cannot be read: {address}"


def _page_address(page: Path) -> str:
    from PySide6.QtCore import QUrl

    return QUrl.fromLocalFile(str(page)).toString()


def test_a_link_to_an_unreadable_page_keeps_the_page_and_says_so(
    copied_viewer: "HelpViewer", caplog: pytest.LogCaptureFixture
) -> None:
    page = copied_viewer.guide_dir / "solidification.md"
    _damage(page)

    _click(copied_viewer, "solidification.md")

    assert copied_viewer.current_page() == copied_viewer.guide_dir / USER_GUIDE_INDEX_NAME
    assert _first_line(copied_viewer) == "User guide"
    assert copied_viewer.link_notice.text() == _unreadable_notice("solidification.md")
    [message] = caplog.messages
    assert str(page.resolve()) in message
    assert "'utf-8' codec can't decode byte 0xff" in message


def test_a_page_without_read_permission_is_refused(
    copied_viewer: "HelpViewer",
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    page = (copied_viewer.guide_dir / "solidification.md").resolve()
    read_text = Path.read_text

    def refusing_read_text(path: Path, *args: str | None, **kwargs: str | None) -> str:
        if path == page:
            raise PermissionError(errno.EACCES, "Permission denied", str(path))
        return read_text(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", refusing_read_text)

    _click(copied_viewer, "solidification.md")

    assert _first_line(copied_viewer) == "User guide"
    assert copied_viewer.link_notice.text() == _unreadable_notice("solidification.md")
    [message] = caplog.messages
    assert "Permission denied" in message


def test_contents_and_back_to_an_unreadable_index_keep_the_page_and_say_so(
    copied_viewer: "HelpViewer",
) -> None:
    index = copied_viewer.guide_dir / USER_GUIDE_INDEX_NAME
    _click(copied_viewer, "troubleshooting.md")
    _damage(index)

    for button in (copied_viewer.home_button, copied_viewer.back_button):
        copied_viewer.link_notice.clear()
        button.click()
        assert copied_viewer.current_page() == copied_viewer.guide_dir / "troubleshooting.md"
        assert _first_line(copied_viewer) == "Troubleshooting"
        assert copied_viewer.link_notice.text() == _unreadable_notice(_page_address(index))
    assert copied_viewer.back_button.isEnabled()  # the history is kept as it was
    assert not copied_viewer.forward_button.isEnabled()


def test_forward_to_an_unreadable_page_keeps_the_page_and_says_so(
    copied_viewer: "HelpViewer",
) -> None:
    page = copied_viewer.guide_dir / "troubleshooting.md"
    _click(copied_viewer, "troubleshooting.md")
    copied_viewer.back_button.click()
    _damage(page)

    copied_viewer.forward_button.click()

    assert copied_viewer.current_page() == copied_viewer.guide_dir / USER_GUIDE_INDEX_NAME
    assert _first_line(copied_viewer) == "User guide"
    assert copied_viewer.link_notice.text() == _unreadable_notice(_page_address(page))


def test_contents_before_any_page_says_the_index_is_missing(
    qapp: "QApplication",
    tmp_path: Path,
    dispose_window: Callable[["QApplication", "QWidget"], None],
) -> None:
    from mrfoundry.app.help_viewer import HelpViewer

    help_viewer = HelpViewer(tmp_path)
    help_viewer.show_index()
    qapp.processEvents()
    try:
        assert help_viewer.current_page() is None
        assert help_viewer.browser.toPlainText() == ""
        assert help_viewer.link_notice.text() == _missing_notice(tmp_path / USER_GUIDE_INDEX_NAME)
    finally:
        dispose_window(qapp, help_viewer)


def test_the_missing_page_notice_follows_a_language_switch(
    qapp: "QApplication", copied_viewer: "HelpViewer"
) -> None:
    from PySide6.QtCore import QUrl

    from mrfoundry.app.languages import LanguageSwitcher

    guide = copied_viewer.guide_dir
    _click(copied_viewer, "troubleshooting.md")
    (guide / USER_GUIDE_INDEX_NAME).unlink()
    copied_viewer.home_button.click()
    english = copied_viewer.link_notice.text()
    switcher = LanguageSwitcher(qapp)
    switcher.set_language("pl")
    qapp.processEvents()  # Qt delivers LanguageChange as an event
    try:
        polish = copied_viewer.link_notice.text()
        assert polish != english
        address = QUrl.fromLocalFile(str(guide / USER_GUIDE_INDEX_NAME)).toString()
        assert polish.endswith(" " + address)
    finally:
        switcher.set_language("en")
        qapp.processEvents()
    assert copied_viewer.link_notice.text() == english


def test_the_notice_clears_on_the_next_page(viewer: "HelpViewer") -> None:
    _click(viewer, "../cli.md")
    assert viewer.link_notice.text()
    _click(viewer, "workflow-steps.md")
    assert viewer.link_notice.text() == ""


@pytest.mark.parametrize("page", sorted(path.name for path in _REPO_GUIDE.glob("*.md")))
def test_every_link_of_the_guide_is_a_page_or_outside_it(page: str) -> None:
    """No page links to a missing guide page or to the network (it would not be followed)."""
    from PySide6.QtCore import QUrl

    from mrfoundry.app.help_viewer import LinkKind, classify_link, markdown_links

    path = _REPO_GUIDE / page
    current = QUrl.fromLocalFile(str(path))
    for link in markdown_links(path.read_text(encoding="utf-8")):
        kind, _resolved = classify_link(current, QUrl(link), _REPO_GUIDE)
        assert kind in (LinkKind.PAGE, LinkKind.OUTSIDE), f"{page}: {link} is {kind}"


def test_the_notice_follows_a_language_switch(qapp: "QApplication", viewer: "HelpViewer") -> None:
    from mrfoundry.app.languages import LanguageSwitcher

    _click(viewer, "../cli.md")
    english = viewer.link_notice.text()
    switcher = LanguageSwitcher(qapp)
    switcher.set_language("pl")
    qapp.processEvents()  # Qt delivers LanguageChange as an event
    try:
        polish = viewer.link_notice.text()
        assert polish != english
        assert "../cli.md" in polish
    finally:
        switcher.set_language("en")
        qapp.processEvents()
    assert viewer.link_notice.text() == english


def test_placeholders_are_escaped_outside_code_only() -> None:
    from mrfoundry.app.help_viewer import escape_angle_brackets

    markdown = (
        'Says "Log file:\n<path>" and `mrf <command>`, and a span `that\n<wraps>`.\n'
        "\n"
        "A lone ` backtick <x>.\n"
        "\n"
        "```text\n"
        "<kept> as it is\n"
        "```\n"
        "After <y>.\n"
    )
    assert escape_angle_brackets(markdown) == (
        'Says "Log file:\n\\<path>" and `mrf <command>`, and a span `that\n<wraps>`.\n'
        "\n"
        "A lone ` backtick \\<x>.\n"
        "\n"
        "```text\n"
        "<kept> as it is\n"
        "```\n"
        "After \\<y>.\n"
    )


def _rendered(markdown: str) -> str:
    from PySide6.QtGui import QTextDocument

    from mrfoundry.app.help_viewer import escape_angle_brackets

    document = QTextDocument()
    document.setMarkdown(escape_angle_brackets(markdown))
    return document.toPlainText()


def test_an_escaped_placeholder_is_not_escaped_again(qapp: "QApplication") -> None:
    from mrfoundry.app.help_viewer import escape_angle_brackets

    assert escape_angle_brackets("\\<x>\n") == "\\<x>\n"
    assert _rendered("\\<x>\n") == "<x>"
    # An escaped backslash does not escape the ``<`` after it: that one still needs a backslash.
    assert escape_angle_brackets("\\\\<x> tail\n") == "\\\\\\<x> tail\n"
    assert _rendered("\\\\<x> tail\n") == "\\<x> tail"


def test_a_fence_closes_only_at_a_bare_fence_line(qapp: "QApplication") -> None:
    from mrfoundry.app.help_viewer import escape_angle_brackets

    markdown = "```\n<x>\n```python\n<y>\n```\n<z>\n"
    assert escape_angle_brackets(markdown) == "```\n<x>\n```python\n<y>\n```\n\\<z>\n"
    assert _rendered(markdown).split("\n") == ["<x>", "```python", "<y>", "<z>"]
    # Trailing whitespace after the fence characters still closes the fence.
    assert escape_angle_brackets("~~~~\n<a>\n~~~~ \t\n<b>\n") == "~~~~\n<a>\n~~~~ \t\n\\<b>\n"


@pytest.mark.parametrize("page", sorted(path.name for path in _REPO_GUIDE.glob("*.md")))
def test_every_page_renders_all_its_headings(viewer: "HelpViewer", page: str) -> None:
    """A ``<placeholder>`` in the text must not swallow the rest of the page (Qt reads HTML)."""
    _click(viewer, page)
    assert viewer.current_page() == _REPO_GUIDE / page
    document = viewer.browser.document()
    headings = []
    block = document.begin()
    while block.isValid():
        if block.blockFormat().headingLevel() > 0:
            headings.append(block.text())
        block = block.next()
    # Every second part is a code block, where ``#`` starts a comment.
    prose = (_REPO_GUIDE / page).read_text(encoding="utf-8").split("```")[::2]
    source_headings = [line for part in prose for line in part.splitlines() if line.startswith("#")]
    assert len(headings) == len(source_headings)
    assert all(text.strip() for text in headings), headings
    assert "\\<" not in viewer.browser.toPlainText()


@pytest.mark.parametrize("page", sorted(path.name for path in _REPO_GUIDE.glob("*.md")))
def test_every_paragraph_of_a_page_is_drawn(
    qapp: "QApplication", viewer: "HelpViewer", page: str
) -> None:
    """The text of a paragraph with a height of 0 is in the document but not on the screen."""
    _click(viewer, page)
    qapp.processEvents()
    assert viewer.current_page() == _REPO_GUIDE / page
    document = viewer.browser.document()
    layout = document.documentLayout()
    paragraphs = 0
    not_drawn = []
    block = document.begin()
    while block.isValid():
        if block.text().strip():
            paragraphs += 1
            if layout.blockBoundingRect(block).height() <= 0:
                not_drawn.append(block.text())
        block = block.next()
    assert paragraphs > 0
    assert not_drawn == []


def test_a_placeholder_in_the_text_is_shown(viewer: "HelpViewer") -> None:
    _click(viewer, "troubleshooting.md")
    assert '"Log file: <path>"' in " ".join(viewer.browser.toPlainText().split())


def test_the_notice_can_be_selected_with_the_keyboard(viewer: "HelpViewer") -> None:
    """A keyboard-only user can move focus to the notice and select its text."""
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    notice = viewer.link_notice
    flags = notice.textInteractionFlags()
    assert flags & Qt.TextInteractionFlag.TextSelectableByMouse
    assert flags & Qt.TextInteractionFlag.TextSelectableByKeyboard
    assert notice.focusPolicy() == Qt.FocusPolicy.NoFocus  # no empty Tab stop

    _click(viewer, "https://example.com/page")
    assert notice.focusPolicy() == Qt.FocusPolicy.StrongFocus
    viewer.browser.setFocus(Qt.FocusReason.OtherFocusReason)
    # The notice follows the page text in the focus chain. focusWidget() rather than
    # hasFocus(), which also needs the window to be active (not guaranteed on Windows CI).
    assert viewer.focusNextChild()
    assert viewer.focusWidget() is notice
    QTest.keyClick(notice, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
    QTest.keyRelease(notice, Qt.Key.Key_Shift)  # no modifier stays held
    assert notice.selectedText() == notice.text()

    _click(viewer, "workflow-steps.md")
    assert notice.focusPolicy() == Qt.FocusPolicy.NoFocus


# -- keyboard: Escape, Alt+Left / Alt+Right, mnemonics ------------------------------------


def _press(viewer: "HelpViewer", focus: "QWidget", key: "Qt.Key", alt: bool = False) -> None:
    """Give ``focus`` the keyboard focus in the active window and press ``key`` there."""
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    if sys.platform == "win32":
        # A native window of the CI runner may not become active, and window shortcuts only
        # work in the active window; the shortcuts themselves are checked on every platform.
        pytest.skip("the test window may not become active on Windows CI")
    QApplication.processEvents()
    # No events from here to the key: with them another window could become the active one.
    with pytest.deprecated_call():  # Qt has no other call that does not wait for the desktop
        QApplication.setActiveWindow(viewer)
    focus.setFocus(Qt.FocusReason.OtherFocusReason)
    assert QApplication.activeWindow() is viewer
    assert QApplication.focusWidget() is focus
    modifier = Qt.KeyboardModifier.AltModifier if alt else Qt.KeyboardModifier.NoModifier
    QTest.keyClick(focus, key, modifier)
    QTest.keyRelease(focus, Qt.Key.Key_Shift)  # no modifier stays held
    QApplication.processEvents()


def test_the_window_keys_are_window_wide(viewer: "HelpViewer") -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QKeySequence

    shortcuts = {
        shortcut.key().toString(QKeySequence.SequenceFormat.PortableText): shortcut.context()
        for shortcut in (viewer.close_shortcut, viewer.back_shortcut, viewer.forward_shortcut)
    }
    window = Qt.ShortcutContext.WindowShortcut
    assert shortcuts == {"Esc": window, "Alt+Left": window, "Alt+Right": window}


def test_backspace_is_not_bound(viewer: "HelpViewer") -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QKeySequence, QShortcut

    backspace = QKeySequence(Qt.Key.Key_Backspace)
    assert all(shortcut.key() != backspace for shortcut in viewer.findChildren(QShortcut))


def test_escape_closes_the_window_from_a_button(viewer: "HelpViewer") -> None:
    from PySide6.QtCore import Qt

    _press(viewer, viewer.home_button, Qt.Key.Key_Escape)
    assert not viewer.isVisible()


def test_escape_closes_the_window_from_the_notice(viewer: "HelpViewer") -> None:
    from PySide6.QtCore import Qt

    _click(viewer, "https://example.com/page")
    _press(viewer, viewer.link_notice, Qt.Key.Key_Escape)
    assert not viewer.isVisible()


def test_alt_left_and_alt_right_work_with_the_focus_on_a_button(viewer: "HelpViewer") -> None:
    from PySide6.QtCore import Qt

    _click(viewer, "troubleshooting.md")
    _press(viewer, viewer.home_button, Qt.Key.Key_Left, alt=True)
    assert viewer.current_page() == _REPO_GUIDE / "README.md"
    _press(viewer, viewer.home_button, Qt.Key.Key_Left, alt=True)  # no page before: no change
    assert viewer.current_page() == _REPO_GUIDE / "README.md"
    _press(viewer, viewer.home_button, Qt.Key.Key_Right, alt=True)
    assert viewer.current_page() == _REPO_GUIDE / "troubleshooting.md"
    _press(viewer, viewer.home_button, Qt.Key.Key_Right, alt=True)  # no page after: no change
    assert viewer.current_page() == _REPO_GUIDE / "troubleshooting.md"
    assert viewer.isVisible()


def test_alt_left_and_alt_right_go_one_page_from_the_browser(viewer: "HelpViewer") -> None:
    """The window shortcut and the browser's own key must not both act on one key press."""
    from PySide6.QtCore import Qt

    _click(viewer, "getting-started.md")
    _click(viewer, "troubleshooting.md")
    _press(viewer, viewer.browser, Qt.Key.Key_Left, alt=True)
    assert viewer.current_page() == _REPO_GUIDE / "getting-started.md"
    _press(viewer, viewer.browser, Qt.Key.Key_Left, alt=True)
    assert viewer.current_page() == _REPO_GUIDE / "README.md"
    _press(viewer, viewer.browser, Qt.Key.Key_Right, alt=True)
    assert viewer.current_page() == _REPO_GUIDE / "getting-started.md"


def test_the_shortcuts_do_nothing_without_a_page_to_go_to(viewer: "HelpViewer") -> None:
    viewer.back_shortcut.activated.emit()
    viewer.forward_shortcut.activated.emit()
    assert viewer.current_page() == _REPO_GUIDE / "README.md"
    assert viewer.isVisible()


@pytest.mark.parametrize(
    ("language", "texts"),
    [("en", ["&Back", "&Forward", "&Contents"]), ("pl", ["&Wstecz", "&Dalej", "&Spis treści"])],
)
def test_the_buttons_have_mnemonics_used_once_in_the_window(
    qapp: "QApplication", viewer: "HelpViewer", language: str, texts: list[str]
) -> None:
    import re

    from PySide6.QtWidgets import QAbstractButton, QLabel

    from mrfoundry.app.languages import LanguageSwitcher

    switcher = LanguageSwitcher(qapp)
    switcher.set_language(language)
    qapp.processEvents()  # Qt delivers LanguageChange as an event
    try:
        buttons = [viewer.back_button, viewer.forward_button, viewer.home_button]
        assert [button.text() for button in buttons] == texts
        widget_texts = [widget.text() for widget in viewer.findChildren(QAbstractButton)]
        widget_texts += [label.text() for label in viewer.findChildren(QLabel)]
        letters = [
            match.group(1).casefold()
            for text in widget_texts
            for match in re.finditer(r"&(?!&)(.)", text)
        ]
        assert len(letters) == len(texts)
        assert len(set(letters)) == len(letters)
    finally:
        switcher.set_language("en")
        qapp.processEvents()
