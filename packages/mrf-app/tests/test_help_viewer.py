"""The offline user guide of the Help menu: links, headings and the guide directory."""

import sys
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from mrfoundry.app import help_viewer
from mrfoundry.app.help_viewer import (
    USER_GUIDE_INDEX,
    USER_GUIDE_RELATIVE_PATH,
    HelpViewer,
    classify_link,
    heading_anchor,
    page_document,
    page_links,
    user_guide_dir,
)

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

_GUIDE = Path("/guide/docs/user")
_PAGE = _GUIDE / "README.md"


def _headings(path: Path) -> set[str]:
    return set(help_viewer._heading_blocks(page_document(path)))


# -- links and anchors (no window) --------------------------------------------------------


def test_a_link_to_a_guide_page_is_a_page() -> None:
    link = classify_link("getting-started.md#1-install-and-start", _PAGE, _GUIDE)
    assert link.kind == "page"
    assert link.path == (_GUIDE / "getting-started.md").resolve()
    assert link.fragment == "1-install-and-start"


def test_a_link_to_a_heading_of_the_same_page_is_an_anchor() -> None:
    link = classify_link("#analysis", _PAGE, _GUIDE)
    assert (link.kind, link.fragment) == ("anchor", "analysis")


@pytest.mark.parametrize(
    "href",
    [
        "../desktop-app.md#language",
        "../../installer/README.md",
        "../measurements/",
        "images/screen.png",
        "file:///guide/docs/user/troubleshooting.md",
        "C:/guide/docs/user/troubleshooting.md",
        "C:\\guide\\docs\\user\\troubleshooting.md",
    ],
)
def test_a_link_outside_the_guide_pages_is_outside(href: str) -> None:
    assert classify_link(href, _PAGE, _GUIDE).kind == "outside"


@pytest.mark.parametrize(
    "href", ["https://example.com/page.md", "http://example.com", "mailto:a@b.c", "//host/x.md"]
)
def test_a_link_with_a_scheme_or_a_host_is_network(href: str) -> None:
    assert classify_link(href, _PAGE, _GUIDE).kind == "network"


@pytest.mark.parametrize(
    ("text", "anchor"),
    [
        ("Troubleshooting", "troubleshooting"),
        ("Hot spots (`mrf hot-spots`)", "hot-spots-mrf-hot-spots"),
        ("1. Install and start", "1-install-and-start"),
        (
            '"No distance field" or "Cannot show analysis"',
            "no-distance-field-or-cannot-show-analysis",
        ),
    ],
)
def test_heading_anchor_is_the_github_one(text: str, anchor: str) -> None:
    assert heading_anchor(text.replace("`", "")) == anchor


def test_text_in_angle_brackets_is_kept(tmp_path: Path) -> None:
    # Qt's default Markdown reader drops the text after "<name>" as an unknown HTML tag.
    page = tmp_path / "page.md"
    page.write_text("## Opening\n\nThe file <name> could not be opened.\n", encoding="utf-8")
    text = page_document(page).toPlainText()
    assert "The file <name> could not be opened." in text
    assert "Opening" in text


def test_repeated_headings_get_numbered_anchors(tmp_path: Path) -> None:
    page = tmp_path / "page.md"
    page.write_text("# Top\n\n## Result\n\ntext\n\n## Result\n\nmore\n", encoding="utf-8")
    assert _headings(page) == {"top", "result", "result-1"}


def test_the_repository_guide_is_found() -> None:
    guide = user_guide_dir()
    assert (guide / USER_GUIDE_INDEX).is_file()
    assert guide.parts[-2:] == USER_GUIDE_RELATIVE_PATH.parts


def test_bundle_path_uses_the_resource_root(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    assert user_guide_dir() == tmp_path / USER_GUIDE_RELATIVE_PATH


def test_every_link_between_guide_pages_and_every_heading_link_resolves() -> None:
    guide = user_guide_dir()
    broken = []
    for page in sorted(guide.glob("*.md")):
        for href in page_links(page_document(page)):
            link = classify_link(href, page, guide)
            if link.kind == "page":
                assert link.path is not None
                if not link.path.is_file():
                    broken.append(f"{page.name}: {href} (no such page)")
                elif link.fragment and link.fragment not in _headings(link.path):
                    broken.append(f"{page.name}: {href} (no such heading)")
            elif link.kind == "anchor" and link.fragment not in _headings(page):
                broken.append(f"{page.name}: {href} (no such heading)")
    assert broken == []


# -- the window ----------------------------------------------------------------------------


@pytest.fixture
def viewer(qapp: "QApplication") -> Iterator[HelpViewer]:
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QDesktopServices

    def refuse(url: QUrl) -> bool:
        raise AssertionError(f"the guide opened a link outside the app: {url.toString()}")

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(QDesktopServices, "openUrl", refuse)
        window = HelpViewer(user_guide_dir())
        window.show()
        qapp.processEvents()
        yield window
        window.close()
        window.deleteLater()
        qapp.processEvents()


def _click(viewer: HelpViewer, href: str) -> None:
    from PySide6.QtCore import QUrl
    from PySide6.QtWidgets import QApplication

    viewer.browser.anchorClicked.emit(QUrl(href))
    QApplication.processEvents()


@pytest.mark.gui
def test_the_guide_opens_at_its_index_and_follows_a_link(viewer: HelpViewer) -> None:
    guide = user_guide_dir()
    assert viewer.windowTitle() == "User guide"
    assert viewer.current_page == guide / USER_GUIDE_INDEX
    assert viewer.browser.document().toPlainText().startswith("User guide")
    assert "getting-started.md" in page_links(viewer.browser.document())
    assert not viewer.back_button.isEnabled()

    _click(viewer, "getting-started.md")

    assert viewer.current_page == (guide / "getting-started.md").resolve()
    shown = viewer.browser.document().toPlainText()
    assert shown.startswith("Getting started: your first session")
    assert viewer.notice_label.isHidden()
    assert viewer.back_button.isEnabled()

    viewer.back_button.click()
    assert viewer.current_page.name == USER_GUIDE_INDEX
    assert viewer.forward_button.isEnabled()


@pytest.mark.gui
def test_a_link_to_a_heading_of_another_page_scrolls_to_it(viewer: HelpViewer) -> None:
    viewer.resize(600, 400)
    _click(viewer, "troubleshooting.md#analysis")
    assert viewer.current_page.name == "troubleshooting.md"
    assert viewer.browser.verticalScrollBar().value() > 0

    viewer.browser.verticalScrollBar().setValue(0)
    _click(viewer, "#report")
    assert viewer.browser.verticalScrollBar().value() > 0
    assert viewer.current_page.name == "troubleshooting.md"


@pytest.mark.gui
@pytest.mark.parametrize(
    ("href", "notice"),
    [
        ("../desktop-app.md#language", "This page is not part of the offline user guide: "),
        ("https://example.com", "The user guide does not open links to the network: "),
        ("missing-page.md", "This page of the user guide is missing: "),
    ],
)
def test_a_link_that_cannot_be_followed_offline_is_explained(
    viewer: HelpViewer, href: str, notice: str
) -> None:
    _click(viewer, href)
    assert viewer.current_page.name == USER_GUIDE_INDEX
    assert not viewer.notice_label.isHidden()
    assert viewer.notice_label.text().startswith(notice + href)

    _click(viewer, "getting-started.md")  # the next page hides the notice
    assert viewer.notice_label.isHidden()


@pytest.mark.gui
def test_contents_returns_to_the_index(viewer: HelpViewer) -> None:
    _click(viewer, "troubleshooting.md")
    viewer.contents_button.click()
    assert viewer.current_page.name == USER_GUIDE_INDEX


@pytest.mark.gui
def test_the_notice_follows_the_language(
    viewer: HelpViewer, monkeypatch: pytest.MonkeyPatch
) -> None:
    _click(viewer, "../desktop-app.md")
    monkeypatch.setattr(viewer, "tr", lambda text, *_args: "translated: " + text)
    viewer.retranslate_ui()
    assert viewer.notice_label.text().startswith(
        "translated: This page is not part of the offline user guide: ../desktop-app.md."
    )
