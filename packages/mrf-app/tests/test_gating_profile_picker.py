"""The values of the foundry profile in the gating input panel (needs Qt).

The profiles in ``tests/fixtures/profiles`` and every value here are FICTITIOUS: no such foundry
exists and every number is made up.
"""

import shutil
from collections.abc import Callable, Iterator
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
def shown(
    qapp: QApplication, dispose_window: Callable[[QApplication, QWidget], None]
) -> Iterator[_Shown]:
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
    # The window is really deleted, and before the language changes: every window that is left
    # alive is translated and laid out again at each change of the language in a later test.
    try:
        dispose_window(qapp, window)
    finally:
        # Not result.set_language(), which also translates the panel that is deleted now.
        switcher.set_language("en")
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


@pytest.mark.parametrize("name", ["loss_offer", "mold_type_box"])
def test_the_mouse_wheel_does_not_change_the_choice(panel: GatingInputPanel, name: str) -> None:
    box = getattr(panel, name).list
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


# -- what is not offered ---------------------------------------------------------------


def _written(directory: Path, text: str) -> Profile:
    (directory / "process").mkdir()
    (directory / "profile.toml").write_text(
        'id = "fictitious_c"\nname = "FICTITIOUS C"\nschema_version = 1\nrevision = 1\n'
        'status = "draft"\ndate = "2026-12-01"\nauthors = ["FA"]\n',
        encoding="utf-8",
    )
    (directory / "process" / "all.toml").write_text(text, encoding="utf-8")
    return _load(directory)


def _parameter(parameter_id: str, unit: str, extra: str, value: float = 0.5) -> str:
    return (
        f'[[parameters]]\nid = "{parameter_id}"\nvalue = {value}\nunit = "{unit}"\n'
        f'valid_range = {{ min = 0.0, max = 9.0, unit = "{unit}" }}\n{extra}\n'
        'description = "FICTITIOUS."\nconfidence = "medium"\norigin = "foundry_practice"\n'
        'author = "FA"\ndate = "2026-12-01"\nreason = "FICTITIOUS test fixture value."\n'
    )


def _ranged(low: float, high: str, basis: str = "") -> str:
    stated = f'mass_basis = "{basis}"\n' if basis else ""
    return f"{stated}applies_to = {{ mass_range_kg = {{ min = {low}, max = {high} }} }}"


_GROSS_MISSING = {
    "en": (
        "Not offered:\n"
        "• light: holds for a gross poured mass from 0 kg to less than 50.5 kg, and the gross "
        "poured mass is not known yet.\n"
        "• heavy: holds for a gross poured mass of 50.5 kg or more, and the gross poured mass is "
        "not known yet.\n\n"
        "The casting mass needs a casting model with a reliable volume and the density of the "
        "solid metal.\n\n"
        "The gross poured mass needs the casting mass, the mass of the gating system and the "
        "volume of every riser."
    ),
    "pl": (
        "Nie zaproponowano:\n"
        "• light: obowiązuje dla masy zalewanej brutto od 0 kg do mniej niż 50,5 kg, a masa "
        "zalewana brutto nie jest jeszcze znana.\n"
        "• heavy: obowiązuje dla masy zalewanej brutto od 50,5 kg wzwyż, a masa zalewana brutto "
        "nie jest jeszcze znana.\n\n"
        "Do masy odlewu potrzebne są model odlewu z wiarygodną objętością i gęstość metalu w "
        "stanie stałym.\n\n"
        "Do masy zalewanej brutto potrzebne są masa odlewu, masa układu wlewowego i objętość "
        "każdego nadlewu."
    ),
}


@pytest.mark.parametrize("language", ["en", "pl"])
def test_a_missing_gross_mass_is_said_with_the_range(
    shown: _Shown, tmp_path: Path, language: str
) -> None:
    text = "".join(
        _parameter("loss_coefficient", "1", f'entry_id = "{name}"\n{_ranged(*ends, basis)}')
        # A loss coefficient that does not state its mass is for the gross poured mass.
        for name, ends, basis in (
            ("light", (0.0, "50.5"), "gross_poured"),
            ("heavy", (50.5, "inf"), ""),
        )
    )
    panel = shown.panel
    shown.set_language(language)
    panel.set_profile(_written(tmp_path, text), None, _VOLUME_M3)
    assert panel.loss_offer.text().endswith(_GROSS_MISSING[language])
    panel.density_solid.number.edit.setText("7000")  # gives only the casting mass
    assert panel.loss_offer.text().endswith(_GROSS_MISSING[language])
    panel.gating_mass.edit.setText("5")
    assert [c.id.rpartition("#")[2] for c in panel.loss_offer.offer.candidates] == ["light"]
    assert panel.loss_offer.offer.left_out == ()


_SPEEDS_MISSING = {
    "en": (
        "Not offered:\n"
        "• for_casting: holds for a casting mass from 0 kg to less than 50 kg, and the casting "
        "mass is not known yet.\n"
        "• for_any: holds for a mass from 0 kg to less than 50 kg. The profile does not say "
        "whether this is the casting mass or the gross poured mass, and not both are known yet.\n\n"
        "The casting mass needs a casting model with a reliable volume and the density of the "
        "solid metal.\n\n"
        "The gross poured mass needs the casting mass, the mass of the gating system and the "
        "volume of every riser."
    ),
    "pl": (
        "Nie zaproponowano:\n"
        "• for_casting: obowiązuje dla masy odlewu od 0 kg do mniej niż 50 kg, a masa odlewu nie "
        "jest jeszcze znana.\n"
        "• for_any: obowiązuje dla masy od 0 kg do mniej niż 50 kg. Profil nie mówi, czy to masa "
        "odlewu, czy masa zalewana brutto, a co najmniej jedna z nich nie jest jeszcze znana.\n\n"
        "Do masy odlewu potrzebne są model odlewu z wiarygodną objętością i gęstość metalu w "
        "stanie stałym.\n\n"
        "Do masy zalewanej brutto potrzebne są masa odlewu, masa układu wlewowego i objętość "
        "każdego nadlewu."
    ),
}


@pytest.mark.parametrize("language", ["en", "pl"])
def test_the_text_says_which_mass_is_missing(shown: _Shown, tmp_path: Path, language: str) -> None:
    text = _parameter("for_casting", "m/s", _ranged(0.0, "50.0", "casting"))
    text += _parameter("for_any", "m/s", _ranged(0.0, "50.0"))
    shown.set_language(language)
    shown.panel.set_profile(_written(tmp_path, text), None, _VOLUME_M3)
    assert shown.panel.velocity_offer.text().endswith(_SPEEDS_MISSING[language])


@pytest.mark.parametrize(
    ("language", "not_an_input", "not_resolved"),
    [
        (
            "en",
            "• zero: the calculation cannot take it. Technical details, in English: ",
            "• loss_coefficient: the profile does not give it in a way that can be used here. "
            "Technical details, in English: ",
        ),
        (
            "pl",
            "• zero: obliczenie nie może tego przyjąć. Szczegóły techniczne, po angielsku: ",
            "• loss_coefficient: profil nie podaje tego w sposób, który można tu wykorzystać. "
            "Szczegóły techniczne, po angielsku: ",
        ),
    ],
)
def test_the_other_reasons_are_translated_with_details_in_english(
    shown: _Shown, tmp_path: Path, language: str, not_an_input: str, not_resolved: str
) -> None:
    text = _parameter("zero", "m/s", "", 0.0) + "".join(
        _parameter("loss_coefficient", "1", f'entry_id = "{name}"\napplies_to = {{ {key} }}')
        for name, key in (("first", 'mold = "sand"'), ("second", 'filter = "none"'))
    )
    panel = shown.panel
    shown.set_language(language)
    panel.set_profile(_written(tmp_path, text), None, _VOLUME_M3)
    panel.mold_class.set_choice("sand")
    assert not_an_input + "velocity limit 0.0 m/s is not positive" in panel.velocity_offer.text()
    assert not_resolved + "entries first, second of" in panel.loss_offer.text()


@pytest.mark.parametrize(
    ("language", "start"),
    [
        ("en", "It offers no value, because it cannot be asked with the alloy of the project"),
        ("pl", "Nie proponuje żadnej wartości, bo nie można w nim szukać dla stopu z projektu"),
    ],
)
@pytest.mark.parametrize("alloy_id", ["another_alloy", "Not an id!"])
def test_a_profile_that_cannot_be_asked_is_said_in_the_ui_language(
    shown: _Shown, foundry_a: Profile, language: str, start: str, alloy_id: str
) -> None:
    shown.set_language(language)
    shown.panel.set_profile(foundry_a, alloy_id, None)
    reason = shown.panel.profile_label.full_text().split("\n")[1]
    assert reason.startswith(start)
    assert f"alloy '{alloy_id}' is not a" in reason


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


def test_a_changed_velocity_limit_loses_the_key_of_the_profile(
    shown: _Shown, tmp_path: Path
) -> None:
    panel = shown.panel
    panel.set_profile(_written(tmp_path, _SPEED), None, None)
    _pick(panel.velocity_offer, "made_up_speed")
    key = "profile:fictitious_c@r1#made_up_speed"
    assert panel.velocity_limit.source.keys == (key,)
    panel.velocity_limit.source.edit.setText(f"FakeMu2000, {key}")
    _retype(panel, panel.velocity_limit.number.edit, "0.6")
    assert panel.velocity_limit.number.value == 0.6
    assert panel.velocity_limit.source.keys == ("FakeMu2000",)
    assert "changed by hand" in panel.velocity_offer.text()

    # Typed back in, the value is recognized as that of the profile and its key is guarded again.
    _retype(panel, panel.velocity_limit.source.edit, f"FakeMu2000, {key}")
    _retype(panel, panel.velocity_limit.number.edit, "0.5")
    assert key in panel.velocity_limit.source.keys
    _retype(panel, panel.velocity_limit.number.edit, "0.6")
    assert panel.velocity_limit.source.keys == ("FakeMu2000",)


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


def test_the_numbers_of_a_value_without_its_key_are_not_that_value(
    panel: GatingInputPanel,
) -> None:
    for entry, text in ((panel.loss.number, "0.111"), (panel.loss_min, "0.1")):
        _retype(panel, entry.edit, text)
    _retype(panel, panel.loss.source.edit, "FakeMu2000")
    _retype(panel, panel.loss_max.edit, "0.2")
    assert "In the fields" not in panel.loss_offer.text()
    # With the key they are.
    _retype(panel, panel.loss.source.edit, f"FakeMu2000, {A_KEY}a_loss_coefficient_steel")
    assert panel.loss_offer.text().startswith("In the fields: 0.111")


def test_a_value_with_only_some_of_its_keys_is_not_that_value(panel: GatingInputPanel) -> None:
    _pick(panel.filter_offer, "a_filter_1")
    assert panel.filter_offer.text().startswith("In the fields: ")
    source = panel.filter_capacity.source
    profile_key, *others = source.keys
    assert profile_key.startswith(A_KEY)
    assert others
    _retype(panel, source.edit, ", ".join(others))
    assert panel.filter_offer.text().startswith("Only one number of it is in the fields: ")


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


# -- the mold type ---------------------------------------------------------------------

_CALIBRATED = "a_loss_coefficient_steel_green_sand_filtered"


@pytest.fixture
def calibrated_fits(panel: GatingInputPanel) -> GatingInputPanel:
    """The panel with everything the calibrated value of foundry A holds for but its mold type."""
    panel.mold_class.set_choice("sand")
    panel.system_type.set_choice("unpressurized")
    panel.filters_check.setChecked(True)
    return panel


def _listed(panel: GatingInputPanel) -> list[str]:
    box = panel.mold_type_box.list
    return [box.itemText(index) for index in range(box.count())]


def _offered(box: OfferBox) -> list[str]:
    return [candidate.id.rpartition("#")[2] for candidate in box.offer.candidates]


def test_no_mold_type_is_chosen_in_advance(calibrated_fits: GatingInputPanel) -> None:
    panel = calibrated_fits
    assert not panel.mold_type_box.isHidden()
    assert _listed(panel) == ["(not chosen)", "a_green_sand"]
    assert panel.mold_type_box.chosen is None
    assert _offered(panel.loss_offer) == ["a_loss_coefficient_steel"]
    named = f"one of its mold types that is not chosen: {_CALIBRATED}"
    assert named in panel.loss_offer.text()


def test_the_values_for_the_chosen_mold_type_are_offered_and_picked(
    calibrated_fits: GatingInputPanel,
) -> None:
    panel = calibrated_fits
    panel.mold_type_box.choose("a_green_sand")
    assert "FICTITIOUS green sand mold type." in panel.mold_type_box.text()
    assert _offered(panel.loss_offer) == [_CALIBRATED]
    assert "not chosen: " not in panel.loss_offer.text()
    _pick(panel.loss_offer, _CALIBRATED)
    assert panel.loss.number.value == 0.122
    assert panel.loss.source.keys == (A_KEY + _CALIBRATED,)
    (candidate,) = panel.loss_offer.offer.candidates
    assert candidate.warnings
    for warning in candidate.warnings:
        assert warning.message in panel.loss_offer.text()
    # Without the mold type the value stays, and the panel says that it is not offered.
    panel.mold_type_box.choose(None)
    assert panel.loss.number.value == 0.122
    assert "names a foundry profile, but the loaded profile" in panel.loss_offer.text()
    assert "was cleared" not in panel.mold_type_box.text()


def test_the_mold_type_is_no_input(panel: GatingInputPanel) -> None:
    told: list[bool] = []
    panel.inputs_changed.connect(lambda: told.append(True))
    panel.mold_type_box.choose("a_green_sand")
    assert panel.mold_type_box.chosen == "a_green_sand"
    assert panel.mold_class.choice is None
    assert not panel.is_modified
    assert told == []


def test_the_mold_type_is_not_in_the_file(panel: GatingInputPanel, tmp_path: Path) -> None:
    _fill_and_save(panel, tmp_path / "without.toml")
    panel.mold_type_box.choose("a_green_sand")
    assert not panel.is_modified
    assert panel.save_file(tmp_path / "with.toml")
    saved = [(tmp_path / f"{name}.toml").read_bytes() for name in ("without", "with")]
    assert saved[0] == saved[1]


def test_another_kind_of_mold_clears_the_mold_type_and_says_so(
    calibrated_fits: GatingInputPanel,
) -> None:
    panel, box = calibrated_fits, calibrated_fits.mold_type_box
    box.choose("a_green_sand")
    panel.mold_class.set_choice(None)  # does not contradict it
    assert box.chosen == "a_green_sand"
    panel.mold_class.set_choice("permanent")
    assert box.chosen is None
    assert box.list.isHidden()
    assert not box.isHidden()
    assert box.text_label.full_text().startswith("The choice of the mold type a_green_sand was")
    # The values are looked up without it, not refused for the contradiction.
    assert not any(offer.isHidden() for offer in _boxes(panel))
    # It does not come back by itself, and the text stays until another choice is made.
    panel.mold_class.set_choice("sand")
    assert box.chosen is None
    assert not box.list.isHidden()
    assert "was cleared" in box.text_label.full_text()
    box.choose("a_green_sand")
    assert "was cleared" not in box.text_label.full_text()


def test_the_list_is_hidden_without_a_mold_type_that_fits(
    shown: _Shown, foundry_a: Profile
) -> None:
    panel = shown.panel
    assert panel.mold_type_box.isHidden()
    panel.mold_class.set_choice("permanent")
    panel.set_profile(foundry_a, "fictitious_steel_a", _VOLUME_M3)
    assert panel.mold_type_box.isHidden()
    assert panel.profile_label.full_text().startswith("Foundry profile: ")


def test_another_profile_clears_the_mold_type(
    panel: GatingInputPanel, foundry_a: Profile, foundry_b: Profile, tmp_path: Path
) -> None:
    box = panel.mold_type_box
    box.choose("a_green_sand")
    # Another alloy or casting, or the same profile read again, changes nothing about it.
    panel.set_profile(foundry_a, None, None)
    panel.set_profile(_load(FIXTURES / "fictitious_foundry_a"), "fictitious_steel_a", _VOLUME_M3)
    assert box.chosen == "a_green_sand"
    panel.set_profile(foundry_b, "fictitious_steel_b", _VOLUME_M3)
    assert box.chosen is None
    assert _listed(panel) == ["(not chosen)", "b_no_bake"]
    assert "a_green_sand was cleared" in box.text()

    # The same id in the profile of another foundry is another mold type.
    other = tmp_path / "other"
    shutil.copytree(FIXTURES / "fictitious_foundry_b", other)
    for file in other.rglob("*.toml"):
        text = file.read_text(encoding="utf-8")
        file.write_text(text.replace("fictitious_foundry_b", "fictitious_d"), encoding="utf-8")
    box.choose("b_no_bake")
    panel.set_profile(_load(other), "fictitious_steel_b", _VOLUME_M3)
    assert _listed(panel) == ["(not chosen)", "b_no_bake"]
    assert box.chosen is None
    assert "b_no_bake was cleared" in box.text()
    # The text is about the last change of the profile only.
    panel.set_profile(foundry_a, "fictitious_steel_a", _VOLUME_M3)
    assert "was cleared" not in box.text()

    box.choose("a_green_sand")
    panel.set_profile(None, None, None)
    assert box.chosen is None
    assert box.isHidden()


def test_a_loaded_file_clears_only_a_mold_type_that_does_not_fit(
    panel: GatingInputPanel, tmp_path: Path
) -> None:
    sand, permanent = tmp_path / "sand.toml", tmp_path / "permanent.toml"
    _fill_and_save(panel, sand)
    panel.mold_class.set_choice("permanent")
    assert panel.save_file(permanent)
    assert panel.load_file(sand)
    panel.mold_type_box.choose("a_green_sand")
    assert panel.load_file(sand)
    assert panel.mold_type_box.chosen == "a_green_sand"
    assert panel.load_file(permanent)
    assert panel.mold_type_box.chosen is None
    assert "was cleared" in panel.mold_type_box.text()
    assert not panel.is_modified


def test_emptying_the_panel_forgets_the_mold_type(panel: GatingInputPanel) -> None:
    panel.mold_type_box.choose("a_green_sand")
    panel.clear()
    assert panel.mold_type_box.chosen is None
    assert "was cleared" not in panel.mold_type_box.text()

    panel.mold_type_box.choose("a_green_sand")
    panel.mold_class.set_choice("permanent")
    assert "was cleared" in panel.mold_type_box.text()
    panel.clear()
    assert "was cleared" not in panel.mold_type_box.text()


def test_a_mold_type_can_replace_a_general_value_in_the_offer(
    calibrated_fits: GatingInputPanel,
) -> None:
    panel = calibrated_fits
    _pick(panel.loss_offer, "a_loss_coefficient_steel")
    panel.mold_type_box.choose("a_green_sand")
    assert panel.loss.number.value == 0.111
    assert "for the present inputs and mold type" in panel.loss_offer.text()


@pytest.mark.parametrize(
    ("language", "name", "none", "part"),
    [
        ("en", "Mold type of the profile", "(not chosen)", "is not saved in the file"),
        ("pl", "Typ formy z profilu", "(nie wybrano)", "nie jest zapisywany w pliku"),
    ],
)
def test_the_mold_types_in_both_languages(
    shown: _Shown, panel: GatingInputPanel, language: str, name: str, none: str, part: str
) -> None:
    box = panel.mold_type_box
    box.choose("a_green_sand")
    shown.set_language(language)
    assert box.chosen == "a_green_sand"
    assert box.label.text() == box.list.accessibleName() == name
    assert _listed(panel)[0] == none
    assert part in box.text_label.full_text()
    assert box.list.accessibleDescription() == box.text_label.full_text()
    assert box.minimumSizeHint().width() < _PANEL_MIN_WIDTH_PX
    panel.mold_class.set_choice("permanent")
    assert "a_green_sand" in box.text_label.full_text()


def test_tab_reaches_the_mold_types_before_the_values(
    shown: _Shown, panel: GatingInputPanel
) -> None:
    shown.window.activateWindow()
    shown.settle()
    panel.profile_label.setFocus()
    reached = []
    for _ in range(3):
        focused = shown.window.focusWidget()
        assert focused is not None
        QTest.keyClick(focused, Qt.Key.Key_Tab)
        shown.settle()
        reached.append(shown.window.focusWidget())
    box = panel.mold_type_box
    assert reached == [box.list, box.text_label, panel.loss_offer.list]


# -- the keyboard focus when an offer goes ----------------------------------------------


_KEYS = (
    Qt.Key.Key_7,
    Qt.Key.Key_M,
    Qt.Key.Key_Space,
    Qt.Key.Key_Up,
    Qt.Key.Key_Down,
    Qt.Key.Key_End,
    Qt.Key.Key_Delete,
    Qt.Key.Key_Return,
)
"""Keys that change a number, a list or a check box, or press a button."""


@pytest.fixture
def all_offered(shown: _Shown, tmp_path: Path) -> GatingInputPanel:
    """The panel with a profile that offers a value for every input, in the active window."""
    directory = tmp_path / "with_speed"
    shutil.copytree(FIXTURES / "fictitious_foundry_a", directory)
    (directory / "process" / "speed.toml").write_text(_SPEED, encoding="utf-8")
    manifest = directory / "profile.toml"
    text = manifest.read_text(encoding="utf-8")
    assert 'status = "released"' in text  # its hash would refuse the added file
    manifest.write_text(text.replace('"released"', '"draft"'), encoding="utf-8")
    panel = shown.panel
    panel.filters_check.setChecked(True)
    panel.set_profile(_load(directory), "fictitious_steel_a", _VOLUME_M3)
    for box in _boxes(panel):
        box.choose(box.offer.candidates[0].id)
        box.button.click()
    # Qt passes the focus on only in the active window, and another one may have become active.
    with pytest.deprecated_call():  # Qt has no other call that does not wait for the desktop
        QApplication.setActiveWindow(shown.window)
    shown.settle()
    return panel


def _focus(shown: _Shown, widget: QWidget) -> None:
    widget.setFocus()
    assert shown.window.focusWidget() is widget


def _assert_keys_change_nothing(shown: _Shown) -> None:
    before = shown.panel._state()
    for key in _KEYS:
        focused = shown.window.focusWidget()
        assert focused is not None
        QTest.keyClick(focused, key)
        shown.settle()
        assert shown.panel._state() == before, key


def _press_tab(shown: _Shown, key: Qt.Key = Qt.Key.Key_Tab) -> QWidget | None:
    focused = shown.window.focusWidget()
    assert focused is not None
    QTest.keyClick(focused, key)
    shown.settle()
    return shown.window.focusWidget()


def _first_field(panel: GatingInputPanel, name: str) -> QWidget:
    """What Tab reaches first below the box ``name`` when no value is offered."""
    return {
        "mold_type_box": panel.loss.number.edit,
        "loss_offer": panel.loss.number.edit,
        "pour_time_offer": panel.pour_time_method.editor,
        "ratio_offer": panel.ratio[0].edit,
        "velocity_offer": panel.velocity_limit.number.edit,
        "filter_offer": panel.filters_check,
    }[name]


@pytest.mark.parametrize(
    ("name", "part"),
    [
        ("mold_type_box", "list"),
        ("mold_type_box", "text_label"),
        *(
            (name, part)
            for name in (
                "loss_offer",
                "pour_time_offer",
                "ratio_offer",
                "velocity_offer",
                "filter_offer",
            )
            for part in ("list", "button", "text_label")
        ),
    ],
)
def test_no_key_changes_an_input_after_the_profile_went(
    shown: _Shown, all_offered: GatingInputPanel, name: str, part: str
) -> None:
    panel = all_offered
    _focus(shown, getattr(getattr(panel, name), part))
    panel.set_profile(None, "fictitious_steel_a", _VOLUME_M3)
    shown.settle()
    _assert_keys_change_nothing(shown)
    # Tab goes on from the same place, not from the start of the panel or of the window.
    assert _press_tab(shown) is _first_field(panel, name)


@pytest.mark.parametrize("part", ["list", "button"])
def test_no_key_changes_an_input_after_only_one_value_went(
    shown: _Shown, all_offered: GatingInputPanel, foundry_a: Profile, part: str
) -> None:
    panel = all_offered
    box = panel.velocity_offer
    _focus(shown, getattr(box, part))
    panel.set_profile(foundry_a, "fictitious_steel_a", _VOLUME_M3)
    shown.settle()
    assert box.list.isHidden()
    assert not box.isHidden()
    _assert_keys_change_nothing(shown)
    assert _press_tab(shown) is box.text_label


def test_no_key_changes_an_input_after_the_mold_types_went(
    shown: _Shown, all_offered: GatingInputPanel
) -> None:
    panel = all_offered
    _focus(shown, panel.mold_type_box.list)
    panel.mold_class.set_choice("permanent")
    shown.settle()
    assert panel.mold_type_box.list.isHidden()
    _assert_keys_change_nothing(shown)
    assert _press_tab(shown) is panel.loss_offer.list


def test_no_key_changes_an_input_after_the_chosen_mold_type_was_cleared(
    shown: _Shown, all_offered: GatingInputPanel
) -> None:
    panel = all_offered
    box = panel.mold_type_box
    box.choose("a_green_sand")
    _focus(shown, box.list)
    panel.mold_class.set_choice("permanent")
    shown.settle()
    assert box.list.isHidden()
    assert not box.isHidden()  # it says that the choice was cleared
    _assert_keys_change_nothing(shown)
    assert _press_tab(shown) is box.text_label


def test_no_key_changes_an_input_after_the_profile_went_behind_another_window(
    shown: _Shown, all_offered: GatingInputPanel
) -> None:
    panel = all_offered
    _focus(shown, panel.loss_offer.list)
    other = QWidget()
    try:
        other.show()
        with pytest.deprecated_call():
            QApplication.setActiveWindow(other)
        assert not shown.window.isActiveWindow()
        panel.set_profile(None, "fictitious_steel_a", _VOLUME_M3)
        with pytest.deprecated_call():
            QApplication.setActiveWindow(shown.window)
        shown.settle()
        _assert_keys_change_nothing(shown)
    finally:
        other.close()
        other.deleteLater()


def test_no_key_changes_an_input_after_the_button_was_disabled(
    shown: _Shown, all_offered: GatingInputPanel
) -> None:
    box = all_offered.loss_offer
    _focus(shown, box.button)
    box.choose(None)
    shown.settle()
    assert not box.button.isEnabled()
    _assert_keys_change_nothing(shown)
    assert _press_tab(shown) is box.list


def test_no_key_changes_an_input_after_the_text_went(
    shown: _Shown, all_offered: GatingInputPanel
) -> None:
    panel = all_offered
    box = panel.filter_offer
    panel.clear()
    panel.filters_check.setChecked(True)
    assert box.text_label.isHidden()  # nothing to say before a value is chosen
    box.choose(box.offer.candidates[0].id)
    _focus(shown, box.text_label)
    box.choose(None)
    shown.settle()
    assert box.text_label.isHidden()
    _assert_keys_change_nothing(shown)
    assert _press_tab(shown) is box.list


@pytest.mark.parametrize("name", ["mold_type_box", "loss_offer", "velocity_offer", "filter_offer"])
def test_tab_goes_on_from_there_after_rows_came_and_went(
    shown: _Shown, all_offered: GatingInputPanel, name: str
) -> None:
    panel = all_offered
    _focus(shown, getattr(panel, name).list)
    panel.set_profile(None, "fictitious_steel_a", _VOLUME_M3)
    at = shown.window.focusWidget()
    assert at is not None
    for rows in (panel.chart_points, panel.ingates, panel.risers):
        rows.add_button.click()
        rows.add_button.click()
        rows.rows[0].remove_button.click()
    _focus(shown, at)
    assert _press_tab(shown) is _first_field(panel, name)
    if name == "velocity_offer":
        for rows in (panel.chart_points, panel.ingates, panel.risers):
            rows.add_button.click()
        _focus(shown, at)
        assert _press_tab(shown, Qt.Key.Key_Backtab) is panel.system_type.editor


def test_tab_goes_back_from_where_the_offer_was(
    shown: _Shown, all_offered: GatingInputPanel
) -> None:
    panel = all_offered
    _focus(shown, panel.pour_time_offer.button)
    panel.set_profile(None, "fictitious_steel_a", _VOLUME_M3)
    shown.settle()
    assert _press_tab(shown, Qt.Key.Key_Backtab) is panel.head_method.editor


@pytest.mark.parametrize("part", ["list", "button", "text_label"])
def test_the_focus_stays_while_a_value_is_offered(
    shown: _Shown, all_offered: GatingInputPanel, foundry_a: Profile, part: str
) -> None:
    panel = all_offered
    for name in ("loss_offer", "pour_time_offer", "filter_offer"):
        widget = getattr(getattr(panel, name), part)
        _focus(shown, widget)
        panel.set_profile(foundry_a, "fictitious_steel_a", _VOLUME_M3)
        shown.settle()
        assert shown.window.focusWidget() is widget
        panel.set_profile(foundry_a, "fictitious_steel_a", 2 * _VOLUME_M3)
        shown.settle()
        assert shown.window.focusWidget() is widget


def test_the_focus_stays_somewhere_else_when_the_profile_goes(
    shown: _Shown, all_offered: GatingInputPanel
) -> None:
    edit = all_offered.loss.number.edit
    _focus(shown, edit)
    all_offered.set_profile(None, "fictitious_steel_a", _VOLUME_M3)
    shown.settle()
    assert shown.window.focusWidget() is edit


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
