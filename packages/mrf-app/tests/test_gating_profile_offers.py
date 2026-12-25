"""What a foundry profile offers for the gating inputs entered so far (no Qt).

The profiles in ``tests/fixtures/profiles`` and every profile written here are FICTITIOUS: no such
foundry exists and every number is made up.
"""

import dataclasses
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from mrfoundry.analysis.gating_inputs import mass_balance
from mrfoundry.app.gating_profile_offers import (
    GatingOffers,
    KnownInputs,
    Offer,
    gating_offers,
    known_masses_kg,
    mold_types,
)
from mrfoundry.app.gating_profile_values import LeftOutReason
from mrfoundry.core.profile import MassRange, Profile, load_profile
from mrfoundry.geometry import SurfaceMesh
from mrfoundry.geometry.t0 import boxes_union_mesh

REPO_ROOT = Path(__file__).resolve().parents[3]
FIXTURES = REPO_ROOT / "tests" / "fixtures" / "profiles"
ORIGIN = """
description = "FICTITIOUS entry."
confidence = "medium"
origin = "foundry_practice"
author = "FA"
date = "2026-12-01"
reason = "FICTITIOUS test fixture value."
"""
_KNOWN = KnownInputs(
    alloy_id="fictitious_steel_a",
    mold="sand",
    system="unpressurized",
    filter="required",
    casting_mass_kg=20.0,
    gross_poured_mass_kg=60.0,
)

_FOR_ANY_ALLOY = dataclasses.replace(_KNOWN, alloy_id=None)
"""For the profiles written here, which have no alloy."""


def _load(directory: Path) -> Profile:
    return load_profile(directory, public_materials_dir=REPO_ROOT / "data" / "materials")


@pytest.fixture(scope="module")
def foundry_a() -> Profile:
    return _load(FIXTURES / "fictitious_foundry_a")


@pytest.fixture(scope="module")
def foundry_b() -> Profile:
    return _load(FIXTURES / "fictitious_foundry_b")


@pytest.fixture
def written(tmp_path: Path) -> Callable[[str], Profile]:
    """A draft profile with the given text as its only process file."""

    def write(text: str) -> Profile:
        (tmp_path / "process").mkdir()
        (tmp_path / "profile.toml").write_text(
            'id = "fictitious_c"\nname = "FICTITIOUS C"\nschema_version = 1\nrevision = 1\n'
            'status = "draft"\ndate = "2026-12-01"\nauthors = ["FA"]\n',
            encoding="utf-8",
        )
        (tmp_path / "process" / "all.toml").write_text(text, encoding="utf-8")
        return _load(tmp_path)

    return write


def _parameter(parameter_id: str, value: float, unit: str, extra: str = "") -> str:
    return (
        f'[[parameters]]\nid = "{parameter_id}"\nvalue = {value}\nunit = "{unit}"\n'
        f'valid_range = {{ min = 0.0, max = 9.0, unit = "{unit}" }}\n{extra}\n{ORIGIN}'
    )


def _for_mass(entry_id: str, low: float, high: float, basis: str) -> str:
    return (
        f'entry_id = "{entry_id}"\nmass_basis = "{basis}"\n'
        f"applies_to = {{ mass_range_kg = {{ min = {low}, max = {high} }} }}"
    )


def _entries(offer: Offer[Any]) -> list[str]:
    return [candidate.id.rpartition("#")[2] for candidate in offer.candidates]


def test_everything_that_foundry_a_has_is_offered(foundry_a: Profile) -> None:
    offers = gating_offers(foundry_a, _KNOWN)
    assert offers.problem == ""
    assert _entries(offers.loss_coefficient) == ["a_loss_coefficient_steel"]
    assert sorted(_entries(offers.pour_time)) == [
        "a_chart_stopper_to_riser/a_mass_time_chart_steel",
        "a_pour_time_coefficient_steel",
    ]
    # Also the preset for another system type than the one entered: it brings its own.
    assert sorted(_entries(offers.gating_ratio)) == [
        "a_steel_pressurized",
        "steel_unpressurized_filtered",
    ]
    assert _entries(offers.filters) == ["a_filter_1"]
    assert offers.velocity_limit == Offer()


def test_a_value_of_the_other_mass_basis_is_not_reported_as_left_out(foundry_a: Profile) -> None:
    # The coefficient is stated for the gross poured mass and the chart for the casting mass.
    assert gating_offers(foundry_a, _KNOWN).pour_time.left_out == ()


def test_a_value_for_a_mold_type_is_named_and_not_offered(foundry_a: Profile) -> None:
    calibrated = ("a_loss_coefficient_steel_green_sand_filtered",)
    assert gating_offers(foundry_a, _KNOWN).loss_coefficient.for_mold_type == calibrated
    for changes in ({"mold": "permanent"}, {"system": "pressurized"}, {"filter": "none"}):
        known = dataclasses.replace(_KNOWN, **changes)  # type: ignore[arg-type]
        assert gating_offers(foundry_a, known).loss_coefficient.for_mold_type == ()


def test_a_value_for_the_chosen_mold_type_is_offered_with_its_warnings(foundry_a: Profile) -> None:
    known = dataclasses.replace(_KNOWN, mold_type="a_green_sand", gross_poured_mass_kg=90.0)
    offer = gating_offers(foundry_a, known).loss_coefficient
    (calibrated,) = offer.candidates
    assert calibrated.id.endswith("#a_loss_coefficient_steel_green_sand_filtered")
    assert calibrated.value.value == 0.122
    # 90 kg is outside the masses that the value was calibrated for, 50 to 80 kg.
    assert any("mass_kg" in w.message and "90" in w.message for w in calibrated.warnings)
    assert offer.for_mold_type == ()


_MOLD_TYPES = "".join(
    f'[[records]]\nkind = "mold"\nid = "{name}"\nmold_class = "{mold}"\n'
    f'material_id = "made_up"\n{ORIGIN}'
    for name, mold in (("sand_1", "sand"), ("sand_2", "sand"), ("die", "permanent"))
)


def _for_mold_type(entry_id: str, mold_type: str) -> str:
    return f'entry_id = "{entry_id}"\napplies_to = {{ mold_type = "{mold_type}" }}'


def test_a_value_for_another_mold_type_stays_out_and_is_named(
    written: Callable[[str], Profile],
) -> None:
    profile = written(
        _MOLD_TYPES
        + "".join(
            _parameter("made_up_speed", value, "m/s", _for_mold_type(f"for_{name}", name))
            for name, value in (("sand_1", 0.1), ("sand_2", 0.2), ("die", 0.3))
        )
    )

    def velocity(**changes: Any) -> tuple[list[str], tuple[str, ...]]:
        offer = gating_offers(
            profile, dataclasses.replace(_FOR_ANY_ALLOY, **changes)
        ).velocity_limit
        return _entries(offer), offer.for_mold_type

    assert velocity() == ([], ("for_sand_1", "for_sand_2"))
    assert velocity(mold_type="sand_1") == (["for_sand_1"], ("for_sand_2",))
    assert velocity(mold_type="sand_2") == (["for_sand_2"], ("for_sand_1",))
    # A mold type can be chosen before the kind of mold; then every other one could be too.
    assert velocity(mold=None, mold_type="sand_1") == (["for_sand_1"], ("for_sand_2", "for_die"))


def test_a_value_that_also_states_the_kind_of_mold_is_named(
    written: Callable[[str], Profile],
) -> None:
    extra = 'applies_to = { mold = "sand", mold_type = "sand_2" }'
    profile = written(_MOLD_TYPES + _parameter("made_up_speed", 0.2, "m/s", extra))
    for mold_type in (None, "sand_1", "die"):
        known = dataclasses.replace(_FOR_ANY_ALLOY, mold=None, mold_type=mold_type)
        assert gating_offers(profile, known).velocity_limit.for_mold_type == ("made_up_speed",)


def test_the_mold_types_are_those_of_the_kind_of_mold(
    written: Callable[[str], Profile], foundry_a: Profile
) -> None:
    assert [record.id for record in mold_types(foundry_a, "sand")] == ["a_green_sand"]
    assert mold_types(foundry_a, "permanent") == ()
    profile = written(_MOLD_TYPES)
    assert [record.id for record in mold_types(profile, "sand")] == ["sand_1", "sand_2"]
    assert [record.id for record in mold_types(profile, "permanent")] == ["die"]
    assert [record.id for record in mold_types(profile, None)] == ["sand_1", "sand_2", "die"]


def test_foundry_b_offers_its_own_values_with_the_draft_warning(foundry_b: Profile) -> None:
    known = dataclasses.replace(_KNOWN, alloy_id="fictitious_steel_b")
    offers = gating_offers(foundry_b, known)
    (loss,) = offers.loss_coefficient.candidates
    assert loss.value.value == 0.333
    assert sorted(_entries(offers.gating_ratio)) == [
        "b_naturally_pressurized",
        "steel_unpressurized_filtered",
    ]
    for candidate in (loss, *offers.gating_ratio.candidates):
        assert any("is a draft" in warning.message for warning in candidate.warnings)
    assert offers.pour_time == Offer()
    assert offers.filters == Offer()


def test_without_an_alloy_only_what_holds_for_any_is_offered(foundry_b: Profile) -> None:
    offers = gating_offers(foundry_b, KnownInputs())
    assert _entries(offers.loss_coefficient) == ["b_loss_coefficient_any"]
    assert _entries(offers.gating_ratio) == ["b_naturally_pressurized"]


@pytest.mark.parametrize("alloy_id", ["another_alloy", "Not an id!"])
def test_an_alloy_that_the_profile_does_not_know_is_one_problem(
    foundry_a: Profile, alloy_id: str
) -> None:
    offers = gating_offers(foundry_a, dataclasses.replace(_KNOWN, alloy_id=alloy_id))
    assert alloy_id in offers.problem
    assert offers == GatingOffers(problem=offers.problem)


def test_the_filters_are_offered_before_there_is_a_filter(foundry_a: Profile) -> None:
    offers = gating_offers(foundry_a, dataclasses.replace(_KNOWN, filter="none"))
    assert _entries(offers.filters) == ["a_filter_1"]


@pytest.mark.parametrize(
    ("parameter_id", "unit", "offer"),
    [
        ("pour_time_coefficient_s_per_kg0_5", "s/kg^0.5", "pour_time"),
        ("made_up_speed", "m/s", "velocity_limit"),
    ],
)
def test_each_value_is_checked_against_the_mass_it_is_stated_for(
    written: Callable[[str], Profile], parameter_id: str, unit: str, offer: str
) -> None:
    profile = written(
        _parameter(parameter_id, 1.0, unit, _for_mass("light_casting", 0, 50, "casting"))
        + _parameter(parameter_id, 2.0, unit, _for_mass("heavy_casting", 50, 100, "casting"))
    )
    found = getattr(gating_offers(profile, _FOR_ANY_ALLOY), offer)
    # The gross poured mass of 60 kg lies in the range of the heavy one, which is not its mass.
    assert _entries(found) == ["light_casting"]
    assert found.left_out == ()


def test_the_loss_coefficient_is_looked_up_for_the_gross_poured_mass(
    written: Callable[[str], Profile],
) -> None:
    profile = written(
        _parameter("loss_coefficient", 0.1, "1", _for_mass("light", 0, 50, "gross_poured"))
        + _parameter("loss_coefficient", 0.2, "1", _for_mass("heavy", 50, 100, "gross_poured"))
    )
    assert _entries(gating_offers(profile, _FOR_ANY_ALLOY).loss_coefficient) == ["heavy"]

    unknown = dataclasses.replace(_FOR_ANY_ALLOY, gross_poured_mass_kg=None)
    offer = gating_offers(profile, unknown).loss_coefficient
    assert offer.candidates == ()
    assert [(item.entry_id, item.reason) for item in offer.left_out] == [
        ("light", LeftOutReason.MISSING_MASS),
        ("heavy", LeftOutReason.MISSING_MASS),
    ]
    assert [item.mass_basis for item in offer.left_out] == ["gross_poured"] * 2
    assert [item.mass_range_kg for item in offer.left_out] == [
        MassRange(min=0.0, max=50.0),
        MassRange(min=50.0, max=100.0),
    ]


def test_a_range_that_does_not_name_its_mass_is_left_out_once_or_offered(
    written: Callable[[str], Profile],
) -> None:
    extra = "applies_to = { mass_range_kg = { min = 0.0, max = 50.0 } }"
    profile = written(_parameter("made_up_speed", 1.0, "m/s", extra))
    (item,) = gating_offers(profile, KnownInputs()).velocity_limit.left_out
    assert (item.entry_id, item.mass_basis) == ("made_up_speed", None)
    # It holds for the casting mass, so it is offered and not also said to be left out.
    offer = gating_offers(profile, KnownInputs(casting_mass_kg=20.0)).velocity_limit
    assert _entries(offer) == ["made_up_speed"]
    assert offer.left_out == ()
    # The casting mass is outside, but the gross poured mass may be the one that is meant.
    (item,) = gating_offers(profile, KnownInputs(casting_mass_kg=60.0)).velocity_limit.left_out
    assert item.reason is LeftOutReason.MISSING_MASS


def test_a_velocity_that_another_one_replaces_is_still_named_as_left_out(
    written: Callable[[str], Profile],
) -> None:
    gross = 'mass_basis = "gross_poured"\ninput_domain = { mass_kg = { min = 0.0, max = 90.0 } }'
    ranged = "applies_to = { mass_range_kg = { min = 0.0, max = 50.0 } }"
    profile = written(
        _parameter("made_up_speed", 1.0, "m/s", f'entry_id = "gross"\n{gross}')
        + _parameter("made_up_speed", 2.0, "m/s", f'entry_id = "ranged"\n{ranged}')
    )
    offer = gating_offers(profile, KnownInputs(casting_mass_kg=20.0)).velocity_limit
    assert _entries(offer) == ["gross"]
    assert [item.entry_id for item in offer.left_out] == ["ranged"]


def test_a_chart_that_does_not_name_its_mass_has_that_of_its_method(
    written: Callable[[str], Profile],
) -> None:
    profile = written(
        '[[records]]\nkind = "pour_time_method"\nid = "m"\nmethod = "chart"\n'
        'start_event = "FICTITIOUS start"\nstop_event = "FICTITIOUS stop"\n'
        f'table = "chart"\nmass_basis = "casting"\n{ORIGIN}'
        '[[tables]]\nid = "chart"\nx_quantity = "mass_kg"\nx = [1.0, 90.0]\ny = [2.0, 3.0]\n'
        f'y_unit = "s"\napplies_to = {{ mass_range_kg = {{ min = 0.0, max = 50.0 }} }}\n{ORIGIN}'
    )
    (item,) = gating_offers(profile, KnownInputs()).pour_time.left_out
    assert (item.entry_id, item.mass_basis) == ("chart", "casting")
    offer = gating_offers(profile, KnownInputs(casting_mass_kg=20.0)).pour_time
    assert _entries(offer) == ["m/chart"]
    assert offer.left_out == ()


def test_the_loss_coefficient_is_checked_against_the_head_of_the_calculation(
    written: Callable[[str], Profile],
) -> None:
    method = 'effective_head_method = "two_heights"'
    profile = written(_parameter("loss_coefficient", 0.1, "1", method))
    (candidate,) = gating_offers(profile, _FOR_ANY_ALLOY).loss_coefficient.candidates
    assert any("the query has 'fill_profile'" in w.message for w in candidate.warnings)


def test_a_velocity_for_the_mass_takes_the_place_of_the_general_one(
    written: Callable[[str], Profile],
) -> None:
    profile = written(
        _parameter("made_up_speed", 1.0, "m/s", 'entry_id = "any_mass"')
        + _parameter("made_up_speed", 2.0, "m/s", _for_mass("light_casting", 0, 50, "casting"))
    )
    known = dataclasses.replace(_FOR_ANY_ALLOY, gross_poured_mass_kg=500.0)
    assert _entries(gating_offers(profile, known).velocity_limit) == ["light_casting"]


def test_a_value_without_a_mass_basis_gets_the_warnings_of_both_masses(
    written: Callable[[str], Profile],
) -> None:
    domain = "input_domain = { mass_kg = { min = 0.0, max = 25.0 } }"
    profile = written(_parameter("made_up_speed", 1.0, "m/s", domain))
    # 20 kg of the casting are inside, 60 kg gross are not.
    (candidate,) = gating_offers(profile, _FOR_ANY_ALLOY).velocity_limit.candidates
    messages = [warning.message for warning in candidate.warnings]
    assert any("(input_domain)" in message for message in messages)
    assert len(messages) == len(set(messages))


def test_a_missing_gross_mass_is_not_reported_for_a_value_of_the_casting_mass(
    written: Callable[[str], Profile],
) -> None:
    profile = written(
        _parameter("made_up_speed", 1.0, "m/s", _for_mass("light_casting", 0, 50, "casting"))
    )
    known = dataclasses.replace(_FOR_ANY_ALLOY, gross_poured_mass_kg=None)
    offer = gating_offers(profile, known).velocity_limit
    assert _entries(offer) == ["light_casting"]
    assert offer.left_out == ()


def test_every_parameter_in_m_per_s_is_offered_as_not_verified(
    written: Callable[[str], Profile],
) -> None:
    profile = written(
        _parameter("made_up_speed", 0.5, "m/s", 'entry_id = "own_entry_id"')
        + _parameter("another_speed", 0.7, "m/s")
        + _parameter("no_speed", 0.9, "m")
    )
    candidates = gating_offers(profile, _FOR_ANY_ALLOY).velocity_limit.candidates
    assert [c.value.velocity_limit_m_per_s.value for c in candidates] == [0.5, 0.7]
    assert not any(c.value.verified for c in candidates)
    assert [c.description for c in candidates] == [
        "made_up_speed: FICTITIOUS entry.",
        "another_speed: FICTITIOUS entry.",
    ]


def test_the_masses_are_those_of_the_calculation() -> None:
    box = boxes_union_mesh([((0.0, 0.0, 0.0), (0.2, 0.1, 0.1))])
    mesh = SurfaceMesh(vertices_m=np.asarray(box.vertices), faces=np.asarray(box.faces))
    volumes = (0.0003, 0.0002)
    balance = mass_balance(
        mesh, density_solid_kg_per_m3=7000.0, riser_volumes_m3=volumes, gating_mass_kg=5.0
    ).value
    assert known_masses_kg(
        casting_volume_m3=mesh.volume_m3,
        density_solid_kg_per_m3=7000.0,
        riser_volumes_m3=volumes,
        gating_mass_kg=5.0,
    ) == (balance.casting_mass_kg, balance.gross_poured_mass_kg)


def test_a_mass_is_not_known_while_a_part_of_it_is_missing() -> None:
    values: dict[str, Any] = {
        "casting_volume_m3": 0.002,
        "density_solid_kg_per_m3": 7000.0,
        "riser_volumes_m3": (0.001,),
        "gating_mass_kg": 0.0,
    }
    assert known_masses_kg(**values) == (14.0, 21.0)
    for name in ("casting_volume_m3", "density_solid_kg_per_m3"):
        assert known_masses_kg(**(values | {name: None})) == (None, None)
    assert known_masses_kg(**(values | {"gating_mass_kg": None})) == (14.0, None)
    assert known_masses_kg(**(values | {"riser_volumes_m3": (0.001, None)})) == (14.0, None)
    assert known_masses_kg(**(values | {"density_solid_kg_per_m3": 1e-320})) == (None, None)
    assert known_masses_kg(**(values | {"riser_volumes_m3": (1e308,)})) == (14.0, None)
    assert known_masses_kg(
        casting_volume_m3=1.0,
        density_solid_kg_per_m3=1.0,
        riser_volumes_m3=(1.7e308, 1.7e308),
        gating_mass_kg=0.0,
    ) == (1.0, None)


def test_the_module_does_not_import_qt() -> None:
    code = (
        "import sys, mrfoundry.app.gating_profile_offers\n"
        "assert not any(name.startswith('PySide6') for name in sys.modules)"
    )
    subprocess.run([sys.executable, "-c", code], check=True)
