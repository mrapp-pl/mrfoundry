# Solidification simulation: a worked example

This page is one complete case to repeat, from the drawing to the result: a plate with one riser. Every
file and every command is here, with the output you should get. [Solidification simulation](solidification.md)
explains the steps and all inputs in general.

**Every material value, temperature and heat transfer coefficient on this page is invented.** The alloy and
the sand do not exist. **Do not use these values for a real casting**, and do not take the times below for
those of any real alloy. The files name no source either: the source key `InventedValue` only says that a
value is made up.

**The results of the program have not been compared with measured castings**, and the simulation does not
predict shrinkage or porosity.

The work is the drawing and the files. The two commands that simulate took about 3 s and 14 s on the computer
on which this page was written.

## Step 1: draw the two bodies

Make a new, empty folder, for example `example`. Draw two rectangular blocks in any CAD program, in one
drawing with one origin, z pointing up:

| Body | Size x, y, z (mm) | From x, y, z (mm) | To x, y, z (mm) | Save as |
| --- | --- | --- | --- | --- |
| the casting, a plate | 120 x 75 x 15 | 0, 0, 0 | 120, 75, 15 | `plate.stl` |
| the riser | 45 x 45 x 60 | 15, 15, 15 | 60, 60, 75 | `riser.stl` |

The riser stands on the plate, 15 mm from three of its sides. Save each block as an STL file of its own, in
millimeters, into the folder. Do not move a block to the origin when you save it: the program puts the two
together by their coordinates.

## Step 2: write the files

Make a folder `profile` in your folder, and a folder `materials` in `profile`. Copy each block below into a
text file. Its first line is a comment with the name of the file. In the end the folder holds:

```text
example/
    plate.stl
    riser.stl
    solidify.toml
    profile/
        profile.toml
        refs.bib
        materials/
            invented_alloy.toml
            invented_sand.toml
            invented_alloy_on_sand.toml
```

Some editors add `.txt` to the name. Check that the names are exactly these.

### The foundry profile

The profile holds the materials. **All its values are invented; do not use them for a real casting.** A real
profile has the values of your alloy and your sand, each with its real source. Every entry
must also say where its value comes from; `origin = "literature"` and the confidence only fill these fields here.

The first file names the profile:

```toml
# profile/profile.toml
id = "invented_profile"
name = "Invented values of the worked example"
schema_version = 1
revision = 1
status = "draft"
date = "2026-12-30"
authors = ["Worked example"]

[[changelog]]
revision = 1
date = "2026-12-30"
author = "Worked example"
summary = "Invented values, not for a real casting."
```

The next file is the list of sources. Its only entry says that there is none:

```bibtex
% profile/refs.bib
@misc{InventedValue,
  title = {No source: the value is invented},
}
```

The alloy freezes between 900 K and 1000 K. **Invented values:**

```toml
# profile/materials/invented_alloy.toml
id = "invented_alloy"
kind = "alloy"
family = "other"
thermal_model = "cp_latent"
description = "Invented alloy, not a real material."

[[properties]]
property = "density_solid_kg_per_m3"
unit = "kg/m3"
value = 5000.0
valid_range = { min = 4000.0, max = 6000.0, unit = "kg/m3" }
at_temperature_k = 300.0
description = "Invented."
confidence = "medium"
origin = "literature"
source = { bibtex_key = "InventedValue", page = "none" }

[[properties]]
property = "latent_heat_j_per_kg"
unit = "J/kg"
value = 100000.0
valid_range = { min = 90000.0, max = 110000.0, unit = "J/kg" }
description = "Invented."
confidence = "medium"
origin = "literature"
source = { bibtex_key = "InventedValue", page = "none" }

[[tables]]
property = "solid_fraction"
unit = "1"
temperature_k = [200.0, 900.0, 1000.0, 1300.0]
values = [1.0, 1.0, 0.0, 0.0]
basis = "mass"
description = "Invented."
confidence = "medium"
origin = "literature"
source = { bibtex_key = "InventedValue", page = "none" }

[[tables]]
property = "specific_heat_j_per_kg_k"
unit = "J/(kg*K)"
temperature_k = [200.0, 1300.0]
values = [500.0, 500.0]
description = "Invented."
confidence = "medium"
origin = "literature"
source = { bibtex_key = "InventedValue", page = "none" }

[[tables]]
property = "thermal_conductivity_w_per_m_k"
unit = "W/(m*K)"
temperature_k = [200.0, 1300.0]
values = [50.0, 50.0]
description = "Invented."
confidence = "medium"
origin = "literature"
source = { bibtex_key = "InventedValue", page = "none" }
```

The sand. **Invented values:**

```toml
# profile/materials/invented_sand.toml
id = "invented_sand"
kind = "mold"
description = "Invented sand, not a real material."

[[properties]]
property = "density_solid_kg_per_m3"
unit = "kg/m3"
value = 1000.0
valid_range = { min = 900.0, max = 1100.0, unit = "kg/m3" }
at_temperature_k = 300.0
description = "Invented."
confidence = "medium"
origin = "literature"
source = { bibtex_key = "InventedValue", page = "none" }

[[tables]]
property = "specific_heat_j_per_kg_k"
unit = "J/(kg*K)"
temperature_k = [200.0, 1300.0]
values = [1000.0, 1000.0]
description = "Invented."
confidence = "medium"
origin = "literature"
source = { bibtex_key = "InventedValue", page = "none" }

[[tables]]
property = "thermal_conductivity_w_per_m_k"
unit = "W/(m*K)"
temperature_k = [200.0, 1300.0]
values = [1.0, 1.0]
description = "Invented."
confidence = "medium"
origin = "literature"
source = { bibtex_key = "InventedValue", page = "none" }
```

The contact between the two. **Invented value:**

```toml
# profile/materials/invented_alloy_on_sand.toml
id = "invented_alloy_on_sand"
kind = "interface"
alloy_id = "invented_alloy"
mold_id = "invented_sand"
description = "Invented contact, not that of real materials."

[[properties]]
property = "heat_transfer_coefficient_w_per_m2_k"
unit = "W/(m2*K)"
value = 500.0
valid_range = { min = 400.0, max = 600.0, unit = "W/(m2*K)" }
description = "Invented."
confidence = "low"
origin = "literature"
source = { bibtex_key = "InventedValue", page = "none" }
```

### The input file

It holds the temperatures, the sand and the riser, in SI units: 1100 K is 826.85 °C, and 0.06 m is 60 mm. **The
two temperatures are invented, too.**

```toml
# solidify.toml
end_time_s = 300.0
sand_material = "invented_sand"
pour_temperature_k = { value = 1100.0, source_keys = ["InventedValue"] }
mold_temperature_k = { value = 300.0, source_keys = ["InventedValue"] }
sand_thickness_m = 0.06
spacing_m = 0.005

[[bodies]]
name = "riser"
role = "riser"
file = "riser.stl"
unit = "mm"
open_top = false
```

`spacing_m` is the size of the voxels, the small cubes that the program calculates with. The first run takes
5 mm. That is coarse, on purpose: the program will say so, and step 6 repairs it.

## Step 3: make the project

Open a terminal **in your folder** and type the lines that start with `$`, without the `$`. A line `...` in the
output stands for lines left out here, and `...` at the end of a line for the rest of it.

**In the installed program on Windows** two things differ:

- Windows does not find `mrf` by itself. Use PowerShell as the terminal and type this line first. It holds until
  you close the window:

  ```powershell
  Set-Alias mrf "$env:LOCALAPPDATA\Programs\mrFOUNDRY Cast Design\mrf.exe"
  ```

  After an installation for all users or in a folder of your choice, the line
  [is a different one](getting-started.md#call-mrf-in-powershell-on-windows).
- The installation contains no materials of its own, and this example needs none besides those of its profile.
  Make an empty folder `empty` beside `profile`, and add `--public-materials empty` to every `mrf set-alloy` and
  `mrf solidify` below.

```text
$ mrf import plate.stl -o plate.mrcast --unit mm
created plate.mrcast
...
size: 120 x 75 x 15 mm
...
watertight: yes
...
volume: 135 cm3
```

Compare the size and the volume. When they differ, the drawing or its unit is wrong. Then give
the project its alloy:

```text
$ mrf set-alloy plate.mrcast --alloy invented_alloy --profile profile
warning: profile 'invented_profile' r1 is a draft; ...
updated plate.mrcast
alloy: invented_alloy
...
```

The warning says that the profile is a draft; step 5 explains it. Now say which side of the model is up in the mold:

```text
$ mrf set-mold plate.mrcast --top +z
updated plate.mrcast
mold top: +z
...
```

This riser is covered with sand, so the run does not need the mold top. A riser with an open top does.

## Step 4: look at the estimate

```text
$ mrf solidify plate.mrcast --inputs solidify.toml --profile profile --estimate-only
...
input pour temperature: 1100 K (826.85 degC), source keys: InventedValue
input mold temperature: 300 K (26.85 degC), source keys: InventedValue
input sand: invented_sand, 60 mm on every side
input end time: 300 s, or when all metal is solid
input body riser: riser, 45 x 45 x 60 mm, riser.stl
...
contact invented_alloy with invented_sand: heat transfer coefficient 500 W/(m2*K)
casting size on the voxel grid: 120 x 75 x 15 mm
casting volume on the voxel grid: 135 cm3, +0.0 % from the model volume of 135 cm3
voxel size: 5 x 5 x 5 mm
estimate cells: 73008, 2052 of them metal
...
```

Nothing is simulated yet. Check here that the riser has the right size and that the temperatures are the ones
you meant. The lines left out show the material values, the memory and the longest time that the run can take
on your computer. The warnings above these lines come again in the next step.

## Step 5: run it

```text
$ mrf solidify plate.mrcast --inputs solidify.toml --profile profile -o coarse.h5 --yes
warning: the materials come from the foundry profile 'invented_profile' r1, which is a draft: ...
warning: only about 3.00 voxels across the thinnest wall (estimated 15 mm, voxel 5 mm); at least 4 are needed, ...
warning: body 'casting': ... of the surface lies on sections thinner than 20 mm, ...
warning: invented_alloy_on_sand.heat_transfer_coefficient_w_per_m2_k has low confidence (origin: literature)
warning: invented_alloy belongs to the family other; the solidification simulation is set up for ...
warning: the heat that evaporates moisture in invented_sand is not modeled; ...
...
result: all metal is solid
model: simulation of the heat flow, not compared with measured castings
...
all metal solid after: 169.4 s (2.824 min)
casting: solid after 150.7 s (2.511 min), volume 135 cm3
body riser: riser, solid after 169.4 s (2.824 min), volume 121.5 cm3
last place to freeze: x 37.5, y 37.5, z 42.5 mm, in the riser
warnings: 7, 6 of them printed before the run
warning: the grid is coarse for the heat that invented_sand takes up: ...
wrote coarse.h5
```

`--yes` starts the run without a question. While it calculates, the terminal also shows the progress.

**Read the warnings before the times.** There are two kinds here. Three are about the voxels, and smaller voxels
remove them. The program prints each one in full:

- `only about 3.00 voxels across the thinnest wall`: the plate is 15 mm thick, so it has 3 voxels of 5 mm.
  At least 4 are needed.
- `of the surface lies on sections thinner than 20 mm`: the same for the whole casting. Four voxels of 5 mm are
  20 mm. The top and the bottom of the plate, about three quarters of its surface, lie on metal of 15 mm. The
  program prints the share as a number, whose last digit can differ with your STL file.
- `the grid is coarse for the heat that invented_sand takes up`: while the metal freezes, only a thin layer of
  sand becomes hot, and here it is `about 2.6 voxels thick`. At least 4 are needed, or the times can be far wrong.
  The end of the warning names the voxel size to use: `It takes voxels of about 0.0033 m or smaller`, which is 3.3 mm.

The other four are about the materials, and no voxel size removes them:

- `which is a draft`: the profile has `status = "draft"`. That is right for this example. In your foundry it means
  that nobody has reviewed and released the values yet.
- `has low confidence (origin: literature)`: the heat transfer coefficient between metal and sand is hard to
  know, so the program accepts no better confidence for one from literature. Here it is invented anyway.
- `belongs to the family other`: the simulation is set up for carbon cast steel first. The invented alloy is
  no steel.
- `the heat that evaporates moisture ... is not modeled`: moist sand takes up extra heat while its water
  evaporates. The files say nothing about moisture, so the program cannot know. For a real sand, give its
  `moisture_mass_fraction`, 0 for a dry one. For a moist one, its specific heat and conductivity tables must include
  this heat.

## Step 6: run it again with smaller voxels

The warning asks for 3.3 mm or less. Take 3 mm: all sizes of the two blocks can be divided by 3, so no wall
becomes thicker or thinner on the grid. Change one line in `solidify.toml` and save the file:

```toml
spacing_m = 0.003
```

Run it again, with another name for the results file, because the program does not replace an existing one:

```text
$ mrf solidify plate.mrcast --inputs solidify.toml --profile profile -o fine.h5 --yes
warning: the materials come from the foundry profile 'invented_profile' r1, which is a draft: ...
warning: invented_alloy_on_sand.heat_transfer_coefficient_w_per_m2_k has low confidence (origin: literature)
warning: invented_alloy belongs to the family other; the solidification simulation is set up for ...
warning: the heat that evaporates moisture in invented_sand is not modeled; ...
...
voxel size: 3 x 3 x 3 mm
estimate cells: 338000, 9500 of them metal
...
result: all metal is solid
model: simulation of the heat flow, not compared with measured castings
...
all metal solid after: 165.2 s (2.753 min)
casting: solid after 147.8 s (2.463 min), volume 135 cm3
body riser: riser, solid after 165.2 s (2.753 min), volume 121.5 cm3
last place to freeze: x 37.5, y 37.5, z 40.5 mm, in the riser
warnings: 4, 4 of them printed before the run
wrote fine.h5
```

The three warnings about the voxels are gone. The four about the materials stay.

## What the result says

Look at these lines, in this order:

1. **`result: all metal is solid`**: the run is complete. With `INCOMPLETE` the times would not be those of the
   whole casting.
2. **The two times.** The casting is solid after 147.8 s and the riser after 165.2 s, 17.4 s later. So the riser
   was not yet solid when the last of the casting froze, as it should be.
3. **`last place to freeze`** is in the riser, at a height of 40.5 mm. The top of the plate is at 15 mm, so this
   place is 25.5 mm above the casting. That is where you want it.
4. **The two runs.** With 5 mm the casting took 150.7 s, with 3 mm 147.8 s. The riser took 169.4 s and 165.2 s.
   The smaller voxels changed the times by 2.9 s and 4.2 s, much less than the 17.4 s between casting and riser. So
   the riser is last with both. If the order changed with the voxels, you could not tell from these runs which one
   freezes last.

What the result does **not** say: whether the casting is sound. The times do not show whether the riser reaches the
far end of the plate, or whether it holds enough metal. See
[Metal that no riser reaches](solidification.md#metal-that-no-riser-reaches). And with invented materials the
times say nothing about a real plate.

## The same in the app

Use the files that you have made. The input file has the voxels of 3 mm now.

1. Choose **File > Open project...** and open `plate.mrcast`. It has its alloy and its mold top already.
2. Choose **Analysis > Solidification simulation...**. In the window that opens, press "Choose input file..." and
   take `solidify.toml`.
3. Press "Choose profile..." in the same window and take the folder `profile`. This choice holds for this window
   only, so the invented values do not become the foundry profile of the app. In the installed program also press
   "Choose public materials..." and take the folder `empty`.
4. Press "Edit file..." to see the same inputs in a form, in the units of the foundry: "Sand thickness around
   all metal (mm)" is 60, and "Voxel size (mm, optional: chosen automatically)" is 3. Close the form without a
   change. For a casting of your own, "New file..." opens it empty.
5. Press "Estimate". The window shows the voxels, the warnings, the inputs and the material values.
6. Press "Start simulation" and give the results file a new name, for example `app.h5`. At the end the window
   shows "All metal is solid after 165.2 s (2.753 min)", the times of the casting and of the riser, and the same
   four warnings.
7. Press "View results". The results window shows the metal in 3D at the end of the run, when all of it is
   solid. Choose "Temperature" or "Solid fraction" under "Quantity:". "Solidification time" shows
   [when each place froze](solidification.md#when-each-place-froze). To see times in between, add for example
   `output_times_s = [50.0, 100.0, 150.0]` to the input file, above `[[bodies]]`, and run it again.

## Next: your own casting

Keep the steps and replace the content: your model, the materials of your alloy and your sand with their
sources, and your temperatures. **Take no value from this page.** [What you need](solidification.md#what-you-need)
lists the data, and [When something goes wrong](solidification.md#when-something-goes-wrong) explains the usual errors.
