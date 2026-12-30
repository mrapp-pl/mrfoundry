"""Small gaps in the side panels and the number box, found by the coverage measurement (G5).

Every expectation below was first run against the code; none states a wish.
"""

from __future__ import annotations

import shutil
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import numpy as np
import pytest
import trimesh
from PySide6.QtCore import QCoreApplication, QLocale, QSettings
from PySide6.QtGui import QValidator
from PySide6.QtWidgets import QMessageBox, QSlider

from mrfoundry.app import cli
from mrfoundry.app import mesh_numbers as mesh_numbers_module
from mrfoundry.app.model_panel import ModelPanel, format_quantity
from mrfoundry.app.numeric_input import DecimalSpinBox
from mrfoundry.app.parting_plane_panel import PartingPlanePanel, mid_height_m
from mrfoundry.app.project_panel import ProjectPanel
from mrfoundry.app.touching_faces import TouchingFaces
from mrfoundry.core.units import m_to_mm
from mrfoundry.project import (
    AnalysisInputRef,
    AnalysisRecord,
    PartingPlane,
    Project,
    load_project,
    save_project,
)

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow

pytestmark = pytest.mark.gui


# -- model_panel -----------------------------------------------------------------------


@pytest.mark.parametrize("value", [float("inf"), float("-inf"), float("nan")])
def test_format_quantity_shows_a_non_finite_value_as_python_does(value: float) -> None:
    assert format_quantity(value) == str(value)


def _import_result(volume_m3: float) -> Any:
    """A stand-in with the attributes ``ModelPanel`` reads from an ``ImportResult``."""
    mesh = SimpleNamespace(
        is_watertight=True,
        volume_m3=volume_m3,
        area_m2=0.01,
        extent_m=np.array([0.1, 0.08, 0.05]),
        faces=np.zeros((12, 3), dtype=int),
    )
    return SimpleNamespace(
        mesh=mesh,
        source_path=Path("block.stl"),
        reader="stl",
        source_unit="mm",
        warnings=[],
    )


@pytest.fixture(autouse=True)
def _fake_meshes_are_one_body(monkeypatch: pytest.MonkeyPatch) -> None:
    """The fake meshes of these tests carry no triangles; they stand for a single body."""
    monkeypatch.setattr(
        mesh_numbers_module, "kept_touching_faces", lambda mesh: TouchingFaces.NOT_FOUND
    )


@pytest.fixture
def model_panel(qapp: QApplication) -> Iterator[ModelPanel]:
    panel = ModelPanel()
    yield panel
    panel.deleteLater()


def test_a_non_positive_volume_of_a_watertight_mesh_is_withheld(model_panel: ModelPanel) -> None:
    for volume_m3 in (0.0, -1e-3):
        model_panel._result = _import_result(volume_m3)
        assert model_panel.volume_line() == "Volume: not available (see the import warnings)"


def test_an_unknown_warning_code_has_no_translated_message(model_panel: ModelPanel) -> None:
    assert model_panel.message_for_code("no_such_import_warning") is None


def test_a_warning_with_an_unknown_code_falls_back_to_its_own_text(
    model_panel: ModelPanel,
) -> None:
    warning = SimpleNamespace(code=SimpleNamespace(value="no_such_import_warning"), message="raw")
    assert model_panel.warning_message(warning) == "raw"  # type: ignore[arg-type]


# -- numeric_input ---------------------------------------------------------------------


def test_the_box_prefix_is_removed_before_the_number_is_read(qapp: QApplication) -> None:
    box = DecimalSpinBox()
    box.setLocale(QLocale("en"))
    box.setDecimals(2)
    box.setRange(-100.0, 100.0)
    box.setPrefix("~")
    box.setSuffix(" mm")
    assert box._bare("~12.5 mm") == "12.5"
    state, _text, _pos = box.validate("~12.5 mm", 0)
    assert state == QValidator.State.Acceptable
    assert box.valueFromText("~12,5 mm") == pytest.approx(12.5)
    box.deleteLater()


# -- parting_plane_panel ---------------------------------------------------------------


@pytest.fixture
def parting_panel(qapp: QApplication) -> Iterator[PartingPlanePanel]:
    panel = PartingPlanePanel()
    yield panel
    panel.deleteLater()


def test_mid_height_is_the_middle_of_the_range() -> None:
    assert mid_height_m((0.0, 0.1)) == pytest.approx(0.05)


def test_slider_position_of_an_empty_range_is_the_start(
    parting_panel: PartingPlanePanel,
) -> None:
    parting_panel.offset_spin.setRange(5.0, 5.0)
    assert parting_panel._slider_position(5.0) == 0


def test_slider_position_spans_the_range(parting_panel: PartingPlanePanel) -> None:
    parting_panel.offset_spin.setRange(0.0, 100.0)
    assert parting_panel._slider_position(0.0) == 0
    assert parting_panel._slider_position(50.0) == 500
    assert parting_panel._slider_position(100.0) == 1000


def test_a_plane_stored_outside_the_range_widens_the_controls(
    parting_panel: PartingPlanePanel,
) -> None:
    parting_panel.set_state((0.0, 0.1), 0.15, has_orientation=True, editable=True)
    assert parting_panel.offset_spin.maximum() == pytest.approx(150.0)
    assert parting_panel.offset_spin.value() == pytest.approx(150.0)
    assert parting_panel.offset_slider.value() == 1000
    assert parting_panel.offset_m == pytest.approx(0.15)


def test_switching_the_plane_on_off_and_to_mid_height(
    parting_panel: PartingPlanePanel,
) -> None:
    chosen: list[object] = []
    parting_panel.offset_chosen.connect(chosen.append)
    parting_panel.set_state((0.0, 0.1), None, has_orientation=True, editable=True)
    assert not parting_panel.offset_spin.isEnabled()
    parting_panel.enabled_check.setChecked(True)
    assert chosen == [pytest.approx(0.05)]
    parting_panel.offset_spin.setValue(20.0)
    assert chosen[-1] == pytest.approx(0.02)
    parting_panel.mid_height_button.click()
    assert chosen[-1] == pytest.approx(0.05)
    parting_panel.enabled_check.setChecked(False)
    assert chosen[-1] is None
    assert parting_panel.offset_m is None


def test_no_plane_shows_no_height_and_no_range_of_a_previous_project(
    parting_panel: PartingPlanePanel,
) -> None:
    spin, slider = parting_panel.offset_spin, parting_panel.offset_slider
    parting_panel.set_state((0.0, 0.1), 0.02, has_orientation=True, editable=True)
    assert spin.text() == "20.00 mm"
    assert slider.value() == 200

    # Another project without a mold top: no range, no plane.
    parting_panel.set_state(None, None, has_orientation=False, editable=True)

    assert "20" not in spin.text()
    assert spin.text() == spin.specialValueText()
    assert (spin.minimum(), spin.maximum()) == (0.0, 0.0)
    assert slider.value() == slider.minimum()

    # A project with a mold top but no plane: the model's range, still no height.
    parting_panel.set_state((-0.05, 0.05), None, has_orientation=True, editable=True)

    assert spin.text() == spin.specialValueText()
    assert (spin.minimum(), spin.maximum()) == pytest.approx((-50.0, 50.0))
    assert slider.value() == slider.minimum()


def test_committing_the_empty_height_chooses_no_plane(parting_panel: PartingPlanePanel) -> None:
    chosen: list[object] = []
    parting_panel.offset_chosen.connect(chosen.append)
    parting_panel.set_state((-0.05, 0.05), None, has_orientation=True, editable=True)

    parting_panel.commit_pending_input()

    assert chosen == []
    assert parting_panel.offset_m is None


def test_a_plane_placed_after_none_starts_at_mid_height_and_shows_its_height(
    parting_panel: PartingPlanePanel,
) -> None:
    spin = parting_panel.offset_spin
    parting_panel.set_state((0.0, 0.1), 0.02, has_orientation=True, editable=True)
    parting_panel.set_state((-0.05, 0.05), None, has_orientation=True, editable=True)

    parting_panel.enabled_check.setChecked(True)

    assert parting_panel.offset_m == pytest.approx(0.0)
    assert spin.text() == "0.00 mm"
    assert parting_panel.offset_slider.value() == 500

    # A plane at the lowest point shows its height, not the empty text.
    parting_panel.offset_slider.setValue(0)

    assert parting_panel.offset_m == pytest.approx(-0.05)
    assert spin.text() == "-50.00 mm"


def test_the_slider_moves_the_spin_box(parting_panel: PartingPlanePanel) -> None:
    parting_panel.set_state((0.0, 0.1), 0.05, has_orientation=True, editable=True)
    parting_panel.offset_slider.setValue(250)
    assert parting_panel.offset_spin.value() == pytest.approx(25.0)
    assert parting_panel.offset_m == pytest.approx(0.025)


def _echo_state_like_the_window(panel: PartingPlanePanel, range_m: tuple[float, float]) -> None:
    """Answer every chosen offset with ``set_state``, as the main window does."""
    panel.offset_chosen.connect(
        lambda offset_m: panel.set_state(range_m, offset_m, has_orientation=True, editable=True)
    )


@pytest.mark.parametrize("echo", [False, True])
def test_a_slider_drag_from_outside_the_model_keeps_the_handle_and_the_range(
    parting_panel: PartingPlanePanel, echo: bool
) -> None:
    model_range_m = (0.0, 0.12)
    parting_panel.set_state(model_range_m, 0.2, has_orientation=True, editable=True)
    if echo:
        _echo_state_like_the_window(parting_panel, model_range_m)
    chosen: list[float | None] = []
    parting_panel.offset_chosen.connect(chosen.append)
    parting_panel.offset_slider.setValue(500)
    assert chosen == [pytest.approx(0.1)]
    assert parting_panel.offset_slider.value() == 500
    assert parting_panel.offset_spin.minimum() == pytest.approx(0.0)
    assert parting_panel.offset_spin.maximum() == pytest.approx(200.0)
    assert parting_panel.offset_spin.value() == pytest.approx(100.0)
    # The plane is inside the model now, so the outside warning is gone.
    assert "outside the model" not in parting_panel.hint_label.text()


@pytest.mark.parametrize("echo", [False, True])
def test_key_steps_from_outside_the_model_move_the_handle_by_one_step(
    parting_panel: PartingPlanePanel, echo: bool
) -> None:
    model_range_m = (0.0, 0.12)
    parting_panel.set_state(model_range_m, 0.2, has_orientation=True, editable=True)
    if echo:
        _echo_state_like_the_window(parting_panel, model_range_m)
    chosen: list[float | None] = []
    parting_panel.offset_chosen.connect(chosen.append)
    slider = parting_panel.offset_slider
    for _ in range(5):
        slider.triggerAction(QSlider.SliderAction.SliderPageStepSub)
    # One page step (10 of 1000 positions) of the 0-200 mm range shown when the
    # steps started is 2 mm, not a share of a range that shrinks after every step.
    assert [round(m_to_mm(offset), 6) for offset in chosen if offset is not None] == [
        198.0,
        196.0,
        194.0,
        192.0,
        190.0,
    ]
    assert slider.value() == 950
    assert "outside the model" in parting_panel.hint_label.text()
    # An arrow-key step (one position) moves the handle one position as well.
    slider.triggerAction(QSlider.SliderAction.SliderSingleStepSub)
    assert slider.value() == 949
    assert m_to_mm(parting_panel.offset_m or 0.0) == pytest.approx(189.8)


def test_the_arrows_move_the_plane_of_a_small_model_by_a_small_step(
    parting_panel: PartingPlanePanel,
) -> None:
    # A part 0.9 mm high: one click used to jump from 0.3 mm to the end of the model.
    parting_panel.set_state((0.0, 0.0009), 0.0003, has_orientation=True, editable=True)
    chosen: list[object] = []
    parting_panel.offset_chosen.connect(chosen.append)

    parting_panel.offset_spin.stepUp()
    parting_panel.offset_spin.stepDown()
    parting_panel.offset_spin.stepDown()

    assert chosen == [pytest.approx(0.00031), pytest.approx(0.0003), pytest.approx(0.00029)]


@pytest.mark.parametrize(
    ("low_mm", "high_mm", "step_mm"),
    [
        (0.0, 200.0, 1.0),
        (-5.0, 5.0, 1.0),
        (0.0, 9.9999997, 1.0),  # a 10 mm part with float32 vertices
        (0.0, 9.99, 0.1),
        (100.0, 101.0, 0.1),  # the height counts, not the distance from the origin
        (0.0, 0.99, 0.01),
        (0.0, 0.05, 0.01),  # never below the smallest height the field shows
        (3.0, 3.0, 0.01),
    ],
)
def test_the_step_of_the_arrows_follows_the_height_of_the_model(
    parting_panel: PartingPlanePanel, low_mm: float, high_mm: float, step_mm: float
) -> None:
    range_m = (low_mm / 1000.0, high_mm / 1000.0)
    parting_panel.set_state(range_m, mid_height_m(range_m), has_orientation=True, editable=True)

    assert parting_panel.offset_spin.singleStep() == pytest.approx(step_mm)


def test_the_step_of_the_arrows_is_set_again_when_the_model_range_changes(
    parting_panel: PartingPlanePanel,
) -> None:
    spin = parting_panel.offset_spin
    steps = []
    # Another project, another mold top of it, no model, and an ordinary model again; the
    # plane is off in the second one.
    states = [((0.0, 0.0009), 0.0003), ((0.0, 0.0015), None), (None, None), ((0.0, 0.2), 0.1)]
    for range_m, offset_m in states:
        parting_panel.set_state(
            range_m, offset_m, has_orientation=range_m is not None, editable=True
        )
        steps.append(spin.singleStep())

    assert steps == [
        pytest.approx(0.01),
        pytest.approx(0.1),
        pytest.approx(1.0),
        pytest.approx(1.0),
    ]


def test_a_plane_stored_outside_a_small_model_keeps_the_small_step(
    parting_panel: PartingPlanePanel,
) -> None:
    parting_panel.set_state((0.0, 0.0009), 0.05, has_orientation=True, editable=True)

    assert parting_panel.offset_spin.maximum() == pytest.approx(50.0)
    assert parting_panel.offset_spin.singleStep() == pytest.approx(0.01)


def test_a_new_state_with_another_model_range_recomputes_the_controls(
    parting_panel: PartingPlanePanel,
) -> None:
    parting_panel.set_state((0.0, 0.12), 0.2, has_orientation=True, editable=True)
    parting_panel.offset_slider.setValue(500)
    assert parting_panel.offset_spin.maximum() == pytest.approx(200.0)
    parting_panel.set_state((0.0, 0.1), 0.05, has_orientation=True, editable=True)
    assert parting_panel.offset_spin.maximum() == pytest.approx(100.0)
    assert parting_panel.offset_slider.value() == 500


def test_another_offset_with_the_same_model_range_recomputes_the_controls(
    parting_panel: PartingPlanePanel,
) -> None:
    # For example another project with the same model and mold top: the widened range
    # of the previous plane does not carry over.
    parting_panel.set_state((0.0, 0.12), 0.2, has_orientation=True, editable=True)
    parting_panel.set_state((0.0, 0.12), 0.06, has_orientation=True, editable=True)
    assert parting_panel.offset_spin.maximum() == pytest.approx(120.0)
    assert parting_panel.offset_slider.value() == 500


def _controls(panel: PartingPlanePanel) -> tuple[float, float, int]:
    """The range of the height field in mm and the position of the slider."""
    spin = panel.offset_spin
    return spin.minimum(), spin.maximum(), panel.offset_slider.value()


def _finish_job(window: MainWindow) -> None:
    """Process events until the window's background job (open, save) has ended."""
    deadline = time.monotonic() + 120.0
    while window.is_busy:
        assert time.monotonic() < deadline, "the background job did not finish"
        QCoreApplication.processEvents()
        time.sleep(0.001)


def test_an_opened_project_does_not_keep_the_widened_range_of_the_one_before(
    qapp: QApplication,
    tmp_path: Path,
    dispose_window: Callable[[QApplication, MainWindow], None],
) -> None:
    # Issue #1972: a 90 mm high box below the origin, its plane stored at 100 mm.
    from mrfoundry.app.main import create_main_window

    box = trimesh.creation.box(extents=(0.1, 0.08, 0.09))
    box.apply_translation((0.0, 0.0, -0.045))
    model = tmp_path / "box.stl"
    box.export(model, file_type="stl")
    outside, inside = tmp_path / "outside.mrcast", tmp_path / "inside.mrcast"
    assert cli.main(["import", str(model), "--unit", "m", "-o", str(outside)]) == cli.EXIT_OK
    assert cli.main(["set-mold", str(outside), "--top", "+z"]) == cli.EXIT_OK
    # ``mrf set-mold`` refuses a plane outside the model, so it is stored directly.
    loaded = load_project(outside)
    casting = loaded.project.casting_model
    assert casting is not None
    casting = casting.model_copy(update={"parting_plane": PartingPlane(offset_m=0.1)})
    project = loaded.project.model_copy(update={"casting_model": casting})
    save_project(project, outside, loaded.files, provenance=loaded.provenance)

    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    window = create_main_window(qapp, settings, language="en")
    try:
        panel = window.parting_plane_panel

        def open_project(path: Path) -> None:
            assert window.open_project(path)
            _finish_job(window)

        open_project(outside)
        assert _controls(panel) == pytest.approx((-90.0, 100.0, 1000))

        # The range stays while the user moves the plane, and when the project is saved.
        panel.mid_height_button.click()
        assert _controls(panel) == pytest.approx((-90.0, 100.0, 237))
        assert window.save_current_project()
        _finish_job(window)
        assert _controls(panel) == pytest.approx((-90.0, 100.0, 237))

        # Another project with exactly this plane height; -45 mm typed in ``mrf set-mold``
        # differs from the button's height in the last digits (float32 vertices).
        shutil.copy(outside, inside)

        # The same project opened again: its plane now lies inside the model.
        open_project(outside)
        assert _controls(panel) == pytest.approx((-90.0, 0.0, 500))

        # Another project of this model with its plane at the height shown before.
        assert window.set_parting_plane(0.1)
        panel.mid_height_button.click()
        assert _controls(panel) == pytest.approx((-90.0, 100.0, 237))
        shown_m = panel.offset_m
        open_project(inside)
        assert panel.offset_m == shown_m
        assert _controls(panel) == pytest.approx((-90.0, 0.0, 500))
    finally:
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(
                QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.Discard
            )
            dispose_window(qapp, window)


def test_switching_the_plane_off_drops_the_widened_range(
    parting_panel: PartingPlanePanel,
) -> None:
    parting_panel.set_state((0.0, 0.12), 0.2, has_orientation=True, editable=True)
    parting_panel.set_state((0.0, 0.12), None, has_orientation=True, editable=True)
    parting_panel.enabled_check.setChecked(True)
    assert parting_panel.offset_spin.maximum() == pytest.approx(120.0)
    assert parting_panel.offset_slider.value() == 500


def test_without_a_range_the_mid_height_button_and_toggle_choose_nothing(
    parting_panel: PartingPlanePanel,
) -> None:
    chosen: list[object] = []
    parting_panel.offset_chosen.connect(chosen.append)
    parting_panel._on_mid_height()
    parting_panel._on_enabled_toggled(True)  # no range: treated as "off", already off
    assert chosen == []


def test_hint_asks_for_the_mold_top_first(parting_panel: PartingPlanePanel) -> None:
    assert parting_panel.hint_text() == "Choose the mold top first (Orientation menu)."
    parting_panel.set_state((0.0, 0.1), None, has_orientation=True, editable=True)
    assert parting_panel.hint_text() == "Undercuts are not checked yet."


_OUTSIDE_HINT = (
    "The plane lies outside the model along the mold top: -50.00 to 50.00 mm.\n"
    "Undercuts are not checked yet."
)


def test_hint_warns_about_a_plane_stored_outside_the_model(
    parting_panel: PartingPlanePanel,
) -> None:
    # Issue #966: a 100 mm cube centered on the origin with a plane stored 500 mm up.
    parting_panel.set_ui_language("en")
    parting_panel.set_state((-0.05, 0.05), 0.5, has_orientation=True, editable=True)
    assert parting_panel.hint_text() == _OUTSIDE_HINT
    assert parting_panel.hint_label.text() == _OUTSIDE_HINT
    # The plane is still shown where it is stored, not moved.
    assert parting_panel.offset_m == pytest.approx(0.5)
    assert parting_panel.offset_spin.value() == pytest.approx(500.0)


def test_hint_warns_about_a_plane_stored_below_the_model(
    parting_panel: PartingPlanePanel,
) -> None:
    parting_panel.set_ui_language("en")
    parting_panel.set_state((-0.05, 0.05), -0.06, has_orientation=True, editable=True)
    assert parting_panel.hint_text() == _OUTSIDE_HINT


def test_outside_warning_uses_the_range_comparison_of_set_mold(
    parting_panel: PartingPlanePanel,
) -> None:
    # A float32 edge (49.999997 mm) rounds to the spin box's 50.00 mm and is inside.
    parting_panel.set_state((-0.05, 0.049999997), 0.05, has_orientation=True, editable=True)
    assert parting_panel.hint_text() == "Undercuts are not checked yet."


@pytest.mark.parametrize("low_m", [-3e-9, -1e-6, -4e-6])
def test_outside_warning_shows_a_model_end_that_rounds_to_zero_without_a_minus_sign(
    parting_panel: PartingPlanePanel, low_m: float
) -> None:
    # Issue #1472: a tessellated model ends a few nanometers to micrometers below the origin.
    parting_panel.set_ui_language("en")
    parting_panel.set_state((low_m, 0.11999999731), 0.2, has_orientation=True, editable=True)
    assert parting_panel.hint_text() == (
        "The plane lies outside the model along the mold top: 0.00 to 120.00 mm.\n"
        "Undercuts are not checked yet."
    )


def test_outside_warning_keeps_the_sign_of_a_negative_model_end(
    parting_panel: PartingPlanePanel,
) -> None:
    parting_panel.set_ui_language("en")
    parting_panel.set_state((-0.005, 0.12), 0.2, has_orientation=True, editable=True)
    assert parting_panel.hint_text() == (
        "The plane lies outside the model along the mold top: -5.00 to 120.00 mm.\n"
        "Undercuts are not checked yet."
    )


def test_outside_warning_goes_away_when_the_plane_moves_inside_or_is_removed(
    parting_panel: PartingPlanePanel,
) -> None:
    parting_panel.set_ui_language("en")
    parting_panel.set_state((-0.05, 0.05), 0.5, has_orientation=True, editable=True)
    assert parting_panel.hint_label.text() == _OUTSIDE_HINT
    parting_panel.offset_spin.setValue(400.0)  # typed into the widened spin box
    assert parting_panel.offset_m == pytest.approx(0.4)
    assert parting_panel.hint_label.text() == _OUTSIDE_HINT
    parting_panel.offset_spin.setValue(20.0)
    assert parting_panel.offset_m == pytest.approx(0.02)
    assert parting_panel.hint_label.text() == "Undercuts are not checked yet."
    parting_panel.set_state((-0.05, 0.05), 0.5, has_orientation=True, editable=True)
    assert parting_panel.hint_label.text() == _OUTSIDE_HINT
    parting_panel.enabled_check.setChecked(False)
    assert parting_panel.offset_m is None
    assert parting_panel.hint_label.text() == "Undercuts are not checked yet."


def test_outside_warning_in_polish_uses_the_decimal_comma(
    qapp: QApplication, parting_panel: PartingPlanePanel
) -> None:
    from PySide6.QtCore import QCoreApplication, QTranslator

    from mrfoundry.app.languages import translation_binary

    translator = QTranslator()
    assert translator.load(str(translation_binary("pl")))
    QCoreApplication.installTranslator(translator)
    try:
        parting_panel.set_ui_language("pl")
        parting_panel.set_state((-0.05, 0.05), 0.5, has_orientation=True, editable=True)
        assert parting_panel.hint_text() == (
            "Płaszczyzna leży poza modelem w kierunku góry formy: od -50,00 do 50,00 mm.\n"
            "Podcięcia nie są jeszcze sprawdzane."
        )
        # Issue #1472: a model end that rounds to zero has no minus sign, a real one keeps it.
        parting_panel.set_state((-3e-9, 0.11999999731), 0.2, has_orientation=True, editable=True)
        assert " 0,00 " in parting_panel.hint_text()
        assert "-0,00" not in parting_panel.hint_text()
        parting_panel.set_state((-0.005, 0.12), 0.2, has_orientation=True, editable=True)
        assert " -5,00 " in parting_panel.hint_text()
    finally:
        QCoreApplication.removeTranslator(translator)


# -- project_panel ---------------------------------------------------------------------


def test_retranslate_skips_records_that_have_no_list_row(qapp: QApplication) -> None:
    now = datetime(2026, 11, 2, 9, 0, tzinfo=UTC)
    record = AnalysisRecord(
        name="mrfoundry.analysis.distance_field",
        version="3",
        created_at=now,
        input_model=AnalysisInputRef(
            path="input/housing.stl", sha256="0" * 64, source_unit="mm", scale_to_m=1e-3
        ),
        grid={"shape": [3, 3, 3]},
        spacing_m=(0.0125, 0.0125, 0.0125),
        max_distance_m=0.0125,
        voxels_across_thinnest_wall=12.5,
        min_voxels_across_wall=4.0,
    )
    panel = ProjectPanel()
    panel._project = Project(name="housing", created_at=now, modified_at=now, analyses=[record])
    assert panel.analyses_list.topLevelItemCount() == 0  # the list was never filled
    panel.retranslate_ui()  # must not raise on the missing row
    assert panel.analyses_list.topLevelItemCount() == 0
    panel.deleteLater()
