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
- `simulate_solidification(..., stop_requested=...)`: ends a run after a step at the request of the
  caller and returns the result up to that time, with a warning.
- `mrfoundry.solid.observers`: a look at every step of a run (`observers=`), for results that the
  output times are too coarse for.
- `mrfoundry.solid.liquid_regions`: an observer that follows the connected regions of metal that
  is not fully solid. It records every split with the volume of the parts, when and why a region
  was without a riser (isolated regions), and the cells of each region that froze last.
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
  and derives the bound for the outer heat. The NumPy step is the reference and the default
  of `simulate_solidification`; `mrfoundry.workflow` uses this one.
- `mrfoundry.solid.save_solidification_result` and `load_solidification_result`: the result in an
  HDF5 file and back, without any loss (`docs/solidification-results-format.md`). The results of
  observers are not part of it. A run of `mrfoundry.workflow` is saved with
  `mrfoundry.workflow.save_solidification_run`, which adds the warnings of the workflow. The reader
  checks everything a file declares before it reads the data, and refuses a file above a byte
  limit. Both need `h5py`, the extra `results` of this package; without it everything else works
  and these two raise an `ImportError` that names the extra. `mrf-app` depends on the extra, so
  `uv sync --all-packages` installs it and the app's bundle contains it.
- `mrfoundry.solid.save_xdmf_description`: a small XDMF file next to a results file, so that
  ParaView can open it. It also needs `h5py`. Only results files with plain names can have one
  (the same page says which).

```python
result = simulate_solidification(
    generated_domain,  # from mrfoundry.mesh.generate_material_domain
    materials,  # the alloy, the sand and the interface between them, by id
    initial=InstantFill(pour_temperature_k=..., mold_temperature_k=...),
    settings=RunSettings(end_time_s=..., stop_when_solid=True),
)
result.solidification_time_s  # one value per cell; NaN outside the metal
result.warnings  # must be shown with the result (rule 11)
save_solidification_result(result, "results.h5")
```

The regions come from an observer passed to the same call, or to
`mrfoundry.workflow.run_solidification`, which also gives the warnings of the workflow:

```python
regions = LiquidRegions()  # connectivity=6, every_steps=1
simulate_solidification(..., observers=[regions])
for region in regions.result.isolated_regions:
    for event in region.isolations:
        event.cause, event.seen_s, event.time_s, event.volume_m3
    region.last_to_freeze
```

A region is isolated while it holds no riser cell that is not fully solid: because a split cut it
off, because its riser froze first, or because it never had one (`IsolationCause`). If a riser
cell melts again, the record stays and says when (`fed_again_s`). An isolated region is a result
of the thermal calculation, not a verdict on porosity. Regions of a few cells can be an effect of
the voxel grid; they are reported with their cell count and not filtered. An event is known to the
time between two labelings, not better: `seen_s` is the last time the old state was seen.

A riser that is too small shows up without any split. In a test with fictitious materials the
riser of a block is solid after 3.17 s, while 244 of the 544 metal cells are not:

```python
(region,) = regions.result.regions
(event,) = region.isolations
event.cause  # IsolationCause.RISER_FROZE
event.cell_count  # 244, with volume_m3 and centroid_m
```

`isolated_regions` lists a region and also the parts it split into later. They hold the same
metal at different times, so do not add up their volumes. It also keeps a region that was fed
again later.

One riser cell that is not fully solid is enough for a region not to count as isolated, however
little liquid is left in it. An empty list therefore does not show that the casting is fed, and is
no sign of a sound casting.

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

How the method works, why the step has a limit and how large the errors are:
[docs/theory/solidification-solver.md](../../docs/theory/solidification-solver.md). The measured
accuracy of the solidification times, with a table of voxels per wall:
[docs/measurements/solid-convergence.md](../../docs/measurements/solid-convergence.md).

Limits of the solver:

- The mold is full at time zero; filling and flow are ignored. `result.assumptions` lists what
  the model leaves out, one sentence each, for the report.
- The solidification time of a cell is the time at which the whole cell is solid, so on a flat
  front it belongs to the far side of the cell and not to its center.
- **Coarse grids make the times too long.** The heated layer of the sand is at first thinner than a
  voxel, so the first sand voxels take up heat too slowly. The run warns
  (`heated_mold_layer_voxels`) when that layer is thinner than 4 voxels at the last solidification
  time, with what test cases with such a layer gave and a voxel size to try. In the 203 of 616 test
  cases without this warning the time was up to 8.7 % too long. That is a measured value, no bound.
  The number of voxels across the wall does not show this error. Four voxels across the wall, the
  minimum of the project, gave 3 to 11 % too long on plates and 29 to 66 % on a cube; eight gave 1
  to 3 % and 9 to 22 %, with fictitious materials and walls of a whole number of voxels. With other
  walls the error can be larger, in both directions
  ([measurements](../../docs/measurements/solid-convergence.md)).
- **The time between liquidus and solidus of a cell needs a finer grid than the last solidification
  time.** It is too long where the freezing zone is only a few voxels wide, also when no other
  warning comes. The run warns (`freezing_zone_voxels`) about the metal in which that zone is
  thinner than 4 voxels. An alloy that freezes at one temperature has no such zone, so its runs
  always warn: that time is then the time the front takes to cross a voxel. The steepest part of
  the enthalpy curve counts, so an alloy that releases a little heat in a narrow step gets the
  warning although its times are nearly right. For an alloy with a freezing range there is no
  warning in metal one or two cells thick, where the width is not known
  ([measurements](../../docs/measurements/local-solidification-time.md)).
- **Next to a chill coarse grids can make the times too short or too long**, because the metal
  itself needs more voxels. The run warns (`heated_metal_layer_voxels`) when the layer of metal that
  the heat crosses until the last solidification time is thinner than 2.5 voxels. In test cases with
  fictitious materials the times without a warning were up to 7 % too short or too long for plates
  and square bars, and between 7 % too short and 14 % too long for cylinders. With this warning
  alone they were up to 42 % too short, and with one for the mold as well between 59 % too short and
  42 % too long (issue #2473).
- **No such warning is no proof of exact times.** It speaks for the last solidification time;
  regions that are solid earlier are less exact. A wall that is not a whole number of voxels becomes
  too thick or too thin on the grid, which the check does not see: a plate of 8.5 voxels came out 14.5
  % too long without a warning. On curved and oblique walls the run corrects the contact for the
  larger area of the voxel faces when it gets the whole result of `generate_material_domain`. With
  its `domain` alone it cannot, and the times are too short there (issue #2408).
  A run that ends before all metal is solid is not checked.
- A heat transfer coefficient given as a table over temperature is refused: which temperature
  its axis means is not settled (`TODO(source)`, issue #720).
- Every output state stays in memory until the run ends: 8 bytes per cell for the temperature
  and 8 more for the solid fraction. Ask for few output times on a large grid.
  The results file is as large: float64 without compression, until ADR 0014 settles both.
- Freezing is compared with an exact solution that we derived
  ([docs/theory/freezing-reference.md](../../docs/theory/freezing-reference.md)), for flat fronts
  only. The Neumann solution needs a page of a handbook (`TODO(source)`).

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
median step of the NumPy version took 127 ns per cell. The native one took 20 ns with one thread
(median of seven runs, from 15 to 25 ns), 12 ns with two and 7.5 ns with four (median of three
runs). It needs long runs of cells of one material along z, as in a casting. Where the material
changes from cell to cell, a step takes four to five times as long.

**Memory.** On the same grid, where a fifth of the cells is metal, a whole run with the native step
and one output state needed 86 bytes per cell. The target of ADR 0014 is about 61. The arrays:

| Array | Bytes per cell |
|---|---|
| Enthalpy and temperature, before and after the step (float64) | 32 |
| Temperature and solid fraction of one output state | 16 |
| Liquidus time and solidification time on the whole grid, for the result | 16 |
| Indices of the cells of each material and of the outer faces | 8.4 |
| Indices, crossing times, flags and freezing zone of the metal cells (33 bytes per metal cell) | 6.6 |
| Material IDs in the domain, and the runs of cells of one material in the native step | below 2 |
| Which cells are metal, for the width of the freezing zone | 1 |

That is just below 82. The work memory of the native step is part of the rest. The step alone,
material IDs included, needs about 2 bytes per cell, the NumPy step 85.
