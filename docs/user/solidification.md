# Solidification simulation

This page explains how to simulate the freezing of a casting for the first time, from an STL file to
the result, with the command `mrf solidify` in a terminal. The app does the same steps with the same
input file: see [In the app](#in-the-app). [cli.md](../cli.md#mrf-solidify) describes every option and shows a complete example.
[A worked example](solidification-example.md) is one complete case to repeat, with every file.

Read this first:

- **The results have not been compared with measured castings.** Use them to compare variants of one
  casting, not as measured times.
- **It is not a prediction of shrinkage or porosity.** The simulation says when and where the metal
  becomes solid. Filling, shrinkage, feeding flow and radiation are not modeled.
- **The program has no default for any physical value.** Temperatures, the sand thickness and all
  material data are yours to give. What is missing is named before anything is calculated.
- **Nothing is stored in the project.** Keep the input file with the results file.

Terms follow the [glossary](../GLOSSARY.md).

## What you need

1. A closed model of the casting, as STL or STEP. Risers, gating system, chills, sleeves and cores are
   separate files in the same coordinates.
2. A [foundry profile](../foundry-profile.md) with the thermal data of the alloy, of the sand and of
   every chill, sleeve or core, and with the heat transfer coefficient between the metal and each of
   them. [Material files](../foundry-profile.md#material-files) lists what to write, with an example.
3. The temperature of the metal when the mold is full, and the temperature of the mold.

## Step 1: make the project

Type the commands of this page in a terminal. In the Windows installation, first
[make PowerShell find `mrf`](getting-started.md#call-mrf-in-powershell-on-windows).

```text
mrf import casting.stl -o casting.mrcast --unit mm
mrf set-alloy casting.mrcast --alloy ALLOY_ID --profile PROFILE_DIR
mrf set-mold casting.mrcast --top +z
```

**In the installed program** add `--public-materials DIR` wherever this page uses `--profile`, for
`mrf set-alloy` and for `mrf solidify`: the installation contains no materials of its own. When your
profile has every material of the run, an empty folder is enough.

The mold top is needed only when a riser, the gating system or the casting has an open top.

## Step 2: write the input file

There are two ways to the same file: fill in the form of the app, or write the file by hand.

**With the form**, open the project in the app, choose **Analysis > Solidification simulation** and press
**New file...** next to "Input file:". The fields have the units of the foundry, such as °C and mm; the app
writes the file in SI units. No physical value is filled in for you, and what is missing or wrong is named
below its field. **Save** asks where to put the file, and `mrf solidify` can read it too. The notes below
on the values hold for the form as well. It has a field for each of them, with its unit beside it, so skip
the table of units and what is said about blocks.

**By hand**, copy this into `solidify.toml` and replace every `...`. The file cannot be read before that, so no
value is used by accident.

```toml
end_time_s = ...            # stop at this simulated time at the latest
sand_material = "..."       # id of the sand in the profile
pour_temperature_k = { value = ..., source_keys = ["..."] }
mold_temperature_k = { value = ..., source_keys = ["..."] }
sand_thickness_m = ...      # sand around the metal, on every side; more than the thickest chill

[[bodies]]                  # one block for each riser, chill, ...; none for the casting
name = "riser 1"
role = "riser"              # or "gating", "chill", "sleeve", "core"
file = "riser.stl"          # relative to the folder of this file
unit = "mm"                 # unit of an STL file; a STEP file has its own
open_top = false            # true when its top is open to the air
```

**Every value is in SI units, also when your drawing is not:**

| You have | Write |
| --- | --- |
| a temperature in °C | the value plus 273.15, in kelvin |
| a length in mm | the value divided by 1000, in meters |
| a time in minutes | the value times 60, in seconds |

- A chill, a sleeve and a core also need `material = "..."`, the id in the profile. Risers and the
  gating system have the alloy of the casting.
- With `open_top = true` the program also needs the condition of the open surface in a block
  `[outer.open_metal]`, and the height of the mold above it; see [All keys](#all-keys).
- **When the mold ends level with the open top**, or only a little above it, also give the condition of
  the upper side of the mold: `[outer.sides.z_max]` when up is +z. Without it that side gives off no
  heat. The calculated times are then too long, so the riser looks better than it is. Write
  `mold_above_open_top_m` above the first `[[bodies]]`, 0 when they are level or else the height in
  meters, and these blocks at the end of the file:

  ```toml
  [outer.open_metal]            # the open top of the riser
  kind = "convection"
  heat_transfer_coefficient_w_per_m2_k = ...
  environment_temperature_k = ...
  source = "..."

  [outer.sides.z_max]           # the upper side of the mold
  kind = "convection"
  heat_transfer_coefficient_w_per_m2_k = ...
  environment_temperature_k = ...
  source = "..."
  ```

- `end_time_s` only has to be long enough: the run stops as soon as all metal is solid. Do not make it
  a hundred times too long, because the estimated duration grows with it.
- Leave out `source_keys` when you have no source. The run then warns that the value has none.

## Step 3: look at the estimate

```text
mrf solidify casting.mrcast --inputs solidify.toml --profile PROFILE_DIR --estimate-only
```

It prints your inputs again, with °C and mm beside the SI values, the size of every body, the voxel size,
and how much memory and time the run needs at most. A temperature that comes from the profile is shown
only after the run. Check the temperatures, the sand and the sizes first: a body of the wrong size has the
wrong `unit`. Read the warnings, too.

The line `casting volume on the voxel grid:` compares the voxels of the casting with your drawing. A voxel
is metal as a whole or not at all, so on the grid a wall can be up to a voxel too thick or too thin. The
run corrects the amount of metal for this: a voxel at the surface holds as much metal as the drawing has
there. If that changes the volume, the end of the line gives the one that the run counts. For a casting
alone it is that of the model, unless a warning says otherwise. Where a riser joins the casting inside a voxel, all metal of that voxel
counts for one of the two, so their volumes can be several percent off while the sum is right. The shape still consists
of whole voxels, so if the difference on the grid is large, give a smaller `spacing_m`. A small difference
is no proof that every wall is right, because one that is too thick and one that is too thin cancel each
other. With `metal_contents = false` in the input file every metal voxel counts as full, and more metal
than drawn takes longer to freeze. If the line says that the volume of the model is not available, a
warning says why.

The lines `material ...:` and `contact ...:` show the values of the profile that the run calculates with:
density, latent heat, the temperatures at which the metal freezes, specific heat, thermal conductivity
and heat transfer coefficients. **Compare them with your data sheets.** A number in another unit, such
as a latent heat in kJ/kg instead of J/kg, changes the time as much as a wrong temperature, and often no
warning names it. Correct it in the profile. Of a table only the lowest and highest value and the range of
temperatures are shown, so check its points in the profile.

The estimate itself can take a minute or two and a lot of memory, because it tries a few steps on the
whole grid. For the largest grid that the program allows, about 100 million voxels, we measured 4.3 GB;
the run needs about 7.5 GB there. A very short run can need as much for its estimate. In a terminal
window the command says how much memory these steps can take before it starts them. On a computer with
less memory add a limit in MB, for example `--max-memory-mb 4000`. If the run needs more, the command
stops with a message. It stops as early as it can, so the message can name a part of the memory only:
`at least`. The limit is not exact: while the grid of a casting with thin walls is made, the memory can
reach nearly twice the limit, and the program itself needs up to about 0.4 GB on top, most of it when
the model is a STEP file. The line `estimate memory` leaves out the program itself, too.

**Many triangles need much more than that**, in the casting or in the file of a riser or another body.
Neither the limit nor the line `estimate memory` counts the memory for reading and checking the surfaces,
and a run that the limit refuses can already have used it. We measured the whole command with
`--estimate-only` on invented castings from STL files. A plate with about 12,000 triangles took 0.19 GB,
and the same plate with about 194,000 took 0.46 GB; the line said 27.8 MB both times. A larger plate with
about 1.3 million triangles took 2.2 GB, and the line said 102.3 MB. Your model can need more.

If the memory is not enough, export the STL file with fewer triangles. For the casting, import that file
again with `mrf import`; the project keeps the old model until then. A larger voxel size helps less: with
voxels of 10 mm instead of 5 mm the plate with 1.3 million triangles still took 1.5 GB.

If the run is too long, give an `end_time_s` that is nearer to the time you expect, or a larger voxel
size with `spacing_m`, in meters.

## Step 4: run it

```text
mrf solidify casting.mrcast --inputs solidify.toml --profile PROFILE_DIR -o casting.h5
```

The program asks whether to start and then shows the progress. Ctrl-C stops the run after the
current time step and keeps the result up to that time. To print only the summary, use `--no-file`
instead of `-o casting.h5`. An existing results file is not replaced: give another name, or add `--force`.

## Read the result

- `result:` says first whether the run is complete. After `INCOMPLETE` the times below it are not those
  of the whole casting. Look for the warning `the grid may be too coarse ...` before you give a later
  `end_time_s`: too large voxels make the metal freeze too late, and then a later end only costs time.
  The warning names a freezing time: only a casting that takes longer than that can do with your
  voxels.
- `all metal solid after:` is the time from the full mold until the last metal is solid.
- `casting:` and a line `body ...:` for each riser and the gating system have the time of that body. A
  riser that is solid before the casting can no longer feed it, and a line `note on body ...:` says so. It
  is no error by itself: with several risers, one may rightly be solid before a part that another one feeds.
  Times that are nearly equal can change places with the voxel size. A riser that is solid after the casting
  may still not [reach all of it](#metal-that-no-riser-reaches). **Give each riser a model file of its
  own:** two risers in one file have one time, that of the last one of them. The same holds for two castings in one
  model: a riser can then be called solid before the casting although its own casting was solid first. A
  warning before the run and the note say so.
- `last place to freeze:` gives a point in the coordinates of the model. In the casting it is a place
  that the riser may not feed; in a riser it is where you want it.
- A chill changes the time of the casting only if it cools the place that freezes last. To see what it
  does elsewhere, run once with and once without it, with a results file, and compare the fields
  there. A thermocouple in the metal above the chill shows the difference as a curve.
- `volume` is the metal that the run counts. It is near the volume of the model also when the voxels are
  too coarse, except beside a riser and with `metal_contents = false`. Look at the line
  `casting volume on the voxel grid:` to see how well the voxels fit.
- **Round and inclined walls** are shown on the grid as stairs, which have a larger area than the wall. The
  program makes up for it, so with fine voxels their times are about as exact as those of straight walls.
  With coarse voxels the times are normally too long: with 4 to 10 voxels across the part, 2 to 13 %
  in examples with made-up materials. The program warns when the area is still wrong by more than 10 %. Give
  smaller voxels then.
- When bodies of an STL file touch on a round face, a riser neck in its hole for example, that warning can
  come although the area is right: the thin slits between the facets of the two bodies count as surface, so
  the factor in the warning is too small. Smaller voxels do not help. Join the bodies in CAD, or use a STEP
  file, where slits as thin as the error of the facets are left out.
- **Read every warning.** The most important one says that the grid is coarse for the heat that the
  sand takes up. The times can then be wrong by a large factor. Repeat the run with the voxel size
  that it names, or as near to it as time and memory allow. Set `end_time_s` a little above the time of the
  first run, so that the estimate of the finer run is realistic.
- Without `spacing_m` the program takes voxels fine enough for 4 across the thinnest wall that it finds, and finer ones
  where the casting with its mold then still has at most about 500,000 of them. The line `voxel size:` says which
  of the two it was. Four voxels across the wall can give a time that is 5 to 25 % too long, and the mean freezing
  time is then more wrong than the last one. Thin castings gain nothing from the 500,000: there the 4 voxels need more.
  The finer voxels can show a thin wall that was not found at first; a warning then says how many voxels it has.
- Run the final variant with two voxel sizes. If the times differ much, both are still inexact.

### Metal that no riser reaches

The times say which body was solid last. They do not say whether the riser could reach the metal: a thin
section between them can be solid long before. Add `--pockets` to the command to list the pockets of metal
that were cut off from **every** riser while they were not solid. The run then takes longer; the estimate
counts it. The window of the app does not show them yet.

All values below are fictitious, so only compare the lines with each other. Both examples have voxels of
2.5 mm (`spacing_m = 0.0025`). First a cube of 60 mm with a riser of 40 x 40 x 50 mm on it, which is too small:

```text
casting: solid after 11.64 s, volume 216 cm3
body riser: riser, solid after 8.937 s, volume 80 cm3
pockets: 1 cut off from every riser while not solid; places to look at, not a verdict
pocket 1: at 8.938 s, near x 28.75, y 28.75, z 36.25 mm, 14.25 cm3 not solid (6.6 % of the casting), the riser it was connected to was solid first
```

The times say the same here: the riser is solid before the casting. Now two blocks of 40 mm, joined by a
bar of 20 x 20 x 40 mm, with one riser of 40 x 40 x 60 mm on the first block:

```text
casting: solid after 7.41 s, volume 144 cm3
body riser: riser, solid after 7.511 s, volume 96 cm3
last place to freeze: x 21.25, y 18.75, z 46.25 mm, in the riser
pockets: 1 cut off from every riser while not solid; places to look at, not a verdict
pocket 1: at 2.667 s, near x 98.75, y 18.75, z 18.75 mm, 22.88 cm3 not solid (15.9 % of the casting), the metal between it and the riser was solid
```

The times look fine: the riser is solid last. But the bar was solid after 2.7 s, and the second block had to
freeze without the riser. A larger riser on the first block does not help it. A riser of its own, a thicker
bar or a chill on the second block can.

How to read a pocket:

- **It is a place to look at, not a defect.** How much metal it lacks depends on the shrinkage of the
  alloy, which the simulation does not use.
- The volume is that of the metal in the voxels that were not **fully** solid at that time, also where they were nearly
  solid. It is not the size of a cavity. Metal of the gating system is not counted.
- The times are those of the simulation, so all its warnings hold for the pockets too. **Repeat the run with
  a smaller voxel**: the pocket of the cube above has 19.5 cm3 with voxels of 5 mm, 14.25 cm3 with 2.5 mm and
  12.48 cm3 with 1.25 mm. Pockets of fewer than 27 voxels are only counted. A larger one that is only one or
  two voxels thick is listed, but the grid does not resolve it either.
- **An empty list does not mean that the casting is fed.** The simulation does not know how much metal a riser
  holds, so a riser can run empty while it is still connected. Example: a plate of 150 x 150 x 20 mm with an
  insulated open riser of 50 x 50 mm that is only 10 mm high. The riser is solid last and no pocket is
  listed. But it holds 25 cm3, and with a shrinkage of 5.5 % (a fictitious value) the plate and the riser
  need 26 cm3. The same can happen when a part of the casting is as high as the riser or higher. Check the
  volume of the riser as well, for example with [`mrf size-riser`](../cli.md#mrf-size-riser).
- A riser counts until its last voxel is fully solid, even when it has hardly any liquid left. The feeding
  distance and porosity along the middle of a wall are not covered.
- When the casting was not solid at the end of the run, a last line says that later pockets are not known.
- `it or a part of it was connected with a riser again` means that metal melted again. The part can be small,
  so look at the pocket all the same.
- In [half of a symmetric casting](#half-of-a-symmetric-casting) the volumes are those of the simulated half.
  The shares are also those of the whole casting.
- Do not add up the volumes. Metal that melted again can be in the list twice.
- Without a riser in the input file the command says so and lists nothing: then all metal is without one from
  the start.

## In the app

**Analysis > Solidification simulation** opens a window for the run. Temperatures and materials stay in
the input file of [step 2](#step-2-write-the-input-file), which has a form of its own. Make the project
([step 1](#step-1-make-the-project)) first, then:

1. Open the project. Set the alloy with **Material > Alloy** and, for an open top, the mold top with
   **Orientation > Mold top**, if the project does not have them yet. Save the project.
2. Choose the input file with **Choose input file...**, or make one with **New file...**. **Edit file...**
   opens the chosen file in the form. A file that you save in the form becomes the input file of the window,
   unless you have opened another project since then.
   The estimate and the run read the saved file. While the form has unsaved changes of the chosen file,
   neither can start: save the changes, or close the form and discard them. After a save that fails, or
   after Cancel in the question before a file is replaced, the form shows "Unsaved changes" even if you changed
   nothing, if the file that it shows is gone, was changed by another program or cannot be read. It also shows
   this when the app finds that the file is gone or cannot be read at **Edit file...**, **Estimate** or
   **Start simulation**, or when the estimate or the run has ended. If the file is
   gone, save the inputs again, if needed to another file. To take over the changes of another program, close
   the form, answer Discard and open the file again. When you
   save a file that you wrote by hand, the app asks before its comments are lost.
   The foundry profile is the one of the app; you can choose another one for this window.
   Risers can be [taken from the list](#taking-the-risers-of-the-list) in the panel "Risers", the sprue, the
   runner and the ingates [from the panel "Gating system"](#taking-the-gating-system), chills
   [from the panel "Chills"](#taking-the-chills), and thermocouples can be placed with the mouse, see [below](#placing-a-thermocouple-in-the-3d-view).
3. Press **Estimate**. The window lists every missing input at once, or shows the estimate, the warnings,
   your inputs with °C and mm, the size of every body, the voxel size, and the values of the materials. Check them as in
   [step 3](#step-3-look-at-the-estimate). The line "Casting volume in voxels" is the line
   `casting volume on the voxel grid:` of that step. Without `spacing_m`, the line "Voxel size" says whether
   the size comes from the thinnest wall, the cell budget or the cell limit. With an open top, check the line
   "Direction that is up" too: it says whether the direction comes from the input file or is the mold top of the project.
   The window writes a unit as "W/(m²·K)", which is `W/(m2*K)` in the material files and in the output of the command.
4. Press **Start simulation** and choose the results file. The model is prepared again before the simulation
   begins. This time is not in the duration of the estimate and comes on top of it; the line below the duration
   says about how long it takes. For a model with many triangles it can be most of the wait: in one measurement
   (5 mm voxels, 4 threads) it took about 8 to 10 s with 194,000 triangles and about 70 s with 1.3 million.
   The estimate and the run use the number of threads of **Analysis > Computation settings**, by default all
   available ones ([Threads](computer-resources.md#threads)); `mrf solidify` uses one unless you give
   `--threads`. The result is the same with any number. If you change the number after the estimate, press
   **Estimate** again, because the duration was measured with the old one.
5. **Stop and keep the result so far** ends the run after the current time step and writes the file, like
   Ctrl-C in the terminal. **Cancel without a result** writes nothing.
6. At the end the window shows the summary and all warnings; [Read the result](#read-the-result) explains
   them. A riser that was solid before the casting has a line of its own there, which says that it feeds
   nothing from then on; it is the line `note on body ...:` of the command. **View results** plays the
   temperature and the solid fraction of the metal in 3D, and shows [when each place froze](#when-each-place-froze).
   The player shows the end of the run only, unless the input file asks for more times with `output_times_s`.
   The line "Metal voxels in this frame" below the time gives the lowest and the highest value of the metal
   at the time shown. It also works on a computer that cannot show the 3D view.
   The 3D view has keys that move the camera, see
   [The solidification results window](keyboard-shortcuts.md#the-solidification-results-window).
7. **Save sheet...** writes the inputs and the result of the run to one page, as HTML or as a draft PDF, in
   English. **Do this before you go on:** the sheet cannot be made later, because the results file does not
   hold all that the page shows. A new estimate or run, another input file, profile or project, and the end
   of the app drop it; **File > Save as** keeps it. You can also save it after a run that you ended early, and
   after one whose results file could not be written. When the results file
   could not be written, or was changed, moved or deleted after the run, the app asks before it drops a sheet
   that you have not saved. If the project or the input file was changed after the run, the sheet is still that
   of the run.

**To look inside the casting**, choose X, Y or Z beside "Section" below the player. The part of the
casting in front of the section is then hidden, and you see the metal inside, which the
outside does not show. It works for every quantity, also while the frames are played.

![The solidification results window with a section across Y through an invented disc with a riser, and its outline; the materials are invented too](../images/solidification-section.png)

- Move the section with the slider beside it. The position is in mm in the coordinates of the model. It is
  that of the centers of the voxels on the section, because the section goes through whole voxels: the color
  of each is its stored value, and nothing is interpolated.
- Turn the casting as usual. The part on your side of the section is always the hidden one, so from the other
  side you see the other half.
- "Outline" also draws the outline of the whole casting, so that you see where the section is.
- A color means the same with and without a section: the color range stays that of the whole metal in all
  frames. Compare the colors on the section itself with the color bar: only there are they exact, because
  the outside behind it is shaded and looks darker on some sides. A voxel without a value is left out,
  except in the picture of the solidification time, where it is red.
  The lowest and the highest value stay those of the whole metal as well, and the line says so:
  "Whole metal in this frame, not only the section". The hottest place can therefore be outside the section
  that you see.
- "Off" shows the whole casting again. Another quantity keeps the section; another file starts without one.

To see a results file again later, or one that `mrf solidify` wrote, choose **Analysis > Open
solidification results**. It needs no project, and each file gets a window of its own. It is not available
while the app works. To see the times of two runs side by side, use
[Compare two runs](#compare-two-runs).

**To take the 3D view into a report or a presentation**, press "Save" at the top right of the window.

![A saved picture of an invented block with a riser: a section across Y, the two last places to freeze, and below it what the picture shows](../images/solidification-saved-picture.png)

- "Save picture..." writes the 3D view as a PNG file, as you see it: with the section, the markers and the
  color bar, in the size that it has in the window. For a larger picture make the window larger first.
- "Save animation..." writes the frames one after the other into an animated GIF file. The dialog asks for
  every n-th frame, where 1 takes all, and for the speed. It says how many frames the file gets, which times they show and
  how long it plays. A presentation or a browser plays the file again and again.
- Below each picture are the quantity with its unit, the time of the frame, and "Simulation of the heat
  flow, not compared with measured castings." Leave this line in when you pass the picture on. The text has
  the language of the window.

![The dialog for an animation with the number of frames, the times and the length](../images/solidification-save-animation.png)

**The time in an animation does not run evenly** when the output times of the run are not equally far
apart. Every frame is shown equally long, whatever time lies between two of them. The dialog says so then: "The
frames are not equal steps of time, so the animation does not run evenly through the time of the
simulation. Each frame shows its own time." For equal steps, give equally spaced times in
`output_times_s`. The last frame is the end of the run, which rarely fits them.

**For exact colors use the PNG.** A GIF file has at most 256 colors. All frames share one table of them, so
a color means the same value in every frame, but on a section it can be up to half a percent of the color range off. The shaded
outside shows steps and can be further off. A PNG keeps every color.

While the frames are made, a small window shows the progress and has a button to cancel. You can go on
using the results window: what you change there does not get into the animation, and the view stays as you
left it. The file is written at the end, so after a cancel or an error there is no new file, and an old one
is as it was. Closing the results window cancels the animation. Frames are kept compressed in memory until
then: 100 frames of 878 x 389 pixels of an invented cylinder with 82 512 metal voxels took about 1 MB and
5 s on a computer without a graphics card. With 1.3 million metal voxels a frame took 0.4 s there.

"Save animation..." is off for the solidification time, which is one picture for the whole run, and for a
file with one frame. Both entries are off on a computer that cannot show the 3D view. The entry says why
when you point at it.

**Compare only runs of the same solver version.** The solver is the part of the program that calculates the
temperatures. A newer one can give other times for the same inputs. If the window says "An older version of
the solver calculated this run. Its times and temperatures can differ from those of today. Run the simulation
again.", do that before you compare the file with a newer one. The note can also appear for a run whose
times would not change; [the page about the app](../desktop-app.md#solidification-simulation) says when.
Versions 5 and 6 differ so little that their runs can be compared with each other; the note appears for both.

**The curves of thermocouples** are in the same window. A thermocouple is a point of the input file whose
temperature is recorded in every step ([All keys](#all-keys)). The tab "Temperature curves" plots the
temperature in °C over the time in s, and the tab "Curve values" lists every recorded value.

- Each curve has a number, which is on the curve, in the list beside the plot and in the table. Color
  and dashes differ as well.
- The vertical line in the plot and the pointer in the table mark the time that the player shows. The list
  gives the values of the last step up to that time and names the time of that step. Nothing is calculated
  between two steps.
- **"voxel" beside a value** means that another material or an open surface is too near to interpolate. The
  curve is then that of the voxel, not of the point. In the sand beside the metal it can be hundreds of kelvin
  too low, so do not compare it with a measurement. The warnings below name these thermocouples.
- Without `[[thermocouples]]` in the input file the tabs say that the file has none.

**A measured cooling curve beside the simulated one.** When you have a CSV file with a curve that a
thermocouple in a casting recorded, you can see it in the same plot:

1. On the tab "Temperature curves" press "Load measured curve..." and choose the file. Its first row must
   hold the names of the columns. The file must be UTF-8 text with a semicolon or a comma as the separator,
   the time in s or ms and the temperature in °C or K.
2. The dialog shows the first lines of the file as they are. Check the separator, the decimal mark, and both
   columns with their units. Some fields are filled in from these lines and from the names. That is only a
   proposal: change what is wrong. A field stays empty where the lines do not say it.
3. Choose the "Thermocouple of the simulation" that was at the same place in the casting. Only an equal name is
   proposed. Do not choose one that is marked "voxel": its curve is not that of the point.
4. Press "Read". When the file does not fit the choices, the dialog says why and in which line, and stays open.
5. Type the offset beside the plot. The clock of a measurement and the time of a simulation rarely start
   together. The offset is added to every measured time, so a positive one moves the measured curve to the
   right. It starts at 0, and the program never aligns or fits the curves itself.

![Invented temperature curves; the measured one is black with squares](../images/solidification-measured-curve.png)

The measured curve is a thin line with squares and the letter M. The squares are on recorded points; a long file
has many more points than squares. The tab "Measured curve" lists every measured time with both
temperatures and the difference, measured minus simulated, in K. The simulated temperature is interpolated
linearly between the two recorded steps around the measured time. Before the start and after the end of the
simulation there is none, and the table says so instead of a difference.

![The table with both temperatures and the difference at each measured time](../images/solidification-measured-values.png)

The program does not judge the difference. It also depends on the offset and on how exactly the place of the
thermocouple in the casting is known. The measured curve belongs to the open results file and is not stored, neither
there nor in the project. Another results file drops it, and the window says so.

**In the installed program** the window also asks for the folder of the public materials that a foundry
profile builds on, because the installation does not contain them. Press **Choose public materials...** and
take the folder that you give to the commands with `--public-materials`; an empty one is enough when your
profile has every material of the run. **Material > Alloy** has no alloys to offer there, so set the alloy with
`mrf set-alloy` as in [step 1](#step-1-make-the-project). [The desktop app](../desktop-app.md#solidification-simulation) describes the window.

### Taking the risers of the list

The risers that you entered in the panel "Risers" ([List of risers](risers.md)) can become bodies of the
simulation, without exporting models and typing file names:

1. Complete the list in the panel. It need not be saved.
2. Open the input file in the form with **Edit file...**, or make one with **New file...**.
3. In the section "Bodies besides the casting", press "Take the risers of the list". Nothing happens without
   this click.
4. Save the form, then press **Estimate**.

![The section with the bodies in the form, after the risers were taken](../images/simulation-risers.png)

*An invented block with two risers. The picture was made without a screen.*

**What you get.** Each riser becomes a body of the kind "riser" with its id as the name. Its model is a STEP
file in the folder of the input file; for `solidify.toml` and the riser `riser_1` it is
`solidify-riser_1.step`. "The top is open" is set for a riser of the kind "open". Such a riser needs the
condition of "Open metal surface": the app does not fill it in, and the form says when it is missing.

**What is refused.** Nothing changes, and the message names the riser, when a riser does not touch the
casting, when two risers overlap, or when the list is empty or not complete. If the casting is a STEP model
of one closed solid, a riser that meets it only along a line or at a point is refused too. For any other
casting, such as an STL file, the app has only triangles. It refuses a riser that clearly does not reach
them, and the form says below the button what it did not check. Look at the place yourself then.

**Before something is replaced.** The app asks before it replaces a file with another content. If you cancel,
or if a file cannot be written, the files and the bodies stay as they were. If the inputs have no file yet, the
app asks you to save them first.

**When you press the button again,** the bodies that came from the list are replaced, and bodies that you
entered yourself stay. After the input file was opened again, or after you changed such a body, the app
cannot be certain. It then names the bodies and asks whether to replace or keep them. The model file of a
riser that is no longer in the list stays in the folder; delete it yourself if you do not need it.

**When the list changes later,** the form and the window of the simulation say that the bodies are not
those of the present list. An estimate made before the change is dropped, and the window says that a result is
for the risers as they were. The app knows this only until it is closed, because the input file does not hold
the list. After a new start, the form says that it does not know the list; press the button again then.

**The models are replaced at once, the input file only when you save it.** If you replace the files and then
discard the new bodies in the form, the saved input file already uses the new models. The same holds for an
input file that you saved under another name: both use the same models until you press the button again. The
app says for such a file that its bodies are not those of the present list.

**A sleeve is not taken.** If a riser of the list has a sleeve, the form says so. Add the sleeve as a body with
a model and a material of its own; without it the riser is simulated bare.

### Taking the gating system

The sprue, the runner and the ingates of the panel "Gating system" ([Parts of the gating
system](gating-parts.md)) can become bodies in the same way. Complete the parts, open the input file in the form,
and press "Take the gating system" beside the button for the risers. Nothing happens without this click.

![The section with the bodies in the form, after the gating system was taken](../images/simulation-gating.png)

*An invented gating system. The picture was made without a screen.*

**What you get.** Each part becomes a body of the kind "gating system" with a STEP file of its own in the folder
of the input file: for `solidify.toml` these are `solidify-sprue.step`, `solidify-runner.step`,
`solidify-ingate_1.step` and so on.

**The filter does not become a body.** The simulation has the runner full of metal where the filter stands. The
app says so before it takes the parts, and below the button. Whether this is right for the solidification is not
settled yet.

**The top of the sprue is taken as open** to the air, because the metal is poured in there. A run then needs the
condition of "Open metal surface" and the direction that is up. The app does not fill in the condition, and the
form says when it is missing. If the mold covers the sprue, clear "The top is open" of that body. When you take the
parts again, the app asks about this body, because you changed it: "Replace them" gives it the new model and leaves
the box clear. "Keep them" is refused while the body uses the file that the new sprue needs.

**What is refused.** Nothing changes, and the message names the parts, when a part cannot be built, when a part
has a missing or wrong value, or when a part has no contact. Contact means a volume or a part of a face in common; a
line, a point or a gap is none. If the casting is a STEP model of one closed solid, at least one part must touch
it. If there is a gap elsewhere, for example between the runner and the ingates, the parts are taken, and the form
names those that are not connected to the casting. For any other casting, such as an STL file, the parts are checked against each other only. An
ingate that touches no other part is then not refused, because it can still end in the casting; the form names it.
The same holds for a sprue when there is no runner, and for a runner that is the only part.
The form also names a sprue and a runner that no ingate joins to the casting. Look at these places yourself, and read the warnings of the
estimate: one of them names a gating system that has no contact with the casting on the voxels.

**Parts that meet share a volume,** and the metal there counts once. Each voxel belongs to one body: first the
casting, then the risers, then the parts of the gating system in the order of the form. So the volume of an ingate
in the result is less than that of its model. In an invented example with voxels of 2 mm, the volume of the
whole gating system was 0.2 % smaller than that of the joined solids.

Everything else is as for the risers: the question before a file is replaced, which bodies a second click
replaces, and what the app says when the parts have changed. Only a change of the filter does not count, because
it changes no body.

### Taking the chills

The chills of the panel "Chills" ([Chills](chills.md)) can become bodies in the same way. Complete the chills, open
the input file in the form, and press "Take the chills" beside the other two buttons. Nothing happens without this
click.

![The section with the bodies in the form, after the chills were taken](../images/simulation-chills.png)

*Invented chills with an invented material. The picture was made without a screen.*

**What you get.** Each chill becomes a body of the kind "chill" with its name and its material ID. Its model is a
STEP file in the folder of the input file: for `solidify.toml` and the chill `chill_1` it is
`solidify-chill_1.step`. For another name, `chill_` stands before it, and a character that is no letter or digit
becomes `_`: the chill `top plate` gets `solidify-chill_top_plate.step`.

**The heat transfer coefficient between the chill and the metal is not filled in.** It comes from the foundry
profile, as does the material. When one of them is missing, the estimate names it, and the run does not start.

**What is refused.** Nothing changes, and the message names the chill, when a chill does not touch the casting, when
two chills overlap, when a chill has no material or another missing or wrong value, or when there is no chill. Two
chills may touch each other.

**What is not refused.** Look at these places yourself, and read the warnings of the estimate:

- A chill that reaches into the metal. The simulation counts the shared volume as metal, and it warns when that is
  more than a small part of the chill. The form says so below the button.
- A chill that does not lie on the casting with its whole contact face, such as a flat chill on a round casting, which
  touches along a line only. The form says that this is not checked.

The app asks before it replaces a file or a body that it is not certain about, and it says when the chills have changed
since, as for [the risers](#taking-the-risers-of-the-list). Risers, parts of the gating system and bodies that you
entered yourself stay.

### Placing a thermocouple in the 3D view

A thermocouple needs a name and a point. Type the coordinates into "X (mm)", "Y (mm)" and "Z (mm)", in the
coordinates of the casting, or click the place on the casting:

1. In the form of the input file, press "Add a thermocouple" and give it a name.
2. Press "Place in the 3D view" in its row. The main window comes to the front. If the form or the window of
   the simulation covers the casting, move it aside.
3. Click the place on the casting. The coordinates in the form show it, and a marker shows it with the name of
   the thermocouple, or with its number while it has no name. Another click moves the point. A click beside the
   casting changes nothing. You can still turn the view: drag with the mouse.
4. Press Esc in the 3D view, or the button again, to end the placing. The point and its marker stay. Esc brings the
   form back, with the cursor in the field for the depth.
5. Type how far the thermocouple is below the clicked place into "Depth below the surface (mm, optional)". The point
   moves straight into the metal, at a right angle to the clicked triangle of the surface, and the coordinates follow.
   An empty field counts as 0, on the surface. You can also type the depth before you click.

![The main window with two thermocouples on a cube, and the form with their depths](../images/thermocouple-placing.png)

The picture shows an invented cube with an edge of 40 mm.

- **A depth that leaves the metal again is refused.** The message names the thermocouple and says how thick the metal
  is there: "Thermocouple 1: this depth leaves the metal again. Straight below the clicked place the metal is 40 mm
  thick. Enter a smaller depth; until then the point is on the surface." The inputs cannot be saved until you correct
  it. Only the casting counts, not the other bodies of the input file. On a casting whose surface has holes the
  thickness can be wrong.
- **The file holds only the point**, not the depth. After you open a file, the depth is empty, and it counts from the
  next place that you click. It is also emptied when you type a coordinate, because the point then no longer belongs
  to the clicked place.
- **Markers** are drawn in front of the casting, also for a point deep in the metal, so turn the view to judge where
  the point is. The points of a file that you open have markers too. A point far away from the casting, for example
  after a typing error, has none. The markers go when you close the form or show another casting. Removing a
  thermocouple removes its marker, and ends the placing if it was the one being placed.
- **When the button is off**, a line below the heading "Thermocouples" gives the reason. The main window has to show
  the casting for which you opened the inputs, and the project file must still hold that casting. During a
  simulation, or while a model or a project opens, wait until that has finished.

Only one thing is placed at a time: placing an ingate ends the placing of a thermocouple, and the other way round.
A point on the surface, or close to it, often gets the temperature of a voxel instead of one between voxels; see
[In the app](#in-the-app).

### When each place froze

Choose "Solidification time" as the quantity in the results window. The 3D view then shows in one picture
when each voxel of the metal became fully solid, in seconds from the start of the run. The colors run from
the first metal that froze to the last.

![The results window with the solidification time of a run that ended before all metal was solid](../images/solidification-time.png)

The picture shows a run with fictitious materials that ended early, so its times say nothing about a real casting.

- It is one picture for the whole run. The time slider, the play button and the speed are off, and the
  window says why. When you choose another quantity, the frame that you saw before comes back. The marker in
  the temperature curves is at the end of the run while the picture is shown.
- **Red metal was not solid at the end of the run.** It has no time, and a line below the color range says
  what the red means. The line "Metal voxels" gives the lowest and the highest time of the other metal, and how many
  voxels were not solid. If nothing froze, the whole casting is red and there is no color bar. To see the
  missing times, run the simulation again with a larger `end_time_s`, or without stopping it.
- **Metal that melted again** has the time at which it became solid for the last time. If it was not solid
  again at the end, it is red.
- Without a section the 3D view shows the outside of the metal. Inside a thick part the times are usually the
  latest, and red metal can be there although the outside has none. Choose X, Y or Z beside "Section" to look
  there. The line below the player counts all metal without a time, also with a section.
- The times are those of the simulation, so all its warnings hold for them too.

### The last place in each body

The tab "Last to freeze" of the results window shows where the casting, each riser and each part of the gating
system froze last. **It is the voxel that froze last in the simulation, and not a prediction of porosity.**

![The results window with a section through the last place to freeze of a riser, and a numbered marker for each body; the casting and the materials are invented](../images/solidification-last-places.png)

1. Open the tab "Last to freeze". Each body has a row with its time and the position of the voxel in mm, in
   the coordinates of the model.
2. Click a row. The window shows the 3D view, cut open at that voxel. The section goes across the axis that is
   chosen beside "Section", or across X if none is chosen. With the keyboard, choose the row with the arrow
   keys and press Enter.
3. The dots in the 3D view are these voxels, with the numbers of the rows. They are drawn over the metal, so you
   see them without a section too. "Show the markers in the 3D view" on the tab turns them off.

The column "Note" says what you have to know about a row:

- **"Not solid at the end of the run"**: the body has no last place. Run the simulation again with a larger
  `end_time_s`, or without stopping it.
- **"2 places froze last at the same time..."**: a symmetric body can have several last places. One is marked, and
  the others have the same time. Voxels that touch each other count as one place.
- **"Not certain"**: several places have the time of this body, and the results file does not say which voxel
  belongs to which riser. This happens with equal risers. Each of them gets another one of the places if there
  are enough, but the numbers of the two can be the wrong way round. If each riser has several last places, both
  numbers can even be in one riser. Two equal risers that touch can share one place.

A file that an older version of mrFOUNDRY wrote can lack the times of the bodies. It has one row, "All metal", and
the tab says why. Run the simulation again to see the bodies.

## Several simulations one after the other

**Analysis > List of solidification simulations** runs several simulations of the open project while you are
away, for example one for each set of risers, and compares two of them afterwards. Each one has an input file
and a results file of its own. The project, the foundry profile and the number of threads are the same for all.

![The list with three invented simulations: the first is complete, the second runs, the third waits](../images/simulation-list.png)

*Three invented input files for one invented cube. The picture was made without a screen.*

1. Make one input file for each variant, for example with the form of the window [Solidification
   simulation](#in-the-app). Use the same `spacing_m` in all of them if you want to compare the times, see
   [Compare two runs](#compare-two-runs).
2. Press **Add input files...** and choose them; you can choose several at once. The results file gets the name
   of the input file with `.h5`. **Choose results file...** gives the selected row another one. Two rows cannot
   have the same results file. **Move up**, **Move down** and **Remove** change the list. Removing a row deletes
   no file.
3. Press **Estimate all**. A row with a missing input or an error says so at once. Select a row to see its
   estimate, its warnings and what is missing below the table.
4. Correct or remove the rows that cannot start. The list starts only when every row without a result has a
   valid estimate. Above **Estimate all** is the sum of the durations with the preparation of the models. It is
   an estimate, like the durations themselves.
5. Press **Start the list**. If results files exist already, the app names them and asks once, before the start.
   After that it asks nothing more.

**Keep the computer awake.** The app does not stop it from going to sleep, and a sleeping computer calculates
nothing. Change the power settings of the computer before you leave, if needed.

**The list is not stored.** It is gone when you close the app or open another project. The results files stay.

**When something goes wrong,** the row says why, and the next simulation starts. This also holds when an input
file or a model was changed after the estimate: that row is refused. If a results file could not be written, the
summary and the sheet of that run are still there; save the sheet with **Save sheet...**. A file that another
program has written since the start is not replaced: that row fails.

If the risers, the gating system or the chills of an input file are not those of the panels any more, the texts below the
table say so. The simulation uses what is in the file, so that the rows can be variants.

**There are three ways to stop:**

| Button | The simulation that is running | The simulations after it |
|---|---|---|
| **Stop the list after this simulation** | goes on to its end | do not start |
| **End this simulation now and keep its result** | ends after the current time step; its file is written | go on |
| **Cancel without a result** (asks first) | ends; no file is written | do not start |

Rows that have not started keep their estimate, so you can press **Start the list** again later. Rows with a
result are left alone. To run one of them again, remove it and add it again.

At the end every row says "Complete", "Ended early", "Canceled, no result" or "Not started", or that it failed
and why. Select one row for its summary and warnings, and for **View results** and **Save sheet...**. Select two
rows with a result (hold Ctrl for the second one) and press **Compare two simulations**: the window of [Compare
two runs](#compare-two-runs) opens, with the upper row as A. The app does not say which one is better.

While the list works, the window for a single simulation starts nothing, and the other way round.

## Compare two runs

**Analysis > Compare solidification results** shows two results files side by side, for example a casting with
and without a riser. It needs no project. Open the first file with **Open file A...** and the second with
**Open file B...**.

![Two invented runs side by side: B has no riser and a higher pouring temperature](../images/solidification-comparison.png)

The upper table has the time after which all metal and each body was solid, the metal that was not solid at the
end, the end of the run, the voxel size and the version of the solver. The last two columns give the time of B
minus that of A, in seconds and in percent of A: `+` means that B took longer. The app does not say which
run is better, because that depends on what you want: a casting that freezes sooner is good, a riser that does
is not.

The lower table lists the inputs that differ, with both values: materials, temperatures, sand, bodies, the
heat transfer between the metal and the mold, and the settings of the run. Inputs that are equal are not listed.
When none differs, the window says "No input that the files hold differs."

- **Read the lines above the tables first.** They say what can change the times besides your
  change: another casting, another voxel size, another version of the solver, or a run that ended before all
  metal was solid. To see what one change does, give both runs the same `spacing_m` and change only
  that. Without `spacing_m` the program can take other voxels for each variant.
- **"unknown" does not mean equal.** A results file does not hold everything. It has a hash of the surface of the
  casting, but not the shape of a riser, a chill or another body. The window takes such a body as the same only when
  both runs have the same voxels and the volumes and areas are equal. A shift that is so small
  that no voxel changes is not noticed. In all other cases it says "unknown", although the volume is equal:
  with another voxel size, for the risers that stay when you remove one of several, and for two risers that
  are just alike, because they could have changed places.
- The casting counts as another one when its surface has other triangles, also when the shape is the same.
  Export and import the model once and use that project for both runs.
- Bodies are matched by name. A riser that has another `name` in the second input file is
  listed twice, each time with "not in this run" for the other file. Use the same names in both input files.
- A file from an older version may lack the times of the single bodies, or which casting it is for. The
  time of all metal is in every file.
- Where the values come from is not compared: sources, notes and the layer of the profile.
- The tab "Warnings" has all warnings of both files. They count here too: when both runs have voxels that are
  too coarse, their difference can be wrong as well.

The window keeps the runs that it has read, also after you close it, until you close the app. If a file was
replaced since then, the window says so when you open the other one.

## Half of a symmetric casting

A model that is cut in half at a plane of symmetry needs about half of the time and memory **with the same
voxel size**. So give the voxel size of the whole model as `spacing_m`. Without it the program chooses one
from the thinnest wall or from its 500,000 voxels. A wall or riser that is cut along its middle then counts as
only half as thick, and half a model leaves room for finer voxels. The run can then take longer than that of the
whole model, and the two times cannot be compared.

To find the value, make an estimate of the whole model and look at the line `voxel size:`, which gives the
size along x, y and z. Take the largest number, raise its last digit by one unless it is a round number,
and divide it by 1000: for 5 mm write `spacing_m = 0.005`, for 3.333 mm write `spacing_m = 0.003334`. The
program makes the voxels a little smaller where a whole number of them does not fit. The line `voxel
size:` of both estimates should then be nearly the same. Without a model of the whole casting, take
the voxel size of the half and use the same `spacing_m` for every variant that you compare.

Also give the cut side **both** of these settings, no sand and the plane of symmetry, here for a model
that is cut at its largest x:

```toml
spacing_m = ...                                          # the voxel size of the whole model
sand_thickness_m = [[..., 0], [..., ...], [..., ...]]    # no sand on the cut side

[outer.sides.x_max]
kind = "symmetry_plane"
```

Without sand on the cut side but without the plane the program refuses the run. With the plane but
with sand on that side the cut face gives off heat, and the times are much too short; a warning says so.

## All keys

A file with every key. Lines that start with `#` are optional: remove the `#` from the ones that you
need, and replace every `...`.

```toml
end_time_s = ...                  # the run ends at this simulated time at the latest
sand_material = "..."             # id of the sand in the profile
sand_thickness_m = ...            # or [[x_min, x_max], [y_min, y_max], [z_min, z_max]]
#pour_temperature_k = { value = ..., source_keys = ["..."] }  # without it: that of the profile
#mold_temperature_k = { value = ..., source_keys = ["..."] }  # without it: that of the profile
#alloy_id = "..."                # without it: the alloy of the project
#mold_type = "..."               # for values of the profile that depend on it
#spacing_m = ...                 # voxel edge; without it: chosen by the program (see "Read the result")
#thinnest_wall_m = ...           # a known wall, instead of the estimate of the program
#metal_contents = ...            # false counts every metal voxel as full; without it: the metal drawn there
#stop_when_solid = ...           # false goes on to end_time_s when all metal is solid
#output_times_s = [..., ...]     # times at which the fields are stored as well
#safety_factor = ...             # share of the largest possible time step
#time_step_s = ...               # the time step itself; give this or safety_factor, not both
#open_casting_top = ...          # true when the top of the casting itself is open to the air
#up = [..., ..., ...]            # direction that is up; without it: the mold top of the project
#mold_above_open_top_m = ...     # height of the mold above an open top; 0 when they are level

#[[bodies]]                      # one block for each body besides the casting
#name = "..."
#role = "..."                    # riser, gating, chill, sleeve or core
#file = "..."                    # STL or STEP, relative to the folder of this file
#unit = "..."                    # mm, cm, m or in; needed for an STL file
#material = "..."                # for a chill, a sleeve and a core
#open_top = ...                  # true or false; for a riser and the gating system

#[outer.open_metal]              # the surface of every open top
#kind = "convection"             # or "adiabatic", which has no other key
#heat_transfer_coefficient_w_per_m2_k = ...
#environment_temperature_k = ...
#source = "..."                  # BibTeX key

#[outer.sides.x_min]             # a side of the mold: x_min, x_max, y_min, ..., z_max, outside
#kind = "adiabatic"              # or "symmetry_plane", or "convection" with the keys above

#[[thermocouples]]               # points whose temperature is recorded in every step
#name = "..."
#position_m = [..., ..., ...]
```

## When something goes wrong

| Message | Reason and remedy |
| --- | --- |
| `inputs are missing in ...` | Each line below it is one value for the input file, or material data for the profile. |
| `... the run goes from ... K; nothing is extrapolated` | A temperature is outside the material tables of the profile. Often it was written in °C. |
| `the pouring temperature ... must be above the liquidus` | The same, or the wrong alloy is set in the project. |
| `... would have ... cells` | The voxels are too small, the sand thickness was written in mm, or a body or the casting has the wrong unit. If all of them are right, give the `spacing_m` that the message names, or a larger one. |
| `the cell limit ... forces a voxel spacing of ...` | A warning: with the mold, the voxel size that suits the thinnest wall needs more voxels than the program allows, so it took about the finest that fits. Such a run can take hours: look at the estimate, and give a larger `spacing_m` if it is too long. |
| `... the finest spacing that fits ... leaves only ... voxels across the thinnest wall` | The casting is large for its thin walls. Less sand helps a little. If the message calls the wall an estimate and you know the wall, give it as `thinnest_wall_m`. If it names a core or a chill, cut that body to the region around the casting. With a `spacing_m` of your own the run starts, but thin walls can then be missing on the grid. |
| `the domain cuts off ... cells` | A chill, a sleeve or a core is thicker than the sand. `sand_thickness_m` is measured from the metal: make it larger than the thickest of them. |
| `the metal can be off by up to ... cm3 where the surfaces of overlapping bodies pass through the same voxels` | A warning: bodies that overlap leave the amount of metal open in these voxels. Join them to one body in CAD, or give a smaller `spacing_m`. |
| `body '...' has no cell in the domain` | The body lies outside the mold: its `unit` is wrong, or it has other coordinates than the casting. |
| `on the grid these bodies have no contact with the casting` | The `unit` or the coordinates of the body are wrong, or the drawing leaves a gap. A riser that does not touch the casting cannot feed it. |
| `bodies touch on the grid although the model has a gap` | The drawing leaves a gap that is narrower than a voxel, and the simulation closes it: a riser above it feeds the casting as if they were one piece. The message gives the width of the gap. If the bodies are meant to touch, close the gap in the drawing. |
| `the metal cannot freeze` or `the metal cannot become fully solid` | The mold starts so hot that nothing can take the heat of the metal away. Often the pouring temperature was written in `mold_temperature_k`. A larger `end_time_s` does not help. If the mold really is that hot, give the side that cools it its condition (`[outer.sides...]`). |
| `the outer mold cells warmed by up to ... K` | There are two reasons. With an open top, check first that the upper side of the mold has its condition ([step 2](#step-2-write-the-input-file)): a larger `sand_thickness_m` does not help there, because `mold_above_open_top_m` replaces it on that side. Otherwise the sand around the metal is too thin: give a larger `sand_thickness_m`. |
| `all metal solid after: not reached` | The run ended first. If there is a warning `the grid may be too coarse ...`, smaller voxels can be the answer ([Read the result](#read-the-result)). Otherwise give a larger `end_time_s`, unless a warning says that the metal cannot freeze. |
