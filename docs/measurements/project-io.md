# Project I/O with large distance fields (`.mrcast`)

Measurement of saving, loading and reporting a `.mrcast` project that holds a distance field, and of how close a field of the target casting size comes to the 2 GiB limit of `DEFAULT_MAX_UNCOMPRESSED_BYTES` (`packages/mrf-project/src/mrfoundry/project/archive.py`). Nothing in the packages was changed; the limit is unchanged.

Tool: `tools/bench_project_io.py` (run it yourself, see its docstring). Measured on 2026-12-07 at commit `11bd4be` (main) plus the tool.

## Machine and caveats

- Windows 11, AMD Ryzen 5 4600H (6 cores, 12 threads), 15.4 GB RAM, Python via `uv run`.
- **Other agents were running on the machine** and free memory varied between 0.3 and 3.9 GB during the session, so timings are **indicative**, not benchmark-grade. Largest field measured: 17.2 million voxels, to keep the peak memory of every child process below about 1.3 GB.
- Each phase ran in a fresh child process; "peak" is the peak working set of that whole process (interpreter and libraries included, about 92 MiB baseline). Time is the median of 3 runs (the `analyze` phase ran once per size, because it stores the field). The 64 row is from a single run.
- The field is produced by the existing workflow (`mrf import` of an STL of a T0 icosphere, 200 mm bounding box, then `mrf analyze --spacing-mm`), so the file is exactly what the app writes.
- **The sphere is a favorable case for compression** (large smooth interior, much of the box is zeros). A real casting fills less of its box, with a more irregular surface. Do not read the `.npz` sizes below as a forecast for a real casting. The bound that does not depend on the shape is the raw field: 4 bytes per voxel.

## What counts against the limit

`save_project` sums the bytes of the members it writes (`project.json`, `provenance.json`, `input/`, `cad/`, `results/`) **before** compression, and `load_project` checks the declared and the actual size of each member in the same way. The field member is the `.npz` that `mrf-workflow` already deflated, so the limit applies to the size of the `.npz` (not to the raw array, and not to the outer `.mrcast` file, which deflates it a second time and comes out 8 to 16 % smaller in the table below). The `.npz` is at most about the raw float32 size, so 4 bytes per voxel is an upper bound.

## Measured: sphere, 200 mm box

| edge voxels | voxel mm | grid | voxels | `.npz` MiB | `.mrcast` MiB | `.npz` B/voxel |
|---:|---:|---|---:|---:|---:|---:|
| 32 | 6.25 | 34^3 | 39 304 | < 0.1 | 0.1 | 0.191 |
| 64 | 3.12 | 66^3 | 287 496 | 0.1 | 0.1 | 0.251 |
| 128 | 1.56 | 130^3 | 2 197 000 | 1.0 | 0.9 | 0.474 |
| 192 | 1.04 | 194^3 | 7 301 384 | 4.4 | 3.8 | 0.638 |
| 256 | 0.781 | 258^3 | 17 173 512 | 12.1 | 10.2 | 0.738 |

The compression ratio falls as the grid grows (more distinct distance values), so the `.npz` grows faster than linearly in the voxel count here. It does not settle within the sizes I could measure.

Time (seconds) and peak memory of the whole child process (MiB):

| edge voxels | analyze s / MiB | save s / MiB | load s / MiB | field (rebuild for display) s / MiB | `mrf report` s / MiB | `mrf info` s / MiB |
|---:|---|---|---|---|---|---|
| 128 | 2.01 / 471 | 0.048 / 96 | 0.009 / 95 | 0.031 / 125 | 0.068 / 96 | 1.25 / 281 |
| 192 | 3.72 / 771 | 0.208 / 105 | 0.036 / 103 | 0.128 / 197 | 0.091 / 102 | 1.58 / 284 |
| 256 | 6.13 / 1282 | 0.496 / 126 | 0.067 / 117 | 0.287 / 336 | 0.136 / 118 | 1.20 / 292 |

- `analyze` is `mrf analyze` end to end (grid, distance transform, results file, project save).
- `save` is `save_project` alone on the loaded project (the child loaded it first; the peak after loading was 117 MiB at 256, so saving added about 9 MiB).
- `field` is `load_distance_field` after loading (what the app does to show a stored field): float32 array, float64 copy and the boolean mask.
- `mrf report` does not touch the field values: its time follows the load time. `mrf info` is dominated by importing the stored STL again (1.2 to 1.6 s, about 280 MiB, independent of the field).

### Re-measured after #377 and #378 (2026-12-08, Windows)

The same sizes were re-run on 2026-12-08. The raw files were committed together with the Windows hot spot runs of
[hot-spots.md](hot-spots.md#windows-same-code-under-load-separate-not-mixed-with-the-cloud-tables) (commit 3f189d5;
those runs were on `origin/main` at e829606, on a Windows machine shared with other agents), and the pull request that
added them names the same machine and commit for these. The files themselves record no machine or commit. Treat the
times as indicative. Raw outputs:
[`bench_pio_measure_b377.json`](data/after-377-378-2026-12-08/bench_pio_measure_b377.json) (128) and
[`bench_pio_measure_b377b.json`](data/after-377-378-2026-12-08/bench_pio_measure_b377b.json) (192 and 256). The exact
command line and the `--repeat` count were not recorded with these files; `analyze` ran once per size; for the other
phases the tool stores the median time and the highest peak of their runs (`seconds` and `peak_bytes` in the JSON). Peaks
are of the whole child process.
The tables above stay as measured on 2026-12-07; this section only reports the new numbers.

| edge voxels | voxels | `.npz` bytes | `.mrcast` bytes | analyze s / MiB | save s / MiB | load s / MiB | field s / MiB | `mrf report` s / MiB | `mrf info` s / MiB |
|---:|---:|---:|---:|---|---|---|---|---|---|
| 128 | 2 197 000 | 1 041 381 | 958 562 | 2.29 / 325 | 0.056 / 97 | 0.010 / 96 | 0.041 / 126 | 0.133 / 97 | 1.93 / 282 |
| 192 | 7 301 384 | 4 656 303 | 3 976 790 | 4.24 / 413 | 0.217 / 107 | 0.033 / 103 | 0.135 / 197 | 0.173 / 104 | 1.94 / 286 |
| 256 | 17 173 512 | 12 677 371 | 10 709 907 | 7.64 / 581 | 0.533 / 127 | 0.081 / 118 | 0.442 / 336 | 0.357 / 119 | 2.58 / 293 |

- The `mrf analyze` peak of the whole process fell from 471, 771 and 1282 MiB to 325, 413 and 581 MiB.
- The `.npz` sizes are 0.99, 4.44 and 12.09 MiB, against 1.0, 4.4 and 12.1 MiB on 2026-12-07.

## `mrf analyze` peak memory on `main` (2026-12-11, Linux)

A new measurement of the peak memory (max RSS) of `mrf analyze` on `main`, after #377 and #378. The files of the Windows re-run above (`bench_pio_measure_b377*.json`) already give an analyze peak after #378, but the files themselves record no machine, commit or command line (the pull request that added them names `e829606` on a Windows machine shared with other agents). So this run was made again, with the machine, commit and commands recorded.

- **Date and commit:** 2026-12-11 (07:17 UTC start), `c9ac2db` (`origin/main`), nothing changed in the packages.
- **Machine:** Linux cloud container, Ubuntu 24.04.5 LTS, kernel 6.18.44, Intel Xeon Processor @ 2.30GHz (4 CPUs, 1 thread per core), 16 087 MiB RAM (15 653 MiB available before the run), no swap; Python 3.13.18, NumPy 2.5.5, SciPy 1.18.1. This session started no other job during the measurement (the test runs of the change started after it), and at the start the process list held only the session's own processes; free memory was recorded once, before the runs, not per size. Recorded in [`machine.txt`](data/analyze-memory-2026-12-11/machine.txt).
- **Model:** the T0 sphere of the measurement above (200 mm bounding box, STL written by `_build_project` of `tools/bench_project_io.py`, then `mrf import`). No customer file.
- **Method:** [`measure_analyze_maxrss.sh`](data/analyze-memory-2026-12-11/measure_analyze_maxrss.sh) rebuilds the project before every run, starts `.venv/bin/mrf analyze <project> --spacing-mm <200/edge>` from a minimal system Python, and reads the max RSS of that process with `os.wait4` (`ru_maxrss`). 3 runs per size; the table gives the median. The runs of one size differed by less than 0.5 %. The time includes the start of the interpreter and the imports (about 1.7 s more than the `analyze` phase of the bench tool). The script does not record the grid; the voxel counts are those of the same edge sizes in `bench_project_io.json` ((edge + 2)^3).
- **Commands** (from the repository root; [`command.txt`](data/analyze-memory-2026-12-11/command.txt)):

  ```
  uv run python tools/bench_project_io.py --edge-voxels 128 192 256 320 384 --repeat 3 --out docs/measurements/data/analyze-memory-2026-12-11/bench_project_io.json 2>&1 | grep -v UV_NATIVE_TLS | tee docs/measurements/data/analyze-memory-2026-12-11/bench_project_io.log
  bash docs/measurements/data/analyze-memory-2026-12-11/measure_analyze_maxrss.sh 3 128 192 256 320 384 > docs/measurements/data/analyze-memory-2026-12-11/analyze_maxrss.jsonl
  ```

- **Raw output:** [`analyze_maxrss.jsonl`](data/analyze-memory-2026-12-11/analyze_maxrss.jsonl) (the table below), [`bench_project_io.json`](data/analyze-memory-2026-12-11/bench_project_io.json) and [`bench_project_io.log`](data/analyze-memory-2026-12-11/bench_project_io.log) (cross-check).

| edge voxels | voxels | `mrf analyze` max RSS MiB (median of 3) | bytes per voxel (whole process) | wall s incl. start-up (median) |
|---:|---:|---:|---:|---:|
| 128 | 2 197 000 | 412.9 | 197.1 | 3.43 |
| 192 | 7 301 384 | 495.0 | 71.1 | 4.31 |
| 256 | 17 173 512 | 668.4 | 40.8 | 6.46 |
| 320 | 33 386 248 | 952.2 | 29.9 | 11.40 |
| 384 | 57 512 456 | 1378.4 | 25.1 | 17.12 |

Growth of the peak between neighboring sizes (difference of the peaks divided by the difference of the voxel counts): 16.9 B/voxel (128 to 192), **18.4 B/voxel (192 to 256, the 7.3 to 17.2 million voxel range of the earlier figure)**, 18.4 B/voxel (256 to 320) and 18.5 B/voxel (320 to 384).

- **Before analysis version 5.** This run used the distance to the nearest outside voxel center. The exact distance to the surface used since 2026-12-24 takes longer; the run was not repeated.
- **The earlier figure no longer holds.** Over the same range (7.3 to 17.2 million voxels) the peak now grows by 18.4 B/voxel, against 54 B/voxel measured on 2026-12-07 at `11bd4be` on Windows (before #378). That is 66 % lower, far outside ±10 %. The Windows re-run of 2026-12-08 above gives 17.8 B/voxel over the same range, close to this run.
- The whole-process value per voxel (fourth column) is not the growth: it includes a fixed part (interpreter, libraries; about 365 MiB, the intercept of the linear growth above 7.3 million voxels; the whole peak at the smallest size is 413 MiB), so it falls with size.
- **Cross-check:** the `analyze` phase of `tools/bench_project_io.py` in the same session gave peaks within 0.4 % of the table (414.5, 496.3, 669.5, 951.9 and 1380.8 MiB). On Linux at `c9ac2db` the other phases of that tool were not usable for memory: their `baseline_peak_bytes` grew with the size (from 372 to 425 MiB) and equaled `peak_bytes` in most of them. The max RSS of the child process started from the peak of the parent process of the tool, so a phase that used less memory than the parent reported the parent's peak. (Linux carries the high-water RSS of the parent into the `ru_maxrss` of the child at exec.) The `analyze` peaks lie above that value and agree with the separate script, so they are not affected. Since #897 (`9d60ad1`, 2026-12-12) the tool reads the child's own `VmHWM` from `/proc/self/status` on Linux instead of `ru_maxrss`; a single re-run on Linux at `4eef165` (`--edge-voxels 16 64 --repeat 1`, not recorded; a second run shifted the values by a few tenths of a MiB) gave a baseline of 106.5 to 106.8 MiB for every phase at both sizes, and the phases other than `analyze` reported their own peaks (save, load and field 107.1 to 111.1 MiB, report 111.9 to 112.1 MiB, info 367.6 to 367.8 MiB).

## Size of the stored field with the exact distance (2026-12-29, Linux)

Since analysis version 5 (2026-12-24) the field holds the exact distance to the surface instead of the distance to the nearest outside voxel center. The file sizes above are from before that, so the sizes were measured again (issue #3064). The times and the peaks in the raw file come from one run per phase and are not used here.

- **Date and commit:** 2026-12-29, `6530d490` (`origin/main`, analysis version 6), nothing changed in the packages.
- **Machine:** Linux cloud container, Ubuntu 24.04.5 LTS, kernel 6.18.44, Intel Xeon Processor @ 2.30GHz (4 cores), 16 087 MiB RAM; Python 3.13.18, NumPy 2.5.5, SciPy 1.18.1.
- **Model:** the T0 sphere of the tool, 5120 triangles, 200 mm bounding box, as in the tables above.
- **Command** (from the repository root): `uv run python tools/bench_project_io.py --edge-voxels 32 64 128 192 256 --repeat 1 --out docs/measurements/data/stored-field-2026-12-29/bench_project_io.json`
- **Raw output:** [`bench_project_io.json`](data/stored-field-2026-12-29/bench_project_io.json)

| edge voxels | voxels | `.npz` bytes | `.npz` MiB | `.npz` B/voxel | `.mrcast` bytes | `.npz` MiB on 2026-12-07 |
|---:|---:|---:|---:|---:|---:|---:|
| 32 | 39 304 | 17 789 | < 0.1 | 0.453 | 90 725 | < 0.1 |
| 64 | 287 496 | 178 886 | 0.2 | 0.622 | 216 136 | 0.1 |
| 128 | 2 197 000 | 1 947 895 | 1.9 | 0.887 | 1 577 537 | 1.0 |
| 192 | 7 301 384 | 8 236 428 | 7.9 | 1.128 | 6 406 261 | 4.4 |
| 256 | 17 173 512 | 21 100 855 | 20.1 | 1.229 | 16 266 346 | 12.1 |

At 256 edge voxels the file is 1.7 times as large as before. It is still 3.3 times smaller than the raw field (4 bytes per voxel), and the bytes per voxel still grow with the grid.

## Measured: incompressible content (worst case for size)

`mrf` never writes an incompressible field, but this is the worst case for the limit and for the time. A random-bytes blob stands in for a `results/*.npz` of that size, written with `save_project` and read with `load_project` (`--blob-mib`; the small project of the child was loaded first, so the peaks include about 420 MiB of baseline).

| blob MiB | `.mrcast` bytes | save s | peak after save MiB | load s |
|---:|---:|---:|---:|---:|
| 128 | 134 259 800 | 4.69 | 657 | 0.38 |
| 384 | 402 777 143 | 14.23 | 1425 | 1.04 |

Saving costs about 27 MiB/s (deflate of data that does not compress), and the peak grew by about 3.2 bytes per byte of content between the two sizes. Load was fast (about 370 MiB/s); I did not isolate its peak (it did not exceed the save peak in the same process).

## Does a field of the target size reach the limit?

PLAN.md:81 quotes 4.8 x 10^8 voxels for 1000 x 800 x 600 mm at 1 mm. With the grid layout of the code (one padding layer per side) that is 1002 x 802 x 602 = 483 769 608 voxels:

| voxel mm | voxels | raw float32 GiB | share of the 2 GiB limit |
|---:|---:|---:|---:|
| 2 | 6.09 x 10^7 | 0.23 | 0.11 |
| 1.5 | 1.44 x 10^8 | 0.54 | 0.27 |
| 1 | 4.84 x 10^8 | 1.80 | 0.90 |
| 0.9 | 6.64 x 10^8 | 2.47 | 1.24 |

- **Raw float32 at 1 mm is 1.80 GiB, 90 % of the limit.** The stored `.npz` is deflated, so in practice it is smaller; a field of that size only reaches the limit if it is nearly incompressible, **or** if the voxel size is below about **0.966 mm** (this box; computed by `finest_voxel_mm_under_limit`), where even a perfectly packed raw field no longer fits. Other members (the input STL, `cad/` STEP solids) count too and leave less room.
- The limit is therefore **reachable but not at the 1 mm target size for a normally compressible field**. It is reached by a finer grid (below about 0.97 mm for that box) or by a field that compresses badly. For this measurement the sphere reached 0.74 B/voxel at 17 million voxels (5.4x smaller than raw) (1.23 B/voxel and 3.3x with the exact distance, see [above](#size-of-the-stored-field-with-the-exact-distance-2026-12-29-linux)) but the ratio was still falling, so I do not extrapolate it to 4.8 x 10^8 voxels.
- **Memory is the harder limit, not the file size** (extrapolation, linear from the two largest measured sizes; not run: the 15.4 GB Windows machine had too little memory for the old figure, and `mrf analyze` refuses a grid of more than 100 million cells, `max_cells`):
  - `mrf analyze` (grid, transform, field): about 18.5 bytes of peak per voxel between the two largest sizes of the [measurement of 2026-12-11](#mrf-analyze-peak-memory-on-main-2026-12-11-linux) (33.4 and 57.5 million voxels; 18.4 B/voxel between 7.3 and 17.2 million voxels), so roughly 9.3 GB (10^9 bytes; 8.7 GiB) at 4.84 x 10^8 voxels (extrapolation: 1378 MiB (1445 MB) measured at 57.5 million voxels plus 18.5 B/voxel for the remaining voxels). That is still above the 8 GB figure of ADR 0001 for the grid and transform alone.
    History: the figure here until 2026-12-11 was about 54 bytes per voxel between 7.3 and 17.2 million voxels, so roughly 27 GB at 4.84 x 10^8 voxels, measured on 2026-12-07 on Windows at `11bd4be`, before #378 bounded the memory of the analysis.
  - Showing a stored field (`load_distance_field`): about 14 bytes per voxel (float32 + float64 copy + mask, as the code does), so roughly 6.9 GB at 4.84 x 10^8 voxels on top of the loaded project.
  - Saving or loading the file itself: about 3 times the size of the stored field in peak (blob measurement), so up to about 5 to 6 GiB at the 1.8 GiB bound, and about 70 s to save at 27 MiB/s. This also reflects that `load_project` reads the whole archive into memory (the NIT of review #149).

## What the user sees if the limit is reached (limit not changed)

Reproduced by `uv run python tools/bench_project_io.py --limit-demo`, which lowers the default limit of `save_project` to 64 KiB in one child process only and runs `mrf analyze` on a small project. Output re-run on 2026-12-07 on `main` after #227 (the first version of this section, written before #227, showed a bare `error: project content is 262449 bytes uncompressed, over the limit of 65536 bytes`):

```
error: the analysis finished, but its result is too large to store in the project file: the project content would be 0.3 MB, over the limit of 0.1 MB (the project file is unchanged); use a coarser voxel spacing (--spacing-mm), or --no-field to store no distance field
```

Exit code 1; the project file is unchanged (the check runs before any file is written, the project had 0 analyses afterwards). Observations:

- **CLI:** `mrf analyze` / `mrf run` compute the whole field first (the expensive part) and only then fail when storing; the analysis result is lost. Since #227 the message says that the analysis finished, gives sizes in MB (10^6 bytes) and names the remedy (`AnalysisTooLargeToStoreError` in `distance_analysis.py`).
- **GUI (from reading the code on `main`, not run):** the failure reaches `on_analysis_failed` in `main_window_analysis.py`, which for `AnalysisTooLargeToStoreError` shows the warning dialog "Analysis could not be stored" with the text "The analysis finished, but its result is too large to store in the project file: the project would hold {size} MB, over the limit of {limit} MB. The project file is unchanged and the result is lost." and the advice to use a coarser analysis resolution. For `ProjectReplacedError` (the project file on disk holds another casting model than the one shown in the window) it shows the warning dialog "Analysis not run" with the text "The project file now holds another casting model than the one shown, so the analysis was not stored. Reopen the project, then analyze again." All other failures still show "Analysis failed". A project that is already over the limit on disk (written with a different limit) fails on opening with "Cannot open project" and the `expands to N bytes, over the limit` message.
- Question Q8 (raise the limit, move fields to `results.h5`, or keep only the last field) is a format decision and is not decided here. This measurement says: at the 1 mm target the raw field is 1.8 GiB, close to the limit; the memory needed to compute and display it is the larger obstacle.

## Reproduce

```
uv run python tools/bench_project_io.py --edge-voxels 128 192 256 --repeat 3 --min-free-gb 3
uv run python tools/bench_project_io.py --blob-mib 128 384
uv run python tools/bench_project_io.py --limit-demo
```

The `mrf analyze` max RSS of 2026-12-11 on Linux (one fresh process per run, see [above](#mrf-analyze-peak-memory-on-main-2026-12-11-linux)):

```
bash docs/measurements/data/analyze-memory-2026-12-11/measure_analyze_maxrss.sh 3 128 192 256 320 384
```

Check free memory before each large size (the tool skips a size when `--min-free-gb` is not free, on Windows). The large sizes are not part of CI; the test (`tools/tests/test_bench_project_io.py`) runs one 8-voxel case.
