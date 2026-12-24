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
    report_progress=...,
    stop_requested=...,
)
```

`prepare_solidification` takes the same arguments except `report_progress` and `stop_requested`, stops before the run and gives the estimate. The `run()` of its result starts the run and takes those two. Give it `check_cancelled` and `report_stage` again: it does not remember them.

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
| Memory | from the number of cells, metal cells, output times, time steps and thermocouples, measured for the NumPy step of the solver |
| Duration | the first 3 steps are computed, timed and thrown away; only a guide, because it depends on what else runs |

A run above a limit of `RunLimits` is refused with `RunRefusedError`, which carries the estimate and names every limit that is exceeded. The memory of the fields is checked first, before any of it is taken; if that is above the limit, the steps and the duration are not known. A grid or domain above `max_cells` is refused by the mesh package with `CellLimitError`.

`check_cancelled` is called before each stage and before every time step, also those of the estimate. It must raise to stop, and that exception reaches the caller; what it returns is ignored, so `event.is_set` cancels nothing. A cancel that comes during the step in which the run ends has no effect. `report_stage` is called with the name of each stage and is the only sign of life before the first step.

`report_progress` is called with a `RunProgress` after the first step, then at most every 0.2 s, and after the last step. It holds the simulated time, the number of steps taken and the largest possible number, the solid share of the metal, and about how long the rest of the steps would take. With `stop_when_solid` the run usually ends much earlier, so show the solid share. The run is over when the function returns: in a run that ended early, the last report still names a remaining time. These functions are called in the thread of the run, which waits for them; an error they raise ends the run without a result.

`stop_requested` is asked after every step but the last. When it returns `True`, the run ends there and returns a result up to that time. The warning `stopped_at_s` and `run.result.stopped_by_caller` mark it; cells that were not fully solid have no solidification time, and solid metal could still have melted again later. If a cancel and a stop are requested in the same step, the stop wins. Before the first step there is nothing to keep: a stop asked for then takes effect after that step.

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

The result also holds the warnings of the import, the grid, the bodies (for example a chill cut by the mold box), metal that is not solid at the end, a run that the caller stopped, values without a source or of low confidence, and materials of the run that a draft profile holds or changes.

## Limits of the model

- A casting cannot be cut in half at a plane of symmetry. There is always mold between the metal and the sides of the box, so the cut face gives off heat to it and the calculated time is too short. How much depends on the shape: 28 % for a bar of 80 x 40 x 40 mm cut across its length, 40 to 50 % for a cube, little for a long bar. Model the whole casting. A run with a `SymmetryPlane` in `outer.sides` warns. Half a model without one gives no such warning, because the program cannot tell that it is a half.
- `SymmetryPlane` in `outer.sides` is only for a plane in the mold, with the mirror image of the casting at the same distance on its other side. The warning about a small mold box suggests such a plane; it does not mean half a casting.
- Insulating and exothermic covers of an open riser are not modeled, and neither is radiation.
- The staircase area ratio is reported but not corrected.
- The results stay in memory; nothing is stored in the project.
