# The ten workflow steps: what the program does today

A casting engineer's work has ten steps. This page says, for each step, what the program does
today in the desktop app and with the `mrf` command, and what it does not do yet. Details of the
window are in [desktop-app.md](../desktop-app.md) and of the command in [cli.md](../cli.md). A
step the program does not cover is marked "not in this version".

| # | Step | What the program does today | Not in this version |
|---|---|---|---|
| 1 | Import | Reads an STL or STEP model (**File > New project from model...**, **File > Open model...**, `mrf import`), asks for the unit of an STL file ("STL unit"), checks the surface and shows "Watertight: yes" or "Watertight: no", the size, the surface area and the volume in cm³. Import warnings are listed. | Mass (volume times density) is not shown. |
| 2 | Orientation | **Orientation > Mold top: +Z** (and five other directions) records the mold top in the project; `mrf set-mold --top`. | The program does not propose 2-3 orientations. |
| 3 | Parting | The **Parting plane** panel ("Flat parting plane", "Mid-height") stores one flat plane in the project; `mrf set-mold --parting-height`. | Undercuts are not checked: the panel says "Undercuts are not checked yet." |
| 4 | Alloy and mold | Nothing is chosen in the app or the command. | Not in this version. The project has an `alloy_id` field that nothing sets yet. |
| 5 | Modulus analysis | **Analysis > Analyze** (dialog "Analysis resolution"), `mrf analyze`, `mrf run`: voxel grid, distance field, solidification modulus of the whole casting. **Analysis > Find hot spots** and `mrf hot-spots`: hot spots, feeding zones, necks, convergence check, feeding routes with the Heuvers check for riser zones you choose. | Hot spots and zones are not stored in the project. |
| 6 | Risers | Only the Heuvers check of feeding routes, for zones you mark as riser zones ("A riser is assumed at the hot spot of its zone"). | Not in this version: riser sizing, shrinkage volume, feeding distance, neck dimensions, sleeves. |
| 7 | Gating system | - | Not in this version. |
| 8 | Yield | - | Not in this version. |
| 9 | STEP | **File > Export STEP...** and `mrf export-step` write the solid stored in the project (AP214 or AP242) after a validity and read-back check. | Only a project made from a STEP model has a solid. |
| 10 | Report | **File > Export report...** and `mrf report` write an HTML report or a draft PDF of the saved project. | The PDF is a draft. |

TODO(verify): steps 6 to 8 and the report contents are being checked against the code; the
supervisor's cloud session continues from here. Code references for each row are in the pull
request description.
