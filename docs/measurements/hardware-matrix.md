# Hardware test matrix for releases

CI cannot check the app on a real GPU (see [What CI covers](#what-ci-covers-and-what-it-cannot)),
so before a release someone runs the installed app on real Windows machines and records the
result here: one table per release, one row per machine. Copy the template below, fill in every
cell, and link the table from the release notes.

## How to fill in a row

- **Windows version**: edition, version and build, as `winver` shows them (for example
  `Windows 11 Pro 24H2, build 26100.2605`).
- **CPU** and **RAM**: model and installed memory, as Settings > System > About shows them.
- **GPU and driver version**: every GPU of the machine (integrated and discrete) with its
  driver version, as Device Manager > Display adapters > Properties > Driver shows them.
- **Detected hardware**: what the installed app detects on the machine. Open a command prompt
  in the install folder (`mrf.exe` is there and is not on `PATH`), run `mrf hardware --json`,
  and paste its output in the cell, or save it to a file (for example
  `mrf hardware --json > hardware.json`), attach the file to the release and write its name in
  the cell. The output is one JSON object with four top-level keys:
  - `cpu`: `logical_cores`, `physical_cores`, `processor_groups` and `efficiency_classes` (on
    Windows the cores of each efficiency class, `null` elsewhere).
  - `memory`: `total_bytes`, `available_bytes` and `commit_limit_bytes`, in bytes.
  - `opencl_devices`: one object per OpenCL device (`name`, `vendor`, `device_type`,
    `global_memory_bytes`, `max_allocation_bytes`, `compute_units`, `fp64`); an empty list when
    no OpenCL runtime or device is found.
  - `notes`: the detection calls that failed, in plain text; an empty list when everything was
    read.

  A value the operating system does not report is `null`.
- **Smoke test**: run the smoke test of the installed app as
  [installer/README.md, Smoke test](../../installer/README.md#smoke-test) describes, and write
  the last line of its log (`PASSED`, or the `FAILED: ...` line) and the `OpenGL:` line (with
  the OpenGL vendor, renderer and version lines if the log has them, or the `3D view SKIPPED`
  line if it has that). Attach the full log to the release. Make sure the environment variable
  `MRF_APP_DISABLE_3D_VIEW` is not set, or the 3D view is skipped even on a working GPU.
- **Tested by, date**: who ran it and when.

## Template

Release: `vX.Y.Z`, commit `<sha>`, setup file `<name of the setup .exe>`.

| Machine | Windows version | CPU | RAM | GPU and driver version | Detected hardware (`mrf hardware --json`) | Smoke test (result line, OpenGL line) | Tested by, date |
| --- | --- | --- | --- | --- | --- | --- | --- |
| NVIDIA GPU | | | | | | | |
| AMD GPU | | | | | | | |
| Intel GPU | | | | | | | |
| Integrated GPU only | | | | | | | |
| No OpenCL runtime | | | | | | | |

Notes on the rows:

- **NVIDIA GPU**, **AMD GPU**, **Intel GPU**: a machine whose main display adapter is a GPU of
  that vendor, with the vendor's own driver installed (not the Microsoft Basic Display Adapter).
  An Intel Arc card or an Intel integrated GPU both count for the Intel row; say which.
- **Integrated GPU only**: a machine with no discrete GPU at all (for example a laptop or an
  office PC that has only the GPU inside the CPU).
- **No OpenCL runtime**: a machine where no OpenCL driver (ICD) is installed. The app on `main`
  does not use OpenCL yet (2026-12-16); this row checks that it still installs and passes the
  smoke test on such a machine.

A row that cannot be filled for a release (no such machine available) says so in the Machine
cell, for example `AMD GPU: not tested, no machine`. Do not leave it out.

## What CI covers and what it cannot

Checked against `.github/workflows/` on 2026-12-16 (commit `ca60b01`):

- Every job runs on GitHub-hosted runners (`ubuntu-latest` or `windows-latest`). No workflow uses
  a self-hosted runner or a GPU runner, so no CI job has a GPU or a vendor GPU driver.
- `build-windows.yml` builds the bundle and the setup on `windows-latest` and runs the smoke test
  four ways: with the runner's own OpenGL (no GPU driver), with `QT_OPENGL=software` (software
  OpenGL only when the bundle has `opengl32sw.dll`), with Mesa's llvmpipe software OpenGL (test
  only, not shipped; skipped when the Mesa download fails, which does not fail the job), and
  after a silent install of the setup. `release.yml` calls it for a release. So CI checks that
  the app starts and falls back without a usable OpenGL, and usually that it passes on software
  OpenGL; it never renders on a GPU.
- The test workflows (`ci.yml` and `geometry.yml` on `ubuntu-latest` and `windows-latest`, the
  others on `ubuntu-latest`) run without a GPU as well.
- CI cannot check: rendering on an NVIDIA, AMD or Intel GPU and its driver, a machine with only an
  integrated GPU, the behavior with or without an OpenCL runtime, or the detected-hardware output
  on real hardware. That is what the table above records.
