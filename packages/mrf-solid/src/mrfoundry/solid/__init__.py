"""Solidification simulation on the voxel grid with the enthalpy method (ADR 0014).

The package depends on ``mrfoundry.core`` (units, results, materials) and ``mrfoundry.mesh``
(the grid) and sits beside ``mrfoundry.analysis`` in the layers. Today it holds the enthalpy
tables that the solver will use to go from temperature to enthalpy and back.
"""

from mrfoundry.solid.enthalpy import EnthalpyTable, build_enthalpy_table
from mrfoundry.solid.solid_fraction import (
    mass_from_volume_solid_fraction,
    volume_from_mass_solid_fraction,
)

__all__ = [
    "EnthalpyTable",
    "build_enthalpy_table",
    "mass_from_volume_solid_fraction",
    "volume_from_mass_solid_fraction",
]
