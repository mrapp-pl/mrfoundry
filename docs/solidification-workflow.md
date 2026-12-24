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

Whether an alloy and a mold material touch is known only when the domain is built. If only contact coefficients are missing, the error names exactly the pairs that touch. If something else is missing as well, it lists every pair without a coefficient and adds "if they touch".

The roles are casting, riser, gating, chill, sleeve and core. All metal is of the alloy of the casting. A core is a body of sand with a material of its own.

## Estimate and limits

| Figure | How it is found |
| --- | --- |
| Time steps | from the step limit and the end time; an upper bound with `stop_when_solid` |
| Memory | from the number of cells and output times, measured for the NumPy step of the solver |
| Duration | the first 3 steps are computed, timed and thrown away; only a guide, because it depends on what else runs |

A run above a limit of `RunLimits` is refused with `RunRefusedError`, which carries the estimate and names every limit that is exceeded. The memory is checked first, before any of it is taken; the steps and the duration are then not known. A grid or domain above `max_cells` is refused by the mesh package with `CellLimitError`.

`check_cancelled` is called before each of the five stages and before every time step, also those of the estimate. It raises to stop, and that exception reaches the caller.

## Warnings

A result outside a range of validity is never silent (rule 11). This table lists the warnings ADR 0014 asks for. The tests named without a file are in `packages/mrf-workflow/tests/test_solidification_workflow.py` and check that the warning reaches the result of the workflow.

| Warning | Raised in | Quantity | Test |
| --- | --- | --- | --- |
| Material table does not cover the temperatures of the run | `mrfoundry.solid`: an error, not a warning, so there is no result | – | `test_a_table_that_does_not_cover_the_run_is_an_error` |
| Grid coarser than the thinnest wall allows | `mrfoundry.mesh.resolution` | `voxels_across_thinnest_wall` | `test_a_coarse_grid_reaches_the_result` |
| Outer sides of the mold box warm up before the metal is solid | `mrfoundry.solid.solver` | `outer_mold_temperature_rise_k` | `test_a_small_mold_box_reaches_the_result` |
| Staircase area ratio of the metal surface | `mrfoundry.mesh.material_domain` | `voxel_interface_area_ratio` | `test_the_staircase_area_reaches_the_result` |
| Heat of an exothermic sleeve is left out | `mrfoundry.solid.run_setup` | `sleeve_reaction_heat` | `test_moisture_and_sleeves_reach_the_result` |
| Heat to evaporate the moisture of the sand is left out | `mrfoundry.solid.run_setup` | `sand_moisture_evaporation_heat` | `test_moisture_and_sleeves_reach_the_result` |
| Open metal surface without a cover | `mrfoundry.solid.run_setup` | `open_metal_surface_area_m2` | cannot occur here: the domain puts sand around all metal. In the solver: `test_an_open_metal_surface_needs_a_condition` in `packages/mrf-solid/tests/test_solidification_solver.py` |
| Alloy family other than cast steel | `mrfoundry.solid.run_setup` | `solidification_alloy_family` | `test_another_alloy_family_reaches_the_result` |
| Niyama criterion on cast iron | nobody yet: the run gives no Niyama value | – | – |
| Dimensionless Niyama criterion outside the range of its curve | nobody yet: the run gives no such value | – | – |

The result also holds the warnings of the import, the grid, the bodies (for example a chill cut by the mold box), metal that is not solid at the end, and values without a source or of low confidence.

## Limits of the model

- A riser that is open to the air cannot be described: the domain has sand above it.
- The staircase area ratio is reported but not corrected.
- The results stay in memory; nothing is stored in the project.
