"""Tests for mrfoundry.core.materials.

Every material, value and BibTeX key here is fictitious, made up for the tests. None of it is
real material data and none of it may be copied into data/materials.
"""

from pathlib import Path

import pytest

from mrfoundry.core.constants import Confidence
from mrfoundry.core.materials import (
    CONFIDENCE_CEILINGS,
    PROPERTY_CATALOG,
    Layer,
    MaterialLoadError,
    Origin,
    load_material_file,
    load_materials,
    lowest_confidence,
)
from mrfoundry.core.units import is_si_unit
from mrfoundry.core.validity import WarningCode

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


def test_fixture_loads(tmp_path: Path) -> None:
    material = load_material_file(write(tmp_path, "a.toml", ALLOY))
    assert material.id == "example_fictitious_alloy"
    assert len(material.properties) == 3
    assert len(material.tables) == 2


def test_scalar_result_carries_sources_and_warnings(tmp_path: Path) -> None:
    write(tmp_path, "a.toml", ALLOY)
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
    write(tmp_path, "a.toml", ALLOY)
    alloy = load_materials(tmp_path)["example_fictitious_alloy"]
    prop = "thermal_conductivity_w_per_m_k"

    at_point = alloy.at_temperature(prop, 700.0)
    assert at_point.value == 30.0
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
    write(tmp_path, "a.toml", ALLOY)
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
temperature_k = [300.0, 1100.0]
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


def test_calphad_values_for_graphitic_irons_are_low_confidence(tmp_path: Path) -> None:
    text = """
id = "example_fictitious_iron"
kind = "alloy"
family = "ductile_iron"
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
    with pytest.raises(MaterialLoadError, match="low confidence"):
        load_material_file(write(tmp_path, "a.toml", text.format(confidence="medium")))
    load_material_file(write(tmp_path, "b.toml", text.format(confidence="low")))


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
    write(public, "a.toml", ALLOY)
    write(user, "a.toml", USER_OVERRIDE)
    alloy = load_materials(public, user)["example_fictitious_alloy"]

    liquidus = alloy.find("liquidus_temperature_k")
    assert liquidus is not None
    assert liquidus.layer is Layer.USER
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
    write(user, "a.toml", USER_OVERRIDE)
    registry = load_materials(public, user)
    assert list(registry) == ["example_fictitious_alloy"]
    assert registry["example_fictitious_alloy"].find("liquidus_temperature_k") is not None


def test_user_layer_may_not_change_identity(tmp_path: Path) -> None:
    public = tmp_path / "public"
    user = tmp_path / "user"
    write(public, "a.toml", ALLOY)
    write(user, "a.toml", replace(USER_OVERRIDE, '"cast_steel"', '"aluminum"'))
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
    write(public, "a.toml", INTERFACE.format(entry="[[properties]]", values=scalar.format()))
    write(user, "a.toml", INTERFACE.format(entry="[[tables]]", values=table))
    load_material_file(user / "a.toml")  # valid on its own
    with pytest.raises(MaterialLoadError, match="must stay one"):
        load_materials(public, user)


def test_duplicate_ids_in_a_layer_are_rejected(tmp_path: Path) -> None:
    write(tmp_path, "a.toml", ALLOY)
    write(tmp_path, "b.toml", ALLOY)
    with pytest.raises(MaterialLoadError, match="already defined"):
        load_materials(tmp_path)


def test_missing_directory_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(MaterialLoadError, match="does not exist"):
        load_materials(tmp_path / "missing")


def test_invalid_toml_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(MaterialLoadError, match="invalid TOML"):
        load_material_file(write(tmp_path, "a.toml", "id = "))


def test_a_material_needs_data(tmp_path: Path) -> None:
    empty = ALLOY[: ALLOY.index("[[properties]]")]
    with pytest.raises(MaterialLoadError, match="at least one property"):
        load_material_file(
            write(tmp_path, "a.toml", empty.replace('thermal_model = "cp_latent"', ""))
        )
