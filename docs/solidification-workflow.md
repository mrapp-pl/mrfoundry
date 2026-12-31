# Solidification of a casting in its mold

`mrfoundry.workflow.run_solidification` simulates how a casting freezes. It takes a project or a surface mesh, the other bodies with their roles, the materials and the process inputs, and returns the freezing times, every warning and the provenance. The method is that of ADR 0014. The command [`mrf solidify`](cli.md#mrf-solidify) runs it with an input file, and so does [the app](desktop-app.md#solidification-simulation). The results have not been compared with measured castings. For a complete example in Python that you can copy, see [solidification-from-python.md](solidification-from-python.md).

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
    observers=...,  # see "Niyama value, liquid regions and hot spots"
    check_cancelled=...,
    report_progress=...,
    stop_requested=...,
)
```

`prepare_solidification` takes the same arguments except `report_progress` and `stop_requested`, stops before the run and gives the estimate and the `warnings` that are known by then. The estimate tries a few steps on the whole domain and so takes up to the memory of the run. `report_trial` is called with that memory just before these steps, and `RunLimits(max_memory_bytes=...)` refuses them. The limit holds for the grid too, which is made before that. The `run()` of its result starts the run and takes those two. Give it `check_cancelled` and `report_stage` again: it does not remember them.

## Inputs

No physical value has a default. What is missing is named in one `MissingInputsError`. The profile parameters are `pouring_temperature_target_k` and `initial_mold_temperature_k`; a value of the caller wins. An alloy that differs from that of the project is an error.

Whether an alloy and a mold material touch is known only when the domain is built. If only contact coefficients are missing, the error names exactly the pairs that touch. If something else is missing as well, but the alloy is known, it lists every pair without a coefficient and adds "if they touch".

The roles are casting, riser, gating, chill, sleeve and core. All metal is of the alloy of the casting. A core is a body of sand with a material of its own.

### How the bodies meet

- **Overlaps:** a cell that several bodies cover goes to the metal first (casting, riser, gating), then to a chill or a sleeve, then to a core, then to the filling sand. The run warns when a chill, a sleeve or a core loses more than 5 % of its cells to metal. For a sleeve drawn as a full cylinder around its riser that is right, and the warning can be ignored; a core needs its hole in the casting.
- **Gaps:** a gap narrower than a voxel cannot be shown. The grid either closes it or puts a whole layer of mold into it, and for a chill the two results differ by a factor. The run warns in both cases (not for the gap beside a core, which is sand anyway) and names the two bodies, the gap and its area. It does not report a gap on less than a quarter of the contact, or a closed one that is narrower than a tenth of a voxel and that the facets of a curved face can explain: two round bodies that touch have such slits between them. So a narrow real gap beside a round face can stay unreported, also with the facets of the default STEP import: there a clearance of 0.3 mm around a round neck was not reported with voxels of 5 mm, and one of 0.4 mm was. Where such a gap is reported, the area beside round faces can be too small. Between flat faces a closed gap wider than 0.002 voxels is reported (0.01 mm for voxels of 5 mm), unless the flat face meets one of similar size at less than 41 degrees: such a face can be a facet of a curve. On very coarse facets a slit can be wider than a tenth of a voxel and is then reported although the bodies touch: export the round face with finer facets. The same can happen with a round face of 8 facets or fewer, where wide and very narrow facets alternate around a curve, and where slivers deeper than 0.002 voxels lie between the facets. A round body that is sunk into another one by less than about three voxels can still give the warning, because the grid does not show how wide its contact is; ignore it there.
- **No contact:** the run warns when a chill or a sleeve touches no metal, or when a riser or gating is not connected to the casting.

## Open tops

The mold covers all metal unless `open_top` of a riser or gating body, or `open_casting_top`, is set. Then there is no mold above the top of that body, and `outer.open_metal` must say what the open surface does: `Adiabatic()`, or `Convection` with a heat transfer coefficient, the temperature of the environment and a source. There is no default. The direction that is up is `up`, or the mold orientation of the project; it must lie along an axis of the model. The top of the body must be flat, because it is the level of the liquid: a domed or sloping top, or one with another body above it, is an error, and so are solids of one body that overlap there.

One body has one open level, that of its highest top. A lower top of the same body stays under mold, and the run warns about it; if the tops belong to two risers, give each as a body of its own. A shoulder beside a neck stays under mold without a warning. The run also warns when metal that is connected to an open top stands above its level, because the liquid would run out there.

`mold_above_open_top_m` says how far the mold stands above the highest open top. 0 means that they are level, the usual case for an open riser. It replaces the sand thickness on that side, which must still be above 0. It is counted from the highest voxels of that top and rounded up to whole voxels. All other metal needs at least one voxel of mold above it, and no core, chill or sleeve may lie above the open top, otherwise the run stops with an error.

If it is left out, the sand thickness on that side sets the height, and the run warns (`mold_height_above_open_top_m`). A top that is really level with the mold then freezes too soon, because the mold above it takes up heat: by about 10 % for a block of 80 mm with 80 mm of sand (fictitious materials, issue #2503). A finer grid does not help. A time that is too short is on the safe side for a riser, but not for an open casting.

Two faces of the mold give off no heat unless `outer.sides` has a condition for them: the wall of the shaft above an open top (`Side.OUTSIDE`) and the upper side of the mold. Without them the metal freezes too late: by less than 2 % when the mold stands 40 mm or more above the top, but by up to 16 % when it is level with the top (blocks of 80 mm with an adiabatic top, heat transfer coefficients of the mold from 10 to 100 W/(m² K)). With three sets of fictitious materials the error at 100 W/(m² K) was 3 %, 8 % and 16 %, so it depends strongly on the materials. A time that is too long is on the unsafe side for a riser, so give the upper side a condition when the mold ends at or near the top, for example `OuterConditions({Side.Z_MAX: Convection(...)}, open_metal=...)`. The run warns when the sand at the end of the box warms up or cools (`outer_mold_temperature_rise_k`). It leaves out the upper side when both `mold_above_open_top_m` and a `Convection` for that side are given, because the mold really ends there; the number in the warning is then that of the other sides. Otherwise it usually warns beside a level top. That side cannot be a `SymmetryPlane` then.

Radiation and covers are not modeled. Hot open metal loses much of its heat by radiation, so without it in the coefficient the metal freezes sooner than calculated.

## Half a casting

A casting with a plane of symmetry can be cut there, which halves the cells of the run. Give the part on one side of the plane as the model, set the sand thickness of the cut side to 0 and its condition to `SymmetryPlane`:

```python
inputs = SolidificationInputs(
    # ... as above ...
    sand_thickness_m=[(0.0, 0.06), (0.06, 0.06), (0.06, 0.06)],
    outer=OuterConditions({Side.X_MIN: SymmetryPlane()}),
)
```

- The times are those of the whole casting on the same grid with the same time step. The grid is the same when the plane lies on a cell face of the whole, so not when the whole has an odd number of cells across it. The automatic time step of the part can be longer, because a cell at the plane has fewer neighbors; give `time_step_s` to compare exactly.
- Volumes, areas and heat are those of the given part.
- The plane lies across an axis of the model. Two or three planes are possible, for a quarter or an eighth.
- Cut the risers and the gating as well. Every metal body that reaches the plane must end there with a flat face, otherwise the run stops with an error. An uncut body with a flat end, such as a straight runner, moves the side of the box, and the cut casting then has sand beside its cut face. The run warns when the casting does not reach the side (`casting_not_at_symmetry_plane`). A body that ends before the plane has sand there. The run warns when a body, a chill, a sleeve or a separate part such as one of two feet ends with one or two layers of sand voxels before the plane (`cut_face_gap`); it does not find a step in one face. It also warns when a body is too thin for a voxel there (`thin_end_at_cut_side`), but not when only one of its parts is. A whole casting beside a riser that is cut counts as cut at its own end. The run warns when the casting is the only metal that ends there and the flat end of another metal body lies at its middle (`whole_body_at_cut_side`). It cannot find every such mistake, and a correct half casting can look the same by chance, so compare `domain.cut_faces` with what you cut. Bodies that overlap at the plane are an error: join them into one solid, or cut away the overlap. So is a body that widens from the plane by more than about one voxel per voxel, because the program cannot tell it from a round body that is not cut. `domain.cut_faces` of the result lists the bodies that are cut.
- A chill, a sleeve or a core that crosses the plane is cut there without a warning.
- An open top cannot point to a cut side.
- Take the modulus, the hot spots and the feeding zones from the whole casting. The geometric analysis takes the cut face for a cooling surface: half of a 60 mm cube gets a modulus of 7.5 mm instead of 10 mm. `check_hot_spots` needs the run of the whole casting as well.
- A casting that is not symmetric can be cut as well, without a warning. Each half then gives the time of its own mirrored copy, not that of the casting.
- The checks of the grid see only the given part. Where the plane cuts a wall along its middle, they take half the wall for its thickness: the automatic voxel spacing is finer than needed, and warnings can say that the grid is too coarse. The cell budget makes it finer as well, because half a model needs fewer cells. `spacing_m` avoids the finer spacing, but not all of the warnings.

## Metal in the voxels at the surface

A voxel is metal as a whole or not at all, so a wall that does not fit the grid has too much or too little metal there. The run corrects this: each metal voxel at the surface holds the metal that the model has there ([theory](theory/solidification-solver.md#metal-in-the-voxels-at-the-surface), [measured errors](measurements/metal-contents.md)). `metal_contents=False` switches it off, and then every metal voxel counts as full.

- `PreparedSolidification.casting_volume_m3` is the volume of the casting that the run counts, and `casting_voxel_volume_m3` that of its voxels. Compare both with `model_volume_m3`.
- The volumes of the bodies in the result count this metal. A voxel at the joint of two metal bodies holds metal of both and counts for the body it belongs to, so the sum is right, but the volume of each can be off. With a riser of 60 x 50 mm on a shelf of 13 mm, the volume of the casting was between 4.2 % too small and 4.9 % too large at voxels of 3.3 to 5 mm.
- Where the surfaces of overlapping bodies pass through one voxel, it counts as a whole, and the run warns when the metal can be off by more than 1 %.

## Estimate and limits

| Figure | How it is found |
| --- | --- |
| Time steps | from the step limit and the end time; an upper bound with `stop_when_solid` |
| Memory | from the number of cells, metal cells, metal bodies, output times, time steps, thermocouples and observers, measured for each time step of the solver; one of the caller counts as the NumPy step. The process can take about 15 % more, because the system does not get freed memory back at once |
| Duration | the first 3 steps are computed, timed and thrown away, and so are 3 of each kind where the run takes [longer steps in the mold](theory/solidification-solver.md#longer-steps-in-the-mold); only a guide, because it depends on what else runs, and an upper bound with `stop_when_solid` |

A run above a limit of `RunLimits` is refused with `RunRefusedError`, which carries the estimate and names every limit that is exceeded. With `stop_when_solid`, steps and duration are those up to the end time, so an end time far above the real freezing time can refuse a run that would be short: give one not far above the time you expect. `max_memory_bytes` holds for the preparation as well. It is checked before each pass of the voxel grid of the casting and before the box of a body is filled (16 bytes per voxel, the least it takes), before the voxels of the domain are filled, and before the first steps are computed. A pass can take more, which is not known before: measured up to 30 bytes per voxel for thin walls, and up to 0.3 GB for the samples that check the surface. So making the grid can go above the limit, to nearly twice as much for thin walls. The limit counts the arrays of the grid and the run, not the program itself. In a run refused before the first steps, the steps and the duration are `None`; one refused before the domain is filled also has no `metal_cells`, and its memory is a lower bound. A grid or domain above `max_cells` is refused with `CellLimitError`; for a given `spacing_m` the message names a spacing that fits. Without `spacing_m` the spacing is the finer of two: 4 voxels across the thinnest wall, and the one with which the domain has about `AUTO_SPACING_CELL_BUDGET` = 500,000 cells. `PreparedSolidification.spacing_source` and the provenance (`spacing`) say which. If the budget grid does not fit `max_cells`, the workflow takes the finest that does, without a warning: the wall still has its 4 voxels. If even the spacing for the wall does not fit, it takes about the finest spacing for which the domain, with the sand, and the box of each body fit (`fitting_spacing_m`), and the run warns that the limit set it (`spacing_m`) and when fewer than 4 voxels are left across the thinnest wall. With fewer than 2 left (`MIN_VOXELS_LEFT_ACROSS_WALL`) it refuses.

`check_cancelled` is called before each stage and before every time step, also those of the estimate. It must raise to stop, and that exception reaches the caller; what it returns is ignored, so `event.is_set` cancels nothing. A cancel that comes during the step in which the run ends has no effect. `report_stage` is called with the name of each stage; before the first step it and `report_trial` are the only signs of life.

`report_progress` is called with a `RunProgress` after the first step, then at most every 0.2 s, and after the last step. It holds the simulated time, the number of steps taken and the largest possible number, the solid share of the metal, and about how long the rest of the steps would take, at the mean speed so far (a run with longer steps in the mold gets faster after its first few hundred steps, so this is too long at first). With `stop_when_solid` the run usually ends much earlier, so show the solid share. The run is over when the function returns: in a run that ended early, the last report still names a remaining time. These functions are called in the thread of the run, which waits for them; an error they raise ends the run without a result.

`stop_requested` is asked after every step but the last. When it returns `True`, the run ends there and returns a result up to that time. The warning `stopped_at_s` and `run.result.stopped_by_caller` mark it; cells that were not fully solid have no solidification time, and solid metal could still have melted again later. If a cancel and a stop are requested in the same step, the stop wins. Before the first step there is nothing to keep: a stop asked for then takes effect after that step.

### Speed

The steps are calculated in C++ with one thread. More threads give exactly the same result. They are faster on an idle machine, but can be slower when other programs use the processors, so they are a choice of the caller:

```python
from functools import partial

from mrfoundry.solid import NativeUpdateStep

run_solidification(..., update_step=partial(NativeUpdateStep, threads=4))
```

`NumpyUpdateStep`, the reference in plain NumPy, gives the same temperatures and times bit for bit and takes about three times as long.

## Niyama value, liquid regions and hot spots

Observers calculate them during the run:

```python
niyama = Niyama(EvaluationTemperature(temperature_k=..., source="..."))
regions = LiquidRegions()
run = run_solidification(..., observers=[niyama, regions])
niyama.result.niyama_sqrt_k_sqrt_s_per_m
regions.result.isolated_regions
check = check_hot_spots(hot_spots, run.result, [regions.result])
run.warnings  # of the workflow, the solver and both observers
check.warnings  # of the comparison, only here
```

- Read the results of an observer only after the run has returned. A run that is stopped has them up to that time, with a warning. If the run raises an error, do not use the observers: they may be empty, hold an earlier run, or hold this one. The only exception is `ObserverFailedError`, see below.
- The memory of the observers is part of the estimate and counts for `RunLimits`. So `prepare_solidification` takes the observers, and `PreparedSolidification.run` uses those. `Niyama` counts 37 bytes for each voxel of the domain, sand included, and 56 more for each metal voxel. `LiquidRegions` counts 25 bytes for each voxel of the box around the metal and one for each voxel of the domain; it can need more when a large part of the metal becomes solid between two of its labelings (`every_steps`), or when the metal is in very many small separate parts. In two runs of the first kind the estimate was only 0.87 and 0.78 of the real peak: a plate of one voxel that froze all at once, and a cube labeled only at the start and the end (`every_steps=10**6`). So do not set `max_memory_bytes` close to the memory of the computer. The estimated duration counts an observer that has a method `step_duration_s(domain)`, the wall-clock time it takes per step in seconds, as `LiquidRegions` has (the mean over a run was below its value in 20 runs); it leaves out the time of the others, such as `Niyama`.
- An observer of your own needs a method `memory_bytes(domain)` that returns the most memory it holds at one time, as a whole number. Without the method there is a `TypeError` before the grid is made.
- Measured until all metal was solid, with fictitious materials, the native step with 2 threads for the memory and 1 for the time. The estimate is that for the steps of the run; the real one also counts the curves up to the end time. It is too high because the solver and the observers do not need their most at the same time.

  | Casting | Voxels (metal) | Observers | Peak memory of the arrays | Estimate | More time |
  | --- | --- | --- | --- | --- | --- |
  | Block of 200 x 200 x 100 mm, one region | 516,096 (256,000) | none | 45.0 MB | 45.6 MB | – |
  | Block of 200 x 200 x 100 mm, one region | 516,096 (256,000) | `LiquidRegions` | 45.1 MB | 52.5 MB | 13 % |
  | Block of 200 x 200 x 100 mm, one region | 516,096 (256,000) | `Niyama` | 70.5 MB | 79.0 MB | 18 % |
  | Block of 200 x 200 x 100 mm, one region | 516,096 (256,000) | both | 70.5 MB | 86.0 MB | not measured |
  | Plate with 25 lumps, 27 regions | 604,800 (162,400) | none | 48.6 MB | 49.3 MB | – |
  | Plate with 25 lumps, 27 regions | 604,800 (162,400) | `LiquidRegions` | 48.7 MB | 55.4 MB | 17 % |
  | Plate with 25 lumps, 27 regions | 604,800 (162,400) | `Niyama` | 75.1 MB | 80.8 MB | 16 % |
  | Plate with 25 lumps, 27 regions | 604,800 (162,400) | both | 75.1 MB | 86.9 MB | not measured |

  In a cube of 100 mm with much more sand around it (373,248 voxels, 64,000 of them metal) each observer took only a few percent more time.
- An observer that cannot work with the run, for example an evaluation temperature that no cell cools through, ends it with an error when the preparation is done.
- An observer that raises an error at the start or during the steps ends the run without a result; the error names the observer and the time in the run. One that raises after the last step, or returns a report that cannot be used, does not cost the result: `ObserverFailedError` has the finished run in `run`, with a warning, and it can be saved as always. The observers that it does not name in `observers` have their results.
- `cut_off_pockets(regions.result, run.result.domain)` takes from the regions the pockets of the casting that were cut off from every riser, as `mrf solidify --pockets` prints them: time, a place in the pocket, volume, share of the casting and the reason. It leaves out the gating and the parts of a pocket that fell apart later, and only counts pockets of fewer than `MIN_POCKET_CELLS` voxels. `has_riser` is `False` when no voxel is a riser; then each separate part of the casting is a pocket from the start.
- `save_solidification_run` saves the warnings and the settings of the observers, but not their results. `check_hot_spots` also takes the loaded run, with the regions still in memory.

## Warnings

A result outside a range of validity is never silent (rule 11). This table lists the warnings of ADR 0014 that apply to the results of this function. The tests named without a file are in `packages/mrf-workflow/tests/test_solidification_workflow.py` and check that the warning reaches the result of the workflow.

| Warning | Raised in | Quantity | Test |
| --- | --- | --- | --- |
| Nothing in the run is colder than the solidus, so the metal cannot become solid: the mold starts too hot and no outer side is colder | `mrfoundry.solid.run_setup` | `coldest_temperature_k` | `test_a_mold_too_hot_to_freeze_the_metal_is_known_before_the_run` |
| Material table does not cover the temperatures of the run | `mrfoundry.solid`: an error, not a warning, so there is no result | – | `test_a_table_that_does_not_cover_the_run_is_an_error` |
| Grid too coarse for the heated layer of the mold when the last metal is solid, or when the run ends before that | `mrfoundry.solid.grid_check` | `heated_mold_layer_voxels` | `test_a_thin_heated_layer_reaches_the_result` |
| Grid too coarse for the metal next to a chill when the last metal is solid, or when the run ends before that | `mrfoundry.solid.grid_check` | `heated_metal_layer_voxels` | in the solver: `test_the_layer_of_the_metal_counts_next_to_a_chill` in `packages/mrf-solid/tests/test_solidification_solver.py` |
| Grid too coarse for the freezing zone, so that the time between liquidus and solidus of a cell is too long | `mrfoundry.solid.local_time_check` | `freezing_zone_voxels` | `test_a_thin_freezing_zone_reaches_the_result` |
| Grid coarser than the thinnest wall allows | `mrfoundry.mesh.resolution` | `voxels_across_thinnest_wall` | `test_a_coarse_grid_reaches_the_result` |
| Thermocouple on the contact of two materials | `mrfoundry.solid.probes` | `thermocouple_on_contact` | `test_thermocouples_at_the_surface_of_the_casting_reach_the_result` |
| Thermocouple too near to another material to interpolate: it shows its voxel, in the sand up to hundreds of kelvin too low | `mrfoundry.solid.probes` | `thermocouple_near_contact` | `test_thermocouples_at_the_surface_of_the_casting_reach_the_result` |
| Outer sides of the mold box warm up or cool before the metal is solid | `mrfoundry.solid.solver` | `outer_mold_temperature_rise_k` | `test_a_small_mold_box_reaches_the_result` |
| Heat passes through a side of the mold box that is held at a temperature or cooled by convection before the metal is solid | `mrfoundry.solid.solver` | `outer_mold_heat_share` | `test_a_near_side_at_the_mold_temperature_reaches_the_result` |
| Voxel faces differ in area from the metal surface by more than 10 %, also with the correction for curved and oblique walls | `mrfoundry.mesh.material_domain` | `contact_area_ratio` | `test_a_ball_shown_too_coarsely_reaches_the_result` |
| Metal lies in parts so thin that no voxel there is metal, so the run leaves it out | `mrfoundry.mesh.material_domain` | `metal_without_cell_volume_m3` | in the grid: `test_metal_without_a_cell_is_named_with_its_volume` in `packages/mrf-mesh/tests/test_metal_contents.py` |
| Metal was added in parts much thinner than a voxel | `mrfoundry.mesh.material_domain` | `metal_added_volume_m3` | in the grid, in the same file: `test_metal_added_to_a_thin_sheet_is_named_with_its_volume` |
| Overlapping bodies leave the metal of some voxels open by more than 1 % | `mrfoundry.mesh.material_domain` | `metal_undecided_volume_m3` | `test_metal_that_the_contents_leave_open_reaches_the_result` |
| The metal in the voxels at the surface is not known, so every metal voxel counts as full | `mrfoundry.mesh.material_domain` | `metal_contents` | `test_unknown_metal_contents_reach_the_result` |
| Liquidus or solidus of the alloy contradicts its solid fraction table | `mrfoundry.solid.run_setup` | `<alloy>.liquidus_temperature_k`, `<alloy>.solidus_temperature_k` | in the solver: `test_a_freezing_range_that_contradicts_the_table_warns` in `packages/mrf-solid/tests/test_solidification_solver.py`. An alloy with an enthalpy table is not checked: it has no solid fraction, and the two values alone set the solidification times |
| Heat of an exothermic sleeve is left out | `mrfoundry.solid.run_setup` | `sleeve_reaction_heat` | `test_moisture_and_sleeves_reach_the_result` |
| Heat to evaporate the moisture of the sand is left out | `mrfoundry.solid.run_setup` | `sand_moisture_evaporation_heat` | `test_moisture_and_sleeves_reach_the_result` |
| Open metal surface: covers and radiation are left out | `mrfoundry.solid.run_setup` | `open_metal_surface_area_m2` | `test_a_plate_cools_through_its_open_top_as_calculated_by_hand` |
| Height of the mold above an open top not given | `mrfoundry.workflow.solidification` | `mold_height_above_open_top_m` | `test_the_mold_can_end_level_with_an_open_top` |
| Voxel faces of an open top differ in area from it | `mrfoundry.mesh.material_domain` | `voxel_open_top_area_ratio` | `test_a_round_riser_freezes_later_with_an_insulated_open_top` |
| Alloy family other than cast steel | `mrfoundry.solid.run_setup` | `solidification_alloy_family` | `test_another_alloy_family_reaches_the_result` |
| The model of the casting holds several separate bodies, which get one time | `mrfoundry.workflow.solidification` | `separate_bodies_in_casting` | `test_two_castings_in_one_model_give_a_warning` |
| The model of one riser holds several separate bodies, which get one time | `mrfoundry.workflow.solidification` | `separate_bodies_in_riser` | `test_separate_risers_in_one_model_give_one_warning_per_model` |
| Symmetry plane in the mold, so it does not cut the casting | `mrfoundry.workflow.solidification` | `symmetry_plane_in_mold` | `test_a_symmetry_plane_in_the_mold_gives_a_warning` |
| An observer failed after the last step, so its results are missing | `mrfoundry.workflow.solidification` | `solidification_observer_failed` | `test_an_observer_that_fails_after_the_last_step_does_not_lose_the_run` |
| Only other metal reaches a side without sand, not the casting | `mrfoundry.workflow.solidification` | `casting_not_at_symmetry_plane` | `test_an_uncut_runner_through_the_plane_gives_a_warning` |
| A body, a chill, a sleeve or a separate part ends one or two layers of sand voxels before a cut side | `mrfoundry.mesh.material_domain` | `cut_face_gap` | `test_a_riser_that_just_misses_the_plane_gives_a_warning` |
| A body is too thin for a voxel at a cut side | `mrfoundry.mesh.material_domain` | `thin_end_at_cut_side` | `test_an_end_that_is_too_thin_for_the_grid_gives_a_warning` in `packages/mrf-mesh/tests/test_material_domain.py` |
| One metal body is cut where another one has its middle | `mrfoundry.mesh.material_domain` | `whole_body_at_cut_side` | `test_a_whole_casting_beside_a_cut_riser_gives_a_warning` |
| A chill, a sleeve or a core loses cells to metal | `mrfoundry.mesh.material_domain` | `domain_body_lost_cells_share` | `test_bodies_that_do_not_meet_as_drawn_give_warnings` |
| The grid has mold between bodies that touch or almost touch | `mrfoundry.mesh.material_domain` | `domain_body_gap_opened` | `test_bodies_that_do_not_meet_as_drawn_give_warnings` |
| The grid closes a narrow gap between two bodies | `mrfoundry.mesh.material_domain` | `domain_body_gap_closed` | `test_bodies_that_do_not_meet_as_drawn_give_warnings` |
| A body has no contact with the casting | `mrfoundry.mesh.material_domain` | `domain_body_without_metal_contact` | `test_bodies_that_do_not_meet_as_drawn_give_warnings` |
| A body with an open top has a second, lower top | `mrfoundry.mesh.material_domain` | `domain_second_top_cells` | `test_a_second_top_and_metal_above_an_open_top_give_warnings` |
| Metal above the level of an open top it is connected to | `mrfoundry.mesh.material_domain` | `domain_metal_layers_above_open_top` | `test_a_second_top_and_metal_above_an_open_top_give_warnings` |

The result also holds the warnings of the import, the grid, the bodies (for example a chill cut by the mold box), metal that is not solid at the end, a run that the caller stopped, values without a source or of low confidence, and materials of the run that a draft profile holds or changes.

`PreparedSolidification.warnings` has the warnings that are known before the run, and the result has them again, first and in the same order, followed by those of the run. Known before the run is what the import, the inputs, the materials, the grid, the domain and the places of the thermocouples show: in the table, every warning raised in `mrfoundry.mesh.resolution`, `mrfoundry.mesh.material_domain`, `mrfoundry.solid.run_setup`, `mrfoundry.solid.probes` and `mrfoundry.workflow.solidification`, except that of a failed observer. Only the run gives the others: those about the heated layers, the freezing zone, the sides of the mold box, the observers and metal that is not solid at the end.

`save_solidification_run(run, "results.h5")` saves the result with all these warnings and the sources of the two temperatures. `save_solidification_result(run.result, ...)` would leave them out; see [solidification-results-format.md](solidification-results-format.md).

## The time of each riser

`run.regions` gives one time for all risers together, that of the last one. `run.bodies` gives the time of each metal body, so it shows a small riser that is solid long before the others:

```python
for body in run.bodies:
    print(body.name, body.category, body.volume_m3, body.last_solidification_time_s)
```

- The casting comes first, then the other metal bodies in the order of the inputs. Chills, sleeves and cores are not in the list.
- The volume is that of the metal in the voxels the body keeps. A voxel where two bodies overlap belongs to one of them only, so the volume can be smaller than that of the drawn body.
- The time is `None` when part of the body was not solid at the end of the run, or when it has no voxel (`volume_m3` is 0; the run warns about it).
- Two risers in one file, or a gating system, are one body and have one time. Give each riser as a body of its own; the run warns when the model of the casting or of one riser holds several bodies. Bodies that touch, or that a runner in the same model joins, count as one.

`compare_risers_with_casting` tells which was solid first, each riser or the last voxel of the casting:

```python
for riser in compare_risers_with_casting(run.bodies, run.result.end_time_s):
    print(riser.describe())
# Riser 'small': solid 2.74 s before the last voxel of the casting (riser 2.52 s, casting 5.26 s).
print(RISER_COMPARISON_LIMITS)
```

`order` is `before`, `after`, `same` or `unknown`, and `solid_after_casting_s` is the difference in seconds, negative when the riser was solid first. If only one of the two was solid at the end of the run, that one was first: the order is known, the difference is `None`, and `describe()` says how large it is at least, unless the time is that of the end of the run. The order is unknown when neither was solid, or when one has no voxel. If the run ended before all metal was solid, a body that was solid can still have melted again later.

`describe_early()` gives a line for the table of results when the riser was solid before the casting, and `None` for any other riser: `riser 'small' was solid after 2.521 s, before the casting (5.257 s): from then on it feeds nothing`. It is an observation of the calculated times, without a threshold. `mrf solidify` prints it in a line `note on body ...:`. With `separate_castings=True`, which `mrf solidify` uses when the run warned about separate bodies in the casting model, the line also says that the riser is compared with all of them together, and that the casting it feeds may have been solid first.

It is not a verdict:

- It compares with the whole casting, not with the part that the riser is meant to feed. A small riser on a thin part can be solid before a thick part that belongs to another riser, and still do its work.
- When the casting model holds several castings, it compares with the last of them. A riser can then be `before` the casting although its own casting was solid first. The run warns about such a model.
- A small difference can come from the voxel grid alone, and so can its sign, because a riser and the casting get a little more or fewer voxels than they are drawn with. Repeat the run with a smaller voxel.
- It does not cover the riser necks, the feeding distance or centerline porosity. A riser that is solid after the casting can still fail to feed it, for example because its neck froze early.

The comparison is not in the results file, because it follows from the times there: `compare_risers_with_casting([BodyTimes(**body) for body in result.workflow_provenance["bodies"]], result.end_time_s)`. Check first that both are there: `bodies` is `None` when the result comes from a file of format version 3, and `workflow_provenance` is `None` for a file of version 2 or one written by `save_solidification_result`.

## Limits of the model

- Half a casting in a box with sand on all sides gives a time that is too short, because the cut face gives off heat to that sand: 28 % for a bar of 80 x 40 x 40 mm cut across its length, 40 to 50 % for a cube, little for a long bar. The program cannot tell that a model is a half, so it warns only when `outer.sides` has a `SymmetryPlane` for a side with sand. Give half a casting as described in "Half a casting".
- A `SymmetryPlane` on a side with sand is right only when the mold holds the mirror image of the casting at the same distance on the other side of the plane.
- Insulating and exothermic covers of an open riser are not modeled, and neither is radiation.
- On curved and oblique walls the heat transfer coefficient is reduced to make up for the larger area of the voxel faces. The correction is an average over about 2 voxels, so it is less exact at edges, and it is missing where the triangles of a metal body are not consistently oriented (the run warns).
- The check of the area after that correction leaves out the slits between metal bodies that touch on a curved face, where the grid closes them and they are no wider than the error that a STEP import recorded for its facets; `contact_gap_area_m2` of the interface says how much was left out. An STL file records no such error, so the run can warn that the area is too small when bodies of STL files touch on a curved face, although it is right.
- The results stay in memory; nothing is stored in the project.
