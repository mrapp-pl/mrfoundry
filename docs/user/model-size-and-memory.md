# Model size, memory and time

How large a model the program has handled so far, how much memory it took and how long each step
lasted. **The numbers on this page are copied from the measurement pages in
[`docs/measurements/`](../measurements/). What was not measured but calculated or extrapolated is
marked as such**, for example under
[Memory for very large grids is an extrapolation](#memory-for-very-large-grids-is-an-extrapolation).
Each table names its source file and section. If a size is not listed, nobody has measured it.

**Read this first.**

- **Machines.** The numbers come from different computers, so do not compare the times of one table
  with those of another.
  - One development PC: Windows 11 Home, AMD Ryzen 5 4600H (6 cores), 15.4 GB RAM (16 GB installed),
    with other programs running on it. The numbers under
    [The desktop app: how long it blocks](#the-desktop-app-how-long-it-blocks) and the table of times
    under [Analysis and the project file](#analysis-and-the-project-file) are from this PC, and so are
    the rows of [Largest sizes reached](#largest-sizes-reached) that do not say Linux
    ([gui-interactions.md](../measurements/gui-interactions.md#machine-and-conditions),
    [project-io.md](../measurements/project-io.md#machine-and-caveats)).
  - Linux computers in the cloud (Intel Xeon, 4 cores, 16 GB RAM): the rows and paragraphs that say
    Linux, and the section [Hot spots and feeding zones](#hot-spots-and-feeding-zones)
    ([project-io.md](../measurements/project-io.md#mrf-analyze-peak-memory-on-main-2026-12-11-linux),
    [hot-spots.md](../measurements/hot-spots.md#box-and-metal-2026-12-25)).
  - A shared CI runner with Windows: [Start-up and installed size](#start-up-and-installed-size).

  The times are indicative. TODO(source): the computer of a casting engineer is not known, so nobody has
  measured what the program needs on it. Do not read these numbers as a guarantee for your PC.
- **Models.** The models were generated boxes, spheres, plates and cylinders, not real castings
  (real castings are not in the repository). A real casting with a more irregular surface can
  behave differently ([project-io.md](../measurements/project-io.md#machine-and-caveats)).
- **"Voxel"** is one cell of the grid the analysis lays over the model; a smaller voxel spacing
  means more voxels. "Cells" are all cells of the grid including the padding around the model;
  "inside voxels", or "voxels in the metal", are those inside the solid. See [getting-started.md](getting-started.md) for
  choosing the spacing.

Contents: [Largest sizes reached](#largest-sizes-reached),
[The desktop app: how long it blocks](#the-desktop-app-how-long-it-blocks),
[Analysis and the project file](#analysis-and-the-project-file),
[Hot spots and feeding zones](#hot-spots-and-feeding-zones),
[Start-up and installed size](#start-up-and-installed-size),
[What was not measured](#what-was-not-measured).

## Largest sizes reached

| What | Largest size measured | Memory seen | Source |
| --- | --- | --- | --- |
| Mesh, in the desktop app | 786 432 triangles (second run; the first run stopped at 196 608 triangles, and 49 152 triangles stayed within the 1.5 GB budget of that run) | peak of the whole test process 3899 MiB at 786 432 triangles; in the first run 2.1 GiB at 196 608, 1.2 GiB at 49 152 | [gui-interactions.md](../measurements/gui-interactions.md#largest-sizes-reached) |
| Distance field, in the desktop app | 6 080 760 cells (spacing 0.8 mm) | peak of the test process 1500 MiB | [gui-interactions.md](../measurements/gui-interactions.md#largest-sizes-reached) |
| Distance field, `mrf analyze` | 57 512 456 voxels (grid 386 x 386 x 386, spacing 0.521 mm, sphere in a 200 mm box; 2026-12-11, Linux) | 1378 MiB peak of `mrf analyze` | [project-io.md](../measurements/project-io.md#mrf-analyze-peak-memory-on-main-2026-12-11-linux) |
| Distance field, project save | 17 173 512 voxels (grid 258 x 258 x 258, spacing 0.781 mm, sphere in a 200 mm box) | 126 MiB peak of the save | [project-io.md](../measurements/project-io.md#measured-sphere-200-mm-box) |
| Hot spot step | 3.0 x 10^7 inside voxels (plain block); 1.0 x 10^7 for tilted shapes; 8.1 x 10^7 cells of the box (thin turned housing) | added by the step, median: 1101 MiB for the block, 1343 MiB for the housing (Linux, 2026-12-25) | [hot-spots.md](../measurements/hot-spots.md#box-and-metal-2026-12-25) |

The 10^7 cells of the target range were **not** reached in the desktop app test. The largest
combination of mesh and field that was run is 196 608 triangles with 6 080 760 cells (peak
2.2 GiB); 786 432 triangles with 6.08 M cells was not run (memory)
([gui-interactions.md](../measurements/gui-interactions.md#largest-sizes-reached)). The target
casting of the plan (1000 x 800 x 600 mm at 1 mm, 4.8 x 10^8 voxels) is far above everything
measured: see the extrapolation under
[Analysis and the project file](#analysis-and-the-project-file).

The rows of the distance field are from before analysis version 5 (2026-12-24). The exact distance
to the surface used since then takes longer, above all for a model with many triangles; these rows
were not measured again.

## The desktop app: how long it blocks

The test measures the longest stretch in which the window processed no events during one action
(`blocked_s`). The work that runs in the background thread is not counted. Median of 3 runs, in
seconds. In the first run (2026-12-07, the first two tables) none of the values reached 1 s. The
second run (2026-12-08, the third table) does reach and exceed 1 s: importing a model and opening
a project at 786 432 triangles, and at 196 608 triangles with a 6 080 760-cell field
([gui-interactions.md](../measurements/gui-interactions.md#how-to-read-it)).

First run. Triangles grow, field fixed (spacing 3 mm, 129 168 cells)
([gui-interactions.md](../measurements/gui-interactions.md#result-1-triangles-grow-field-fixed-spacing-3-mm-129-168-cells)):

| Triangles | Import STL | Open project | Start analysis | Peak MiB |
| ---: | ---: | ---: | ---: | ---: |
| 192 | 0.077 | 0.045 | 0.098 | 892 |
| 3 072 | 0.053 | 0.066 | 0.087 | 886 |
| 49 152 | 0.205 | 0.222 | 0.095 | 1180 |
| 196 608 | 0.727 | 0.711 | 0.121 | 2117 (over the 1.5 GB budget) |

Importing a model and opening a project grow with the number of triangles, because both draw the
surface in the 3D view. Field grows, mesh fixed (192 triangles)
([gui-interactions.md](../measurements/gui-interactions.md#result-2-field-grows-mesh-fixed-192-triangles)):

| Spacing mm | Cells | Start analysis (blocked) | Show stored field (blocked) | Peak MiB |
| ---: | ---: | ---: | ---: | ---: |
| 3.0 | 129 168 | 0.098 | 0.044 | 892 |
| 1.5 | 957 168 | 0.082 | 0.042 | 1016 |
| 1.0 | 3 131 808 | 0.159 | 0.082 | 1273 |
| 0.8 | 6 080 760 | 0.218 | 0.127 | 1500 |

The analysis itself runs in the background, so the window stays usable. Its total wall time:
0.4 to 0.5 s at 129 k cells, 0.8 to 0.9 s at 957 k, 1.8 to 2.0 s at 3.1 M and 2.9 to 3.2 s at
6.1 M cells ([gui-interactions.md](../measurements/gui-interactions.md#result-2-field-grows-mesh-fixed-192-triangles)).
The median blocked time of saving was 0.016 to 0.020 s and of exporting a report 0.011 to 0.018 s
in every row of both tables of the first run.

Second run: 786 k triangles, and mesh and field together. Same tool and conditions, but the machine
was busier (total CPU 100 % and 22 `python.exe` processes at the start), so the times are
indicative and probably pessimistic
([gui-interactions.md](../measurements/gui-interactions.md#result-3-786-k-triangles-and-mesh-and-field-together-g11-2026-12-08)):

| Triangles | Cells | Import STL | Open project | Start analysis | Show stored field | Peak MiB |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 196 608 | 129 168 | 0.753 | 0.874 | 0.139 | 0.046 | 2017 |
| 786 432 | 129 168 | **3.842** | **3.473** | 0.521 | 0.068 | 3899 |
| 192 | 6 080 760 | 0.096 | 0.069 | 0.231 | 0.159 | 1751 |
| 196 608 | 6 080 760 | **1.076** | **1.028** | 0.246 | 0.165 | 2278 |

Bold: median above 1 s. The 196 608-triangle row with 129 168 cells differs from the first run (0.727 / 0.711 s)
because the machine was busier. The median blocked time of saving was 0.020 to 0.031 s and of
exporting a report 0.016 to 0.022 s in every row. Wall time of the whole interaction (background
work included), 786 432 triangles: import 12.2 to 13.9 s, open project 11.8 to 13.3 s,
analysis 17 to 19.6 s. At 6.08 M cells with 196 608 triangles: analysis 8.6 to 9.1 s. The measurement page
profiles where the blocked time goes
([gui-interactions.md](../measurements/gui-interactions.md#where-the-time-goes-cprofile)).

Not measured: 786 432 triangles together with 6.08 M cells, rotating or zooming the 3D view, real
castings, and the 3D view in offscreen mode
([gui-interactions.md](../measurements/gui-interactions.md#result-3-786-k-triangles-and-mesh-and-field-together-g11-2026-12-08),
[gui-interactions.md](../measurements/gui-interactions.md#not-measured)).

## Analysis and the project file

Sphere in a 200 mm box, `mrf` commands, each in a fresh process. Time in seconds and peak memory of
the whole process in MiB ([project-io.md](../measurements/project-io.md#measured-sphere-200-mm-box)):

| Edge voxels | Voxels | `mrf analyze` | Save project | Load project | `mrf report` |
| ---: | ---: | --- | --- | --- | --- |
| 128 | 2 197 000 | 2.01 s / 471 | 0.048 s / 96 | 0.009 s / 95 | 0.068 s / 96 |
| 192 | 7 301 384 | 3.72 s / 771 | 0.208 s / 105 | 0.036 s / 103 | 0.091 s / 102 |
| 256 | 17 173 512 | 6.13 s / 1282 | 0.496 s / 126 | 0.067 s / 117 | 0.136 s / 118 |

These were measured on 2026-12-07 on Windows, before #378. The `mrf analyze` peaks are history:
on `main` of 2026-12-11 (Linux) they were 413, 495 and 668 MiB at 128, 192 and 256 edge voxels
([project-io.md](../measurements/project-io.md#mrf-analyze-peak-memory-on-main-2026-12-11-linux)).

Size of the stored distance field (`.npz`) for the same spheres, measured on 2026-12-29 (Linux):
below 0.1 MiB at 32 edge voxels, 1.9 MiB at 128, 7.9 MiB at 192 and 20.1 MiB at 256 (1.23 bytes per voxel
at 256)
([project-io.md](../measurements/project-io.md#size-of-the-stored-field-with-the-exact-distance-2026-12-29-linux)).
Before analysis version 5 (2026-12-24) it was smaller, for example 12.1 MiB at 256. **A sphere
compresses better than a real casting will, so do not read these file sizes as a forecast.** The
bound that does not depend on the shape is the raw field, 4 bytes per voxel
([project-io.md](../measurements/project-io.md#machine-and-caveats)).

### The 2 GiB project limit

A project may hold at most 2 GiB of uncompressed content. The limit is measured on the
distance-field file as stored, and the other files of the project count too
([project-io.md](../measurements/project-io.md#what-counts-against-the-limit)). For the plan's
casting size (1000 x 800 x 600 mm, one padding layer per side) the raw float32 field would be
([project-io.md](../measurements/project-io.md#does-a-field-of-the-target-size-reach-the-limit)):

| Voxel mm | Voxels | Raw float32 GiB | Share of the 2 GiB limit |
| ---: | ---: | ---: | ---: |
| 2 | 6.09 x 10^7 | 0.23 | 0.11 |
| 1.5 | 1.44 x 10^8 | 0.54 | 0.27 |
| 1 | 4.84 x 10^8 | 1.80 | 0.90 |
| 0.9 | 6.64 x 10^8 | 2.47 | 1.24 |

The stored file is compressed, so it is smaller than the raw size. For that box, even a perfectly
packed raw field no longer fits below a voxel size of about 0.966 mm. If the limit is reached,
the app and `mrf analyze` say so and the result is lost; see
[the troubleshooting entry](troubleshooting.md#the-analysis-finished-but-its-result-is-too-large-to-store).
The limit is not raised by the app.

### Memory for very large grids is an extrapolation

The measurement page states that memory, not file size, is the harder limit. These figures are
**linear extrapolations** from the largest measured sizes; the target size was not run (it is above
the grid limit below) ([project-io.md](../measurements/project-io.md#does-a-field-of-the-target-size-reach-the-limit)):

- `mrf analyze`: measured on 2026-12-11 on `main` (Linux, sphere model; see
  [the measurement](../measurements/project-io.md#mrf-analyze-peak-memory-on-main-2026-12-11-linux)),
  the peak memory grows by about 18.4 bytes per voxel between 7.3 and 17.2 million voxels and by
  about 18.5 bytes per voxel between 33.4 and 57.5 million voxels (1378 MiB peak at 57.5 million).
  Extrapolated linearly from the two largest sizes, that is roughly 9.3 GB (8.7 GiB) at 4.84 x 10^8 voxels.
  Earlier figure, kept as history: about 54 bytes per voxel (roughly 27 GB at 4.84 x 10^8 voxels),
  measured on 2026-12-07, before #378 changed the memory use of the analysis.
- Showing a stored field: about 14 bytes per voxel on top of the loaded project, so roughly
  6.9 GB at 4.84 x 10^8 voxels.

The program also refuses a grid of more than 100 million cells
([troubleshooting.md](troubleshooting.md#analysis), `max_cells=100000000`); a spacing that
would exceed it stops the analysis with an error before the field is computed.

## Hot spots and feeding zones

The step runs in the desktop app (**Analysis > Find hot spots**) and in the `mrf hot-spots`
command ([cli.md](../cli.md#mrf-hot-spots)). From 5 x 10^6 voxels in the metal, or from 2 x 10^7
cells in the whole box around the solid, the app first asks whether to continue, with a time range
and a memory estimate taken from measurements
([hot-spots-and-feeding-zones.md](hot-spots-and-feeding-zones.md#in-the-desktop-app)).
Time of the step with the distance field already in memory and the memory the step added, medians
of 3 runs on one Linux computer (2026-12-25). The shapes are fictitious, and the table shows some of
the rows ([hot-spots.md](../measurements/hot-spots.md#box-and-metal-2026-12-25) has all):

| Shape | Voxels in the metal | Cells of the box | Time s | Added MiB | Estimate MiB |
| --- | ---: | ---: | ---: | ---: | ---: |
| block | 1 021 650 | 1 086 264 | 0.65 | 45 | 60 |
| block | 10 091 250 | 10 385 704 | 5.07 | 350 | 582 |
| block | 30 163 104 | 30 772 444 | 14.76 | 1101 | 1736 |
| tilted plate | 5 023 517 | 21 917 348 | 8.59 | 390 | 577 |
| tilted plate | 10 022 951 | 43 506 960 | 17.07 | 815 | 1148 |
| tilted cylinder | 5 037 498 | 22 365 200 | 8.34 | 420 | 586 |
| thin housing, turned | 1 574 253 | 42 427 212 | 17.14 | 693 | 791 |
| thin housing, turned | 3 006 773 | 80 760 966 | 30.33 | 1343 | 1507 |
| plate with 80 bosses, 8 332 triangles | 5 015 329 | 47 368 776 | 24.12 | 799 | 1014 |
| the same plate, 1 290 432 triangles | 5 029 102 | 47 368 776 | 81.59 | 575 | 1015 |

- The memory follows two counts, the cells of the box and the voxels in the metal. A thin or turned
  casting fills little of its box, so it needs far more memory than its metal alone suggests.
- "Estimate" in the table is for the step in one process: 18 bytes per cell of the box plus 42 bytes
  per voxel in the metal. The app runs the step in a child process, which needs memory of its own, so
  its question gives an estimate for the window and the child together: 164 MiB plus 36 bytes per cell
  plus 19 bytes per voxel
  ([measurement](../measurements/hot-spots.md#the-window-and-its-child-process-2026-12-28)). No
  measured run needed more; another run or computer can.
- The time range in the question is 2.9 to 35.9 s, measured in the window from the click to the
  result in the panel
  ([measurement](../measurements/hot-spots.md#times-of-the-step-after-2977-and-2982-2026-12-29)): the
  shapes with at least 5 x 10^6 voxels in the metal or 2 x 10^7 cells. With at most 8 332 triangles the
  longest was 29 s.
- A model with many triangles takes longer, but less so than in the table, which is older: on
  2026-12-29 and on a faster computer the plate took 19 to 20 s with 8 332 triangles and 27 to 34 s
  with 1 290 432.
- The convergence check at h/2 (the whole check: grids and distance fields at h and h/2, the hot
  spots on both, the comparison) was measured in the same way. The app asks from 625 000 voxels
  in the metal or 2.5 x 10^6 cells of the box, both at h. The question gives 6.3 to 52.3 s,
  measured in the window from 1.0 x 10^6 voxels at h with at most 8 332 triangles, on four threads and on
  one; the command gives 5.0 to 41.4 s, measured in one process. In one process the plate with
  1 290 432 triangles took longer, 46.5 s, at only 638 611 voxels at h (30.4 s later, on a
  faster computer). The memory estimate of
  the app is 149 MiB plus 338 bytes per cell of the box plus 461 bytes per voxel in the metal, both at
  h, again for the window and its child process. `mrf hot-spots --convergence` runs the check in its
  own process and gives 250 bytes per cell plus 543 bytes per voxel.
- Of the shapes measured for the check, only the block went above 1.0 x 10^6 voxels at h, up to
  3.0 x 10^6. Beyond the measured sizes the figures are an extrapolation.
- The step loads the stored distance field and imports the model again first, so a run of
  `mrf hot-spots` takes longer than the step alone. That extra time was not measured.

## Start-up and installed size

Measured on a shared CI runner, not on a PC of a user
([sprint0-installer.md](../measurements/sprint0-installer.md#update-2026-12-06-run-47698315088)):

- Installed app, `mrfoundry.exe --smoke-test` (start, window, one analysis, exit): 4.17 s in the
  run of 2026-12-06 on a CI runner without a GPU
  ([sprint0-installer.md](../measurements/sprint0-installer.md#update-2026-12-06-run-47698315088)).
  Times there vary from run to run.
- Installed size in that run: the onedir bundle 708 MB in 1775 files and the setup program
  163.5 MB (same section). A later change left out 24 unused Qt files
  ([update of 2026-12-07](../measurements/sprint0-installer.md#update-2026-12-07-unused-qt-modules-left-out-run-47724330991));
  see that section for what it changed.
- TODO(source): start-up on an ordinary office PC (hard disk or SSD, cold and warm start) is an
  open item of that page.

## What was not measured

- Any PC like the one a casting engineer uses (TODO(source), see the first paragraph).
- Real casting models, and models larger than the sizes above, in the app and in `mrf`.
- Rotating and zooming the 3D view.
- The convergence check at h/2 beyond 3 x 10^6 inside voxels at h (every shape but the plain block
  beyond 10^6) or 9.7 x 10^6 cells at h, the feeding routes of
  [hot-spots-and-feeding-zones.md](hot-spots-and-feeding-zones.md) beyond the one-zone and
  three-zone shapes of the measurement, and the current hot spot step and check on Windows. The
  check itself was measured, see above.

If something is slow or stops with an error, see [troubleshooting.md](troubleshooting.md).
