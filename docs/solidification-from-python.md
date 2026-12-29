# Run a solidification from Python

This page simulates how a small casting freezes in its sand mold, with an open riser and a chill, from the project file to the freezing times.

> **mrFOUNDRY ships no data of real alloys, sands or chills.** Every material and every value on this page is made up, so the results mean nothing for a real casting. For your own casting you supply the values yourself, each with its source: see [What you have to supply](#what-you-have-to-supply). The results of the simulation have not been compared with measured castings yet.

The command [`mrf solidify`](cli.md#mrf-solidify) runs the same simulation with an input file, and so does [the app](desktop-app.md#solidification-simulation). [solidification-workflow.md](solidification-workflow.md) describes the inputs, limits and warnings in full.

**To run the example** you need the source code and its Python environment: run `uv sync --all-packages` in the repository. Put the Python blocks of this page into one file, in order, for example `plate.py`, next to the folder `materials` of section 1. Then run `uv run --project <path of the repository> python plate.py`.

## What you have to supply

Nothing in this list has a default. If a value is missing, the run does not start, and the error lists what is missing. Mistakes in a material file are reported earlier, one at a time, when the files are loaded.

| What | Unit | Where it goes |
| --- | --- | --- |
| Pouring temperature | K | `pour_temperature_k`, or the parameter `pouring_temperature_target_k` of your foundry profile |
| Temperature of the mold before pouring | K | `mold_temperature_k`, or the parameter `initial_mold_temperature_k` of your foundry profile |
| Thickness of the sand around the metal | m | `sand_thickness_m` |
| Alloy: density of the solid, conductivity, specific heat, latent heat, and the melting temperature or a table of the solid fraction | kg/m³, W/(m·K), J/(kg·K), J/kg, K | a material file, or your foundry profile |
| Sand, and every chill, sleeve and core: density, conductivity, specific heat | kg/m³, W/(m·K), J/(kg·K) | a material file, or your foundry profile |
| Heat transfer coefficient between the alloy and each mold material it touches | W/(m²·K) | a material file of the kind `interface`, or your foundry profile |
| For an open riser: what its top gives off, either nothing (`Adiabatic()`) or a heat transfer coefficient and the air temperature, with a source | W/(m²·K), K | `outer` |
| For an open riser: the direction that is up | – | `up`, or the mold orientation of the project |
| Time at which the calculation ends at the latest | s | `settings` |
| The ids of the alloy, the sand, and the material of every chill, sleeve and core | – | `alloy_id` or the alloy of the project, `sand_material`, `material` |

Lengths are in meters and temperatures in kelvins (°C + 273.15). The tables of a material must cover all temperatures from the cold mold to the pouring temperature.

An alloy can instead have a table of its enthalpy with the liquidus and solidus temperatures. [Use a foundry profile](#use-a-foundry-profile) shows the way with a profile.

## 1. The materials

Make a folder `materials` with these five files. The name of a file is the `id` in it, with `.toml` at the end.

<details>
<summary>The five fictitious material files</summary>

```toml title="materials/fictitious_alloy.toml"
id = "fictitious_alloy"
kind = "alloy"
family = "cast_steel"
thermal_model = "cp_latent"
description = "Fictitious, not a real material."

[[properties]]
property = "density_solid_kg_per_m3"
unit = "kg/m3"
value = 7000.0
valid_range = { min = 0.0, max = 14000.0, unit = "kg/m3" }
at_temperature_k = 300.0
description = "Fictitious."
confidence = "medium"
origin = "literature"
source = { bibtex_key = "Fictitious2000", page = "1" }

[[tables]]
property = "thermal_conductivity_w_per_m_k"
unit = "W/(m*K)"
temperature_k = [200.0, 2500.0]
values = [30.0, 30.0]
description = "Fictitious."
confidence = "medium"
origin = "literature"
source = { bibtex_key = "Fictitious2000", page = "1" }

[[tables]]
property = "specific_heat_j_per_kg_k"
unit = "J/(kg*K)"
temperature_k = [200.0, 2500.0]
values = [700.0, 700.0]
description = "Fictitious."
confidence = "medium"
origin = "literature"
source = { bibtex_key = "Fictitious2000", page = "1" }

[[properties]]
property = "latent_heat_j_per_kg"
unit = "J/kg"
value = 250000.0
valid_range = { min = 0.0, max = 500000.0, unit = "J/kg" }
description = "Fictitious."
confidence = "medium"
origin = "literature"
source = { bibtex_key = "Fictitious2000", page = "1" }

[[properties]]
property = "melting_temperature_k"
unit = "K"
value = 1700.0
valid_range = { min = 0.0, max = 3400.0, unit = "K" }
description = "Fictitious."
confidence = "medium"
origin = "literature"
source = { bibtex_key = "Fictitious2000", page = "1" }
```

```toml title="materials/fictitious_sand.toml"
id = "fictitious_sand"
kind = "mold"
description = "Fictitious, not a real material."

[[properties]]
property = "density_solid_kg_per_m3"
unit = "kg/m3"
value = 1500.0
valid_range = { min = 0.0, max = 3000.0, unit = "kg/m3" }
at_temperature_k = 300.0
description = "Fictitious."
confidence = "medium"
origin = "literature"
source = { bibtex_key = "Fictitious2000", page = "1" }

[[tables]]
property = "thermal_conductivity_w_per_m_k"
unit = "W/(m*K)"
temperature_k = [200.0, 2500.0]
values = [0.7, 0.7]
description = "Fictitious."
confidence = "medium"
origin = "literature"
source = { bibtex_key = "Fictitious2000", page = "1" }

[[tables]]
property = "specific_heat_j_per_kg_k"
unit = "J/(kg*K)"
temperature_k = [200.0, 2500.0]
values = [1000.0, 1000.0]
description = "Fictitious."
confidence = "medium"
origin = "literature"
source = { bibtex_key = "Fictitious2000", page = "1" }

[[properties]]
property = "moisture_mass_fraction"
unit = "1"
value = 0.0
valid_range = { min = 0.0, max = 0.1, unit = "1" }
description = "Fictitious."
confidence = "medium"
origin = "literature"
source = { bibtex_key = "Fictitious2000", page = "1" }
```

```toml title="materials/fictitious_chill.toml"
id = "fictitious_chill"
kind = "mold"
description = "Fictitious, not a real material."

[[properties]]
property = "density_solid_kg_per_m3"
unit = "kg/m3"
value = 7000.0
valid_range = { min = 0.0, max = 14000.0, unit = "kg/m3" }
at_temperature_k = 300.0
description = "Fictitious."
confidence = "medium"
origin = "literature"
source = { bibtex_key = "Fictitious2000", page = "1" }

[[tables]]
property = "thermal_conductivity_w_per_m_k"
unit = "W/(m*K)"
temperature_k = [200.0, 2500.0]
values = [20.0, 20.0]
description = "Fictitious."
confidence = "medium"
origin = "literature"
source = { bibtex_key = "Fictitious2000", page = "1" }

[[tables]]
property = "specific_heat_j_per_kg_k"
unit = "J/(kg*K)"
temperature_k = [200.0, 2500.0]
values = [500.0, 500.0]
description = "Fictitious."
confidence = "medium"
origin = "literature"
source = { bibtex_key = "Fictitious2000", page = "1" }
```

```toml title="materials/fictitious_alloy_on_sand.toml"
id = "fictitious_alloy_on_sand"
kind = "interface"
alloy_id = "fictitious_alloy"
mold_id = "fictitious_sand"
description = "Fictitious, not a real material."

[[properties]]
property = "heat_transfer_coefficient_w_per_m2_k"
unit = "W/(m2*K)"
value = 500.0
valid_range = { min = 0.0, max = 1000.0, unit = "W/(m2*K)" }
description = "Fictitious."
confidence = "low"
origin = "literature"
source = { bibtex_key = "Fictitious2000", page = "1" }
```

```toml title="materials/fictitious_alloy_on_chill.toml"
id = "fictitious_alloy_on_chill"
kind = "interface"
alloy_id = "fictitious_alloy"
mold_id = "fictitious_chill"
description = "Fictitious, not a real material."

[[properties]]
property = "heat_transfer_coefficient_w_per_m2_k"
unit = "W/(m2*K)"
value = 1500.0
valid_range = { min = 0.0, max = 3000.0, unit = "W/(m2*K)" }
description = "Fictitious."
confidence = "low"
origin = "literature"
source = { bibtex_key = "Fictitious2000", page = "1" }
```

</details>

## 2. The casting

You normally have a project already: `mrf import part.step -o part.mrcast` makes one from a STEP or STL file. The code below does not replace an existing project, so delete `plate.mrcast` before you run it again. The example makes its own model, a plate of 120 × 55 × 20 mm, and imports it.

```python
from pathlib import Path

import trimesh

from mrfoundry.geometry.model_readers import ReaderRegistry, StlReader
from mrfoundry.workflow import create_project_from_import, import_casting_model

readers = ReaderRegistry([StlReader()])
plate = trimesh.creation.box(bounds=[(0, 0, 0), (120, 55, 20)])  # an STL file has no unit
plate.export("plate.stl")
create_project_from_import(
    import_casting_model(Path("plate.stl"), "mm", registry=readers), Path("plate.mrcast")
)
```

A project made from a STEP file also needs the STEP reader: `from mrfoundry.cad import StepReader` and `ReaderRegistry([StlReader(), StepReader()])`.

## 3. The riser, the chill and the inputs

The other bodies are closed surfaces in meters, in the coordinates of the casting. The riser stands on one end of the plate. Its top is open to the air and level with the top of the mold. The chill lies under the other end.

```python
from mrfoundry.core.materials import load_materials
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.solid import Convection, OuterConditions, RunSettings, Side
from mrfoundry.workflow import BodyRole, MoldAssemblyBody, SolidificationInputs, SourcedValue


def box_m(low_m, high_m):
    box = trimesh.creation.box(bounds=[low_m, high_m])
    return SurfaceMesh.from_arrays(box.vertices, box.faces)


source = ("Fictitious2000",)  # the keys of your sources
inputs = SolidificationInputs(
    alloy_id="fictitious_alloy",
    sand_material="fictitious_sand",
    materials=load_materials(Path("materials")),
    pour_temperature_k=SourcedValue(1800.0, source),
    mold_temperature_k=SourcedValue(300.0, source),
    sand_thickness_m=0.06,
    spacing_m=0.005,
    bodies=[
        MoldAssemblyBody(
            "riser",
            BodyRole.RISER,
            box_m((0.0, 0.01, 0.02), (0.04, 0.045, 0.07)),
            open_top=True,
        ),
        MoldAssemblyBody(
            "chill",
            BodyRole.CHILL,
            box_m((0.09, 0.0, -0.02), (0.12, 0.055, 0.0)),
            material="fictitious_chill",
        ),
    ],
    up=(0.0, 0.0, 1.0),
    mold_above_open_top_m=0.0,
    outer=OuterConditions(
        {Side.Z_MAX: Convection(20.0, 300.0, "Fictitious2000")},  # upper side of the mold
        open_metal=Convection(20.0, 300.0, "Fictitious2000"),  # top of the riser
    ),
    settings=RunSettings(end_time_s=1200.0, stop_when_solid=True),
)
```

`SourcedValue` holds a temperature and the keys of its sources. `end_time_s` only has to be long enough: with `stop_when_solid=True` the run ends when all metal is solid.

Three things to check in your own model:

- **The heat loss of the open top.** The metal loses heat only through the coefficient you give. Radiation is not modeled, and hot metal can lose much more heat by radiation than by convection. If the coefficient does not include it, the riser freezes sooner than calculated.
- **The height of the mold.** `mold_above_open_top_m` says how far the mold stands above the open top; 0 means level. If you leave it out, the mold stands higher by the sand thickness, and the calculated freezing time of a riser that is really level with the mold is too short. If the mold is level with the top, also give the heat loss of its upper side, as in the example (`Side.Z_MAX` when up is +z). Without it the calculated times are too long, so the riser looks better than it is. See [Open tops](solidification-workflow.md#open-tops).
- **The position of the bodies.** A riser that does not touch the casting gives a warning, not an error. It is calculated as a separate block in the sand, unless the gap is so small that the voxel grid closes it; the warning says which of the two happened.

## 4. The estimate

`prepare_solidification` checks the inputs, builds the grid and computes three steps to measure how fast this computer is. If the run would exceed one of your limits, it raises an error that says which limit and why.

```python
from mrfoundry.workflow import RunLimits, prepare_solidification

prepared = prepare_solidification(
    "plate.mrcast",
    inputs,
    registry=readers,
    limits=RunLimits(max_duration_s=1800.0, max_memory_bytes=2 * 10**9),
)
estimate = prepared.estimate
print(
    f"{estimate.cells} cells, at most {estimate.time_steps} steps of {estimate.time_step_s:.2f} s"
)
print(f"{estimate.memory_bytes / 1e6:.0f} MB")
```

```text
43680 cells, at most 3527 steps of 0.34 s
3 MB
```

`estimate.duration_s` is the expected time in seconds for all these steps. Because the run stops when the metal is solid, it is usually much shorter.

## 5. The run

```python
import numpy as np

run = prepared.run()
times_s = run.result.solidification_time_s
for region in run.regions:
    print(f"{region.category.value}: solid after {region.last_solidification_time_s:.0f} s")
    in_region = run.domain.domain.mask_of(region.category)
    cell = np.unravel_index(np.nanargmax(np.where(in_region, times_s, np.nan)), times_s.shape)
    place_mm = [1000 * run.domain.domain.centers_m(axis)[cell[axis]] for axis in range(3)]
    print("  last at x = {:.1f}, y = {:.1f}, z = {:.1f} mm".format(*place_mm))
```

```text
casting: solid after 214 s
  last at x = 27.5, y = 27.5, z = 17.5 mm
riser: solid after 241 s
  last at x = 22.5, y = 27.5, z = 32.5 mm
```

In this example the riser freezes last, and the last metal of the casting is right below it. The riser is therefore still liquid while the casting freezes, as it should be. This alone does not prove that the casting is sound: feeding and shrinkage are not calculated.

**The result depends on the heat loss of the open top.** With 300 instead of 20 W/(m²·K) at the top of the riser, the riser of this example is solid after 199 s and the casting after 204 s: the riser freezes first and cannot feed the casting. Try a higher coefficient before you rely on a riser.

**The result depends on the grid.** The plate is only four cells thick here, to keep the example fast. On such a grid the calculated times are too long: by 3 to 11 % for a plate that fits the grid, and by 29 to 66 % for a cube ([details](theory/solidification-solver.md)). A compact riser therefore gains more time from a coarse grid than a plate and looks better than it is. Repeat a real run with half the `spacing_m`: here the casting then takes 208 s and the riser 231 s. Half the spacing means 8 times as many cells and about 4 times as many steps. On a computer with 4 processors this example then took 30 seconds instead of 1.

`last_solidification_time_s` is `None` if part of the metal is still liquid at `end_time_s`. The place is the center of one cell; several cells can freeze last at almost the same time.

## 6. The warnings

Read the warnings before you use a result. Each one names a quantity and says what it means.

```python
for warning in run.warnings:
    print(f"{warning.quantity}: {warning.message}")
```

```text
fictitious_alloy_on_sand.heat_transfer_coefficient_w_per_m2_k: fictitious_alloy_on_sand.heat_transfer_coefficient_w_per_m2_k has low confidence (origin: literature)
fictitious_alloy_on_chill.heat_transfer_coefficient_w_per_m2_k: fictitious_alloy_on_chill.heat_transfer_coefficient_w_per_m2_k has low confidence (origin: literature)
open_metal_surface_area_m2: 0.0014 m2 of metal surface is open; insulating and exothermic covers are not modeled, only the condition given for the surface. Radiation is not modeled either, and it takes much of the heat that hot open metal loses: unless the given condition includes it, the metal freezes sooner than calculated
heated_mold_layer_voxels: the grid is coarse for the heat that fictitious_sand takes up: its heated layer was about 2.1 voxels thick when the last metal became solid, and at least 4 are needed. In 112 test cases with fictitious materials and a layer of 2 to 3 voxels the last solidification time was up to 31 % too long, and it can be more. On curved or oblique walls, next to a chill and where a wall is not a whole number of voxels it can also be too short. Regions that are solid earlier are less exact. It takes voxels of about 0.0026 m or smaller to avoid this. A run without this warning can still be inexact: compare the times of two voxel sizes
freezing_zone_voxels: the alloy freezes at one temperature, so the time between liquidus and solidus of a cell is only the time that the front takes to cross a voxel, with any voxel size
```

The warning about the heated layer comes from the voxels of 5 mm: the grid is too coarse, as section 5 says. The last one comes with any voxel size, because this alloy freezes at one temperature. It matters only if you use the time between liquidus and solidus of single cells.

`run.provenance` holds all inputs, sources and versions of the run, ready to be saved as JSON.

## 7. Your own model

- **Bodies from files.** The files of a CAD program are usually in millimeters, so divide by 1000. The body must be in the coordinates of the casting:

  ```py
  mesh = trimesh.load_mesh("riser.stl")
  riser = SurfaceMesh.from_arrays(mesh.vertices / 1000, mesh.faces)
  ```

  An error about far too many cells usually means that something is in millimeters instead of meters.
- **Closed riser.** Leave out `open_top`, `up`, `mold_above_open_top_m` and `outer`.
- **No chill.** Leave out the body. Its material files can stay.
- **Sleeve.** Use `BodyRole.SLEEVE` with a material file of the kind `mold`, and a file of the kind `interface` for the alloy and the sleeve. The heat that an exothermic sleeve gives off is not calculated.

### Use a foundry profile

A [foundry profile](foundry-profile.md) can hold the materials, the heat transfer coefficients and the two temperatures. Leave out `materials` then, because it replaces the materials of the profile, and leave out the temperatures that the profile has. The ids of the alloy and of the other materials are still needed.

```py
from mrfoundry.core.profile import ProfileResolver, load_profile

profile = load_profile(Path("my_profile"), public_materials_dir=Path("materials"))
prepared = prepare_solidification(
    "plate.mrcast", inputs, registry=readers, resolver=ProfileResolver(profile)
)
```

`public_materials_dir` is a folder with more material files; it can be empty. The run warns when the profile is still a draft.
