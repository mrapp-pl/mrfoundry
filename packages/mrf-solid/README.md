# mrf-solid

Solidification simulation on the voxel grid of `mrf-mesh`, with the enthalpy method
(ADR 0014). Import name: `mrfoundry.solid`.

What is here today:

- `mrfoundry.solid.simulate_solidification`: the solver. It takes the casting and mold domain
  of `mrfoundry.mesh.generate_material_domain`, the resolved materials, the temperatures at time
  zero (`InstantFill`), the end time and the output times (`RunSettings`), conditions on the
  outer faces (`OuterConditions`) and virtual thermocouples. It returns the temperature and the
  solid fraction at the output times, the liquidus time and the solidification time of every
  metal cell, the thermocouple curves, the heat balance, the warnings and the provenance.
- `mrfoundry.solid.conduction`: the discrete problem, the step limit and why no temperature
  leaves the range of the initial and outer temperatures.
- `mrfoundry.solid.update_step`: one explicit time step, in NumPy. Another implementation can
  replace it (`update_step=`); the rest of the run stays the same.
- `mrfoundry.solid.observers`: a look at every step of a run (`observers=`), for results that the
  output times are too coarse for.
- `mrfoundry.solid.niyama`: the thermal gradient, the cooling rate and the Niyama value
  G / sqrt(cooling rate) of every metal cell, as an observer. The evaluation point is a required
  input with a source; there is no threshold and no verdict.
- `mrfoundry.solid.enthalpy`: the volumetric enthalpy H(T) of a resolved material (an alloy
  with `thermal_model` `cp_latent` or `enthalpy`, or a mold material), its exact inverse T(H)
  and the solid fraction (mass basis) at a given enthalpy, also for an alloy that freezes at
  one temperature (`melting_temperature_k`).
- `mrfoundry.solid.solid_fraction`: conversion of a solid fraction between the volume and the
  mass basis.
- `mrfoundry.solid.native_step`: the time step in C++20 (`mrf-native`), chosen with
  `update_step=NativeUpdateStep` or, for four threads,
  `update_step=functools.partial(NativeUpdateStep, threads=4)`. The enthalpies and temperatures
  have the same bits as those of the NumPy step, for every number of threads. The module says why,
  and derives the bound for the outer heat. The NumPy step stays the default and the reference.

```python
result = simulate_solidification(
    generated_domain,  # from mrfoundry.mesh.generate_material_domain
    materials,  # the alloy, the sand and the interface between them, by id
    initial=InstantFill(pour_temperature_k=..., mold_temperature_k=...),
    settings=RunSettings(end_time_s=..., stop_when_solid=True),
)
result.solidification_time_s  # one value per cell; NaN outside the metal
result.warnings  # must be shown with the result (rule 11)
```

The Niyama value (K^0.5*s^0.5/m; `mrfoundry.core.units.niyama_per_m_to_per_mm` for reports):

```python
niyama = Niyama(EvaluationTemperature(temperature_k=..., source=...))
simulate_solidification(..., observers=[niyama])
niyama.result.niyama_sqrt_k_sqrt_s_per_m  # NaN where it is not known
```

Not every value is a good one, and the run warns about each of these:

- `unusable` marks cells where the grid does not resolve the freezing zone. Their value is as a
  rule too high, which understates the risk of porosity.
- `surface_layer` marks the four cell layers at the surface of the metal, which are uncertain,
  above all at curved walls.
- With an evaluation point at a corner of the solid fraction curve, or just below one, the values
  scatter and are as a rule too low. The end of freezing is such a corner. `mixed_rate` marks the
  cells.

A value without any of these marks is not exact either. In measurements with fictitious materials it
was 24 % too low to 19 % too high, and for alloys that release much of their heat within a few
kelvin up to about 60 % too low or 45 % too high in single cells.

The numbers are in [docs/measurements/niyama.md](../../docs/measurements/niyama.md).

Limits of the solver:

- The mold is full at time zero; filling and flow are ignored. `result.assumptions` lists what
  the model leaves out, one sentence each, for the report.
- The solidification time of a cell is the time at which the whole cell is solid, so on a flat
  front it belongs to the far side of the cell and not to its center.
- A heat transfer coefficient given as a table over temperature is refused: which temperature
  its axis means is not settled (`TODO(source)`, issue #720).
- Every output state stays in memory until the run ends: 8 bytes per cell for the temperature
  and 8 more for the solid fraction. Ask for few output times on a large grid.
- The solution is not yet compared with an analytic solution of freezing: that needs a page of
  a handbook (`TODO(source)`). The tests use hand calculations and conservation laws.

A value outside the material's tables is an error, never an extrapolation; only an enthalpy
that is outside by no more than the rounding of one time step counts as the end of the table.
The package holds no property values: they come from the material files (format:
`data/materials/README.md`), and its tests use fictitious materials only.

The NumPy step is written for readability, not speed. Every test of the solver also runs with the
native step and compares each single step with the NumPy one.

`tools/bench_solidification_step.py` measures the time and the resident memory of both steps, alone
and in a whole run. The liquidus and solidification times are taken between the steps, in NumPy
for both. The benchmark shows that time as well.

**Threads.** Measured with that tool on an idle machine with 4 CPUs, on 9.94 million cells: the
median step of the NumPy version took 127 ns per cell. The native one took 32 ns with one thread,
24 ns with two and 12 ns with four (median of three runs; with two they ranged from 17 to 25 ns).

**Memory.** On the same grid, where a fifth of the cells is metal, a whole run with the native step
and one output state needed 84 bytes per cell. The target of ADR 0014 is about 61. The arrays:

| Array | Bytes per cell |
|---|---|
| Enthalpy and temperature, before and after the step (float64) | 32 |
| Temperature and solid fraction of one output state | 16 |
| Liquidus time and solidification time on the whole grid, for the result | 16 |
| Indices of the cells of each material and of the outer faces | 8.4 |
| Indices, crossing times and flags of the metal cells (28 bytes per metal cell) | 5.6 |
| Material IDs, in the domain and in the native step | 2 |

That is about 80. The work memory of the native step is part of the rest. The step alone, material
IDs included, needs about 2 bytes per cell, the NumPy step 85.
