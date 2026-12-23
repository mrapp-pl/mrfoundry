"""``alloy_choice``: the alloys of a material registry, read as the registry gives them."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from mrfoundry.app.alloy_choice import (
    UnknownAlloyError,
    available_alloys,
    load_alloy_registry,
    require_alloy,
)
from mrfoundry.core.constants import Confidence
from mrfoundry.core.materials import AlloyFamily, Layer, Origin
from mrfoundry.core.profile import ProfileLoadError

REPO_ROOT = Path(__file__).resolve().parents[3]
PUBLIC_MATERIALS = REPO_ROOT / "data" / "materials"
PROFILE_A = REPO_ROOT / "tests" / "fixtures" / "profiles" / "fictitious_foundry_a"

# Fictitious alloy with cited and TODO sources: the numbers only exercise the format.
CITED_ALLOY = """
id = "fictitious_cited_alloy"
kind = "alloy"
family = "aluminum"
description = "Fictitious alloy for tests, not a real material."

[[properties]]
property = "liquidus_temperature_k"
value = 1000.0
unit = "K"
description = "Fictitious."
confidence = "high"
origin = "literature"
source = { bibtex_key = "Fixture2000", page = "1" }
valid_range = { min = 900.0, max = 1100.0, unit = "K" }

[[properties]]
property = "solidus_temperature_k"
value = 950.0
unit = "K"
description = "Fictitious."
confidence = "low"
origin = "literature"
source = "TODO(source)"
valid_range = { min = 900.0, max = 1100.0, unit = "K" }
"""


def test_the_profile_alloy_is_listed_with_its_family_confidence_and_layer() -> None:
    registry = load_alloy_registry(PUBLIC_MATERIALS, profile_dir=PROFILE_A)
    choices = available_alloys(registry)
    # The fixture's mold, chill and sleeve materials are not alloys.
    assert [choice.alloy_id for choice in choices] == ["fictitious_steel_a"]
    (steel,) = choices
    assert steel.family is AlloyFamily.CAST_STEEL
    assert steel.confidence == registry["fictitious_steel_a"].confidence()
    assert steel.layers == (Layer.USER,)
    assert steel.origins == (Origin.FOUNDRY_MEASUREMENT,)
    assert steel.source_keys == ()
    assert steel.needs_source is False


def test_a_materials_directory_gives_the_same_alloys_as_its_profile() -> None:
    from_profile = load_alloy_registry(PUBLIC_MATERIALS, profile_dir=PROFILE_A)
    from_dir = load_alloy_registry(PUBLIC_MATERIALS, materials_dir=PROFILE_A / "materials")
    assert available_alloys(from_dir) == available_alloys(from_profile)


def test_the_public_layer_on_main_has_no_alloys() -> None:
    assert available_alloys(load_alloy_registry(PUBLIC_MATERIALS)) == ()


def test_public_layer_alloys_report_the_public_layer(tmp_path: Path) -> None:
    public = tmp_path / "public"
    public.mkdir()
    shutil.copy(PROFILE_A / "materials" / "fictitious_steel_a.toml", public)
    (steel,) = available_alloys(load_alloy_registry(public))
    assert steel.layers == (Layer.PUBLIC,)


def test_sources_and_the_lowest_confidence_come_from_the_entries(tmp_path: Path) -> None:
    (tmp_path / "fictitious_cited_alloy.toml").write_text(CITED_ALLOY, encoding="utf-8")
    choice = require_alloy(load_alloy_registry(tmp_path), "fictitious_cited_alloy")
    assert choice.family is AlloyFamily.ALUMINUM
    assert choice.confidence is Confidence.LOW
    assert choice.origins == (Origin.LITERATURE,)
    assert choice.source_keys == ("Fixture2000",)
    assert choice.needs_source is True


def test_require_alloy_returns_a_known_alloy() -> None:
    registry = load_alloy_registry(PUBLIC_MATERIALS, profile_dir=PROFILE_A)
    assert require_alloy(registry, "fictitious_steel_a").alloy_id == "fictitious_steel_a"


def test_an_unknown_id_names_the_available_alloys() -> None:
    registry = load_alloy_registry(PUBLIC_MATERIALS, profile_dir=PROFILE_A)
    with pytest.raises(UnknownAlloyError, match=r"'no_such_alloy' is not in .*fictitious_steel_a"):
        require_alloy(registry, "no_such_alloy")


def test_a_mold_material_is_not_an_alloy() -> None:
    registry = load_alloy_registry(PUBLIC_MATERIALS, profile_dir=PROFILE_A)
    with pytest.raises(UnknownAlloyError, match="'fictitious_green_sand_a' is not an alloy"):
        require_alloy(registry, "fictitious_green_sand_a")


def test_an_empty_registry_says_no_alloys_are_available() -> None:
    with pytest.raises(UnknownAlloyError, match="available alloys: none"):
        require_alloy(load_alloy_registry(PUBLIC_MATERIALS), "fictitious_steel_a")


def test_a_profile_and_a_materials_directory_together_are_refused() -> None:
    with pytest.raises(ValueError, match="not both"):
        load_alloy_registry(
            PUBLIC_MATERIALS, profile_dir=PROFILE_A, materials_dir=PROFILE_A / "materials"
        )


def test_a_directory_that_is_not_a_profile_fails_to_load(tmp_path: Path) -> None:
    with pytest.raises(ProfileLoadError):
        load_alloy_registry(PUBLIC_MATERIALS, profile_dir=tmp_path)
