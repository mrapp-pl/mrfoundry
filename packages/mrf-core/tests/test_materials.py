"""Tests for mrfoundry.core.materials.

Every material, value and BibTeX key here is fictitious, made up for the tests. None of it is
real material data and none of it may be copied into data/materials.
"""

import math
import re
from pathlib import Path

import pytest

from mrfoundry.core.constants import Confidence
from mrfoundry.core.materials import (
    CONFIDENCE_CEILINGS,
    MATERIAL_ORIGINS,
    PROPERTY_CATALOG,
    PROPERTY_CONFIDENCE_CEILINGS,
    REQUIRED_METADATA,
    Layer,
    MaterialLoadError,
    Origin,
    composition_sum_warning,
    load_material_file,
    load_materials,
    lowest_confidence,
    material_file_name,
    missing_metadata,
)
from mrfoundry.core.units import is_si_unit
from mrfoundry.core.validity import ValidityRange, WarningCode

# Fictitious alloy: the numbers only exercise the format.
ALLOY = """
id = "example_fictitious_alloy"
kind = "alloy"
family = "cast_steel"
designation = "FICTITIOUS-1"
standard = "none (test fixture)"
description = "Fictitious alloy for tests, not a real material."
thermal_model = "cp_latent"

[[properties]]
property = "liquidus_temperature_k"
value = 1000.0
unit = "K"
description = "Fictitious."
confidence = "medium"
origin = "literature"
source = { bibtex_key = "Fixture2000", page = "1" }
valid_range = { min = 900.0, max = 1100.0, unit = "K" }

[[properties]]
property = "density_liquid_kg_per_m3"
at_temperature_k = 1000.0
value = 5000.0
unit = "kg/m3"
description = "Fictitious."
confidence = "low"
origin = "default"
reason = "fictitious default for tests"
source = { bibtex_key = "Fixture2000", page = "2" }
valid_range = { min = 4000.0, max = 6000.0, unit = "kg/m3" }

[[properties]]
property = "composition"
element = "C"
value = 0.002
unit = "1"
description = "Fictitious."
confidence = "high"
origin = "foundry_measurement"
method = "fictitious"
instrument = "fictitious"
date = "2026-01-01"
sample_reference = "fixture"
valid_range = { min = 0.0, max = 1.0, unit = "1" }

[[tables]]
property = "thermal_conductivity_w_per_m_k"
unit = "W/(m*K)"
temperature_k = [300.0, 700.0, 1100.0]
values = [10.0, 30.0, 20.0]
description = "Fictitious."
confidence = "medium"
origin = "literature"
source = "TODO(source)"

[[tables]]
property = "solid_fraction"
basis = "mass"
unit = "1"
temperature_k = [900.0, 1000.0]
values = [1.0, 0.0]
description = "Fictitious."
confidence = "medium"
origin = "lab_measurement"
method = "fictitious"
laboratory = "fictitious"
instrument = "fictitious"
date = "2026-01-01"
"""


ALLOY_FILE = "example_fictitious_alloy.toml"
INTERFACE_FILE = "example_fictitious_interface.toml"


def write(directory: Path, name: str, text: str) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_text(text, encoding="utf-8")
    return path


def replace(text: str, old: str, new: str) -> str:
    assert old in text, old
    return text.replace(old, new, 1)


def test_catalog_units_are_si_and_suffixes_match() -> None:
    for name, spec in PROPERTY_CATALOG.items():
        assert is_si_unit(spec.unit), name
        if spec.unit == "K":
            assert name.endswith("_k")


POSITIVE_PROPERTIES = {
    "liquidus_temperature_k",
    "solidus_temperature_k",
    "melting_temperature_k",
    "density_solid_kg_per_m3",
    "density_liquid_kg_per_m3",
    "density_kg_per_m3",
    "specific_heat_j_per_kg_k",
    "latent_heat_j_per_kg",
    "thermal_conductivity_w_per_m_k",
    "liquid_dynamic_viscosity_pa_s",
    "heat_transfer_coefficient_w_per_m2_k",
}
FRACTION_PROPERTIES = {
    "composition",
    "solid_fraction",
    "critical_liquid_fraction",
    "moisture_mass_fraction",
    "binder_mass_fraction",
}
SIGNED_PROPERTIES = {"enthalpy_j_per_kg"}
"""Zero at the reference temperature and negative below it (the catalog says so)."""


def test_a_property_rejects_what_its_quantity_cannot_be() -> None:
    # A density or a temperature of 0 or below and a fraction in percent are not physical.
    checked = POSITIVE_PROPERTIES | FRACTION_PROPERTIES | SIGNED_PROPERTIES
    probes = (-1.0, 0.0, 1.0, 5.0)
    accepted = {
        name: tuple(value for value in probes if PROPERTY_CATALOG[name].domain.contains(value))
        for name in checked
    }
    assert accepted == {
        **dict.fromkeys(POSITIVE_PROPERTIES, (1.0, 5.0)),
        **dict.fromkeys(FRACTION_PROPERTIES, (0.0, 1.0)),
        **dict.fromkeys(SIGNED_PROPERTIES, probes),
    }


def test_fixture_loads(tmp_path: Path) -> None:
    material = load_material_file(write(tmp_path, "a.toml", ALLOY))
    assert material.id == "example_fictitious_alloy"
    assert len(material.properties) == 3
    assert len(material.tables) == 2


def test_scalar_result_carries_sources_and_warnings(tmp_path: Path) -> None:
    write(tmp_path, ALLOY_FILE, ALLOY)
    alloy = load_materials(tmp_path)["example_fictitious_alloy"]

    liquidus = alloy.scalar("liquidus_temperature_k")
    assert (liquidus.value, liquidus.unit) == (1000.0, "K")
    assert liquidus.source_keys == ("Fixture2000",)
    assert not liquidus.has_warnings

    density = alloy.scalar("density_liquid_kg_per_m3", at_temperature_k=1000.0)
    assert density.value == 5000.0
    assert [w.code for w in density.warnings] == [WarningCode.LOW_CONFIDENCE]

    same = alloy.scalar("density_liquid_kg_per_m3", at_temperature_k=1000)
    assert same.value == 5000.0

    carbon = alloy.scalar("composition", element="C")
    assert carbon.value == 0.002
    assert carbon.source_keys == ()


def test_table_interpolates_and_never_extrapolates(tmp_path: Path) -> None:
    write(tmp_path, ALLOY_FILE, ALLOY)
    alloy = load_materials(tmp_path)["example_fictitious_alloy"]
    prop = "thermal_conductivity_w_per_m_k"

    at_point = alloy.at_temperature(prop, 700.0)
    assert (at_point.value, at_point.unit) == (30.0, "W/(m*K)")
    between = alloy.at_temperature(prop, 900.0)
    assert between.value == pytest.approx(25.0)
    # The table has no source yet: every value from it says so.
    assert WarningCode.MISSING_SOURCE in [w.code for w in between.warnings]

    outside = alloy.at_temperature(prop, 1200.0)
    assert outside.value is None
    assert WarningCode.OUT_OF_RANGE in [w.code for w in outside.warnings]

    fraction = alloy.at_temperature("solid_fraction", 950.0, basis="mass")
    assert fraction.value == pytest.approx(0.5)


def test_lookups_need_the_exact_qualifiers(tmp_path: Path) -> None:
    write(tmp_path, ALLOY_FILE, ALLOY)
    alloy = load_materials(tmp_path)["example_fictitious_alloy"]
    with pytest.raises(KeyError, match="qualifiers"):
        alloy.scalar("density_liquid_kg_per_m3")
    with pytest.raises(KeyError, match="has no"):
        alloy.scalar("composition", element="Si")
    with pytest.raises(KeyError, match="is a table"):
        alloy.scalar("solid_fraction", basis="mass")
    with pytest.raises(KeyError, match="unknown property"):
        alloy.scalar("not_a_property")
    assert alloy.find("solid_fraction", basis="volume") is None


def test_confidence_is_the_lowest_input() -> None:
    assert lowest_confidence([Confidence.HIGH, Confidence.LOW, Confidence.MEDIUM]) is (
        Confidence.LOW
    )
    assert lowest_confidence([Confidence.HIGH]) is Confidence.HIGH
    with pytest.raises(ValueError, match="at least one"):
        lowest_confidence([])


def test_ceilings_cover_every_origin() -> None:
    assert set(CONFIDENCE_CEILINGS) == set(Origin)


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ('property = "liquidus_temperature_k"', 'property = "melting_point_k"', "unknown property"),
        ('unit = "K"', 'unit = "degC"', "must be given in 'K'"),
        ("value = 1000.0", "value = 1200.0", "outside its own valid_range"),
        ("value = 1000.0", 'value = "1000"', "must be a number"),
        ("at_temperature_k = 1000.0\n", "", "needs the qualifier 'at_temperature_k'"),
        ('element = "C"', 'element = "carbon"', "not a chemical symbol"),
        ('basis = "mass"', 'basis = "molar"', "not allowed"),
        ('reason = "fictitious default for tests"\n', "", "origin 'default' needs 'reason'"),
        ('sample_reference = "fixture"\n', "", "needs 'sample_reference'"),
        (
            'confidence = "low"\norigin = "default"',
            'confidence = "medium"\norigin = "default"',
            "above the ceiling 'low'",
        ),
        (
            "temperature_k = [300.0, 700.0, 1100.0]",
            "temperature_k = [300.0, 1100.0, 700.0]",
            "strictly increasing",
        ),
        (
            "temperature_k = [300.0, 700.0, 1100.0]",
            "temperature_k = [300.0, 700.0]",
            "x has 2 points but y has 3",
        ),
        ("values = [10.0, 30.0, 20.0]", "values = [10.0, nan, 20.0]", "not a finite number"),
        ('family = "cast_steel"\n', "", "an alloy needs a family"),
        ('family = "cast_steel"', 'family = "bronze"', "family"),
        ('thermal_model = "cp_latent"\n', "", "need thermal_model"),
        ("at_temperature_k = 1000.0", "at_temperature_k = 0.0", "a finite temperature above 0 K"),
        ("at_temperature_k = 1000.0", "at_temperature_k = -5.0", "a finite temperature above 0 K"),
        ("at_temperature_k = 1000.0", "at_temperature_k = inf", "a finite temperature above 0 K"),
        ("temperature_k = [300.0,", "temperature_k = [0.0,", "temperature_k must be above 0 K"),
        ("temperature_k = [300.0,", "temperature_k = [-5.0,", "temperature_k must be above 0 K"),
        ("values = [10.0, 30.0, 20.0]", "values = [10.0, true, 20.0]", "point must be a number"),
        ("values = [10.0, 30.0, 20.0]", 'values = [10.0, "30", 20.0]', "point must be a number"),
        ('max = 1100.0, unit = "K"', 'max = 1100.0, unit = "s"', "'s' differs from unit 'K'"),
        (
            'element = "C"',
            'element = "C"\nat_temperature_k = 1000.0',
            "composition does not take the qualifier 'at_temperature_k'",
        ),
        (
            'property = "composition"\nelement = "C"',
            'property = "solid_fraction"\nbasis = "mass"',
            "solid_fraction is a table over temperature",
        ),
        (
            'property = "thermal_conductivity_w_per_m_k"\nunit = "W/(m*K)"',
            'property = "latent_heat_j_per_kg"\nunit = "J/kg"',
            "latent_heat_j_per_kg is a scalar",
        ),
        ('family = "cast_steel"', 'family = "cast_steel"\nbinder = "x"', "binder applies only to"),
        (
            'description = "Fictitious alloy',
            'colour = "red"\ndescription = "Fictitious alloy',
            "Extra",
        ),
    ],
)
def test_invalid_entries_are_rejected(tmp_path: Path, old: str, new: str, message: str) -> None:
    path = write(tmp_path, "a.toml", replace(ALLOY, old, new))
    with pytest.raises(MaterialLoadError, match=message):
        load_material_file(path)


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        (
            "value = 1000.0",
            "value = 1200.0",
            "properties.0: value 1200.0 is outside its own valid_range [900.0, 1100.0] K",
        ),
        (
            "value = 0.002",
            "value = 2.0",
            "properties.2: value 2.0 is outside its own valid_range [0.0, 1.0]",
        ),
    ],
    ids=["dimensional", "dimensionless"],
)
def test_value_outside_its_own_range_message(
    tmp_path: Path, old: str, new: str, message: str
) -> None:
    # The range is written by ValidityRange.format_bounds, without the unit "1" (issue #509).
    path = write(tmp_path, "a.toml", replace(ALLOY, old, new))
    with pytest.raises(MaterialLoadError) as caught:
        load_material_file(path)
    assert str(caught.value).endswith(message)


def test_scalar_and_table_forms_are_enforced(tmp_path: Path) -> None:
    as_table = replace(
        ALLOY, '[[properties]]\nproperty = "liquidus', '[[tables]]\nproperty = "liquidus'
    )
    with pytest.raises(MaterialLoadError):
        load_material_file(write(tmp_path, "a.toml", as_table))
    as_scalar = replace(
        ALLOY,
        '[[tables]]\nproperty = "thermal_conductivity',
        '[[properties]]\nproperty = "thermal_conductivity',
    )
    with pytest.raises(MaterialLoadError):
        load_material_file(write(tmp_path, "b.toml", as_scalar))


def test_both_thermal_models_are_rejected(tmp_path: Path) -> None:
    enthalpy = """
[[tables]]
property = "enthalpy_j_per_kg"
unit = "J/kg"
temperature_k = [300.0, 1100.0]
values = [0.0, 1.0]
description = "Fictitious."
confidence = "low"
origin = "default"
reason = "fictitious"
source = { bibtex_key = "Fixture2000", page = "3" }
"""
    with pytest.raises(MaterialLoadError, match="not both"):
        load_material_file(write(tmp_path, "a.toml", ALLOY + enthalpy))


def test_enthalpy_model_needs_a_reference_temperature(tmp_path: Path) -> None:
    text = """
id = "example_fictitious_enthalpy_alloy"
kind = "alloy"
family = "other"
description = "Fictitious."
thermal_model = "enthalpy"
{reference}
[[tables]]
property = "enthalpy_j_per_kg"
unit = "J/kg"
temperature_k = [298.15, 1100.0]
values = [0.0, 1.0]
description = "Fictitious."
confidence = "low"
origin = "default"
reason = "fictitious"
source = {{ bibtex_key = "Fixture2000", page = "3" }}
"""
    with pytest.raises(MaterialLoadError, match="reference_temperature_k is required"):
        load_material_file(write(tmp_path, "a.toml", text.format(reference="")))
    ok = load_material_file(
        write(tmp_path, "b.toml", text.format(reference="reference_temperature_k = 298.15"))
    )
    assert ok.reference_temperature_k == 298.15


def test_duplicate_entries_are_rejected(tmp_path: Path) -> None:
    start = ALLOY.index("[[properties]]")
    end = ALLOY.index("[[properties]]", start + 1)
    with pytest.raises(MaterialLoadError, match="more than once"):
        load_material_file(write(tmp_path, "a.toml", ALLOY + ALLOY[start:end]))


def test_carbon_equivalent_without_a_sourced_definition_is_rejected(tmp_path: Path) -> None:
    entry = """
[[properties]]
property = "carbon_equivalent"
definition = "any"
value = 0.5
unit = "1"
description = "Fictitious."
confidence = "low"
origin = "default"
reason = "fictitious"
source = { bibtex_key = "Fixture2000", page = "4" }
valid_range = { min = 0.0, max = 1.0, unit = "1" }
"""
    with pytest.raises(MaterialLoadError, match="none defined yet"):
        load_material_file(write(tmp_path, "a.toml", ALLOY + entry))


CALPHAD_ALLOY = """
id = "example_fictitious_calphad_alloy"
kind = "alloy"
family = "{family}"
description = "Fictitious."

[[properties]]
property = "liquidus_temperature_k"
value = 1000.0
unit = "K"
description = "Fictitious."
confidence = "{confidence}"
origin = "calphad"
software = "fictitious"
software_version = "0"
database = "fictitious"
database_version = "0"
license = "fictitious"
composition_reference = "fixture"
valid_range = {{ min = 900.0, max = 1100.0, unit = "K" }}
"""


@pytest.mark.parametrize("family", ["gray_iron", "ductile_iron"])
def test_calphad_values_for_graphitic_irons_are_low_confidence(tmp_path: Path, family: str) -> None:
    def calphad(confidence: str) -> str:
        return CALPHAD_ALLOY.format(family=family, confidence=confidence)

    with pytest.raises(MaterialLoadError, match="low confidence"):
        load_material_file(write(tmp_path, "a.toml", calphad("medium")))
    load_material_file(write(tmp_path, "b.toml", calphad("low")))

    # The limit is for CALPHAD only: a published value keeps its confidence.
    published = replace(
        calphad("medium"),
        'origin = "calphad"',
        'origin = "literature"\nsource = { bibtex_key = "Fixture2000", page = "1" }',
    )
    iron = load_material_file(write(tmp_path, "c.toml", published))
    assert iron.properties[0].confidence is Confidence.MEDIUM


def test_calphad_values_for_a_steel_are_at_most_medium_confidence(tmp_path: Path) -> None:
    # cast_steel is not a graphitic iron, so only the ceiling of the CALPHAD origin applies.
    medium = CALPHAD_ALLOY.format(family="cast_steel", confidence="medium")
    load_material_file(write(tmp_path, "a.toml", medium))
    high = CALPHAD_ALLOY.format(family="cast_steel", confidence="high")
    with pytest.raises(MaterialLoadError, match="above the ceiling 'medium' for origin 'calphad'"):
        load_material_file(write(tmp_path, "b.toml", high))


def test_property_must_apply_to_the_kind(tmp_path: Path) -> None:
    mold = """
id = "example_fictitious_sand"
kind = "mold"
binder = "fictitious binder"
description = "Fictitious."

[[properties]]
property = "liquidus_temperature_k"
value = 1000.0
unit = "K"
description = "Fictitious."
confidence = "low"
origin = "default"
reason = "fictitious"
source = { bibtex_key = "Fixture2000", page = "5" }
valid_range = { min = 900.0, max = 1100.0, unit = "K" }
"""
    with pytest.raises(MaterialLoadError, match="does not apply to a mold"):
        load_material_file(write(tmp_path, "a.toml", mold))


def test_interface_needs_its_pair(tmp_path: Path) -> None:
    text = """
id = "example_fictitious_interface"
kind = "interface"
description = "Fictitious."
{pair}
[[properties]]
property = "heat_transfer_coefficient_w_per_m2_k"
value = 100.0
unit = "W/(m2*K)"
description = "Fictitious, a calibrated parameter."
confidence = "low"
origin = "default"
reason = "fictitious"
source = {{ bibtex_key = "Fixture2000", page = "6" }}
valid_range = {{ min = 0.0, max = 1000.0, unit = "W/(m2*K)" }}
"""
    with pytest.raises(MaterialLoadError, match="alloy_id and mold_id"):
        load_material_file(write(tmp_path, "a.toml", text.format(pair="")))
    pair = 'alloy_id = "example_fictitious_alloy"\nmold_id = "example_fictitious_sand"'
    loaded = load_material_file(write(tmp_path, "b.toml", text.format(pair=pair)))
    assert loaded.alloy_id == "example_fictitious_alloy"


# User layer: overrides one property of the public material and adds a new material.
USER_OVERRIDE = """
id = "example_fictitious_alloy"
kind = "alloy"
family = "cast_steel"
description = "Foundry measurements of the fictitious alloy."
thermal_model = "cp_latent"

[[properties]]
property = "liquidus_temperature_k"
value = 990.0
unit = "K"
description = "Fictitious foundry measurement."
confidence = "high"
origin = "foundry_measurement"
method = "fictitious"
instrument = "fictitious"
date = "2026-02-01"
sample_reference = "fixture melt"
valid_range = { min = 900.0, max = 1100.0, unit = "K" }
"""


def test_user_layer_overrides_per_property(tmp_path: Path) -> None:
    public = tmp_path / "public"
    user = tmp_path / "user"
    write(public, ALLOY_FILE, ALLOY)
    write(user, ALLOY_FILE, USER_OVERRIDE)
    alloy = load_materials(public, user)["example_fictitious_alloy"]

    liquidus = alloy.find("liquidus_temperature_k")
    assert liquidus is not None
    assert liquidus.layer is Layer.USER
    assert liquidus.path == user / ALLOY_FILE
    assert liquidus.overridden is not None
    assert liquidus.overridden.origin is Origin.LITERATURE
    assert alloy.scalar("liquidus_temperature_k").value == 990.0

    density = alloy.find("density_liquid_kg_per_m3", at_temperature_k=1000.0)
    assert density is not None
    assert density.layer is Layer.PUBLIC
    assert density.overridden is None
    assert alloy.confidence() is Confidence.LOW


def test_user_layer_may_add_materials(tmp_path: Path) -> None:
    public = tmp_path / "public"
    public.mkdir()
    user = tmp_path / "user"
    write(user, ALLOY_FILE, USER_OVERRIDE)
    registry = load_materials(public, user)
    assert list(registry) == ["example_fictitious_alloy"]
    assert registry["example_fictitious_alloy"].find("liquidus_temperature_k") is not None


def test_user_layer_may_not_change_identity(tmp_path: Path) -> None:
    public = tmp_path / "public"
    user = tmp_path / "user"
    write(public, ALLOY_FILE, ALLOY)
    write(user, ALLOY_FILE, replace(USER_OVERRIDE, '"cast_steel"', '"aluminum"'))
    with pytest.raises(MaterialLoadError, match="family"):
        load_materials(public, user)


INTERFACE = """
id = "example_fictitious_interface"
kind = "interface"
alloy_id = "example_fictitious_alloy"
mold_id = "example_fictitious_sand"
description = "Fictitious."
{entry}
property = "heat_transfer_coefficient_w_per_m2_k"
unit = "W/(m2*K)"
description = "Fictitious, a calibrated parameter."
confidence = "low"
origin = "default"
reason = "fictitious"
source = {{ bibtex_key = "Fixture2000", page = "6" }}
{values}
"""


def test_user_layer_keeps_the_form_of_an_entry(tmp_path: Path) -> None:
    public = tmp_path / "public"
    user = tmp_path / "user"
    scalar = 'value = 100.0\nvalid_range = {{ min = 0.0, max = 1000.0, unit = "W/(m2*K)" }}'
    table = "temperature_k = [300.0, 1100.0]\nvalues = [100.0, 200.0]"
    write(public, INTERFACE_FILE, INTERFACE.format(entry="[[properties]]", values=scalar.format()))
    write(user, INTERFACE_FILE, INTERFACE.format(entry="[[tables]]", values=table))
    load_material_file(user / INTERFACE_FILE)  # valid on its own
    with pytest.raises(MaterialLoadError, match="must stay one"):
        load_materials(public, user)


def test_file_name_must_be_the_material_id(tmp_path: Path) -> None:
    # A file named after its id also makes ids unique within a layer.
    write(tmp_path, "b.toml", ALLOY)
    with pytest.raises(MaterialLoadError, match=r"must be named 'example_fictitious_alloy\.toml'"):
        load_materials(tmp_path)
    assert material_file_name("example_fictitious_alloy") == ALLOY_FILE


def test_missing_directory_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(MaterialLoadError, match="does not exist"):
        load_materials(tmp_path / "missing")


def test_a_file_in_place_of_a_layer_directory_is_an_error(tmp_path: Path) -> None:
    file = write(tmp_path, ALLOY_FILE, ALLOY)
    expected = f"{file}: materials path is not a directory"
    with pytest.raises(MaterialLoadError) as public_error:
        load_materials(file)
    assert str(public_error.value) == expected
    with pytest.raises(MaterialLoadError) as user_error:
        load_materials(tmp_path, file)
    assert str(user_error.value) == expected


def test_invalid_toml_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(MaterialLoadError, match="invalid TOML"):
        load_material_file(write(tmp_path, "a.toml", "id = "))


def test_a_material_needs_data(tmp_path: Path) -> None:
    empty = ALLOY[: ALLOY.index("[[properties]]")]
    with pytest.raises(MaterialLoadError, match="at least one property"):
        load_material_file(
            write(tmp_path, "a.toml", empty.replace('thermal_model = "cp_latent"', ""))
        )


# Review of PR #105: the material-level fields of a material defined in both layers.
ENTHALPY_ALLOY = """
id = "example_fictitious_enthalpy_alloy"
kind = "alloy"
family = "other"
description = "{description}"
thermal_model = "enthalpy"
reference_temperature_k = {reference}
{table}
"""
ENTHALPY_TABLE = """
[[tables]]
property = "enthalpy_j_per_kg"
unit = "J/kg"
temperature_k = [{start}, 1100.0]
values = [0.0, 1.0]
description = "Fictitious."
confidence = "low"
origin = "default"
reason = "fictitious"
source = {{ bibtex_key = "Fixture2000", page = "3" }}
"""
LIQUIDUS = """
[[properties]]
property = "liquidus_temperature_k"
value = 1000.0
unit = "K"
description = "Fictitious."
confidence = "low"
origin = "default"
reason = "fictitious"
source = { bibtex_key = "Fixture2000", page = "1" }
valid_range = { min = 900.0, max = 1100.0, unit = "K" }
"""
ENTHALPY_FILE = "example_fictitious_enthalpy_alloy.toml"


def enthalpy_alloy(*, description: str, reference: float, table: str) -> str:
    return ENTHALPY_ALLOY.format(description=description, reference=reference, table=table)


def test_user_reference_temperature_comes_with_its_enthalpy_table(tmp_path: Path) -> None:
    public = tmp_path / "public"
    user = tmp_path / "user"
    public_table = ENTHALPY_TABLE.format(start=300.0)
    user_table = ENTHALPY_TABLE.format(start=500.0)
    write(
        public, ENTHALPY_FILE, enthalpy_alloy(description="P.", reference=300.0, table=public_table)
    )
    write(user, ENTHALPY_FILE, enthalpy_alloy(description="U.", reference=500.0, table=user_table))
    alloy = load_materials(public, user)["example_fictitious_enthalpy_alloy"]
    enthalpy = alloy.find("enthalpy_j_per_kg")
    assert enthalpy is not None
    assert enthalpy.layer is Layer.USER
    # The user table is written against 500 K: the merged material must say so.
    assert alloy.material.reference_temperature_k == 500.0


def test_user_reference_temperature_without_its_table_is_an_error(tmp_path: Path) -> None:
    public = tmp_path / "public"
    user = tmp_path / "user"
    public_table = ENTHALPY_TABLE.format(start=300.0)
    write(
        public, ENTHALPY_FILE, enthalpy_alloy(description="P.", reference=300.0, table=public_table)
    )
    # The user layer overrides only the liquidus but states another reference temperature:
    # the public enthalpy table would be read against it.
    write(user, ENTHALPY_FILE, enthalpy_alloy(description="U.", reference=500.0, table=LIQUIDUS))
    with pytest.raises(MaterialLoadError, match=r"reference_temperature_k = 500\.0 differs"):
        load_materials(public, user)

    write(user, ENTHALPY_FILE, enthalpy_alloy(description="U.", reference=300.0, table=LIQUIDUS))
    alloy = load_materials(public, user)["example_fictitious_enthalpy_alloy"]
    assert alloy.material.reference_temperature_k == 300.0
    assert alloy.scalar("liquidus_temperature_k").value == 1000.0


def test_user_descriptive_fields_replace_the_public_ones(tmp_path: Path) -> None:
    public = tmp_path / "public"
    user = tmp_path / "user"
    write(public, ALLOY_FILE, ALLOY)
    write(user, ALLOY_FILE, USER_OVERRIDE)
    merged = load_materials(public, user)["example_fictitious_alloy"].material
    assert merged.description == "Foundry measurements of the fictitious alloy."
    # Fields the user layer leaves out keep the public values.
    assert merged.designation == "FICTITIOUS-1"
    assert merged.standard == "none (test fixture)"

    named = replace(
        USER_OVERRIDE,
        'family = "cast_steel"',
        'family = "cast_steel"\ndesignation = "FICTITIOUS-1 (foundry)"\nstandard = "house"',
    )
    write(user, ALLOY_FILE, named)
    merged = load_materials(public, user)["example_fictitious_alloy"].material
    assert (merged.designation, merged.standard) == ("FICTITIOUS-1 (foundry)", "house")


MOLD = """
id = "example_fictitious_sand"
kind = "mold"
description = "{description}"
{binder}

[[properties]]
property = "moisture_mass_fraction"
value = {moisture}
unit = "1"
description = "Fictitious."
confidence = "low"
origin = "default"
reason = "fictitious"
source = {{ bibtex_key = "Fixture2000", page = "7" }}
valid_range = {{ min = 0.0, max = 1.0, unit = "1" }}
"""
MOLD_FILE = "example_fictitious_sand.toml"


def mold(*, description: str, binder: str | None, moisture: float = 0.1) -> str:
    line = "" if binder is None else f'binder = "{binder}"'
    return MOLD.format(description=description, binder=line, moisture=moisture)


def test_user_binder_must_match_the_public_binder(tmp_path: Path) -> None:
    public = tmp_path / "public"
    user = tmp_path / "user"
    write(public, MOLD_FILE, mold(description="Public.", binder="binder A"))
    # The moisture stays the public one: another moisture needs its own id (issue #720).
    write(user, MOLD_FILE, mold(description="User.", binder="binder B"))
    with pytest.raises(MaterialLoadError, match="binder = 'binder B' differs"):
        load_materials(public, user)

    write(user, MOLD_FILE, mold(description="User.", binder=None))
    sand = load_materials(public, user)["example_fictitious_sand"]
    assert sand.material.binder == "binder A"
    assert sand.material.description == "User."
    assert sand.scalar("moisture_mass_fraction").value == 0.1

    write(public, MOLD_FILE, mold(description="Public.", binder=None))
    write(user, MOLD_FILE, mold(description="User.", binder="binder B"))
    assert load_materials(public, user)["example_fictitious_sand"].material.binder == "binder B"


HTC_SCALAR = 'value = 100.0\nvalid_range = {{ min = 50.0, max = 1000.0, unit = "W/(m2*K)" }}'


def interface(material_id: str = "example_fictitious_interface") -> str:
    text = INTERFACE.format(entry="[[properties]]", values=HTC_SCALAR.format())
    return text.replace("example_fictitious_interface", material_id)


def test_scalar_of_either_form_ignores_any_valid_temperature(tmp_path: Path) -> None:
    write(tmp_path, ALLOY_FILE, ALLOY)
    write(tmp_path, MOLD_FILE, mold(description="Fictitious.", binder=None))
    write(tmp_path, INTERFACE_FILE, interface())
    pair = load_materials(tmp_path)["example_fictitious_interface"]
    prop = "heat_transfer_coefficient_w_per_m2_k"
    # Documented behavior: any finite temperature above 0 K returns the scalar unchanged; its
    # valid_range (50 to 1000 W/(m2*K) here) bounds the value, never the temperature. A
    # temperature that is not finite or not above 0 K is covered by
    # test_scalar_of_either_form_rejects_an_impossible_temperature.
    for temperature_k in (1.0, 700.0, 1.0e6):
        result = pair.at_temperature(prop, temperature_k)
        assert (result.value, result.unit) == (100.0, "W/(m2*K)")
        assert WarningCode.OUT_OF_RANGE not in [w.code for w in result.warnings]


def test_interface_pair_must_be_loaded_materials_of_the_right_kind(tmp_path: Path) -> None:
    public = tmp_path / "public"
    write(public, INTERFACE_FILE, interface())
    write(public, ALLOY_FILE, ALLOY)
    with pytest.raises(MaterialLoadError, match="mold_id 'example_fictitious_sand' is not a"):
        load_materials(public)

    # A material with the mold's id that is an alloy is the wrong kind.
    write(
        public,
        MOLD_FILE,
        replace(ALLOY, '"example_fictitious_alloy"', '"example_fictitious_sand"'),
    )
    with pytest.raises(MaterialLoadError, match="is of kind 'alloy', not 'mold'"):
        load_materials(public)

    write(public, MOLD_FILE, mold(description="Fictitious.", binder=None))
    assert "example_fictitious_interface" in load_materials(public)

    # The pair may come from the other layer.
    user = tmp_path / "user"
    other = "example_fictitious_other_interface"
    write(user, f"{other}.toml", interface(other))
    assert other in load_materials(public, user)


@pytest.mark.parametrize(
    "date",
    [
        '"2026-02-30"',
        '"01.02.2026"',
        '"2026-1-1"',
        '"20260101"',
        '"2026-W01-1"',
        "2026-01-01T10:00:00",
    ],
)
def test_date_must_be_an_iso_calendar_date(tmp_path: Path, date: str) -> None:
    text = replace(ALLOY, 'date = "2026-01-01"\nsample', f"date = {date}\nsample")
    with pytest.raises(MaterialLoadError, match="date"):
        load_material_file(write(tmp_path, "a.toml", text))


def test_toml_local_date_is_accepted(tmp_path: Path) -> None:
    text = replace(ALLOY, 'date = "2026-01-01"\nsample', "date = 2026-01-31\nsample")
    material = load_material_file(write(tmp_path, "a.toml", text))
    assert material.properties[2].date == "2026-01-31"


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ("value = 0.002", "value = 1.5", "composition must be from 0 to 1, not 1.5"),
        ("value = 0.002", "value = 1.001", "composition must be from 0 to 1, not 1.001"),
        ("values = [1.0, 0.0]", "values = [1.2, 0.0]", "solid_fraction must be from 0 to 1"),
        (
            "values = [10.0, 30.0, 20.0]",
            "values = [10.0, -30.0, 20.0]",
            "thermal_conductivity_w_per_m_k must be above 0",
        ),
    ],
)
def test_values_outside_their_domain_are_rejected(
    tmp_path: Path, old: str, new: str, message: str
) -> None:
    # Widen the composition's own valid_range, so only the domain check can reject 1.5.
    fraction_range = 'valid_range = { min = 0.0, max = 1.0, unit = "1" }'
    wide_range = 'valid_range = { min = 0.0, max = 2.0, unit = "1" }'
    text = replace(replace(ALLOY, fraction_range, wide_range), old, new)
    with pytest.raises(MaterialLoadError, match=message):
        load_material_file(write(tmp_path, "a.toml", text))


def test_a_positive_value_below_one_is_accepted(tmp_path: Path) -> None:
    # A viscosity in Pa*s is well below 1: the domain starts at 0, not at 1.
    viscosity = replace(LIQUIDUS, "liquidus_temperature_k", "liquid_dynamic_viscosity_pa_s")
    viscosity = replace(viscosity, "value = 1000.0", "value = 0.005").replace('"K"', '"Pa*s"')
    viscosity = replace(viscosity, "min = 900.0, max = 1100.0", "min = 0.001, max = 0.01")
    material = load_material_file(write(tmp_path, "a.toml", ALLOY + viscosity))
    assert material.properties[-1].value == 0.005


HEADER = """
id = "example_fictitious_alloy"
kind = "alloy"
family = "cast_steel"
description = "Fictitious."
{model}
"""


def test_an_infinite_value_is_rejected_even_in_an_open_range(tmp_path: Path) -> None:
    # Infinity lies inside [900, inf] and above 0, so only the finiteness check can reject it.
    text = replace(LIQUIDUS, "value = 1000.0", "value = inf")
    text = replace(text, "max = 1100.0", "max = inf")
    with pytest.raises(MaterialLoadError, match="value must be finite"):
        load_material_file(write(tmp_path, "a.toml", HEADER.format(model="") + text))


def test_solidus_above_liquidus_is_rejected(tmp_path: Path) -> None:
    solidus = replace(LIQUIDUS, "liquidus_temperature_k", "solidus_temperature_k")
    above = replace(solidus, "value = 1000.0", "value = 1050.0")
    with pytest.raises(MaterialLoadError, match=r"solidus_temperature_k 1050\.0 K is above"):
        load_material_file(write(tmp_path, "a.toml", ALLOY + above))
    # Equal is allowed: a pure metal or a eutectic freezes at one temperature.
    load_material_file(write(tmp_path, "b.toml", ALLOY + solidus))


def test_user_layer_cannot_put_the_solidus_above_the_public_liquidus(tmp_path: Path) -> None:
    public = tmp_path / "public"
    user = tmp_path / "user"
    write(public, ALLOY_FILE, ALLOY)
    solidus = replace(LIQUIDUS, "liquidus_temperature_k", "solidus_temperature_k")
    header = USER_OVERRIDE[: USER_OVERRIDE.index("[[properties]]")]
    write(user, ALLOY_FILE, header + replace(solidus, "value = 1000.0", "value = 1050.0"))
    with pytest.raises(MaterialLoadError, match="is above liquidus"):
        load_materials(public, user)


# Verifier review of PR #105: enthalpy reference, scalar lookups, unloaded files, strict
# numbers and adding a thermal model in the user layer.
def enthalpy_table(temperatures: str, values: str) -> str:
    table = ENTHALPY_TABLE.format(start=0.0)
    table = replace(table, "temperature_k = [0.0, 1100.0]", f"temperature_k = [{temperatures}]")
    return replace(table, "values = [0.0, 1.0]", f"values = [{values}]")


@pytest.mark.parametrize(
    ("reference", "temperatures", "values", "message"),
    [
        # The reference lies outside the table, so H is never 0 in it.
        (5000.0, "300.0, 1800.0", "7.0e5, 1.0e6", "5000.0 K is not a point of the enthalpy"),
        # The reference is a point of the table, but H is not 0 there.
        (300.0, "300.0, 1800.0", "7.0e5, 1.0e6", "is 700000.0 J/kg at reference_temperature_k"),
        # H(T) must rise: its slope is the specific heat.
        (300.0, "300.0, 700.0, 1800.0", "0.0, -5.0e5, 1.0e6", "must increase strictly"),
        (300.0, "300.0, 700.0, 1800.0", "0.0, 0.0, 1.0e6", "must increase strictly"),
        # A zero between two points is not accepted: the table needs the point itself.
        (500.0, "300.0, 700.0", "-1.0, 1.0", "500.0 K is not a point of the enthalpy"),
    ],
)
def test_enthalpy_table_is_zero_at_its_reference(
    tmp_path: Path, reference: float, temperatures: str, values: str, message: str
) -> None:
    table = enthalpy_table(temperatures, values)
    text = enthalpy_alloy(description="P.", reference=reference, table=table)
    with pytest.raises(MaterialLoadError, match=re.escape(message)):
        load_material_file(write(tmp_path, ENTHALPY_FILE, text))


def test_enthalpy_reference_may_be_any_point_of_the_table(tmp_path: Path) -> None:
    table = enthalpy_table("300.0, 700.0, 1800.0", "-5.0e5, 0.0, 1.0e6")
    text = enthalpy_alloy(description="P.", reference=700.0, table=table)
    assert load_material_file(write(tmp_path, ENTHALPY_FILE, text)).reference_temperature_k == 700


def test_the_reference_is_checked_in_the_enthalpy_table_among_other_tables(tmp_path: Path) -> None:
    # A conductivity table before the enthalpy table: it is not 0 at the reference and need not.
    conductivity = ALLOY[ALLOY.index("[[tables]]") : ALLOY.index('[[tables]]\nproperty = "solid')]
    good = conductivity + ENTHALPY_TABLE.format(start=300.0)
    text = enthalpy_alloy(description="P.", reference=300.0, table=good)
    assert len(load_material_file(write(tmp_path, ENTHALPY_FILE, text)).tables) == 2


@pytest.mark.parametrize("reference", ["0.0", "-5.0", "inf", "nan"])
def test_reference_temperature_must_be_finite_and_above_absolute_zero(
    tmp_path: Path, reference: str
) -> None:
    # Without an enthalpy table there is no point that the reference would have to match.
    text = ENTHALPY_ALLOY.format(description="P.", reference=reference, table=LIQUIDUS)
    with pytest.raises(MaterialLoadError, match="must be a finite temperature above 0 K"):
        load_material_file(write(tmp_path, ENTHALPY_FILE, text))


@pytest.mark.parametrize(
    ("model", "message"),
    [
        ("", "thermal properties need thermal_model"),
        ('thermal_model = "cp_latent"', "'cp_latent' does not take an enthalpy table"),
    ],
)
def test_an_enthalpy_table_needs_the_enthalpy_model(
    tmp_path: Path, model: str, message: str
) -> None:
    text = HEADER.format(model=model) + ENTHALPY_TABLE.format(start=300.0)
    with pytest.raises(MaterialLoadError, match=message):
        load_material_file(write(tmp_path, "a.toml", text))


def test_a_latent_heat_belongs_to_the_cp_latent_model(tmp_path: Path) -> None:
    latent = replace(LIQUIDUS, "liquidus_temperature_k", "latent_heat_j_per_kg")
    latent = replace(latent, 'unit = "K"', 'unit = "J/kg"')
    latent = replace(latent, 'max = 1100.0, unit = "K"', 'max = 1100.0, unit = "J/kg"')
    with pytest.raises(MaterialLoadError, match="thermal properties need thermal_model"):
        load_material_file(write(tmp_path, "a.toml", HEADER.format(model="") + latent))
    # Next to an enthalpy table it would be counted twice.
    table = ENTHALPY_TABLE.format(start=300.0) + latent
    text = enthalpy_alloy(description="P.", reference=300.0, table=table)
    with pytest.raises(MaterialLoadError, match="not both"):
        load_material_file(write(tmp_path, ENTHALPY_FILE, text))


def test_the_enthalpy_model_takes_no_specific_heat(tmp_path: Path) -> None:
    text = replace(
        USER_SPECIFIC_HEAT,
        'thermal_model = "cp_latent"',
        'thermal_model = "enthalpy"\nreference_temperature_k = 300.0',
    )
    with pytest.raises(MaterialLoadError, match="'enthalpy' does not take specific heat"):
        load_material_file(write(tmp_path, "a.toml", text))


def test_user_enthalpy_table_must_be_zero_at_the_merged_reference(tmp_path: Path) -> None:
    public = tmp_path / "public"
    user = tmp_path / "user"
    public_table = ENTHALPY_TABLE.format(start=300.0)
    write(
        public, ENTHALPY_FILE, enthalpy_alloy(description="P.", reference=300.0, table=public_table)
    )
    # The user keeps the public reference but writes its table against H(500 K) = 0.
    user_table = ENTHALPY_TABLE.format(start=500.0)
    write(user, ENTHALPY_FILE, enthalpy_alloy(description="U.", reference=300.0, table=user_table))
    with pytest.raises(MaterialLoadError, match=r"300\.0 K is not a point of the enthalpy"):
        load_materials(public, user)


def test_at_temperature_refuses_scalar_properties(tmp_path: Path) -> None:
    write(tmp_path, ALLOY_FILE, ALLOY)
    alloy = load_materials(tmp_path)["example_fictitious_alloy"]
    # A density pinned to 1000 K must not answer for 1800 K.
    with pytest.raises(KeyError, match="is a scalar, not a table over temperature"):
        alloy.at_temperature("density_liquid_kg_per_m3", 1800.0, at_temperature_k=1000.0)
    with pytest.raises(KeyError, match="use scalar"):
        alloy.at_temperature("liquidus_temperature_k", float("nan"))
    assert alloy.scalar("density_liquid_kg_per_m3", at_temperature_k=1000.0).value == 5000.0


@pytest.mark.parametrize("name", ["sub/example_fictitious_alloy.toml", "EXAMPLE.TOML", "a.Toml"])
def test_files_that_would_not_load_are_errors(tmp_path: Path, name: str) -> None:
    public = tmp_path / "public"
    user = tmp_path / "user"
    write(public, ALLOY_FILE, ALLOY)
    write(public, "README.md", "Not material data.\n")
    write(public / "notes", "notes.txt", "Not material data either.\n")
    load_materials(public)  # other files and folders without TOML are fine

    # The user believes this overrides the public liquidus, but the loader would not read it.
    override = replace(USER_OVERRIDE, "value = 990.0", "value = 995.0")
    folder, _, file_name = name.rpartition("/")
    write(user / folder, file_name, override)
    with pytest.raises(MaterialLoadError, match="looks like material data but is not"):
        load_materials(public, user)


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ("at_temperature_k = 1000.0", "at_temperature_k = true", "at_temperature_k must be a"),
        ("at_temperature_k = 1000.0", 'at_temperature_k = "1000"', "at_temperature_k must be a"),
        ("valid_range = { min = 900.0", 'valid_range = { min = "900"', "valid_range min must be"),
        ('max = 1100.0, unit = "K" }', 'max = false, unit = "K" }', "valid_range max must be"),
    ],
)
def test_numbers_are_never_coerced(tmp_path: Path, old: str, new: str, message: str) -> None:
    with pytest.raises(MaterialLoadError, match=message):
        load_material_file(write(tmp_path, "a.toml", replace(ALLOY, old, new)))


@pytest.mark.parametrize("reference", ["true", '"300.0"'])
def test_reference_temperature_must_be_a_number(tmp_path: Path, reference: str) -> None:
    table = ENTHALPY_TABLE.format(start=1.0 if reference == "true" else 300.0)
    text = ENTHALPY_ALLOY.format(description="P.", reference=reference, table=table)
    with pytest.raises(MaterialLoadError, match="reference_temperature_k must be a number"):
        load_material_file(write(tmp_path, ENTHALPY_FILE, text))


PLAIN_ALLOY = (
    """
id = "example_fictitious_alloy"
kind = "alloy"
family = "cast_steel"
description = "Fictitious alloy without thermal data."
"""
    + LIQUIDUS
)
USER_SPECIFIC_HEAT = """
id = "example_fictitious_alloy"
kind = "alloy"
family = "cast_steel"
description = "Foundry measurements of the fictitious alloy."
thermal_model = "cp_latent"

[[tables]]
property = "specific_heat_j_per_kg_k"
unit = "J/(kg*K)"
temperature_k = [300.0, 1100.0]
values = [500.0, 700.0]
description = "Fictitious laboratory measurement."
confidence = "high"
origin = "lab_measurement"
method = "fictitious"
laboratory = "fictitious"
instrument = "fictitious"
date = "2026-01-01"
"""


def test_user_layer_may_add_a_thermal_model(tmp_path: Path) -> None:
    public = tmp_path / "public"
    user = tmp_path / "user"
    write(public, ALLOY_FILE, PLAIN_ALLOY)
    write(user, ALLOY_FILE, USER_SPECIFIC_HEAT)
    alloy = load_materials(public, user)["example_fictitious_alloy"]
    assert alloy.material.thermal_model == "cp_latent"
    assert alloy.at_temperature("specific_heat_j_per_kg_k", 700.0).value == 600.0
    assert alloy.scalar("liquidus_temperature_k").value == 1000.0


def test_user_layer_may_leave_the_thermal_model_out(tmp_path: Path) -> None:
    public = tmp_path / "public"
    user = tmp_path / "user"
    write(public, ALLOY_FILE, ALLOY)
    write(user, ALLOY_FILE, replace(USER_OVERRIDE, 'thermal_model = "cp_latent"\n', ""))
    alloy = load_materials(public, user)["example_fictitious_alloy"]
    assert alloy.material.thermal_model == "cp_latent"
    assert alloy.scalar("liquidus_temperature_k").value == 990.0

    # The public enthalpy alloy keeps its reference when the user layer omits the model.
    public_table = ENTHALPY_TABLE.format(start=300.0)
    write(
        public, ENTHALPY_FILE, enthalpy_alloy(description="P.", reference=300.0, table=public_table)
    )
    plain = replace(
        PLAIN_ALLOY, '"example_fictitious_alloy"', '"example_fictitious_enthalpy_alloy"'
    )
    write(user, ENTHALPY_FILE, replace(plain, 'family = "cast_steel"', 'family = "other"'))
    merged = load_materials(public, user)["example_fictitious_enthalpy_alloy"].material
    assert (merged.thermal_model, merged.reference_temperature_k) == ("enthalpy", 300.0)


def test_user_layer_may_not_switch_the_thermal_model(tmp_path: Path) -> None:
    public = tmp_path / "public"
    user = tmp_path / "user"
    write(public, ALLOY_FILE, ALLOY)
    header = replace(
        USER_OVERRIDE[: USER_OVERRIDE.index("[[properties]]")],
        'thermal_model = "cp_latent"',
        'thermal_model = "enthalpy"\nreference_temperature_k = 300.0',
    )
    write(user, ALLOY_FILE, header + ENTHALPY_TABLE.format(start=300.0))
    with pytest.raises(MaterialLoadError) as raised:
        load_materials(public, user)
    message = raised.value.message
    assert "thermal_model = 'enthalpy' differs from the public layer ('cp_latent'" in message
    assert "leave thermal_model out to keep the public one" in message
    assert "<ThermalModel" not in message


# ---------------------------------------------------------------------------
# ADR 0017 origins in material data
# ---------------------------------------------------------------------------

VENDOR_FIELDS = (
    'origin = "vendor_document"\nmanufacturer = "Fictitious Sleeves Ltd"\n'
    'document_title = "Fictitious catalog"\ndocument_version = "edition 0"\n'
    'source = { bibtex_key = "Fixture2000", page = "8" }'
)
VENDOR_MOLD = replace(
    mold(description="Fictitious sleeve material.", binder=None),
    'origin = "default"\nreason = "fictitious"\n'
    'source = { bibtex_key = "Fixture2000", page = "7" }',
    VENDOR_FIELDS,
)


def test_vendor_document_is_accepted_for_a_mold_material(tmp_path: Path) -> None:
    sleeve = load_material_file(write(tmp_path, MOLD_FILE, VENDOR_MOLD))
    entry = sleeve.properties[0]
    assert entry.origin is Origin.VENDOR_DOCUMENT
    assert entry.manufacturer == "Fictitious Sleeves Ltd"
    dated = replace(VENDOR_MOLD, 'document_version = "edition 0"', 'date = "2026-01-01"')
    assert load_material_file(write(tmp_path, MOLD_FILE, dated)).properties[0].date == (
        "2026-01-01"
    )


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ('manufacturer = "Fictitious Sleeves Ltd"\n', "", "needs 'manufacturer'"),
        ('document_title = "Fictitious catalog"\n', "", "needs 'document_title'"),
        ('document_version = "edition 0"\n', "", "needs 'document_version or date'"),
        ('source = { bibtex_key = "Fixture2000", page = "8" }', "", "needs 'source'"),
        ('confidence = "low"', 'confidence = "high"', "above the ceiling 'medium'"),
        ('manufacturer = "Fictitious Sleeves Ltd"', 'manufacturer = " "', "must not be blank"),
    ],
)
def test_vendor_document_needs_its_metadata(
    tmp_path: Path, old: str, new: str, message: str
) -> None:
    with pytest.raises(MaterialLoadError, match=re.escape(message)):
        load_material_file(write(tmp_path, MOLD_FILE, replace(VENDOR_MOLD, old, new)))


def test_vendor_document_is_only_for_mold_materials(tmp_path: Path) -> None:
    text = replace(
        ALLOY,
        'origin = "literature"\nsource = { bibtex_key = "Fixture2000", page = "1" }',
        VENDOR_FIELDS,
    )
    with pytest.raises(MaterialLoadError, match="only for mold materials"):
        load_material_file(write(tmp_path, ALLOY_FILE, text))


@pytest.mark.parametrize("origin", ["foundry_calibration", "foundry_practice"])
def test_profile_only_origins_are_rejected_in_material_data(tmp_path: Path, origin: str) -> None:
    text = replace(VENDOR_MOLD, 'origin = "vendor_document"', f'origin = "{origin}"')
    with pytest.raises(MaterialLoadError, match="foundry profile process data"):
        load_material_file(write(tmp_path, MOLD_FILE, text))


def test_new_origins_have_their_ceilings_and_metadata() -> None:
    # medium until a criterion on sample count and spread is set (issue #1056).
    assert CONFIDENCE_CEILINGS[Origin.FOUNDRY_CALIBRATION] is Confidence.MEDIUM
    assert CONFIDENCE_CEILINGS[Origin.VENDOR_DOCUMENT] is Confidence.MEDIUM
    assert CONFIDENCE_CEILINGS[Origin.FOUNDRY_PRACTICE] is Confidence.MEDIUM
    assert set(REQUIRED_METADATA) == set(Origin)
    assert missing_metadata(Origin.FOUNDRY_PRACTICE, lambda name: name == "author") == (
        "date",
        "reason",
    )
    assert missing_metadata(Origin.VENDOR_DOCUMENT, lambda name: name != "date") == ()
    assert (
        set(Origin)
        - {
            Origin.FOUNDRY_CALIBRATION,
            Origin.FOUNDRY_PRACTICE,
        }
        == MATERIAL_ORIGINS
    )


# ---------------------------------------------------------------------------
# Mold specific heat (ADR 0010 section 1) and scalar IHTC temperatures (#717)
# ---------------------------------------------------------------------------

MOLD_SPECIFIC_HEAT = """
[[tables]]
property = "specific_heat_j_per_kg_k"
unit = "J/(kg*K)"
temperature_k = [300.0, 1000.0]
values = [{low}, {high}]
description = "Fictitious."
confidence = "low"
origin = "default"
reason = "fictitious"
source = {{ bibtex_key = "Fixture2000", page = "9" }}
"""


def mold_with_specific_heat(*, low: float = 800.0, high: float = 1100.0) -> str:
    return mold(description="Fictitious.", binder=None) + MOLD_SPECIFIC_HEAT.format(
        low=low, high=high
    )


def test_mold_may_have_a_specific_heat_table(tmp_path: Path) -> None:
    sand = load_material_file(write(tmp_path, MOLD_FILE, mold_with_specific_heat()))
    assert sand.thermal_model is None
    assert [table.prop for table in sand.tables] == ["specific_heat_j_per_kg_k"]
    resolved = load_materials(tmp_path)["example_fictitious_sand"]
    assert resolved.at_temperature("specific_heat_j_per_kg_k", 650.0).value == 950.0


@pytest.mark.parametrize(
    ("field", "message"),
    [
        ('thermal_model = "cp_latent"', "thermal_model applies only to an alloy"),
        ('family = "cast_steel"', "a mold material has no family"),
        (
            "reference_temperature_k = 300.0",
            "required for, and only for, thermal_model 'enthalpy'",
        ),
    ],
)
def test_mold_takes_no_thermal_model_or_reference_temperature(
    tmp_path: Path, field: str, message: str
) -> None:
    with_field = replace(mold_with_specific_heat(), 'kind = "mold"', f'kind = "mold"\n{field}')
    with pytest.raises(MaterialLoadError, match=re.escape(message)):
        load_material_file(write(tmp_path, MOLD_FILE, with_field))


def test_alloy_specific_heat_still_needs_a_thermal_model(tmp_path: Path) -> None:
    text = replace(USER_SPECIFIC_HEAT, 'thermal_model = "cp_latent"\n', "")
    with pytest.raises(MaterialLoadError, match="need thermal_model"):
        load_material_file(write(tmp_path, ALLOY_FILE, text))


def test_user_layer_may_override_a_public_mold_specific_heat(tmp_path: Path) -> None:
    public = tmp_path / "public"
    user = tmp_path / "user"
    write(public, MOLD_FILE, mold_with_specific_heat())
    write(user, MOLD_FILE, mold_with_specific_heat(low=900.0, high=1200.0))
    sand = load_materials(public, user)["example_fictitious_sand"]
    entry = sand.find("specific_heat_j_per_kg_k")
    assert entry is not None
    assert entry.layer is Layer.USER
    assert entry.overridden is not None
    assert sand.at_temperature("specific_heat_j_per_kg_k", 650.0).value == 1050.0


def test_user_layer_may_add_a_specific_heat_table_to_a_public_mold(tmp_path: Path) -> None:
    public = tmp_path / "public"
    user = tmp_path / "user"
    write(public, MOLD_FILE, mold(description="Fictitious.", binder=None))
    write(user, MOLD_FILE, mold_with_specific_heat())
    sand = load_materials(public, user)["example_fictitious_sand"]
    assert sand.material.thermal_model is None
    entry = sand.find("specific_heat_j_per_kg_k")
    assert entry is not None
    assert entry.layer is Layer.USER
    assert entry.overridden is None
    assert sand.at_temperature("specific_heat_j_per_kg_k", 650.0).value == 950.0


@pytest.mark.parametrize(
    ("temperature_k", "code"),
    [
        (float("nan"), WarningCode.NON_FINITE),
        (float("inf"), WarningCode.NON_FINITE),
        (float("-inf"), WarningCode.NON_FINITE),
        (0.0, WarningCode.OUT_OF_RANGE),
        (-5.0, WarningCode.OUT_OF_RANGE),
    ],
)
def test_scalar_of_either_form_rejects_an_impossible_temperature(
    tmp_path: Path, temperature_k: float, code: WarningCode
) -> None:
    write(tmp_path, ALLOY_FILE, ALLOY)
    write(tmp_path, MOLD_FILE, mold(description="Fictitious.", binder=None))
    write(tmp_path, INTERFACE_FILE, interface())
    pair = load_materials(tmp_path)["example_fictitious_interface"]
    prop = "heat_transfer_coefficient_w_per_m2_k"
    result = pair.at_temperature(prop, temperature_k)
    assert result.value is None
    assert result.unit == "W/(m2*K)"
    codes = [w.code for w in result.warnings]
    assert codes[0] is code
    assert WarningCode.LOW_CONFIDENCE in codes  # the entry's provenance warnings stay
    assert result.warnings[0].quantity == f"example_fictitious_interface.{prop}"
    assert "above 0 K" in result.warnings[0].message
    reported_k = result.warnings[0].value
    assert reported_k is not None
    assert reported_k == temperature_k or (math.isnan(reported_k) and math.isnan(temperature_k))
    assert result.source_keys == ("Fixture2000",)


# Issue #720: decisions by the physics owner on overrides, the IHTC, shrinkage, composition
# and CALPHAD. Every value here is fictitious.
SHRINKAGE = """
[[properties]]
property = "solidification_shrinkage"
definition = "{definition}"
value = {value}
unit = "1"
description = "Fictitious."
confidence = "low"
origin = "default"
reason = "fictitious"
source = {{ bibtex_key = "Fixture2000", page = "8" }}
valid_range = {{ min = -10.0, max = 10.0, unit = "1" }}
"""
USER_HEADER = USER_OVERRIDE[: USER_OVERRIDE.index("[[properties]]")]


def shrinkage(*, definition: str = "relative_to_liquid_density", value: float = 0.03) -> str:
    return SHRINKAGE.format(definition=definition, value=value)


def liquid_density(temperature_k: float) -> str:
    start = ALLOY.index('[[properties]]\nproperty = "density_liquid_kg_per_m3"')
    end = ALLOY.index('[[properties]]\nproperty = "composition"')
    entry = ALLOY[start:end]
    return replace(entry, "at_temperature_k = 1000.0", f"at_temperature_k = {temperature_k}")


def test_user_override_at_another_temperature_is_an_error(tmp_path: Path) -> None:
    public = tmp_path / "public"
    user = tmp_path / "user"
    write(public, ALLOY_FILE, ALLOY)
    # The public liquid density is given at 1000 K; a foundry value at 1100 K would leave the
    # public value in use for every rule that asks for 1000 K.
    write(user, ALLOY_FILE, USER_HEADER + liquid_density(1100.0))
    with pytest.raises(MaterialLoadError, match=r"at_temperature_k = 1100\.0") as caught:
        load_materials(public, user)
    assert "at_temperature_k = 1000.0" in str(caught.value)
    assert "new material id" in str(caught.value)

    write(user, ALLOY_FILE, USER_HEADER + liquid_density(1000.0))
    alloy = load_materials(public, user)["example_fictitious_alloy"]
    density = alloy.find("density_liquid_kg_per_m3", at_temperature_k=1000.0)
    assert density is not None
    assert density.layer is Layer.USER
    assert density.overridden is not None


def test_user_override_with_another_shrinkage_definition_is_an_error(tmp_path: Path) -> None:
    public = tmp_path / "public"
    user = tmp_path / "user"
    write(public, ALLOY_FILE, ALLOY + shrinkage())
    write(user, ALLOY_FILE, USER_HEADER + shrinkage(definition="relative_to_solid_density"))
    with pytest.raises(MaterialLoadError, match="definition = 'relative_to_solid_density'"):
        load_materials(public, user)

    write(user, ALLOY_FILE, USER_HEADER + shrinkage(value=0.05))
    alloy = load_materials(public, user)["example_fictitious_alloy"]
    result = alloy.scalar("solidification_shrinkage", definition="relative_to_liquid_density")
    assert result.value == 0.05


def test_user_layer_may_still_add_entries_with_identifying_qualifiers(tmp_path: Path) -> None:
    # An element, a solid fraction basis or a critical liquid fraction convention identifies
    # another entry, so adding one is not an override with another qualifier.
    public = tmp_path / "public"
    user = tmp_path / "user"
    write(public, ALLOY_FILE, ALLOY)
    start = ALLOY.index('[[properties]]\nproperty = "composition"')
    end = ALLOY.index("[[tables]]")
    silicon = replace(ALLOY[start:end], 'element = "C"', 'element = "Si"')
    write(user, ALLOY_FILE, USER_HEADER + silicon)
    alloy = load_materials(public, user)["example_fictitious_alloy"]
    assert alloy.scalar("composition", element="Si").value == 0.002
    assert alloy.scalar("composition", element="C").value == 0.002


BINDER_FRACTION = """
[[properties]]
property = "binder_mass_fraction"
value = {value}
unit = "1"
description = "Fictitious."
confidence = "low"
origin = "default"
reason = "fictitious"
source = {{ bibtex_key = "Fixture2000", page = "9" }}
valid_range = {{ min = 0.0, max = 1.0, unit = "1" }}
"""


@pytest.mark.parametrize("prop", ["moisture_mass_fraction", "binder_mass_fraction"])
def test_user_layer_may_not_change_the_moisture_or_binder_fraction(
    tmp_path: Path, prop: str
) -> None:
    public = tmp_path / "public"
    user = tmp_path / "user"
    binder_line = BINDER_FRACTION.format(value=0.05)
    write(public, MOLD_FILE, mold(description="Public.", binder=None) + binder_line)
    if prop == "moisture_mass_fraction":
        changed = mold(description="User.", binder=None, moisture=0.2)
    else:
        changed = mold(description="User.", binder=None) + BINDER_FRACTION.format(value=0.08)
    write(user, MOLD_FILE, changed)
    with pytest.raises(MaterialLoadError, match=f"{prop} = 0.\\d+ differs") as caught:
        load_materials(public, user)
    assert "needs its own id" in str(caught.value)
    # The user value comes first, the public one in parentheses.
    user_value, public_value = (0.2, 0.1) if prop == "moisture_mass_fraction" else (0.08, 0.05)
    assert f"{prop} = {user_value} differs from the public layer ({public_value}, " in str(
        caught.value
    )

    # Repeating the public value unchanged is not a change.
    write(user, MOLD_FILE, mold(description="User.", binder=None) + binder_line)
    sand = load_materials(public, user)["example_fictitious_sand"]
    assert sand.scalar("moisture_mass_fraction").value == 0.1
    assert sand.scalar("binder_mass_fraction").value == 0.05


def ihtc(*, origin_fields: str, confidence: str) -> str:
    text = interface()
    text = replace(text, 'confidence = "low"', f'confidence = "{confidence}"')
    return replace(text, 'origin = "default"\nreason = "fictitious"', origin_fields)


LITERATURE_IHTC = 'origin = "literature"'
MEASURED_IHTC = (
    'origin = "foundry_measurement"\nmethod = "fictitious"\ninstrument = "fictitious"\n'
    'date = "2026-01-01"\nsample_reference = "fixture"'
)


@pytest.mark.parametrize("confidence", ["medium", "high"])
def test_literature_ihtc_is_capped_at_low_confidence(tmp_path: Path, confidence: str) -> None:
    text = ihtc(origin_fields=LITERATURE_IHTC, confidence=confidence)
    with pytest.raises(MaterialLoadError, match="above the ceiling 'low'") as caught:
        load_material_file(write(tmp_path, INTERFACE_FILE, text))
    assert "heat_transfer_coefficient_w_per_m2_k" in str(caught.value)
    ceiling = PROPERTY_CONFIDENCE_CEILINGS[
        ("heat_transfer_coefficient_w_per_m2_k", Origin.LITERATURE)
    ]
    assert ceiling is Confidence.LOW


def test_literature_ihtc_at_low_confidence_loads_with_a_warning(tmp_path: Path) -> None:
    write(tmp_path, ALLOY_FILE, ALLOY)
    write(tmp_path, MOLD_FILE, mold(description="Fictitious.", binder=None))
    write(tmp_path, INTERFACE_FILE, ihtc(origin_fields=LITERATURE_IHTC, confidence="low"))
    pair = load_materials(tmp_path)["example_fictitious_interface"]
    result = pair.at_temperature("heat_transfer_coefficient_w_per_m2_k", 700.0)
    assert result.value == 100.0
    assert [w.code for w in result.warnings] == [WarningCode.LOW_CONFIDENCE]


def test_ihtc_measured_by_the_foundry_keeps_its_ceiling(tmp_path: Path) -> None:
    text = ihtc(origin_fields=MEASURED_IHTC, confidence="high")
    material = load_material_file(write(tmp_path, INTERFACE_FILE, text))
    assert material.properties[0].confidence is Confidence.HIGH


@pytest.mark.parametrize("definition", ["relative_to_liquid_density", "relative_to_solid_density"])
@pytest.mark.parametrize("value", [3.0, 1.0, -0.01])
def test_shrinkage_outside_zero_to_one_is_rejected(
    tmp_path: Path, definition: str, value: float
) -> None:
    # 3.0 is a value typed in percent; a negative shrinkage (expansion) needs its own decision.
    text = ALLOY + shrinkage(definition=definition, value=value)
    with pytest.raises(MaterialLoadError, match="solidification_shrinkage must be from 0"):
        load_material_file(write(tmp_path, "a.toml", text))


@pytest.mark.parametrize("value", [0.0, 0.03, 0.999])
def test_shrinkage_from_zero_to_below_one_loads(tmp_path: Path, value: float) -> None:
    for definition in ("relative_to_liquid_density", "relative_to_solid_density"):
        text = ALLOY + shrinkage(definition=definition, value=value)
        material = load_material_file(write(tmp_path, "a.toml", text))
        assert material.properties[-1].value == value


def composition(element: str, value: float) -> str:
    start = ALLOY.index('[[properties]]\nproperty = "composition"')
    end = ALLOY.index("[[tables]]")
    entry = replace(ALLOY[start:end], 'element = "C"', f'element = "{element}"')
    return replace(entry, "value = 0.002", f"value = {value}")


def test_composition_above_one_gives_a_warning_with_the_sum(tmp_path: Path) -> None:
    text = replace(ALLOY, "value = 0.002", "value = 0.9")
    text += composition("Fe", 0.9) + composition("Si", 0.9)
    write(tmp_path, ALLOY_FILE, text)
    alloy = load_materials(tmp_path)["example_fictitious_alloy"]  # never an error
    result = alloy.scalar("composition", element="Fe")
    assert result.value == 0.9
    sums = [w for w in result.warnings if w.code is WarningCode.OUT_OF_RANGE]
    assert len(sums) == 1
    assert sums[0].value == pytest.approx(2.7)
    assert sums[0].quantity == "example_fictitious_alloy.composition"
    assert "2.7" in sums[0].message
    # Mass fractions sum to at most 1, in the dimensionless unit.
    assert sums[0].valid_range == ValidityRange(min=0.0, max=1.0, unit="1")
    warning = composition_sum_warning(alloy.material)
    assert warning is not None
    assert warning.value == pytest.approx(2.7)
    # Other properties of the alloy are not composition results and carry no such warning.
    assert not alloy.scalar("liquidus_temperature_k").has_warnings


@pytest.mark.parametrize(
    ("iron", "text"),
    [("0.9981", "1.0001"), ("0.9980000000000003", "1.0000000000000002")],
)
def test_a_composition_sum_just_above_one_reads_above_one(
    tmp_path: Path, iron: str, text: str
) -> None:
    # Issue #1765: "sum to 1, above 1" contradicts itself.
    write(tmp_path, ALLOY_FILE, ALLOY + composition("Fe", float(iron)))
    warning = composition_sum_warning(load_materials(tmp_path)["example_fictitious_alloy"].material)
    assert warning is not None
    assert f"sum to {text}, above 1;" in warning.message


def test_composition_up_to_one_gives_no_warning(tmp_path: Path) -> None:
    text = ALLOY + composition("Fe", 0.998)
    write(tmp_path, ALLOY_FILE, text)
    alloy = load_materials(tmp_path)["example_fictitious_alloy"]
    assert composition_sum_warning(alloy.material) is None
    assert not alloy.scalar("composition", element="Fe").has_warnings


def test_user_override_that_pushes_the_composition_above_one_warns(tmp_path: Path) -> None:
    public = tmp_path / "public"
    user = tmp_path / "user"
    write(public, ALLOY_FILE, ALLOY + composition("Fe", 0.97))
    # The user layer enters 0.3 % carbon as 0.3: the merged sum is 1.27.
    write(user, ALLOY_FILE, USER_HEADER + composition("C", 0.3))
    alloy = load_materials(public, user)["example_fictitious_alloy"]
    result = alloy.scalar("composition", element="Fe")
    sums = [w for w in result.warnings if w.code is WarningCode.OUT_OF_RANGE]
    assert [w.value for w in sums] == [pytest.approx(1.27)]


def test_user_layer_may_not_add_a_density_at_a_further_temperature(tmp_path: Path) -> None:
    # Pins the current reading of decision 1 (issue #720): the check is per property, so a user
    # density at another at_temperature_k is rejected even next to an exact override of the
    # public one. Allowing it needs a decision by the physics owner.
    public = tmp_path / "public"
    user = tmp_path / "user"
    write(public, ALLOY_FILE, ALLOY)
    write(user, ALLOY_FILE, USER_HEADER + liquid_density(1000.0) + liquid_density(1100.0))
    with pytest.raises(MaterialLoadError, match=r"at_temperature_k = 1100\.0"):
        load_materials(public, user)


def solid_density(temperature_k: float) -> str:
    entry = liquid_density(temperature_k)
    entry = replace(entry, "density_liquid_kg_per_m3", "density_solid_kg_per_m3")
    return replace(entry, "value = 5000.0", "value = 5200.0")


def test_user_solid_density_at_another_temperature_is_an_error(tmp_path: Path) -> None:
    public = tmp_path / "public"
    user = tmp_path / "user"
    write(public, ALLOY_FILE, ALLOY + solid_density(1000.0))
    write(user, ALLOY_FILE, USER_HEADER + solid_density(900.0))
    with pytest.raises(MaterialLoadError, match="density_solid_kg_per_m3 with at_temperature_k"):
        load_materials(public, user)

    write(user, ALLOY_FILE, USER_HEADER + solid_density(1000.0))
    alloy = load_materials(public, user)["example_fictitious_alloy"]
    density = alloy.find("density_solid_kg_per_m3", at_temperature_k=1000.0)
    assert density is not None
    assert density.layer is Layer.USER


@pytest.mark.parametrize("prop", ["moisture_mass_fraction", "binder_mass_fraction"])
def test_user_layer_may_add_a_fraction_the_public_mold_lacks(tmp_path: Path, prop: str) -> None:
    # Pins the current reading of decision 2 (issue #720): only a change of a public fraction is
    # rejected. A fraction the public mold does not give may be added, and the public tables stay
    # in use. Whether that should also need a new material id is open for the physics owner.
    public = tmp_path / "public"
    user = tmp_path / "user"
    public_mold = mold(description="Public.", binder=None)
    public_header = public_mold[: public_mold.index("[[properties]]")]
    write(public, MOLD_FILE, public_header + MOLD_SPECIFIC_HEAT.format(low=800.0, high=1100.0))
    if prop == "moisture_mass_fraction":
        added = mold(description="User.", binder=None, moisture=0.2)
    else:
        user_mold = mold(description="User.", binder=None)
        user_header = user_mold[: user_mold.index("[[properties]]")]
        added = user_header + BINDER_FRACTION.format(value=0.2)
    write(user, MOLD_FILE, added)
    sand = load_materials(public, user)["example_fictitious_sand"]
    assert sand.scalar(prop).value == 0.2
    assert sand.at_temperature("specific_heat_j_per_kg_k", 650.0).value == 950.0
    table = sand.find("specific_heat_j_per_kg_k")
    assert table is not None
    assert table.layer is Layer.PUBLIC


# ---------------------------------------------------------------------------
# An alloy that freezes at one temperature (ADR 0014 section 1, issue #2177)
# ---------------------------------------------------------------------------

ISOTHERMAL_FILE = "example_fictitious_isothermal_alloy.toml"
ISOTHERMAL_ID = "example_fictitious_isothermal_alloy"
ISOTHERMAL_HEADER = """
id = "example_fictitious_isothermal_alloy"
kind = "alloy"
family = "other"
description = "Fictitious alloy that freezes at one temperature, not a real material."
thermal_model = "cp_latent"
"""


def temperature_property(prop: str, value: float) -> str:
    text = replace(LIQUIDUS, "liquidus_temperature_k", prop)
    return replace(text, "value = 1000.0", f"value = {value}")


MELTING = temperature_property("melting_temperature_k", 1000.0)
LATENT_HEAT = """
[[properties]]
property = "latent_heat_j_per_kg"
value = 1.0e5
unit = "J/kg"
description = "Fictitious."
confidence = "medium"
origin = "literature"
source = { bibtex_key = "Fixture2000", page = "1" }
valid_range = { min = 1.0e4, max = 1.0e6, unit = "J/kg" }
"""
SPECIFIC_HEAT = USER_SPECIFIC_HEAT[USER_SPECIFIC_HEAT.index("[[tables]]") :]
SOLID_FRACTION = ALLOY[ALLOY.rindex("[[tables]]") :]
ISOTHERMAL = ISOTHERMAL_HEADER + MELTING + LATENT_HEAT + SPECIFIC_HEAT


def test_an_alloy_may_give_a_melting_temperature_instead_of_solid_fraction(
    tmp_path: Path,
) -> None:
    write(tmp_path, ISOTHERMAL_FILE, ISOTHERMAL)
    alloy = load_materials(tmp_path)[ISOTHERMAL_ID]
    melting = alloy.scalar("melting_temperature_k")
    assert (melting.value, melting.unit) == (1000.0, "K")
    assert melting.source_keys == ("Fixture2000",)
    # The fixture's value is a low-confidence default, and the result says so (rule 11).
    assert [w.code for w in melting.warnings] == [WarningCode.LOW_CONFIDENCE]
    # The jump of f_s is not a table: nothing pretends to know f_s at the melting temperature.
    assert alloy.find("solid_fraction", basis="mass") is None
    assert alloy.find("solid_fraction", basis="volume") is None


def test_a_melting_temperature_is_not_a_function_of_temperature(tmp_path: Path) -> None:
    write(tmp_path, ISOTHERMAL_FILE, ISOTHERMAL)
    alloy = load_materials(tmp_path)[ISOTHERMAL_ID]
    with pytest.raises(KeyError, match="is a scalar"):
        alloy.at_temperature("melting_temperature_k", 1000.0)


@pytest.mark.parametrize("basis", ["mass", "volume"])
def test_melting_temperature_and_solid_fraction_are_not_both_given(
    tmp_path: Path, basis: str
) -> None:
    table = replace(SOLID_FRACTION, 'basis = "mass"', f'basis = "{basis}"')
    with pytest.raises(MaterialLoadError, match="either melting_temperature_k or a solid_fraction"):
        load_material_file(write(tmp_path, ISOTHERMAL_FILE, ISOTHERMAL + table))


def test_an_alloy_with_neither_still_loads(tmp_path: Path) -> None:
    # As before issue #2177: a file may hold part of the data (a user layer, a first draft).
    text = ISOTHERMAL_HEADER + LATENT_HEAT + SPECIFIC_HEAT
    material = load_material_file(write(tmp_path, ISOTHERMAL_FILE, text))
    assert {entry.prop for entry in material.entries} == {
        "latent_heat_j_per_kg",
        "specific_heat_j_per_kg_k",
    }


def test_melting_temperature_belongs_to_the_cp_latent_model(tmp_path: Path) -> None:
    without = replace(ISOTHERMAL_HEADER, 'thermal_model = "cp_latent"\n', "") + MELTING
    with pytest.raises(MaterialLoadError, match="need thermal_model"):
        load_material_file(write(tmp_path, "a.toml", without))

    # H(T) already holds the latent heat, so a melting temperature would release it twice.
    enthalpy = ENTHALPY_TABLE.format(start=300.0)
    text = enthalpy_alloy(description="P.", reference=300.0, table=enthalpy)
    with pytest.raises(MaterialLoadError, match="not both"):
        load_material_file(write(tmp_path, "b.toml", text + MELTING))


def test_only_an_alloy_has_a_melting_temperature(tmp_path: Path) -> None:
    text = mold(description="Fictitious.", binder=None) + MELTING
    with pytest.raises(MaterialLoadError, match="melting_temperature_k does not apply to a mold"):
        load_material_file(write(tmp_path, "a.toml", text))


@pytest.mark.parametrize("value", [0.0, -5.0])
def test_melting_temperature_must_be_above_absolute_zero(tmp_path: Path, value: float) -> None:
    text = replace(ISOTHERMAL, "value = 1000.0", f"value = {value}")
    text = replace(text, "min = 900.0", "min = -10.0")
    with pytest.raises(MaterialLoadError, match="melting_temperature_k must be above 0"):
        load_material_file(write(tmp_path, "a.toml", text))


@pytest.mark.parametrize("prop", ["liquidus_temperature_k", "solidus_temperature_k"])
def test_liquidus_and_solidus_equal_the_melting_temperature(tmp_path: Path, prop: str) -> None:
    """All liquid just above T_m, all solid just below it: so T_L = T_S = T_m by definition."""
    same = ISOTHERMAL + temperature_property(prop, 1000.0)
    assert len(load_material_file(write(tmp_path, "a.toml", same)).properties) == 3
    # Equal means equal: the neighboring floats are refused too, so no tolerance hides in the check.
    for value in (
        999.0,
        math.nextafter(1000.0, 0.0),
        math.nextafter(1000.0, math.inf),
        1001.0,
    ):
        text = ISOTHERMAL + temperature_property(prop, value)
        with pytest.raises(MaterialLoadError) as raised:
            load_material_file(write(tmp_path, "b.toml", text))
        assert f"{prop} {value} K differs from melting_temperature_k 1000.0 K" in (
            raised.value.message
        )


def test_user_layer_may_override_the_melting_temperature(tmp_path: Path) -> None:
    public = tmp_path / "public"
    user = tmp_path / "user"
    write(public, ISOTHERMAL_FILE, ISOTHERMAL)
    write(
        user,
        ISOTHERMAL_FILE,
        ISOTHERMAL_HEADER + temperature_property("melting_temperature_k", 990.0),
    )
    alloy = load_materials(public, user)[ISOTHERMAL_ID]
    assert alloy.scalar("melting_temperature_k").value == 990.0
    resolved = alloy.find("melting_temperature_k")
    assert resolved is not None
    assert resolved.layer is Layer.USER
    assert resolved.overridden is not None
    # The rest of the public data stays in use.
    assert alloy.scalar("latent_heat_j_per_kg").value == 1.0e5


@pytest.mark.parametrize("public_is_isothermal", [True, False])
def test_layers_may_not_combine_a_melting_temperature_with_a_solid_fraction(
    tmp_path: Path, public_is_isothermal: bool
) -> None:
    public = tmp_path / "public"
    user = tmp_path / "user"
    texts = [ISOTHERMAL_HEADER + MELTING, ISOTHERMAL_HEADER + SOLID_FRACTION]
    if not public_is_isothermal:
        texts.reverse()
    write(public, ISOTHERMAL_FILE, texts[0])
    write(user, ISOTHERMAL_FILE, texts[1])
    load_material_file(user / ISOTHERMAL_FILE)  # valid on its own
    with pytest.raises(MaterialLoadError, match="needs its own id") as raised:
        load_materials(public, user)
    assert raised.value.path == user / ISOTHERMAL_FILE


def test_user_liquidus_must_match_the_public_melting_temperature(tmp_path: Path) -> None:
    public = tmp_path / "public"
    user = tmp_path / "user"
    write(public, ISOTHERMAL_FILE, ISOTHERMAL)
    liquidus = temperature_property("liquidus_temperature_k", 990.0)
    write(user, ISOTHERMAL_FILE, ISOTHERMAL_HEADER + liquidus)
    with pytest.raises(MaterialLoadError, match="differs from melting_temperature_k"):
        load_materials(public, user)
    # Overriding both together is consistent again.
    melting = temperature_property("melting_temperature_k", 990.0)
    write(user, ISOTHERMAL_FILE, ISOTHERMAL_HEADER + liquidus + melting)
    alloy = load_materials(public, user)[ISOTHERMAL_ID]
    assert alloy.scalar("liquidus_temperature_k").value == 990.0


@pytest.mark.parametrize("prop", ["liquidus_temperature_k", "solidus_temperature_k"])
def test_user_melting_temperature_must_match_the_public_liquidus_and_solidus(
    tmp_path: Path, prop: str
) -> None:
    """The error names a way out that works when the other value comes from the public layer."""
    public = tmp_path / "public"
    user = tmp_path / "user"
    write(public, ISOTHERMAL_FILE, ISOTHERMAL + temperature_property(prop, 1000.0))
    melting = temperature_property("melting_temperature_k", 990.0)
    write(user, ISOTHERMAL_FILE, ISOTHERMAL_HEADER + melting)
    with pytest.raises(MaterialLoadError, match="differs from melting_temperature_k") as raised:
        load_materials(public, user)
    # The user file has no such value to leave out: it has to override the public one.
    assert f"override a {prop} of the public layer together with melting_temperature_k" in (
        raised.value.message
    )
    write(user, ISOTHERMAL_FILE, ISOTHERMAL_HEADER + melting + temperature_property(prop, 990.0))
    alloy = load_materials(public, user)[ISOTHERMAL_ID]
    assert alloy.scalar(prop).value == 990.0
