# Solidification of a casting in its mold

`mrfoundry.workflow.run_solidification` simulates how a casting freezes. It takes a project or a surface mesh, the other bodies with their roles, the materials and the process inputs, and returns the freezing times, every warning and the provenance. The method is that of ADR 0014. There is no command and no window for it yet, and the results have not been compared with measured castings.

```python
run = run_solidification(
    "casting.mrcast",  # or a SurfaceMesh in meters
    SolidificationInputs(
        settings=RunSettings(end_time_s=..., stop_when_solid=True),
        alloy_id="...",  # may come from the project
        sand_material="...",
        pour_temperature_k=SourcedValue(..., ("bibtex_key",)),  # may come from the profile
        mold_temperature_k=SourcedValue(..., ("bibtex_key",)),  # may come from the profile
        sand_thickness_m=...,
        bodies=[MoldAssemblyBody("riser 1", BodyRole.RISER, riser_mesh)],
        materials=...,  # resolved materials by id; may come from the profile
    ),
    registry=readers,
    resolver=profile_resolver,
    limits=RunLimits(max_memory_bytes=..., max_duration_s=...),
    check_cancelled=...,
)
```

`prepare_solidification` takes the same arguments, stops before the run and gives the estimate; its `run()` starts the run.

## Inputs

No physical value has a default. What is missing is named in one `MissingInputsError`. The profile parameters are `pouring_temperature_target_k` and `initial_mold_temperature_k`; a value of the caller wins. An alloy that differs from that of the project is an error.

Whether an alloy and a mold material touch is known only when the domain is built. If only contact coefficients are missing, the error names exactly the pairs that touch. If something else is missing as well, but the alloy is known, it lists every pair without a coefficient and adds "if they touch".

The roles are casting, riser, gating, chill, sleeve and core. All metal is of the alloy of the casting. A core is a body of sand with a material of its own.

## Open tops

The mold covers all metal unless `open_top` of a riser or gating body, or `open_casting_top`, is set. Then there is no mold above the top of that body, and `outer.open_metal` must say what the open surface does: `Adiabatic()`, or `Convection` with a heat transfer coefficient, the temperature of the environment and a source. There is no default. The direction that is up is `up`, or the mold orientation of the project; it must lie along an axis of the model. The top of the body must be flat, because it is the level of the liquid: a domed or sloping top, or one with another body above it, is an error, and so are solids of one body that overlap there.

The mold always stands above an open top, by the sand thickness on that side and at least by one cell. This has two effects:

- If the top is really level with the mold, the mold above it takes up heat that it would not take up in reality, so the metal freezes too soon: by about 10 % for a block of 80 mm with 80 mm of sand (fictitious materials, issue #2503). How much depends on the materials and the shape, and a finer grid does not help. A smaller sand thickness on that side makes the error smaller. A time that is too short is on the safe side for a riser, but not for an open casting.
- If the mold really stands higher, it gives off heat to the shaft above the metal. The calculation leaves that out unless `outer.sides` has a condition for it (`Side.OUTSIDE`), so the metal freezes slightly too late.

Radiation and covers are not modeled. Hot open metal loses much of its heat by radiation, so without it in the coefficient the metal freezes sooner than calculated.

## Estimate and limits

| Figure | How it is found |
| --- | --- |
| Time steps | from the step limit and the end time; an upper bound with `stop_when_solid` |
| Memory | from the number of cells, metal cells, output times, time steps and thermocouples, measured for each time step of the solver; one of the caller counts as the NumPy step. The process can take about 15 % more, because the system does not get freed memory back at once |
| Duration | the first 3 steps are computed, timed and thrown away; only a guide, because it depends on what else runs, and an upper bound with `stop_when_solid` |

A run above a limit of `RunLimits` is refused with `RunRefusedError`, which carries the estimate and names every limit that is exceeded. With `stop_when_solid`, steps and duration are those up to the end time, so an end time far above the real freezing time can refuse a run that would be short: give one not far above the time you expect. The memory of the fields is checked first, before any of it is taken; if that is above the limit, the steps and the duration are not known. A grid or domain above `max_cells` is refused by the mesh package with `CellLimitError`.

`check_cancelled` is called before each stage and before every time step, also those of the estimate. It raises to stop, and that exception reaches the caller.

### Speed

The steps are calculated in C++ with one thread. More threads give exactly the same result. They are faster on an idle machine, but can be slower when other programs use the processors, so they are a choice of the caller:

```python
from functools import partial

from mrfoundry.solid import NativeUpdateStep

run_solidification(..., update_step=partial(NativeUpdateStep, threads=4))
```

`NumpyUpdateStep`, the reference in plain NumPy, gives the same temperatures and times bit for bit and takes about three times as long.

## Warnings

A result outside a range of validity is never silent (rule 11). This table lists the warnings of ADR 0014 that apply to the results of this function. The tests named without a file are in `packages/mrf-workflow/tests/test_solidification_workflow.py` and check that the warning reaches the result of the workflow.

| Warning | Raised in | Quantity | Test |
| --- | --- | --- | --- |
| Material table does not cover the temperatures of the run | `mrfoundry.solid`: an error, not a warning, so there is no result | – | `test_a_table_that_does_not_cover_the_run_is_an_error` |
| Grid coarser than the thinnest wall allows | `mrfoundry.mesh.resolution` | `voxels_across_thinnest_wall` | `test_a_coarse_grid_reaches_the_result` |
| Outer sides of the mold box warm up before the metal is solid | `mrfoundry.solid.solver` | `outer_mold_temperature_rise_k` | `test_a_small_mold_box_reaches_the_result` |
| Staircase area ratio of the metal surface | `mrfoundry.mesh.material_domain` | `voxel_interface_area_ratio` | `test_the_staircase_area_reaches_the_result` |
| Heat of an exothermic sleeve is left out | `mrfoundry.solid.run_setup` | `sleeve_reaction_heat` | `test_moisture_and_sleeves_reach_the_result` |
| Heat to evaporate the moisture of the sand is left out | `mrfoundry.solid.run_setup` | `sand_moisture_evaporation_heat` | `test_moisture_and_sleeves_reach_the_result` |
| Open metal surface: covers and radiation are left out | `mrfoundry.solid.run_setup` | `open_metal_surface_area_m2` | `test_a_plate_cools_through_its_open_top_as_calculated_by_hand` |
| Voxel faces of an open top differ in area from it | `mrfoundry.mesh.material_domain` | `voxel_open_top_area_ratio` | `test_a_round_riser_freezes_later_with_an_insulated_open_top` |
| Alloy family other than cast steel | `mrfoundry.solid.run_setup` | `solidification_alloy_family` | `test_another_alloy_family_reaches_the_result` |
| Symmetry plane in the mold, so it cannot cut the casting | `mrfoundry.workflow.solidification` | `symmetry_plane_in_mold` | `test_a_symmetry_plane_that_cannot_cut_the_casting_gives_a_warning` |

The result also holds the warnings of the import, the grid, the bodies (for example a chill cut by the mold box), metal that is not solid at the end, values without a source or of low confidence, and materials of the run that a draft profile holds or changes.

## Limits of the model

- A casting cannot be cut in half at a plane of symmetry. There is always mold between the metal and the sides of the box, so the cut face gives off heat to it and the calculated time is too short. How much depends on the shape: 28 % for a bar of 80 x 40 x 40 mm cut across its length, 40 to 50 % for a cube, little for a long bar. Model the whole casting. A run with a `SymmetryPlane` in `outer.sides` warns. Half a model without one gives no such warning, because the program cannot tell that it is a half.
- `SymmetryPlane` in `outer.sides` is only for a plane in the mold, with the mirror image of the casting at the same distance on its other side. The warning about a small mold box suggests such a plane; it does not mean half a casting.
- Insulating and exothermic covers of an open riser are not modeled, and neither is radiation.
- The staircase area ratio is reported but not corrected.
- The results stay in memory; nothing is stored in the project.
