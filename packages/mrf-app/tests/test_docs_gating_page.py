"""The worked example of ``docs/user/gating.md`` is what the program does.

The test follows the page: it types the values of the two input tables into the window, calculates,
changes the gating ratio, calculates again, and compares the numbers of the two result tables with
the cells that the window shows. The input file and the output of ``mrf gating`` on the page are
compared with the file that the panel saves and with a run of the command.

The quoted names of fields and buttons are checked by ``test_docs_ui_quotes.py``; here the menu
paths, which the page writes in bold, are looked up in the menus of the window.
"""

import re
import shlex
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
import trimesh
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFileDialog,
    QLineEdit,
    QMenu,
    QMessageBox,
    QTableWidget,
    QWidget,
)

from mrfoundry.app import cli, gating_input_file
from mrfoundry.app.gating_input_file import read_gating_input_file
from mrfoundry.app.main import create_main_window
from mrfoundry.app.main_window import MainWindow
from mrfoundry.report import gating_section

pytestmark = pytest.mark.gui

PAGE = Path(__file__).resolve().parents[3] / "docs" / "user" / "gating.md"
DESKTOP_PAGE = PAGE.parents[1] / "desktop-app.md"
_JOB_TIMEOUT_S = 120.0
_POLL_INTERVAL_S = 0.001
_SETTLE_PASSES = 10
_INPUT_HEADER = ["Section", "Field", "Value", "Source key"]
_RESULT_COLUMNS = ["Ratio 1 : 2 : 2", "Ratio 1 : 2 : 3", "Unit"]
_INGATE_COLUMNS = {"Area": 3, "Flow": 4, "Velocity": 5, "Velocity check": 7}
"""The column of the ingate table for each row of the page."""


def _page() -> str:
    return PAGE.read_text(encoding="utf-8")


def _tables() -> list[list[list[str]]]:
    """Every table of the page as rows of cells without their quotes; the header comes first."""
    tables: list[list[list[str]]] = []
    inside = False
    for line in _page().splitlines():
        if not line.startswith("|"):
            inside = False
            continue
        if not inside:
            tables.append([])
            inside = True
        cells = [cell.strip().strip('"') for cell in line.strip().strip("|").split("|")]
        if set(cells) != {"---"}:
            tables[-1].append(cells)
    return tables


def _results(first_header: str) -> list[list[str]]:
    header = [first_header, *_RESULT_COLUMNS]
    (table,) = [table for table in _tables() if table[0] == header]
    return table[1:]


def _fenced(language: str) -> str:
    (block,) = re.findall(rf"^```{language}\n(.*?)^```$", _page(), re.MULTILINE | re.DOTALL)
    return str(block)


class _Session:
    """The window with the project of the example."""

    def __init__(self, app: QApplication, folder: Path) -> None:
        self.app = app
        self.project = folder / "block.mrcast"
        model = folder / "block.stl"
        block = trimesh.creation.box(bounds=[[0.0, 0.0, 0.0], [120.0, 80.0, 40.0]])
        block.export(model, file_type="stl")
        settings = QSettings(str(folder / "settings.ini"), QSettings.Format.IniFormat)
        self.window: MainWindow = create_main_window(app, settings, language="en", view_3d=False)
        self.window.show()
        assert self.window.create_project(model, "mm", self.project)
        self.finish_job()
        assert self.window.set_mold_top("+z")
        self.window.set_parting_plane(0.02)
        self.settle()

    def finish_job(self) -> None:
        deadline = time.monotonic() + _JOB_TIMEOUT_S
        while self.window.is_busy:
            assert time.monotonic() < deadline, "the background job did not finish"
            self.app.processEvents()
            time.sleep(_POLL_INTERVAL_S)
        self.settle()

    def settle(self) -> None:
        for _ in range(_SETTLE_PASSES):
            self.app.processEvents()

    def enter(self, name: str, text: str) -> None:
        """Enter ``text`` into the field with the accessible name ``name``."""
        (editor,) = [
            widget
            for widget in self.window.gating_input_panel.findChildren(QWidget)
            if widget.accessibleName() == name and isinstance(widget, QLineEdit | QComboBox)
        ]
        assert editor.isVisibleTo(self.window.gating_input_panel), name
        if isinstance(editor, QLineEdit):
            editor.setText(text)
        else:
            index = editor.findText(text)
            assert index > 0, f"{name} has no choice {text!r}"
            editor.setCurrentIndex(index)

    def calculate(self) -> None:
        panel = self.window.gating_input_panel
        assert panel.calculate_button.isEnabled(), panel.calculate_label.text()
        panel.calculate_button.click()
        self.finish_job()


@pytest.fixture
def session(
    qapp: QApplication,
    tmp_path: Path,
    dispose_window: Callable[[QApplication, MainWindow], None],
) -> Iterator[_Session]:
    started = _Session(qapp, tmp_path)
    yield started
    started.window.gating_input_panel.clear()
    assert started.window.save_current_project()
    started.finish_job()
    dispose_window(qapp, started.window)


def _enter_table(session: _Session, rows: list[list[str]]) -> None:
    for section, field, value, key in rows:
        one_ingate = re.fullmatch(r"Ingate \d+", section)
        name = f"{section}: {field}" if one_ingate else field
        session.enter(name, value)
        if key:
            owner = section if section == "Gating ratio" else field
            session.enter(f"{owner}: Source keys, separated by commas", key)


def _text(table: QTableWidget, row: int, column: int) -> str:
    item = table.item(row, column)
    return "" if item is None else item.text()


def _shown_values(session: _Session) -> dict[str, tuple[str, str]]:
    table = session.window.gating_result_panel.value_table
    return {
        _text(table, row, 0): (_text(table, row, 1), _text(table, row, 2))
        for row in range(table.rowCount())
        if _text(table, row, 1)
    }


def _check_results(session: _Session, column: int) -> None:
    """Compare the window with the ``column`` (1 or 2) of the result tables of the page."""
    values = _shown_values(session)
    page = {row[0]: (row[column], row[3]) for row in _results("Quantity")}
    assert page == {name: values[name] for name in page}

    ingates = session.window.gating_result_panel.ingate_table
    assert ingates.rowCount() == 2
    rows = {row[0]: row for row in _results("Each ingate")}
    assert rows.keys() == _INGATE_COLUMNS.keys()
    for number in range(2):
        shown = {
            name: _text(ingates, number, ingate_column)
            for name, ingate_column in _INGATE_COLUMNS.items()
        }
        assert {name: row[column] for name, row in rows.items()} == shown
    for name in ("Area", "Flow", "Velocity"):
        heading = ingates.horizontalHeaderItem(_INGATE_COLUMNS[name])
        assert heading is not None
        assert heading.text() == f"{name}\n({rows[name][3]})"


def test_the_example_shows_what_the_program_calculates(
    session: _Session, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    window = session.window
    inputs, results = window.gating_input_panel, window.gating_result_panel
    page = " ".join(_page().split())
    # What _Session builds, and the change that is made below.
    assert "a block of 120 x 80 x 40 mm with one corner at the origin of the model" in page
    assert "choose **Orientation > Mold top: +Z**" in page
    assert "set the height to 20 mm" in page
    assert 'set "All ingates in total (relative area)" to 3.' in page
    window.gating_inputs_action.trigger()
    first, second = [table[1:] for table in _tables() if table[0] == _INPUT_HEADER]
    _enter_table(session, first)
    inputs.ingates.add_button.click()
    session.settle()
    _enter_table(session, second)
    assert inputs.gate_level.is_blank
    assert "parting plane of the project, 20 mm" in inputs.gate_level_note.text()
    casting = "The bottom of the casting is at 0 mm, its top at 40 mm."
    assert casting in inputs.levels_note.text()
    assert f'the panel says "{casting}"' in page

    session.calculate()
    _check_results(session, 1)
    assert "there is one warning for each" in page
    warnings = results.warnings_text().splitlines()[1:]
    assert len(warnings) == 2
    assert f'"{warnings[0].removeprefix("• ")}"' in page

    session.enter("All ingates in total (relative area)", "3")
    assert results.result is None
    removed = results.note_label.text().removesuffix(" Calculate again.")
    assert f'"{removed}" and "Calculate again."' in page
    session.calculate()
    _check_results(session, 2)
    assert results.warnings_text() == "No warnings."

    folder = session.project.parent
    saved, printed = folder / "gating.toml", folder / "page.toml"
    assert inputs.save_file(saved)
    printed.write_text(_fenced("toml"), encoding="utf-8")
    assert _content(printed) == _content(saved)

    assert window.save_current_project()
    session.finish_job()
    command, shown = _fenced("text").removeprefix("$ ").split("\n", 1)
    monkeypatch.chdir(folder)
    capsys.readouterr()
    assert cli.main(shlex.split(command)[1:]) == cli.EXIT_OK
    captured = capsys.readouterr()
    _check_excerpt(shown, captured.out + captured.err)

    (command,) = re.findall(r"`mrf (gating block\.mrcast [^`]*--html [^`]*)`", page)
    assert cli.main(shlex.split(command)) == cli.EXIT_OK
    written = (folder / "gating.html").read_text(encoding="utf-8")
    assert "<h3>Limits of the model</h3>" in written
    assert (folder / "gating.pdf").read_bytes().startswith(b"%PDF-")


def _check_excerpt(shown: str, printed: str) -> None:
    """Check that ``shown`` is ``printed`` with some lines left out, each time at a ``...``."""
    pattern = "".join(
        r"(?:.*\n)+?" if line == "..." else re.escape(line) + r"\n" for line in shown.splitlines()
    )
    assert re.fullmatch(pattern, printed), f"{shown}\nis no excerpt of\n{printed}"


def _content(path: Path) -> dict[str, object]:
    return {
        name: value for name, value in vars(read_gating_input_file(path)).items() if name != "path"
    }


def _plain(text: str) -> str:
    """The text of a menu entry without its mnemonic, also without a number put there for one."""
    return re.sub(r"^&\d ", "", text).replace("&", "")


def _menu_paths(menu: QMenu, parents: str = "") -> Iterator[str]:
    path = f"{parents}{_plain(menu.title())}"
    yield path
    for action in menu.actions():
        submenu = action.menu()
        if isinstance(submenu, QMenu):
            yield from _menu_paths(submenu, f"{path} > ")
        else:
            yield f"{path} > {_plain(action.text())}"


def test_the_menu_paths_exist(session: _Session) -> None:
    menus = [action.menu() for action in session.window.menuBar().actions()]
    paths = {path for menu in menus if isinstance(menu, QMenu) for path in _menu_paths(menu)}
    text = " ".join(_page().split())
    named = {path for path in re.findall(r"\*\*([^*]+)\*\*", text) if " > " in path}
    assert "Analysis > Gating inputs" in named
    assert "Analysis > Calculate gating system" in named
    assert named <= paths
    assert {"View", "Orientation"} <= paths


def test_the_page_says_what_the_calculation_is_not() -> None:
    text = " ".join(_page().split())
    assert "**The model is not validated against measured pours.**" in text
    assert "**The program has no default for any physical value.**" in text
    assert "**Neither the inputs nor the result are stored in the project.**" in text
    assert "**Every input in this example is invented.**" in text
    # A key with this prefix names no source, as in the tests of the calculation.
    keys = {row[3] for table in _tables() if table[0] == _INPUT_HEADER for row in table[1:]}
    assert all(key.startswith("Fake") for key in keys - {""})


def test_the_page_lists_the_limits_of_the_model() -> None:
    """The list is that of the HTML page and the PDF, in the words of the window.

    A test of ``mrf-report`` compares that list with the module docstring of
    ``mrfoundry.workflow.gating``. When this test fails, update the page.
    """
    (section,) = re.findall(r"^### Limits of the model\n(.*?)^### ", _page(), re.M | re.S)
    bullets = [
        " ".join(bullet.split())
        for bullet in re.findall(r"^- (.*?)(?=^- |^$)", section, re.M | re.S)
    ]
    words = {
        "loss coefficient mu ": "loss coefficient μ ",
        "the ratio of the peak flow to the mean flow": 'the "Peak-to-mean flow ratio"',
    }
    limits = "\n".join(gating_section._LIMITS)
    for report, window in words.items():
        assert limits.count(report) == 1
        limits = limits.replace(report, window)
    assert bullets == limits.split("\n")

    text = " ".join(section.split())
    assert "write the calculation to a file; see [Export the result](#export-the-result)." in text
    (export,) = re.findall(r"^### Export the result\n(.*?)^### ", _page(), re.M | re.S)
    assert (
        "The file has the inputs, the result, the warnings and the [limits of the model]"
        "(#limits-of-the-model)." in " ".join(export.split())
    )
    assert (
        "There is also a warning when you enter risers, when the metal level is below the top of "
        'the casting, and when the mold is a "permanent mold": "The choke formula is stated for '
        'gravity pouring into sand molds, but the mold is a permanent mold."' in text
    )
    start = _page().split("\n## ")[0]
    assert "[Limits of the model](#limits-of-the-model)" in start


def _enter_example(session: _Session) -> None:
    first, second = [table[1:] for table in _tables() if table[0] == _INPUT_HEADER]
    session.window.gating_inputs_action.trigger()
    _enter_table(session, first)
    session.window.gating_input_panel.ingates.add_button.click()
    session.settle()
    _enter_table(session, second)


def test_the_mass_basis_changes_the_pour_time_without_a_warning(session: _Session) -> None:
    """The section about the pour time; the coefficient and the chart are invented."""
    inputs, results = session.window.gating_input_panel, session.window.gating_result_panel
    page = " ".join(_page().split())
    assert (
        "gives another pour time, and so other areas, and no warning says that the choice is wrong."
        in page
    )
    _enter_example(session)
    session.enter("All ingates in total (relative area)", "3")

    def calculated(basis: str) -> list[float]:
        shown = []
        for mass in ("casting mass", "gross poured mass"):
            session.enter(basis, mass)
            session.calculate()
            assert results.warnings_text() == "No warnings."
            values = _shown_values(session)
            shown.append((values["Pour time"][0], values["Choke area"][0]))
        assert shown[0][0] != shown[1][0]
        assert shown[0][1] != shown[1][1]
        return [float(time_s) for time_s, _ in shown]

    session.enter("Method", "from the square root of the mass")
    session.enter("Pour time coefficient (s/√kg)", "2")
    session.enter("Pour time coefficient (s/√kg): Source keys, separated by commas", "FakeTime2000")
    masses = {row[0]: float(row[1]) for row in _results("Quantity") if row[3] == "kg"}
    expected = [2 * masses[name] ** 0.5 for name in ("Casting mass", "Gross poured mass")]
    assert calculated("Mass the coefficient is stated for") == pytest.approx(expected, abs=1e-3)

    assert "A chart needs at least two points, and the mass must rise" in page
    session.enter("Method", "from the chart of the foundry")
    assert len(inputs.chart_points.rows) == 2
    assert not inputs.chart_points.rows[0].remove_button.isEnabled()
    for number, (mass, time_s) in enumerate((("5", "3"), ("1", "5")), start=1):
        session.enter(f"Point {number}: Mass (kg)", mass)
        session.enter(f"Point {number}: Pour time (s)", time_s)
    session.enter("Pour time chart: Source keys, separated by commas", "FakeChart2000")
    session.enter("Mass the chart is stated for", "casting mass")
    assert not inputs.calculate_button.isEnabled(), "the masses do not rise"
    session.enter("Point 1: Mass (kg)", "1")
    session.enter("Point 2: Mass (kg)", "5")
    calculated("Mass the chart is stated for")


@pytest.mark.parametrize(
    ("system_type", "ratio", "agrees"),
    [
        ("pressurized", "3 : 2 : 1", True),
        ("pressurized", "2 : 1 : 1", True),
        ("pressurized", "1 : 2 : 1", False),
        ("pressurized", "1 : 2 : 2", False),
        ("unpressurized", "1 : 2 : 2", True),
        ("unpressurized", "1 : 1 : 2", False),
        ("naturally pressurized", "1 : 1 : 1", True),
        ("naturally pressurized", "3 : 2 : 1", False),
    ],
)
def test_the_system_type_and_a_filter(
    session: _Session,
    monkeypatch: pytest.MonkeyPatch,
    system_type: str,
    ratio: str,
    agrees: bool,
) -> None:
    """The sections about the system type and the filters; the filter data are invented."""
    page = " ".join(_page().split())
    rules = {
        "pressurized": "the ingates in total have the smallest area. It must be smaller "
        "than that of the sprue bottom, but may be equal to that of the runner.",
        "unpressurized": "the sprue bottom has the smallest area, and the runner and the ingates "
        "in total are both larger than it.",
        "naturally pressurized": "the sprue bottom has the smallest area, but the others may be "
        "equal to it.",
    }
    assert f'- "{system_type}": {rules[system_type]}' in page
    assert "With a filter the sprue bottom must be the choke" in page
    _enter_example(session)
    names = (
        "Sprue bottom (relative area)",
        "Runner (relative area)",
        "All ingates in total (relative area)",
    )
    for name, number in zip(names, ratio.split(" : "), strict=True):
        session.enter(name, number)
    session.enter("System type", system_type)
    inputs, results = session.window.gating_input_panel, session.window.gating_result_panel
    inputs.filters_check.setChecked(True)
    session.enter("Number of filters", "1")
    assert not inputs.calculate_button.isEnabled(), "one criterion is needed"
    capacity = "Filter capacity (kg/m², one criterion is enough)"
    session.enter(capacity, "1000")
    session.enter(f"{capacity}: Source keys, separated by commas", "FakeFilter2000")

    failed: list[str] = []
    monkeypatch.setattr(QMessageBox, "exec", lambda box: failed.append(box.windowTitle()))
    session.calculate()
    assert failed == ([] if agrees else ["Gating calculation failed"])
    assert (results.result is not None) == agrees
    if agrees:
        warned = "With a filter the sprue bottom must remain the choke." in results.warnings_text()
        assert warned == (system_type == "pressurized")


@pytest.mark.parametrize(
    ("system_type", "ratio", "area_cm2", "warned"),
    [("pressurized", "2 : 3 : 1", "50", False), ("unpressurized", "1 : 2 : 3", "0.1", True)],
)
def test_entered_ingate_areas_decide_the_filter_warning(
    session: _Session, system_type: str, ratio: str, area_cm2: str, warned: bool
) -> None:
    """The sections about the filters and about the areas of the ingates."""
    page = " ".join(_page().split())
    assert "whether the entered areas make the ingates the smallest element." in page
    assert "are each given for every ingate or for none" in page
    _enter_example(session)
    sprue, runner, ingates = ratio.split(" : ")
    session.enter("Sprue bottom (relative area)", sprue)
    session.enter("Runner (relative area)", runner)
    session.enter("All ingates in total (relative area)", ingates)
    session.enter("System type", system_type)
    panel, results = session.window.gating_input_panel, session.window.gating_result_panel
    panel.filters_check.setChecked(True)
    session.enter("Number of filters", "1")
    session.enter("Filter capacity (kg/m², one criterion is enough)", "1000")
    session.enter("Ingate 1: Area (cm², optional)", area_cm2)
    assert not panel.calculate_button.isEnabled(), "an area for one ingate only"
    session.enter("Ingate 2: Area (cm², optional)", area_cm2)
    session.calculate()
    text = "With a filter the sprue bottom must remain the choke."
    assert (text in results.warnings_text()) == warned


def test_the_page_says_where_the_keys_of_the_file_are() -> None:
    page = " ".join(_page().split())
    assert '"from the real shape", for example, is `fill_profile` in the file' in page
    (path,) = re.findall(r"`https://github\.com/mrapp-pl/mrfoundry/blob/main/([^`]+)`", page)
    assert (PAGE.parents[2] / path).resolve() == Path(gating_input_file.__file__).resolve()
    assert gating_input_file.__doc__ is not None
    assert 'effective_head_method = "fill_profile"' in gating_input_file.__doc__


def test_an_ingate_that_the_metal_does_not_reach_gets_no_flow(session: _Session) -> None:
    """The section about the areas and fractions of the ingates."""
    guide = _section(PAGE, "### Areas and fractions of the ingates")
    assert (
        "An ingate at the metal level or above it gets no flow, and the other ingates share the "
        "whole flow; see [below](#an-ingate-that-the-metal-does-not-reach)." in guide
    )
    _enter_example(session)
    session.enter("Ingate 2: Z (mm)", "35")
    ingates = session.window.gating_result_panel.ingate_table
    flow, check = _INGATE_COLUMNS["Flow"], _INGATE_COLUMNS["Velocity check"]
    session.calculate()
    assert float(_text(ingates, 0, flow)) == float(_text(ingates, 1, flow))
    session.enter("Metal level in the pouring basin (mm)", "35")
    session.calculate()
    values = _shown_values(session)
    assert _text(ingates, 1, check) == "left out"
    assert _text(ingates, 0, flow) == values["Mean volume flow"][0]


def _section(page: Path, heading: str) -> str:
    """The text below ``heading`` up to the next heading, on one line."""
    text = page.read_text(encoding="utf-8")
    (section,) = re.findall(rf"^{re.escape(heading)}\n(.*?)(?=^#|\Z)", text, re.M | re.S)
    return " ".join(section.split())


def test_the_question_before_a_save_loses_something(
    session: _Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Both pages name the dialog, its texts and what each button does."""
    guide = _section(PAGE, "### When saving asks before it replaces a file")
    desktop = _section(DESKTOP_PAGE, "## Replacing files")
    panel = session.window.gating_input_panel
    _enter_example(session)
    folder = session.project.parent
    path, other = folder / "gating.toml", folder / "other.toml"
    chosen: list[Path] = []
    """The answers to the save dialog, in order."""
    clicks: list[str] = []
    """The buttons to press in the question, in order."""
    texts: list[list[str]] = []
    """The paragraphs of each question, with the placeholder of the pages for the name."""
    clicked = None

    def ask(box: QMessageBox) -> None:
        nonlocal clicked
        assert box.windowTitle() == "Replace file"
        buttons = {_plain(button.text()): button for button in box.buttons()}
        assert buttons.keys() == {"Replace", "Choose another file...", "Cancel"}
        assert box.defaultButton() is buttons["Cancel"]
        texts.append(box.text().replace(path.name, r"\<name>").split("\n\n"))
        clicked = buttons[clicks.pop(0)]

    monkeypatch.setattr(QMessageBox, "exec", ask)
    monkeypatch.setattr(QMessageBox, "clickedButton", lambda box: clicked)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(chosen.pop(0)), ""))

    chosen.append(path)
    assert panel.save_dialog()
    chosen.append(path)
    assert panel.save_dialog()
    assert texts == [], "the comment line of the panel does not count"
    assert "The comment line that the panel itself writes at the top does not count." in guide

    # Another program changes the file and adds a comment; nothing is changed in the panel.
    saved = path.read_text("utf-8")
    assert "metal_level_m = 0.17\n" in saved
    changed = saved.replace("metal_level_m = 0.17", "metal_level_m = 0.16") + "# measured again\n"
    path.write_text(changed, "utf-8")
    chosen.append(path)
    clicks.append("Cancel")
    assert not panel.save_dialog()
    assert path.read_text("utf-8") == changed
    assert "Unsaved changes" in panel.file_label.full_text()
    assert (
        'After Cancel, the panel shows "Unsaved changes" if another program changed the file, even '
        "if you changed nothing in the panel." in guide
    )
    ((outside, comments, consequence),) = texts
    assert f'- "{outside}"' in guide
    assert f'- "{comments}"' in guide
    assert consequence == "Cancel writes nothing and keeps the inputs in the panel."
    assert "Cancel, the preselected button, writes nothing and keeps the inputs in the" in guide
    assert "If several of these apply, they are in one question." in guide

    chosen.extend([path, other])
    clicks.append("Choose another file...")
    assert panel.save_dialog()
    assert chosen == []
    assert path.read_text("utf-8") == changed
    assert other.read_text("utf-8") == saved
    assert '"Choose another file..." leaves this file as it is and opens the save dialog' in guide

    # Now the file of the panel is the other one: of the first one, only the comment is noticed.
    # The app adds the suffix.
    chosen.append(path.with_suffix(""))
    clicks.append("Replace")
    assert panel.save_dialog()
    exists = r"\<name> already exists. Do you want to replace it?"
    assert texts[-1] == [exists, comments, consequence]
    assert path.read_bytes() == other.read_bytes()
    assert "only for the file whose name it shows, the one loaded or saved last." in guide
    assert "the question also says that the file already exists." in guide
    assert '"Replace" writes the inputs of the panel to the file.' in guide

    def refuse(_path: Path) -> bytes:
        raise PermissionError(13, "Permission denied")

    chosen.append(path)
    clicks.append("Cancel")
    with monkeypatch.context() as patch:
        patch.setattr(Path, "read_bytes", refuse)
        assert not panel.save_dialog()
    unreadable = texts[-1][0].replace("Permission denied", r"\<reason>")
    assert f'- "{unreadable}"' in guide
    assert clicks == []

    # Loading the file of the other program again, as the guide says.
    path.write_text(changed.replace("metal_level_m = 0.16", "metal_level_m = 0.18"), "utf-8")
    chosen.append(path)
    clicks.append("Cancel")
    assert not panel.save_dialog()
    discard = QMessageBox.StandardButton.Discard
    monkeypatch.setattr(QMessageBox, "question", lambda *args: discard)
    assert panel.load_file(path)
    assert panel.metal_level.edit.text() == "180"
    assert not panel.is_modified
    assert "load the file again and answer the question about unsaved changes with Discard" in guide

    assert f'"{exists}" (preselected answer: No).' in desktop
    assert (
        "gets no second question, except for the gating inputs and the inputs of a simulation in "
        "the cases below." in desktop
    )
    assert "If the app added the suffix, both questions are in this one dialog." in desktop
    assert (
        '"Replace" writes the file, "Choose another file..." opens the save dialog again, and '
        "Cancel (preselected) writes nothing." in desktop
    )


def test_a_changed_mold_top_makes_the_calculation_wait(session: _Session) -> None:
    """The section about the levels and the mold top, with the inputs of the example."""
    window = session.window
    inputs = window.gating_input_panel
    first, second = [table[1:] for table in _tables() if table[0] == _INPUT_HEADER]
    window.gating_inputs_action.trigger()
    _enter_table(session, first)
    inputs.ingates.add_button.click()
    session.settle()
    _enter_table(session, second)
    session.enter("Reference gate level (mm)", "20")
    session.calculate()
    assert window.gating_result_panel.result is not None

    assert window.set_mold_top("-z")
    assert window.gating_result_panel.result is None
    assert not inputs.calculate_button.isEnabled()
    assert inputs.metal_level.edit.text() == "170", "the program never changes a level by itself"
    session.enter("Metal level in the pouring basin (mm)", "160")
    assert inputs.calculate_button.isEnabled()

    assert window.set_mold_top("+z")
    assert not inputs.calculate_button.isEnabled()
    assert inputs.confirm_levels_button.text() == "The levels are right"
    inputs.confirm_levels_button.click()
    assert inputs.calculate_button.isEnabled()
