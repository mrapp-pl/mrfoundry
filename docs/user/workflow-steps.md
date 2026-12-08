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

Paths are relative to the repository root. `app/` is `packages/mrf-app/src/mrfoundry/app/`.

1. **Import:** menus `app/main_window.py:455` and `app/main_window.py:474`; STL unit dialog
   `app/main_window.py:775`; size, watertightness and surface area `app/model_panel.py:116-123`;
   volume `app/model_panel.py:150`; the mass is a `TODO(source)` at `app/model_panel.py:127-128`;
   `mrf import` `app/cli.py:198`.
2. **Orientation:** menu `app/main_window.py:495-498`; no proposals, see the `TODO` at
   `app/main_window.py:376-378`; `mrf set-mold --top` `app/cli.py:249` and `app/cli.py:262`.
3. **Parting:** panel `app/parting_plane_panel.py:218` and `app/parting_plane_panel.py:228`;
   undercut note `app/parting_plane_panel.py:241`; `mrf set-mold --parting-height`
   `app/cli.py:268`.
4. **Alloy and mold:** the field `alloy_id` at
   `packages/mrf-project/src/mrfoundry/project/models.py:329-331`; the report row at
   `packages/mrf-report/src/mrfoundry/report/html.py:151`. No code in `packages/mrf-app/` sets it.
5. **Modulus analysis:** menu `app/main_window.py:483` and `app/main_window.py:487`; dialog
   `app/analysis_resolution.py:215`; modulus stage
   `packages/mrf-workflow/src/mrfoundry/workflow/distance_analysis.py:207`; `mrf analyze` and
   `mrf run` `app/cli.py:223` and `app/cli.py:234`; `mrf hot-spots` `app/cli_hot_spots.py:78`,
   with `--convergence` at `app/cli_hot_spots.py:107` and `--riser-zone` at
   `app/cli_hot_spots.py:115`; not stored: `app/cli_hot_spots.py:11-12` and
   `app/feeding_zone_panel.py:5`.
6. **Risers:** feeding routes note `app/feeding_zone_panel.py:503-504`; riser sizing rules
   `packages/mrf-rules/src/mrfoundry/rules/riser.py:317` (`size_cylindrical_riser`) and
   `packages/mrf-rules/src/mrfoundry/rules/riser.py:411` (`riser_feed_volume_check`). No package
   outside `packages/mrf-rules/` imports `mrfoundry.rules`.
7. **Gating system:** gating rules `packages/mrf-rules/src/mrfoundry/rules/gating.py:1-24`
   (module overview, G1 to G9). No package outside `packages/mrf-rules/` imports
   `mrfoundry.rules`.
8. **Yield:** no code in `packages/` computes the yield.
9. **STEP:** menu `app/main_window.py:467`; export `app/main_window_step.py:106`; validity check
   `app/step_export.py:135`; read-back check `app/step_export.py:170`; `mrf export-step`
   `app/cli.py:301`.
10. **Report:** menu `app/main_window.py:463`; export `app/main_window_report.py:163`; draft PDF
    `app/report_pdf.py:1`; `mrf report` `app/cli.py:280`; report sections
    `packages/mrf-report/src/mrfoundry/report/html.py:107-136`; mold top and parting plane
    `packages/mrf-report/src/mrfoundry/report/html.py:175-176`.
