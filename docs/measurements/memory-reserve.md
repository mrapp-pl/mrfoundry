# Memory the app and the system need during a computation (method)

A future memory budget for heavy computations is "physical memory minus a reserve" for the desktop app and the
operating system. The reserve must come from a measurement (AGENTS.md rule 2), not from a guess. This page describes how
`tools/measure_app_memory.py` measures what the reserve has to cover.

**This page gives no reserve value and no measured result.** The Windows measurement and the constant come later, in
separate issues; the constant goes to `data/constants/` in a `numeric-review` PR, with this measurement as its source.

## What the tool does

The tool starts three processes besides itself, so that each number belongs to one of them:

1. **Preparation.** It writes the demo model and creates a `.mrcast` project from it with `mrf import`. The default model
   is the T4 placeholder of `tools/make_placeholder_models.py` (the ribbed plate, 0.6 x 0.4 x 0.07 m and 0.009 m³ by
   `mrf info`). Of the demo models the repository can generate (the T1 and T4 placeholders and the T0 solids of
   `tools/make_t0_models.py`), it has the largest bounding box and volume, and the size of the part is what sets the
   analysis grid at a given voxel size. The T0 sphere has more triangles (5120 against 188), but at these counts the
   triangles are not what costs memory. `--model PATH` measures an STL or STEP file of your own instead (`--unit` for
   STL, default mm).
2. **The app.** A child process starts the desktop app's main window the way `tools/bench_gui.py` does
   (`mrfoundry.app.main.create_main_window`, in English, with its own settings file; the app's start-up logging is not
   set up), shows it, then opens the project and shows the model in the 3D view. It keeps processing Qt events until
   the end. A message box (for example the one that says a project cannot be opened) does not wait for a click: the
   tool stops with an `error:` line that gives its text.
   - On Linux without `DISPLAY` and `WAYLAND_DISPLAY`, the app uses Qt's `offscreen` platform unless `QT_QPA_PLATFORM`
     is set.
   - The 3D view is built only where OpenGL works (as in `tools/bench_gui.py`). The output says whether it was
     (`view_3d`). A measurement without the view leaves out the memory of VTK's rendering, so it is not the one to use
     for the reserve. On Linux without a screen, run the tool under `xvfb-run -a` (with Mesa installed) to get the view.
3. **A dummy background job.** A second child allocates `--job-mib` MiB (default 256), writes one byte to every page so
   the memory is really used, and holds it while the tool samples. It is a separate process so that its memory does not
   count in the app's peak.

The tool samples the system's committed memory three times: when the app has started and shows its window with no
project, when the project is open and shown, and while the dummy job holds its memory. At the end the app reports its own
peak working set.

Committed memory is system-wide: every other program changes it too. Close other programs and run the tool on an otherwise
idle machine, and run it more than once. In a container, `/proc/meminfo` shows the values of the machine, not the
container's memory limit, so measure on the machine itself.

## Commands

Linux (from the repository root):

```bash
uv sync --all-packages --locked
# With a screen, or with the offscreen platform (no 3D view):
uv run python tools/measure_app_memory.py --out memory-linux.md
# Without a screen but with the 3D view (needs xvfb and Mesa):
xvfb-run -a -s "-screen 0 1280x1024x24" uv run python tools/measure_app_memory.py --out memory-linux.md
```

Windows (PowerShell, from the repository root):

```powershell
uv sync --all-packages --locked
uv run python tools/measure_app_memory.py --out memory-windows.md
# The same table as JSON:
uv run python tools/measure_app_memory.py --out memory-windows.json
```

Options: `--model PATH` (STL or STEP), `--unit` (STL unit, default mm), `--job-mib N` (size of the dummy job, MiB),
`--timeout-s S` (time limit of each step, default 300 s, at most 1073741 s), `--out PATH` (`.md` or `.json`).

The tool prints one Markdown table on stdout and writes it to `--out` as Markdown (`.md`) or JSON (`.json`). Exit codes:
0 when the table was written, 1 when the measurement failed (one `error:` line on stderr; also when `--out` cannot be
written at the end; when the stderr of a failed child process does not end with an `error:` line, for example because Qt
cannot load its platform plugin, its last lines follow, indented), 2 for a bad argument such as an `--out` in a folder
that does not exist, a `--model` that is not an STL or STEP file or an unknown `--unit` (one `error:` line after the
usage, checked before anything runs). The tool runs on Linux and Windows only.

## What each column and row means

Above the table the tool lists the context of the run: `platform` (`sys.platform`), `qt_platform` (the Qt platform the app
ran on, for example `windows`, `xcb` or `offscreen`), `view_3d` (whether the 3D view was built and shown), `model` (the
file name) and `model_triangle_count` (the triangles of the surface the app shows).

The table has the columns `quantity` (the row name), `bytes` (the value as read), `MiB` (the same value divided by
1 048 576, rounded to 0.1) and `meaning`. Every value is read from the operating system, except `job_requested_bytes`,
which is the size asked with `--job-mib`.

| Row | Linux source | Windows source | Meaning |
|---|---|---|---|
| `physical_memory_bytes` | `MemTotal` in `/proc/meminfo` | `PhysicalTotal` x `PageSize` of `GetPerformanceInfo` | The physical memory the operating system can use (a little less than the installed RAM). |
| `app_peak_working_set_bytes` | `VmHWM` in the app process's `/proc/self/status` | `PeakWorkingSetSize` of `GetProcessMemoryInfo` in the app process | The most physical memory the app process used at any time in the run: start, open, 3D view, and the time the job ran. |
| `committed_before_open_bytes` | `Committed_AS` in `/proc/meminfo` | `CommitTotal` x `PageSize` (the commit charge) | Memory the whole system has committed with the app started and no project open. |
| `committed_project_open_bytes` | as above | as above | The same with the project open and the model shown. |
| `committed_during_job_bytes` | as above | as above | The same while the dummy job holds its memory. The rise over the previous row is the job: its touched memory plus its own interpreter. |
| `job_requested_bytes` | `--job-mib` x 1 048 576 | as on Linux | The memory the dummy job allocates and touches. |
| `job_peak_working_set_bytes` | `VmHWM` of the job process | `PeakWorkingSetSize` of the job process | The peak of the job process; it is at least `job_requested_bytes` when the job really used its memory. |

Notes on reading the rows:

- The working set (Windows) and the resident set (Linux) count physical pages in use; committed memory counts what the
  system has promised to back with RAM or the page file. A reserve for "physical memory minus a reserve" has to cover
  the app's peak working set and what the rest of the system keeps in use; the committed rows show how much of the
  machine was already promised before the job started.
- On Linux, `Committed_AS` counts memory that is promised but may never be used (overcommit), so it can be larger than
  what the processes really use. The Windows commit charge does not overcommit.
- The app's peak working set covers the whole process: the interpreter, Qt, VTK, OCP and the model.
