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
- **Detected hardware**: what the installed app detects on the machine. `mrf.exe` is in the
  install folder (by default `%LOCALAPPDATA%\Programs\mrFOUNDRY Cast Design`, or
  `C:\Program Files\mrFOUNDRY Cast Design` for an all-users install) and is not on `PATH`. Open
  Command Prompt or PowerShell in that folder and run
  `.\mrf.exe hardware --json > "$env:USERPROFILE\hardware.json"` (PowerShell) or
  `.\mrf.exe hardware --json > "%USERPROFILE%\hardware.json"` (Command Prompt), so the file
  lands in a folder you can write to. The output spans several lines, so do not paste it into
  the table: attach the file to the release under a name that says which machine it is from
  and write that name in the cell. The output is one JSON object with four top-level keys
  (sizes in bytes, `null` for a value the operating system does not report); see
  [docs/cli.md, mrf hardware](../cli.md#mrf-hardware) for the details:
  - `cpu`: `logical_cores`, `physical_cores`, `processor_groups` and `efficiency_classes`. The
    last two are reported on Windows only (`null` elsewhere); `efficiency_classes` is a list
    with one object (`efficiency_class`, `physical_cores`, `logical_cores`) per class.
  - `memory`: `total_bytes`, `available_bytes` and `commit_limit_bytes`.
  - `opencl_devices`: one object per OpenCL device (`name`, `vendor`, `device_type`,
    `global_memory_bytes`, `max_allocation_bytes`, `compute_units`, `fp64`). The list is empty
    when no OpenCL runtime or device is found, and also when the OpenCL calls fail; `notes`
    then says why.
  - `notes`: the detection calls that failed, in plain text; an empty list when everything was
    read.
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
- **No OpenCL runtime**: a machine where no OpenCL driver (ICD) is installed. The app uses
  OpenCL only to detect and list devices (`mrf hardware`), not for any computation. This row
  checks that the app still installs and passes the smoke test on such a machine, and that
  `mrf hardware --json` reports an empty `opencl_devices` list there, with no OpenCL entry in
  `notes`.

A row that cannot be filled for a release (no such machine available) says so in the Machine
cell, for example `AMD GPU: not tested, no machine`. Do not leave it out.

## What CI covers and what it cannot

Checked against `.github/workflows/` on 2026-12-22 (commit `a12748f`):

- Every job runs on GitHub-hosted runners (`ubuntu-latest` or `windows-latest`). No workflow uses
  a self-hosted runner or a GPU runner, so no CI job has a GPU or a vendor GPU driver.
- `build-windows.yml` builds the bundle and the setup on `windows-latest` and runs the smoke test
  four ways: without `QT_OPENGL`, with `QT_OPENGL=software`, with a downloaded current Mesa
  llvmpipe (test only, not shipped; skipped when the Mesa download fails, which does not fail the
  job), and after a silent install of the setup. `release.yml` calls it for a release. The runner
  has no GPU driver, so without `QT_OPENGL` Qt falls back to the bundled `opengl32sw.dll` (an old
  Mesa llvmpipe with OpenGL 3.0, below the 3.2 that the 3D view needs). The first two runs and the
  run of the installed app therefore use the same renderer and skip the 3D view; only the run with
  the downloaded Mesa renders it. So CI checks that the app starts and falls back without a usable
  OpenGL, and usually that the 3D view renders on software OpenGL; it never renders on a GPU.
- The test workflows (`ci.yml` and `geometry.yml` on `ubuntu-latest` and `windows-latest`, the
  others on `ubuntu-latest`) run without a GPU as well.
- On Linux, `ci.yml` installs PoCL (a CPU OpenCL runtime) after the tests and fails unless
  `mrf hardware --json` lists a CPU OpenCL device. The behavior without a runtime is asserted only
  with fake sources: the tests before the install run the real detection but do not check its
  device list.
- CI does not check: rendering on an NVIDIA, AMD or Intel GPU and its driver, a machine with only
  an integrated GPU, OpenCL with a GPU driver, OpenCL detection results on Windows (no job installs
  a runtime there or checks the device list), or the detected-hardware output on real hardware.
  That is what the table above records.
