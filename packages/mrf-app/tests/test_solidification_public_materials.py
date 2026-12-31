"""The folder of the public materials in the window for a solidification simulation.

An installed program has no public materials, so its window asks for their folder. Every value is
FICTITIOUS. The jobs are the real ones in a child process.
"""

from __future__ import annotations

import importlib
import re
import shutil
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from mrfoundry.app import cli
from mrfoundry.app.languages import LanguageSwitcher, language_decimal_point
from mrfoundry.core.materials import UNLOADED_PATH_MESSAGE, MaterialLoadError
from mrfoundry.core.profile import ProfileLoadError
from mrfoundry.solid import load_solidification_result

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication, QWidget

    from mrfoundry.app.solidification_dialog import SolidificationDialog

pytestmark = pytest.mark.gui

_TESTS_DIRECTORY = str(Path(__file__).resolve().parent)
if _TESTS_DIRECTORY not in sys.path:
    sys.path.append(_TESTS_DIRECTORY)
helpers = importlib.import_module("solidification_dialog_helpers")
fake = helpers.fake

NO_FOLDER = "This installation has no public materials"
WRONG_FOLDER = "cannot be used as the public materials"


@pytest.fixture(scope="module")
def made(tmp_path_factory: pytest.TempPathFactory) -> Any:
    """A bench whose sand and chill are in the folder ``public`` and not in the profile."""
    bench = helpers.Bench(tmp_path_factory.mktemp("made") / "work").make()
    public = bench.folder / "public"
    public.mkdir()
    for name in (fake.SAND, fake.CHILL):
        shutil.move(bench.profile / "materials" / f"{name}.toml", public)
    return bench


@pytest.fixture
def bench(made: Any, tmp_path: Path) -> Any:
    return helpers.Bench(Path(shutil.copytree(made.folder, tmp_path / "work")))


@pytest.fixture
def public(bench: Any) -> Path:
    return Path(bench.folder / "public")


@pytest.fixture
def switcher(qapp: QApplication) -> Iterator[LanguageSwitcher]:
    switcher = LanguageSwitcher(qapp)
    yield switcher
    switcher.set_language("en")


@pytest.fixture
def make_dialog(
    qapp: QApplication,
    bench: Any,
    switcher: LanguageSwitcher,
    dispose_window: Callable[[QApplication, QWidget], None],
) -> Iterator[Callable[..., SolidificationDialog]]:
    from mrfoundry.app.solidification_dialog import SolidificationDialog

    made: list[SolidificationDialog] = []

    def make(*, has_public_materials: bool = False) -> SolidificationDialog:
        dialog = SolidificationDialog(
            decimal_point=lambda: language_decimal_point(switcher.language),
            has_public_materials=has_public_materials,
        )
        made.append(dialog)
        dialog.set_state(
            bench.project, saved=None, modified=False, blocked=False, profile=bench.profile
        )
        dialog.set_inputs(bench.inputs)
        dialog.show()
        return dialog

    yield make
    for dialog in made:
        helpers.wait_until(qapp, lambda dialog=dialog: not dialog.is_busy)
        dispose_window(qapp, dialog)


@pytest.fixture
def dialog(make_dialog: Callable[..., SolidificationDialog]) -> SolidificationDialog:
    """The window of an installed program."""
    return make_dialog()


@pytest.fixture
def choose(
    dialog: SolidificationDialog, monkeypatch: pytest.MonkeyPatch
) -> Callable[[Path | None], str]:
    """Press the button and answer with a folder; return the folder that was suggested."""
    from PySide6.QtWidgets import QFileDialog

    def press(folder: Path | None) -> str:
        suggested: list[str] = []

        def answer(_parent: object, _title: str, start: str) -> str:
            suggested.append(start)
            return "" if folder is None else str(folder)

        monkeypatch.setattr(QFileDialog, "getExistingDirectory", answer)
        dialog.public_button.click()
        (start,) = suggested
        return start

    return press


def _estimate(qapp: QApplication, dialog: SolidificationDialog) -> None:
    assert dialog.estimate_button.isEnabled()
    dialog.estimate_button.click()
    helpers.wait_until(qapp, lambda: not dialog.is_busy)


def test_the_window_asks_for_the_folder_and_suggests_none(
    dialog: SolidificationDialog, choose: Callable[[Path | None], str], public: Path
) -> None:
    assert dialog.public_label.isVisible()
    assert dialog.public_edit.isVisible()
    assert dialog.public_button.isVisible()
    assert dialog.public_edit.text() == ""
    assert NO_FOLDER in dialog.message_label.text()
    assert "Choose their folder first." in dialog.message_label.text()
    assert not dialog.estimate_button.isEnabled()
    assert dialog.estimate() is False

    assert choose(None) == ""  # canceled
    assert dialog.public_edit.text() == ""
    assert not dialog.estimate_button.isEnabled()

    assert choose(public) == ""
    assert dialog.public_edit.text() == str(public)
    assert NO_FOLDER not in dialog.message_label.text()
    assert dialog.estimate_button.isEnabled()
    assert choose(None) == str(public)
    assert dialog.public_edit.text() == str(public)


def test_a_source_checkout_has_no_such_row(
    make_dialog: Callable[..., SolidificationDialog], dialog: SolidificationDialog
) -> None:
    checkout = make_dialog(has_public_materials=True)

    for widget in (checkout.public_label, checkout.public_edit, checkout.public_button):
        assert not widget.isVisible()
    assert checkout.estimate_button.isEnabled()
    below = checkout.results_edit.y() - checkout.profile_edit.y()
    assert below == checkout.profile_edit.y() - checkout.inputs_edit.y()  # and no gap
    assert dialog.results_edit.y() - dialog.profile_edit.y() > below


def test_the_estimate_and_the_run_use_the_folder(
    qapp: QApplication,
    dialog: SolidificationDialog,
    choose: Callable[[Path | None], str],
    bench: Any,
    public: Path,
) -> None:
    choose(public)

    _estimate(qapp, dialog)

    assert dialog.can_start
    assert f"{fake.SAND} (sand): " in dialog.details_text.toPlainText()
    dialog._results = bench.results
    dialog.start_button.click()
    helpers.wait_until(qapp, lambda: not dialog.is_busy)
    assert dialog.message_label.text().startswith("The results file out.h5 was written.\n")
    assert load_solidification_result(bench.results).end_time_s > 0.0


def _values_of(line: str) -> tuple[str, list[str]]:
    """The material or contact that ``line`` names, and its values as the window writes them."""
    name, _, values = line.partition(": ")
    values = values.replace("degC", "°C")
    values = re.sub(
        r"from (\S+) to (\S+) K \((\S+) to (\S+) °C\)", r"from \1 K (\3 °C) to \2 K (\4 °C)", values
    )
    return name, re.split("[;,] ", values)


def test_the_window_and_the_command_agree(
    qapp: QApplication,
    dialog: SolidificationDialog,
    choose: Callable[[Path | None], str],
    bench: Any,
    public: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    choose(public)
    _estimate(qapp, dialog)
    shown = dialog.details_text.toPlainText()
    options = ("--inputs", bench.inputs, "--profile", bench.profile, "--public-materials", public)
    capsys.readouterr()

    args = ["solidify", bench.project, *options, "--estimate-only"]
    assert cli.main([str(arg) for arg in args]) == cli.EXIT_OK

    printed = capsys.readouterr().out
    # The duration is measured each time, so it is not the same twice.
    for pattern, line in (
        ("estimate cells: (.+)", "Voxels: {}"),
        ("estimate memory: (.+)", "Memory: about {}"),
        ("estimate time steps: at most (.+)", "Time steps up to the end of the run: {}"),
        ("casting size on the voxel grid: (.+)", "Casting in voxels: {}"),
        ("voxel size: (.+)", "Voxel size: {}"),
    ):
        found = re.search(pattern, printed)
        assert found is not None
        assert f"• {line.format(found[1])}\n" in shown
    in_window = dict(
        _values_of(line.removeprefix("• "))
        for line in shown.partition("Material values:\n")[2].splitlines()
    )
    in_command = {}
    # The command writes the units with the characters of the material files.
    for ascii_unit, unit in (("kg/m3", "kg/m³"), ("W/(m2*K)", "W/(m²*K)"), ("*K)", "·K)")):
        printed = printed.replace(ascii_unit, unit)
    for line in printed.splitlines():
        if line.startswith("material "):
            name, (use, *values) = _values_of(line.removeprefix("material "))
            in_command[f"{name} ({use})"] = values
        elif line.startswith("contact "):
            name, values = _values_of(line)
            in_command[f"Contact of the alloy with {name.split(' with ')[1]}"] = values
    assert len(in_window) == 5
    assert in_window == in_command


def test_a_new_folder_drops_the_estimate_and_gives_its_own_values(
    qapp: QApplication,
    dialog: SolidificationDialog,
    choose: Callable[[Path | None], str],
    bench: Any,
    public: Path,
) -> None:
    other = Path(shutil.copytree(public, bench.folder / "other"))
    sand = other / f"{fake.SAND}.toml"
    text = sand.read_text("utf-8")
    assert text.count("1000.0") > 1
    sand.write_text(text.replace("1000.0", "1250.0"), "utf-8")
    choose(public)
    _estimate(qapp, dialog)
    first = dialog.details_text.toPlainText()
    assert "1250" not in first

    choose(other)

    assert dialog.details_text.toPlainText() == ""
    assert not dialog.start_button.isEnabled()
    _estimate(qapp, dialog)
    assert "solid density 1250 kg/m³" in dialog.details_text.toPlainText()


def test_the_choice_holds_while_the_main_window_goes_on(
    dialog: SolidificationDialog,
    choose: Callable[[Path | None], str],
    bench: Any,
    public: Path,
) -> None:
    choose(public)

    dialog.set_state(None, saved=None, modified=False, blocked=False, profile=None)
    dialog.close()
    dialog.show()
    dialog.set_state(
        bench.project, saved=None, modified=False, blocked=False, profile=bench.profile
    )

    assert dialog.public_edit.text() == str(public)
    assert dialog.can_estimate


def test_the_folder_cannot_change_during_a_job(
    qapp: QApplication,
    dialog: SolidificationDialog,
    choose: Callable[[Path | None], str],
    public: Path,
) -> None:
    choose(public)
    dialog.estimate()

    assert not dialog.public_button.isEnabled()
    helpers.wait_until(qapp, lambda: not dialog.is_busy)
    assert dialog.public_button.isEnabled()


@pytest.mark.parametrize(
    ("folder", "reason"),
    [
        ("missing", "missing: "),
        ("cube.stl", "cube.stl: "),
        ("profile", UNLOADED_PATH_MESSAGE),  # the profile itself, which has a folder of materials
        (".", UNLOADED_PATH_MESSAGE),  # the folder in which the profile lies
        ("broken", "broken.toml: "),
    ],
)
def test_a_wrong_folder_is_named_and_the_profile_is_not_blamed(
    qapp: QApplication,
    dialog: SolidificationDialog,
    choose: Callable[[Path | None], str],
    bench: Any,
    folder: str,
    reason: str,
) -> None:
    (bench.folder / "broken").mkdir()
    (bench.folder / "broken" / "broken.toml").write_text("id = \n", "utf-8")
    chosen = bench.folder / folder
    choose(chosen)

    _estimate(qapp, dialog)

    message = dialog.message_label.text()
    assert f"The folder {chosen.name} {WRONG_FOLDER}." in message
    assert "profile" not in message.replace(chosen.name, "")
    assert reason in dialog.details_text.toPlainText()
    assert not dialog.start_button.isEnabled()


def test_a_broken_profile_is_still_a_message_about_the_profile(
    qapp: QApplication,
    dialog: SolidificationDialog,
    choose: Callable[[Path | None], str],
    bench: Any,
    public: Path,
) -> None:
    (bench.profile / "profile.toml").write_text("id = \n", "utf-8")
    choose(public)

    _estimate(qapp, dialog)

    assert "The foundry profile cannot be used." in dialog.message_label.text()


@pytest.mark.parametrize(
    ("kind", "reason"),
    [
        ("incomplete", "'fictitious_sand' is not a material in the loaded layers"),
        ("conflict", "differs from the public layer"),
    ],
)
def test_materials_that_do_not_fit_the_profile_name_the_folder(
    qapp: QApplication,
    dialog: SolidificationDialog,
    choose: Callable[[Path | None], str],
    bench: Any,
    public: Path,
    kind: str,
    reason: str,
) -> None:
    if kind == "incomplete":
        (public / f"{fake.SAND}.toml").unlink()
    else:
        text = (bench.profile / "materials" / f"{fake.ALLOY}.toml").read_text("utf-8")
        assert '"cast_steel"' in text
        (public / f"{fake.ALLOY}.toml").write_text(
            text.replace('"cast_steel"', '"gray_iron"'), "utf-8"
        )
    choose(public)

    _estimate(qapp, dialog)

    assert (
        "The folder public, chosen for the public materials, and the foundry profile do not "
        in (dialog.message_label.text())
    )
    assert reason in dialog.details_text.toPlainText()


def test_a_broken_material_of_the_profile_does_not_blame_an_empty_folder(
    qapp: QApplication,
    dialog: SolidificationDialog,
    choose: Callable[[Path | None], str],
    bench: Any,
) -> None:
    (bench.profile / "materials" / f"{fake.ALLOY}.toml").write_text("id = \n", "utf-8")
    (bench.folder / "empty").mkdir()
    choose(bench.folder / "empty")

    _estimate(qapp, dialog)

    message = dialog.message_label.text()
    assert message.startswith("The foundry profile cannot be used.")
    assert "empty" not in message


@pytest.mark.parametrize(
    ("path", "message", "profile", "is_public"),
    [
        ("work/profile/profile.toml", "x", "work/profile", False),
        ("work/profile", "no such folder", "work/profile", False),
        ("work/profile", UNLOADED_PATH_MESSAGE, "work/profile", True),
        ("work/steel.toml", "x", "work/profile", True),
        ("work/steel.toml", "x", None, True),
        ("work/profile.toml", "x", "work", True),
        ("elsewhere/profile.toml", "x", "elsewhere", False),
    ],
)
@pytest.mark.parametrize("kind", [ProfileLoadError, MaterialLoadError])
def test_the_path_of_an_error_tells_which_folder_is_wrong(
    qapp: QApplication,
    tmp_path: Path,
    kind: type[ProfileLoadError] | type[MaterialLoadError],
    path: str,
    message: str,
    profile: str | None,
    is_public: bool,
) -> None:
    from mrfoundry.app.solidification_dialog_texts import error_message

    text = error_message(
        kind(tmp_path / path, message),
        ".",
        public_materials=tmp_path / "work",
        profile=None if profile is None else tmp_path / profile,
    )

    assert (WRONG_FOLDER in text) is is_public
    assert ("The foundry profile cannot be used." in text) is not is_public


def test_an_empty_folder_is_enough_for_a_complete_profile_and_else_named(
    qapp: QApplication,
    dialog: SolidificationDialog,
    choose: Callable[[Path | None], str],
    bench: Any,
    public: Path,
) -> None:
    note = "The folder empty, chosen for the public materials, has no material files."
    empty = bench.folder / "empty"
    empty.mkdir()
    choose(empty)
    _estimate(qapp, dialog)
    assert "The folder empty, chosen for the public materials, and" in dialog.message_label.text()
    assert "is not a material in the loaded layers" in dialog.details_text.toPlainText()
    for contact in (bench.profile / "materials").glob("contact_*.toml"):
        contact.rename(bench.folder / contact.name)
    _estimate(qapp, dialog)
    assert "because inputs are missing" in dialog.message_label.text()
    assert note in dialog.details_text.toPlainText()
    choose(public)
    bench.write(helpers.INPUTS.replace("end_time_s = 1000.0\n", ""))
    _estimate(qapp, dialog)
    assert "because inputs are missing" in dialog.message_label.text()
    text = dialog.details_text.toPlainText()
    assert "has no material files" not in text
    assert "The public materials are those of the folder public." in text

    bench.write(helpers.INPUTS)
    for path in (*public.iterdir(), *bench.folder.glob("contact_*.toml")):
        shutil.copy(path, bench.profile / "materials")
    choose(empty)
    _estimate(qapp, dialog)

    assert dialog.can_start
    assert note not in dialog.details_text.toPlainText()


def test_a_missing_alloy_is_set_with_the_command(
    qapp: QApplication,
    dialog: SolidificationDialog,
    choose: Callable[[Path | None], str],
    bench: Any,
    public: Path,
) -> None:
    bare = bench.folder / "bare.mrcast"
    args = ["import", str(bench.folder / "cube.stl"), "-o", str(bare), "--unit", "mm"]
    assert cli.main(args) == cli.EXIT_OK
    dialog.set_state(bare, saved=None, modified=False, blocked=False, profile=bench.profile)
    dialog.set_inputs(bench.inputs)
    choose(public)

    _estimate(qapp, dialog)

    text = dialog.details_text.toPlainText()
    assert "The command mrf set-alloy sets it in the project" in text
    assert "Material > Alloy" not in text  # it has no alloys to offer there


def test_the_row_follows_the_language(
    qapp: QApplication,
    dialog: SolidificationDialog,
    choose: Callable[[Path | None], str],
    bench: Any,
    switcher: LanguageSwitcher,
) -> None:
    switcher.set_language("pl")
    qapp.processEvents()
    assert dialog.public_label.text() == "Materiały publiczne:"
    assert dialog.public_edit.accessibleName() == "Materiały publiczne"
    assert "Najpierw wybierz ich folder." in dialog.message_label.text()
    choose(bench.profile)
    _estimate(qapp, dialog)
    assert "Folderu profile nie można użyć" in dialog.message_label.text()

    switcher.set_language("en")
    qapp.processEvents()

    assert dialog.public_label.text() == "Public materials:"
    assert f"The folder profile {WRONG_FOLDER}." in dialog.message_label.text()


@pytest.mark.parametrize("language", ["en", "pl"])
def test_the_mnemonics_differ_and_the_keyboard_reaches_the_row(
    qapp: QApplication, dialog: SolidificationDialog, switcher: LanguageSwitcher, language: str
) -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QPushButton

    switcher.set_language(language)
    texts = [button.text() for button in dialog.findChildren(QPushButton) if button.text()]
    keys = [found[1].casefold() for text in texts if (found := re.search("&(.)", text))]
    assert len(texts) == len(keys) == len(set(keys)) == 12

    order: list[object] = []
    widget: QWidget | None = dialog.profile_button
    while widget is not None and widget is not dialog.results_button:
        if widget.isVisible() and widget.focusPolicy() & Qt.FocusPolicy.TabFocus:
            order.append(widget)
        widget = widget.nextInFocusChain()
    assert order == [
        dialog.profile_button,
        dialog.public_edit,
        dialog.public_button,
        dialog.results_edit,
    ]
