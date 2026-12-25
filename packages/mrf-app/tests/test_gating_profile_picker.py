"""The values of the foundry profile in the gating input panel (needs Qt).

The profiles in ``tests/fixtures/profiles`` and every value here are FICTITIOUS: no such foundry
exists and every number is made up.
"""

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMainWindow, QWidget

from mrfoundry.app.gating_input_panel import _PANEL_MIN_WIDTH_PX, GatingInputPanel
from mrfoundry.app.gating_profile_picker import OfferBox
from mrfoundry.app.languages import LanguageSwitcher, language_decimal_point
from mrfoundry.core.profile import Profile, load_profile

pytestmark = pytest.mark.gui

REPO_ROOT = Path(__file__).resolve().parents[3]
FIXTURES = REPO_ROOT / "tests" / "fixtures" / "profiles"
A_KEY = "profile:fictitious_foundry_a@r2#"
B_KEY = "profile:fictitious_foundry_b@r1#"
_VOLUME_M3 = 0.002
_SPEED = """
[[parameters]]
id = "made_up_speed"
value = 0.5
unit = "m/s"
valid_range = { min = 0.1, max = 0.9, unit = "m/s" }
description = "FICTITIOUS speed."
confidence = "medium"
origin = "foundry_practice"
author = "FA"
date = "2026-12-01"
reason = "FICTITIOUS test fixture value."
"""


def _load(directory: Path) -> Profile:
    return load_profile(directory, public_materials_dir=REPO_ROOT / "data" / "materials")


@pytest.fixture(scope="module")
def foundry_a() -> Profile:
    return _load(FIXTURES / "fictitious_foundry_a")


@pytest.fixture(scope="module")
def foundry_b() -> Profile:
    return _load(FIXTURES / "fictitious_foundry_b")


@dataclass
class _Shown:
    app: QApplication
    window: QMainWindow
    panel: GatingInputPanel
    switcher: LanguageSwitcher

    def settle(self) -> None:
        for _ in range(10):
            self.app.processEvents()

    def set_language(self, language: str) -> None:
        self.switcher.set_language(language)
        self.panel.retranslate_ui()
        self.settle()


@pytest.fixture
def shown(qapp: QApplication) -> Iterator[_Shown]:
    window = QMainWindow()
    window.setCentralWidget(QWidget())
    panel = GatingInputPanel(window)
    window.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, panel)
    switcher = LanguageSwitcher(qapp)
    panel.decimal_point = lambda: language_decimal_point(switcher.language)
    result = _Shown(qapp, window, panel, switcher)
    window.resize(700, 500)
    window.show()
    result.settle()
    yield result
    result.set_language("en")
    window.close()
    window.deleteLater()
    result.settle()


@pytest.fixture
def panel(shown: _Shown, foundry_a: Profile) -> GatingInputPanel:
    """The panel with foundry A and its alloy."""
    shown.panel.set_profile(foundry_a, "fictitious_steel_a", _VOLUME_M3)
    return shown.panel


def _boxes(panel: GatingInputPanel) -> tuple[OfferBox, ...]:
    return (
        panel.loss_offer,
        panel.pour_time_offer,
        panel.ratio_offer,
        panel.velocity_offer,
        panel.filter_offer,
    )


def _choose(box: OfferBox, entry: str) -> None:
    (candidate,) = (c for c in box.offer.candidates if entry in c.id)
    box.choose(candidate.id)


def _pick(box: OfferBox, entry: str) -> None:
    _choose(box, entry)
    box.button.click()


def _retype(panel: GatingInputPanel, edit: QWidget, text: str) -> None:
    edit.setFocus()
    QTest.keyClick(edit, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
    QTest.keyClicks(edit, text)


# -- without a profile -----------------------------------------------------------------


def test_without_a_profile_the_panel_says_so_and_offers_nothing(shown: _Shown) -> None:
    assert shown.panel.profile_label.full_text().startswith("No foundry profile is loaded")
    assert all(box.isHidden() for box in _boxes(shown.panel))


def test_a_removed_profile_leaves_the_fields_alone(panel: GatingInputPanel) -> None:
    _pick(panel.loss_offer, "steel")
    panel.set_profile(None, "fictitious_steel_a", _VOLUME_M3)
    assert all(box.isHidden() for box in _boxes(panel))
    assert panel.loss.number.value == 0.111
    assert panel.loss.source.keys == (A_KEY + "a_loss_coefficient_steel",)


# -- offering --------------------------------------------------------------------------


def test_nothing_is_filled_in_before_the_button_is_pressed(panel: GatingInputPanel) -> None:
    assert not panel.is_modified
    assert not any(box.isHidden() for box in _boxes(panel))
    assert all(box.chosen is None and not box.button.isEnabled() for box in _boxes(panel))
    _choose(panel.loss_offer, "steel")
    assert panel.loss.number.is_blank
    assert not panel.is_modified
    assert "Chosen, not in the fields: 0.111" in panel.loss_offer.text()


def test_the_panel_says_when_nothing_fits(panel: GatingInputPanel) -> None:
    assert "no value here that fits" in panel.velocity_offer.text()
    assert panel.velocity_offer.list.isHidden()
    assert not panel.velocity_offer.text_label.isHidden()


def test_an_unknown_alloy_is_said_once(shown: _Shown, foundry_a: Profile) -> None:
    shown.panel.set_profile(foundry_a, "another_alloy", None)
    assert "'another_alloy' is not an alloy" in shown.panel.profile_label.full_text()
    assert all(box.isHidden() for box in _boxes(shown.panel))


def test_the_masses_follow_the_fields(panel: GatingInputPanel) -> None:
    text = panel.profile_label.full_text
    assert "Casting mass: not known yet\nGross poured mass: not known yet" in text()
    panel.density_solid.number.edit.setText("7000")
    assert "Casting mass: 14 kg\nGross poured mass: not known yet" in text()
    panel.gating_mass.edit.setText("5")
    panel.risers.add_button.click()
    assert "Gross poured mass: not known yet" in text()
    panel.risers.rows[0].volume.edit.setText("1000")
    assert "Casting mass: 14 kg\nGross poured mass: 26 kg" in text()
    panel.gating_mass.edit.setText("-5")
    assert "Gross poured mass: not known yet" in text()


def test_a_choice_stays_while_it_is_offered(panel: GatingInputPanel) -> None:
    panel.filters_check.setChecked(True)
    _choose(panel.ratio_offer, "steel_unpressurized_filtered")
    panel.mold_class.set_choice("sand")
    chosen = panel.ratio_offer.chosen
    assert chosen is not None
    assert "steel_unpressurized_filtered" in chosen.id
    panel.filters_check.setChecked(False)
    assert panel.ratio_offer.chosen is None


def test_the_mouse_wheel_does_not_change_the_choice(panel: GatingInputPanel) -> None:
    box = panel.loss_offer.list
    event = QWheelEvent(
        QPointF(5, 5),
        box.mapToGlobal(QPointF(5, 5)),
        QPoint(0, 0),
        QPoint(0, -120),
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.NoScrollPhase,
        False,
    )
    QApplication.sendEvent(box, event)
    assert box.currentIndex() == 0


# -- picking ---------------------------------------------------------------------------


def test_every_value_of_foundry_a_fills_its_fields(panel: GatingInputPanel) -> None:
    _pick(panel.loss_offer, "steel")
    assert panel.loss.number.value == 0.111
    assert panel.loss.source.keys == (A_KEY + "a_loss_coefficient_steel",)
    assert (panel.loss_min.value, panel.loss_max.value) == (0.1, 0.2)
    assert panel.head_method.choice is None

    _pick(panel.pour_time_offer, "a_pour_time_coefficient_steel")
    assert panel.pour_time_method.choice == "sqrt_mass"
    assert panel.coefficient.number.value == 1.111
    assert panel.coefficient.source.keys == (A_KEY + "a_pour_time_coefficient_steel",)
    assert panel.coefficient_basis.choice == "gross_poured"

    panel.mold_class.set_choice("sand")
    _pick(panel.ratio_offer, "a_steel_pressurized")
    assert [entry.value for entry in panel.ratio] == [1.33, 1.22, 1.0]
    assert panel.ratio_source.keys == (A_KEY + "a_steel_pressurized",)
    assert panel.system_type.choice == "pressurized"

    _pick(panel.filter_offer, "a_filter_1")
    assert panel.filters_check.isChecked()
    assert panel.filter_count.is_blank
    keys = (A_KEY + "a_filter_1", "Fixture2026a")
    assert (panel.filter_capacity.number.value, panel.filter_ratio.number.value) == (1111.0, 3.33)
    assert panel.filter_capacity.source.keys == panel.filter_ratio.source.keys == keys

    for box in (panel.loss_offer, panel.pour_time_offer, panel.ratio_offer, panel.filter_offer):
        assert box.text().startswith("In the fields: "), box.text()


def test_the_chart_fills_its_rows_and_keeps_the_other_methods(panel: GatingInputPanel) -> None:
    panel.pour_time_method.set_choice("manual")
    panel.manual_time.edit.setText("12")
    _pick(panel.pour_time_offer, "chart")
    assert panel.pour_time_method.choice == "chart"
    points = [(row.mass.value, row.pour_time.value) for row in panel.chart_points.rows]
    assert points == [(10.0, 11.0), (100.0, 22.0), (1000.0, 33.0)]
    assert panel.chart_basis.choice == "casting"
    assert panel.chart_source.keys == (A_KEY + "a_mass_time_chart_steel",)
    assert panel.pour_time_offer.text().startswith("In the fields: chart, 3 points")
    assert panel.chart_points.rows[2].heading.text() == "Point 3"
    assert panel.manual_time.value == 12.0


def test_foundry_b_fills_its_values_with_the_draft_warning(
    shown: _Shown, foundry_b: Profile
) -> None:
    panel = shown.panel
    panel.set_profile(foundry_b, "fictitious_steel_b", _VOLUME_M3)
    _pick(panel.loss_offer, "b_loss_coefficient_steel")
    assert panel.loss.number.value == 0.333
    assert panel.loss.source.keys == (B_KEY + "b_loss_coefficient_steel",)
    _pick(panel.ratio_offer, "b_naturally_pressurized")
    assert panel.system_type.choice == "naturally_pressurized"
    for box in (panel.loss_offer, panel.ratio_offer):
        assert "is a draft: its values are not reviewed and released" in box.text()


def test_a_velocity_limit_is_picked_as_not_verified(shown: _Shown, tmp_path: Path) -> None:
    (tmp_path / "process").mkdir()
    (tmp_path / "profile.toml").write_text(
        'id = "fictitious_c"\nname = "FICTITIOUS C"\nschema_version = 1\nrevision = 1\n'
        'status = "draft"\ndate = "2026-12-01"\nauthors = ["FA"]\n',
        encoding="utf-8",
    )
    (tmp_path / "process" / "speed.toml").write_text(_SPEED, encoding="utf-8")
    panel = shown.panel
    panel.set_profile(_load(tmp_path), None, None)
    _choose(panel.velocity_offer, "made_up_speed")
    assert "made_up_speed: FICTITIOUS speed." in panel.velocity_offer.text()
    assert "does not say which of its velocities is the limit" in panel.velocity_offer.text()
    panel.velocity_offer.button.click()
    assert panel.velocity_limit.number.value == 0.5
    assert panel.velocity_limit.source.keys == ("profile:fictitious_c@r1#made_up_speed",)
    assert panel.verified.choice == "not_verified"
    # Verifying the limit is up to the engineer and leaves the number that of the profile.
    panel.verified.set_choice("verified")
    assert panel.velocity_limit.source.keys == ("profile:fictitious_c@r1#made_up_speed",)


def test_all_warnings_of_a_picked_value_stand_next_to_it(panel: GatingInputPanel) -> None:
    _pick(panel.pour_time_offer, "chart")
    (warnings,) = (c.warnings for c in panel.pour_time_offer.offer.candidates if "chart" in c.id)
    assert len(warnings) > 1
    # Another choice in the list does not hide them.
    _choose(panel.pour_time_offer, "a_pour_time_coefficient_steel")
    for warning in warnings:
        assert warning.message in panel.pour_time_offer.text()


def test_the_warnings_follow_the_mass(panel: GatingInputPanel) -> None:
    _pick(panel.pour_time_offer, "chart")
    assert "is a table over mass_kg, which was not given" in panel.pour_time_offer.text()
    panel.density_solid.number.edit.setText("7000")  # 14 kg
    assert "which was not given" not in panel.pour_time_offer.text().split("•")[1]
    panel.density_solid.number.edit.setText("700")  # 1.4 kg, below the chart
    assert "outside" in panel.pour_time_offer.text()
    assert panel.pour_time_offer.text().startswith("In the fields: ")


def test_a_pick_tells_the_window_once(panel: GatingInputPanel) -> None:
    told: list[bool] = []
    panel.inputs_changed.connect(lambda: told.append(True))
    _pick(panel.pour_time_offer, "chart")
    assert told == [True]


def test_the_button_keeps_the_focus_after_the_click(shown: _Shown, panel: GatingInputPanel) -> None:
    _choose(panel.loss_offer, "steel")
    panel.loss_offer.button.setFocus()
    QTest.keyClick(panel.loss_offer.button, Qt.Key.Key_Space)
    shown.settle()
    assert panel.loss.number.value == 0.111
    assert shown.window.focusWidget() is panel.loss_offer.button


# -- changing a picked value -----------------------------------------------------------


def test_a_typed_value_stays_until_the_button_is_pressed(panel: GatingInputPanel) -> None:
    _retype(panel, panel.loss.number.edit, "0.5")
    _retype(panel, panel.loss.source.edit, "FakeMu2000")
    panel.density_solid.number.edit.setText("7000")
    _choose(panel.loss_offer, "steel")
    assert (panel.loss.number.value, panel.loss.source.keys) == (0.5, ("FakeMu2000",))
    panel.loss_offer.button.click()
    assert panel.loss.number.value == 0.111
    assert panel.loss.source.keys == (A_KEY + "a_loss_coefficient_steel",)


def test_a_changed_number_loses_the_key_of_the_profile(panel: GatingInputPanel) -> None:
    _pick(panel.loss_offer, "steel")
    panel.loss.source.edit.setText(f"FakeMu2000, {A_KEY}a_loss_coefficient_steel")
    _retype(panel, panel.loss.number.edit, "0.12")
    assert panel.loss.number.value == 0.12
    assert panel.loss.source.keys == ("FakeMu2000",)
    assert "changed by hand" in panel.loss_offer.text()
    assert "In the fields" not in panel.loss_offer.text()
    panel.loss_offer.button.click()
    assert "changed by hand" not in panel.loss_offer.text()


def test_each_number_of_a_picked_value_guards_its_key(panel: GatingInputPanel) -> None:
    panel.mold_class.set_choice("sand")

    _pick(panel.loss_offer, "steel")
    panel.loss_max.edit.setText("0.9")
    assert panel.loss.source.is_blank

    _pick(panel.pour_time_offer, "a_pour_time_coefficient")
    panel.coefficient_basis.set_choice("casting")
    assert panel.coefficient.source.is_blank

    _pick(panel.pour_time_offer, "chart")
    assert panel.chart_source.keys == (A_KEY + "a_mass_time_chart_steel",)
    panel.chart_points.rows[0].remove_button.click()
    assert panel.chart_source.is_blank

    _pick(panel.ratio_offer, "a_steel_pressurized")
    panel.ratio[1].edit.setText("1.5")
    assert panel.ratio_source.is_blank

    _pick(panel.filter_offer, "a_filter_1")
    panel.filter_ratio.number.edit.setText("5")
    assert panel.filter_ratio.source.is_blank
    assert panel.filter_capacity.source.keys  # its number is still that of the profile


def test_a_key_that_the_user_adds_leaves_the_warnings(shown: _Shown, foundry_b: Profile) -> None:
    panel = shown.panel
    panel.set_profile(foundry_b, "fictitious_steel_b", _VOLUME_M3)
    _pick(panel.loss_offer, "b_loss_coefficient_steel")
    panel.loss_offer.choose(None)
    panel.loss.source.edit.setText(f"{B_KEY}b_loss_coefficient_steel, FakeMu2000")
    assert panel.loss_offer.text().startswith("In the fields: 0.333")
    assert "is a draft" in panel.loss_offer.text()
    _retype(panel, panel.loss.number.edit, "0.34")
    assert panel.loss.source.keys == ("FakeMu2000",)


def test_a_filter_can_stay_in_part(panel: GatingInputPanel) -> None:
    _pick(panel.filter_offer, "a_filter_1")
    panel.filter_ratio.number.edit.setText("5")
    text = panel.filter_offer.text()
    assert "Only one number of it is in the fields: 1111 kg/m², 3.33 : 1" in text
    assert "does not offer this value" not in text


def test_another_system_type_is_not_that_of_the_preset(panel: GatingInputPanel) -> None:
    panel.mold_class.set_choice("sand")
    _pick(panel.ratio_offer, "a_steel_pressurized")
    panel.system_type.set_choice("unpressurized")
    assert panel.ratio_source.is_blank
    assert "In the fields" not in panel.ratio_offer.text()


def test_what_the_profile_does_not_state_can_be_added(panel: GatingInputPanel) -> None:
    _pick(panel.loss_offer, "steel")
    panel.head_method.set_choice("fill_profile")
    assert panel.loss.source.keys == (A_KEY + "a_loss_coefficient_steel",)


def test_a_key_that_the_user_types_before_its_number_stays(panel: GatingInputPanel) -> None:
    _retype(panel, panel.loss.source.edit, f"{A_KEY}a_loss_coefficient_steel")
    _retype(panel, panel.loss.number.edit, "0.111")
    assert panel.loss.source.keys == (A_KEY + "a_loss_coefficient_steel",)
    # Once the panel recognizes the value, the key is guarded like that of a picked one.
    panel.loss_min.edit.setText("0.1")
    panel.loss_max.edit.setText("0.2")
    assert panel.loss_offer.text().startswith("In the fields: 0.111")
    _retype(panel, panel.loss.number.edit, "0.12")
    assert panel.loss.source.is_blank


def _fill_and_save(panel: GatingInputPanel, path: Path) -> None:
    _pick(panel.loss_offer, "steel")
    panel.mold_class.set_choice("sand")
    _pick(panel.ratio_offer, "a_steel_pressurized")
    _pick(panel.filter_offer, "a_filter_1")
    panel.filter_count.edit.setText("1")
    for entry, text in (
        (panel.metal_level, "200"),
        (panel.density_liquid.number, "7000"),
        (panel.density_solid.number, "7000"),
        (panel.gravity.number, "10"),
        (panel.gating_mass, "5"),
        (panel.manual_time, "12"),
        (panel.velocity_limit.number, "0.5"),
        *((entry, "0") for entry in panel.ingates.rows[0].point),
    ):
        entry.edit.setText(text)
    panel.pour_time_method.set_choice("manual")
    panel.verified.set_choice("not_verified")
    assert panel.save_file(path)


def test_a_loaded_value_is_recognized_and_guarded_too(
    panel: GatingInputPanel, tmp_path: Path
) -> None:
    path = tmp_path / "inputs.toml"
    _fill_and_save(panel, path)
    panel.clear()
    assert panel.loss_offer.chosen is None
    assert panel.load_file(path)
    assert not panel.is_modified
    assert panel.loss_offer.text().startswith("In the fields: 0.111")
    assert "states no effective_head_method" in panel.loss_offer.text()
    _retype(panel, panel.loss.number.edit, "0.12")
    assert panel.loss.source.keys == ()
    # The vendor document came with the number too.
    _retype(panel, panel.filter_capacity.number.edit, "2222")
    assert panel.filter_capacity.source.is_blank
    assert panel.ratio_source.keys == (A_KEY + "a_steel_pressurized",)


def test_a_key_of_a_profile_that_does_not_offer_the_value_is_pointed_out(
    panel: GatingInputPanel, foundry_b: Profile
) -> None:
    _pick(panel.loss_offer, "steel")
    panel.set_profile(foundry_b, "fictitious_steel_b", _VOLUME_M3)
    assert "names a foundry profile, but the loaded profile does not" in panel.loss_offer.text()
    assert panel.loss.number.value == 0.111


# -- language and layout ---------------------------------------------------------------


@pytest.mark.parametrize("name", ["a", "b"])
def test_the_values_are_offered_and_picked_in_polish(
    shown: _Shown, foundry_a: Profile, foundry_b: Profile, name: str
) -> None:
    panel = shown.panel
    profile = {"a": foundry_a, "b": foundry_b}[name]
    shown.set_language("pl")
    assert panel.profile_label.full_text().startswith("Nie wczytano profilu odlewni")
    panel.set_profile(profile, f"fictitious_steel_{name}", _VOLUME_M3)
    box = panel.loss_offer
    _pick(box, "loss_coefficient_steel")
    shown_value = {"a": "0,111", "b": "0,333"}[name]
    assert panel.loss.number.edit.text() == shown_value
    assert box.button.text() == "Użyj tej wartości"
    assert box.list.accessibleName() == "Współczynnik wydatku: Z profilu odlewni"
    assert box.text().startswith(f"W polach: {shown_value} ({name}_loss_coefficient_steel)")
    assert "Ostrzeżenia profilu:" in box.text()
    assert "Profil odlewni nie ma tu wartości" in panel.velocity_offer.text()

    keys = panel.loss.source.keys
    shown.set_language("en")
    assert panel.loss.number.edit.text() == shown_value.replace(",", ".")
    assert panel.loss.source.keys == keys
    assert box.text().startswith("In the fields: ")


@pytest.mark.parametrize("language", ["en", "pl"])
def test_the_offers_do_not_widen_the_panel(
    shown: _Shown, foundry_a: Profile, language: str
) -> None:
    panel = shown.panel
    shown.set_language(language)
    panel.set_profile(foundry_a, "fictitious_steel_a", _VOLUME_M3)
    _pick(panel.pour_time_offer, "chart")
    _pick(panel.filter_offer, "a_filter_1")
    panel.pour_time_method.set_choice(None)
    shown.settle()
    for box in _boxes(panel):
        assert box.minimumSizeHint().width() < _PANEL_MIN_WIDTH_PX
