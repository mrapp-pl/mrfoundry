"""Words for the identifiers of a solidification run (ADR 0014).

The keys are the values of enums and literal types of ``mrf-core``, ``mrf-mesh``, ``mrf-solid`` and
``mrf-workflow``. This module loads none of them; tests compare the keys with the types.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final

__all__ = [
    "BODY_ROLE_WORDS",
    "MATERIALS_FROM_WORDS",
    "MATERIAL_LAYER_WORDS",
    "PROPERTY_WORDS",
    "SIDE_WORDS",
    "SPACING_SOURCE_WORDS",
    "TEMPERATURE_ORIGIN_WORDS",
]

BODY_ROLE_WORDS: Final[Mapping[str, str]] = {
    "casting": "casting",
    "riser": "riser",
    "gating": "gating system",
    "chill": "chill",
    "sleeve": "sleeve",
    "core": "core",
}
"""By the value of ``mrfoundry.workflow.BodyRole``. The kinds of metal have the same names in
``mrfoundry.mesh.MaterialCategory``."""

SIDE_WORDS: Final[Mapping[str, str]] = {
    "x_min": "minimum x",
    "x_max": "maximum x",
    "y_min": "minimum y",
    "y_max": "maximum y",
    "z_min": "minimum z",
    "z_max": "maximum z",
    "outside": "mold beside the shaft above an open top",
}
"""By the value of ``mrfoundry.solid.Side``: the sides of the mold box, in the order of the axes."""

SPACING_SOURCE_WORDS: Final[Mapping[str, str]] = {
    "given": "given for this run",
    "thinnest_wall": "chosen by the program from the thinnest wall",
    "cell_budget": "chosen by the program from its cell budget, finer than the wall needs",
    "cell_limit": "set by the cell limit",
}
"""What set the voxel size, by the value of ``mrfoundry.workflow.SpacingSource``."""

TEMPERATURE_ORIGIN_WORDS: Final[Mapping[str, str]] = {
    "caller": "given for this run",
    "project_override": "set for the project",
    "profile": "from the foundry profile",
    "public": "from the public data",
}
"""Where one of the two temperatures comes from: ``"caller"``, or the value of
``mrfoundry.core.profile.ResolutionLayer``."""

MATERIALS_FROM_WORDS: Final[Mapping[str, str]] = {
    "caller": "given for this run",
    "profile": "the foundry profile, with the public data where it has none",
    "public": "the public data",
}
"""Where the materials of the run come from, by ``materials_from`` in its provenance."""

MATERIAL_LAYER_WORDS: Final[Mapping[str, str]] = {
    "public": "public data",
    "user": "data of the foundry or the user",
}
"""By the value of ``mrfoundry.core.materials.Layer``."""

PROPERTY_WORDS: Final[Mapping[str, str]] = {
    "density_solid_kg_per_m3": "solid density",
    "density_liquid_kg_per_m3": "liquid density",
    "liquidus_temperature_k": "liquidus temperature",
    "solidus_temperature_k": "solidus temperature",
    "melting_temperature_k": "melting temperature",
    "solid_fraction": "solid fraction",
    "latent_heat_j_per_kg": "latent heat",
    "enthalpy_j_per_kg": "enthalpy",
    "specific_heat_j_per_kg_k": "specific heat",
    "thermal_conductivity_w_per_m_k": "thermal conductivity",
    "heat_transfer_coefficient_w_per_m2_k": "heat transfer coefficient",
    "moisture_mass_fraction": "moisture, mass fraction",
}
"""The material properties that a run can calculate with or check, in the order they are shown,
by their name in ``mrfoundry.core.materials.PROPERTY_CATALOG``."""
