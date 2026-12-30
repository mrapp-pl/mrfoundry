"""Analysis > Export gating calculation: the shown result as an HTML page or a PDF.

Every input is fictitious: round numbers, not values of a real alloy, foundry or filter, and source
keys that name no real source.
"""

import dataclasses
import errno
import hashlib
import re
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import trimesh
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from mrfoundry.app import cli, main_window_gating
from mrfoundry.app.gating_input_file import GatingInputFile, write_gating_input_file
from mrfoundry.app.main import create_main_window
from mrfoundry.app.main_window import MainWindow
from mrfoundry.cad import write_step
from mrfoundry.geometry import ImportWarning, ImportWarningCode
from mrfoundry.project import load_project, save_project
from mrfoundry.project.build_identity import APP_VERSION_KEY, BUILD_COMMIT_KEY, build_versions
from mrfoundry.report.gating_page import render_gating_page
from mrfoundry.workflow import (
    GatingInputs,
    GatingRatioInput,
    IngateInput,
    LossCoefficientInput,
    ManualPourTime,
    SourcedValue,
    VelocityLimitInput,
)

pytestmark = pytest.mark.gui

_JOB_TIMEOUT_S = 120.0
_POLL_INTERVAL_S = 0.001

_INPUTS = GatingInputs(
    gate_level_m=0.0125,
    metal_level_m=0.2,
    density_liquid_kg_per_m3=SourcedValue(7000.0, ("FakeLiquid2000",)),
    density_solid_kg_per_m3=SourcedValue(8000.0, ()),
    gating_mass_kg=5.0,
    loss_coefficient=LossCoefficientInput(
        value=0.5, source_keys=("FakeMu2000",), effective_head_method="fill_profile"
    ),
    gravity_m_per_s2=SourcedValue(10.0, ("FakeGravity2000",)),
    mold_class="sand",
    pour_time=ManualPourTime(pour_time_s=8.0),
    gating_ratio=GatingRatioInput(
        ratio=(1.0, 2.0, 2.0), system_type="unpressurized", source_keys=("FakeRatio2000",)
    ),
    velocity_limit=VelocityLimitInput(
        velocity_limit_m_per_s=SourcedValue(0.5, ("FakeLimit2000",)), verified=True
    ),
    ingates=(IngateInput((0.0, 0.05, 0.0)), IngateInput((0.2, 0.05, 0.0))),
)
"""Fictitious inputs that fit the box of 200 x 100 x 100 mm with the mold top +Z."""

_FROM_FILE = "<td>the input file</td>"
_FROM_PANEL = "<td>the panel Gating inputs</td>"
_PLANE = "<td>the parting plane of the project (the "
_PLANE_FROM_FILE = _PLANE + "input file gives no gate_level_m)</td>"
_PLANE_FROM_PANEL = _PLANE + "field in the panel Gating inputs is empty)</td>"


def _step_box_without_unit(path: Path, size_m: tuple[float, float, float]) -> Path:
    """Write a box with one corner at the origin; its numbers are the size in millimeters."""
    write_step(BRepPrimAPI_MakeBox(*size_m).Shape(), path)
    text, count = re.subn(
        r"GLOBAL_UNCERTAINTY_ASSIGNED_CONTEXT\(\(#\d+\)\)\s*"
        r"GLOBAL_UNIT_ASSIGNED_CONTEXT\s*\(\(#\d+,#\d+,#\d+\)\)",
        "",
        path.read_text(encoding="latin-1"),
    )
    assert count == 1
    path.write_text(text, encoding="latin-1", newline="")
    return path


class _Session:
    """One window with the project ``box.mrcast`` and the inputs of ``inputs.toml``."""

    def __init__(self, app: QApplication, folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.app = app
        self.folder = folder
        self.project = folder / "box.mrcast"
        self.inputs = folder / "inputs.toml"
        self.errors: list[tuple[str, str]] = []
        self.questions: list[str] = []
        self.answer = QMessageBox.StandardButton.Discard
        self.dialogs: list[tuple[Any, ...]] = []
        self.chosen: tuple[str, str] = ("", "")
        monkeypatch.setattr(QMessageBox, "question", self._question)
        monkeypatch.setattr(
            QMessageBox, "exec", lambda box: self.errors.append((box.windowTitle(), box.text()))
        )
        monkeypatch.setattr(QFileDialog, "getSaveFileName", self._choose)
        settings = QSettings(str(folder / "settings.ini"), QSettings.Format.IniFormat)
        self.window: MainWindow = create_main_window(app, settings, language="en", view_3d=False)
        self.window.show()

    def _question(self, *args: Any) -> QMessageBox.StandardButton:
        self.questions.append(args[2])
        return self.answer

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

    def save_project(self) -> None:
        assert self.window.save_current_project()
        self.finish_job()

    def load(self, **changes: Any) -> None:
        values = {field.name: getattr(_INPUTS, field.name) for field in dataclasses.fields(_INPUTS)}
        write_gating_input_file(GatingInputFile(path=self.inputs, **(values | changes)))
        assert self.window.gating_input_panel.load_file(self.inputs)

    def calculate(self) -> None:
        assert self.window.calculate_gating()
        self.finish_job()
        assert self.window.gating_result_panel.result is not None

    def cli_page(self, option: str = "--html") -> Path:
        """What ``mrf gating`` writes for the saved project and the file of the inputs."""
        output = self.folder / f"cli.{option.removeprefix('--')}"
        argv = ["gating", self.project, "--inputs", self.inputs, option, output, "--force"]
        assert cli.main([str(arg) for arg in argv]) == cli.EXIT_OK
        return output


@pytest.fixture
def session(
    qapp: QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    dispose_window: Callable[[QApplication, MainWindow], None],
) -> Iterator[_Session]:
    started = _Session(qapp, tmp_path, monkeypatch)
    yield started
    # Translators are installed application-wide: leave the next test in English.
    started.window.set_language("en")
    started.window.gating_input_panel.clear()
    started.answer = QMessageBox.StandardButton.Discard
    dispose_window(qapp, started.window)


@pytest.fixture
def shown(session: _Session) -> _Session:
    """A session that shows a result."""
    session.new_project()
    session.load()
    session.calculate()
    return session


@pytest.mark.parametrize("language", ["en", "pl"])
@pytest.mark.parametrize("from_plane", [False, True], ids=["entered level", "parting plane"])
def test_the_page_is_that_of_the_command(
    session: _Session, language: str, from_plane: bool
) -> None:
    window = session.window
    window.set_language(language)
    session.new_project()
    window.set_parting_plane(0.0125)
    session.save_project()
    session.load(**({"gate_level_m": None} if from_plane else {}))
    session.calculate()
    output = session.folder / "window.html"
    assert window.export_gating_page(output)

    expected = session.cli_page().read_text("utf-8")
    said, panel = (_PLANE_FROM_FILE, _PLANE_FROM_PANEL) if from_plane else (_FROM_FILE, _FROM_PANEL)
    assert expected.count(said) == 1
    assert output.read_text("utf-8") == expected.replace(said, panel)
    assert session.errors == []
    message = {
        "en": "Gating calculation written: window.html",
        "pl": "Zapisano obliczenie układu wlewowego: window.html",
    }
    assert window.statusBar().currentMessage() == message[language]


def test_the_page_names_the_mold_top_and_the_project(session: _Session) -> None:
    """Another mold top than +z, and a project whose name is not that of its file."""
    session.new_project()
    assert session.window.set_mold_top("-x")
    session.save_project()
    loaded = load_project(session.project)
    renamed = loaded.project.model_copy(update={"name": "A fictitious casting"})
    save_project(renamed, session.project, loaded.files)
    assert session.window.open_project(session.project)
    session.finish_job()
    # Heights along -x: the box lies from -200 mm to 0.
    session.load(gate_level_m=-0.2, metal_level_m=0.1)
    session.calculate()
    output = session.folder / "window.html"
    assert session.window.export_gating_page(output)
    page = output.read_text("utf-8")
    assert "<h1>A fictitious casting</h1>" in page
    assert "<td>-x (the direction the levels were measured along" in page
    expected = session.cli_page().read_text("utf-8")
    assert page == expected.replace(_FROM_FILE, _FROM_PANEL)


def test_an_opened_project_gives_the_page_of_the_command_too(session: _Session) -> None:
    session.new_project()
    session.save_project()
    assert session.window.open_project(session.project)
    session.finish_job()
    session.load()
    session.calculate()
    output = session.folder / "window.html"
    assert session.window.export_gating_page(output)
    expected = session.cli_page().read_text("utf-8")
    assert output.read_text("utf-8") == expected.replace(_FROM_FILE, _FROM_PANEL)


def test_the_warnings_of_reading_the_model_are_in_the_page(shown: _Session) -> None:
    window = shown.window
    imported = window._import_result
    assert imported is not None
    warning = ImportWarning(
        ImportWarningCode.NOT_WATERTIGHT, "A fictitious warning <of the import>."
    )
    window._import_result = dataclasses.replace(imported, warnings=(warning,))
    output = shown.folder / "window.html"
    assert window.export_gating_page(output)
    assert "<li>A fictitious warning &lt;of the import&gt;.</li>" in output.read_text("utf-8")


def test_the_page_names_the_length_unit_chosen_at_the_import(session: _Session) -> None:
    """The box of the other tests, from a file in centimeters."""
    model = session.folder / "box.stl"
    box = trimesh.creation.box(bounds=[[0.0, 0.0, 0.0], [20.0, 10.0, 10.0]])
    box.export(model, file_type="stl")
    assert session.window.create_project(model, "cm", session.project)
    session.finish_job()
    assert session.window.set_mold_top("+z")
    session.save_project()
    session.load()
    session.calculate()
    output = session.folder / "window.html"
    assert session.window.export_gating_page(output)
    page = output.read_text("utf-8")
    scale = '<span data-si="0.01 m" title="0.01 m">0.01 m</span>'
    row = f"<th>Input length unit</th><td>cm (scale to meters {scale} per original unit)</td>"
    assert page.count(row) == 1
    expected = session.cli_page().read_text("utf-8")
    assert page == expected.replace(_FROM_FILE, _FROM_PANEL)


def test_the_page_says_that_the_import_assumed_the_length_unit(session: _Session) -> None:
    """A project that ``mrf import`` made without --unit, opened in the app."""
    model = session.folder / "box.stl"
    box = trimesh.creation.box(bounds=[[0.0, 0.0, 0.0], [200.0, 100.0, 100.0]])
    box.export(model, file_type="stl")
    assert cli.main(["import", str(model), "-o", str(session.project)]) == cli.EXIT_OK
    assert session.window.open_project(session.project)
    session.finish_job()
    assert session.window.set_mold_top("+z")
    session.save_project()
    session.load()
    session.calculate()
    output = session.folder / "window.html"
    assert session.window.export_gating_page(output)
    page = output.read_text("utf-8")
    assert page.count("<th>Input length unit</th><td>mm, assumed (scale to meters ") == 1
    expected = session.cli_page().read_text("utf-8")
    assert page == expected.replace(_FROM_FILE, _FROM_PANEL)


@pytest.mark.parametrize("open_again", [False, True])
def test_the_page_says_that_millimeters_were_assumed_for_a_step_file_without_a_unit(
    session: _Session, open_again: bool
) -> None:
    """Issue #2772: also after the project is opened again, which reads the model again."""
    model = _step_box_without_unit(session.folder / "box.step", (0.2, 0.1, 0.1))
    assert session.window.create_project(model, None, session.project)
    session.finish_job()
    assert session.window.set_mold_top("+z")
    session.save_project()
    if open_again:
        assert session.window.open_project(session.project)
        session.finish_job()
    session.load()
    session.calculate()
    output = session.folder / "window.html"
    assert session.window.export_gating_page(output)
    page = output.read_text("utf-8")
    assert page.count("<th>Input length unit</th><td>mm, assumed (scale to meters ") == 1
    assert page.count("the model file declares no length unit; millimeters were assumed") == 1
    assert "the requested unit" not in page
    expected = session.cli_page().read_text("utf-8")
    assert page == expected.replace(_FROM_FILE, _FROM_PANEL)


def test_the_hash_is_that_of_the_model_the_result_was_calculated_with(shown: _Session) -> None:
    """Not of the file on the disk, which somebody can replace while the result is shown."""
    model = shown.folder / "box.stl"
    digest = hashlib.sha256(model.read_bytes()).hexdigest()
    box = trimesh.creation.box(bounds=[[0.0, 0.0, 0.0], [200.0, 100.0, 90.0]])
    box.export(model, file_type="stl")
    output = shown.folder / "window.html"
    assert shown.window.export_gating_page(output)
    page = output.read_text("utf-8")
    assert "<code>input/box.stl</code>" in page
    assert f"<code>{digest}</code>" in page
    assert hashlib.sha256(model.read_bytes()).hexdigest() not in page


def test_nothing_is_calculated_again(shown: _Session, monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*_args: object) -> None:
        raise AssertionError("calculated again")

    monkeypatch.setattr(main_window_gating, "calculate_gating", fail)
    before = shown.project.read_bytes()
    result = shown.window.gating_result_panel.result
    assert shown.window.export_gating_page(shown.folder / "window.html")
    assert shown.window.gating_result_panel.result is result
    assert shown.project.read_bytes() == before


def test_the_pdf_is_made_from_the_print_variant(
    shown: _Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    pages: list[str] = []

    def render(page: str) -> bytes:
        pages.append(page)
        return b"%PDF fake"

    renderer = SimpleNamespace(html_to_pdf_bytes=render)
    monkeypatch.setitem(sys.modules, "mrfoundry.app.report_pdf", renderer)
    output = shown.folder / "window.pdf"
    assert shown.window.export_gating_page(output)
    assert output.read_bytes() == b"%PDF fake"
    shown.save_project()
    shown.cli_page("--pdf")
    window_page, cli_page = pages
    assert window_page == cli_page.replace(_FROM_FILE, _FROM_PANEL)
    result = shown.window.gating_result_panel.result
    assert result is not None
    assert window_page == render_gating_page(
        _INPUTS,
        result,
        project_name="box",
        model_path="input/box.stl",
        model_sha256=hashlib.sha256((shown.folder / "box.stl").read_bytes()).hexdigest(),
        model_length_unit="mm",
        model_scale_to_m=0.001,
        model_unit_assumed=False,
        mold_top="+z",
        gate_level_source="the panel Gating inputs",
        build_commit=build_versions()[BUILD_COMMIT_KEY],
        app_version=build_versions()[APP_VERSION_KEY],
        for_print=True,
    )


@pytest.mark.usefixtures("pdf_fonts")
def test_the_pdf_opens(shown: _Session) -> None:
    from PySide6.QtPdf import QPdfDocument

    output = shown.folder / "window.pdf"
    assert shown.window.export_gating_page(output)
    document = QPdfDocument()
    assert document.load(str(output)) == QPdfDocument.Error.None_
    title = document.metaData(QPdfDocument.MetaDataField.Title)
    assert title == "box - mrFOUNDRY gating calculation"
    document.close()


# -- when there is a result --------------------------------------------------------------


def test_only_a_shown_result_can_be_exported(session: _Session) -> None:
    window, action = session.window, session.window.export_gating_action
    output = session.folder / "window.html"

    def assert_disabled() -> None:
        assert not action.isEnabled()
        assert not window.export_gating_page_dialog()
        assert not window.export_gating_page(output)
        assert session.dialogs == []
        assert not output.exists()

    assert_disabled()
    session.new_project()
    session.load()
    assert_disabled()
    assert window.calculate_gating()
    assert_disabled()  # while the calculation runs
    session.finish_job()
    assert action.isEnabled()

    window.gating_input_panel.metal_level.edit.setText("210")
    window.gating_input_panel.metal_level.edit.textEdited.emit("210")
    session.app.processEvents()
    assert window.gating_result_panel.result is None
    assert_disabled()  # the result was removed

    session.calculate()
    assert action.isEnabled()
    session.answer = QMessageBox.StandardButton.Discard
    assert window.open_project(session.project)
    assert_disabled()
    session.finish_job()
    assert_disabled()  # another casting


def test_a_parting_height_still_being_typed_removes_the_result_that_used_the_old_one(
    session: _Session,
) -> None:
    window = session.window
    session.new_project()
    window.set_parting_plane(0.0125)
    session.load(gate_level_m=None)
    session.calculate()
    window.parting_plane_panel.offset_spin.lineEdit().setText("20")
    assert not window.export_gating_page_dialog()
    assert window.gating_result_panel.result is None
    assert session.dialogs == []


# -- the dialog --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "pdf_filter", "written"),
    [
        ("box-gating.html", False, "box-gating.html"),
        ("box-gating.html", True, "box-gating.pdf"),
        ("kept", False, "kept.html"),
        ("kept", True, "kept.pdf"),
        ("kept.PDF", False, "kept.PDF"),
        ("box.mrcast", False, "box.mrcast.html"),
    ],
)
def test_the_menu_entry_asks_for_the_file(
    shown: _Session, name: str, pdf_filter: bool, written: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    renderer = SimpleNamespace(html_to_pdf_bytes=lambda _page: b"%PDF fake")
    monkeypatch.setitem(sys.modules, "mrfoundry.app.report_pdf", renderer)
    before = shown.project.read_bytes()
    filters = shown.window.report_file_filters()
    shown.chosen = (str(shown.folder / name), filters[pdf_filter])
    shown.window.export_gating_action.trigger()
    assert shown.dialogs == [
        ("Export gating calculation", str(shown.folder / "box-gating.html"), ";;".join(filters))
    ]
    content = (shown.folder / written).read_bytes()
    assert content.startswith(b"%PDF" if written.lower().endswith("pdf") else b"<!DOCTYPE html>")
    assert shown.project.read_bytes() == before
    assert shown.errors == []


def test_a_cancelled_dialog_writes_nothing(shown: _Session) -> None:
    before = sorted(shown.folder.iterdir())
    assert not shown.window.export_gating_page_dialog()
    assert len(shown.dialogs) == 1
    assert sorted(shown.folder.iterdir()) == before


def test_a_file_found_by_the_added_suffix_is_replaced_only_after_a_question(
    shown: _Session,
) -> None:
    existing = shown.folder / "kept.html"
    existing.write_text("old", encoding="utf-8")
    shown.chosen = (str(shown.folder / "kept"), shown.window.report_file_filters()[0])
    shown.answer = QMessageBox.StandardButton.No
    assert not shown.window.export_gating_page_dialog()
    assert existing.read_text("utf-8") == "old"
    shown.answer = QMessageBox.StandardButton.Yes
    assert shown.window.export_gating_page_dialog()
    assert "gating calculation" in existing.read_text("utf-8")
    assert len(shown.questions) == 2


# -- what is never replaced --------------------------------------------------------------


@pytest.mark.parametrize(
    ("language", "reasons"),
    [
        (
            "en",
            {
                "box.mrcast": "The output file must differ from the project file.",
                "other.MRCAST": "The name ends in .mrcast, the suffix of a project",
                "inputs.toml": "The output file must differ from the file of the gating inputs.",
            },
        ),
        (
            "pl",
            {
                "box.mrcast": "Plik wynikowy musi być inny niż plik projektu.",
                "other.MRCAST": "Nazwa kończy się na .mrcast, czyli rozszerzeniem projektu",
                "inputs.toml": "Plik wynikowy musi być inny niż plik z danymi układu wlewowego.",
            },
        ),
    ],
)
@pytest.mark.parametrize("linked", [False, True], ids=["itself", "through a link"])
def test_a_project_and_the_input_file_are_never_replaced(
    shown: _Session, language: str, reasons: dict[str, str], linked: bool
) -> None:
    window = shown.window
    window.set_language(language)
    (shown.folder / "other.MRCAST").write_bytes(b"another project")
    for name, reason in reasons.items():
        target = output = shown.folder / name
        if linked:
            output = shown.folder / f"{name}.html"
            try:
                output.symlink_to(target)
            except OSError:
                pytest.skip("no symbolic links here")
        before = target.read_bytes()
        assert not window.export_gating_page(output)
        assert target.read_bytes() == before
        _title, text = shown.errors.pop()
        assert output.name in text
        assert reason in text
        assert shown.errors == []


@pytest.mark.parametrize("name", ["other.mrcast.", "other.MRCAST ", ".mrcast"])
def test_a_name_that_windows_would_make_a_project_name_is_refused(
    shown: _Session, name: str
) -> None:
    before = sorted(shown.folder.iterdir())
    assert not shown.window.export_gating_page(shown.folder / name)
    assert "The name ends in .mrcast" in shown.errors[0][1]
    assert sorted(shown.folder.iterdir()) == before


def test_an_error_is_shown_with_its_reason_and_the_old_file_stays(
    shown: _Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    output = shown.folder / "window.html"
    output.write_text("old", encoding="utf-8")
    before = sorted(shown.folder.iterdir())

    def deny(*_args: object) -> None:
        raise PermissionError(errno.EACCES, "Permission denied")

    with monkeypatch.context() as patch:
        patch.setattr("mrfoundry.app.report_export.os.replace", deny)
        assert not shown.window.export_gating_page(output)
    assert shown.errors == [
        (
            "Cannot export gating calculation",
            "The gating calculation window.html could not be written:\n"
            "Access to the file was denied.",
        )
    ]
    assert output.read_text("utf-8") == "old"
    assert sorted(shown.folder.iterdir()) == before, "no temporary file is left"
    assert shown.window.export_gating_action.isEnabled()
    assert shown.window.export_gating_page(output)


def test_a_folder_gone_after_the_file_dialog_is_named(
    shown: _Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = shown.folder / "gone"

    def choose(*_args: Any) -> tuple[str, str]:
        folder.mkdir()
        folder.rmdir()
        return str(folder / "page.html"), "HTML reports (*.html)"

    monkeypatch.setattr(QFileDialog, "getSaveFileName", choose)
    assert not shown.window.export_gating_page_dialog()
    assert shown.errors == [
        (
            "Cannot export gating calculation",
            "The gating calculation page.html could not be written:\n"
            "The folder gone was not found. Create the folder or choose another file.",
        )
    ]
    assert not folder.exists()


def test_a_pdf_without_fonts_is_an_error_with_its_reason(
    shown: _Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mrfoundry.app.report_export import PdfFontsMissingError

    def no_fonts(_page: str) -> bytes:
        raise PdfFontsMissingError("no fonts")

    renderer = SimpleNamespace(html_to_pdf_bytes=no_fonts)
    monkeypatch.setitem(sys.modules, "mrfoundry.app.report_pdf", renderer)
    output = shown.folder / "window.pdf"
    assert not shown.window.export_gating_page(output)
    assert "needs fonts" in shown.errors[0][1]
    assert not output.exists()
