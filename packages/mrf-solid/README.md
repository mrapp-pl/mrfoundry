# mrf-solid

Solidification simulation on the voxel grid of `mrf-mesh`, with the enthalpy method
(ADR 0014). Import name: `mrfoundry.solid`.

What is here today:

- `mrfoundry.solid.enthalpy`: the volumetric enthalpy H(T) of a resolved material (an alloy
  with `thermal_model` `cp_latent` or `enthalpy`, or a mold material), its exact inverse T(H)
  and the solid fraction (mass basis) at a given enthalpy, also for an alloy that freezes at
  one temperature (`melting_temperature_k`).
- `mrfoundry.solid.solid_fraction`: conversion of a solid fraction between the volume and the
  mass basis.

There is no solver yet. A value outside the material's tables is an error, never an
extrapolation; only an enthalpy that is outside by no more than the rounding of one time step
counts as the end of the table. The package holds no property values: they come from the
material files (format: `data/materials/README.md`), and its tests use fictitious materials
only.

The solver is written first in Python with NumPy. That version stays the reference for the
tests of a later C++20 core.
