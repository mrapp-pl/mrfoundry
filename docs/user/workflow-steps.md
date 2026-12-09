# The ten workflow steps: what the program does today

A casting engineer's work has ten steps. This page says, for each step, what the program does
today in the desktop app and with the `mrf` command, and what it does not do yet. Details of the
window are in [desktop-app.md](../desktop-app.md) and of the command in [cli.md](../cli.md). A
step the program does not cover says so in the last column.

| # | Step | What the program does today | Not implemented yet |
|---|---|---|---|
| 1 | Import | Reads an STL or STEP model (**File > New project from model...**, **File > Open model...**, `mrf import`), asks for the unit of an STL file ("STL unit"), checks the surface and shows "Watertight: yes" or "Watertight: no", the size, the surface area and the volume in cm³. Import warnings are listed. | Mass (volume times density): there is no sourced density yet. |
| 2 | Orientation | **Orientation > Mold top: +Z** (and five other directions) records the mold top in the project; `mrf set-mold --top`. | The program does not propose 2-3 orientations. |
| 3 | Parting | The **Parting plane** panel ("Flat parting plane", "Mid-height") stores one flat plane in the project; `mrf set-mold --parting-height`. | Undercuts are not checked: the panel says "Undercuts are not checked yet." |
| 4 | Alloy and mold | Nothing is chosen in the app or the command. | Choosing the alloy and the mold. The project has an alloy field that nothing sets yet; the report shows it as not set. |
| 5 | Modulus analysis | **Analysis > Analyze** (dialog "Analysis resolution"), `mrf analyze`, `mrf run`: voxel grid, distance field, solidification modulus of the whole casting. **Analysis > Find hot spots** and `mrf hot-spots`: hot spots, feeding zones, necks, convergence check, feeding routes with the Heuvers check for riser zones you choose. | Hot spots and zones are not stored in the project. |
| 6 | Risers | Only the Heuvers check of feeding routes, for zones you mark as riser zones; a riser is assumed at the hot spot of its zone. | Riser sizing, shrinkage volume, feeding distance, riser neck dimensions, sleeves. Riser sizing rules exist in the code library, but neither the app nor `mrf` uses them. |
| 7 | Gating system | Nothing in the app or the command. | The whole step. Gating rules (pour time, choke area, ratios, velocities, filters) exist in the code library, but neither the app nor `mrf` uses them. |
| 8 | Yield | Nothing in the app or the command. | The whole step. |
| 9 | STEP | **File > Export STEP...** and `mrf export-step` write the solid stored in the project (AP214 or AP242) after a validity check; the file is read back and compared with the solid. | Only a project made from a STEP model has a solid, and only when the import could store it. |
| 10 | Report | **File > Export report...** and `mrf report` write an HTML report or a draft PDF of the saved project: project data (the alloy shows as not set), model import with mold top and parting plane, the stored analyses with their warnings, assumptions, sources and validity ranges, software versions and hashes. | The PDF is a draft. Hot spots, feeding zones, risers, gating and yield are not in the report. |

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
   `app/cli.py::_parser` and `app/cli.py::_set_mold`.
3. **Parting:** panel `app/parting_plane_panel.py::PartingPlanePanel.retranslate_ui`; undercut
   note `app/parting_plane_panel.py::PartingPlanePanel.hint_text`;
   `mrf set-mold --parting-height` `app/cli.py::_parser` and `app/cli.py::_set_mold`.
4. **Alloy and mold:** the field
   `packages/mrf-project/src/mrfoundry/project/models.py::Project.alloy_id`; the report row in
   `packages/mrf-report/src/mrfoundry/report/html.py::_summary_section`. No code in
   `packages/mrf-app/` sets it.
5. **Modulus analysis:** menu `app/main_window.py::MainWindow.retranslate_ui`; dialog
   `app/analysis_resolution.py::AnalysisResolutionDialog.retranslate_ui`; modulus stage
   `packages/mrf-workflow/src/mrfoundry/workflow/distance_analysis.py::analyze_casting_model`;
   `mrf analyze` and `mrf run` `app/cli.py::_analyze` and `app/cli.py::_run`; `mrf hot-spots`
   `app/cli_hot_spots.py::run_hot_spots`, with `--convergence` and `--riser-zone` in
   `app/cli_hot_spots.py::add_hot_spots_parser`; not stored: the module docstring of
   `app/cli_hot_spots.py` and `app/feeding_zone_panel.py::FeedingZonePanel.stored_text`.
6. **Risers:** feeding routes note `app/feeding_zone_panel.py::FeedingZonePanel.routes_text`;
   riser sizing rules `packages/mrf-rules/src/mrfoundry/rules/riser.py::size_cylindrical_riser`
   and `packages/mrf-rules/src/mrfoundry/rules/riser.py::riser_feed_volume_check`. No package
   outside `packages/mrf-rules/` imports `mrfoundry.rules`.
7. **Gating system:** gating rules G1 to G9, listed in the module docstring of
   `packages/mrf-rules/src/mrfoundry/rules/gating.py`, for example
   `packages/mrf-rules/src/mrfoundry/rules/gating.py::choke_area_m2` and
   `packages/mrf-rules/src/mrfoundry/rules/gating.py::filter_areas`. No package outside
   `packages/mrf-rules/` imports `mrfoundry.rules`.
8. **Yield:** no code in `packages/` computes the yield.
9. **STEP:** menu `app/main_window.py::MainWindow.retranslate_ui`; export
   `app/main_window_step.py::export_step`; validity check and read-back check
   `app/step_export.py::export_loaded_solid`; `mrf export-step` `app/cli.py::_export_step`.
10. **Report:** menu `app/main_window.py::MainWindow.retranslate_ui`; export
    `app/main_window_report.py::export_report`; draft PDF `app/report_pdf.py::html_to_pdf_bytes`;
    `mrf report` `app/cli.py::_report`; report sections
    `packages/mrf-report/src/mrfoundry/report/html.py::_render`; mold top and parting plane
    `packages/mrf-report/src/mrfoundry/report/html.py::_import_section`.
