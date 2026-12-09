# Getting started: your first session

This page walks through one session from the installer to a report and a STEP file. It only
points you to the reference pages for details, so read those when a step raises a question:
[desktop-app.md](../desktop-app.md) (the window and its menus), [cli.md](../cli.md) (the `mrf`
command) and [report.md](../report.md) (what each part of the report means). If something goes
wrong, see [troubleshooting.md](troubleshooting.md). The hot spot and feeding zone analysis
(**Analysis > Find hot spots**, after **Analyze**) is not part of this session; what it computes
and how to read its panel is in [hot-spots-and-feeding-zones.md](hot-spots-and-feeding-zones.md).

The names of menus, buttons and dialogs below are the English texts of the app, checked against
the `tr()` calls in `packages/mrf-app/src/mrfoundry/app/`. The app starts in Polish on a Polish
system; **Language** switches it ([Language](../desktop-app.md#language)).

## 1. Install and start

1. Run the installer, `mrfoundry-cast-design-<version>-setup.exe`
   ([installer/README.md](../../installer/README.md)).
2. Start **mrFOUNDRY Cast Design** from the Start menu. The window opens with a demo solid and
   the status bar says "Ready. Showing a demo solid." See
   [Starting the app](../desktop-app.md#starting-the-app).

The installer also installs the command-line tool `mrf.exe` in the same folder; it is not on
`PATH` ([cli.md](../cli.md)).

## 2. Open a casting model and choose the unit

1. **File > New project from model...** and pick an STL or STEP file. Use this entry, not
   **Open model...**: only a project keeps analysis results
   ([File menu](../desktop-app.md#file-menu)).
2. For an STL file the app asks "Length unit of the coordinates in <file name>:" in a dialog
   titled "STL unit". An STL file has no unit, so a wrong answer scales the whole model (by 1000
   for millimeters read as meters) ([STL unit question](../desktop-app.md#stl-unit-question)). A
   STEP file declares its own unit and the question does not appear.
3. Name the project file in "Save the new project". The suffix `.mrcast` is added if missing.
4. Look at the **Casting model** panel: "Size" must be the size you expect, and "Watertight"
   should read yes. The import warnings are listed under it
   ([The panels](../desktop-app.md#the-panels), [Warnings](../desktop-app.md#warnings)).

## 3. Mold top and parting plane (optional)

These two choices are stored in the project and shown in the report (rows "Mold top direction"
and "Parting plane"); the analysis in the next step does not use them.

- **Orientation > Mold top: +Z** (or one of the other five directions) says which side of the
  model is the mold top. The 3D view turns so that this side is up.
- In the **Parting plane** panel tick "Flat parting plane" and set "Height along the mold top:"
  in millimeters, or press "Mid-height". Choosing another mold top removes the plane, and the
  status bar says so.

Both changes mark the project as modified. **Analyze** (step 4) saves a modified project
before it starts, so they reach the file then, or when you press **File > Save** (step 6). The panel says "Undercuts
are not checked yet." and that is true: the app does not check the plane for undercuts.
[desktop-app.md](../desktop-app.md) does not describe these two yet; the code is in
`main_window.py` (`set_mold_top`, `set_parting_plane`) and `parting_plane_panel.py`.

## 4. Choose the analysis resolution and run the analysis

1. **Analysis > Analyze** (or the **Analyze** button on the tool bar) opens the dialog "Analysis
   resolution". With both options unticked, the voxel spacing is chosen automatically from the
   estimated thinnest wall, which is what `mrf analyze` does without options. Tick "Given
   thinnest wall thickness (mm):" or "Explicit voxel spacing (mm):" (or both) to override. The
   dialog starts with the choice of the project's last analysis, and `.` and `,` both work as
   the decimal separator. The same choices exist as `--thinnest-wall-mm` and `--spacing-mm` in
   [`mrf analyze`](../cli.md#mrf-analyze).
2. The status bar follows the stages. While the job runs, the actions that would conflict are
   disabled ([Analysis](../desktop-app.md#analysis),
   [Closing while the app works](../desktop-app.md#closing-while-the-app-works)). With a project
   open the result is stored in the project file at once.
3. When it ends the status bar says "Distance field ready. Voxel spacing <spacing> mm, warnings:
   <count>."

## 5. Read the field

The **Distance field** panel has the numbers, and its slider moves the slice through the model.
Read every warning there before you trust a number: the common ones are explained in
[Warnings](../desktop-app.md#warnings) and in [troubleshooting.md](troubleshooting.md#analysis).
The meaning of each number is in [The panels](../desktop-app.md#the-panels).

Note: [desktop-app.md](../desktop-app.md) still says the app offers no setting for the spacing
or the wall thickness; the dialog in step 4 is the current behavior.

## 6. Save

Analyses are saved when they finish. The mold top and the parting plane are saved when you
start an analysis (**Analyze** saves a modified project first; if that save fails, no analysis
starts), or when you press **File > Save** (status bar: "Project saved: <file>"). If you quit or open another project with
unsaved changes, the app asks "The project <name> has unsaved changes. Save them?"
([Saving](../desktop-app.md#saving-and-the-mrcast-file)).

## 7. Export the report

**File > Export report...** writes the report of the project (HTML, or a draft PDF when you choose the PDF file type) **as saved in its file**. With unsaved
changes the app asks first and offers "Save and export". The report file must differ from the project file
([Report](../desktop-app.md#report)). From a terminal the same report is
`mrf report project.mrcast -o report.html` ([cli.md](../cli.md#mrf-report)). How to read it:
[report.md](../report.md).

## 8. Export the casting as a STEP file

**File > Export STEP...** writes the solid stored in the project to a STEP file. It asks for
the file in the "Export STEP" dialog (suggested name: the project file name plus `-export`, for
example `part-export.step`; `.step` is added when the name has no STEP suffix). The file type
sets the schema: "STEP AP214" (the default) or "STEP AP242". When the file is written, the
status bar says "STEP file written: <file>"; if it cannot be written, a "Cannot export STEP"
message gives the reason ([STEP solid](../desktop-app.md#step-solid)).

Only a project made from a STEP model has a solid: **File > New project from model...** with a
STEP file stores it in the project's `cad/` folder, as `mrf import` does (so does **File > Save
as...** of a STEP model opened with **Open model...**). The action is disabled without a
project (also for a model opened with **Open model...**), for a project from an STL file, for a
project whose solid could not be stored (the app showed a "Solid not stored" warning when it
created the project) or that was made by an app version that did not store one yet, and while
the app is working. The solid is checked before and after writing, and nothing is written if a
check fails or if another program replaced the project file since it was opened.

From a terminal the same export is:

```text
mrf export-step project.mrcast -o out.step
```

Options (`--schema AP242`, `--solid`, `--force`), the checks and the exit codes:
[mrf export-step](../cli.md#mrf-export-step). In the Windows installer the program is `mrf.exe`
in the install folder.

## The same from a terminal

```text
mrf import part.step -o part.mrcast
mrf analyze part.mrcast
mrf report part.mrcast -o part.html
mrf export-step part.mrcast -o part-out.step
```

All commands and their output: [cli.md](../cli.md).
