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
- **Nothing is stored in the project.** Keep the input file and the printed output with the results
  file.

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

The mold top is needed only when a riser, the gating system or the casting has an open top.

## Step 2: write the input file

Copy this into `solidify.toml` and replace every `...`. The file cannot be read before that, so no
value is used by accident.

```toml
end_time_s = ...            # stop at this simulated time at the latest
sand_material = "..."       # id of the sand in the profile
pour_temperature_k = { value = ..., source_keys = ["..."] }
mold_temperature_k = { value = ..., source_keys = ["..."] }
sand_thickness_m = ...      # sand around the metal, on every side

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
  `[outer.open_metal]`. The error message names it, and [cli.md](../cli.md#mrf-solidify) links to the
  list of all keys.
- `end_time_s` only has to be long enough: the run stops as soon as all metal is solid. Do not make it
  a hundred times too long, because the estimated duration grows with it.
- Leave out `source_keys` when you have no source. The run then warns that the value has none.

## Step 3: look at the estimate

```text
mrf solidify casting.mrcast --inputs solidify.toml --profile PROFILE_DIR --estimate-only
```

It prints your inputs again, with °C and mm beside the SI values, the voxel size, and how much memory
and time the run needs at most. Check the temperatures and the sand first. If the run is too long, give a
larger voxel size with `spacing_m`, in meters.

## Step 4: run it

```text
mrf solidify casting.mrcast --inputs solidify.toml --profile PROFILE_DIR -o casting.h5
```

The program asks whether to start and then shows the progress. Ctrl-C stops the run after the
current time step and keeps the result up to that time. The installed program cannot write the
results file yet: use `--no-file` instead of `-o casting.h5` there.

## Read the result

- `all metal solid after:` is the time from the full mold until the last metal is solid.
- `casting:`, `risers:` and `gating system:` have the time of each kind of metal. A riser that is solid
  before the casting can no longer feed it. With several risers the time is that of the latest one, so
  look at them one at a time if it matters.
- `last place to freeze:` gives a point in the coordinates of the model. In the casting it is a place
  that the riser may not feed; in a riser it is where you want it.
- **Read every warning.** The most important one says that the grid is coarse for the heat that the
  sand takes up. The times can then be wrong by a large factor. Repeat the run with the voxel size
  that it names, or as near to it as the memory allows.
- Run the final variant with two voxel sizes. If the times differ much, both are still inexact.

## When something goes wrong

| Message | Reason and remedy |
| --- | --- |
| `inputs are missing in ...` | Each line below it is one value for the input file, or material data for the profile. |
| `... the run goes from ... K; nothing is extrapolated` | A temperature is outside the material tables of the profile. Often it was written in °C. |
| `the pouring temperature ... must be above the liquidus` | The same, or the wrong alloy is set in the project. |
| `the domain would have ... cells` | The voxels are too small, or the sand thickness was written in mm. |
| `body '...' has no cell in the domain` | The body lies outside the mold: its `unit` is wrong, or it has other coordinates than the casting. |
| `the outer mold cells warmed by up to ... K` | The sand around the metal is too thin: give a larger `sand_thickness_m`. |
| `all metal solid after: not reached` | The run ended first: give a larger `end_time_s`. |
