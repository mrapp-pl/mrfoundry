"""Inputs of a gating calculation from a foundry profile (mrfoundry.app.gating_profile_values).

The profiles in ``tests/fixtures/profiles`` and every profile, override and constant written here
are FICTITIOUS: no such foundry, document or person exists and every number is made up.
"""

import dataclasses
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from mrfoundry.app.gating_profile_values import (
    LOSS_COEFFICIENT_ID,
    POUR_TIME_COEFFICIENT_ID,
    FilterCriteria,
    LeftOutReason,
    ProfileCandidates,
    filter_candidates,
    gating_ratio_candidates,
    loss_coefficient_candidates,
    pour_time_candidates,
    velocity_limit_candidates,
)
from mrfoundry.core.constants import Confidence, Constant
from mrfoundry.core.profile import (
    MassRange,
    Preset,
    Profile,
    ProfileQuery,
    ProfileResolver,
    ProjectOverride,
    ResolutionLayer,
    load_profile,
)
from mrfoundry.core.validity import ValidityRange, WarningCode
from mrfoundry.geometry import SurfaceMesh
from mrfoundry.geometry.t0 import boxes_union_mesh
from mrfoundry.workflow import (
    ChartPourTime,
    FilterInput,
    GatingInputs,
    GatingRatioInput,
    IngateInput,
    LossCoefficientInput,
    SourcedValue,
    SqrtMassPourTime,
    VelocityLimitInput,
    calculate_gating,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
FIXTURES = REPO_ROOT / "tests" / "fixtures" / "profiles"
A_KEY = "profile:fictitious_foundry_a@r2#"
B_KEY = "profile:fictitious_foundry_b@r1#"
METHOD_SQRT = "a_sqrt_mass_stopper_to_riser"
METHOD_CHART = "a_chart_stopper_to_riser"
LIMIT_ID = "fictitious_ingate_velocity_limit"
"""A made-up parameter id: the profile format fixes none for the velocity limit."""

STEEL = ProfileQuery.model_validate({"alloy_family": "cast_steel"})

ORIGIN = """
description = "FICTITIOUS entry."
confidence = "medium"
origin = "foundry_practice"
author = "FA"
date = "2026-12-01"
reason = "FICTITIOUS test fixture value."
"""


def _load(directory: Path) -> Profile:
    return load_profile(directory, public_materials_dir=REPO_ROOT / "data" / "materials")


@pytest.fixture(scope="module")
def foundry_a() -> ProfileResolver:
    return ProfileResolver(_load(FIXTURES / "fictitious_foundry_a"))


@pytest.fixture(scope="module")
def foundry_b() -> ProfileResolver:
    return ProfileResolver(_load(FIXTURES / "fictitious_foundry_b"))


@pytest.fixture
def written(tmp_path: Path) -> Callable[..., ProfileResolver]:
    """A draft profile with only the given fictitious files, by path in the profile."""

    def write(files: dict[str, str], **layers: Any) -> ProfileResolver:
        directory = tmp_path / "profile"
        shutil.rmtree(directory, ignore_errors=True)
        directory.mkdir()
        (directory / "profile.toml").write_text(
            'id = "fictitious_c"\nname = "FICTITIOUS C"\nschema_version = 1\nrevision = 1\n'
            'status = "draft"\ndate = "2026-12-01"\nauthors = ["FA"]\n',
            encoding="utf-8",
        )
        for name, text in files.items():
            (directory / name).parent.mkdir(parents=True, exist_ok=True)
            (directory / name).write_text(text, encoding="utf-8")
        return ProfileResolver(_load(directory), **layers)

    return write


def _parameter(parameter_id: str, value: float, unit: str, extra: str = "") -> str:
    return (
        f'[[parameters]]\nid = "{parameter_id}"\nvalue = {value}\nunit = "{unit}"\n'
        f'valid_range = {{ min = -9.0, max = 9.0, unit = "{unit}" }}\n{extra}\n{ORIGIN}'
    )


def _method(record_id: str, method: str, extra: str = "") -> str:
    return (
        f'[[records]]\nkind = "pour_time_method"\nid = "{record_id}"\nmethod = "{method}"\n'
        f'start_event = "FICTITIOUS start"\nstop_event = "FICTITIOUS stop"\n{extra}\n{ORIGIN}'
    )


def _table(
    extra: str = "",
    *,
    x_quantity: str = "mass_kg",
    x: str = "[1.0, 9.0]",
    y: str = "[1.0, 2.0]",
) -> str:
    return (
        f'[[tables]]\nid = "chart"\nx_quantity = "{x_quantity}"\nx = {x}\ny = {y}\n'
        f'y_unit = "s"\n{extra}\n{ORIGIN}'
    )


def _only(found: ProfileCandidates[Any]) -> Any:
    assert found.left_out == ()
    (candidate,) = found.candidates
    return candidate


def _reasons(found: ProfileCandidates[Any]) -> list[tuple[str | None, LeftOutReason]]:
    return [(item.entry_id, item.reason) for item in found.left_out]


# ---------------------------------------------------------------------------
# Loss coefficient
# ---------------------------------------------------------------------------


def test_the_loss_coefficient_has_its_range_and_source_keys(foundry_a: ProfileResolver) -> None:
    candidate = _only(loss_coefficient_candidates(foundry_a, STEEL))
    keys = (A_KEY + "a_loss_coefficient_steel",)
    valid_range = ValidityRange(min=0.1, max=0.2, unit="1")
    assert candidate.value == LossCoefficientInput(
        value=0.111, source_keys=keys, valid_range=valid_range, effective_head_method=None
    )
    assert candidate.id == "profile:fictitious_foundry_a#a_loss_coefficient_steel"
    assert candidate.source_keys == keys
    assert candidate.valid_range == valid_range
    assert candidate.description.startswith("FICTITIOUS loss coefficient for any cast steel")
    assert (candidate.layer, candidate.confidence) == (ResolutionLayer.PROFILE, Confidence.MEDIUM)


def test_the_most_specific_loss_coefficient_keeps_all_warnings_and_its_domain(
    foundry_a: ProfileResolver,
) -> None:
    query = ProfileQuery.model_validate(
        {
            "alloy_family": "cast_steel",
            "system": "unpressurized",
            "filter": "required",
            "mold_type": "a_green_sand",
            "inputs": {"mass_kg": 90.0},
        }
    )
    candidate = _only(loss_coefficient_candidates(foundry_a, query))
    assert candidate.value.value == 0.122
    assert set(candidate.input_domain) == {"mass_kg", "h_eff_m"}
    assert candidate.mass_basis == "gross_poured"
    assert candidate.pour_time_definition == METHOD_SQRT
    resolved = foundry_a.parameter(LOSS_COEFFICIENT_ID, query, unit="1")
    assert resolved is not None
    assert candidate.warnings == resolved.result.warnings
    # Mass outside, head, mass basis and pour time definition not given, no head method.
    assert [w.code for w in candidate.warnings] == [WarningCode.OUT_OF_RANGE] * 5


def test_a_draft_profile_warns_and_gives_its_own_values(foundry_b: ProfileResolver) -> None:
    candidate = _only(loss_coefficient_candidates(foundry_b, STEEL))
    assert candidate.value.value == 0.333
    assert candidate.source_keys == (B_KEY + "b_loss_coefficient_steel",)
    assert any("is a draft" in warning.message for warning in candidate.warnings)


def test_the_effective_head_method_reaches_the_input(
    written: Callable[..., ProfileResolver],
) -> None:
    text = _parameter(LOSS_COEFFICIENT_ID, 0.5, "1", 'effective_head_method = "fill_profile"')
    query = ProfileQuery(effective_head_method="fill_profile")
    candidate = _only(loss_coefficient_candidates(written({"process/mu.toml": text}), query))
    assert candidate.value.effective_head_method == "fill_profile"
    assert [w.code for w in candidate.warnings] == [WarningCode.LOW_CONFIDENCE]  # the draft


@pytest.mark.parametrize("value", [-0.5, 0.0, 1e-310, 1.5])
def test_a_loss_coefficient_outside_its_definition_is_left_out(
    written: Callable[..., ProfileResolver], value: float
) -> None:
    resolver = written({"process/mu.toml": _parameter(LOSS_COEFFICIENT_ID, value, "1")})
    found = loss_coefficient_candidates(resolver, ProfileQuery())
    assert found.candidates == ()
    assert _reasons(found) == [(LOSS_COEFFICIENT_ID, LeftOutReason.NOT_AN_INPUT)]


def test_an_ambiguous_loss_coefficient_gives_the_resolvers_message(
    written: Callable[..., ProfileResolver],
) -> None:
    text = "".join(
        _parameter(LOSS_COEFFICIENT_ID, 0.5, "1", f'entry_id = "{name}"\napplies_to = {{ {key} }}')
        for name, key in (("first", 'mold = "sand"'), ("second", 'filter = "none"'))
    )
    query = ProfileQuery(mold="sand", filter="none")
    found = loss_coefficient_candidates(written({"process/mu.toml": text}), query)
    assert found.candidates == ()
    assert _reasons(found) == [(LOSS_COEFFICIENT_ID, LeftOutReason.NOT_RESOLVED)]
    assert "first, second" in found.left_out[0].message


def test_an_entry_that_only_lacks_the_mass_is_named(
    written: Callable[..., ProfileResolver],
) -> None:
    extra = 'applies_to = { mold = "sand", mass_range_kg = { min = 1.0, max = 5.0 } }'
    resolver = written({"process/mu.toml": _parameter(LOSS_COEFFICIENT_ID, 0.5, "1", extra)})
    found = loss_coefficient_candidates(resolver, ProfileQuery(mold="sand"))
    assert found.candidates == ()
    assert _reasons(found) == [(LOSS_COEFFICIENT_ID, LeftOutReason.MISSING_MASS)]
    # Another mold class would not match with a mass either, and a mass outside is no match.
    for query in (
        ProfileQuery(mold="permanent"),
        ProfileQuery(mold="sand", inputs={"mass_kg": 7.0}),
    ):
        assert loss_coefficient_candidates(resolver, query) == ProfileCandidates()


# ---------------------------------------------------------------------------
# Other layers, and nothing at all
# ---------------------------------------------------------------------------


def _override(parameter_id: str, value: float, unit: str) -> ProjectOverride:
    return ProjectOverride(
        parameter_id=parameter_id,
        value=value,
        unit=unit,
        reason="FICTITIOUS reason",
        author="FA",
        date="2026-12-01",
        confidence=Confidence.MEDIUM,
        mass_basis="gross_poured",
        pour_time_definition="fictitious_method",
        effective_head_method="two_heights" if parameter_id == LOSS_COEFFICIENT_ID else None,
    )


def test_a_project_override_without_a_source_gets_no_source_key() -> None:
    resolver = ProfileResolver(
        None,
        overrides=[
            _override(LOSS_COEFFICIENT_ID, 0.5, "1"),
            _override(POUR_TIME_COEFFICIENT_ID, 1.5, "s/kg^0.5"),
        ],
    )
    mu = _only(loss_coefficient_candidates(resolver, ProfileQuery()))
    s = _only(pour_time_candidates(resolver, ProfileQuery()))
    assert mu.value == LossCoefficientInput(
        value=0.5, source_keys=(), effective_head_method="two_heights"
    )
    assert s.value == SqrtMassPourTime(
        coefficient_s_per_sqrt_kg=SourcedValue(1.5, ()), mass_basis="gross_poured"
    )
    for candidate in (mu, s):
        assert candidate.source_keys == ()
        assert candidate.valid_range is None
        assert candidate.mass_basis == "gross_poured"
        assert candidate.pour_time_definition == "fictitious_method"
        assert candidate.description == "FICTITIOUS reason"
        assert WarningCode.MISSING_SOURCE in [w.code for w in candidate.warnings]
    assert mu.id == "project_override:loss_coefficient"


def test_a_public_constant_is_a_candidate_unless_it_lacks_the_mass_basis() -> None:
    def constant(constant_id: str, unit: str) -> Constant:
        return Constant(
            id=constant_id,
            value=0.5,
            unit=unit,
            description="FICTITIOUS constant",
            confidence=Confidence.LOW,
            source="TODO(source)",
            valid_range=ValidityRange(min=0.0, max=1.0, unit=unit),
        )

    constants = {
        LOSS_COEFFICIENT_ID: constant(LOSS_COEFFICIENT_ID, "1"),
        POUR_TIME_COEFFICIENT_ID: constant(POUR_TIME_COEFFICIENT_ID, "s/kg^0.5"),
    }
    resolver = ProfileResolver(None, constants=constants)
    mu = _only(loss_coefficient_candidates(resolver, ProfileQuery()))
    assert (mu.id, mu.source_keys) == ("public:loss_coefficient", ())
    assert mu.value.valid_range == constants[LOSS_COEFFICIENT_ID].valid_range
    assert mu.valid_range == constants[LOSS_COEFFICIENT_ID].valid_range
    assert WarningCode.MISSING_SOURCE in [w.code for w in mu.warnings]
    found = pour_time_candidates(resolver, ProfileQuery())
    assert found.candidates == ()
    assert _reasons(found) == [(POUR_TIME_COEFFICIENT_ID, LeftOutReason.NOT_AN_INPUT)]
    assert "mass basis" in found.left_out[0].message


def test_no_value_gives_an_empty_result(written: Callable[..., ProfileResolver]) -> None:
    other = _parameter("fictitious_other", 0.5, "1")
    for resolver in (ProfileResolver(None), written({"process/other.toml": other})):
        for found in (
            loss_coefficient_candidates(resolver, STEEL),
            pour_time_candidates(resolver, STEEL),
            gating_ratio_candidates(resolver, STEEL),
            velocity_limit_candidates(resolver, STEEL, parameter_id=LIMIT_ID),
            filter_candidates(resolver, STEEL),
        ):
            assert found == ProfileCandidates()


def test_an_invalid_query_is_reported_once(foundry_a: ProfileResolver) -> None:
    query = ProfileQuery(mold_type="b_no_bake")
    for found in (
        loss_coefficient_candidates(foundry_a, query),
        pour_time_candidates(foundry_a, query),
        gating_ratio_candidates(foundry_a, query),
        velocity_limit_candidates(foundry_a, query, parameter_id=LIMIT_ID),
        filter_candidates(foundry_a, query),
    ):
        assert found.candidates == ()
        assert _reasons(found) == [(None, LeftOutReason.NOT_RESOLVED)]
        assert "'b_no_bake' is not a mold record" in found.left_out[0].message


# ---------------------------------------------------------------------------
# Pour time
# ---------------------------------------------------------------------------


def test_the_coefficient_and_the_chart_are_both_candidates(foundry_a: ProfileResolver) -> None:
    query = STEEL.model_copy(update={"inputs": {"mass_kg": 50.0}})
    found = pour_time_candidates(foundry_a, query)
    assert found.left_out == ()
    s, chart = found.candidates
    s_keys = (A_KEY + "a_pour_time_coefficient_steel",)
    assert s.value == SqrtMassPourTime(
        coefficient_s_per_sqrt_kg=SourcedValue(1.111, s_keys), mass_basis="gross_poured"
    )
    assert (s.mass_basis, s.pour_time_definition) == ("gross_poured", METHOD_SQRT)
    assert s.valid_range == ValidityRange(min=1.0, max=1.2, unit="s/kg^0.5")
    assert isinstance(chart.value, ChartPourTime)
    assert (chart.value.chart.x, chart.value.chart.y) == ((10.0, 100.0, 1000.0), (11.0, 22.0, 33.0))
    assert chart.value.source_keys == chart.source_keys == (A_KEY + "a_mass_time_chart_steel",)
    assert chart.value.mass_basis == chart.mass_basis == "casting"
    assert chart.pour_time_definition == METHOD_CHART
    assert chart.valid_range == ValidityRange(min=10.0, max=1000.0, unit="kg")
    resolved = foundry_a.table_value("mass_time_chart", query, unit="s")
    assert resolved is not None
    assert chart.warnings == resolved.result.warnings
    assert WarningCode.LOW_CONFIDENCE in [w.code for w in chart.warnings]


def test_a_chart_is_a_candidate_with_a_warning_when_the_mass_is_missing_or_outside(
    foundry_a: ProfileResolver,
) -> None:
    for inputs in ({}, {"mass_kg": 2000.0}):
        query = STEEL.model_copy(update={"inputs": inputs})
        chart = pour_time_candidates(foundry_a, query).candidates[1]
        assert chart.warnings[0].code is WarningCode.OUT_OF_RANGE


@pytest.mark.parametrize(
    ("update", "kept", "refused"),
    [
        ({"mass_basis": "casting"}, METHOD_CHART, POUR_TIME_COEFFICIENT_ID),
        ({"mass_basis": "gross_poured"}, METHOD_SQRT, METHOD_CHART),
        ({"pour_time_definition": METHOD_CHART}, METHOD_CHART, POUR_TIME_COEFFICIENT_ID),
        ({"pour_time_definition": METHOD_SQRT}, METHOD_SQRT, METHOD_CHART),
    ],
)
def test_a_value_for_another_mass_or_definition_is_refused_with_the_message(
    foundry_a: ProfileResolver, update: dict[str, str], kept: str, refused: str
) -> None:
    found = pour_time_candidates(foundry_a, STEEL.model_copy(update=update))
    assert [c.pour_time_definition for c in found.candidates] == [kept]
    assert _reasons(found) == [(refused, LeftOutReason.NOT_RESOLVED)]
    assert "is valid only with" in found.left_out[0].message


def test_methods_that_share_a_chart_are_separate_candidates(
    written: Callable[..., ProfileResolver],
) -> None:
    resolver = written(
        {
            "process/pour_time.toml": _method("one", "chart", 'mass_basis="casting"\ntable="chart"')
            + _method("two", "chart", 'mass_basis="gross_poured"\ntable="chart"')
            + _table()
        }
    )
    found = pour_time_candidates(resolver, ProfileQuery())
    assert found.left_out == ()
    assert [c.mass_basis for c in found.candidates] == ["casting", "gross_poured"]
    assert len({c.id for c in found.candidates}) == 2
    for query in (
        ProfileQuery(pour_time_definition="two"),
        ProfileQuery(mass_basis="gross_poured"),
    ):
        found = pour_time_candidates(resolver, query)
        assert [c.pour_time_definition for c in found.candidates] == ["two"]
        assert _reasons(found) == [("one", LeftOutReason.NOT_RESOLVED)]


CHART = 'mass_basis = "casting"\ntable = "chart"'


@pytest.mark.parametrize(
    ("text", "entry_id", "message"),
    [
        (_method("book", "handbook_fictitious"), "book", "no pour time method"),
        (_method("m", "chart", CHART), "m", "has no table 'chart'"),
        (_table(), "chart", "mass basis is not known"),
        (_method("m", "chart", CHART) + _table(x_quantity="h_eff_m"), "m", "is over h_eff_m"),
        (_method("m", "chart", CHART) + _table(y="[0.0, 1.0]"), "m", "not positive"),
        (
            _method("m", "chart", CHART) + _table(x="[-10.0, 9.0]"),
            "m",
            "chart chart has a negative mass, -10.0 kg",
        ),
        (
            _parameter("own_s", -1.0, "s/kg^0.5", 'mass_basis = "casting"'),
            "own_s",
            "not positive",
        ),
    ],
)
def test_what_is_not_a_pour_time_input_is_left_out_with_a_reason(
    written: Callable[..., ProfileResolver], text: str, entry_id: str, message: str
) -> None:
    found = pour_time_candidates(written({"process/pour_time.toml": text}), ProfileQuery())
    assert found.candidates == ()
    assert _reasons(found) == [(entry_id, LeftOutReason.NOT_AN_INPUT)]
    assert message in found.left_out[0].message


def test_a_chart_that_starts_at_zero_mass_is_a_candidate(
    written: Callable[..., ProfileResolver],
) -> None:
    text = _method("m", "chart", CHART) + _table(x="[0.0, 9.0]")
    found = pour_time_candidates(written({"process/pour_time.toml": text}), ProfileQuery())
    assert _only(found).valid_range == ValidityRange(min=0.0, max=9.0, unit="kg")


def test_a_chart_in_another_unit_is_refused_and_a_manual_method_is_nothing(
    written: Callable[..., ProfileResolver],
) -> None:
    text = _method("m", "chart", CHART) + _table().replace('y_unit = "s"', 'y_unit = "kg"')
    found = pour_time_candidates(written({"process/t.toml": text}), ProfileQuery())
    assert found.candidates == ()
    assert _reasons(found) == [("m", LeftOutReason.NOT_RESOLVED)]
    assert "given in 'kg'" in found.left_out[0].message
    manual = written({"process/t.toml": _method("by_hand", "manual")})
    assert pour_time_candidates(manual, ProfileQuery()) == ProfileCandidates()


def test_a_chart_that_does_not_match_or_lacks_the_mass(
    written: Callable[..., ProfileResolver],
) -> None:
    applies = 'mass_basis = "casting"\napplies_to = { mass_range_kg = { min = 1.0, max = 5.0 } }'
    shared = _method("m", "chart", CHART) + _method("n", "chart", CHART) + _table(applies)
    resolver = written({"process/t.toml": shared})
    assert _reasons(pour_time_candidates(resolver, ProfileQuery())) == [
        ("chart", LeftOutReason.MISSING_MASS)
    ]
    outside = ProfileQuery(inputs={"mass_kg": 7.0})
    assert pour_time_candidates(resolver, outside) == ProfileCandidates()


RANGE = "applies_to = { mass_range_kg = { min = 1.0, max = 5.0 } }"


def test_the_mass_range_of_an_entry_reaches_the_candidate(
    written: Callable[..., ProfileResolver],
) -> None:
    text = (
        _parameter("own_s", 1.5, "s/kg^0.5", f'mass_basis = "casting"\n{RANGE}')
        + _method("m", "chart", CHART)
        + _table(f'mass_basis = "casting"\n{RANGE}')
    )
    query = ProfileQuery(inputs={"mass_kg": 2.0}, mass_basis="casting")
    found = pour_time_candidates(written({"process/t.toml": text}), query)
    assert found.left_out == ()
    assert [c.mass_range_kg for c in found.candidates] == [MassRange(min=1.0, max=5.0)] * 2


def test_entries_that_contradict_their_method_are_left_out(
    written: Callable[..., ProfileResolver],
) -> None:
    text = (
        _method("m", "chart", CHART)
        + _table(f'mass_basis = "gross_poured"\n{RANGE}')
        + _method("root", "sqrt_mass", 'mass_basis = "casting"')
        + _parameter(
            "s_one",
            1.5,
            "s/kg^0.5",
            'mass_basis = "gross_poured"\npour_time_definition = "root"',
        )
        + _parameter(
            "s_two", 1.5, "s/kg^0.5", 'mass_basis = "casting"\npour_time_definition = "nowhere"'
        )
    )
    resolver = written({"process/t.toml": text})
    found = pour_time_candidates(resolver, ProfileQuery(inputs={"mass_kg": 2.0}))
    assert found.candidates == ()
    assert _reasons(found) == [
        (entry_id, LeftOutReason.NOT_AN_INPUT) for entry_id in ("s_one", "s_two", "m")
    ]


def test_a_table_without_a_method_is_named_only_when_it_is_a_matching_chart(
    written: Callable[..., ProfileResolver],
) -> None:
    ranged = written({"process/t.toml": _table(f'mass_basis = "casting"\n{RANGE}')})
    named = [("chart", LeftOutReason.NOT_AN_INPUT)]
    assert _reasons(pour_time_candidates(ranged, ProfileQuery())) == named
    outside = ProfileQuery(inputs={"mass_kg": 7.0})
    assert pour_time_candidates(ranged, outside) == ProfileCandidates()
    other = written({"process/t.toml": _table(x_quantity="h_eff_m")})
    assert pour_time_candidates(other, ProfileQuery()) == ProfileCandidates()


def test_a_general_value_does_not_hide_the_one_that_needs_the_mass(
    written: Callable[..., ProfileResolver],
) -> None:
    def pair(parameter_id: str, unit: str) -> str:
        return _parameter(parameter_id, 0.5, unit, 'entry_id = "general"') + _parameter(
            parameter_id, 0.6, unit, f'entry_id = "ranged"\n{RANGE}'
        )

    missing = [("ranged", LeftOutReason.MISSING_MASS)]
    mu = loss_coefficient_candidates(
        written({"process/p.toml": pair(LOSS_COEFFICIENT_ID, "1")}), ProfileQuery()
    )
    assert [c.value.value for c in mu.candidates] == [0.5]
    assert _reasons(mu) == missing
    resolver = written({"process/p.toml": pair(LIMIT_ID, "m/s")})
    limit = velocity_limit_candidates(resolver, ProfileQuery(), parameter_id=LIMIT_ID)
    assert len(limit.candidates) == 1
    assert _reasons(limit) == missing
    # Refused for its unit, the value still does not hide the other entry.
    resolver = written({"process/p.toml": pair(LIMIT_ID, "1")})
    refused = velocity_limit_candidates(resolver, ProfileQuery(), parameter_id=LIMIT_ID)
    assert _reasons(refused) == [(LIMIT_ID, LeftOutReason.NOT_RESOLVED), *missing]


def test_a_coefficient_under_another_id_is_found(
    written: Callable[..., ProfileResolver],
) -> None:
    text = _parameter("own_s", 1.5, "s/kg^0.5", 'mass_basis = "casting"')
    candidate = _only(pour_time_candidates(written({"process/s.toml": text}), ProfileQuery()))
    assert candidate.id == "profile:fictitious_c#own_s"
    assert candidate.value.mass_basis == "casting"


# ---------------------------------------------------------------------------
# Gating ratio
# ---------------------------------------------------------------------------


def test_every_matching_preset_is_returned(foundry_a: ProfileResolver) -> None:
    query = ProfileQuery.model_validate(
        {"alloy_family": "cast_steel", "filter": "required", "mold": "sand"}
    )
    found = gating_ratio_candidates(foundry_a, query)
    assert found.left_out == ()
    assert [c.value for c in found.candidates] == [
        GatingRatioInput(
            ratio=(1.0, 1.11, 1.22),
            system_type="unpressurized",
            source_keys=(A_KEY + "steel_unpressurized_filtered",),
        ),
        GatingRatioInput(
            ratio=(1.33, 1.22, 1.0),
            system_type="pressurized",
            source_keys=(A_KEY + "a_steel_pressurized",),
        ),
    ]
    assert [c.description for c in found.candidates] == [
        "FICTITIOUS preset of foundry A.",
        "FICTITIOUS pressurized preset of foundry A.",
    ]
    assert found.candidates[0].warnings == ()
    assert [w.code for w in found.candidates[1].warnings] == [WarningCode.LOW_CONFIDENCE]
    pressurized = query.model_copy(update={"system": "pressurized"})
    assert _only(gating_ratio_candidates(foundry_a, pressurized)) == found.candidates[1]


def test_one_preset_id_in_two_profiles_gives_two_candidate_ids(
    foundry_a: ProfileResolver, foundry_b: ProfileResolver
) -> None:
    query = ProfileQuery.model_validate({"alloy_family": "cast_steel", "filter": "required"})
    a = _only(gating_ratio_candidates(foundry_a, query))
    b = gating_ratio_candidates(foundry_b, query).candidates[0]
    assert a.source_keys[0].endswith("#steel_unpressurized_filtered")
    assert b.source_keys[0].endswith("#steel_unpressurized_filtered")
    assert a.id != b.id
    assert b.value.ratio == (1.0, 1.33, 1.44)
    assert any("is a draft" in warning.message for warning in b.warnings)


def test_a_public_preset_is_found_and_one_for_another_basis_is_refused() -> None:
    public = Preset.model_validate(
        {
            "id": "public_one",
            "ratio": [1.0, 1.0, 1.0],
            "system_type": "naturally_pressurized",
            "mass_basis": "casting",
            "applies_to": {"mass_range_kg": {"min": 1.0, "max": 5.0}},
            "description": "FICTITIOUS public preset",
            "confidence": "medium",
            "origin": "foundry_practice",
            "author": "FA",
            "date": "2026-12-01",
            "reason": "FICTITIOUS",
        }
    )
    resolver = ProfileResolver(None, public_presets=[public])
    query = ProfileQuery(inputs={"mass_kg": 2.0}, mass_basis="casting")
    candidate = _only(gating_ratio_candidates(resolver, query))
    assert (candidate.id, candidate.source_keys) == ("public:public_one", ())
    other = gating_ratio_candidates(
        resolver, query.model_copy(update={"mass_basis": "gross_poured"})
    )
    assert other.candidates == ()
    assert _reasons(other) == [("public_one", LeftOutReason.NOT_RESOLVED)]


def test_a_ratio_too_small_for_the_calculation_is_left_out(
    written: Callable[..., ProfileResolver],
) -> None:
    text = (
        '[[presets]]\nid = "p"\nratio = [1e-310, 1.0, 1.0]\nsystem_type = "unpressurized"\n'
        f"{ORIGIN}"
    )
    found = gating_ratio_candidates(written({"process/p.toml": text}), ProfileQuery())
    assert found.candidates == ()
    assert _reasons(found) == [("p", LeftOutReason.NOT_AN_INPUT)]


def test_a_preset_for_a_mass_range(written: Callable[..., ProfileResolver]) -> None:
    text = (
        '[[presets]]\nid = "p"\nratio = [1.0, 1.0, 1.0]\nsystem_type = "naturally_pressurized"\n'
        'mass_basis = "casting"\napplies_to = { mass_range_kg = { min = 1.0, max = 5.0 } }\n'
        f"{ORIGIN}"
    )
    resolver = written({"process/presets.toml": text})
    inputs = {"mass_kg": 2.0}
    fits = ProfileQuery(inputs=inputs, mass_basis="casting")
    candidate = _only(gating_ratio_candidates(resolver, fits))
    assert candidate.mass_basis == "casting"
    assert candidate.mass_range_kg == MassRange(min=1.0, max=5.0)
    other = gating_ratio_candidates(
        resolver, ProfileQuery(inputs=inputs, mass_basis="gross_poured")
    )
    assert other.candidates == ()
    assert _reasons(other) == [("p", LeftOutReason.NOT_RESOLVED)]
    no_mass = gating_ratio_candidates(resolver, ProfileQuery())
    assert no_mass.candidates == ()
    assert _reasons(no_mass) == [("p", LeftOutReason.MISSING_MASS)]
    assert (
        gating_ratio_candidates(resolver, ProfileQuery(system="pressurized")) == ProfileCandidates()
    )


# ---------------------------------------------------------------------------
# Velocity limit
# ---------------------------------------------------------------------------


def test_a_velocity_limit_is_never_called_verified(
    written: Callable[..., ProfileResolver],
) -> None:
    resolver = written({"process/v.toml": _parameter(LIMIT_ID, 0.7, "m/s")})
    candidate = _only(velocity_limit_candidates(resolver, STEEL, parameter_id=LIMIT_ID))
    keys = ("profile:fictitious_c@r1#" + LIMIT_ID,)
    assert candidate.value == VelocityLimitInput(
        velocity_limit_m_per_s=SourcedValue(0.7, keys), verified=False
    )
    assert candidate.valid_range == ValidityRange(min=-9.0, max=9.0, unit="m/s")


@pytest.mark.parametrize(
    ("value", "unit", "reason"),
    [(0.7, "1", LeftOutReason.NOT_RESOLVED), (0.0, "m/s", LeftOutReason.NOT_AN_INPUT)],
)
def test_a_velocity_limit_in_another_unit_or_of_zero_is_left_out(
    written: Callable[..., ProfileResolver], value: float, unit: str, reason: LeftOutReason
) -> None:
    resolver = written({"process/v.toml": _parameter(LIMIT_ID, value, unit)})
    found = velocity_limit_candidates(resolver, STEEL, parameter_id=LIMIT_ID)
    assert found.candidates == ()
    assert _reasons(found) == [(LIMIT_ID, reason)]


# ---------------------------------------------------------------------------
# Filters
# ---------------------------------------------------------------------------


def test_a_filter_gives_both_criteria_with_all_its_keys(foundry_a: ProfileResolver) -> None:
    candidate = _only(filter_candidates(foundry_a, STEEL))
    keys = (A_KEY + "a_filter_1", "Fixture2026a")
    assert candidate.value == FilterCriteria(
        capacity_kg_per_m2=SourcedValue(1111.0, keys),
        filter_to_choke_ratio=SourcedValue(3.33, keys),
    )
    assert candidate.id == "profile:fictitious_foundry_a#a_filter_1"
    assert candidate.source_keys == keys
    assert candidate.warnings == ()
    for part in ("Fictitious Vendor A", "FICTITIOUS FILTER 1", "FICTITIOUS 10 ppi"):
        assert part in candidate.description


def test_filters_of_a_draft_without_a_source_or_without_a_criterion(
    written: Callable[..., ProfileResolver],
) -> None:
    def record(record_id: str, extra: str) -> str:
        return (
            f'[[records]]\nkind = "filter"\nid = "{record_id}"\nproduct = "FICTITIOUS"\n'
            'grade = "FICTITIOUS"\nshape = "round"\ndiameter_m = 0.1\nthickness_m = 0.02\n'
            'description = "FICTITIOUS filter."\nconfidence = "low"\norigin = "vendor_document"\n'
            'manufacturer = "FICTITIOUS"\ndocument_title = "FICTITIOUS"\ndate = "2026-12-01"\n'
            f'source = "TODO(source)"\n{extra}\n'
        )

    text = (
        record("one", "min_area_ratio_to_choke = 3.0")
        + record("two", "flow_rate_kg_per_s = 1.0")
        + record("three", "capacity_kg_per_m2 = 1e-310")
    )
    resolver = written({"catalogs/filters/f.toml": text})
    found = filter_candidates(resolver, STEEL)
    (candidate,) = found.candidates
    keys = ("profile:fictitious_c@r1#one",)
    assert candidate.value == FilterCriteria(
        capacity_kg_per_m2=None, filter_to_choke_ratio=SourcedValue(3.0, keys)
    )
    assert [w.code for w in candidate.warnings] == [
        WarningCode.MISSING_SOURCE,
        WarningCode.LOW_CONFIDENCE,
        WarningCode.LOW_CONFIDENCE,
    ]
    assert candidate.confidence is Confidence.LOW
    assert _reasons(found) == [
        ("two", LeftOutReason.NOT_AN_INPUT),
        ("three", LeftOutReason.NOT_AN_INPUT),
    ]


def test_the_draft_warning_of_a_filter_is_that_of_the_resolver(
    written: Callable[..., ProfileResolver],
) -> None:
    catalog = FIXTURES / "fictitious_foundry_a" / "catalogs" / "filters"
    text = (catalog / "fictitious_vendor_a.toml").read_text(encoding="utf-8")
    parameter = _parameter(LIMIT_ID, 0.7, "m/s")
    resolver = written({"catalogs/filters/f.toml": text, "process/v.toml": parameter})
    limit = _only(velocity_limit_candidates(resolver, STEEL, parameter_id=LIMIT_ID))
    (warning,) = _only(filter_candidates(resolver, STEEL)).warnings
    (expected,) = limit.warnings
    assert warning == expected.model_copy(update={"quantity": "a_filter_1"})


def test_no_filter_for_a_query_without_one(foundry_a: ProfileResolver) -> None:
    found = filter_candidates(foundry_a, ProfileQuery(filter="none"))
    assert found.candidates == ()
    assert _reasons(found) == [("a_filter_1", LeftOutReason.NOT_AN_INPUT)]


# ---------------------------------------------------------------------------
# The whole
# ---------------------------------------------------------------------------


def test_the_calculation_takes_the_candidates(foundry_a: ProfileResolver) -> None:
    query = ProfileQuery.model_validate({"alloy_family": "cast_steel", "filter": "required"})
    box = boxes_union_mesh([((0.0, 0.0, 0.0), (0.2, 0.1, 0.1))])
    criteria = _only(filter_candidates(foundry_a, query)).value
    limit = VelocityLimitInput(
        velocity_limit_m_per_s=SourcedValue(0.5, ("FakeLimit2000",)), verified=False
    )
    inputs = GatingInputs(
        gate_level_m=0.0,
        metal_level_m=0.2,
        density_liquid_kg_per_m3=SourcedValue(7000.0, ("FakeLiquid2000",)),
        density_solid_kg_per_m3=SourcedValue(8000.0, ("FakeSolid2000",)),
        gating_mass_kg=5.0,
        loss_coefficient=_only(loss_coefficient_candidates(foundry_a, query)).value,
        gravity_m_per_s2=SourcedValue(10.0, ("FakeGravity2000",)),
        mold_class="sand",
        pour_time=pour_time_candidates(foundry_a, query).candidates[0].value,
        gating_ratio=_only(gating_ratio_candidates(foundry_a, query)).value,
        velocity_limit=limit,
        ingates=[IngateInput((0.0, 0.05, 0.0))],
        filters=FilterInput(count=1, **vars(criteria)),
    )
    mesh = SurfaceMesh.from_arrays(box.vertices, box.faces)
    chart = pour_time_candidates(foundry_a, query).candidates[1].value
    for pour_time in (inputs.pour_time, chart):
        result = calculate_gating(
            mesh, (0.0, 0.0, 1.0), dataclasses.replace(inputs, pour_time=pour_time)
        )
        assert result.value.sizing is not None
        assert {
            A_KEY + "a_loss_coefficient_steel",
            A_KEY + "steel_unpressurized_filtered",
            A_KEY + "a_filter_1",
        } <= set(result.source_keys)


def test_the_module_does_not_load_qt() -> None:
    probe = (
        "import sys, mrfoundry.app.gating_profile_values; "
        "print([name for name in sys.modules if name.startswith('PySide6')])"
    )
    run = subprocess.run(
        [sys.executable, "-c", probe], capture_output=True, text=True, check=True, timeout=120
    )
    assert run.stdout.strip() == "[]"
