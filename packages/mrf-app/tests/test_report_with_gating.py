"""A gating calculation in the project report: ``mrf report --gating`` and the window.

Every input is fictitious: round numbers, not values of a real alloy, foundry or filter, and source
keys that name no real source.
"""

import os
import re
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import trimesh
from PySide6.QtCore import QEvent, QPoint, QSettings
from PySide6.QtGui import QHelpEvent
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox, QToolTip

from mrfoundry.app import cli, cli_gating, main_window_gating
from mrfoundry.app.main import create_main_window
from mrfoundry.app.main_window import MainWindow
from mrfoundry.project import load_project

_JOB_TIMEOUT_S = 120.0
_POLL_INTERVAL_S = 0.001

_GATE_LEVEL = "gate_level_m = 0.0125\n"
_INPUTS = (
    _GATE_LEVEL
    + """
metal_level_m = 0.2
gating_mass_kg = 5.0
mold_class = "sand"
density_liquid_kg_per_m3 = { value = 7000.0, source_keys = ["FakeLiquid2000"] }
density_solid_kg_per_m3 = { value = 8000.0, source_keys = [] }
gravity_m_per_s2 = { value = 10.0, source_keys = ["FakeGravity2000"] }

[loss_coefficient]
value = 0.5
source_keys = ["FakeMu2000"]
effective_head_method = "fill_profile"

[pour_time.manual]
pour_time_s = 8.0

[gating_ratio]
ratio = [1.0, 2.0, 2.0]
system_type = "unpressurized"
source_keys = ["FakeRatio2000"]

[velocity_limit]
velocity_limit_m_per_s = { value = 0.5, source_keys = ["FakeLimit2000"] }
verified = true

[[ingates]]
point_m = [0.0, 0.05, 0.0]
"""
)
"""Fictitious inputs that fit the box of 200 x 100 x 100 mm with the mold top +Z."""

_HEADING = "<h2>Gating calculation</h2>"
_BY_SAVED = "Export saved version"
_BY_SAVE = "Save and export"
_NOTE = (
    "The report will also show the gating calculation of this window. It was made with the mold "
    "top and the parting plane of this window, also when the project file has others."
)
_OUTDATED = (
    "The gating calculation does not belong to the project any more: an input, the model, the mold "
    "top or the parting plane has changed since. No report was written. Calculate the gating "
    "system again, then export again."
)
_CHANGED_IN_FILE = (
    "The report report.html could not be written:\n"
    "Another program changed the mold top or the parting plane in the project file, so the gating "
    "calculation of this window does not belong to it any more. Use File > Save, which takes over "
    "the change or asks about it, calculate the gating system again, then export again."
)


def _box(path: Path, height_mm: float = 100.0) -> Path:
    box = trimesh.creation.box(bounds=[[0.0, 0.0, 0.0], [200.0, 100.0, height_mm]])
    box.export(path, file_type="stl")
    return path


def _mrf(*args: str | Path) -> int:
    return cli.main([str(arg) for arg in args])


@pytest.fixture
def project(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Path:
    path = tmp_path / "box.mrcast"
    assert _mrf("import", _box(tmp_path / "box.stl"), "--unit", "mm", "-o", path) == cli.EXIT_OK
    assert _mrf("set-mold", path, "--top", "+z", "--parting-height", "12.5") == cli.EXIT_OK
    capsys.readouterr()
    return path


@pytest.fixture
def inputs(tmp_path: Path) -> Path:
    path = tmp_path / "inputs.toml"
    path.write_text(_INPUTS, encoding="utf-8")
    return path


@pytest.fixture
def pdf_pages(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The pages given to the PDF writer, which is replaced: the container may have no fonts."""
    pages: list[str] = []

    def render(page: str) -> bytes:
        pages.append(page)
        return b"%PDF fake"

    renderer = SimpleNamespace(html_to_pdf_bytes=render)
    monkeypatch.setitem(sys.modules, "mrfoundry.app.report_pdf", renderer)
    return pages


# -- the command ---------------------------------------------------------------------------


def _gating_section(page: str) -> str:
    """The part of a page of ``mrf gating`` or of a report that shows the result."""
    (section,) = re.findall(
        r"<p><strong>This model is not validated.*?</section>", page, flags=re.DOTALL
    )
    return str(section)


@pytest.mark.parametrize("from_plane", [False, True], ids=["entered level", "parting plane"])
def test_the_report_has_the_numbers_of_mrf_gating(
    project: Path, inputs: Path, from_plane: bool, capsys: pytest.CaptureFixture[str]
) -> None:
    if from_plane:
        inputs.write_text(_INPUTS.replace(_GATE_LEVEL, ""), encoding="utf-8")
    page, report = project.with_name("gating.html"), project.with_name("report.html")
    assert _mrf("gating", project, "--inputs", inputs, "--html", page) == cli.EXIT_OK
    gating_err = capsys.readouterr().err
    before = project.read_bytes()
    assert _mrf("report", project, "-o", report, "--gating", inputs) == cli.EXIT_OK
    out, err = capsys.readouterr()
    assert out == f"wrote {report}\n"
    assert err == gating_err
    assert "warning: " in err  # the solid density has no source
    assert project.read_bytes() == before

    text = report.read_text("utf-8")
    numbers = re.compile(r'data-si="[^"]*"')
    expected = numbers.findall(_gating_section(page.read_text("utf-8")))
    assert len(expected) > 20
    assert numbers.findall(_gating_section(text)) == expected
    assert "the input file <code>inputs.toml</code>" in text
    source = (
        "the parting plane of the project (the input file gives no gate_level_m)"
        if from_plane
        else "the input file"
    )
    assert f"<th>Calculated with gate level from</th><td>{source}</td>" in text


def test_a_report_without_the_option_has_no_calculation(
    project: Path, inputs: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("calculated")

    monkeypatch.setattr(cli_gating, "_calculate", fail)
    report = project.with_name("report.html")
    assert _mrf("report", project, "-o", report) == cli.EXIT_OK
    assert _HEADING not in report.read_text("utf-8")


def test_the_pdf_of_the_command_has_the_calculation(
    project: Path, inputs: Path, pdf_pages: list[str]
) -> None:
    report = project.with_name("report.pdf")
    assert _mrf("report", project, "-o", report, "--gating", inputs) == cli.EXIT_OK
    assert report.read_bytes() == b"%PDF fake"
    (page,) = pdf_pages
    assert _HEADING in page


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        (("metal_level_m = 0.2\n", ""), "metal_level_m"),
        (("metal_level_m", "metal_level_mm"), "metal_level_mm"),
        (("[[ingates]]", "[[ingates"), "inputs.toml"),
        (("metal_level_m = 0.2", "metal_level_m = 0.001"), "above the reference gate level"),
        ((_GATE_LEVEL, _GATE_LEVEL + "mold_top = [1.0, 0.0, 0.0]\n"), "mold_top: the levels were"),
    ],
    ids=["missing", "unknown", "no TOML", "refused by the calculation", "another mold top"],
)
def test_a_wrong_input_file_gives_the_message_of_mrf_gating_and_no_report(
    project: Path,
    inputs: Path,
    change: tuple[str, str],
    reason: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert _INPUTS.count(change[0]) == 1
    inputs.write_text(_INPUTS.replace(*change), encoding="utf-8")
    assert _mrf("gating", project, "--inputs", inputs) == cli.EXIT_ERROR
    expected = capsys.readouterr().err
    assert reason in expected
    report = project.with_name("report.html")
    report.write_text("the old report", encoding="utf-8")
    options = ("--gating", inputs, "--force")
    assert _mrf("report", project, "-o", report, *options) == cli.EXIT_ERROR
    assert capsys.readouterr() == ("", expected)
    assert report.read_text("utf-8") == "the old report"


def test_a_missing_input_file_gives_the_message_of_mrf_gating(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    missing, report = project.with_name("missing.toml"), project.with_name("report.html")
    assert _mrf("gating", project, "--inputs", missing) == cli.EXIT_ERROR
    expected = capsys.readouterr().err
    assert _mrf("report", project, "-o", report, "--gating", missing) == cli.EXIT_ERROR
    assert capsys.readouterr().err == expected
    assert not report.exists()


def test_the_report_never_replaces_the_input_file(
    project: Path, inputs: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    for options in ((), ("--force",)):
        code = _mrf("report", project, "-o", inputs, "--gating", inputs, *options)
        assert code == cli.EXIT_ERROR
        assert capsys.readouterr().err == (
            f"error: the report file must differ from the input file: {inputs}\n"
        )
    assert inputs.read_text("utf-8") == _INPUTS


@pytest.mark.skipif(sys.platform != "linux", reason="other systems refuse such a name")
def test_an_input_file_name_that_is_not_valid_text(project: Path, inputs: Path) -> None:
    odd = inputs.rename(inputs.with_name(os.fsdecode(b"bad\xff.toml")))
    report = project.with_name("report.html")
    assert _mrf("report", project, "-o", report, "--gating", odd) == cli.EXIT_OK
    assert "<code>bad\N{REPLACEMENT CHARACTER}.toml</code>" in report.read_text("utf-8")


# -- the window ----------------------------------------------------------------------------


class _Session:
    """A window with ``box.mrcast`` open; message boxes are recorded and answered."""

    def __init__(self, app: QApplication, project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.app, self.project = app, project
        self.report = project.with_name("report.html")
        self.boxes: list[tuple[str, str]] = []
        self.answer = ""
        self.file_dialogs = 0
        monkeypatch.setattr(QMessageBox, "exec", lambda box: self._exec(box))
        monkeypatch.setattr(
            QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.Discard
        )
        monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: self._choose(*args))
        self.on_file_dialog: Callable[[], object] = lambda: None
        settings = QSettings(str(project.with_name("s.ini")), QSettings.Format.IniFormat)
        self.window: MainWindow = create_main_window(app, settings, language="en", view_3d=False)
        self.window.show()
        assert self.window.open_project(project)
        self.finish_job()

    def _exec(self, box: QMessageBox) -> int:
        self.boxes.append((box.windowTitle(), box.text()))
        for button in box.buttons():
            if button.text().replace("&", "") == self.answer:
                button.click()
        return 0

    def _choose(self, *_args: Any) -> tuple[str, str]:
        self.file_dialogs += 1
        self.on_file_dialog()
        return str(self.report), ""

    def finish_job(self) -> None:
        deadline = time.monotonic() + _JOB_TIMEOUT_S
        while self.window.is_busy:
            assert time.monotonic() < deadline, "the background job did not finish"
            self.app.processEvents()
            time.sleep(_POLL_INTERVAL_S)
        self.app.processEvents()

    def calculate(self, inputs: Path) -> None:
        assert self.window.gating_input_panel.load_file(inputs)
        assert self.window.calculate_gating()
        self.finish_job()
        assert self.window.gating_result_panel.result is not None

    def export(self) -> None:
        self.window.export_report_with_gating_action.trigger()
        self.finish_job()

    def edit_an_input(self) -> None:
        edit = self.window.gating_input_panel.metal_level.edit
        edit.setText("210")
        edit.textEdited.emit("210")


@pytest.fixture
def session(
    qapp: QApplication,
    project: Path,
    monkeypatch: pytest.MonkeyPatch,
    dispose_window: Callable[[QApplication, MainWindow], None],
) -> Iterator[_Session]:
    started = _Session(qapp, project, monkeypatch)
    yield started
    started.window.set_language("en")
    started.window.gating_input_panel.clear()
    dispose_window(qapp, started.window)


def _without_input_file(text: str) -> str:
    """A report of the command in the words of the window for where the calculation is from."""
    text = text.replace("the input file <code>inputs.toml</code>", "the open window of the app")
    return text.replace("<td>the input file</td>", "<td>the panel Gating inputs</td>").replace(
        "(the input file gives no gate_level_m)", "(the field in the panel Gating inputs is empty)"
    )


@pytest.mark.gui
@pytest.mark.parametrize("from_plane", [False, True], ids=["entered level", "parting plane"])
@pytest.mark.parametrize("suffix", [".html", ".pdf"])
def test_the_report_of_the_window_is_that_of_the_command(
    session: _Session, inputs: Path, from_plane: bool, suffix: str, pdf_pages: list[str]
) -> None:
    if from_plane:
        inputs.write_text(_INPUTS.replace(_GATE_LEVEL, ""), encoding="utf-8")
    session.calculate(inputs)
    session.report = session.project.with_name(f"report{suffix}")
    session.export()
    assert session.boxes == []
    assert session.window.statusBar().currentMessage() == f"Report written: report{suffix}"
    command = session.project.with_name(f"command{suffix}")
    assert _mrf("report", session.project, "-o", command, "--gating", inputs) == cli.EXIT_OK
    if suffix == ".pdf":
        window_page, command_page = pdf_pages
    else:
        window_page, command_page = (p.read_text("utf-8") for p in (session.report, command))
    assert _HEADING in window_page
    assert window_page == _without_input_file(command_page)


@pytest.mark.gui
def test_the_export_without_the_choice_has_no_calculation(session: _Session, inputs: Path) -> None:
    session.calculate(inputs)
    session.window.export_report_action.trigger()
    session.finish_job()
    command = session.project.with_name("command.html")
    assert _mrf("report", session.project, "-o", command) == cli.EXIT_OK
    assert session.report.read_bytes() == command.read_bytes()
    assert session.boxes == []


@pytest.mark.gui
def test_nothing_is_calculated_again(
    session: _Session, inputs: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session.calculate(inputs)

    def fail(*_args: object) -> None:
        raise AssertionError("calculated again")

    monkeypatch.setattr(main_window_gating, "calculate_gating", fail)
    before = session.project.read_bytes()
    session.export()
    assert _HEADING in session.report.read_text("utf-8")
    assert session.project.read_bytes() == before


@pytest.mark.gui
@pytest.mark.parametrize("language", ["en", "pl"])
def test_the_entry_is_disabled_with_the_reason_without_a_current_result(
    session: _Session, inputs: Path, language: str
) -> None:
    window, action = session.window, session.window.export_report_with_gating_action
    window.set_language(language)
    tips: list[str] = []

    def assert_disabled() -> None:
        assert not action.isEnabled()
        assert not window.export_report_with_gating_dialog()
        assert session.file_dialogs == 0
        tips.append(action.statusTip())

    assert_disabled()
    session.calculate(inputs)
    assert action.isEnabled()
    tips.append(action.statusTip())
    session.edit_an_input()
    assert_disabled()
    assert window.export_report_action.isEnabled()
    assert len(set(tips)) == 3
    if language == "en":
        assert tips[0] == (
            "Not available: the panel Gating calculation has no result. Use Analysis > Calculate "
            "gating system first."
        )
        assert tips[2] == (
            "The result was removed: an input, the model, the mold top or the parting plane has "
            "changed since. Calculate again."
        )


@pytest.mark.gui
def test_pointing_at_the_disabled_entry_shows_the_reason(session: _Session) -> None:
    window = session.window
    menu, action = window.file_menu, window.export_report_with_gating_action
    menu.popup(window.mapToGlobal(QPoint(0, 0)))
    session.app.processEvents()
    try:
        shown = []
        for entry in (window.export_report_action, action):
            point = menu.actionGeometry(entry).center()
            event = QHelpEvent(QEvent.Type.ToolTip, point, menu.mapToGlobal(point))
            session.app.sendEvent(menu, event)
            shown.append(QToolTip.text())
        assert shown == ["", action.statusTip()]
        assert not action.isEnabled()
    finally:
        QToolTip.hideText()
        menu.close()


@pytest.mark.gui
def test_a_result_that_goes_before_the_report_is_made_is_refused(
    session: _Session, inputs: Path
) -> None:
    session.calculate(inputs)
    session.on_file_dialog = session.edit_an_input
    session.export()
    assert session.boxes == [("Cannot export report", _OUTDATED)]
    assert not session.report.exists()


@pytest.mark.gui
def test_a_parting_height_still_being_typed_is_refused(session: _Session, inputs: Path) -> None:
    inputs.write_text(_INPUTS.replace(_GATE_LEVEL, ""), encoding="utf-8")
    session.calculate(inputs)
    session.window.parting_plane_panel.offset_spin.lineEdit().setText("20")
    session.export()
    assert session.boxes == [("Cannot export report", _OUTDATED)]
    assert session.file_dialogs == 0


@pytest.mark.gui
def test_the_saved_version_shows_the_calculation_and_says_what_the_project_stores(
    session: _Session, inputs: Path
) -> None:
    inputs.write_text(_INPUTS.replace(_GATE_LEVEL, ""), encoding="utf-8")
    session.window.set_parting_plane(0.025)
    session.calculate(inputs)
    session.answer = _BY_SAVED
    session.export()
    ((title, text),) = session.boxes
    assert title == "Unsaved changes"
    assert text.startswith("The project box.mrcast has unsaved changes that the report would not")
    assert text.endswith(f"\n\n{_NOTE}")
    page = session.report.read_text("utf-8")
    assert (
        "<td>the parting plane set in the open window and not saved (the field in the panel Gating "
        "inputs is empty); the project stores another parting plane</td>"
    ) in page
    assert 'data-si="0.025 m"' in _gating_section(page)


@pytest.mark.gui
def test_the_saved_version_names_another_mold_top(session: _Session, inputs: Path) -> None:
    assert session.window.set_mold_top("-z")
    inputs.write_text(_INPUTS.replace(_GATE_LEVEL, "gate_level_m = -0.0875\n"), encoding="utf-8")
    session.calculate(inputs)
    session.answer = _BY_SAVED
    session.export()
    page = session.report.read_text("utf-8")
    assert "<strong>the project stores another mold top</strong>" in page
    assert "<td>the panel Gating inputs</td>" in page


@pytest.mark.gui
def test_the_same_height_along_another_mold_top_is_another_plane(
    session: _Session, inputs: Path
) -> None:
    """The project stores 12.5 mm along +y; the window has 12.5 mm along +z, not saved."""
    inputs.write_text(_INPUTS.replace(_GATE_LEVEL, ""), encoding="utf-8")
    options = ("--top", "+y", "--parting-height", "12.5")
    assert _mrf("set-mold", session.project, *options) == cli.EXIT_OK
    assert session.window.open_project(session.project)
    session.finish_job()
    assert session.window.set_mold_top("+z")
    session.window.set_parting_plane(0.0125)
    session.calculate(inputs)
    session.answer = _BY_SAVED
    session.export()
    page = session.report.read_text("utf-8")
    assert "inputs is empty); the project stores another parting plane</td>" in page
    assert "<strong>the project stores another mold top</strong>" in page


@pytest.mark.gui
def test_the_saved_version_says_that_the_project_stores_no_plane(
    session: _Session, inputs: Path
) -> None:
    inputs.write_text(_INPUTS.replace(_GATE_LEVEL, ""), encoding="utf-8")
    assert _mrf("set-mold", session.project, "--no-parting-plane") == cli.EXIT_OK
    assert session.window.open_project(session.project)
    session.finish_job()
    session.window.set_parting_plane(0.0125)
    session.calculate(inputs)
    session.answer = _BY_SAVED
    session.export()
    page = session.report.read_text("utf-8")
    assert "inputs is empty); the project stores no parting plane</td>" in page


@pytest.mark.gui
def test_the_entry_is_disabled_while_a_job_runs(session: _Session, inputs: Path) -> None:
    session.calculate(inputs)
    action = session.window.export_report_with_gating_action
    assert session.window.export_report(session.report)
    assert not action.isEnabled()
    session.finish_job()
    assert action.isEnabled()


@pytest.mark.gui
def test_save_and_export_shows_the_saved_settings(session: _Session, inputs: Path) -> None:
    inputs.write_text(_INPUTS.replace(_GATE_LEVEL, ""), encoding="utf-8")
    session.window.set_parting_plane(0.025)
    session.calculate(inputs)
    session.answer = _BY_SAVE
    session.export()
    assert len(session.boxes) == 1
    page = session.report.read_text("utf-8")
    assert "<td>the parting plane of the project (the field in the panel" in page
    assert "the project stores" not in _gating_section(page)


@pytest.mark.gui
@pytest.mark.parametrize("from_plane", [False, True], ids=["entered level", "parting plane"])
@pytest.mark.parametrize("change", ["top", "plane"])
def test_a_mold_setting_that_another_program_changed(
    session: _Session, inputs: Path, from_plane: bool, change: str
) -> None:
    if from_plane:
        inputs.write_text(_INPUTS.replace(_GATE_LEVEL, ""), encoding="utf-8")
    session.calculate(inputs)
    options = ("--top=-z",) if change == "top" else ("--parting-height", "30")
    assert _mrf("set-mold", session.project, *options) == cli.EXIT_OK
    session.export()
    if change == "plane" and not from_plane:  # the calculation did not use the plane
        assert [title for title, _ in session.boxes] == ["Report differs from the window"]
        assert _HEADING in session.report.read_text("utf-8")
        return
    assert session.boxes == [("Cannot export report", _CHANGED_IN_FILE)]
    assert not session.report.exists()


@pytest.mark.gui
def test_a_save_that_takes_over_another_plane_ends_the_export(
    session: _Session, inputs: Path
) -> None:
    """The question before the export saves; the save then changes what was calculated with."""
    inputs.write_text(_INPUTS.replace(_GATE_LEVEL, ""), encoding="utf-8")
    session.calculate(inputs)
    session.window._set_modified(True)
    assert _mrf("set-mold", session.project, "--parting-height", "30") == cli.EXIT_OK
    session.answer = _BY_SAVE
    session.export()
    assert session.boxes[-1] == ("Cannot export report", _OUTDATED)
    assert not session.report.exists()


@pytest.mark.gui
def test_another_model_in_the_file_is_refused(session: _Session, inputs: Path) -> None:
    session.calculate(inputs)
    other = _box(session.project.with_name("other.stl"), height_mm=90.0)
    options = ("--unit", "mm", "--force", "-o", session.project)
    assert _mrf("import", other, *options) == cli.EXIT_OK
    session.export()
    ((title, text),) = session.boxes
    assert title == "Cannot export report"
    assert "The project file was replaced by another program." in text
    assert not session.report.exists()


@pytest.mark.gui
def test_the_window_never_replaces_the_file_of_the_inputs(session: _Session, inputs: Path) -> None:
    session.calculate(inputs)
    assert not session.window.export_report(inputs, gating=session.window._gating.shown)
    assert session.boxes == [
        (
            "Cannot export report",
            "The report inputs.toml could not be written:\n"
            "The output file must differ from the file of the gating inputs.",
        )
    ]
    assert inputs.read_text("utf-8") == _INPUTS


@pytest.mark.gui
def test_save_as_goes_on_with_the_calculation(session: _Session, inputs: Path) -> None:
    """The file holds another model, so the question offers only File > Save as."""
    session.calculate(inputs)
    session.window._file_holds_another_model = True
    session.window._set_modified(True)
    copy = session.project.with_name("copy.mrcast")
    names = iter([copy, session.report])
    session.report = copy

    def next_name() -> None:
        session.report = next(names)

    session.on_file_dialog = next_name
    session.answer = "Save as..."
    session.export()
    assert load_project(copy).project.casting_model is not None
    assert _HEADING in session.report.read_text("utf-8")
    assert len(session.boxes) == 1
    assert session.boxes[0][1].endswith(_NOTE)


# -- the documentation ---------------------------------------------------------------------


def test_docs_and_the_usage_line_have_the_help_of_the_command(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("COLUMNS", "80")
    with pytest.raises(SystemExit):
        cli.main(["report", "--help"])
    text = capsys.readouterr().out
    docs = Path(__file__).resolve().parents[3] / "docs" / "cli.md"
    assert f"$ mrf report --help\n{text}```" in docs.read_text(encoding="utf-8")
    assert cli.__doc__ is not None
    (line,) = re.findall(r"^    mrf report .*(?:\n {5,}.*)*", cli.__doc__, re.MULTILINE)
    assert "[--gating FILE]" in line
