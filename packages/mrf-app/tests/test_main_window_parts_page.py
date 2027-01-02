"""Analysis > Export parts list: the risers and the gating parts as an HTML page or a PDF.

Every size is a round test value, not one of a real casting. The volumes are worked out by hand.
"""

import errno
import html
import re
import sys
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import trimesh
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from mrfoundry.app import step_export
from mrfoundry.app.gating_part_record import (
    FilterPart,
    GatingParts,
    IngatePart,
    PartKind,
    RunnerPart,
    SpruePart,
)
from mrfoundry.app.gating_parts_file import write_gating_parts_file
from mrfoundry.app.main import create_main_window
from mrfoundry.app.main_window import MainWindow
from mrfoundry.app.main_window_parts_page import JOB_EXPORT_PARTS
from mrfoundry.app.riser_file import write_riser_file
from mrfoundry.core.risers import RiserDimensions, RiserNeck, RiserPlacement, RiserSpec
from mrfoundry.project import load_project, save_project
from mrfoundry.project.build_identity import APP_VERSION_KEY, build_versions

pytestmark = pytest.mark.gui

_JOB_TIMEOUT_S = 120.0
_POLL_INTERVAL_S = 0.001
_UP = (0.0, 0.0, 1.0)
_BUTTONS = QMessageBox.StandardButton

_RISER = RiserSpec(
    id="riser_1",
    kind="blind",
    dimensions=RiserDimensions(body_d_m=0.04, body_h_m=0.1, neck=RiserNeck(d_m=0.02, h_m=0.01)),
    placement=RiserPlacement(base_m=(0.05, 0.025, 0.1), axis=_UP),
)
"""pi/4 x (4 cm)^2 x 10 cm + pi/4 x (2 cm)^2 x 1 cm = 40 pi + pi = 128.805 cm3."""

_PARTS = GatingParts(
    sprue=SpruePart(
        top_d_m=0.04, bottom_d_m=0.04, height_m=0.1, bottom_m=(0.1, -0.08, 0.02), axis=(0, 0, 2.0)
    ),
    runner=RunnerPart(
        points_m=((0.02, -0.08, 0.0), (0.12, -0.08, 0.0)),
        up=_UP,
        width_m=0.03,
        height_m=0.02,
        draft_angle_rad=0.0,
    ),
    ingates=(
        IngatePart(
            runner_point_m=(0.05, -0.05, 0.0),
            casting_point_m=(0.05, 0.0, 0.0),
            runner_overlap_m=0.006,
            casting_overlap_m=0.004,
            up=_UP,
            width_m=0.03,
            height_m=0.01,
            draft_angle_rad=0.0,
        ),
    ),
    filter=FilterPart(
        face_width_m=0.05,
        face_height_m=0.04,
        thickness_m=0.02,
        center_m=(0.07, -0.08, 0.01),
        direction=(1.0, 0.0, 0.0),
        up=_UP,
    ),
)
"""Sprue, a cylinder: 40 pi = 125.664 cm3. Runner: 10 x 3 x 2 = 60 cm3. Ingate: (5 + 0.6 + 0.4) x 3
x 1 = 18 cm3. Filter: 5 x 4 x 2 = 40 cm3."""


class _Session:
    """One window with the project ``box.mrcast`` and dialogs that answer."""

    def __init__(self, app: QApplication, folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.app = app
        self.folder = folder
        self.project = folder / "box.mrcast"
        self.riser_file = folder / "risers.json"
        self.parts_file = folder / "parts.json"
        self.messages: list[tuple[str, str]] = []
        self.dialogs: list[tuple[Any, ...]] = []
        self.chosen: tuple[str, str] = ("", "")
        monkeypatch.setattr(QMessageBox, "question", lambda *_args: _BUTTONS.Discard)
        monkeypatch.setattr(
            QMessageBox, "warning", lambda *args: self.messages.append((args[1], args[2]))
        )
        monkeypatch.setattr(
            QMessageBox, "exec", lambda box: self.messages.append((box.windowTitle(), box.text()))
        )
        monkeypatch.setattr(QFileDialog, "getSaveFileName", self._choose)
        settings = QSettings(str(folder / "settings.ini"), QSettings.Format.IniFormat)
        self.window: MainWindow = create_main_window(app, settings, language="en", view_3d=False)
        self.window.show()

    def _choose(self, *args: Any) -> tuple[str, str]:
        self.dialogs.append(args[1:])
        return self.chosen

    def finish_job(self) -> None:
        deadline = time.monotonic() + _JOB_TIMEOUT_S
        while self.window.is_busy:
            assert time.monotonic() < deadline, "the background job did not finish"
            self.app.processEvents()
            time.sleep(_POLL_INTERVAL_S)
        self.app.processEvents()

    def new_project(self) -> None:
        model = self.folder / "box.stl"
        box = trimesh.creation.box(bounds=[[0.0, 0.0, 0.0], [200.0, 100.0, 100.0]])
        box.export(model, file_type="stl")
        assert self.window.create_project(model, "mm", self.project)
        self.finish_job()
        assert self.window.set_mold_top("+z")

    def enter_risers(self, *specs: RiserSpec) -> None:
        write_riser_file(self.riser_file, specs)
        assert self.window.riser_panel.open_file(self.riser_file)

    def enter_parts(self, parts: GatingParts = _PARTS) -> None:
        write_gating_parts_file(self.parts_file, parts)
        assert self.window.gating_parts_panel.open_file(self.parts_file)

    def export(self, name: str = "list.html") -> Path:
        output = self.folder / name
        assert self.window.export_parts_page(output)
        self.finish_job()
        return output

    def text(self) -> str:
        """What a reader of the exported page sees, with a bar at every cell and line."""
        page = self.export().read_text("utf-8").partition("</head>")[2]
        assert self.messages == []
        text = re.sub(r"</(?:t[dhr]|p|h\d)>|<br>", " | ", page)
        return " ".join(html.unescape(re.sub(r"<[^>]*>", "", text)).split())

    def is_enabled(self) -> bool:
        """Whether the entry is enabled in the opened menu."""
        self.window.analysis_menu.aboutToShow.emit()
        return self.window.export_parts_action.isEnabled()


@pytest.fixture
def session(
    qapp: QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    dispose_window: Callable[[QApplication, MainWindow], None],
) -> Iterator[_Session]:
    started = _Session(qapp, tmp_path, monkeypatch)
    started.new_project()
    yield started
    # Translators are installed application-wide: leave the next test in English.
    started.window.set_language("en")
    dispose_window(qapp, started.window)


# -- the page ----------------------------------------------------------------------------


def test_risers_only(session: _Session) -> None:
    session.enter_risers(_RISER)
    text = session.text()
    row = "| 1 | riser_1 | blind | diameter 40 | height 100 | diameter 20 | height 10 | "
    row += "x 50 | y 25 | z 100 | x 0 | y 0 | z 1 | 128.805 |"
    assert row in text
    assert "The list of the parts of the gating system was empty." in text
    assert session.window.statusBar().currentMessage() == "Parts list written: list.html"


def test_gating_parts_only_with_volumes_worked_out_by_hand(session: _Session) -> None:
    session.enter_parts()
    text = session.text()
    assert "The list of risers was empty." in text
    for row in (
        "| Sprue | Diameter at the top: 40 mm | Diameter at the bottom: 40 mm | "
        "Height along the axis: 100 mm | Center of the bottom: 100, -80, 20 mm | "
        "Axis from the bottom to the top: 0, 0, 1 | 125.664 |",
        "| Runner | Width of the base: 30 mm | Height: 20 mm | Draft of each side: 0 degrees | "
        "Point 1 of the line: 20, -80, 0 mm | Point 2 of the line: 120, -80, 0 mm | "
        "Direction of the height: 0, 0, 1 | 60 |",
        "| Ingate 1 | Width of the base: 30 mm | Height: 10 mm | Length inside the runner: 6 mm | "
        "Length inside the casting: 4 mm | Draft of each side: 0 degrees | "
        "Point on the runner: 50, -50, 0 mm | Point on the casting: 50, 0, 0 mm | "
        "Direction of the height: 0, 0, 1 | 18 |",
        "| Filter | Width of the face: 50 mm | Height of the face: 40 mm | Thickness: 20 mm | "
        "Center of the box: 70, -80, 10 mm | Direction of the metal: 1, 0, 0 | "
        "Direction of the face height: 0, 0, 1 | 40 |",
    ):
        assert row in text, row
    for note in ("Runner: the width is", "Ingate: the width is", "Filter: the volume is"):
        assert text.count(note) == 1, note


def test_both_lists_and_the_casting(session: _Session) -> None:
    """Also lists in no file, a project name with HTML characters, and no mold top."""
    loaded = load_project(session.project)
    renamed = loaded.project.model_copy(update={"name": "A <b>& fictitious</b> casting"})
    save_project(renamed, session.project, loaded.files)
    assert session.window.open_project(session.project)
    session.finish_job()
    session.enter_risers(_RISER)
    session.enter_parts()
    session.riser_file.unlink()
    session.parts_file.unlink()
    before, project = datetime.now(UTC).replace(microsecond=0), session.project.read_bytes()
    text = session.text()
    page = (session.folder / "list.html").read_text("utf-8")
    assert "<h1>A &lt;b&gt;&amp; fictitious&lt;/b&gt; casting</h1>" in page
    assert "riser_1" in text
    assert "Ingate 1" in text
    assert "| Model file of the casting | input/box.stl |" in text
    assert "| Input length unit | mm (" in text
    assert "| Up in the mold (mold top) | not set in the project |" in text
    assert f"| App version (mrf-app) | {build_versions()[APP_VERSION_KEY]} |" in text
    listed = re.search(r"Lists as of \| (\S+ \S+) UTC", text)
    assert listed is not None
    listed_at = datetime.fromisoformat(f"{listed[1]}+00:00")
    assert before <= listed_at <= datetime.now(UTC) + timedelta(seconds=1)
    assert session.project.read_bytes() == project


def test_the_page_names_the_mold_top(session: _Session) -> None:
    session.enter_risers(_RISER)
    assert session.window.set_mold_top("-x")
    assert "| Up in the mold (mold top) | -x of the casting model |" in session.text()


def test_a_part_whose_solid_cannot_be_built_has_a_reason_and_the_others_a_volume(
    session: _Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    build = step_export.gating_part_volume_m3

    def fail_for_the_sprue(part: Any) -> float:
        if part.kind is PartKind.SPRUE:
            raise RuntimeError("OCCT failed <here>")
        return build(part)

    monkeypatch.setattr(step_export, "gating_part_volume_m3", fail_for_the_sprue)
    session.enter_parts()
    text = session.text()
    assert "0, 0, 1 | no volume: the solid cannot be built (OCCT failed <here>) |" in text
    assert "Direction of the height: 0, 0, 1 | 60 |" in text


def test_a_riser_far_too_large_for_a_volume_has_a_reason(session: _Session) -> None:
    size = RiserDimensions(body_d_m=1e200, body_h_m=1.0, neck=None)
    session.enter_risers(_RISER.model_copy(update={"dimensions": size}))
    assert "| no volume: the sizes are far outside those of a riser |" in session.text()


def test_the_page_has_the_lists_of_the_moment_of_the_export(session: _Session) -> None:
    session.enter_risers(_RISER)
    session.enter_parts()
    output = session.folder / "list.html"
    assert session.window.export_parts_page(output)
    session.window.riser_panel.delete_riser(0)
    session.finish_job()
    assert "riser_1" in output.read_text("utf-8")


def test_the_pdf_is_made_from_the_print_variant(
    session: _Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    pages: list[str] = []

    def render(page: str) -> bytes:
        pages.append(page)
        return b"%PDF fake"

    renderer = SimpleNamespace(html_to_pdf_bytes=render)
    monkeypatch.setitem(sys.modules, "mrfoundry.app.report_pdf", renderer)
    session.enter_risers(_RISER)
    assert session.export("list.pdf").read_bytes() == b"%PDF fake"
    [page] = pages
    assert "riser_1" in page
    assert "data-si" not in page


@pytest.mark.usefixtures("pdf_fonts")
def test_the_pdf_opens(session: _Session) -> None:
    from PySide6.QtPdf import QPdfDocument

    session.enter_risers(_RISER)
    session.enter_parts()
    document = QPdfDocument()
    assert document.load(str(session.export("list.pdf"))) == QPdfDocument.Error.None_
    title = document.metaData(QPdfDocument.MetaDataField.Title)
    assert title == "box - mrFOUNDRY parts list"
    document.close()


# -- when there is something to export ---------------------------------------------------


def test_the_entry_is_disabled_with_a_reason_while_both_lists_are_empty(session: _Session) -> None:
    window, action = session.window, session.window.export_parts_action
    assert window.analysis_menu.toolTipsVisible()
    assert not session.is_enabled()
    reason = "Not available: the panels Risers and Gating system are both empty"
    assert action.toolTip() == action.statusTip() == reason
    assert not window.export_parts_page_dialog()
    assert not window.export_parts_page(session.folder / "list.html")
    assert session.dialogs == session.messages == []

    window.riser_panel.add_riser()
    assert action.isEnabled()
    assert "Write the risers" in action.toolTip()
    window.riser_panel.delete_riser(0)
    assert not action.isEnabled()
    window.gating_parts_panel.add_part(PartKind.FILTER)
    assert session.is_enabled()
    window.gating_parts_panel.delete_part(0)
    assert not session.is_enabled()


def test_the_entry_needs_a_project_and_no_running_job(session: _Session) -> None:
    window, action = session.window, session.window.export_parts_action
    session.enter_risers(_RISER)
    assert window.export_parts_page(session.folder / "list.html")
    assert not action.isEnabled()
    assert not window.export_parts_page(session.folder / "other.html")
    assert window.statusBar().currentMessage().startswith("Exporting the parts list...")
    session.finish_job()
    assert action.isEnabled()

    assert window.save_current_project()
    session.finish_job()
    assert window.load_model(session.folder / "box.stl", "mm")
    session.finish_job()
    window.riser_panel.add_riser()
    assert not session.is_enabled()
    assert action.toolTip() == "Not available: the parts list needs an open project"


@pytest.mark.parametrize(
    ("language", "title", "texts"),
    [
        (
            "en",
            "Cannot export parts list",
            (
                "Risers with a missing or wrong value: 2.",
                "Parts with a missing or wrong value: Ingate 1.",
                "The parts list is exported only when every riser and every part",
            ),
        ),
        (
            "pl",
            "Nie można wyeksportować listy elementów",
            ("2", "Wlew doprowadzający 1", "Lista elementów jest eksportowana tylko wtedy"),
        ),
    ],
)
def test_an_incomplete_part_is_named_and_nothing_is_written(
    session: _Session, language: str, title: str, texts: tuple[str, ...]
) -> None:
    window = session.window
    window.set_language(language)
    session.enter_risers(_RISER)
    window.riser_panel.add_riser()
    window.gating_parts_panel.add_part(PartKind.INGATE)
    assert session.is_enabled()
    assert not window.export_parts_page_dialog()
    assert not window.export_parts_page(session.folder / "list.html")
    assert session.dialogs == []
    assert len(session.messages) == 2
    for shown_title, text in session.messages:
        assert shown_title == title
        assert all(said in text for said in texts)
    assert not (session.folder / "list.html").exists()


# -- the file ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "pdf_filter", "written"),
    [
        ("box-parts.html", False, "box-parts.html"),
        ("box-parts.html", True, "box-parts.pdf"),
        ("kept", False, "kept.html"),
        ("box.mrcast", False, "box.mrcast.html"),
    ],
)
def test_the_menu_entry_asks_for_the_file(
    session: _Session, name: str, pdf_filter: bool, written: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    renderer = SimpleNamespace(html_to_pdf_bytes=lambda _page: b"%PDF fake")
    monkeypatch.setitem(sys.modules, "mrfoundry.app.report_pdf", renderer)
    session.enter_risers(_RISER)
    filters = session.window.report_file_filters()
    session.chosen = (str(session.folder / name), filters[pdf_filter])
    session.window.export_parts_action.trigger()
    session.finish_job()
    assert session.dialogs == [
        ("Export parts list", str(session.folder / "box-parts.html"), ";;".join(filters))
    ]
    content = (session.folder / written).read_bytes()
    assert content.startswith(b"%PDF" if written.endswith("pdf") else b"<!DOCTYPE html>")
    assert session.messages == []


def test_a_canceled_dialog_writes_nothing(session: _Session) -> None:
    session.enter_risers(_RISER)
    before = sorted(session.folder.iterdir())
    assert not session.window.export_parts_page_dialog()
    assert len(session.dialogs) == 1
    assert not session.window.is_busy
    assert sorted(session.folder.iterdir()) == before


@pytest.mark.parametrize(
    ("language", "project_reason", "list_reason"),
    [
        ("en", "must differ from the project file", "must differ from the file of the risers"),
        ("pl", "musi być inny niż plik projektu", "musi być inny niż plik nadlewów"),
    ],
)
@pytest.mark.parametrize("linked", [False, True], ids=["itself", "through a link"])
def test_the_project_and_the_files_of_the_lists_are_never_replaced(
    session: _Session, language: str, project_reason: str, list_reason: str, linked: bool
) -> None:
    session.enter_risers(_RISER)
    session.enter_parts()
    session.window.set_language(language)
    reasons = {
        session.project: project_reason,
        session.riser_file: list_reason,
        session.parts_file: list_reason,
    }
    for target, reason in reasons.items():
        output = target
        if linked:
            output = session.folder / f"{target.name}.html"
            try:
                output.symlink_to(target)
            except OSError:
                pytest.skip("no symbolic links here")
        before = target.read_bytes()
        assert not session.window.export_parts_page(output)
        assert target.read_bytes() == before
        [(_title, text)] = session.messages
        session.messages.clear()
        assert output.name in text
        assert reason in text


def test_the_file_of_the_gating_inputs_is_never_replaced(
    session: _Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    session.enter_risers(_RISER)
    inputs = session.folder / "inputs.toml"
    inputs.write_text("the inputs", encoding="utf-8")
    monkeypatch.setattr(type(session.window.gating_input_panel), "path", inputs)
    assert not session.window.export_parts_page(inputs)
    assert "must differ from the file of the gating inputs" in session.messages[0][1]
    assert inputs.read_text("utf-8") == "the inputs"


def test_a_list_saved_to_the_output_during_the_job_is_not_replaced(session: _Session) -> None:
    session.enter_risers(_RISER)
    session.enter_parts()
    output = session.folder / "list.html"
    ended: list[tuple[str, bool]] = []
    session.window.job_finished.connect(lambda kind, done: ended.append((kind, done)))
    assert session.window.export_parts_page(output)
    session.riser_file.rename(output)
    assert session.window.riser_panel.open_file(output)
    before = output.read_bytes()
    session.finish_job()
    assert output.read_bytes() == before
    assert "must differ from the file of the risers" in session.messages[0][1]
    assert ended == [(JOB_EXPORT_PARTS, False)]


def test_an_error_is_shown_with_its_reason_and_the_old_file_stays(
    session: _Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    session.enter_risers(_RISER)
    output = session.folder / "list.html"
    output.write_text("old", encoding="utf-8")

    def deny(*_args: object) -> None:
        raise PermissionError(errno.EACCES, "Permission denied")

    with monkeypatch.context() as patch:
        patch.setattr("mrfoundry.app.report_export.os.replace", deny)
        session.export()
    assert session.messages == [
        (
            "Cannot export parts list",
            "The parts list list.html could not be written:\nAccess to the file was denied.",
        )
    ]
    assert output.read_text("utf-8") == "old"
    assert "Parts list written" not in session.window.statusBar().currentMessage()
    session.export()
    assert "riser_1" in output.read_text("utf-8")
