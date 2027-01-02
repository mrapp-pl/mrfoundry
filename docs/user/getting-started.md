# Getting started: your first session

This page walks through one session from the installer to a report and a STEP file. The details
are in the reference pages: [desktop-app.md](../desktop-app.md) (the window and its menus),
[cli.md](../cli.md) (the `mrf` command) and [report.md](../report.md) (what each part of the
report means). They are not part of the guide inside the app (**Help > User guide**), so links to
them do not open there; read them in a web browser at
`https://github.com/mrapp-pl/mrfoundry/tree/main/docs`. If something goes wrong, see
[troubleshooting.md](troubleshooting.md). The hot spot and feeding zone analysis
(**Analysis > Find hot spots**, after **Analyze**) is not part of this session; what it computes
and how to read its panel is in [hot-spots-and-feeding-zones.md](hot-spots-and-feeding-zones.md).

The names of menus, buttons and dialogs below are the English texts of the app, checked against
the `tr()` calls in `packages/mrf-app/src/mrfoundry/app/`. The app starts in Polish on a Polish
system. To see the names used here, choose **Język > English** in the Polish app (the same menu is
**Language > English** in the English app); **Język > Polski** or **Language > Polski** switches
back. The switch takes effect at once and is kept for the next start
([Language](../desktop-app.md#language)).

## 1. Install and start

1. Run the installer, `mrfoundry-cast-design-<version>-setup.exe`
   ([installer/README.md](../../installer/README.md)), and accept the license.
2. Start **mrFOUNDRY Cast Design** from the Start menu. The window opens with a demo solid and
   the status bar says "Ready. Showing a demo solid." See
   [Starting the app](../desktop-app.md#starting-the-app).

The installer also installs the command-line tool `mrf.exe` in the same folder:
[how to call it](#call-mrf-in-powershell-on-windows).

The window remembers its size, position and maximized state, and where each panel sits (docked
or floating), when it closes, and opens the same way at the next start. Whether a panel is shown
still depends on what is open, so each panel stays hidden until it has something to show
([The window](../desktop-app.md#the-window)).

## 2. Open a casting model and choose the unit

1. **File > New project from model...** and pick an STL or STEP file. Use this entry, not
   **Open model...**: only a project keeps analysis results
   ([File menu](../desktop-app.md#file-menu)). Dropping one STL or STEP file on the window from
   the file manager does the same as this entry with that file
   ([Drag and drop](../desktop-app.md#drag-and-drop)). If you opened a model with **Open
   model...** after all, **File > Save as...** creates a project from it; an analysis you ran
   before that is not stored in the new project, so run **Analyze** again. The app asks before it
   clears the results ("Analysis results will be lost").
2. For an STL file the app asks "Length unit of the coordinates in \<file name>:" in a dialog
   titled "STL unit". An STL file has no unit, so a wrong answer scales the whole model (by 1000
   for millimeters read as meters) ([STL unit question](../desktop-app.md#stl-unit-question)). A
   STEP file declares its own unit and the question does not appear.
3. Name the project file in "Save the new project". The suffix `.mrcast` is added if missing.
4. Look at the **Casting model** panel: "Size" must be the size you expect, and "Watertight"
   should read yes ([The panels](../desktop-app.md#the-panels)). The import warnings are listed
   under it. What they mean and what to do:
   [the size](troubleshooting.md#the-model-is-1000-times-too-large-or-too-small),
   [not watertight](troubleshooting.md#the-surface-is-not-watertight),
   [the other warnings](troubleshooting.md#other-import-warnings).

   Use the model of the whole casting, not a half cut at a plane of symmetry. The analysis takes
   the cut face for casting surface, so the modulus of the casting comes out too small and a hot spot
   can be lost, and no warning says so
   ([why](hot-spots-and-feeding-zones.md#use-the-whole-casting-not-a-half-model)).
5. The "Workflow steps" panel (on the left by default) lists the eleven steps of the casting engineer's
   workflow with the state of each in the open project: "Done", "Not set" or "Not
   tracked", and for some steps a reason, such as "No alloy is set in the project." It is read
   only and appears when a project is opened or created. What each step means and what the program does
   for it: [The workflow steps panel](workflow-steps.md#the-workflow-steps-panel).

   Choosing an alloy is optional in this session: the report shows it, but nothing else uses it
   yet (row 4 of [the workflow steps](workflow-steps.md)). In the Windows installation, skip it:
   that installation cannot load a foundry profile today, because it does not include the public
   materials a profile builds on, and the dialog says "There is no alloy to choose: this
   installation has no public materials, so no foundry profile can be loaded."

   When you run the app from the source code, the alloys come from a foundry profile: a directory
   with a foundry's own parameters, presets, records, tables and materials. The program comes
   without one. Choose the directory first with **File > Foundry profile > Choose directory...**,
   then the alloy with **Material > Alloy...** ([Alloy](../desktop-app.md#alloy)). Without a
   profile the dialog says "There is no alloy to choose: no foundry profile is loaded. Choose one
   with File > Foundry profile."

   On the command line, [`mrf set-alloy`](../cli.md#mrf-set-alloy) needs `--alloy` (the alloy id)
   and either `--profile` (a foundry profile directory) or `--materials` (a materials directory).
   In the Windows installation it also needs `--public-materials` (the `data/materials` directory
   of the source code).

## 3. Mold top and parting plane (optional)

These two choices are stored in the project and shown in the report (rows "Mold top direction"
and "Parting plane"); the analysis in the next step does not use them.

- **Orientation > Mold top: +Z** (or one of the other five directions) says which side of the
  model is the mold top. The 3D view turns so that this side is up.
- **Orientation > Reset view** moves the camera so that the whole model is shown again, after
  you zoomed or panned away from it. The viewing direction is kept, and the mold top does not
  change. The same command is also at the bottom of the **View** menu. It works whenever the
  3D view shows a model, also while the app works
  ([Orientation menu](../desktop-app.md#orientation-menu)).
- In the **Parting plane** panel tick "Flat parting plane" and set "Height along the mold top:"
  in millimeters, or press "Mid-height". Choosing another mold top removes the plane, and the
  status bar says so.

Both changes mark the project as modified. **Analyze** (step 4) saves a modified project
before it starts, so they reach the file then, or when you press **File > Save** (step 6). The panel says "Undercuts
are not checked yet." and that is true: the app does not check the plane for undercuts.
Details: [Mold top and parting plane](../desktop-app.md#mold-top-and-parting-plane).

## 4. Choose the analysis resolution and run the analysis

The analysis cuts the model into a grid of small cells, called voxels. The *voxel spacing* is the
edge length of one cell along x, y and z. For each voxel inside the casting the analysis computes the distance to
the surface of the casting; these distances together are the *distance field*.

1. **Analysis > Analyze** (or the **Analyze** button on the tool bar) opens the dialog "Analysis
   resolution". With both options unticked, the voxel spacing is chosen automatically from the
   estimated thinnest wall, and finer where the hot spots need it, which is what `mrf analyze` does without options. Tick "Given
   thinnest wall thickness (mm):" or "Explicit voxel spacing (mm):" (or both) to override. The
   dialog starts with the choice of the project's last analysis, and `.` and `,` both work as
   the decimal separator. The same choices exist as `--thinnest-wall-mm` and `--spacing-mm` in
   [`mrf analyze`](../cli.md#mrf-analyze).
2. The status bar follows the stages. While the job runs, the actions that would conflict are
   disabled ([Analysis](../desktop-app.md#analysis),
   [Closing while the app works](../desktop-app.md#closing-while-the-app-works)). To stop the
   analysis, press **Cancel** in the status bar or choose **Analysis > Cancel the running
   operation** ([Canceling a job](../desktop-app.md#canceling-a-job)). With a project
   open the result is stored in the project file at once.
3. When it ends the status bar says "Distance field ready. Voxel spacing \<spacing> mm, warnings:
   \<count>."

## 5. Read the field

The **Distance field** panel has the numbers, and its slider moves the slice through the model.
Read every warning there before you trust a number: the analysis warnings are explained in
[troubleshooting.md](troubleshooting.md#analysis-warnings). The import warnings of the
model, explained in step 2, are listed there too.

The numbers a first session needs:

- "Voxel spacing": the edge lengths of one voxel along x, y and z.
- "Thinnest wall": the thickness of the thinnest wall, marked "(estimate)" when the app estimated
  it (with its uncertainty after ±, unless the estimate is fewer than four voxels across or a
  warning names a narrow place that is thinner) or "(given)" when you entered it. "not found" or
  "not determined" means that the voxel grid gives no reliable figure. The reason stands in
  brackets: "part of the solid is not resolved" or "separate bodies nearly touch".
  The estimate is the diameter of the largest ball that fits into the thinnest section, so a rib with
  draft reads thicker than its tip.
- "Voxels across the thinnest wall": how many voxels fit across that wall, with the required
  minimum in brackets. Fewer voxels than the minimum give a warning. Often there are many more: the
  hot spots need a finer grid than the wall, so the program refines a small grid to about 1 million
  cells, and once more, to about 50 million, when hot spots stay
  unclear (not when the grid has more than half of that already). The ± of the thinnest wall
  belongs to the coarser grid that the wall was estimated on.
- "Maximum distance": the radius of the largest sphere inside the casting. In brackets stands the
  largest distance from a voxel center to the surface, which can be up to half a voxel diagonal
  smaller. The colors of the slice run from 0 at the surface to the value in brackets.
- "Solidification modulus": the main result, M = V/A of the whole casting. V is the volume of the
  casting, and A is its cooling area: the surface of the model without the faces where its separate
  bodies touch or overlap.
  If walls are thinner than a voxel, the line says that it is not for a riser: take the value for a
  riser from the feeding zones, or give a finer voxel spacing.
- "Volume V": exact for most models. For models drawn as several bodies that overlap, V can be
  estimated in part; a warning then says how accurate it is. For a few models V is counted in whole
  voxels instead. The line "Voxel volume vs
  model volume" then says how far V is from the volume of the model, an error that the modulus
  carries, and a warning says what to do.

The other lines of the panel are explained in
[Distance field](../desktop-app.md#distance-field).

## 6. Save

Analyses are saved when they finish. The mold top, the parting plane and the alloy are saved when
you start an analysis (**Analyze** saves a modified project first; if that save fails or is cancelled, no
analysis starts), or when you press **File > Save** (status bar: "Project saved: \<file>"). If you quit or open another project with
unsaved changes, the app asks "The project \<name> has unsaved changes. Save them?"
([Saving](../desktop-app.md#saving-and-the-mrcast-file)). It also asks when the project file
[may lack earlier analyses](troubleshooting.md#the-analysis-finished-but-it-could-not-be-stored-in-the-project).

**File > Save as...** writes the project, unsaved changes included, to a new file in the dialog
"Save project as" (the suffix `.mrcast` is added if missing); the window then works with the new
file, and the old file is not changed. The status bar says "Project saved: \<file>"
([Save as](../desktop-app.md#save-as)). On Windows the shortcut of Save as is Ctrl+Shift+S, and
the shortcut of **File > Quit** is Ctrl+Q; on other systems both use the system's standard keys
([Keyboard shortcuts](keyboard-shortcuts.md)). Quit and its shortcut are disabled while the app
works, and Quit asks about saving, as described above.

## 7. Export the report

**File > Export report...** writes the report of the project (HTML, or a draft PDF when you choose the PDF file type) **as saved in its file**. With unsaved
changes, or when the file [may lack earlier analyses](troubleshooting.md#the-analysis-finished-but-it-could-not-be-stored-in-the-project),
the app asks first and offers "Save and export". The report file must differ from the project file
([Report](../desktop-app.md#report)). From a terminal the same report is
`mrf report project.mrcast -o report.html` ([cli.md](../cli.md#mrf-report)). How to read it:
[report.md](../report.md). To have a gating calculation in the report too, see
[Put the calculation into the project report](gating.md#put-the-calculation-into-the-project-report).

## 8. Export the casting as a STEP file

**File > Export STEP...** writes the solid stored in the project to a STEP file. It asks for
the file in the "Export STEP" dialog (suggested name: the project file name plus `-export`, for
example `part-export.step`; `.step` is added when the name has no STEP suffix). The file type
sets the schema: "STEP AP214" (the default) or "STEP AP242". When the file is written, the
status bar says "STEP file written: \<file>"; if it cannot be written, a "Cannot export STEP"
message gives the reason ([STEP solid](../desktop-app.md#step-solid)).

Only a project made from a STEP model has a solid: **File > New project from model...** with a
STEP file stores it in the project's `cad/` folder, as `mrf import` does (so does **File > Save
as...** of a STEP model opened with **Open model...**). The action is disabled without a
project (also for a model opened with **Open model...**) and, unless the panel "Risers" holds a
complete riser ([List of risers](risers.md#export-the-casting-with-its-risers)) or the panel "Gating system" a
complete part ([Parts of the gating system](gating-parts.md#export-the-parts-as-step)), for a project from an
STL file, for a project whose solid could not be stored (the app showed a "Solid not stored" warning when it
created the project) or that was made by an app version that did not store one yet, and while
the app is working. The solid is checked before and after writing, and nothing is written if a
check fails or if another program replaced the project file since it was opened.

From a terminal the same export is:

```text
mrf export-step project.mrcast -o out.step
```

Options (`--schema AP242`, `--solid`, `--force`), the checks and the exit codes:
[mrf export-step](../cli.md#mrf-export-step). In the Windows installation, first
[make PowerShell find `mrf`](#call-mrf-in-powershell-on-windows).

## 9. Open the project again

The next time, open the project in one of these ways:

- **File > Open recent** lists the last 8 projects you opened, created or saved, newest first;
  pick one by its name. If its file was moved or deleted, "Project not found" says so and the
  entry is removed from the list. **Clear list** empties it
  ([Open recent](../desktop-app.md#open-recent)).
- Drop the `.mrcast` file on the window. It opens as with **File > Open project...**, and unsaved
  changes of the open project, and earlier analyses that its file may lack, are offered for saving
  first ([Drag and drop](../desktop-app.md#drag-and-drop)).
- Double-click the `.mrcast` file: the installer registers the file type
  ([Starting the app](../desktop-app.md#starting-the-app)).

Opening a project shows its casting model but no analysis, so the **Distance field** panel stays
hidden and **Analysis > Find hot spots** is disabled. The results are not lost: click a row of the
list "Stored analyses" in the **Project** panel, or press Enter on the selected row. This shows
the stored distance field and its numbers without computing them again, and enables **Analysis >
Find hot spots** ([Project](../desktop-app.md#project)).

The window takes one file at a time, and only a project or an STL or STEP model. Anything else
is not taken, and if it is dropped all the same the status bar says why, for example "Drop one
file at a time."

## The same from a terminal

```text
mrf import part.step -o part.mrcast
mrf analyze part.mrcast
mrf report part.mrcast -o part.html
mrf export-step part.mrcast -o part-out.step
```

All commands and their output: [cli.md](../cli.md).

### Call mrf in PowerShell on Windows

The installer does not add its folder to `PATH`, so Windows does not find `mrf` by its name. Open
PowerShell and type one line first. After an installation for you only:

```powershell
Set-Alias mrf "$env:LOCALAPPDATA\Programs\mrFOUNDRY Cast Design\mrf.exe"
```

After an installation for all users:

```powershell
Set-Alias mrf "$env:ProgramFiles\mrFOUNDRY Cast Design\mrf.exe"
```

These are the folders that the installer suggests. If you chose another one, write its path instead,
in quotation marks. `mrf --version` then shows whether it works. The line holds until you close the
window.

Go to the folder of your files with `cd`, and type the commands of this guide there. Where a page shows
a `$` at the start of a command, leave it out.
