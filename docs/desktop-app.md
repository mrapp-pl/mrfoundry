# The desktop app

The desktop app, **mrFOUNDRY Cast Design**, opens a casting model (STL or STEP), computes its
distance field and solidification modulus, shows a slice of the field in 3D, and keeps the
results in a `.mrcast` project file. It uses the same reading and analysis code as the `mrf`
command-line tool, so the app and the command show the same numbers for the same project (see
[cli.md](cli.md)).

This guide describes what the app does today. Every text in quotation marks is taken from the
app's English interface.

## Starting the app

- **Windows installer:** start `mrfoundry.exe` from the Start menu entry (the installer also
  offers an optional desktop icon) or the install folder.
  The installer also registers the `.mrcast` file type, so a double click on a project opens it
  in the app (the app opens a `.mrcast` path given on its command line). `mrf.exe`, the
  command-line tool, is installed in the same folder; it is not added to `PATH`. Details:
  [installer/README.md](../installer/README.md).
- **From a checkout of the repository:** `uv run mrf-app` (or `uv run python -m mrfoundry.app`),
  optionally followed by the path of a file to open.

A file given on the command line is opened the same way as dropping that file on the window
(see [Drag and drop](#drag-and-drop)): a `.mrcast` project is opened, and a casting model in STL
or STEP format starts **New project from model...** with that file. A model path that is not a
file is refused with the same status bar message as a drop. Only the first such path is used;
other arguments go to Qt.

At start the window shows a demo solid (a box with a cylinder on top) and the status bar says
"Ready. Showing a demo solid." You can press Analyze on the demo solid to try the analysis; its
results are not saved.

The 3D view needs desktop OpenGL 3.2. When the computer does not offer it, the app still starts
and shows "The 3D view is not available: this computer does not support OpenGL ..." in place of
the view; analysis and the panels work, only the slice is not drawn. Setting the environment
variable `MRF_APP_DISABLE_3D_VIEW=1` does the same on purpose (a workaround for a broken graphics
driver).

## The window

- Menus **File**, **Analysis**, **Orientation**, **Material**, **View**, **Language** and
  **Help**, and a tool bar with the **Analyze** button.
- The 3D view in the middle, with axes in the corner. Once an analysis is shown, the model turns
  semi-transparent and a slice of the distance field is drawn inside it, with a color legend
  titled "Distance to the surface [mm]".
- Twelve panels (docks): **Project**, **Parting plane** and **Workflow steps** (left), **Casting
  model**, **Distance field**, **Gating inputs**, **Gating calculation**, **Risers**,
  **Gating system** and **Chills** (right), and **Feeding zones** and **Riser proposals** (bottom). Each appears
  when it has something to show; the Parting plane and Workflow
  steps panels appear with a project open, the Feeding zones panel after Analysis > Find hot spots,
  the two gating panels with the commands described in
  [Gating inputs and Gating calculation](#gating-inputs-and-gating-calculation), the Risers panel
  with [Analysis > Risers](#risers), the Gating system panel with
  [Analysis > Gating system](#gating-system), the Chills panel with [Analysis > Chills](#chills), and
  the Riser proposals panel with
  [Analysis > Propose risers](#riser-proposals).
- The status bar at the bottom, and a progress bar in its corner while the app works. The bar is
  a busy indicator; when a job reports how far it is, the bar shows that fraction until the next
  step starts. While a job runs, its message is followed by the time since it started, updated
  once a second as minutes and seconds, with hours from one hour on (for example "Analyzing:
  computing the distance field... Elapsed time: 01:05"); the time is gone when the job ends. A
  message shown meanwhile, such as a refused drop, is not replaced by these updates; it stays
  until the next step starts. When a menu tip clears the bar, the job's message comes back
  with the next update. The right corner always shows the foundry profile in use (see
  [Foundry profile](#foundry-profile)).
- The window title shows the project file name and the product name when a project is open. The
  file name starts with `*` while the project has unsaved changes.

The window's size, position and maximized state, and where each panel sits (docked or floating),
are remembered when the window closes and restored at the next start. They are kept in the app's
settings, next to the chosen language. Whether a panel is shown still depends on what is open, so
a new window starts with its panels hidden and the tool bar shown. A stored layout that cannot be
read is ignored and the window opens at its default size.

The heights of the Project, Parting plane and Workflow steps panels are handled separately. The
app sets them when opening or creating a project brings back at least one of the three. Until you
choose heights yourself, the Parting plane panel gets at least the height of its content, as far
as the column has room, and the other two give way. You choose heights by dragging a line between
two of these panels: the app remembers the heights of all three at once and uses them the next
time it sets the heights, also after a restart. When the height of the column has changed since
then, the Project panel takes up the difference first, and in a higher column the Parting plane
panel also gets at least the height of its content. Heights you drag while one of the three panels
is closed are not remembered. The app neither sets nor remembers these heights while the panels
are not docked in one column, for example when one of them floats, is in a tab or is on another
side.

**Help > User guide** (F1) opens the user guide ([docs/user/](user/README.md)) in a window of its
own. The first time after the app starts, it opens at the contents page of the guide. After that
it comes back at the page you left open, even if you closed the window; **Contents** leads to the
contents page. The guide works offline: the pages are part of the installed app. **Back**,
**Forward** and **Contents** move between the pages, and a link to another page of the guide
opens it (at the heading the link names, if any). A link to a page outside the guide (such as this reference page) is not followed: the
window says the page is not available offline. A link to a network address is never opened; the
window shows the address instead. The entry stays available while an analysis or another job
runs.

**Help > Keyboard shortcuts** ("List the keyboard shortcuts of the window") opens a window,
"Keyboard shortcuts", that lists the shortcut table of the app: one row per action in the
table, with the columns "Action" (the menu text of the action), "Keys" (its keys on the
system in use) and "Condition". An action without a key on this system shows "No key on this
system". The condition reads "Only while the 3D view has the focus" for keys that act only then,
and is empty for all other keys. The window is not modal, so it can stay open next to the main
window, and it follows the chosen language. The same table is described in
[Keyboard shortcuts](user/keyboard-shortcuts.md).
The entry has the key Ctrl+F1, and it stays available while an analysis or another job runs.

**Help > About** shows the version, the license and, when the app could write one, the path of its log file.
**Help > Third-party licenses** opens the license notices installed with the app.
**Help > About Qt** shows the standard About Qt dialog of Qt, the GUI toolkit of the app, with
the Qt version the app runs on.

## Language

**Language** offers "English" and "Polski". The switch takes effect at once and is remembered for
the next start. Without a stored choice the app starts in Polish when the system language is
Polish and in English otherwise.

If the language chosen in the menu cannot be loaded (its translation file is missing or cannot
be read), a "Language" warning says "The language \<language> could not be loaded: \<error>". The
current language stays in use and stays marked in the menu.

The language also sets the decimal separator of the numbers in the app: Polish shows `12,5`
where English shows `12.5`. Only the separator changes, not the digits or the rounding. The
`mrf` command always prints a dot.

## File menu

| Entry | What it does |
| --- | --- |
| **New project from model...** | Asks for a casting model (STL or STEP), for the unit if it is an STL file, then for the project file ("Save the new project", suggested name: the model name with `.mrcast`). The model is imported and a new project is created and opened. Choosing an existing file replaces it, after a question (see [Replacing files](#replacing-files)). The suffix `.mrcast` is added when missing. A STEP solid is also stored in the project (see [STEP solid](#step-solid)). If the open project has unsaved changes, or its file may lack earlier analyses (see [Analysis](#analysis)), "Unsaved changes" asks whether to save, after these questions and just before the import. |
| **Open project...** | Opens a `.mrcast` project: shows its casting model and lists its stored analyses. |
| **Open recent** | Lists the projects opened, created or saved most recently, newest first. Disabled while the list is empty. See [Open recent](#open-recent). |
| **Save** | Writes the open project to its file. Enabled with a project open. See [Saving](#saving-and-the-mrcast-file). |
| **Save as...** | Writes the open project to a new file, or creates a project from a model opened with Open model. Enabled with a project or a model open. See [Save as](#save-as). |
| **Export report...** | Writes an HTML or PDF report of the open project. Enabled with a project open. See [Report](#report). |
| **Export report with gating calculation...** | Writes the same report with the gating calculation that the panel "Gating calculation" shows. Disabled without a result; the tool tip and the status bar then say why. See [Report](#report). |
| **Export STEP...** | Writes the solid stored in the open project to a STEP file, with the risers of the panel [Risers](#risers) and the parts of the panel [Gating system](#gating-system) if you want. Enabled when the project holds a solid, or one of the panels a complete riser or part. See [STEP solid](#step-solid). |
| **Open model...** | Shows a casting model without a project. Analysis results of such a model are not saved. An open project is closed. |
| **Foundry profile** | **Choose directory...** chooses the foundry profile directory, **Forget directory** stops using it. See [Foundry profile](#foundry-profile). |
| **Quit** | Closes the app. Disabled while the app is working (see [Closing while the app is working](#closing-while-the-app-works)). |

New, Open project, Save, Save as and Quit use the standard keyboard shortcuts of the platform
(the code binds them to the standard New, Open, Save, Save As and Quit keys). Windows has no
standard Save As or Quit key, so there Save as uses Ctrl+Shift+S and Quit uses Ctrl+Q. The
Quit shortcut is disabled together with Quit while the app is working. Export STEP has the key
Ctrl+Shift+E and Open model the key Ctrl+Shift+O, the same on every platform; Export report has
no key. A key does nothing while its entry is disabled. Find hot spots (Shift+F5), Reset view
(Ctrl+0), the display and camera commands of the [View menu](#view-menu) and Help > Keyboard shortcuts
(Ctrl+F1) have keys too; [Keyboard shortcuts](user/keyboard-shortcuts.md) lists them all.

The file dialogs filter for "Casting models (*.stl *.STL *.step *.STEP *.stp *.STP)" (also
separately "STL files" and "STEP files"), "mrFOUNDRY projects (*.mrcast)" and "HTML reports
(*.html)", "PDF files (*.pdf)". Export STEP offers "STEP AP214 (*.step *.STEP *.stp *.STP)" (the default)
and "STEP AP242 (*.step *.STEP *.stp *.STP)".

If a file cannot be imported, a warning "Cannot open model" says why and the view keeps its
content. If a project cannot be opened or saved, "Cannot open project" or "Cannot save project"
says why. When **Save as...** finds that the model file changed or is gone since it was opened,
"Cannot save project" appears, not "Cannot open model" (see [Save as](#save-as)).

### Open recent

**File > Open recent** lists the last 8 projects (`.mrcast` files) that were opened, created,
saved or saved as, newest first, by file name with a number; the status bar shows the full path
of the highlighted entry. A project opened or saved again moves to the top and is listed once.

Choosing an entry opens the project as **File > Open project...** opens a chosen file: unsaved
changes of the open project, and earlier analyses that its file may lack (see
[Analysis](#analysis)), are offered for saving first ("Unsaved changes"), and "Cannot open
project" says why a project cannot be opened. If the file no longer exists, "Project not found"
says so and the entry is removed from the list. **Clear list** empties the list.

The submenu is disabled while the list is empty and while the app is working (see
[Closing while the app works](#closing-while-the-app-works)). The list is kept in the app's
settings, next to the chosen language, so it is there again at the next start.

### Foundry profile

A foundry profile is a directory with a foundry's own parameters, presets, records, tables and
materials (the same directory `mrf profile` shows and checks). **File > Foundry profile > Choose
directory...** asks for the directory ("Choose foundry profile directory") and remembers it in the
app's settings, next to the chosen language, so it is used again at the next start. **Forget
directory** forgets it; it is disabled while no directory is chosen. The submenu is disabled while
the app is working, like the other entries that open a dialog. The submenu sits in the File menu
because the profile is opened from a directory, like a project or a model, and the app has no
separate settings menu.

The profile is loaded at start, after every change and at the moments listed below the table, and the
right corner of the status bar shows the result. It stays there while other messages come and go,
and needs no dialog. Only a chosen directory whose path is not valid UTF-8 (possible on Linux)
opens a message: it is not stored, and the directory chosen before stays set. The status bar shows:

| Status bar | When |
| --- | --- |
| "Foundry profile: \<name> (r\<revision>)" | A released profile loaded. |
| "DRAFT foundry profile: \<name> (r\<revision>), not released" | A draft profile loaded. A draft is never shown as a released profile. |
| "Foundry profile directory not found: \<directory>" | The chosen directory was moved, deleted or cannot be reached. |
| "Foundry profile path is not a directory: \<directory>" | The stored path exists but is a file, not a directory, for example the profile's `profile.toml` instead of the directory that holds it. |
| "Foundry profile cannot be loaded: \<message>" | The directory is not a valid profile. The first line of the error is shown; the tool tip has all of it. |
| "Foundry profile not loaded: this installation has no public materials" | The profile's materials load on top of the public materials of the source checkout, as for `mrf profile check` without `--public-materials`. The Windows installation and an installed package do not include them; the directory is then not checked either. The message also appears when the app has no access to `data/` of a source checkout; the log then has the reason. |
| "No foundry profile" | No directory is chosen. |

A long text is cut in the middle so the other status bar messages keep their room; the tool tip
of the label shows the whole text and the chosen directory.

The app reads the profile:

- when it starts and when a directory is chosen or forgotten;
- each time **Material > Alloy...** opens;
- each time the panel "Gating inputs" is opened from the **Analysis** or the **View** menu; the
  entry of the **Analysis** menu also reads it when the panel is open already;
- after an estimate or a run of the [solidification simulation](user/solidification.md) that used the
  same directory, when the simulation failed or the profile is not the one that the app had. The simulation
  itself reads the profile at every estimate and run.

So a profile changed, moved, deleted or brought back while the app runs shows up in the status bar
and in the offered values then, and not before. A slow network share delays the window for that time,
so the app does not read the profile whenever its window becomes active. A profile chosen only for
the simulation window changes nothing here.

**Material > Alloy...** lists the profile's alloys (see [Alloy](#alloy)), and the panel "Gating
inputs" offers its values (see
[Values of the foundry profile](user/gating.md#values-of-the-foundry-profile)). The analyses and the report do not use the profile yet.

### Drag and drop

Dropping a file on the window opens it as the File menu does:

- A project (`.mrcast`) opens as with **File > Open project...**: unsaved changes of the open
  project, and earlier analyses that its file may lack (see [Analysis](#analysis)), are offered for
  saving first ("Unsaved changes"), "Cannot open project" says why a project cannot be opened, and
  the project goes to [Open recent](#open-recent).
- A casting model (STL or STEP, by the same suffixes as the "Casting models" file filter)
  starts **File > New project from model...** with that file: the [STL unit
  question](#stl-unit-question) for an STL file, then "Save the new project".

The window takes exactly one file on this computer, and only reads it: a drop is always a copy,
never a move, so the file stays where it is. Several files, a folder, a web address and
any other suffix are refused: the pointer shows that the window does not take the drop. If such
a drop arrives all the same, nothing changes and the status bar says why, for example "Drop one
file at a time." or "\<file name> is neither a project (.mrcast) nor a casting model in STL or
STEP format."

While the app is working (see [Closing while the app works](#closing-while-the-app-works)),
drops are refused too; the status bar says "Please wait until the current operation has
finished, then drop the file."

The dock panels count as part of the window, also while a panel floats as a window of its own: a
file dropped on a floating panel is handled exactly as a drop on the main window, with the same
rules.

### STL unit question

An STL file stores coordinates without a unit, so for an STL file the app asks, in a dialog
titled "STL unit": "Length unit of the coordinates in \<file name>:". The choices are
"millimeters (mm)" (preselected), "centimeters (cm)", "meters (m)" and "inches (in)". Cancel
stops the opening. A STEP file declares its own unit, so no question is asked.

The unit matters: a wrong one scales the whole model. The **Casting model** panel shows the
unit and the resulting size, and warns when the size is implausible for a casting (see
[Warnings](#warnings)).

## Analysis

**Analysis > Analyze** (also the tool bar button) computes the distance field of the model that
is shown. It is disabled while the app works.

The analysis is the one behind `mrf analyze`. Before it starts, the dialog "Analysis resolution"
asks how the voxel grid is chosen, with the same options as `mrf analyze`; Cancel closes the
dialog and no analysis starts. The dialog proposes no value. It has two optional fields, each switched on by its
check box:

- "Given thinnest wall thickness (mm):" a thickness you supply instead of the estimated one. It
  is used for the spacing when the spacing is chosen automatically, and for the resolution
  check.
- "Explicit voxel spacing (mm):" the largest voxel edge, not necessarily the edge used. Each
  axis gets the largest edge not above this value that fits the model's bounding box, so the
  edges can differ between the axes and be smaller than asked (as with `--spacing-mm`, see
  [the command line](cli.md#mrf-analyze)).

With neither field switched on, the spacing is chosen automatically from the estimated thinnest
wall (as `mrf analyze` does without options). With both, the spacing is the explicit one and the
given thinnest wall is used for the check (as `--spacing-mm` with `--thinnest-wall-mm`). A value
must be a positive number of millimeters (a decimal comma is accepted); otherwise the dialog
says "Invalid length: enter a positive number, for example 2.5." and stays open. With a
project open the dialog starts with the choice of the project's last analysis. If the open
project has unsaved changes (for example a new mold top), they are saved first and the analysis
starts after the save. The status bar follows the stages:

- "Analyzing: reading the casting model of the project..." (with a project only),
- "Analyzing: generating the voxel grid...",
- "Analyzing: computing the distance field...",
- "Analyzing: computing the solidification modulus...",
- "Analyzing: saving the results in the project..." (with a project only).

The analysis runs in the background, so the window stays responsive, and it
[can be canceled](#canceling-a-job).

- **With a project open** the result is stored in the project file as soon as it is computed
  (the panel says "Stored in the project."), and the project panel lists it.
- **Without a project** (demo solid, or File > Open model) the same analysis runs but nothing is
  stored: "Not saved: no project is open." The status bar adds "Without a project, analysis
  results are not saved."

When it ends, the status bar says "Distance field ready. Voxel spacing \<spacing> mm, warnings:
\<count>." To keep results, use File > New project from model first.

With a project open, the app reads the project file again when the analysis ends. If another program
changed the mold top, the parting plane, the alloy or the project name in the file since the app
last read or saved it, the window takes over the values of the file, and "Project settings changed"
names each such setting with its value before and now. See
[Saving and the .mrcast file](#saving-and-the-mrcast-file).

If the file has lost earlier analyses that the window still holds, because another program replaced
it by an older state, the app stores them in it again, after the new one, as **File > Save** does.
The status bar then adds "Earlier analyses stored in the project file again: \<count>." If they cannot be stored, "Earlier analyses not stored" names each of them
with its date and voxel spacing and gives the reason. The new analysis is in the file, and the
window keeps the earlier ones as unsaved changes: **File > Save** tries again. To go on without them,
open the project again without saving; until then every Analyze saves first and fails if that save
does. If settings changed as well, the same dialog names them.

If the analysis itself goes wrong, the title of the dialog says what happened to the result:

- **"Analysis failed":** the calculation did not finish, so there is no result. The dialog gives
  the reason; see [the common reasons](user/troubleshooting.md#analysis).
- **"Analysis could not be stored"** (with a project only): the calculation finished, but its
  result did not get into the project file and is lost. Either the result is
  [too large to store](user/troubleshooting.md#the-analysis-finished-but-its-result-is-too-large-to-store),
  or storing it failed for
  [another reason](user/troubleshooting.md#the-analysis-finished-but-it-could-not-be-stored-in-the-project),
  for example because the file could not be written.
- **"Cannot show analysis"** (with a project only): the result is stored in the project file, but
  the app could not read the project back. Open the project again to see the result. If the window
  lists earlier analyses, the dialog says to save the project first (see below). If the file can no
  longer be read as a project, for example because it is damaged, the dialog says to use
  **File > Save as...** and to analyze again in the new file; the
  [same entry](user/troubleshooting.md#the-analysis-finished-but-it-could-not-be-stored-in-the-project)
  covers this case.
- **"Analysis may not be stored"** (with a project only): the calculation finished, but the program
  failed or ran out of memory while it stored the result. Open the project again to see whether the
  result is there. If the window lists earlier analyses, the dialog says to save the project first
  (see below); the
  [same entry](user/troubleshooting.md#the-analysis-finished-but-it-could-not-be-stored-in-the-project)
  covers this case.
- **"Analysis not stored"** (with a project only): another program (a second window or `mrf`)
  replaced the project file while the app stored the result, so the new analysis is not in it. The
  result stays on the screen, and the status bar and the Distance field panel say that it is not
  stored. File > Save does not store it either: run the analysis again. Until then,
  [Save as](#save-as) and [Export report](#report) say that the new project or the report will not
  contain it, and ask whether to go on. Closing the window or opening another project does not ask.
  The app reads the file back once, right after storing the result, so it does not notice a program
  that replaces the file later; in that case the window still holds the analysis, and the next
  File > Save or Analyze adds it back. If the file also has other settings than the window had, the
  same dialog names them with their values before and now; a new analysis does not restore the
  earlier ones.
- **"No new analysis"** (with a project only): the project file now holds another casting model
  than the one shown. The app normally finds this before the calculation starts, so there is no
  result. If the file was replaced during the calculation, the result is lost and the file is left
  as it is. Reopen the project, then analyze again. If the window lists earlier analyses, the
  dialog says to save the project under another name first (see below); the
  [same entry](user/troubleshooting.md#no-new-analysis) covers this case.

After "Cannot show analysis" and "Analysis may not be stored", the app does not know what the
project file holds. If another program replaced it by an older state, only the window still holds
the earlier analyses. **File > Save** adds the ones that the file lacks and keeps the new one, so
save first, then open the project again. If the window lists earlier analyses, the app asks "Unsaved
changes" before it opens a project or a model, creates a new project or closes, until a save works
or another analysis ends with all of them in the file. Save keeps the earlier analyses; Discard
drops the ones that the file lacks. [Export report](#report) asks too. What kept the app from
reading the file can also make the save (or **Save as**) fail. The title bar then marks the project
as changed. Choose Cancel when the app asks, remove the cause and save again. If the file can no
longer be read as a project, **File > Save** is refused: use **File > Save as...** with a new name,
then analyze again there.

After "No new analysis", **File > Save** is refused, because it would overwrite the other casting
model. Only the window still holds the earlier analyses. **File > Save as...** with a new name keeps
them: the window then holds the new file, so analyze again there. "Analyses not merged" says that the
analyses of the other casting model are not in the new file; the other file stays as it is.

The app also asks "Unsaved changes" before it drops analyses listed in the window when it has found
that the project file does not hold them:

- **The file holds another casting model.** The app finds this when you analyze, save, export a
  report or a STEP file, open the same project again, or estimate or start a
  [solidification simulation](#solidification-simulation). The question is "The project file \<name>
  now holds another casting model, so only this window still holds the analyses it lists. Save the
  project under another name to keep them?" If you also changed a setting, it is "The project \<name> has unsaved changes, and its file
  now holds another casting model. Save the project under another name to keep the changes?" and says
  that saving keeps the analyses too. **Save as...** opens the dialog of [Save as](#save-as); after
  the save, the app goes on with what you wanted to do. If you cancel that dialog or the save fails,
  nothing is closed, opened or dropped. Discard drops the analyses.
- **The file cannot be read as a project,** because it is damaged, was written by a newer version of
  mrFOUNDRY, or a folder now has its name. The app finds this when you analyze, save, export a report
  or a STEP file, open the same project again, or estimate or start a
  [solidification simulation](#solidification-simulation). The question is "The project file \<name>
  can no longer be read as a project, so perhaps only this window still holds the analyses it lists.
  Save the project under another name to keep them?" If you also changed a setting, it is "The project \<name>
  has unsaved changes, and its file can no longer be read as a project. Save the project under another
  name to keep the changes?" **Save as...** and Discard work as above. A file that the app only cannot
  reach (no permission, or the network does not answer) says nothing about its content, so it does not
  lead to this question.
- **The file is gone.** The app finds this when you analyze, export, open the same project again, or
  estimate or start a solidification simulation. The question is the same as after
  "Cannot show analysis", and Save writes the file again.
- **The file lacks a listed analysis,** for example because another program put an older state back.
  The app finds this when you export a report or a STEP file, open the same project again or estimate a
  solidification simulation, and the question is again the same.

When you open the same project again (also with **File > Open recent** or through a link to the file),
the app may find only then that the file lacks listed analyses or holds another casting model. It then
asks the same question before it shows the project from the file. Save or **Save as...** keeps the
analyses and then opens the project again, Discard shows the project from the file without them, and
Cancel keeps the project that the window shows. If you had changed settings and just discarded them,
this second question is about them too: they are in the window until the project is opened, so Save and
**Save as...** also save them. Opening another project leads to a question only when the app already
knows that the file does not hold the analyses.

The app does not ask after a save that worked, or once it has read the file and found all analyses in
it.

After every one of these dialogs except "Analysis not stored", no new result is on the screen. The
status bar then says what happened to the new analysis:

- "The analysis failed." after "Analysis failed",
- "The analysis finished, but it was not stored." after "Analysis could not be stored",
- "The new analysis is stored in the project, but it is not shown." after "Cannot show analysis",
- "The analysis finished, but it is not known whether it was stored." after "Analysis may not be
  stored",
- "No new analysis: the project file now holds another casting model." after "No new analysis".

If an earlier result is still on the screen, the status bar goes on with "The window shows the
earlier analysis: voxel spacing \<spacing> mm, warnings: \<count>.", or "The window shows the earlier
stored analysis of \<date>: ..." if it was opened from the list of stored analyses. If another
program had overwritten that result, "The earlier analysis is not stored in the project." follows.

Showing an analysis, or finding hot spots, a convergence check or feeding routes that succeed, ends
the message about the new analysis. So does File > Save or File > Save as, except after "Analysis
failed" and "Analysis could not be stored".

### Computation settings

**Analysis > Computation settings** opens the dialog "Computation settings". It shows the
processor cores, the memory and the OpenCL devices of the computer, and asks for a number of
threads: "All available threads" (the default) or "Number of threads:" with a whole number from 1
to the number available. The distance field, the narrow gap checks of the analysis and the
solidification simulation run on that many threads; fewer leave more of the processor to other
programs, and the results are the same ([Threads](user/computer-resources.md#threads)). OK keeps the
choice, also for the next start of the app; Cancel changes nothing.

**Analysis > Analyze**, **Check convergence (h/2)** and the estimate and the run of the
[solidification simulation](#solidification-simulation) read the number when they start. If it
changes after the estimate, the simulation needs a new one. Find hot spots, Feeding routes and the
`mrf` commands do not read the number. If the stored number is above the number available (for example
after the settings were moved from another computer), each calculation that reads it writes a
warning to the log; the dialog says so too and shows the reduced number, which OK then stores. The
menu item is disabled while the app works.

### Find hot spots

**Analysis > Find hot spots** finds the hot spots (prominent local maxima of the distance field)
and splits the casting into feeding zones. It needs an analysis to be shown and is disabled while
the app works. From 5 x 10^6 voxels in the metal, or from 2 x 10^7 cells in the box around the
solid, the app first asks "Find hot spots" with Yes and No (No is the default). The question names
the size that caused it, a measured time range and a memory estimate. The step
[can be canceled](#canceling-a-job) while it runs. The result opens in the **Feeding
zones** panel; see [Feeding zones](#feeding-zones). The results are held in memory only: they
are not stored in the project and disappear when the analysis changes or the project is closed.
The method, the warnings and how to read the table are explained in
[user/hot-spots-and-feeding-zones.md](user/hot-spots-and-feeding-zones.md); `mrf hot-spots`
prints the same zones (see [cli.md](cli.md)).

### Solidification simulation

**Analysis > Solidification simulation** opens a window that simulates how the casting of the open
project freezes, as `mrf solidify` does. It needs a project and can stay open beside the main window.
It says: "Simulation of the heat flow, not compared with measured castings. Nothing is stored in the
project: save the results file or the sheet to keep the result." [Solidification simulation](user/solidification.md) explains the input file and the result.

- **Files.** "Choose input file..." takes the TOML file with the inputs. "New file..." and "Edit
  file..." open the [form](#the-form-of-the-input-file) that makes and changes such a file. No physical
  value has a default. The foundry profile is that of **File > Foundry profile**, until you press
  "Choose profile..."; that choice holds for this window only. "Choose results file..." takes the file
  to write; the app adds `.h5` to a name without a suffix.
  When another project is opened, both files have to be chosen again, so that no project is calculated
  with the inputs of another one or replaces its result. This holds after **File > Save as** too, because
  the new file is a project of its own; the shown result stays then. The result of the project before goes
  when another one is opened. Another input file drops the results file. The profile stays.
- **Estimate** reads the files and calculates nothing yet. The window then shows the voxels, the memory and
  the duration, about how long the model is prepared again before the simulation (this comes on top of the
  duration), the warnings known so far, the inputs with the size of every body and of the voxels, and the
  values of the materials. "Casting volume in voxels" compares the volume of the casting on the grid with that
  of the model, or says that the volume of the model is not known. If the run counts another volume of
  metal, because voxels at the surface are not always full, the line gives it too. "Every metal voxel counts as
  full." stands there when the input file has `metal_contents = false`. "Voxel size" says what set the size when the
  input file does not give it. More warnings can come with the result. The memory is that of the simulation
  only: the program needs several hundred MB more, and much more for a model with many triangles (more than 3 GB
  for 1.3 million triangles in a measurement).
  With an open top, "Direction that is up" names the direction and whether it comes from the input file
  or is the mold top of the project. It decides which surface is open.
  When something is missing, the window lists all of it under "Missing inputs, in English (\<count>):"
  and the run cannot start.
- **Start simulation** starts the run of this estimate. It asks for the results file if none is chosen,
  and before it replaces one, with its name and its folder. If the project, the input file, a model or the profile was changed since
  the estimate, the run does not start and the window says "\<file> was changed after the estimate.
  Estimate again before you start." The input file is compared before any question, so the result and the
  sheet of the run before stay then.
- **Another casting model in the file.** If another program has replaced the project file by a project of
  another casting model, the estimate and the run are refused: "The project file now holds another casting
  model than the one in the main window, so nothing was calculated. Open the project again in the main
  window, then estimate again." If the main window lists analyses, only it still holds them, and the text is
  "The project file now holds another casting model than the one in the main window, so nothing was
  calculated. To keep the analyses listed in the main window, first save the project under another name
  there (File > Save as), then estimate again. Opening the project again without that drops them." The
  main window then asks before it drops them (see [Analysis](#analysis)). A file with the same casting
  model and other analyses or settings is estimated as it is.
- **During the run** the window shows the stage and, once the simulation has begun, the progress. "Stop
  and keep the result so far" ends the run after the current time step and writes the file. "Cancel
  without a result" writes nothing, and asks first once the simulation has begun.
- **After the run** the window shows the summary and all warnings, and "View results" plays the file in a
  window of its own. The summary names each riser that was solid before the casting: "Riser (\<name>) was
  solid after \<time> s, before the casting (\<time> s): from then on it feeds nothing." It also says when a
  part of the casting was not solid at the end of the run, and when the model holds separate castings, with
  which the riser is compared together.
  If another program made a file with the chosen name during the run, that file is kept and the result gets a number in its name, unless you had agreed to replace a file of that name; the
  window says so. If the results file cannot be written,
  the summary and the warnings are still shown.
  If the results file has another size or modification time than the run gave it, "View results" asks first:
  "The results file \<file> was changed after this simulation. It may hold another simulation than the one that
  this window shows. Open it anyway?" The summary stays. The app does not check who changed the file or what it
  holds now.
- **Save sheet...** writes the inputs and the result of the run to a page of its own, an HTML page or a draft
  PDF, in English ([what it shows](report.md#sheet-of-one-solidification-run)). The suggested name is that of the
  results file with `-sheet.html`, in the same folder. The file types and names work as in
  [Report](#report). The sheet can only be made right after the run, so it can be saved only as long as the
  window shows the result: "Save the sheet now if you need it: it cannot be made later from the results
  file." Closing this window and **File > Save as** keep the result; a new estimate or run, another input file,
  profile or project and the end of the app do not.
  The app asks about an unsaved sheet only when the results file of the run was not written, or is no longer
  there as the run wrote it, because the sheet is then all that is left: "The results file of the last
  simulation was not written, and its sheet is not saved. The sheet cannot be made later. Go on without it?"
  or "The results file \<file> was changed, moved or deleted after the last simulation, and its sheet is not
  saved. The sheet cannot be made later. Go on without it?" The app looks at the file only when the sheet
  would be dropped. Another size or modification time counts as a change, so the question can also come after
  another program has only given the file a new time. It does not come when the system reports that the file
  cannot be reached, for example without access to its folder or on a network drive that does not answer. A
  disk that is no longer mounted can look like a deleted file, and then the app asks. After No, the window keeps the result and the
  input file that it had, also when the form has just saved another one. The app asks the same before it opens
  another project or a model, makes a new project, or changes the profile with **File > Foundry profile**. The
  question comes after you have chosen the file or folder and before the one about unsaved changes. After No,
  the project and the profile stay as they were, and the window of the simulation is in front, so that you can
  save the sheet. The app also asks when you open the same project again, because the file can
  have been replaced; if it was not, the result stays. There is no question about a profile that the window does not use, because you chose another
  one there.
  The button is disabled without a result, while the app calculates, and when no sheet could be made; the
  window then gives the reason. The sheet never replaces a project, a file that the run read, its results file
  or a file in the folders of the profile and the public materials.
- **Missing files and folders without access.** If the folder for the results file does not exist, before the
  start or at the end of the run, where the summary is still shown, the window says "The folder \<folder>,
  chosen for the results file, was not found. Create the folder or choose another results file, then start the
  simulation." If that folder cannot be written, it says "The results file cannot be written to the folder
  \<folder>: there is no write permission, or the disk is read-only. Choose another results file, then start
  the simulation." If the run was refused before its start, the message goes when you choose a results file in
  another folder. If the project file is gone, it says "The project \<file> was not found. It may have been
  moved, renamed or deleted. Put the file back, or open the project from its new place, then estimate again."

An estimate fits only the saved project: with unsaved changes the window says "The project has unsaved
changes. The simulation reads the file, so save the project first." After a saved change, or when an
analysis was stored in the project, it drops the estimate and asks for a new one. A save that leaves the file
as it was keeps the estimate. The first save of a file from an older version changes the file. A result
stays, with "View results". It also stays after **File > Save as**, which clears the input file and the results
file for the new project. If the casting model, the mold top or the alloy is another one, the window says "The project was changed after this simulation. The result is for
the project as it was before." The sheet is still that of the simulation, too: "The sheet of this simulation
does not show the change either." The warnings, the missing inputs and the reasons of errors are in English, as
the command prints them.

If another program changes the input file, the result stays, too, and the window says "The input file was changed
after this simulation. The result is for the inputs as they were before." It looks at the file when you press
"Edit file...", **Estimate** or **Start simulation**, not in between. If the estimate is of an older content, the
window drops it and says so as above. When the file has the content of the simulation again, "Edit file..." takes
the note about the result away. A new comment in the file counts as a change, too.

The installed program has no public materials, on which a foundry profile builds. There the window has
one more row, "Public materials:", and calculates only after you have chosen their folder with "Choose
public materials...", as with the option `--public-materials` of `mrf solidify`. The app suggests no
folder, and the choice holds for this window only. An empty folder is enough when the profile has every
material of the run. A folder that cannot be used gives "The folder \<name> cannot be used as the public
materials. Choose another one. The reason is below." When a material of the profile needs a public one
that the folder does not have, or contradicts it, the window says that the two do not fit together. A
change in the folder after the estimate is not noticed: press **Estimate** again. The alloy of the project has to be set with
[`mrf set-alloy`](user/solidification.md#step-1-make-the-project) there, because **Material > Alloy** has no alloys to offer.

#### The form of the input file

"New file..." opens the form with empty fields, and "Edit file..." opens the chosen input file in it. The
form is a window of its own, "Inputs of the solidification simulation", and can stay open beside the
others. If the chosen file cannot be read, the form does not show it, and a message gives the reason: "\<name>
cannot be read, so the form does not show it. Correct the file in a text editor, or choose another one."

- **Saving.** A file that you save in the form becomes the input file of the simulation window.
  There are two exceptions. After another project was opened, a file from the form that was open before is
  saved but not chosen. And when "New file..." or "Edit file..." asks about unsaved changes, saving them
  does not replace the file that is chosen. The estimate is dropped, also when the file has the same name as before: "The input file
  was saved after the estimate. Estimate again before you start." A result stays. If the content is another one, the window says
  "The input file was changed after this simulation. The result is for the inputs as they were before." A
  file with another name drops the result and the results file, too. The form never replaces the file of the
  open project.
- **Unsaved changes** are not in the file, so an estimate and a run would miss them. While the form has
  unsaved changes of the chosen input file, neither can start, and the window of the simulation says "The
  inputs in the form have unsaved changes. The simulation reads the file, so save or discard them first."
  This also holds when the same file was chosen through another path or a link. To discard the changes,
  close the form and answer Discard, or type the old values back. (Typing does not help when the
  [file itself was changed or is gone](#replacing-files).) An estimate that is already shown
  stays and can be started again after that; saving drops it. Unsaved changes of another file, or of
  a new one that has no name yet, stop nothing.
- **A file changed by another program** while the form is open: when an estimate or a run starts and when it
  has ended, a form of the chosen input file without unsaved changes shows the inputs that were used. If the
  file was changed again since, the form keeps those inputs and says "Another program changed \<name> after it
  was read here." If the file cannot be read, it says "Another program changed \<name>, and the file cannot be
  read now. The reason, in English: \<reason>" In both cases it adds "The form shows the inputs from before
  that change." until you change something in it. When the file cannot be read, also because it is gone,
  only the form has the inputs. They then count as unsaved ("Unsaved changes") until the
  [file has them again](#replacing-files) or a save works. This also holds when the same file was chosen through
  another path or a link. A form that shows another file does not change.
- **During an estimate or a run** no input file can be chosen, made or edited. An open form stays readable
  but is locked: "A calculation is running. Until it has finished, the inputs cannot be changed, and
  this window does not close with unsaved changes."
- **Closing** the form, the window of the simulation or the main window asks about unsaved changes: "The
  inputs have unsaved changes. Save them?" Cancel keeps all of them open. While a value is missing or
  wrong, the inputs cannot be saved. The question then says "The inputs have unsaved changes. They cannot
  be saved as they are.", gives the number of such fields and asks "Discard the changes?" It offers only
  Discard and Cancel (preselected). "New file..." and "Edit file...", and "Open..." in the form, ask the
  same questions before the form shows other inputs.
- **Replacing a file** with comments, or one that another program changed, needs your consent first, see
  [Replacing files](#replacing-files).
- **Risers of the list:** "Take the risers of the list" makes a STEP model of each riser of the panel
  [Risers](#risers) in the folder of the input file and puts the risers into the bodies. The app first checks
  that they touch the casting and do not overlap, and asks before it replaces a file. The next click replaces
  these bodies and leaves the others. When the list has changed, the form and the window of the simulation
  say that the bodies are not those of the present list, and an estimate made before is dropped.
  [Taking the risers of the list](user/solidification.md#taking-the-risers-of-the-list) explains it.
- **Gating system:** "Take the gating system" does the same with the sprue, the runner and the ingates of the panel
  [Gating system](#gating-system). The filter does not become a body, and the app says so at the click. The app
  first refuses parts without contact and names those that are not connected to the casting; for a casting that is not one closed STEP solid it
  checks only the parts against each other, and says so.
  [Taking the gating system](user/solidification.md#taking-the-gating-system) explains it.
- **Chills:** "Take the chills" does the same with the chills of the panel [Chills](#chills), each with its material.
  The app first refuses a chill that does not touch the casting, and two chills that overlap. A chill that reaches into
  the metal is taken, and the form says what the simulation does with it.
  [Taking the chills](user/solidification.md#taking-the-chills) explains it.
- **Thermocouples** can be placed on the casting with the mouse: "Place in the 3D view" in the row of the
  thermocouple, then a click in the main window, and a depth below the surface.
  [Placing a thermocouple in the 3D view](user/solidification.md#placing-a-thermocouple-in-the-3d-view)
  explains it.

**Analysis > List of solidification simulations** runs several simulations of the open project one after the
other, in a window of its own. [Several simulations one after the
other](user/solidification.md#several-simulations-one-after-the-other) explains its use.

- **Rows.** Each row has an input file and a results file. The profile is that of **File > Foundry profile**,
  until you choose another one in this window. Two rows with the same results file are refused, also when two
  paths lead to one file. A results file that a simulation of the list reads, such as a model, is refused after
  the estimate.
- **Estimates first.** "Estimate all" estimates every row without a result. The list starts only when all of
  them have a valid estimate. A change of the project, of an input file, of a model or of the number of threads
  drops the estimate. The estimate also finds a results file that cannot be written where it should go.
- **Runs.** One simulation runs at a time, as in the window for a single one. An error stays with its row, and
  the next one starts. A file is replaced only if you agreed before the start and nothing has changed it since.
- **What drops the results.** Another project removes the rows. Another profile drops the estimates and keeps
  the results. **File > Save as** keeps the rows and the results, but drops the estimates. The results files
  always stay. If a sheet is all that is left of a run, the app asks first, also before it closes. If the
  project, the inputs or the profile were changed after a run, its row says "(with older inputs)".
- The list is not stored, and the app does not keep the computer awake. The window says both.

**Analysis > Open solidification results** plays a results file that is already there, for example one
that `mrf solidify` wrote. It asks for the file and shows it in a window of its own, like "View results";
several of these windows can be open to compare runs. Each shows beside the name of its file when that file
was written, in local time, for example "File: out.h5, written 2026-12-30 14:28:59". This tells apart two
files of one name, or two runs that were written to one file, if they were not written in the same
second. A window does not follow its file: it keeps the run that it has read. It needs no project. A file
that cannot be read gives
a message in that window. The 3D view of such a window has keys that move the camera, see
[The solidification results window](user/keyboard-shortcuts.md#the-solidification-results-window).

The box "Quantity" offers "Temperature", "Solid fraction" (not for an alloy without one) and
"Solidification time". The last one is one picture for the whole run: when each metal voxel became fully
solid, in seconds, as the results file holds it. The slider, the play button and the speed are off then:
"One picture for the whole run: there is nothing to play." Metal that was not solid at the end of the run
is red, with the line "Not solid at the end of the run" below the color range, and the line "Metal voxels"
says how many voxels that is. [When each place froze](user/solidification.md#when-each-place-froze) explains
the picture.

**A file of an older solver.** The solver is the part of the program that calculates the temperatures, and
it has a version number of its own. When it changes, the same inputs can give other times. The window then
says below the player: "An older version of the solver calculated this run. Its times and temperatures can
differ from those of today. Run the simulation again." Do not compare runs of different solver versions:
run the older one again with the same inputs. The note appears for every file of a solver version before 7,
and for every file that does not say its version. Version 7 counts the true metal in the voxels at the
surface. For castings that do not fit the voxel grid this changes the times by several percent. For a
casting whose walls all lie on the edges of voxels the times of versions 5 to 7 hardly differ, but the
program cannot see that in the file, so the note appears there, too.

An old warning in the list below, that the voxel faces have a larger area than the surface, was true for
that run. It stays there. The sheet of a run names the version of the solver method.

The window has four tabs above the player: "3D view", "Temperature curves", "Curve values" and "Last to
freeze". The second
plots the temperature of every thermocouple of the run over time, and the third lists the same values in a
table. The player moves the marker in both. They work on a computer that cannot show the 3D view, too. A
file without thermocouples says there: "The file has no thermocouples. To record temperature curves, add
[[thermocouples]] to the input file and run the simulation again."
[Solidification simulation](user/solidification.md#in-the-app) explains how to read the curves.

"Load measured curve..." below the plot reads a measured cooling curve from a CSV file and shows it beside that
of the thermocouple you choose. The dialog asks for the separator, the decimal mark, the columns and their
units. What it proposes is visible and can be changed. The offset of the measured time is beside the plot and
starts at 0. While a measured curve is shown, a fifth tab "Measured curve" lists both temperatures and their
difference at each measured time, without a mean or a verdict. "Remove measured curve" takes it away, and so
does another results file. Nothing is written into a file. Reading it counts as a job, like reading a results
file. [The guide](user/solidification.md#in-the-app) has the steps.

"Section" below the player cuts the metal in the 3D view open: "Off", or across the X, Y or Z axis, with a
slider for the position in mm in model coordinates. The section goes through whole voxels and shows their
stored values, without shading, so the colors are exactly those of the color bar. The part on the side of the
camera is hidden, also after the camera has moved to the other side. "Outline" draws the outline of the whole
metal as well. The section stays while the frames are played and when the quantity changes, and is off when
another file opens. The color range and the lowest and highest value stay those of the whole metal, and the
text says so. A voxel without a value is left out; in the picture of the solidification time it is red. Without a 3D view the window does not offer the section.

"Save" at the top right saves the 3D view. "Save picture..." writes a PNG of the view with its section, markers
and color bar. "Save animation..." writes all frames, or every n-th one, as an animated GIF with up to 50
frames per second. The view is drawn a second time off the screen for that, so it keeps its frame, section, camera and
size, and the window can be used while the frames are made. Each picture has a caption in the language of the
window: the quantity with its unit, the time of the frame, what red means when there is red metal, and that the
simulation was not compared with measured castings. A GIF has 256 colors, the same ones for every frame; a PNG
is exact. The file is written at the end, through a temporary file, so a cancel or an error leaves no file and
an old one as it was. It never replaces the open results file or a project: the window refuses such a name.
Saving does not count as a job, so the main window can work or close meanwhile; closing cancels the
animation. While a results file is read, nothing can be saved.
[The guide](user/solidification.md#in-the-app) says when an entry is off.

The tab "Last to freeze" has a row for each body, such as the casting and every riser: when it was solid and
where the voxel is that froze last, in mm in model coordinates. The 3D view marks each of these voxels with a
dot and the number of the row, with and without a section and for every quantity. "Show the markers in the 3D
view" on the tab turns them off. A click on a row, or Enter, moves the section to that voxel, along the axis
that is chosen or X without one, and shows the 3D view. A body that was not solid at the end of the run has
no last place, and its row says so. The tab says when several places froze last at the same time, when it is
not certain which body a place belongs to, and when the file does not have the times of the bodies.
[The last place in each body](user/solidification.md#the-last-place-in-each-body) explains the rows. Without a
3D view the table is still there.

Reading a results file counts as a job, because it can take much memory: while the app works or a
simulation is calculated, no results file can be opened, and while one is read, no other job and no
simulation can start, and the main window does not close.

**Analysis > Compare solidification results** shows two results files side by side in one window. "Open file A..."
and "Open file B..." read them one after the other; only their times, inputs and warnings stay in
memory, not the fields. The tab "Comparison" has a table of the results with the difference B minus A in
seconds and in percent of A, and below it the inputs that differ. The tab "Warnings" has the warnings of
both files. Above the tabs the window says when the casting, the voxel size or the version of the solver is
not the same, when a run ended before all metal was solid, and when a file does not say one of these. What a file
does not hold is "unknown", never equal. The window gives no verdict. A file that cannot be read, or that is
replaced while it is read, gives a message there, and the runs that are shown stay.
The window does not
follow its files. When it reads one file and finds that the other was changed or removed since, it says so. Closing the window only hides it: the entry brings it back with
its runs. The entry is there also while the app works, but the two buttons wait until the job has ended.
[Compare two runs](user/solidification.md#compare-two-runs) explains how to read the tables.

## Mold top and parting plane

With a project open, the casting model of the project can carry a mold top and a flat parting
plane. Both are stored in the project file. The app does not check the plane for undercuts yet
("Undercuts are not checked yet."), and the distance-field analysis does not use them.

### Orientation menu

The **Orientation** menu lists six mold-top choices, one per model axis direction, "Mold top: +X",
"Mold top: −X", "Mold top: +Y", "Mold top: −Y", "Mold top: +Z" and
"Mold top: −Z", and Reset view below them. The mold top is the direction of the model in which the top of the
mold is. The choices are exclusive and the current one is checked. They are disabled without a
project (tool tip: "Open a project to choose the mold top.") and while the app works.

Choosing one turns the 3D view so that the mold top points up, and draws an arrow above the model
pointing to it. The Project panel shows "Mold top: \<direction>" or "Mold top: not set". The
choice marks the project as modified; it is written by **File > Save** (see
[Saving](#saving-and-the-mrcast-file)). When a project with unsaved changes, or one
whose file may lack earlier analyses (see [Analysis](#analysis)), is about to be replaced, the app
asks "Unsaved changes" first.

A model or project that is opened is shown in the isometric view, with its mold top up, or +Z
without a mold top. The viewing direction of the model before is not kept. The whole model is
shown, with its mold-top arrow and its parting plane. When the 3D view
changes its size later (the window or a panel is resized, or a panel opens),
the camera does not move; **Reset view** shows the whole model again. Only when the result of an
analysis is shown or a language is chosen in the **Language** menu is the whole model shown again
in the same viewing direction, and only if you have not turned, moved or zoomed the view since the
app last fitted it.

Below the six choices, **Reset view** moves the camera of the 3D view so that the whole model is
shown, together with what is drawn with it (the mold-top arrow, the parting plane, the slice
and the hot-spot markers), as after opening a model; the viewing direction is kept, also after
the view was turned to a mold top. It is enabled whenever the 3D
view shows a model (the demo solid included), also while the app works, and disabled when the
3D view is not available. The same command is also at the end of the **View** menu (see
[View menu](#view-menu)).

### Parting plane panel

The **Parting plane** panel offers one flat parting plane, perpendicular to the mold-top
direction:

- the check box "Flat parting plane" switches the plane on (it starts halfway between the lowest
  and highest point of the model along the mold top) or removes it;
- "Height along the mold top:" (English keyboard mnemonic T) is the distance in millimeters from the model origin to the plane
  along the mold-top direction, set with a number field or the slider;
- the button "Mid-height" moves the plane halfway between the lowest and highest point of the
  model.

The plane is drawn as a semi-transparent square in the 3D view, and the Project panel shows
"Parting plane: \<height> mm along the mold top". Until a mold top is chosen, the panel says
"Choose the mold top first (Orientation menu)." A change of the plane marks the project as
modified too. Choosing another mold top removes the plane, because its height is measured along
the mold top; the status bar says "The parting plane was removed: place it again for the new mold
top."

## Alloy

**Material > Alloy...** sets the alloy of the open project (workflow step 4). The menu is a menu
of its own, after the **Orientation** menu of steps 2 and 3, because the alloy belongs to the
project and not to the foundry profile it is chosen from; the mold material of the same step
will go there too once the project stores it. The entry is disabled without a project and while
the app works.

The dialog "Alloy of the project" lists the alloys of the foundry profile chosen with **File >
Foundry profile** (the public materials with the profile's materials on top), the same alloys
`mrf set-alloy --profile` accepts. Its first line is the profile line of the status bar (see
[Foundry profile](#foundry-profile)); the next line shows the alloy the project has now, or
"Alloy of the project: not set". When the dialog offers alloys but the project's alloy is not
among them, that line reads "Alloy of the project: \<alloy> (not in the loaded materials)".
Each alloy is one row with the columns **Alloy** (its id; the tool tip shows its description),
**Family**, **Confidence**, **Layers**, **Origins** and **Sources**. The values are shown
exactly as the material files give them and not translated; only these placeholders are
translated:

| Column | Text | When |
| --- | --- | --- |
| **Family** | "not given" | The material gives no family. |
| **Confidence** | "no entries" | The alloy has no entries. |
| **Sources** | "none cited" | No entry cites a source. |

Sources ends with `(TODO(source))` when an entry's source is still missing. The list is read
only: the app never adds, guesses or computes a material. Select an alloy and press **OK** (or
double-click it); **Cancel** changes nothing.

For a draft profile the dialog says "This foundry profile is a draft: it has not been released.
Its alloys may still change." When there is nothing to choose, the list is hidden, **OK** stays
disabled and the dialog says why:

| Dialog | When |
| --- | --- |
| "There is no alloy to choose: no foundry profile is loaded. Choose one with File > Foundry profile." | No profile directory is chosen, or the chosen one does not load. |
| "There is no alloy to choose: this installation has no public materials, so no foundry profile can be loaded." | The Windows installation and an installed package (see [Foundry profile](#foundry-profile)). Also a source checkout when the app has no access to its `data/`; in that case the log has the reason. |
| "There is no alloy to choose: the loaded materials hold no alloy." | The profile loaded, but neither it nor the public materials define an alloy. |

Choosing an alloy changes only the alloy of the project: the Project panel shows "Alloy:
\<alloy>" (or "Alloy: not set"), the "Workflow steps" panel turns step 4 to "Done", and the project
is marked as modified until **File > Save** writes it, as for the mold top. The report shows the
saved alloy. The model's mass stays a `TODO(source)`: no density with a source exists yet.

## The panels

### View menu

Each panel can be closed with the button in its title bar. The **View** menu ("Widok" in
Polish) brings it back: it first lists the panels "Project", "Parting plane", "Workflow steps",
"Casting model", "Distance field", "Feeding zones", "Gating inputs", "Gating calculation",
"Risers", "Gating system", "Chills" and "Riser proposals", each with a check mark while the panel is shown. Choosing a panel shows it, or closes it if
it is shown.

The panels still appear and hide by themselves as described below. An entry is disabled while its
panel has nothing to show and is hidden: the Project, Parting plane and Workflow steps entries
without an open project, Casting model, Gating inputs, Risers, Gating system and Chills before a model is opened, Distance field
without a shown analysis, Feeding zones and Riser proposals until Analysis > Find hot spots has run for the shown
analysis, and Gating calculation without a result. A shown panel can always be closed from the
menu. The same entries are in the menu that opens with a right click on a panel title bar or on
the tool bar.

Below the panel entries and a separator are three entries that change how the model is drawn. Each
has a check mark while it is on, and stays on or off when another model is opened:

- **Transparent model (wireframe)** (Ctrl+Shift+W) draws only the edges of the triangles.
- **Show outline** (Ctrl+Shift+B) draws the edges of the box around the model.
- **Stereo red/blue** (Ctrl+Shift+3) draws the 3D view for red and blue 3D glasses.

Below another separator are the camera commands. They move only the camera of the
3D view. These entries and the three above are enabled whenever the 3D view shows a model, also while
the app works. The right-click menu does not have them.

- **Standard views** turns the camera and shows the whole model: **Front view** (Ctrl+1), **Back
  view** (Ctrl+2), **Left view** (Ctrl+3), **Right view** (Ctrl+4), **Top view** (Ctrl+5), **Bottom
  view** (Ctrl+6) and **Isometric view** (Ctrl+7). The mold top is up, or +Z without a chosen mold
  top. With +Z up, Front looks along +Y and Right along −X; [Keyboard
  shortcuts](user/keyboard-shortcuts.md#standard-views) gives the axes of every view for each mold
  top.
- **Move the view** rotates the view around its center by 15° (Left, Right, Up, Down) or by 90°
  (Shift+Left, Shift+Right, Shift+Up, Shift+Down), pans it (Ctrl+Left, Ctrl+Right, Ctrl+Up,
  Ctrl+Down) and zooms in (+) and out (-). These keys act only while the 3D view has the focus. The
  model moves in the picture the way the arrow points.
- **Zoom to the point under the cursor** (F, only while the 3D view has the focus) moves the point of
  the model under the mouse cursor to the center of the view and zooms in. It does nothing when the
  cursor is not over the model.
- **Reset view** is the same command as **Orientation > Reset view**, with the same key (Ctrl+0) and
  the same enabled state.

### Casting model

Describes the imported file, one item per line:

- "File": the file name, "Format": STL or STEP.
- "Length unit of the file": the unit used for the import. It reads "Length unit: mm, assumed" when
  neither the file nor the user gave a unit, so check "Size". That is so for a project that
  `mrf import` made from an STL file without `--unit`, and for a STEP file that declares no length
  unit, also when it was opened or made into a project in the app. If the millimeters are wrong,
  import the file again with `--unit`. A project of an STL file from an older program does not
  record this. The app itself always asks for the unit of an STL file.
- "Size": the extent of the model in x, y and z, in millimeters.
- "Triangles": the number of triangles of the surface.
- "Watertight: yes/no": whether the surface encloses a volume.
- "Surface area: \<area> cm²": the area of the surface, in square centimeters. It reads
  "Surface area: not available (separate bodies touch or overlap)" when the import warnings say
  that separate bodies overlap, or when flat faces of separate bodies are found to touch: the
  area would then count surface that lies inside the metal.
  It reads "Surface area: not available (the surface runs through itself)" when the import
  warnings say that one closed body runs through itself, for the same reason. When separate bodies
  overlap as well, the text about the separate bodies is shown. Separate bodies that only touch are
  not looked for in such a model, so the text about the surface that runs through itself stays.
  It reads "Surface area: not available (could not check whether separate bodies touch)" when
  the search for touching faces would take too much work for this model and stops before it has
  checked everything. No contact was found then, and the bodies may well be apart, but the area
  is withheld because it could be too large. It can happen when very many triangles that face
  opposite ways lie close together in the same planes, for example between many neighboring
  bodies with small gaps, and more easily when the triangles are long and thin.
  The same text is shown for a model of more than one closed surface when the import warnings report
  an inconsistent orientation or inverted normals and no overlap, because the search needs correct
  normals. The area is still shown when the bodies are clearly apart, that is, when none of them is
  hollow and the bounding boxes of no two bodies touch or overlap. A single hollow body that is
  completely inside out keeps its area, and so does a single body with a flat sheet beside it that
  has consistent orientation.
- "Volume: \<volume> cm³": the enclosed volume, in cubic centimeters. It reads "Volume: not
  available (the surface is not watertight)" for an open surface, and "Volume: not available
  (see the import warnings)" when the volume would be wrong, for example after an inconsistent
  orientation, inverted normals, overlapping bodies or a surface that runs through itself.

Below it the import warnings are listed ("No import warnings." when there are none).

### Distance field

Appears after an analysis. At the top are the **Slice axis** (X, Y or Z; English keyboard mnemonic S) and a slider that moves
the slice through the voxel grid; the line under it reads, for example, "Layer 8 of 15, Y = 0
mm". The slice starts at the middle layer.

The numbers below are all lengths in millimeters unless stated otherwise:

- **Voxel spacing**: the edge lengths of one voxel (x × y × z). The model is cut into a grid of
  such small cells for the analysis; the thinnest wall needs enough voxels across it (see below).
- **Voxel grid**: the number of cells along x, y and z.
- **Voxels inside the solid**: how many voxels lie inside the casting.
- **Thinnest wall**: shown as "(estimate)" when the app estimated it, with a plus-minus uncertainty
  unless the estimate is fewer than four voxels across or a warning names a narrow place, or
  "(given)" when a thickness was supplied (in the dialog "Analysis resolution", or with
  `mrf analyze`). Without a given thickness, it reads "not
  determined (part of the solid is not resolved)" when the grid does not capture the whole
  solid or closes a gap between two parts of it, because then no reliable figure exists, "not
  determined (separate bodies nearly touch)" when the warnings name only a narrow gap
  between two bodies, and "not found" when no voxel center lies inside the solid, because the
  voxels are too large. The uncertainty is rounded to one or two significant digits and the value to the same
  decimal place.
- **Voxels across the thinnest wall**: how many voxels fit across the thinnest wall, with the
  required minimum in brackets ("at least 4" in the screenshot below). Fewer voxels than the
  minimum trigger a warning.
- **Maximum distance**: the largest distance from a voxel center inside the casting to its
  surface. It can be up to half a voxel diagonal below the radius of the largest inscribed sphere.
  The slice is colored by this distance, from 0 at the surface up to this value, as the legend
  shows.
- **Flat walls along the grid axes**: how thick the grid makes the walls between two flat faces along
  its axes. The line names the wall with the largest relative thickness error, with its true
  thickness, the thickness on the grid and its area, and says how much of the surface these walls
  make up. Curved and oblique walls are not compared. It is information, not a warning. From an
  error of 0.5 % on, another line can propose an "Explicit voxel spacing" that fits these walls better.
  When a warning says that separate bodies nearly touch, that line is there only for a spacing below
  the narrowest gap, because any other could join the bodies. Without it, a finer spacing below the
  gap may still fit the walls better. A line that starts with "Flat walls missing on the grid" names
  walls that lie between two voxel centers. The figures are those of
  [`mrf analyze`](cli.md#mrf-analyze), which has more about them. A project does not store them, so they
  are there only right after an analysis; a stored analysis says "thickness error not known
  (calculated only during an analysis, not stored)". Run the analysis again to see them. "the
  thickness error could not be calculated" means that only this comparison failed, for example for
  lack of memory; the analysis itself is complete.
- **Solidification modulus**: M = V/A of the whole casting, shown as "\<M> mm (V = \<V> cm³, A =
  \<A> cm²)": V is the volume of the casting in cm³ (see [How the volume is
  taken](user/hot-spots-and-feeding-zones.md#how-the-volume-is-taken)) and A is the cooling area,
  the surface area of the casting in cm²: the surface of the model without the faces where its
  separate bodies touch or overlap. It is "undefined" when the region touches no casting surface or
  no voxel lies inside the solid, and "not computed" for analyses stored before the modulus was
  added. A modulus computed with an older modulus method version is marked with a warning sign (⚠)
  in the **Modulus [mm]** column; its tooltip and the Distance field panel say "Computed with an
  older modulus method (v3, current v4); run the analysis again." When the whole analysis was stored
  by an older version, the panel also says "Computed with an older distance analysis (v5, current
  v6); run the analysis again." An analysis from before mrFOUNDRY turned triangles that face the
  wrong way at import, of a model that has such triangles, gets one line for both instead: "Computed
  with an older distance analysis (v5, current v6), before the program turned triangles that face
  the wrong way at import; the modulus, the hot spots and the necks can be wrong. Run the analysis
  again." The line about the modulus method then does not ask for it once more, nor does it in the
  tooltip, where the line about the triangles asks. When the project
  also holds a current analysis with a distance field, the panel and the tooltip name its row in the
  Project panel instead of asking for a new one. An analysis calculated with the model in another size
  gets a line with both sizes, and only that line asks for a new analysis ([Old
  analyses](user/troubleshooting.md#old-analyses)). An analysis from before a check of the voxel grid
  was added gets a line when none of the others is there: "Stored before a check of the voxel grid
  was added, so a warning can be missing; the missing check does not change the numbers. Run the
  analysis again." The modulus of an analysis in another size
  has the same warning sign (⚠) in the column, and the tooltip says that the modulus can be
  wrong. When a newer version of the program stored the analysis, the panel says "Computed with a
  newer version of mrFOUNDRY (distance analysis v7, this program v6). Update mrFOUNDRY.", and the
  same for the modulus method. These lines do not ask for a new analysis, which would only add a
  result of an older method. A modulus of a newer modulus method also has the warning sign (⚠) in the
  column, with the same line in its tooltip. Use the model of the whole casting: [the modulus of a half
  model is too small](user/hot-spots-and-feeding-zones.md#use-the-whole-casting-not-a-half-model), and
  no warning says so.
- **Volume V**: how V was taken. For most models it is "exact, from the part of every voxel that is
  metal". For a model drawn as several bodies that overlap, V can be "from the part of every voxel
  that is metal, estimated where bodies overlap (see the warnings)"; a warning then gives the
  accuracy. In both cases, if walls are thinner than a voxel, the line of the modulus says that it is
  not for a riser, and a warning says why. An analysis stored before modulus method version 21 has a
  line with the two values between which the modulus lies instead. For the other models V is "counted
  in whole voxels", and a warning gives the reason and what to do.
- **Voxel volume vs model volume**: only when V is counted in whole voxels: how far V is from the
  volume of the model, in percent with its sign, with the tolerance. The modulus carries this error.
- **For comparison only, r/k**: the maximum distance divided by 1 (plate), 2 (cylinder) and 3
  (sphere), in mm. It is a comparison with ideal shapes, not the modulus.
- **Computed in**: the computing time in seconds.
- "Stored in the project.", "Not saved: no project is open." or "Not stored in the project: run
  the analysis again to store it."

Numbers of the modulus, V and A are shown with four significant digits.

![Distance field of the demo solid](images/desktop-app-analysis.png)

The screenshot shows the demo solid after Analyze, made with `tools/screenshot_app.py --analyze`.

### Project

Appears when a project is open. It shows the project name and file, the mold top and the
parting plane (see [Mold top and parting plane](#mold-top-and-parting-plane); "Parting plane: not
set" while there is none), the alloy ("Alloy: not set" while there is none, see [Alloy](#alloy)),
and the list "Stored
analyses" with the columns **Date**, **Spacing [mm]**, **Thinnest wall [mm]**, **Modulus [mm]**
and **Warnings** (the number of warnings). In the wall column "not determined" or "not found" can
appear, and "undefined" in the modulus column. Hovering a modulus cell shows V and A.

Clicking an analysis, or pressing Enter on the selected one, shows its stored distance field and
numbers without recomputing anything; the status bar then says "Stored analysis of \<date>. ...".
The arrow keys only move the selection, so moving through the list reads no field. If an entry
was stored without its field, a dialog "No distance field" says so when you choose it; if the
field cannot be read, "Cannot show analysis". The list is disabled while the app works.

### Workflow steps

Appears when a project is open. It lists the eleven workflow steps of the project with the
columns "Step", "State" and "Reason", read only. What each state means is described in
[user/workflow-steps.md](user/workflow-steps.md#the-workflow-steps-panel).

### Feeding zones

Appears at the bottom after Analysis > Find hot spots. It shows a note that the method is
geometric (overheating at corners, cores and chills are not modeled), the label "Not stored in
the project yet", a summary line ("Feeding zones: \<count>. Minimum prominence of a hot spot:
\<threshold> mm. \<volumes> Computed in \<seconds> s.", where the volumes are exact, estimated
where bodies of the model overlap, or counted in whole voxels), the check box "Show markers in the 3D view" (a semi-transparent sphere and
the zone number at each hot spot; choosing a table row makes its sphere opaque and puts its
number, in white, on a black frame), the zone table
(zone, hot spot position, r and how much larger the true radius can be because of the grid,
prominence, V, M, cooling surface, contact area, k = r/M, warnings), a line that says why when it is
not known how much larger, the necks between touching zones (with how much smaller or larger the
true radius can be because of the grid) and the warnings: those of the shown analysis, as in the
Distance field panel, then those of the step, the same text once. A warning that the distance field is of an older
analysis version comes before them.

Two buttons work on the zones shown; both are disabled without zones and while the app works:

- **Check convergence (h/2)** finds the hot spots again on a grid with half the voxel spacing
  and compares them with the zones shown. The text below the buttons gives the two spacings,
  the numbers of hot spots, the matched pairs, the largest shift of a matched hot spot, the
  largest offset of a hot spot from its position region at h/2 with that region's limit, and
  a result line. The result is that every hot spot has a counterpart on the other grid
  and its position converged (the offset is within its limit; the shift may still exceed the
  limit where the geometry does not fix one position, for example on the mid-plane of a plate),
  that no difference was found but the finer grid has warnings, that the hot spots depend on the grid, or that only the necks do. The next line says when a grid
  of the check joins separate bodies that have a gap between them in the model. For an analysis from
  before the import turned triangles of the model, a line says not to take the result for the zones
  shown. Below the text a table gives every compared neck, also when no difference was found: its
  radius at h and h/2, the change, its limit and whether the grids agree. From 625 000 voxels in
  the metal or 2.5 x 10^6 cells in the box around the
  solid, both at h, a question "Check
  convergence (h/2)" asks first. When the grid at h/2 would exceed the cell limit, the message
  "Convergence check failed" says so at once, without the question. The
  check [can be canceled](#canceling-a-job) while it runs.
- **Feeding routes** needs at least one zone chosen in the zone table (Ctrl+click for more);
  the chosen zones are the riser zones, there is no default. It shows, for every zone without a
  riser, the route to a riser zone, the narrowest neck, the largest deficit and the inversion,
  and the warnings of the Heuvers check.

With both results the panel also compares the routes at h and h/2. The results are not stored either;
a new analysis or new zones drop them, and choosing other riser zones drops the routes and their
comparison. Details:
[user/hot-spots-and-feeding-zones.md](user/hot-spots-and-feeding-zones.md#in-the-desktop-app).

### Riser proposals

**Analysis > Propose risers** opens the panel "Riser proposals", a tab beside the Feeding zones panel. It is
available after Analysis > Find hot spots.

- The panel has a field for every value that [`mrf propose-risers`](cli.md#mrf-propose-risers) needs, with its
  source keys. **No value has a default.** What is missing or wrong is named below its field.
- "Propose risers" calculates in the background and lists the risers: the zone that carries each one, the
  zones it feeds, its size, what decided the size, and its warnings. A riser without a size stays in the table
  with the reason. Zones without feed have the reason too. With a mold top, each row also says where the riser
  stands, or why it has no place. Choosing a row highlights the zone in the 3D view.
- "Take into the list" adds the chosen risers to the panel [Risers](#risers), with a free id, the diameter, the
  height and, when it has a place, the base point and the axis. The kind and the neck are for the user to
  enter. A riser of the list is never moved by a proposal. The same proposal is not added
  twice while its riser is in the list.
- Other zones, another analysis, model or mold top, or a changed value remove the proposals. An analysis that the
  command would refuse is refused here too, with the reason.
- Nothing is stored in the project. The feeding distance is not checked.

The fields and the table are described in
[user/risers.md](user/risers.md#let-the-program-propose-risers).

![Panel Riser proposals with two risers, the first one taken into the panel Risers](images/riser-proposals.png)

### Gating inputs and Gating calculation

These two panels calculate a gating system from values you enter; the app has no default for any
physical value. They open as tabs beside the Casting model panel. When that leaves too little room
for the 3D view, the Workflow steps panel is closed; the View menu shows it again.

- **Analysis > Gating inputs** opens the panel "Gating inputs" for the inputs, among them the
  ingates, which can also be placed in the 3D view. It needs an opened model.
- **Analysis > Calculate gating system**, or "Calculate" in that panel, runs the calculation in the
  background and shows its result in the panel "Gating calculation": the values (among them the pour
  time, the choke area and the yield), the ingates with their velocities, and the warnings. It needs
  a project with a mold top and complete inputs. Until then it is disabled, and the "Gating inputs"
  panel says what to do.
- **Analysis > Export gating calculation...** writes the shown result with its inputs to an HTML page
  or a draft PDF, the ones of [`mrf gating --html` and `--pdf`](cli.md#mrf-gating) and in English
  like them. Nothing is calculated again. The file types and names work as in [Report](#report); the
  suggested name is the project file name with `-gating.html`. The status bar says "Gating
  calculation written: \<file>". Without a result it is disabled. It never replaces a project or the
  file of the gating inputs.
- **File > Export report with gating calculation...** puts the shown result into the project report
  instead. See [Report](#report).

Two limits apply:

- **The calculation is not validated against measured pours.** It is a quasi-steady hydraulic
  calculation, not a filling simulation.
- **Nothing is stored in the project,** neither the inputs nor the result. The inputs can be saved
  to a file of their own, which [`mrf gating`](cli.md#mrf-gating) reads too. The app asks about
  unsaved inputs before another model or project replaces them, and before the window closes. The
  result is removed when something it depends on changes.

The inputs, the levels, the ingates in the 3D view and a worked example are described in
[user/gating.md](user/gating.md).

### Risers

**Analysis > Risers** opens the panel "Risers", one more tab beside the Casting model panel, with a list
of cylindrical risers: id, open or blind, the sizes of the body and of an optional neck, the base point
and the axis. It needs an opened model, and makes room for the 3D view like the gating panels.

- **No size has a default.** Enter the sizes, or take them from the [riser proposals](#riser-proposals).
  What is missing or wrong is named below the fields. The axis of a new
  riser is the mold top of the project, if one is set, and the panel says so.
- The [form of the simulation inputs](#the-form-of-the-input-file) takes these risers as bodies when you
  ask for it, and checks then that they touch the casting and do not overlap.
- **The list is not stored in the project.** "Save..." and "Open..." write and read a JSON file of its
  own, a list of `RiserSpec` records with lengths in meters. A list with a missing or wrong value is not
  saved; the message names the riser.
- The 3D view draws the valid risers with their body and neck, and a mark at the base point of the
  others. "Place in the 3D view" sets the base point of a riser with a click on the casting; a drag
  moves a riser over it. Esc ends the placing.
- The app asks about unsaved risers before another list, model or project replaces them, and before
  the window closes. Another model or project empties the list.
- **File > Export STEP...** can write these risers to a STEP file, fused with the casting (see
  [STEP solid](#step-solid)).
- "Fill in from the panel Risers" in the panel "Gating inputs" takes the volumes of these risers, body and
  neck as full cylinders, for the poured mass and the yield. It asks before it replaces volumes, fills in
  nothing while a riser is not complete, and a note says when the list gives other volumes since.
- **Analysis > Export parts list...** writes the risers and the parts of the panel
  [Gating system](#gating-system) to an HTML page or a draft PDF in English, for the people who make the pattern:
  sizes without any allowance, positions in the coordinates of the model, and the volume of each part alone. It
  needs a project and something in one of the two panels; its tool tip says what is missing. An incomplete riser
  or part is named, and nothing is written. The suggested name ends in `-parts.html`, and the status bar says
  "Parts list written: \<file>". See [user/risers.md](user/risers.md#export-the-parts-list).
- The app does not check whether these risers feed the casting.

The fields, the placing and the file are described in [user/risers.md](user/risers.md).

![Panel Risers with one complete riser and a new one](images/risers-panel.png)

![Two risers and the mark of a third in the 3D view, the selected one in red, and the panel Risers](images/risers-placing.png)

![Panel Gating inputs with volumes from the list of risers and the note that the list has changed](images/gating-riser-volumes.png)

### Gating system

**Analysis > Gating system** opens the panel "Gating system", one more tab beside the Casting model panel, to
enter a sprue, a runner, ingates and a filter and see them on the casting. It needs an opened model.

- **No size has a default, and none is proposed.** What is missing or wrong is named below the fields. The
  direction of a new part is the mold top of the project, if one is set, and the panel says so.
- **Complete parts are drawn in the 3D view** and follow the numbers. They stay there when the panel is closed.
  The points of the others have marks.
- **"Place in the 3D view"** sets the points of a part with the mouse: an ingate on the casting and the runner, a
  runner in a plane at a level that you give, a sprue on the runner or in such a plane, a filter in the middle of
  the runner. A drag moves a point. No click fills in a size. Esc ends the placing.
- **Areas:** the area of the entered sizes stands beside the one of a current gating calculation, with the
  difference as a number. An outdated calculation is not shown.
- **The parts are not stored in the project.** "Save..." and "Open..." write and read a JSON file of their own,
  with lengths in meters, angles in radians and a version number. Only complete parts are saved.
- The app asks about unsaved parts before another file, model or project replaces them, and before the window
  closes. Another model or project empties the panel.
- **File > Export STEP...** can write the parts to a STEP file, each as a separate solid (see
  [STEP solid](#step-solid)). The [form of the simulation inputs](#the-form-of-the-input-file) takes them,
  without the filter, as bodies when you ask for it. Both check the contacts of the parts then. The panel
  itself does not check them.
- **Analysis > Export parts list...** lists the parts together with the [risers](#risers).

The fields and the file are described in [user/gating-parts.md](user/gating-parts.md).

![Panel Gating system with the parts on a box, and the areas of a gating calculation](images/gating-parts-panel.png)

![A complete runner that one sees through, the red marks of an ingate and its fields in the panel](images/gating-parts-placing.png)

### Chills

**Analysis > Chills** opens the panel "Chills", one more tab beside the Casting model panel, to enter chills as
blocks and cylinders and see them on the casting. It needs an opened model.

- **No size and no material has a default, and none is proposed.** What is missing or wrong is named below the
  fields. The material is an ID of the foundry profile; the panel does not check whether the profile has it.
- **"Place in the 3D view"** puts the contact face of a chill on the casting with a click, along the surface. A
  drag moves the chill, and a number turns a block on the surface. Esc ends the placing.
- **Complete chills are drawn in the 3D view**, purple, and follow the numbers. They stay there when the panel is
  closed.
- **The contact is not checked.** After a click the panel says so if the surface is known to bend under the contact
  face. It refuses no place.
- **The chills are not stored in the project.** "Save..." and "Open..." write and read a JSON file of their own,
  with lengths in meters, the turn in radians and a version number. Only complete chills are saved.
- The app asks about unsaved chills before another file, model or project replaces them, and before the window
  closes. Another model or project empties the panel.
- The [solidification simulation](#solidification-simulation) can take them as bodies, with "Take the chills" in the
  form of its input file.

The fields and the file are described in [user/chills.md](user/chills.md).

![Panel Chills with a block on an inclined face and a cylinder on a flat one](images/chills-panel.png)

## Warnings

Warnings are shown, never hidden, in the panels with a bullet each. The count appears in the
status bar and in the project list.

- **Import warnings** (Casting model panel): the model size is implausible for a casting (check
  the length unit); the surface is not watertight (for a STEP file the text can go on with a place where
  two faces miss each other: "Faces of the model do not meet near the point ..."; rebuild that joint
  in CAD); some triangles faced the other way than their
  neighbors and were turned; neighboring triangles have opposite orientation and could not be
  repaired, so the voxel grid is empty where bodies overlap; the surface, or one of its separate
  bodies, is closed but its normals point inwards; separate bodies overlap; the surface runs
  through itself; the file declares its own unit and the chosen one was ignored; the file
  declares no unit or inconsistent units, so an assumption was made; the file has bodies that
  are hidden in CAD, which were read as part of the casting; the file has a part with two shape
  representations in the same place, which were both read. Separate bodies that only touch (a
  riser standing on a face of the casting, a sleeve around a riser) are checked for
  watertightness one by one and give no warning; the faces where they touch are not cooling
  surface in the modulus. Overlapping bodies that share an edge are checked one by one, too, and
  give the warning about bodies that overlap. In a STEP file the same holds for a body that is
  stored twice and for overlapping bodies that share all edges around a face, when at least one of
  the two is a solid. In an STL file, and between two STEP bodies stored as loose surfaces, these
  two cases and an inverted body that shares a whole face with another one are still reported only
  as not watertight. So are two voids of one solid that lie in the same place or overlap and share
  all edges around a face.
- **Analysis warnings** (Distance field panel): too few voxels across the thinnest wall; the cell
  limit forces a coarser voxel spacing; only a few voxels across the smallest dimension of the model
  (the field is unreliable; give a finer voxel spacing or a thinnest wall no thicker than the
  model); the given thinnest wall is thicker than the model itself; no voxel center lies inside the
  solid; the thinnest-wall estimate is unreliable; part of the solid is not resolved by the voxel
  grid (the volume or surface check); the voxel volume was not checked against the model, because the
  triangles of the surface mesh are not consistently oriented, and without a given
  thinnest wall the thin sections were not checked either (repair the orientation in CAD); a gap
  narrower than a voxel within one body is closed (the gap check; use a finer voxel spacing); separate bodies nearly touch, with each pair given as joined
  by the grid or kept apart; bodies that touch or overlap meet in a sharp notch, so the distance
  field is not measured to the surface; too much of the surface lies on sections with too few voxels across
  them (the thin-section check); a section next to a thicker one is not counted as a wall
  (the text says when the grid needs no change for it); the metal has a narrow place that the
  thinnest-wall estimate misses, given with its thickness and coordinates; the model
  lies far from the origin compared with the voxel spacing, so the same model stored with other
  precision may give a different voxel mask (move the model nearer the origin); the modulus is
  unreliable, may be too large, or is undefined; part of the cooling area lies in gaps narrower than a
  voxel between bodies that the voxel grid joins, so the modulus is too small if the bodies touch there
  (join them into one in CAD; a finer voxel spacing does not correct this); the volume of the modulus
  is counted in whole voxels, for example because voids overlap; bodies of the model overlap, so the
  volume is estimated in part (the warning says how accurate it is); the surface is so large for the
  voxel spacing that
  the area of a small feeding zone is less certain; the bodies of the surface mesh cannot be told
  apart, so faces inside the casting can count as cooling surface. Most say what to do, for example to
  give a finer voxel spacing, which you can do in the dialog "Analysis resolution" (Analysis >
  Analyze) or with `mrf analyze` (see [cli.md](cli.md)).
- The import warnings stored with an analysis appear in the Distance field panel too. For an analysis
  from before mrFOUNDRY turned triangles that face the wrong way, the warnings caused by such triangles
  are left out when the import turns them now: running the analysis again is enough. The counts in
  the status bar and in the project list leave them out too; `mrf info` counts all stored warnings.

## Saving and the .mrcast file

A project is one `.mrcast` file holding the casting model and the stored analyses with their
distance fields. Analyses are saved when they finish, so the file is normally current already.

A change of the mold top, of the parting plane or of the alloy is not written until you save.
**File > Save** reads the file again and merges: every analysis already in the file is kept
(for example one added meanwhile by `mrf analyze`), and one the window holds but the file lacks
is added back. If the file is gone, the window's state is written. The status bar then says
"Project saved: \<file>". A warning dialog appears if the file cannot be read, holds another
casting model, or cannot be written.

Another program can also change the settings of the project while the window has it open, for
example `mrf set-mold`, `mrf set-alloy` or a second window. The settings are the mold top
together with the parting plane (one setting, because the plane is measured along the mold top),
the alloy and the project name. **Save** compares the window and the file with the project as the
window last read or wrote it:

- A setting changed only in the file is kept, and the window shows it after the save. The dialog
  "Project settings changed" names each such setting with its value before and now. To go back to
  an earlier mold top, parting plane or alloy, set it again and save. (The window cannot clear a
  mold top or an alloy, so the dialog leaves this advice out if the earlier value was "not set".)
- A setting changed only in the window is saved.
- If both changed the same setting to different values, nothing is written yet. The dialog
  "Project file changed" names each such setting with its value in the window and in the file.
  "Save this window's version" replaces those values in the file. Cancel (the default) writes
  nothing and keeps your changes in the window.

The same holds for the save before an analysis or a report export, and for the save offered when
you close the window or open another project. After Cancel the analysis or the export does not
start, and the window and the project stay open.

### Save as

**File > Save as...** asks for a project file ("Save project as", filter "mrFOUNDRY projects
(*.mrcast)"). The suffix `.mrcast` is added when missing, and an existing file is replaced only
after a question (see [Replacing files](#replacing-files)). The status bar then says
"Project saved: \<file>".

- **With a project open** the dialog starts at the project's file. The project as the window
  holds it, unsaved changes of the mold top, the parting plane and the alloy included, is
  written to the new file, merged with the analyses and the settings of the open file as
  **File > Save** merges them, with the same question when both changed a setting and the same
  message "Project settings changed" when only the file did. The window
  then holds the new file: its name is in the title bar and **File > Save** writes to it. The old
  file is read but not changed. Choosing the open file itself is the same as **File > Save**.
  If the analysis shown is not in the project because another program overwrote it ("Analysis not
  stored"), "Analysis not in the new project" says before the file dialog that the new file will
  not contain it either: **Save without this analysis** goes on and leaves it in the window, and
  **Cancel** (the default button, also Esc) writes nothing.
  If the open file is gone, the project as the window holds it is written, without a warning.
  In two other cases the analyses of the open file cannot be merged. The project as the window
  holds it is then still written to the new file, and "Analyses not merged" says why:
  - The open file cannot be read (for example it is damaged, or access to it fails): analyses
    and settings another program may have changed in it are not in the new file, and the reason is given.
  - The open file was replaced by a project of another casting model. It can be read, but "The
    project was saved as \<new file>, but the open file \<old file> now holds another casting
    model, so its analyses are not in \<new file>."
- **With a model opened by File > Open model** the dialog starts at the model's name with
  `.mrcast`. A new project is created from the model, as **New project from model...** creates
  it from the same file and unit (a STEP solid is stored too), and is opened. The model file
  must still be there and must not have changed since it was opened; otherwise "Cannot save
  project" appears with the reason "The casting model could not be imported. See the
  details." and nothing is written. **Show Details...** then says `<path> changed after it
  was imported; import it again` (the file was changed, for example exported again from CAD)
  or `<path> cannot be read after it was imported (<reason>); import it again` (the file was
  deleted, moved or cannot be read). Open the model again with **File > Open model...** (from
  where it is now; restore it first if it was deleted), then use **Save as...** again (see [troubleshooting](user/troubleshooting.md#save-as-says-the-casting-model-could-not-be-imported)).
  An analysis run before the project existed is not stored in it: the
  shown distance field and the hot spots found on it are cleared, and **Analysis > Analyze**
  stores the next analysis in the new project. When such an analysis is shown, "Analysis
  results will be lost" says so before the file dialog opens: **Save without results** goes on, and
  **Cancel** (the default button, also Esc) writes nothing and keeps the results in the window.

With the demo solid shown there is nothing to save, so Save as is disabled.

## Report

**File > Export report...** asks for an HTML or PDF file (filters "HTML reports" and "PDF files";
suggested name: the project file name with `.html`). The format follows the suffix of the name
(`.html`, `.htm` or `.pdf`). A name without such a suffix gets the one of the selected filter
appended. If you leave the suggested name unchanged and select "PDF files", the app writes a
PDF and replaces `.html` by `.pdf`. A suffix you typed is kept: `a.pdf` under the HTML filter
writes a PDF. The PDF is a draft rendering through Qt (see [report.md](report.md)); the project
is read and the report rendered in the background job, the PDF page layout runs on the GUI
thread right after it. It writes the report of the project **as saved in its file**; the status
bar says
"Report written: \<file>".

An analysis is stored when it finishes, so the report normally contains the one the window shows.
While an analysis is shown that another program overwrote right after it was stored ("Analysis not
stored"), the app first says in "Analysis not in the report" that the report will not contain it
and shows only the analyses stored in the project. **Export without this analysis** goes on;
**Cancel** (the default button, also Esc) writes nothing, so that you can run the analysis again.
The app notices a program that replaces the file later only when it reads the file for the report,
so it does not ask then, but says afterwards that the report lacks the analysis shown (see below).

Edits that are not saved yet (mold top, parting plane, alloy) would be missing from the report, and
so would earlier analyses that the window lists but the file lacks. The app therefore first asks, in
the dialog "Unsaved changes":

- With such edits: "The project \<name> has unsaved changes that the report would not show.
  Save them before exporting?"
- When the file may lack earlier analyses, after "Cannot show analysis" or "Analysis may not be
  stored" (see [Analysis](#analysis)): "The project file \<name> may no longer hold all earlier
  analyses listed in this window. The report would not show the missing ones. Save the project
  before exporting?"
- With both, the first question, followed by "Saving also keeps the earlier analyses listed in this
  window, should the file no longer hold them."

The buttons are "Save and export" (the default; the report shows the edits and all analyses listed
in the window), "Export saved version" (the report shows the file as it is, without the edits and
without the analyses that the file lacks) and Cancel. The file dialog comes after this question;
cancelling either one saves nothing. If the app has found that the file holds another casting model
or cannot be read as a project, the buttons are only **Save as...** and Cancel, because
**File > Save** and the export would be refused (see [Analysis](#analysis)); after that save the
export goes on with the new file. With "Save and export" the project is saved only after you have
chosen the report file, and the report is written once the save has succeeded; if the save fails,
its error dialog shows and nothing is exported.

The report is rendered from the project file as it is on disk when the export runs, not from the
copy the window holds. Analyses that another program added to the same casting model since the
project was opened are therefore part of the report, and so are settings it changed. When the report
then has another mold top, parting plane, alloy or project name than the window, or lacks an
analysis listed in the window, the report is written and the dialog "Report differs from the window"
says so. It names each such setting with its value in the window and in the file, which is the one
in the report. It says if the analysis shown is missing, and names each other missing analysis with
its date and voxel spacing. The window keeps what it shows, and the project file is not changed.
**File > Save** takes over the settings changed only in the file (see
[Save](#saving-and-the-mrcast-file)) and adds the missing analyses back; after that, set a value of
the window again if you want it, save, and export the report again. The dialog leaves out the
unsaved changes you chose not to save with "Export saved version" and an analysis that "Analysis not
in the report" already named. If the question before the export said that some analyses may be
missing, those not shown are named only together with the one shown.

**File > Export report with gating calculation...** is the same export, HTML or PDF, with one more
section: the [gating calculation](report.md#gating-calculation) that the panel "Gating calculation"
shows, with its yield. Nothing is calculated again, and nothing of it is stored in the project. The
entry is disabled without a result, also after a change has removed it. The questions above come as
usual. "Unsaved changes" then also says: "The report will also show the gating calculation of this
window. It was made with the mold top and the parting plane of this window, also when the project file
has others." With "Export saved version" the section says when the project stores another mold top,
or another parting plane than the one the gate level was taken from.

![The entry in the File menu, with the result it takes; the inputs are invented and the 3D view is off](images/export-report-with-gating.png)

The export is refused in "Cannot export report", and nothing is written, when the calculation is out
of date:

- "The gating calculation does not belong to the project any more: an input, the model, the mold top
  or the parting plane has changed since. No report was written. Calculate the gating system again,
  then export again." This happens when the result goes after you chose the entry, for example because
  "Save and export" took over a parting plane that another program had set.
- "Another program changed the mold top or the parting plane in the project file, so the gating
  calculation of this window does not belong to it any more. Use File > Save, which takes over the
  change or asks about it, calculate the gating system again, then export again." Another parting
  plane matters only when the gate level was taken from it.

The report cannot replace the file of the gating inputs either.
An input that you change while the report is being written does not stop it: the report has the
calculation from the moment the writing started.

If another program replaced the project file with another casting model since the project was
opened, the export is refused with "The project file was replaced by another program. Reopen it,
then export again." and nothing is written. If the window lists analyses, only the window still
holds them, so the message is "The project file was replaced by another program. To keep the analyses
listed in this window, first save the project under another name (File > Save as), then export again.
Opening the project again without that drops them." After that save the window holds the new file,
and the report is made from it.

The report file must differ from the project file. The file is
written to a temporary file and then moved into place, so a failed export leaves an existing
report unchanged. If the app is killed during a write, the temporary file stays (see
[troubleshooting](user/troubleshooting.md#temporary-files-that-a-stopped-program-leaves-behind)).
Errors show "Cannot export report". The same report comes from `mrf report`
(see [cli.md](cli.md)). What each section of the report means is explained in
[report.md](report.md).

## STEP solid

**File > New project from model...** with a STEP file also stores the closed solid in the `cad/`
folder of the project, exactly as `mrf import` does. An STL model has no solid. If the solid
cannot be stored (for example the STEP file is an open shell or a surface, not a closed solid),
the project is still created and a "Solid not stored" warning gives the reason; the project then
has no solid to export.

**File > Export STEP...** asks for a file (suggested name: the project file name plus `-export`
with `.step`, for example `part-export.step`; `.step` is added when the name has no STEP suffix)
and writes the stored solid to it in the background; the status bar says "STEP file written:
\<file>". The file dialog has two filters, "STEP AP214" (the default) and "STEP AP242"; the
selected one sets the STEP schema. AP242 is written as AP242DIS, the Draft International
Standard version of AP242 that the OCCT library offers. The STEP model
in the project is read first: when it is refused, because an older version may have stored an
incomplete solid from it, nothing is written. Then the volume and area of the stored solid are
compared with those of the model: an earlier version may have stored it in the wrong size. If they
differ, nothing is written, and the message says to create a new project from the STEP file. Then the
solid is checked for validity. The file is
written to a temporary file and checked by reading it back (valid solid, the
same number of solids, shells and faces, volume and area within a tolerance, the same center
of mass and inertia) before it is moved into place. If that check fails, the message is "The
exported STEP file failed the read-back check, so it was discarded and an existing file was
kept." As with the report, the export is refused with "The project file was
replaced by another program. Reopen it, then export again." when another program replaced the
project file with another casting model since it was opened; nothing is written then. If the
window lists analyses, the message says to save the project under another name first, as for the
[report](#report).
It is the same function as `mrf export-step` (see [cli.md](cli.md)). The action is disabled
without a project, for a project without a solid (an STL import, a solid that could not be
stored, or a project made by an app version that did not store one) unless the panel
[Risers](#risers) holds a complete riser or the panel [Gating system](#gating-system) a complete part, and
while the app is working.

When the panel Risers holds risers, the app first asks whether to export the casting "With risers" or
"Without risers". With risers, the file holds one solid, the casting fused with every riser of the list;
the suggested name ends in `-with-risers.step`. For a project without a solid of the casting the file holds
the risers alone, each as a solid of its own (`-risers.step`), and the question says why. Solids that
`mrf risers` stored in the project are not the casting; "Export the stored solid" writes such a one. The list is taken as it is
when you choose the menu entry, saved or not, and nothing is stored in the project. The status bar then
says "STEP file written: \<file> (risers: 2, fused with the casting)" or "(risers: 2, without the
casting)". A riser with a missing or wrong value, one that does not touch the casting and two that
overlap are refused with a message that names the riser, and nothing is written. A casting of several
separate solids is refused too. The casting passes the
checks above first. It is the same function as `mrf risers -o` (see [cli.md](cli.md#mrf-risers)).

When the panel Gating system holds parts, one dialog asks for both instead: a check box for the risers, if there
are any, and one for the gating system. Each part becomes a separate solid beside the casting; nothing is fused
with it, and nothing is cut out of the runner around the filter. The suggested name ends in `-with-gating.step` or
`-with-risers-and-gating.step`, or without the casting in `-gating.step` or `-risers-and-gating.step`. A part that
is not complete, cannot be built or touches nothing, and a casting that no part touches, are refused with a
message that names the part, and nothing is written. A gap between two groups of parts is not refused. A
message after the export says what the file holds, names such groups, and for a project without a solid of the casting that the contact with
the casting was not checked. The rules are in
[user/gating-parts.md](user/gating-parts.md#export-the-parts-as-step).

## Replacing files

The save dialogs (new project, Save as, report, STEP export, gating inputs, gating calculation, parts list, risers, gating
system and the [form of the simulation inputs](#the-form-of-the-input-file)) ask before they replace an existing
file. The system dialog asks about the name you typed. When the app adds a suffix afterwards
(`.mrcast`, `.html`, `.pdf`, `.step`, `.toml` or `.json`) and the resulting file exists, it asks again in a
dialog "Replace file": "\<name> already exists. Do you want to replace it?" (preselected answer: No).
Declining writes nothing. The form of the simulation inputs has other buttons, see below. A name that
was not changed gets no second question, except for the gating inputs and the inputs of a simulation
in the cases below. The results file of a solidification simulation is different: the same dialog
"Replace file" asks once, when you press "Start simulation". For the sheet of a simulation, and for a
picture or an animation of its results, it asks once too, after you have chosen the name.

Saving the gating inputs also asks when the save would lose comments in the file, or changes that
another program made to the file shown in the panel after it was loaded or saved there, and when
the file cannot be read to find out. This dialog has the title "Replace file" too, and it opens
even if you already agreed to replace the file in the system dialog. If the app added the suffix,
both questions are in this one dialog. "Replace" writes the file, "Choose another file..." opens
the save dialog again, and Cancel (preselected) writes nothing. The texts are in
[user/gating.md](user/gating.md#when-saving-asks-before-it-replaces-a-file).
Saving the [risers](#risers), the parts of the [gating system](#gating-system) or the [chills](#chills) asks in the same way about changes of another program; a JSON file has no
comments.

The form "Inputs of the solidification simulation" asks in the same cases, also when you press "Save"
and no save dialog opens, and with the same three buttons:

- "\<name> has comments. Saving writes only the inputs, so the comments and the layout of the file will
  be lost." This concerns, for example, an input file that you wrote by hand. To keep its comments, choose another
  file, or change the values in a text editor instead.
- "Another program changed \<name> after it was opened or saved here. Saving replaces those changes with
  the inputs in the form." The form notices this only for the file that it shows.
- "\<name> cannot be read, so changes by another program or comments in it may be lost. The reason, in
  English: \<reason>"

If the form added `.toml` to the name and that file exists, this dialog asks about it too, even
when nothing else would be lost. It then has the same three buttons, not Yes and No.

After Cancel, the form shows "Unsaved changes" if another program changed the file, even if you changed
nothing in the form. To take over the changes of the other program, close the form, answer Discard and
open the file again.

When a save of the gating inputs or of the simulation inputs fails, or when the app asks one of the
questions above about the file that is shown, the panel or the form also looks at that file. If it is
gone, for example because its folder was renamed, or if it has another content or cannot be read, the
inputs count as unsaved, even if you changed nothing: "Unsaved changes" appears, and the app asks before
the inputs are dropped. This ends when a save works, to the same or to another file, or when a later
save fails but the file has the inputs again.

The form of the simulation inputs does the same when an estimate or a run finds that the file is gone or
cannot be read. While its inputs count as unsaved for one of these reasons, it looks at the file again when you
come back to the app from another program, when you go to another window of the app, and before it asks
about unsaved changes. If the file has the inputs again, they no longer count as unsaved, and an estimate
can start. Other comments or another layout do not matter then, except after a save that failed or that you
canceled. If the file has other inputs, the form keeps its own until you save or discard them.

## Closing while the app works

Opening, creating, saving and exporting, importing a model, the analysis, Find hot spots, Check
convergence (h/2), Feeding routes and the gating calculation run in the background, one at a time.
While one runs, the progress bar is shown and the actions that would conflict (New project, Open
project, Open recent, Open model, Foundry profile, Analyze, Find hot spots, Calculate gating
system, Export gating calculation, Export parts list, Open solidification results, Computation settings, Save, Save
as, Export report, Export report with gating calculation, Export STEP, Quit, the mold-top choices of the Orientation menu, Material > Alloy, the Parting plane
panel, the analyses list and the "Check convergence (h/2)" and "Feeding routes" buttons of the
Feeding zones panel) are disabled, and files dropped on the window are refused.

The [solidification simulation](#solidification-simulation) counts as such a job, for its estimate and its
run. It shows its progress in its own window, and the status bar of the main window says "The
solidification simulation is calculating in its own window." Reading a results file of a simulation counts
as a job, too; the status bar then says "Reading a results file of a solidification simulation..."

### Canceling a job

The analysis (with and without a project), Find hot spots and Check convergence (h/2) can be
canceled while they run; the other jobs cannot. (A solidification simulation is canceled in its own
window.) The button **Cancel** next to the progress bar and the menu entry **Analysis > Cancel the
running operation** do this. Both are there only while such a job runs. With the keyboard, open the Analysis menu and choose the entry, or move to the button with
the Tab key and press the space bar.

The status bar then says "Canceling..." and, a moment later, which job was canceled, for example
"The analysis was canceled." The results shown before stay as they are, and a canceled analysis has not
changed the project file. (Unsaved changes of the project are saved before an analysis starts; that
save is not undone.)

Once the app stores the result of an analysis in the project, a cancel comes too late. The analysis
then ends as usual, and the status bar says "Too late to cancel: the result is being saved or is
ready."

### Closing the window during a job

If you close the window with its close button during a job, the app does not close; the status
bar says "Please wait until the current operation has finished, then close." This holds for
every job, a save included: close the window again after it has finished. During a solidification
simulation it says "A solidification simulation is running. Stop or cancel it in its window, then close."
During an estimate, which can only be canceled, it says "An estimate of the solidification simulation is
running. Cancel it in its window, then close."
For the list of simulations it says "The list of solidification simulations is running. Stop or cancel it in its
window, then close.", or "The simulations of the list are being estimated. Cancel that in the window of the
list, then close."
The window of the simulation does not close during its job either.

Without a job, closing the window (or Quit) with unsaved changes in the project asks "Unsaved
changes": Save writes the project and closes the window once the save has succeeded (if it fails or
is cancelled, the window stays open), Discard closes without saving, Cancel keeps the window open.
When the project file may lack earlier analyses that the window lists (see [Analysis](#analysis)),
the same dialog comes without unsaved changes too and asks "The project file \<name> may no longer
hold all earlier analyses listed in this window. Save the project to keep them?": Save keeps them,
Discard drops the ones that the file lacks. If the file holds another casting model or cannot be
read as a project, the dialog says so and offers **Save as...** instead of Save. Unsaved inputs of
the Gating inputs panel, which are saved to a file of their own, are asked about in the same way,
after the project if both have unsaved changes. If one of these inputs is missing or wrong, only
Discard and Cancel are offered. The same holds for the list in the Risers panel,
the parts in the Gating system panel and the chills in the Chills panel.
The last questions are about the sheet of a
[solidification simulation](#solidification-simulation) whose results file was not written, or was
changed, moved or deleted since, and about unsaved inputs in the [form of the simulation](#the-form-of-the-input-file).
