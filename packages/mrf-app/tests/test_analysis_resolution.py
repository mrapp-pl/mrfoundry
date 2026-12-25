"""The technologist chooses the analysis resolution before the analysis (workflow step 6).

The choices are those of ``mrf analyze``: automatic (default), a given thinnest wall in mm
(``--thinnest-wall-mm``) or an explicit voxel spacing in mm (``--spacing-mm``); a length
must be positive and finite. The values reach the same workflow call as the CLI's.
"""

import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication, QLineEdit, QWidget

    from mrfoundry.app.analysis_resolution import AnalysisResolutionDialog
    from mrfoundry.app.main_window import MainWindow

pytestmark = pytest.mark.gui

WaitUntil = Callable[[Callable[[], bool]], bool]

_WAIT_TIMEOUT_S = 120.0
_POLL_INTERVAL_S = 0.001
# The values of tests/test_cli.py for the same model.
_WALL_MM = 40.0
_SPACING_MM = 8.0
_MM_PER_M = 1000.0


@pytest.fixture
def window(
    qapp: "QApplication",
    tmp_path: Path,
    dispose_window: Callable[["QApplication", "MainWindow"], None],
) -> Iterator["MainWindow"]:
    from PySide6.QtCore import QSettings

    from mrfoundry.app.main import create_main_window

    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    main_window = create_main_window(qapp, settings, language="en")
    # As in test_field_preview.py: the Windows CI runners cannot create the VTK OpenGL context.
    if sys.platform != "win32":
        main_window.show()
    qapp.processEvents()
    yield main_window
    main_window.set_language("en")
    dispose_window(qapp, main_window)


@pytest.fixture
def wait_until(qapp: "QApplication") -> WaitUntil:
    def wait(condition: Callable[[], bool]) -> bool:
        deadline = time.monotonic() + _WAIT_TIMEOUT_S
        while not condition():
            if time.monotonic() > deadline:
                return False
            qapp.processEvents()
            time.sleep(_POLL_INTERVAL_S)
        return True

    return wait


@pytest.fixture
def project_window(window: "MainWindow", tmp_path: Path, wait_until: WaitUntil) -> "MainWindow":
    from mrfoundry.cad import make_box_with_cylinder, write_step

    step = tmp_path / "housing.step"
    write_step(make_box_with_cylinder(), step)
    assert window.create_project(step, None, tmp_path / "housing.mrcast")
    assert wait_until(lambda: not window.is_busy), "the project was not created"
    return window


def _analyze(window: "MainWindow", wait_until: WaitUntil, resolution: object | None = None) -> None:
    finished: list[bool] = []
    window.analysis_finished.connect(finished.append)
    started = window.start_analysis() if resolution is None else window.start_analysis(resolution)  # type: ignore[arg-type]
    assert started
    assert wait_until(lambda: bool(finished)), "the analysis did not finish"
    assert finished == [True]


def _record_calls(monkeypatch: pytest.MonkeyPatch, name: str) -> list[dict[str, Any]]:
    """Wrap ``mrfoundry.app.analysis_worker.<name>``; return the list of its calls."""
    from mrfoundry.app import analysis_worker

    real = getattr(analysis_worker, name)
    calls: list[dict[str, Any]] = []

    def recording(*args: Any, **kwargs: Any) -> Any:
        calls.append({"args": args, "kwargs": kwargs})
        return real(*args, **kwargs)

    monkeypatch.setattr(analysis_worker, name, recording)
    return calls


def test_default_is_automatic(
    window: "MainWindow", wait_until: WaitUntil, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mrfoundry.app.analysis_resolution import AUTOMATIC, AnalysisResolutionDialog

    assert AUTOMATIC.spacing_m is None
    assert AUTOMATIC.thinnest_wall_m is None
    dialog = AnalysisResolutionDialog()
    assert not dialog.wall_check.isChecked()
    assert not dialog.spacing_check.isChecked()
    dialog.accept()
    assert dialog.resolution == AUTOMATIC

    calls = _record_calls(monkeypatch, "analyze_casting_model")
    _analyze(window, wait_until)

    assert len(calls) == 1
    assert calls[0]["args"][1] is None
    assert calls[0]["kwargs"]["thinnest_wall_m"] is None


def test_chosen_values_reach_the_model_analysis(
    window: "MainWindow", wait_until: WaitUntil, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mrfoundry.app.analysis_resolution import AnalysisResolution

    calls = _record_calls(monkeypatch, "analyze_casting_model")
    _analyze(window, wait_until, AnalysisResolution(thinnest_wall_mm=_WALL_MM))
    _analyze(window, wait_until, AnalysisResolution(spacing_mm=_SPACING_MM))

    assert calls[0]["args"][1] is None
    assert calls[0]["kwargs"]["thinnest_wall_m"] == pytest.approx(_WALL_MM / _MM_PER_M)
    assert calls[1]["args"][1] == pytest.approx(_SPACING_MM / _MM_PER_M)
    assert calls[1]["kwargs"]["thinnest_wall_m"] is None


def test_chosen_values_reach_the_project_analysis_and_the_record(
    project_window: "MainWindow", wait_until: WaitUntil, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mrfoundry.app.analysis_resolution import AnalysisResolution

    calls = _record_calls(monkeypatch, "run_distance_analysis")
    _analyze(project_window, wait_until, AnalysisResolution(thinnest_wall_mm=_WALL_MM))
    _analyze(project_window, wait_until, AnalysisResolution(spacing_mm=_SPACING_MM))

    assert calls[0]["args"][1] is None
    assert calls[0]["kwargs"]["thinnest_wall_m"] == pytest.approx(_WALL_MM / _MM_PER_M)
    assert calls[1]["args"][1] == pytest.approx(_SPACING_MM / _MM_PER_M)
    analyses = project_window.project_panel.analyses_list.topLevelItemCount()
    assert analyses == 2
    shown = project_window.shown_analysis
    assert shown is not None
    assert shown.record is not None
    assert max(shown.record.spacing_m) == pytest.approx(_SPACING_MM / _MM_PER_M)
    assert f"{_SPACING_MM:g}" in project_window.statusBar().currentMessage()


def test_analyze_action_asks_and_cancel_starts_nothing(
    window: "MainWindow", wait_until: WaitUntil, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mrfoundry.app.analysis_resolution import AnalysisResolution

    asked: list[bool] = []
    answers: list[AnalysisResolution | None] = [None, AnalysisResolution(spacing_mm=_SPACING_MM)]

    def ask() -> AnalysisResolution | None:
        asked.append(True)
        return answers.pop(0)

    monkeypatch.setattr(window, "_ask_analysis_resolution", ask)
    calls = _record_calls(monkeypatch, "analyze_casting_model")

    window.analyze_action.trigger()
    assert asked == [True]
    assert not window.is_analysis_running
    assert calls == []

    finished: list[bool] = []
    window.analysis_finished.connect(finished.append)
    window.analyze_action.trigger()
    assert wait_until(lambda: bool(finished))
    assert finished == [True]
    assert calls[0]["args"][1] == pytest.approx(_SPACING_MM / _MM_PER_M)


def test_dialog_returns_the_chosen_value(qapp: "QApplication") -> None:
    from mrfoundry.app.analysis_resolution import AnalysisResolution, AnalysisResolutionDialog

    dialog = AnalysisResolutionDialog()
    assert not dialog.wall_edit.isEnabled()
    dialog.wall_check.setChecked(True)
    assert dialog.wall_edit.isEnabled()
    assert not dialog.spacing_edit.isEnabled()
    dialog.wall_edit.setText("2,5")  # a decimal comma
    dialog.accept()
    assert dialog.resolution == AnalysisResolution(thinnest_wall_mm=2.5)

    dialog = AnalysisResolutionDialog()
    dialog.spacing_check.setChecked(True)
    dialog.spacing_edit.setText(" 1.25 ")
    dialog.accept()
    assert dialog.resolution == AnalysisResolution(spacing_mm=1.25)


def test_dialog_allows_both_values_as_the_cli_does(qapp: "QApplication") -> None:
    from mrfoundry.app.analysis_resolution import AnalysisResolution, AnalysisResolutionDialog

    dialog = AnalysisResolutionDialog()
    dialog.wall_check.setChecked(True)
    dialog.spacing_check.setChecked(True)
    dialog.wall_edit.setText(str(_WALL_MM))
    dialog.spacing_edit.setText(str(_SPACING_MM))
    dialog.accept()
    both = AnalysisResolution(spacing_mm=_SPACING_MM, thinnest_wall_mm=_WALL_MM)
    assert dialog.resolution == both


def test_both_values_reach_the_project_analysis_and_the_record(
    project_window: "MainWindow", wait_until: WaitUntil, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mrfoundry.app.analysis_resolution import AnalysisResolution

    calls = _record_calls(monkeypatch, "run_distance_analysis")
    both = AnalysisResolution(spacing_mm=_SPACING_MM, thinnest_wall_mm=_WALL_MM)
    _analyze(project_window, wait_until, both)

    assert calls[0]["args"][1] == pytest.approx(_SPACING_MM / _MM_PER_M)
    assert calls[0]["kwargs"]["thinnest_wall_m"] == pytest.approx(_WALL_MM / _MM_PER_M)
    shown = project_window.shown_analysis
    assert shown is not None
    assert shown.record is not None
    assert shown.record.thinnest_wall_source == "given"
    assert shown.record.thinnest_wall_m == pytest.approx(_WALL_MM / _MM_PER_M)


def test_dialog_shows_the_initial_choice(qapp: "QApplication") -> None:
    from mrfoundry.app.analysis_resolution import AnalysisResolution, AnalysisResolutionDialog

    both = AnalysisResolution(spacing_mm=_SPACING_MM, thinnest_wall_mm=_WALL_MM)
    dialog = AnalysisResolutionDialog(initial=both)
    assert dialog.wall_check.isChecked()
    assert dialog.spacing_check.isChecked()
    assert dialog.wall_edit.isEnabled()
    dialog.accept()
    assert dialog.resolution == both

    only_wall = AnalysisResolutionDialog(initial=AnalysisResolution(thinnest_wall_mm=_WALL_MM))
    assert only_wall.wall_check.isChecked()
    assert not only_wall.spacing_check.isChecked()


@pytest.mark.parametrize("decimal_point", [".", ","])
@pytest.mark.parametrize("value_mm", [1e-16, 1e16])
def test_dialog_prefills_only_text_its_parser_accepts(
    qapp: "QApplication", value_mm: float, decimal_point: str
) -> None:
    """A stored length that would need an exponent leaves that option on automatic (#531)."""
    from mrfoundry.app.analysis_resolution import (
        AnalysisResolution,
        AnalysisResolutionDialog,
        parse_length_mm,
    )

    for initial in (
        AnalysisResolution(spacing_mm=value_mm, thinnest_wall_mm=_WALL_MM),
        AnalysisResolution(spacing_mm=_SPACING_MM, thinnest_wall_mm=value_mm),
    ):
        dialog = AnalysisResolutionDialog(initial=initial, decimal_point=decimal_point)
        for check, edit in (
            (dialog.wall_check, dialog.wall_edit),
            (dialog.spacing_check, dialog.spacing_edit),
        ):
            if check.isChecked():
                parse_length_mm(edit.text())
            else:
                assert edit.text() == ""
                assert not edit.isEnabled()
        # The other, ordinary value is still prefilled, so the dialog accepts its own start.
        assert dialog.wall_check.isChecked() != (initial.thinnest_wall_mm == value_mm)
        assert dialog.spacing_check.isChecked() != (initial.spacing_mm == value_mm)
        dialog.accept()
        assert dialog.resolution == AnalysisResolution(
            spacing_mm=None if initial.spacing_mm == value_mm else initial.spacing_mm,
            thinnest_wall_mm=None if initial.thinnest_wall_mm == value_mm else _WALL_MM,
        )


def test_dialog_remembers_the_last_choice_of_the_project(
    project_window: "MainWindow", wait_until: WaitUntil, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mrfoundry.app.analysis_resolution import AUTOMATIC, AnalysisResolution

    shown: list[AnalysisResolution] = []
    real_init = __import__(
        "mrfoundry.app.analysis_resolution", fromlist=["AnalysisResolutionDialog"]
    ).AnalysisResolutionDialog.__init__

    def spy(self: Any, parent: Any = None, initial: Any = AUTOMATIC, *rest: Any) -> None:
        shown.append(initial)
        real_init(self, parent, initial, *rest)

    monkeypatch.setattr("mrfoundry.app.analysis_resolution.AnalysisResolutionDialog.__init__", spy)
    monkeypatch.setattr(
        "mrfoundry.app.analysis_resolution.AnalysisResolutionDialog.exec", lambda self: 0
    )

    assert project_window._ask_analysis_resolution() is None
    assert shown == [AUTOMATIC]  # no analysis yet

    chosen = AnalysisResolution(spacing_mm=_SPACING_MM, thinnest_wall_mm=_WALL_MM)
    _analyze(project_window, wait_until, chosen)
    assert project_window._ask_analysis_resolution() is None
    assert shown[-1] == chosen

    _analyze(project_window, wait_until, AUTOMATIC)
    assert project_window._ask_analysis_resolution() is None
    assert shown[-1] == AUTOMATIC


def test_last_resolution_reads_the_last_analysis_step() -> None:
    from datetime import UTC, datetime

    from mrfoundry.app.analysis_resolution import AUTOMATIC, AnalysisResolution, last_resolution
    from mrfoundry.project import Provenance, ProvenanceStep
    from mrfoundry.workflow import ANALYSIS_STEP_NAME

    def step(name: str, spacing: float | None, wall: float | None) -> ProvenanceStep:
        return ProvenanceStep(
            name=name,
            timestamp=datetime(2026, 1, 1, tzinfo=UTC),
            parameters={"requested_spacing_m": spacing, "given_thinnest_wall_m": wall},
        )

    assert last_resolution(Provenance()) == AUTOMATIC
    steps = [
        step(ANALYSIS_STEP_NAME, 0.008, None),
        step(ANALYSIS_STEP_NAME, 0.008, 0.04),
        step("import", None, None),
    ]
    assert last_resolution(Provenance(steps=steps)) == AnalysisResolution(
        spacing_mm=8.0, thinnest_wall_mm=40.0
    )
    assert last_resolution(Provenance(steps=[*steps, step(ANALYSIS_STEP_NAME, None, None)])) == (
        AUTOMATIC
    )


@pytest.mark.parametrize(
    "stored",
    [
        # Too large for a float: once raised OverflowError.
        pytest.param(10**400, id="huge-int"),
        pytest.param(-(10**400), id="huge-negative-int"),
        # A float in meters, but not once converted to mm.
        pytest.param(10**306, id="large-int"),
        pytest.param(1e306, id="large-float"),
        pytest.param(None, id="null"),
        pytest.param(True, id="true"),
        pytest.param(False, id="false"),
        pytest.param("0.008", id="numeric-str"),
        pytest.param("", id="empty-str"),
        pytest.param(0, id="zero-int"),
        pytest.param(0.0, id="zero-float"),
        pytest.param(-0.0, id="negative-zero"),
        pytest.param(-1, id="negative-int"),
        pytest.param(-0.008, id="negative-float"),
    ],
)
@pytest.mark.parametrize("which", ["requested_spacing_m", "given_thinnest_wall_m"])
def test_last_resolution_ignores_a_stored_value_that_is_not_a_length(
    which: str, stored: object
) -> None:
    """Any JSON scalar may be stored; one that is not a usable length leaves that option out."""
    from datetime import UTC, datetime

    from mrfoundry.app.analysis_resolution import AnalysisResolution, last_resolution
    from mrfoundry.project import Provenance, ProvenanceStep
    from mrfoundry.workflow import ANALYSIS_STEP_NAME

    parameters: dict[str, Any] = {
        "requested_spacing_m": _SPACING_MM / _MM_PER_M,
        "given_thinnest_wall_m": _WALL_MM / _MM_PER_M,
    }
    parameters[which] = stored
    step = ProvenanceStep(
        name=ANALYSIS_STEP_NAME,
        timestamp=datetime(2026, 1, 1, tzinfo=UTC),
        parameters=parameters,
    )

    resolution = last_resolution(Provenance(steps=[step]))

    other = (
        AnalysisResolution(thinnest_wall_mm=_WALL_MM)
        if which == "requested_spacing_m"
        else AnalysisResolution(spacing_mm=_SPACING_MM)
    )
    assert resolution == other


@pytest.mark.parametrize("bad", ["", "0", "-1", "nan", "inf", "abc"])
@pytest.mark.parametrize("which", ["wall", "spacing"])
def test_invalid_input_is_rejected(qapp: "QApplication", which: str, bad: str) -> None:
    from PySide6.QtWidgets import QDialog

    from mrfoundry.app.analysis_resolution import AUTOMATIC, AnalysisResolutionDialog

    dialog = AnalysisResolutionDialog()
    if which == "wall":
        dialog.wall_check.setChecked(True)
        dialog.wall_edit.setText(bad)
    else:
        dialog.spacing_check.setChecked(True)
        dialog.spacing_edit.setText(bad)
    dialog.accept()

    assert dialog.result() != QDialog.DialogCode.Accepted
    assert dialog.resolution == AUTOMATIC
    assert not dialog.error_label.isHidden() or sys.platform == "win32"
    assert dialog.error_label.text().startswith("Invalid length")
    assert "not a number" not in dialog.error_label.text()


def _type_into(edit: "QLineEdit", typed: str) -> None:
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QKeyEvent
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    edit.clear()
    for character in typed:
        if character.isascii():
            QTest.keyClicks(edit, character)  # crashes on non-ASCII characters
        else:
            for kind in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
                event = QKeyEvent(
                    kind, Qt.Key.Key_unknown, Qt.KeyboardModifier.NoModifier, character
                )
                QApplication.sendEvent(edit, event)


@pytest.mark.parametrize("which", ["wall", "spacing"])
@pytest.mark.parametrize(
    ("typed", "expected"),
    [("12.5", 12.5), ("12,5", 12.5), ("+3,5", 3.5)],
)
def test_keystrokes_in_the_dialog_fields_are_read(
    qapp: "QApplication", which: str, typed: str, expected: float
) -> None:
    from mrfoundry.app.analysis_resolution import AnalysisResolutionDialog

    dialog = AnalysisResolutionDialog()
    check, edit = (
        (dialog.wall_check, dialog.wall_edit)
        if which == "wall"
        else (dialog.spacing_check, dialog.spacing_edit)
    )
    check.setChecked(True)
    _type_into(edit, typed)
    dialog.accept()
    chosen = dialog.resolution.thinnest_wall_mm if which == "wall" else dialog.resolution.spacing_mm
    assert chosen == pytest.approx(expected)


@pytest.mark.parametrize("which", ["wall", "spacing"])
@pytest.mark.parametrize("typed", ["1 234,5", "12 5", "\u221212,5", "\u0661\u0662", "\uff11\uff12"])
def test_keystrokes_that_are_not_a_plain_number_are_refused_not_cut(
    qapp: "QApplication", which: str, typed: str
) -> None:
    from PySide6.QtWidgets import QDialog

    from mrfoundry.app.analysis_resolution import AUTOMATIC, AnalysisResolutionDialog

    dialog = AnalysisResolutionDialog()
    check, edit = (
        (dialog.wall_check, dialog.wall_edit)
        if which == "wall"
        else (dialog.spacing_check, dialog.spacing_edit)
    )
    check.setChecked(True)
    _type_into(edit, typed)
    assert edit.text() == typed  # the field keeps what was typed: nothing is dropped silently
    dialog.accept()
    assert dialog.result() != QDialog.DialogCode.Accepted
    assert dialog.resolution == AUTOMATIC
    assert dialog.error_label.text().startswith("Invalid length")


def test_parse_length_uses_the_cli_check() -> None:
    from mrfoundry.app.analysis_resolution import parse_length_mm

    assert parse_length_mm("0.5") == 0.5
    assert parse_length_mm("12.5") == parse_length_mm("12,5") == 12.5
    assert parse_length_mm("1,234") == 1.234  # a separator is always decimal
    for bad in ("0", "-2", "nan", "x", "abc", "1.234,5", "1,2,3", "1e3"):
        with pytest.raises(ValueError, match=r"positive|number"):
            parse_length_mm(bad)


def test_chosen_values_survive_saving_unsaved_changes_first(
    project_window: "MainWindow", wait_until: WaitUntil, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mrfoundry.app.analysis_resolution import AnalysisResolution

    calls = _record_calls(monkeypatch, "run_distance_analysis")
    assert project_window.set_mold_top("+z")
    assert project_window.is_modified

    # The unsaved change is saved first; the analysis starts when the save has succeeded.
    _analyze(project_window, wait_until, AnalysisResolution(spacing_mm=_SPACING_MM))

    assert not project_window.is_modified
    assert len(calls) == 1
    assert calls[0]["args"][1] == pytest.approx(_SPACING_MM / _MM_PER_M)


def _show_active(qapp: "QApplication", dialog: "QWidget") -> bool:
    """Show ``dialog`` as the active window; ``False`` where a test cannot (Windows CI).

    Keyboard focus needs a shown, active window. The Windows CI runners show no windows, so
    the checks that need one are skipped there, as in the other app tests.
    """
    if sys.platform == "win32":
        return False
    dialog.show()
    dialog.activateWindow()
    qapp.processEvents()
    return True


def _focused(qapp: "QApplication", dialog: "QWidget") -> "QWidget | None":
    """The widget with keyboard focus in the shown, active ``dialog``."""
    from PySide6.QtWidgets import QApplication

    qapp.processEvents()
    assert dialog.isActiveWindow()
    return QApplication.focusWidget()


@pytest.mark.parametrize(
    ("wall", "spacing", "rejected"),
    [
        ("abc", None, "wall"),
        (None, "0", "spacing"),
        ("2.5", "-1", "spacing"),
        ("", "1.25", "wall"),
        ("nan", "abc", "wall"),  # both bad: the first one gets focus
    ],
)
def test_a_rejected_value_gets_focus_with_its_text_selected(
    qapp: "QApplication", wall: str | None, spacing: str | None, rejected: str
) -> None:
    from PySide6.QtWidgets import QDialog

    from mrfoundry.app.analysis_resolution import AnalysisResolutionDialog

    dialog = AnalysisResolutionDialog()
    for text, check, edit in (
        (wall, dialog.wall_check, dialog.wall_edit),
        (spacing, dialog.spacing_check, dialog.spacing_edit),
    ):
        if text is not None:
            check.setChecked(True)
            edit.setText(text)
    shown = _show_active(qapp, dialog)
    dialog.buttons.button(dialog.buttons.StandardButton.Ok).setFocus()
    dialog.accept()

    edit = dialog.wall_edit if rejected == "wall" else dialog.spacing_edit
    assert dialog.result() != QDialog.DialogCode.Accepted
    assert dialog.focusWidget() is edit
    if shown:
        assert _focused(qapp, dialog) is edit
    assert edit.selectedText() == edit.text()
    assert edit.hasSelectedText() == bool(edit.text())
    dialog.close()


@pytest.mark.parametrize("which", ["wall", "spacing"])
def test_ticking_a_checkbox_moves_focus_to_its_field(qapp: "QApplication", which: str) -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    from mrfoundry.app.analysis_resolution import AnalysisResolutionDialog

    dialog = AnalysisResolutionDialog()
    check, edit = (
        (dialog.wall_check, dialog.wall_edit)
        if which == "wall"
        else (dialog.spacing_check, dialog.spacing_edit)
    )
    shown = _show_active(qapp, dialog)
    check.setFocus()
    if shown:
        QTest.keyClick(check, Qt.Key.Key_Space)  # a tick from the keyboard
    else:
        check.click()
    assert check.isChecked()
    assert edit.isEnabled()
    assert dialog.focusWidget() is edit
    if shown:
        assert _focused(qapp, dialog) is edit

    check.setFocus()
    check.click()  # unticking leaves focus where it is
    assert not check.isChecked()
    assert dialog.focusWidget() is check
    dialog.close()


def test_a_prefilled_choice_does_not_take_focus_from_the_first_control(
    qapp: "QApplication",
) -> None:
    from mrfoundry.app.analysis_resolution import AnalysisResolution, AnalysisResolutionDialog

    dialog = AnalysisResolutionDialog(
        initial=AnalysisResolution(spacing_mm=8.0, thinnest_wall_mm=40.0)
    )
    assert dialog.focusWidget() not in (dialog.wall_edit, dialog.spacing_edit)


def test_the_fields_are_named_after_their_checkboxes_in_the_current_language(
    window: "MainWindow", qapp: "QApplication"
) -> None:
    from mrfoundry.app.analysis_resolution import AnalysisResolutionDialog

    dialog = AnalysisResolutionDialog(window)
    assert dialog.wall_edit.accessibleName() == "Given thinnest wall thickness (mm):"
    assert dialog.spacing_edit.accessibleName() == "Explicit voxel spacing (mm):"
    window.set_language("pl")
    qapp.processEvents()  # the LanguageChange event that Qt posts
    assert dialog.wall_edit.accessibleName() == "Podana grubość najcieńszej ścianki (mm):"
    assert dialog.spacing_edit.accessibleName() == "Podany rozmiar woksela (mm):"
    window.set_language("en")
    qapp.processEvents()
    assert dialog.wall_edit.accessibleName() == "Given thinnest wall thickness (mm):"
    assert dialog.spacing_edit.accessibleName() == "Explicit voxel spacing (mm):"


def test_the_hint_says_the_spacing_is_the_largest_edge_in_the_current_language(
    window: "MainWindow", qapp: "QApplication"
) -> None:
    from mrfoundry.app.analysis_resolution import AnalysisResolutionDialog

    english = (
        "An explicit voxel spacing is the largest voxel edge: each axis gets the largest edge "
        "not above it that fits the model, so the edges used can be smaller."
    )
    english_both = "With both, the explicit spacing sets the largest voxel edge"
    dialog = AnalysisResolutionDialog(window)
    assert dialog.spacing_hint_label.text() == english
    assert english_both in dialog.hint_label.text()
    window.set_language("pl")
    qapp.processEvents()  # the LanguageChange event that Qt posts
    assert dialog.spacing_hint_label.text() == (
        "Podany rozmiar woksela to największa krawędź woksela: każda oś dostaje największą "
        "krawędź nie większą od niego, która pasuje do modelu, więc użyte krawędzie mogą być "
        "mniejsze."
    )
    assert (
        "Gdy podano obie, podany rozmiar woksela wyznacza największą krawędź woksela"
        in dialog.hint_label.text()
    )
    window.set_language("en")
    qapp.processEvents()
    assert dialog.spacing_hint_label.text() == english
    assert english_both in dialog.hint_label.text()


def test_the_dialog_says_that_a_running_analysis_cannot_be_canceled(
    window: "MainWindow", qapp: "QApplication"
) -> None:
    from mrfoundry.app.analysis_resolution import AnalysisResolutionDialog

    english = "The analysis cannot be canceled once it has started."
    dialog = AnalysisResolutionDialog(window)
    dialog.show()
    qapp.processEvents()
    assert dialog.no_cancel_label.isVisible()
    assert dialog.no_cancel_label.text() == english
    window.set_language("pl")
    qapp.processEvents()  # the LanguageChange event that Qt posts
    assert dialog.no_cancel_label.text() == "Rozpoczętej analizy nie można anulować."
    window.set_language("en")
    qapp.processEvents()
    assert dialog.no_cancel_label.text() == english
    dialog.close()


@pytest.mark.parametrize("language", ["en", "pl"])
def test_the_hints_are_not_clipped_when_the_dialog_opens(
    window: "MainWindow", qapp: "QApplication", language: str
) -> None:
    from mrfoundry.app.analysis_resolution import AnalysisResolutionDialog

    window.set_language(language)
    qapp.processEvents()
    dialog = AnalysisResolutionDialog(window)
    dialog.show()
    qapp.processEvents()
    for label in (dialog.hint_label, dialog.spacing_hint_label, dialog.no_cancel_label):
        assert label.height() >= label.heightForWidth(label.width())
    dialog.close()


def _clipped_texts(dialog: "QWidget") -> list[str]:
    """The visible labels of ``dialog`` that are lower than their text needs."""
    from PySide6.QtWidgets import QLabel

    return [
        label.text()
        for label in dialog.findChildren(QLabel)
        if label.isVisible() and label.height() < label.heightForWidth(label.width())
    ]


def _reject_a_spacing(qapp: "QApplication", dialog: "AnalysisResolutionDialog") -> None:
    """Enter an invalid voxel spacing and press OK, so that the dialog shows its message."""
    from PySide6.QtWidgets import QDialogButtonBox

    if not dialog.spacing_check.isChecked():
        dialog.spacing_check.click()
    dialog.spacing_edit.setText("x")
    dialog.buttons.button(QDialogButtonBox.StandardButton.Ok).click()
    qapp.processEvents()
    assert dialog.error_label.isVisible()


def _set_screen(monkeypatch: pytest.MonkeyPatch, widget: "QWidget", height_px: int) -> None:
    """Let ``widget`` be on a screen ``height_px`` high, whatever screen the test runs on."""
    from PySide6.QtCore import QRect

    class Screen:
        def availableGeometry(self) -> QRect:
            return QRect(0, 0, 1280, height_px)

    monkeypatch.setattr(widget, "screen", Screen)


@pytest.mark.parametrize("font_px", [None, 18])
@pytest.mark.parametrize("language", ["en", "pl"])
def test_no_text_is_clipped_with_the_invalid_length_message(
    window: "MainWindow",
    qapp: "QApplication",
    monkeypatch: pytest.MonkeyPatch,
    language: str,
    font_px: int | None,
) -> None:
    from mrfoundry.app.analysis_resolution import AnalysisResolutionDialog

    window.set_language(language)
    qapp.processEvents()
    dialog = AnalysisResolutionDialog(window)
    _set_screen(monkeypatch, window, 2000)  # high enough for all texts in any font
    _set_screen(monkeypatch, dialog, 2000)
    if font_px is not None:
        font = dialog.font()
        font.setPixelSize(font_px)
        dialog.setFont(font)
    dialog.show()
    qapp.processEvents()
    assert _clipped_texts(dialog) == []

    _reject_a_spacing(qapp, dialog)
    assert _clipped_texts(dialog) == []
    scroll_bar = dialog.scroll_area.verticalScrollBar()
    assert scroll_bar.maximum() == 0

    # Wide first: with some fonts the dialog opens as narrow as it can be.
    wide_px = 2 * dialog.width()
    dialog.resize(wide_px, 1)
    qapp.processEvents()
    dialog.resize(1, 1)  # as low and narrow as the user can make it
    qapp.processEvents()
    assert dialog.width() < wide_px
    assert _clipped_texts(dialog) == []
    assert scroll_bar.maximum() == 0
    dialog.close()


@pytest.mark.parametrize("language", ["en", "pl"])
def test_the_buttons_stay_on_a_screen_too_low_for_the_texts(
    window: "MainWindow", qapp: "QApplication", monkeypatch: pytest.MonkeyPatch, language: str
) -> None:
    from PySide6.QtCore import QPoint, Qt

    from mrfoundry.app.analysis_resolution import AnalysisResolutionDialog

    screen_px = 240
    window.set_language(language)
    qapp.processEvents()
    dialog = AnalysisResolutionDialog(window)
    _set_screen(monkeypatch, window, screen_px)
    _set_screen(monkeypatch, dialog, screen_px)
    dialog.show()
    dialog.move(0, 0)
    dialog.resize(dialog.width(), 1)
    qapp.processEvents()
    dialog.move(0, screen_px - dialog.frameGeometry().height())  # at the bottom of the screen
    _reject_a_spacing(qapp, dialog)
    dialog.resize(1, 1)  # narrower: the texts need even more height
    qapp.processEvents()

    # On Windows, Qt would else force the full height of the texts at every resize.
    assert not dialog.hasHeightForWidth()
    assert dialog.frameGeometry().top() >= 0
    assert dialog.frameGeometry().bottom() < screen_px
    # The sentence about canceling too: the user must see it before pressing OK.
    for widget in (dialog.no_cancel_label, dialog.error_label, dialog.buttons):
        assert widget.parentWidget() is dialog  # not in the part that scrolls
        assert dialog.rect().contains(widget.geometry())
    area = dialog.scroll_area

    def rejected_field_is_in_view() -> bool:
        top_left = dialog.spacing_edit.mapTo(area.viewport(), QPoint(0, 0))
        return area.viewport().rect().contains(dialog.spacing_edit.rect().translated(top_left))

    assert rejected_field_is_in_view()
    # The texts are whole and scroll, also with the keyboard.
    assert _clipped_texts(dialog) == []
    assert area.verticalScrollBar().maximum() > 0
    assert area.focusPolicy() == Qt.FocusPolicy.StrongFocus
    # The message is already shown, so nothing changes its size: also from a position that cuts
    # only the border of the field, the whole field comes back into view.
    for value in range(area.verticalScrollBar().maximum() + 1):
        area.verticalScrollBar().setValue(value)
        _reject_a_spacing(qapp, dialog)
        assert rejected_field_is_in_view(), value
    dialog.close()


def test_a_dialog_that_grows_at_the_bottom_of_the_screen_moves_up(
    window: "MainWindow", qapp: "QApplication", monkeypatch: pytest.MonkeyPatch
) -> None:
    from mrfoundry.app.analysis_resolution import AnalysisResolutionDialog

    screen_px = 2000
    dialog = AnalysisResolutionDialog(window)
    _set_screen(monkeypatch, window, screen_px)
    _set_screen(monkeypatch, dialog, screen_px)
    dialog.show()
    qapp.processEvents()
    height_before = dialog.height()
    dialog.move(0, screen_px - dialog.frameGeometry().height())
    qapp.processEvents()
    _reject_a_spacing(qapp, dialog)
    assert dialog.height() > height_before
    assert dialog.frameGeometry().bottom() < screen_px
    dialog.close()


def test_a_dialog_put_partly_below_the_screen_stays_there_when_made_narrower(
    window: "MainWindow", qapp: "QApplication", monkeypatch: pytest.MonkeyPatch
) -> None:
    from mrfoundry.app.analysis_resolution import AnalysisResolutionDialog

    dialog = AnalysisResolutionDialog(window)
    _set_screen(monkeypatch, window, 2000)
    _set_screen(monkeypatch, dialog, 2000)
    dialog.show()
    qapp.processEvents()
    # Wide and low first: with some fonts the dialog opens as narrow as it can be.
    dialog.resize(2 * dialog.width(), dialog.height())
    qapp.processEvents()
    dialog.resize(dialog.width(), 1)
    dialog.move(0, 1950)
    qapp.processEvents()
    top, height_before = dialog.y(), dialog.height()
    dialog.resize(1, dialog.height())
    qapp.processEvents()
    assert dialog.height() > height_before
    assert dialog.y() == top
    dialog.close()


def test_the_dialog_fits_a_lower_screen_it_is_moved_to(
    window: "MainWindow", qapp: "QApplication", monkeypatch: pytest.MonkeyPatch
) -> None:
    from mrfoundry.app.analysis_resolution import AnalysisResolutionDialog

    dialog = AnalysisResolutionDialog(window)
    _set_screen(monkeypatch, window, 2000)
    _set_screen(monkeypatch, dialog, 2000)
    dialog.show()
    qapp.processEvents()
    _set_screen(monkeypatch, dialog, 240)
    dialog.move(dialog.x() + 10, 0)
    qapp.processEvents()
    assert dialog.frameGeometry().height() <= 240
    assert dialog.rect().contains(dialog.buttons.geometry())
    scroll_bar = dialog.scroll_area.verticalScrollBar()
    assert scroll_bar.maximum() > 0
    _set_screen(monkeypatch, dialog, 2000)
    dialog.move(dialog.x() + 10, 0)
    qapp.processEvents()
    # Back on a high screen all texts are whole without scrolling. The dialog can be lower than
    # it opened: Qt may open it higher than its texts need.
    assert _clipped_texts(dialog) == []
    assert scroll_bar.maximum() == 0
    dialog.close()


def test_no_text_is_clipped_after_a_language_change_in_the_open_dialog(
    window: "MainWindow",
    qapp: "QApplication",
    monkeypatch: pytest.MonkeyPatch,
    wait_until: WaitUntil,
) -> None:
    from mrfoundry.app.analysis_resolution import AnalysisResolutionDialog

    dialog = AnalysisResolutionDialog(window)
    _set_screen(monkeypatch, window, 2000)
    _set_screen(monkeypatch, dialog, 2000)
    dialog.show()
    dialog.resize(1, 1)  # the Polish texts need more width and height than the English ones
    qapp.processEvents()
    size_before = dialog.size()
    area = dialog.scroll_area
    window.set_language("pl")
    # The new texts pass through the layouts in several rounds of the event loop.
    assert wait_until(
        lambda: dialog.size() != size_before and area.height() >= area.heightForWidth(area.width())
    )
    assert _clipped_texts(dialog) == []
    assert area.verticalScrollBar().maximum() == 0
    dialog.close()


def test_on_a_low_screen_focus_starts_on_the_first_checkbox_and_shows_on_the_texts(
    window: "MainWindow", qapp: "QApplication", monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest

    from mrfoundry.app.analysis_resolution import AnalysisResolutionDialog

    dialog = AnalysisResolutionDialog(window)
    _set_screen(monkeypatch, window, 240)
    _set_screen(monkeypatch, dialog, 240)
    dialog.resize(dialog.width(), 1)
    if not _show_active(qapp, dialog):
        pytest.skip("no window can be active here")
    area = dialog.scroll_area
    assert area.verticalScrollBar().maximum() > 0
    assert _focused(qapp, dialog) is dialog.wall_check
    assert area.accessibleName() == dialog.windowTitle()

    QTest.keyClick(dialog.wall_check, Qt.Key.Key_Tab)
    QTest.keyClick(dialog.spacing_check, Qt.Key.Key_Tab)
    assert _focused(qapp, dialog) is area
    with_focus = dialog.grab().toImage()
    # With the keyboard: after setFocus() the style draws no focus frame at all.
    QTest.keyClick(area, Qt.Key.Key_Backtab)
    assert _focused(qapp, dialog) is dialog.spacing_check
    area.verticalScrollBar().setValue(0)
    without_focus = dialog.grab().toImage()
    changed = [
        QPoint(x, y)
        for x in range(with_focus.width())
        for y in range(with_focus.height())
        if with_focus.pixel(x, y) != without_focus.pixel(x, y)
    ]
    # The frame is around the texts: on all four sides, and nothing changes farther out.
    frame = area.geometry().adjusted(-3, -3, 3, 3)
    assert {point.x() for point in changed} >= {frame.left(), frame.right()}
    assert {point.y() for point in changed} >= {frame.top(), frame.bottom()}
    assert [point for point in changed if not frame.contains(point)] == []
    dialog.close()


def test_the_dialog_is_freed_when_dropped(qapp: "QApplication") -> None:
    import gc
    import weakref

    from mrfoundry.app.analysis_resolution import AnalysisResolutionDialog

    reference = weakref.ref(AnalysisResolutionDialog())
    gc.collect()
    assert reference() is None  # no slot keeps the dialog alive
