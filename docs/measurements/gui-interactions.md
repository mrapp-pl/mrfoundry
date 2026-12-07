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
- Over-1-s values are reported, not alarmed. None of the blocked times below reached 1 s.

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

## Largest sizes reached

- Mesh: 196 608 triangles (peak 2.1 GiB, over the budget; 49 152 triangles within it at 1.2 GiB).
- Field: 6 080 760 cells (about 6.1 x 10^6; peak 1500 MiB, at the budget). **The 10^7 cells of the target range were not
  reached**: the next step would have exceeded ~1.5 GB on this machine. Showing a field at 10^7 cells is therefore
  extrapolated, not measured (the displayed slice is 2D; the blocked time rose from 0.04 s to 0.13 s from 129 k to 6.1 M cells).
- Mesh and field were never combined at their largest sizes.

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
