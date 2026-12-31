"""The worked example of ``docs/user/solidification-example.md`` is what the program does.

The tests follow the page: they make the two blocks of its table, write the files that it shows and
type its commands, and compare the output with the lines that the page quotes. The page leaves out
what differs between computers, such as the durations. The steps in the app are done in the windows.

The run with the smaller voxels takes about a quarter of a minute, so the tests that need it are
marked ``slow``. The fast ones check everything else, with the voxels of the first run.

Every material value is FICTITIOUS, on the page as well as here.
"""

import contextlib
import importlib
import io
import re
import shlex
import shutil
import sys
import tomllib
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
import trimesh

from mrfoundry.app import cli

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow

_TESTS_DIRECTORY = str(Path(__file__).resolve().parent)
if _TESTS_DIRECTORY not in sys.path:
    sys.path.append(_TESTS_DIRECTORY)
helpers = importlib.import_module("solidification_dialog_helpers")

PAGE = Path(__file__).resolve().parents[3] / "docs" / "user" / "solidification-example.md"
TEXT = PAGE.read_text(encoding="utf-8")
PROSE = " ".join(TEXT.split())
COARSE, FINE = "coarse.h5", "fine.h5"
_BLOCK = re.compile(r"^```(\w+)\n(.*?)^```$", re.MULTILINE | re.DOTALL)
_NAME = re.compile(r"[#%] (\S+\.(?:toml|bib))\n")
_SOURCE_KEY = "InventedValue"


def _files() -> dict[str, str]:
    """The files of the page, by the name in the first line of each block."""
    named = [(_NAME.match(text), text) for _, text in _BLOCK.findall(TEXT)]
    return {name[1]: text for name, text in named if name}


def _commands() -> list[tuple[list[str], str]]:
    """Every command of the page, without ``mrf``, with the output that the page shows."""
    commands = []
    for language, text in _BLOCK.findall(TEXT):
        if language == "text" and text.startswith("$ "):
            command, shown = text.removeprefix("$ ").split("\n", 1)
            program, *args = shlex.split(command)
            assert program == "mrf"
            commands.append((args, shown))
    return commands


def _command(ending: str) -> tuple[list[str], str]:
    """The one command that has the argument ``ending``."""
    (found,) = [(args, shown) for args, shown in _commands() if ending in args]
    return found


def _bodies() -> dict[str, tuple[list[float], list[float], list[float]]]:
    """The size and the two corners in mm of each model of the table, by its file."""
    bodies = {}
    for row in re.findall(r"^\| the .*$", TEXT, re.MULTILINE):
        _, size, low, high, file = [cell.strip() for cell in row.strip("|").split("|")]
        size_mm = [float(number) for number in size.split(" x ")]
        low_mm, high_mm = ([float(number) for number in end.split(",")] for end in (low, high))
        bodies[file.strip("`")] = (size_mm, low_mm, high_mm)
    return bodies


def _run(args: list[str]) -> str:
    """The output of ``mrf`` with ``args`` in the order in which a terminal shows it."""
    terminal = io.StringIO()
    with contextlib.redirect_stdout(terminal), contextlib.redirect_stderr(terminal):
        code = cli.main(args)
    assert code == cli.EXIT_OK, terminal.getvalue()
    return terminal.getvalue()


def _check_output(shown: str, printed: str) -> None:
    """Check that ``shown`` is ``printed``, less what the page leaves out at each ``...``."""
    pattern = ""
    for line in shown.splitlines():
        if line == "...":
            pattern += r"(?:.*\n)+?"
        else:
            pattern += ".+".join(re.escape(part) for part in line.split("...")) + r"\n"
    assert re.fullmatch(pattern, printed), f"{shown}\nis no excerpt of\n{printed}"


def _follow(command: tuple[list[str], str]) -> str:
    args, shown = command
    printed = _run(args)
    _check_output(shown, printed)
    return printed


def _use_smaller_voxels(inputs: Path) -> None:
    """Change the line of the input file as step 6 says."""
    (line,) = re.findall(r"^```toml\n(spacing_m = .*\n)```$", TEXT, re.MULTILINE)
    text, count = re.subn(r"^spacing_m = .*\n", line, inputs.read_text("utf-8"), flags=re.M)
    assert count == 1
    inputs.write_text(text, "utf-8")


def _warnings(printed: str) -> list[str]:
    return re.findall(r"^warning: (.*)$", printed, re.MULTILINE)


@pytest.fixture(scope="module")
def made(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The folder of the reader after step 3."""
    folder = tmp_path_factory.mktemp("made") / "example"
    folder.mkdir()
    for file, (size_mm, low_mm, high_mm) in _bodies().items():
        assert size_mm == [high - low for low, high in zip(low_mm, high_mm, strict=True)]
        trimesh.creation.box(bounds=(low_mm, high_mm)).export(folder / file)
    for name, text in _files().items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, "utf-8")
    with contextlib.chdir(folder):
        for step in ("import", "set-alloy", "set-mold"):
            _follow(_command(step))
    return folder


@pytest.fixture
def folder(made: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    copy = Path(shutil.copytree(made, tmp_path / "example"))
    monkeypatch.chdir(copy)
    return copy


def test_the_page_shows_every_file_of_the_folder(made: Path) -> None:
    (tree,) = [text for _, text in _BLOCK.findall(TEXT) if text.startswith("example/")]
    names, parents = set(), [""]
    for line in tree.splitlines()[1:]:
        depth = (len(line) - len(line.lstrip())) // 4
        name = parents[depth - 1] + line.strip()
        if name.endswith("/"):
            parents[depth:] = [name]
        else:
            names.add(name)
    written = {path.relative_to(made).as_posix() for path in made.rglob("*") if path.is_file()}
    assert names == written - {"plate.mrcast"}
    assert set(_bodies()) | set(_files()) == names


def test_the_page_says_that_every_value_is_invented(folder: Path) -> None:
    start = " ".join(TEXT.split("\n## ")[0].split())
    assert (
        "**Every material value, temperature and heat transfer coefficient on this page is "
        "invented.**" in start
    )
    assert "**Do not use these values for a real casting**" in start
    assert (
        "**The results of the program have not been compared with measured castings**, and the "
        "simulation does not predict shrinkage or porosity." in start
    )
    # The words also stand directly above every file with a physical value.
    for name, text in _files().items():
        if "value = " in text:
            before = " ".join(TEXT[: TEXT.index(text)].split("\n\n")[-2].split())
            assert re.search(r"\*\*[^*]*[Ii]nvented[^*]*\*\*", before), name
    files = "".join(_files().values())
    keys = re.findall(r'bibtex_key = "([^"]*)"|source_keys = \["([^]]*)"\]|@misc\{(\w+)', files)
    assert {key for found in keys for key in found if key} == {_SOURCE_KEY}
    assert "title = {No source: the value is invented}" in files
    materials = [text for name, text in _files().items() if "/materials/" in name]
    assert len(materials) == 3
    for text in materials:
        content = tomllib.loads(text)
        assert content["description"].startswith("Invented ")
        entries = content.get("properties", []) + content.get("tables", [])
        assert {entry["description"] for entry in entries} == {"Invented."}


def test_words_stand_between_two_blocks() -> None:
    """The guide in the app shows two blocks without words between them as one."""
    assert re.findall(r"^```\n\s*```\w+$", TEXT, re.MULTILINE) == []


def test_the_profile_passes_the_check(folder: Path) -> None:
    printed = _run(["profile", "check", "profile"])
    assert re.search(r"^check: OK: profile 'invented_profile' r1 \(draft\)", printed, re.M)
    assert len(_warnings(printed)) == 1, printed  # that it is a draft


def test_the_estimate_and_the_first_run_print_what_the_page_shows(folder: Path) -> None:
    estimate = _follow(_command("--estimate-only"))
    printed = _follow(_command(COARSE))
    warnings = _warnings(printed)
    assert set(_warnings(estimate)) < set(warnings), "the page says that they come again"

    (grid,) = [warning for warning in warnings if warning.startswith("the grid is coarse")]
    for part in ("about 2.6 voxels thick", "It takes voxels of about 0.0033 m or smaller"):
        assert part in grid
        assert f"`{part}`" in PROSE

    # Each warning is explained once: three about the voxels, four about the materials.
    explained = TEXT.split("**Read the warnings before the times.**")[1].split("\n## ")[0]
    kinds = [
        [
            [warning for warning in warnings if _is_cut(quote, warning)]
            for quote in re.findall(
                r"^- `([^`]*)`", " ".join(part.split()).replace(" - `", "\n- `"), re.M
            )
        ]
        for part in explained.split("The other four are about the materials")
    ]
    assert [len(kind) for kind in kinds] == [3, 4]
    named = [found for kind in kinds for found in kind]
    assert all(len(found) == 1 for found in named), named
    assert sorted(found[0] for found in named) == sorted(warnings)


def _is_cut(quote: str, text: str) -> bool:
    return re.search(".+".join(re.escape(part) for part in quote.split(" ... ")), text) is not None


def _without_public_materials(monkeypatch: pytest.MonkeyPatch) -> None:
    """Let the program find no materials of its own, as in the installation."""
    for module in (
        "cli_project_edit",
        "cli_solidify",
        "main_window_profile",
        "main_window_solidification",
        "solidification_job",
    ):
        monkeypatch.setattr(f"mrfoundry.app.{module}.public_layer", lambda: None)


def test_the_installed_program_needs_only_an_empty_folder(
    folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert (
        "Make an empty folder `empty` beside `profile`, and add `--public-materials empty` to "
        "every `mrf set-alloy` and `mrf solidify` below." in PROSE
    )
    _without_public_materials(monkeypatch)
    (folder / "empty").mkdir()
    (folder / "plate.mrcast").unlink()
    _follow(_command("import"))  # a project without an alloy yet
    for step in ("set-alloy", "--estimate-only", COARSE):
        args, shown = _command(step)
        assert cli.main(args) == cli.EXIT_ERROR, "the option is needed"
        _check_output(shown, _run([*args, "--public-materials", "empty"]))


def test_the_path_of_the_installed_program_is_that_of_the_installer() -> None:
    script = (PAGE.parents[2] / "installer" / "mrfoundry.iss").read_text("utf-8")
    (name,) = re.findall(r'^#define AppName "(.*)"', script, re.M)
    assert "DefaultDirName={autopf}\\{#AppName}\n" in script
    assert "PrivilegesRequired=lowest\n" in script  # {autopf} is then the folder of the user
    assert f'Set-Alias mrf "$env:LOCALAPPDATA\\Programs\\{name}\\mrf.exe"' in TEXT


@pytest.mark.slow
def test_the_second_run_and_the_reading_of_the_result(folder: Path) -> None:
    coarse = _run(_command(COARSE)[0])
    _use_smaller_voxels(folder / "solidify.toml")
    fine = _follow(_command(FINE))
    assert (
        "The three warnings about the voxels are gone. The four about the materials stay." in PROSE
    )
    assert set(_warnings(fine)) < set(_warnings(coarse))
    assert (len(_warnings(coarse)), len(_warnings(fine))) == (7, 4)


def test_the_page_calculates_correctly_with_the_quoted_times() -> None:
    """The conclusions of "What the result says" follow from the output that the page quotes."""
    times = {}
    for run in (COARSE, FINE):
        shown = _command(run)[1]
        times[run] = [
            float(re.findall(rf"^{body}.*?solid after ([\d.]+) s", shown, re.M)[0])
            for body in ("casting", "body riser")
        ]
    (casting_s, riser_s), (coarse_s, coarse_riser_s) = times[FINE], times[COARSE]
    later_s = f"{riser_s - casting_s:.1f} s"
    assert (
        f"The casting is solid after {casting_s} s and the riser after {riser_s} s, "
        f"{later_s} later." in PROSE
    )
    assert f"With 5 mm the casting took {coarse_s} s, with 3 mm {casting_s} s." in PROSE
    assert f"The riser took {coarse_riser_s} s and {riser_s} s." in PROSE
    assert (
        f"changed the times by {coarse_s - casting_s:.1f} s and {coarse_riser_s - riser_s:.1f} s, "
        f"much less than the {later_s}" in PROSE
    )
    (height,) = re.findall(r"^last place to freeze: .* z ([\d.]+) mm", _command(FINE)[1], re.M)
    top = _bodies()["plate.stl"][2][2]
    assert (
        f"at a height of {height} mm. The top of the plate is at {top:g} mm, so this place is "
        f"{float(height) - top} mm above the casting." in PROSE
    )


def test_the_page_converts_and_measures_correctly(folder: Path) -> None:
    """The numbers in the words follow from the files and from the table of the bodies."""
    inputs = tomllib.loads(_files()["solidify.toml"])
    pour_k, sand_m = inputs["pour_temperature_k"]["value"], inputs["sand_thickness_m"]
    assert f"{pour_k:.0f} K is {pour_k - 273.15:.2f} °C" in PROSE
    assert f"{sand_m} m is {sand_m * 1000:.0f} mm" in PROSE
    alloy = tomllib.loads(_files()["profile/materials/invented_alloy.toml"])
    (fraction,) = [table for table in alloy["tables"] if table["property"] == "solid_fraction"]
    _, solidus_k, liquidus_k, _ = fraction["temperature_k"]
    assert f"freezes between {solidus_k:.0f} K and {liquidus_k:.0f} K" in PROSE

    size, _, plate = _bodies()["plate.stl"]
    _, low, high = _bodies()["riser.stl"]
    gaps = [low[0], low[1], plate[0] - high[0], plate[1] - high[1]]
    assert low[2] == plate[2]
    assert gaps.count(15.0) == 3
    assert "15 mm from three of its sides" in PROSE
    x, y, z = size
    assert 2 * x * y / (2 * (x * y + y * z + x * z)) == pytest.approx(0.75, abs=0.01)
    assert "about three quarters of its surface" in PROSE
    assert "`It takes voxels of about 0.0033 m or smaller`, which is 3.3 mm." in PROSE


@pytest.fixture
def window(
    qapp: "QApplication",
    tmp_path: Path,
    dispose_window: Callable[["QApplication", "MainWindow"], None],
) -> Iterator["MainWindow"]:
    from PySide6.QtCore import QSettings

    from mrfoundry.app.main import create_main_window

    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    created = create_main_window(qapp, settings, language="en", view_3d=False)
    created.show()
    yield created
    dialog = created._solidification.dialog
    if dialog is not None:
        helpers.wait_until(qapp, lambda: not dialog.is_busy)
    created._modified = False
    dispose_window(qapp, created)


def _action(window: "MainWindow", path: str) -> Any:
    """The entry of the menus with the path that the page writes in bold."""
    from PySide6.QtWidgets import QMenu

    assert f"**{path}**" in PROSE
    *menus, entry = path.split(" > ")
    actions = window.menuBar().actions()
    for name in menus:
        (menu,) = [action.menu() for action in actions if action.text().replace("&", "") == name]
        assert isinstance(menu, QMenu)
        menu.aboutToShow.emit()
        actions = menu.actions()
    (found,) = [action for action in actions if action.text().replace("&", "") == entry]
    assert found.isEnabled(), path
    return found


def _press(button: Any) -> None:
    text = button.text().replace("&", "")
    assert f'"{text}"' in PROSE
    assert button.isEnabled(), text
    button.click()


@pytest.mark.gui
@pytest.mark.parametrize(
    ("run", "installed"),
    [(COARSE, False), (COARSE, True), pytest.param(FINE, False, marks=pytest.mark.slow)],
)
def test_the_steps_in_the_app(
    qapp: "QApplication",
    window: "MainWindow",
    folder: Path,
    monkeypatch: pytest.MonkeyPatch,
    run: str,
    installed: bool,
) -> None:
    """The steps give the result that the page quotes for the command with the same voxels."""
    from PySide6.QtWidgets import QFileDialog, QLineEdit

    from mrfoundry.app.profile_setting import load_profile_dir

    answers: list[Path] = []

    def answer(*_args: object, **_kwargs: object) -> Any:
        return str(answers.pop(0)), ""

    monkeypatch.setattr(QFileDialog, "getOpenFileName", answer)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", answer)
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *args: answer()[0])
    if run == FINE:
        _use_smaller_voxels(folder / "solidify.toml")

    if installed:
        _without_public_materials(monkeypatch)
        (folder / "empty").mkdir()
    answers.append(folder / "plate.mrcast")
    _action(window, "File > Open project...").trigger()
    helpers.wait_until(qapp, lambda: not window.is_busy)
    _action(window, "Analysis > Solidification simulation...").trigger()
    dialog = window._solidification.dialog
    assert dialog is not None
    answers.append(folder / "solidify.toml")
    _press(dialog.inputs_button)
    answers.append(folder / "profile")
    _press(dialog.profile_button)
    assert load_profile_dir(window._settings) is None, "the choice holds for this window only"
    assert dialog.public_button.isVisible() == installed
    if installed:
        answers.append(folder / "empty")
        _press(dialog.public_button)
    assert dialog.new_inputs_button.text().replace("&", "") == "New file..."

    _press(dialog.edit_inputs_button)
    form = dialog._input_form
    assert form is not None
    helpers.wait_until(qapp, form.isVisible)
    fields = {edit.accessibleName(): edit.text() for edit in form.findChildren(QLineEdit)}
    sand, voxel = (
        "Sand thickness around all metal (mm)",
        "Voxel size (mm, optional: chosen automatically)",
    )
    assert f'"{sand}" is {fields[sand]}, and "{voxel}" is 3.' in PROSE
    assert fields[voxel] == ("3" if run == FINE else "5")
    assert form.close()

    _press(dialog.estimate_button)
    helpers.wait_until(qapp, lambda: not dialog.is_busy)
    answers.append(folder / "app.h5")
    _press(dialog.start_button)
    helpers.wait_until(qapp, lambda: not dialog.is_busy)
    assert answers == []
    details = dialog.details_text.toPlainText()
    shown = _command(run)[1]
    (time,) = re.findall(r"^all metal solid after: (.*)$", shown, re.M)
    assert f"All metal is solid after {time}." in details
    if run == FINE:
        assert f'"All metal is solid after {time}"' in PROSE
    for body in ("casting", "body riser"):
        ((after, volume),) = re.findall(
            rf"^{body}:.* ?solid after (.*), volume ([\d.]+) cm3$", shown, re.M
        )
        assert f": solid after {after}, volume {volume} cm³" in details
    (count,) = re.findall(r"^warnings: (\d+),", shown, re.M)
    assert f"Warnings: {count}" in details

    _press(dialog.show_results_button)
    (player,) = window._solidification.results
    helpers.wait_until(qapp, lambda: not player.is_busy)
    assert player.path == folder / "app.h5"
    assert player.quantity_label.text().replace("&", "") == "Quantity:"
    choices = [player.quantity_combo.itemText(n) for n in range(player.quantity_combo.count())]
    assert choices == ["Temperature", "Solid fraction", "Solidification time"]
    assert '"Temperature" or "Solid fraction" under "Quantity:"' in PROSE
    assert '"Solidification time" shows' in PROSE


def test_the_output_times_of_the_page_are_stored(folder: Path) -> None:
    from mrfoundry.solid import load_solidification_result

    (line,) = re.findall(r"`(output_times_s = [^`]*)`", TEXT)
    inputs = folder / "solidify.toml"
    before, bodies = inputs.read_text("utf-8").split("[[bodies]]")
    inputs.write_text(f"{before}{line}\n\n[[bodies]]{bodies}", "utf-8")
    _run(_command(COARSE)[0])
    stored = load_solidification_result(folder / COARSE)
    times = tomllib.loads(line)["output_times_s"]
    assert [output.time_s for output in stored.outputs[:-1]] == pytest.approx(times)
