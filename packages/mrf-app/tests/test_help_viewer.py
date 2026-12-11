"""The offline user guide window: pages, links between them, links it does not follow."""

import sys
from collections.abc import Iterator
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
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.help_viewer import HelpViewer

pytestmark = pytest.mark.gui

_REPO_GUIDE = Path(__file__).resolve().parents[3] / USER_GUIDE_RELATIVE_PATH


@pytest.fixture
def viewer(qapp: "QApplication") -> Iterator["HelpViewer"]:
    from mrfoundry.app.help_viewer import HelpViewer

    help_viewer = HelpViewer(user_guide_dir())
    help_viewer.show_index()
    help_viewer.show()
    qapp.processEvents()
    yield help_viewer
    help_viewer.close()
    help_viewer.deleteLater()
    qapp.processEvents()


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
    source_headings = [
        line
        for line in (_REPO_GUIDE / page).read_text(encoding="utf-8").splitlines()
        if line.startswith("#")
    ]
    assert len(headings) == len(source_headings)
    assert all(text.strip() for text in headings), headings
    assert "\\<" not in viewer.browser.toPlainText()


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
    assert notice.selectedText() == notice.text()

    _click(viewer, "workflow-steps.md")
    assert notice.focusPolicy() == Qt.FocusPolicy.NoFocus
