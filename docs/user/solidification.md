# Solidification simulation

This page explains how to simulate the freezing of a casting for the first time, from an STL file to
the result. It is done with the command `mrf solidify` in a terminal; the window does not offer it
yet. [cli.md](../cli.md#mrf-solidify) describes every option and shows a complete example.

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
   them.
3. The temperature of the metal when the mold is full, and the temperature of the mold.

## Step 1: make the project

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

Copy this into `solidify.toml` and replace every `...`. The file cannot be read before that, so no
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

The lines `material ...:` and `contact ...:` show the values of the profile that the run calculates with:
density, latent heat, the temperatures at which the metal freezes, specific heat, thermal conductivity
and heat transfer coefficients. **Compare them with your data sheets.** A number in another unit, such
as a latent heat in kJ/kg instead of J/kg, changes the time as much as a wrong temperature, and often no
warning names it. Correct it in the profile. Of a table only the lowest and highest value and the range of
temperatures are shown, so check its points in the profile.

If the run is too long, give an `end_time_s` that is nearer to the time you expect, or a larger voxel
size with `spacing_m`, in meters.

## Step 4: run it

```text
mrf solidify casting.mrcast --inputs solidify.toml --profile PROFILE_DIR -o casting.h5
```

The program asks whether to start and then shows the progress. Ctrl-C stops the run after the
current time step and keeps the result up to that time. To print only the summary, use `--no-file`
instead of `-o casting.h5`.

## Read the result

- `result:` says first whether the run is complete. After `INCOMPLETE` the times below it are not those
  of the whole casting.
- `all metal solid after:` is the time from the full mold until the last metal is solid.
- `casting:` and a line `body ...:` for each riser and the gating system have the time of that body. A
  riser that is solid before the casting can no longer feed it. **Give each riser a model file of its
  own:** two risers in one file have one time, that of the last one of them.
- `last place to freeze:` gives a point in the coordinates of the model. In the casting it is a place
  that the riser may not feed; in a riser it is where you want it.
- A chill changes the time of the casting only if it cools the place that freezes last. To see what it
  does elsewhere, run once with and once without it, each with a results file of its own, and compare
  [the fields](#see-the-fields-in-paraview). A thermocouple in the metal above the chill shows the
  difference as [a curve](#get-the-curves-of-the-thermocouples).
- `volume` is the volume of the voxels. When it is far from the volume of the model, the voxels are too
  coarse.
- **Read every warning.** The most important one says that the grid is coarse for the heat that the
  sand takes up. The times can then be wrong by a large factor. Repeat the run with the voxel size
  that it names, or as near to it as time and memory allow. Set `end_time_s` a little above the time of the
  first run, so that the estimate of the finer run is realistic.
- Run the final variant with two voxel sizes. If the times differ much, both are still inexact.

### See the fields in ParaView

The results file holds the temperature and the freezing times of every voxel. ParaView, a free program
from `paraview.org`, shows them. It needs a second, small file, which the
option `--xdmf` writes:

```text
mrf solidify casting.mrcast --inputs solidify.toml --profile PROFILE_DIR -o casting.h5 --xdmf
```

The last two lines are then `wrote casting.h5` and `wrote casting.h5.xdmf`. The name after `-o` has to end
in `.h5` and may have only the letters A to Z and a to z, digits, spaces and `_ . ( ) + -`, no
space at the start.

**To watch the metal freeze, give `output_times_s` in the input file before the run.** Without it only the
end of the run is stored, when usually all metal is solid. The freezing times are there in any case.

1. In ParaView choose **File > Open** and open `casting.h5.xdmf`, not `casting.h5`.
2. ParaView asks for a reader. Choose **XDMF Reader**, also when another one is already marked: the
   two called Xdmf3 leave out the temperature.
3. Click **Apply**. You see only the outline of the mold.
4. Choose **Filters > Common > Slice** and click **Apply** for a cut through the middle. `Origin` and
   `Normal` move and turn the plane; click **Apply** again after a change. Turn the view with the mouse
   when you see the plane from its edge.
5. Choose in the list of fields in the toolbar, which shows `material_ids` at first, what the colors mean:
   - `solidification_time_s`: when each voxel became solid, in seconds. The latest places are those that
     freeze last. Outside the metal, and where it was not solid at the end, there is no value, and the cut
     has one plain color.
   - `temperature_k`: the temperature in kelvin, in the sand, too, at the time chosen in the toolbar.
   - `solid_fraction`: 0 is liquid, 1 is solid.
6. With `Time` in the toolbar go through the stored times. The colors keep the range of the time at which you
   chose the field, so that a later value can lie outside it. Set the range first: open **View > Color Map
   Editor** and point at its buttons to see their names. **Rescale to data range over all timesteps** takes
   the whole run, and **Rescale to custom range** takes two numbers, 0 and 1 for `solid_fraction`.

Lengths are in meters. To compare two runs, open both files and give both the same plane, the same time and the
same range of colors.

**Keep both files together and do not rename them.** After a new run with the same name use `--xdmf`
again. Otherwise ParaView shows wrong values, often without an error.

### Get the curves of the thermocouples

The file has curves only when the input file has `[[thermocouples]]`.
ParaView does not show them: they are not among the fields. Its filters can
draw the temperature of a voxel over time, but only at the stored times. The curve in the file has a value for
every time step. This short Python script writes the curves to `curves.csv`, which a spreadsheet can open.
It needs Python with the package `h5py` (`pip install h5py`), but not mrFOUNDRY.
Save it as `curves.py` in the folder of `casting.h5` and run `python curves.py` there:

```python
import csv

import h5py

with h5py.File("casting.h5", "r") as results:
    times = results["thermocouple_time_s"][:]
    curves = results["thermocouple_temperature_k"][:]

with open("curves.csv", "w", newline="") as file:
    csv.writer(file).writerows(zip(times, *curves))
```

The first column is the time in seconds. Each further column is one thermocouple, in the order of the input
file, in kelvin. If your spreadsheet expects a decimal comma, choose the point when you import the file.

[The solidification results file format](../solidification-results-format.md) describes everything else in the
file.

## Half of a symmetric casting

A model that is cut in half at a plane of symmetry needs a fraction of the time. Give the cut side
**both** of these settings, here for a model that is cut at its largest x:

```toml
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
#spacing_m = ...                 # voxel edge; without it: chosen from the thinnest wall
#thinnest_wall_m = ...           # a known wall, instead of the estimate of the program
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
| `... would have ... cells` | The voxels are too small, the sand thickness was written in mm, or a body or the casting has the wrong unit. |
| `the domain cuts off ... cells` | A chill, a sleeve or a core is thicker than the sand. `sand_thickness_m` is measured from the metal: make it larger than the thickest of them. |
| `body '...' has no cell in the domain` | The body lies outside the mold: its `unit` is wrong, or it has other coordinates than the casting. |
| `the outer mold cells warmed by up to ... K` | The sand around the metal is too thin: give a larger `sand_thickness_m`. |
| `all metal solid after: not reached` | The run ended first: give a larger `end_time_s`. |
