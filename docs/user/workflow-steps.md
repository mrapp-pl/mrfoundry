# The eleven workflow steps: what the program does today

A casting engineer's work has eleven steps. This page says, for each step, what the program does
today in the desktop app and with the `mrf` command, and what it does not do yet. Details of the
window are in [desktop-app.md](../desktop-app.md) and of the command in [cli.md](../cli.md). A
step the program does not cover says so in the last column.

| # | Step | What the program does today | Not implemented yet |
|---|---|---|---|
| 1 | Import | Reads an STL or STEP model (**File > New project from model...**, **File > Open model...**, a model file dropped on the window, `mrf import`), asks for the unit of an STL file ("STL unit"), checks the surface and shows "Watertight: yes" or "Watertight: no", the size, the surface area and the volume in cm³. Import warnings are listed. | Mass (volume times density): there is no sourced density yet. |
| 2 | Orientation | **Orientation > Mold top: +Z** (and five other directions) records the mold top in the project; `mrf set-mold --top`. | The program does not propose 2-3 orientations. |
| 3 | Parting | The **Parting plane** panel ("Flat parting plane", "Mid-height") stores one flat plane in the project; `mrf set-mold --parting-height`. | Undercuts are not checked: the panel says "Undercuts are not checked yet." |
| 4 | Alloy and mold | **Material > Alloy...** (dialog "Alloy of the project") and `mrf set-alloy` store the alloy in the project, chosen from the alloys of the foundry profile; the report shows it. | Choosing the mold material. Nothing uses the alloy yet: the mass needs a density, and there is no sourced density yet. |
| 5 | Mesh | `mrf mesh` generates the voxel grid an analysis with the same grid options would use and prints its figures: voxel spacing, number of voxels, thinnest wall, voxel volume against model volume and the places where the grid is too coarse; `--surface-out` also writes the voxel surface as an STL or VTK file. | The app window does not generate the mesh on its own, only as part of an analysis (step 6). The generated mesh is not stored in the project. |
| 6 | Modulus analysis | **Analysis > Analyze** (dialog "Analysis resolution"), `mrf analyze`, `mrf run`: voxel grid, distance field, solidification modulus of the whole casting. **Analysis > Find hot spots** and `mrf hot-spots`: hot spots, feeding zones, necks, convergence check, feeding routes with the Heuvers check for riser zones you choose. | Hot spots and zones are not stored in the project. |
| 7 | Risers | Only the Heuvers check of feeding routes, for zones you mark as riser zones; a riser is assumed at the hot spot of its zone. | Riser sizing, shrinkage volume, feeding distance, riser neck dimensions, sleeves. Riser sizing rules exist in the code library, but neither the app nor `mrf` uses them. |
| 8 | Gating system | Nothing in the app or the command. | The whole step. Gating rules (pour time, choke area, ratios, velocities, filters) and a calculation from the casting model to the ingate velocities exist in the code library, but neither the app nor `mrf` uses them. |
| 9 | Yield | Nothing in the app or the command. | The whole step. |
| 10 | STEP | **File > Export STEP...** and `mrf export-step` write the solid stored in the project (AP214 or AP242) after a validity check; the file is read back and compared with the solid. | Only a project made from a STEP model has a solid, and only when the import could store it. |
| 11 | Report | **File > Export report...** and `mrf report` write an HTML report or a draft PDF of the saved project: project data (with the alloy, or not set), model import with mold top and parting plane, the stored analyses with their warnings, assumptions, sources and validity ranges, software versions and hashes. | The PDF is a draft. Hot spots, feeding zones, risers, gating and yield are not in the report. |

## The workflow steps panel

With a project open, the desktop app shows the same eleven steps in the "Workflow steps" panel
(on the left of the window by default; like the other panels it can be moved or closed). Its note says "The state of each step as stored in the project
file (read only)." Each row has the columns "Step", "State" and "Reason". The state is one of:

- "Done": the project holds the result of the step: a casting model is stored (1), a mold top
  is chosen (2), a parting plane is set (3), an alloy is stored (4), at least one stored
  analysis is current (6), a STEP solid is stored (10). An analysis is current when it ran on the
  casting model the project holds now and has a modulus computed with the current method
  version; an old analysis stored without a modulus does not count, and neither does one whose
  modulus is undefined because the voxels were too coarse for the casting: run that one again
  with a finer voxel size. The app stores a STEP solid only in a project made from a
  STEP model whose solid could be stored.
- "Not set": the project does not hold the result of the step yet, so steps 1, 2, 3, 4, 6 and 10
  show it until they are done. Some of them also give a reason:
  - Step 3 has the reason "The parting plane needs the mold top of step 2 first." while no mold
    top is chosen: the parting plane is measured along the mold top, so the app and `mrf set-mold`
    refuse a parting plane without one. Once a mold top is chosen, step 3 is "Not set" with no
    reason until a parting plane is set.
  - Step 4 has the reason "No alloy is set in the project." until an alloy is chosen (row 4
    above).
  - Step 6 has the reason "No stored analysis fits the current model and modulus method; run the
    analysis again." when the project holds analyses but none of them is current. Without any
    stored analysis it is "Not set" with no reason.
  - Step 10 stays "Not set" for good when the project has no STEP solid, and the reason says why
    (row 10 above): "The model is not a STEP file, so the project has no solid to export." in a
    project made from an STL file, and "The solid of the STEP model was not stored when the
    project was made." in a project made from a STEP model whose solid could not be stored (or
    made by an app version that did not store one yet). The program stores the solid only when
    it makes the project, so neither reason goes away later.
- "Not available yet": steps 7, 8 and 9, whatever the project holds, with the reasons "The
  program does not size risers yet.", "The program does not design the gating system yet." and
  "The yield needs the risers and the gating system."
- "Not tracked": steps 5 and 11, whatever the project holds. Step 5 has the reason "A generated
  mesh is not saved in the project file, so its state is unknown." and step 11 the reason "A
  report is not saved in the project file, so its state is unknown." Running `mrf mesh` or
  exporting a report does not change the panel.

The panel follows the project as the window holds it: a mold top, a parting plane or an alloy
you have just chosen shows as "Done" at once, before you save it, and removing the parting plane sets
step 3 back to "Not set". An analysis that `mrf analyze` stores in the file while the project
is open shows after **File > Save**, which merges it into the open project. The panel is hidden
without a project, also for a model opened with **File > Open model...**.

On the command line, [`mrf info`](../cli.md#mrf-info) prints the same states: its output ends
with one line per step, such as `workflow step 4 alloy_and_mold: not_set (alloy_not_set)`. It
reads only the saved project file, so changes not yet saved in an open window do not show there.
The lines carry fixed identifiers instead of the panel's translated texts: the step number and
name, then the state (`done`, `not_set`, `not_available_yet`, `not_tracked`) and, in
parentheses, the reason when the step has one. The `mrf info` section of cli.md lists all of
them.

## Where each row is in the code

Paths are relative to the repository root. `app/` is `packages/mrf-app/src/mrfoundry/app/`. A
cite such as `app/cli.py::_import` names a file and a function, class, method (`Class.method`)
or class field (`Class.field`) defined in it. The cites carry no line numbers, so they stay
right when the code around them moves.

1. **Import:** menus `app/main_window.py::MainWindow.retranslate_ui`; STL unit dialog
   `app/main_window.py::MainWindow.ask_stl_unit`; size, watertightness and surface area
   `app/model_panel.py::ModelPanel.info_text`; volume `app/model_panel.py::ModelPanel.volume_line`;
   the mass is a `TODO(source)` in `app/model_panel.py::ModelPanel.info_text`; `mrf import`
   `app/cli.py::_import`.
2. **Orientation:** menu `app/main_window.py::MainWindow.retranslate_ui`; no proposals, see the
   `TODO(orientation-proposal)` in `app/main_window.py::MainWindow.__init__`; `mrf set-mold --top`
   `app/cli_project_edit.py::add_project_edit_parsers` and
   `app/cli_project_edit.py::_set_mold`.
3. **Parting:** panel `app/parting_plane_panel.py::PartingPlanePanel.retranslate_ui`; undercut
   note `app/parting_plane_panel.py::PartingPlanePanel.hint_text`;
   `mrf set-mold --parting-height` `app/cli_project_edit.py::add_project_edit_parsers` and
   `app/cli_project_edit.py::_set_mold`.
4. **Alloy and mold:** the field
   `packages/mrf-project/src/mrfoundry/project/models.py::Project.alloy_id`; the report row in
   `packages/mrf-report/src/mrfoundry/report/html.py::_summary_section`; menu
   `app/main_window.py::MainWindow.retranslate_ui`; dialog
   `app/alloy_dialog.py::AlloyDialog.retranslate_ui`, set in the project by
   `app/alloy_dialog.py::set_alloy`; the alloys `app/alloy_choice.py::available_alloys`;
   `mrf set-alloy` `app/cli_project_edit.py::_set_alloy`. No mold material is stored.
5. **Mesh:** `mrf mesh` `app/cli_mesh.py::_mesh`, with its options in
   `app/cli_mesh.py::add_mesh_parser`, its figures in `app/cli_mesh.py::mesh_rows` and the surface
   file written by `app/cli_mesh.py::_write_surface`; the grid generator
   `packages/mrf-mesh/src/mrfoundry/mesh/generate.py::generate_voxel_grid`.
6. **Modulus analysis:** menu `app/main_window.py::MainWindow.retranslate_ui`; dialog
   `app/analysis_resolution.py::AnalysisResolutionDialog.retranslate_ui`; modulus stage
   `packages/mrf-workflow/src/mrfoundry/workflow/distance_analysis.py::analyze_casting_model`;
   `mrf analyze` and `mrf run` `app/cli_analysis.py::_analyze` and
   `app/cli_analysis.py::_run`; `mrf hot-spots` `app/cli_hot_spots.py::run_hot_spots`, with
   `--convergence` and `--riser-zone` in `app/cli_hot_spots.py::add_hot_spots_parser`; not
   stored: the module docstring of `app/cli_hot_spots.py` and
   `app/feeding_zone_panel.py::FeedingZonePanel.stored_text`.
7. **Risers:** feeding routes note `app/feeding_zone_panel.py::FeedingZonePanel.routes_text`;
   riser sizing rules `packages/mrf-rules/src/mrfoundry/rules/riser.py::size_cylindrical_riser`
   and `packages/mrf-rules/src/mrfoundry/rules/riser.py::riser_feed_volume_check`. No source code
   outside `packages/mrf-rules/` imports the riser sizing rules.
8. **Gating system:** gating rules G1 to G9, listed in the module docstring of
   `packages/mrf-rules/src/mrfoundry/rules/gating.py`, for example
   `packages/mrf-rules/src/mrfoundry/rules/gating.py::choke_area_m2` and
   `packages/mrf-rules/src/mrfoundry/rules/gating.py::filter_areas`. One library function calls
   them in sequence, from the casting model to the ingate velocities:
   `packages/mrf-workflow/src/mrfoundry/workflow/gating.py::calculate_gating`. Neither the app nor
   `mrf` calls it.
9. **Yield:** the mass balance
   `packages/mrf-analysis/src/mrfoundry/analysis/gating_inputs.py::mass_balance` gives the yield
   from the given density, riser volumes and gating mass; only
   `packages/mrf-workflow/src/mrfoundry/workflow/gating.py::calculate_gating` calls it. Neither the
   app nor `mrf` uses them.
10. **STEP:** menu `app/main_window.py::MainWindow.retranslate_ui`; export
    `app/main_window_step.py::export_step`; validity check and read-back check
    `app/step_export.py::export_loaded_solid`; `mrf export-step` `app/cli_step.py::_export_step`.
11. **Report:** menu `app/main_window.py::MainWindow.retranslate_ui`; export
    `app/main_window_report.py::export_report`; draft PDF `app/report_pdf.py::html_to_pdf_bytes`;
    `mrf report` `app/cli.py::_report`; report sections
    `packages/mrf-report/src/mrfoundry/report/html.py::_render`; mold top and parting plane
    `packages/mrf-report/src/mrfoundry/report/html.py::_import_section`.

The workflow steps panel: texts `app/workflow_steps_panel.py::WorkflowStepsPanel.retranslate_ui`
and `app/workflow_steps_panel.py::WorkflowStepsPanel.reason_text`; the state of each step
`app/workflow_status.py::workflow_status`; shown with a project
`app/main_window.py::MainWindow._set_project`. The `workflow step` lines of `mrf info`:
`app/cli.py::_print_workflow_steps`, called by `app/cli.py::_info`.
