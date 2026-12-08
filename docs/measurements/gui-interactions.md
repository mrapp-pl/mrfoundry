# GUI-thread blocking on larger models

Measurement of `tools/bench_gui.py` (`--generate K`, `--spacing-mm`), run natively on Windows with the 3D view.
It extends the T0 floor of #175 (156-triangle solids) to larger meshes and fields. Reason: PLAN section 4 and ADR 0001
bring in native code when "a GUI interaction takes longer than 1 s". This page only reports numbers; it decides nothing.

## How to read it

- `blocked_s` is the longest stretch the GUI thread processed no events during one interaction (see the docstring of
  `tools/bench_gui.py`): the larger of the synchronous call and the longest single `processEvents()` while the
  background job ran. The work of the job itself runs in the background thread and is not counted (`total_s` is
  context only).
- Each cell is **median [min-max] over 3 runs**, in seconds, in one process per size.
- Models are generated, nothing is committed (rule 7): a watertight box of 200 x 150 x 100 mm (a bench value, not a
  casting), subdivided K times (`12 * 4^K` triangles). The field size is set by `--spacing-mm`, so the triangle count and
  the cell count are varied independently. Cells are the cells of the whole field grid (including padding), read from
  the field that the window shows.
- `show_stored_field` is a synchronous call (`show_stored_analysis(0)`: read the stored `.npz` field, show a 2D slice).
  `start_analysis` is the project analysis (reads the project, computes, stores the field, shows it).
- Over-1-s values are reported, not alarmed. In Results 1 and 2 (first run, 2026-12-07) none of the blocked times
  reached 1 s. Result 3 (second run, 2026-12-08, below) does reach and exceed 1 s.

## Machine and conditions

- Windows 11 Home 10.0.26300, AMD Ryzen 5 4600H (6 cores), 15.4 GB RAM, AMD Radeon iGPU + NVIDIA GTX 1650 Ti
  (which one rendered the view was not checked). Platform `windows`, `view_3d` true, window shown, so the 3D view rendered.
- **The machine was loaded.** Other agents ran tests during the runs: 12 to 16 `python.exe` processes were running
  at the start of each size, free memory 2.0 to 2.9 GB. Timings are therefore **indicative**; the spread between runs is
  real, and the 3-run ranges are the honest statement.
- Peak memory is the peak working set of the whole bench process (`GetProcessMemoryInfo`), which includes Qt, VTK, the
  generated mesh (for K >= 6 the subdivision itself costs memory) and 3 runs. The empty T0 baseline (1 run) peaked at
  654 MiB. Sizes were increased until the peak neared the ~1.5 GB budget.

## Result 1: triangles grow, field fixed (spacing 3 mm, 129 168 cells)

Blocked time, s, median [min-max]:

| Triangles | import STL | open project | start analysis | show stored field | save | export report | peak MiB |
|---:|---|---|---|---|---|---|---:|
| 192 | 0.077 [0.072-0.094] | 0.045 [0.045-0.085] | 0.098 [0.090-0.104] | 0.044 [0.031-0.046] | 0.020 [0.016-0.020] | 0.016 [0.010-0.017] | 892 |
| 3 072 | 0.053 [0.045-0.060] | 0.066 [0.054-0.079] | 0.087 [0.086-0.090] | 0.044 [0.040-0.045] | 0.019 [0.018-0.021] | 0.017 [0.012-0.017] | 886 |
| 49 152 | 0.205 [0.160-0.205] | 0.222 [0.222-0.254] | 0.095 [0.072-0.140] | 0.037 [0.034-0.062] | 0.016 [0.014-0.023] | 0.011 [0.011-0.017] | 1180 |
| 196 608 | 0.727 [0.666-0.801] | 0.711 [0.686-0.872] | 0.121 [0.083-0.134] | 0.043 [0.040-0.051] | 0.018 [0.017-0.022] | 0.014 [0.011-0.017] | 2117 (over budget) |

Import and open project (both fill the 3D view with the surface) grow with the triangle count: about 0.7 s of
blocked GUI thread at 197 k triangles, 3.5x more per 4x triangles from 49 k to 197 k. The 196 608-triangle row exceeded the
1.5 GB budget (peak 2.1 GiB, partly the generator); the next level (786 k) was not run. Free memory was 2.3 GB
beforehand; the run completed without trouble but it is the last size run.

## Result 2: field grows, mesh fixed (192 triangles)

| Spacing mm | Cells | Grid shape | import STL | open project | start analysis | show stored field | save | export report | peak MiB |
|---:|---:|---|---|---|---|---|---|---|---:|
| 3.0 | 129 168 | 69 x 52 x 36 | 0.077 [0.072-0.094] | 0.045 [0.045-0.085] | 0.098 [0.090-0.104] | 0.044 [0.031-0.046] | 0.020 [0.016-0.020] | 0.016 [0.010-0.017] | 892 |
| 1.5 | 957 168 | 136 x 102 x 69 | 0.051 [0.038-0.065] | 0.052 [0.040-0.059] | 0.082 [0.081-0.122] | 0.042 [0.041-0.051] | 0.016 [0.015-0.019] | 0.012 [0.011-0.017] | 1016 |
| 1.0 | 3 131 808 | 202 x 152 x 102 | 0.092 [0.055-0.116] | 0.071 [0.041-0.076] | 0.159 [0.136-0.159] | 0.082 [0.071-0.087] | 0.020 [0.016-0.021] | 0.011 [0.010-0.017] | 1273 |
| 0.8 | 6 080 760 | 252 x 190 x 127 | 0.065 [0.060-0.069] | 0.068 [0.055-0.081] | 0.218 [0.088-0.238] | 0.127 [0.108-0.145] | 0.019 [0.018-0.024] | 0.018 [0.016-0.020] | 1500 |

Wall time of `start_analysis` (background, for context): 0.4 to 0.5 s at 129 k cells, 0.8 to 0.9 s at 957 k, 1.8 to 2.0 s at 3.1 M,
2.9 to 3.2 s at 6.1 M cells. Showing the stored field blocks the GUI about 0.13 s at 6.1 M cells.

## Result 3: 786 k triangles, and mesh and field together (G11, 2026-12-08)

Second run, same tool and conditions as above (native Windows, window shown, 3D view rendered, `QT_QPA_PLATFORM` not
set, `--repeat 3`, one process per row), on the commit of the PR that added this section. Blocked time, s, median
[min-max] of 3 runs:

| Triangles | Cells | import STL | open project | start analysis | show stored field | save | export report | peak MiB |
|---:|---:|---|---|---|---|---|---|---:|
| 196 608 | 129 168 | 0.753 [0.675-0.934] | 0.874 [0.769-0.880] | 0.139 [0.117-0.478] | 0.046 [0.044-0.056] | 0.020 [0.019-0.022] | 0.016 [0.011-0.017] | 2017 |
| **786 432** | 129 168 | **3.842 [3.718-4.182]** | **3.473 [3.117-3.775]** | 0.521 [0.466-0.538] | 0.068 [0.061-0.090] | 0.024 [0.018-0.025] | 0.019 [0.017-0.028] | 3899 |
| 192 | 6 080 760 | 0.096 [0.080-0.164] | 0.069 [0.062-0.132] | 0.231 [0.217-0.270] | 0.159 [0.149-0.162] | 0.024 [0.018-0.028] | 0.022 [0.018-0.022] | 1751 |
| **196 608** | 6 080 760 | **1.076 [0.824-1.110]** | **1.028 [0.918-1.080]** | 0.246 [0.227-0.271] | 0.165 [0.144-0.176] | 0.031 [0.028-0.031] | 0.018 [0.015-0.027] | 2278 |

Bold: median above the 1 s threshold of PLAN section 4. The 196 608-triangle row differs from the one in Result 1
(0.727 / 0.711 s) because the machine was busier this time (see below); 0.75 / 0.87 s here is the same order. Wall time of
the whole interaction (background work included, context only), 786 432 triangles: import 12.2-13.9 s, open project
11.8-13.3 s, analysis 17-19.6 s. At 6.08 M cells with 196 608 triangles: analysis 8.6-9.1 s.

What this says:

- **Blocking is driven by the triangle count, not by the cell count.** Import and open grow about 5x for 4x the triangles
  (0.75 to 3.8 s). Analysis, display of the stored field, save and report stay below 0.55 s everywhere; showing the stored
  field costs 0.16 s at 6.08 M cells (0.05 to 0.07 s at 129 k cells), which does not depend on the mesh.
- A 6.08 M-cell field adds nothing measurable to import and open (0.096 / 0.069 s with 192 triangles); it adds about
  0.3 s to import and open at 196 608 triangles (1.08 / 1.03 s against 0.75 / 0.87 s, ranges overlap, so no more than
  an indication; the field is not shown at that moment, the machine load differs between the processes).
- The 786 432-triangle model together with the 6.08 M-cell field was **not run**: the peak would be above 4 GiB plus the
  field (the 786 k run alone peaked at 3.9 GiB; free memory before it was 4.4 GB). It is unmeasured, not extrapolated here.

### Machine and load during Result 3

- Windows 11 Home 10.0.26300; AMD Ryzen 5 4600H with Radeon Graphics, 6 cores / 12 threads; 15.4 GB RAM (all from
  `Get-CimInstance Win32_Processor`, `Win32_OperatingSystem`, `Win32_ComputerSystem`); AMD Radeon iGPU and NVIDIA GeForce
  GTX 1650 Ti (which rendered the view was not checked). Python 3.13.18.
- **Loaded machine.** At the start: total CPU 100 % (`Win32_PerfFormattedData_PerfOS_Processor`), 22 `python.exe`
  processes (other agents' tests and builds), free memory 5.6 GB; during the runs free memory stayed between 3.6 and 5.2 GB.
  Timings are indicative and probably pessimistic; the 3-run ranges are the honest statement. A quiet machine was not available.

### Where the time goes (cProfile)

`tools/bench_gui.py --repeat 1 --generate K --spacing-mm 3.0 --profile ...` profiles the import and open-project
interactions of one run (both are included in the numbers below, 2 calls each). The profiled run is slower than a
measurement; read the table for the shares, not as timings. **cProfile on Python 3.13 sees the background worker too**
(`sys.monitoring` is process-wide), although the docstring of `tools/bench_gui.py` says it sees only the enabling thread.
So worker functions (W) appear; the GUI-thread part is the subtree of `MainWindow._on_job_succeeded` (G). Both threads
compete for the GIL, so worker numpy work can also stall the GUI. Top functions by cumulative time, harness frames
(`_run_interaction`, `time.sleep`, `processEvents`) left out, cumulative seconds over the 2 calls:

| # | Function | Thread | 196 608 tri | 786 432 tri |
|---:|---|---|---:|---:|
| 1 | `background_jobs.py:289 run` (the job) | W | 4.73 | 15.86 |
| 2 | `model_readers.py:147 read` (STL read + checks) | W | 4.61 | 15.48 |
| 3 | `surface_mesh.py:193 check_surface_mesh` | W | 2.96 | 10.14 |
| 4 | `model_readers.py:174 read` (mesh build) | W | 2.40 | 6.87 |
| 5 | `main_window.py:1897 _on_job_succeeded` | G | 2.10 | 6.21 |
| 6 | `main_window.py:1515 _show_import` | G | 2.03 | 6.17 |
| 7 | `numpy ... unique` | mixed | 1.51 | 5.71 |
| 8 | `model_panel.py:112 info_text` (via `set_result`) | G | 1.51 | 4.59 |
| 9 | `trimesh base.py:695 volume` / `mass_properties` | mixed | 1.12 / 1.08 | 3.16 / 3.03 |
| 10 | `trimesh base.py:1744 is_watertight` | mixed | 1.03 | 3.33 |

Reading: on the GUI thread, `ModelPanel.info_text` alone is 1.5 s of the 2.1 s (72 %) at 197 k triangles and 4.6 s of
6.2 s (74 %) at 786 k. It evaluates `mesh.is_watertight`, `area_m2` and the volume (trimesh `mass_properties`, `merge`
and edge-grouping passes) lazily, on the GUI thread, for a mesh whose import job just finished on the worker. The
remainder of `_on_job_succeeded` is mostly filling the 3D view (VTK `Update`, 0.37 s over 4 calls at 197 k). Thread
attribution of `unique`, `volume` and `is_watertight` is not separated by this profile (they are called from both the
worker and the GUI); the `info_text` subtree is the part that is certainly GUI. The dump and per-run listings were
produced by the commands under Reproduce; they are not committed.

### Conclusion and proposal (no change to `src/` here)

- **Yes, two interactions exceed 1 s of GUI-thread blocking: import and open project, from about 200 k triangles up**
  (0.75-0.87 s at 196 608 triangles on a loaded machine, so just under or over 1 s depending on load; 1.03-1.08 s when the
  field is also large; 3.5-3.8 s at 786 432 triangles). Analysis, stored-field display, save and report do not, at any size
  measured (largest 0.52 s, analysis at 786 k triangles). By PLAN section 4 this is the trigger for native code, but the
  profile shows the cause is **avoidable Python work placed on the GUI thread**, not a missing compiled kernel.
- Proposal, for a separate task: (1) compute the mesh properties the panel shows (watertight flag, area, volume, orientation
  and overlap results) in the import job on the worker and put them in the `ImportResult`, so `info_text` only formats
  numbers (expected to remove about three quarters of the GUI-thread time, from the shares above; to be verified by
  re-running this bench); (2) then re-profile the rest of `_on_job_succeeded`: the VTK build of the surface (decimate or
  build the `vtkPolyData` on the worker, upload only on the GUI thread). Native code is not indicated by these numbers before
  (1) is done. Whether 786 k triangles is a realistic input size is an open question (real castings are not in the repo).
- Not measured here: 786 432 triangles with 6.08 M cells; a quiet machine; STEP at these sizes.

## Largest sizes reached

- Mesh: 786 432 triangles (G11 run, peak 3.9 GiB; the earlier run stopped at 196 608 triangles, 2.1 GiB).
- Field: 6 080 760 cells (about 6.1 x 10^6; peak 1500 MiB, at the budget). **The 10^7 cells of the target range were not
  reached**: the next step would have exceeded ~1.5 GB on this machine. Showing a field at 10^7 cells is therefore
  extrapolated, not measured (the displayed slice is 2D; the blocked time rose from 0.04 s to 0.16 s from 129 k to 6.1 M cells).
- Mesh and field combined: 196 608 triangles with 6 080 760 cells (peak 2.2 GiB). 786 432 triangles with 6.08 M cells was
  not run (memory).

## Not measured

- Real castings (not in the repo, PLAN.md:145), STEP models of larger size (a generated STL is used; STEP import is
  measured only for the T0 solid in the default mode), rotating or zooming the 3D view (render time per frame), and
  offscreen Qt (it does not render the 3D view).

## Reproduce

```
uv run python tools/bench_gui.py --repeat 3 --generate 6 --spacing-mm 3.0 --out result.json
uv run python tools/bench_gui.py --repeat 3 --generate 2 --spacing-mm 0.8 --out result.json
```

Run each size in its own process (the peak is per process) and check free memory first.
