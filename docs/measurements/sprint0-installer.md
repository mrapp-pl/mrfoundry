# Sprint 0: Windows installer measurements

Measured by the `Build Windows` workflow ([`.github/workflows/build-windows.yml`](../../.github/workflows/build-windows.yml)),
run [47388081974](https://github.com/mrapp-pl/mrfoundry/actions/runs/47388081974) (job
[145233721848](https://github.com/mrapp-pl/mrfoundry/actions/runs/47388081974/job/145233721848)),
commit `acf8797`, 2026-12-04: the app with OCP (OpenCASCADE) and `mrfoundry.cad` in the
bundle, and a smoke test that also runs the M0 path (analysis of the demo solid and a STEP
round trip). Earlier runs, kept below for comparison:

- run [47382483489](https://github.com/mrapp-pl/mrfoundry/actions/runs/47382483489) (job
  [145213982492](https://github.com/mrapp-pl/mrfoundry/actions/runs/47382483489/job/145213982492)),
  commit `e9a203a`: with SciPy (the distance-field preview), without OCP;
- run [47331477846](https://github.com/mrapp-pl/mrfoundry/actions/runs/47331477846) (job
  [145035922264](https://github.com/mrapp-pl/mrfoundry/actions/runs/47331477846/job/145035922264)),
  commit `1bbc21f`: the first measurement, without SciPy and OCP.

All three ran on the same day. How the build works: [installer/README.md](../../installer/README.md).

## Environment

- GitHub-hosted `windows-latest` runner: Windows Server 2025 (10.0.26100), no GPU.
- Python 3.13.17, PySide6 6.12.1, VTK 9.7.2, pyvista 0.49.3, SciPy 1.18.1,
  `cadquery-ocp-novtk` 8.0.1.1.0, PyInstaller 6.22.3 (versions from `uv.lock`). Inno Setup 6
  was already installed on the runner image.
- App version `0.0.0`.

## Sizes

| Item | With OCP (`acf8797`) | With SciPy (`e9a203a`) | First run (`1bbc21f`) |
| --- | --- | --- | --- |
| Onedir bundle `dist/mrfoundry/` | 689.4 MB, 1682 files | 522.4 MB, 1601 files | 443.1 MB, 1493 files |
| Setup `.exe` (Inno Setup, LZMA2 max, solid) | 146.3 MB | 117.5 MB | 95.7 MB |
| CI artifact: onedir bundle (zip) | 234.1 MB | 187.6 MB | 161.1 MB |

Largest parts of the onedir bundle (`_internal/`) with OCP: `vtk.libs` 201.1 MB, `PySide6`
103.7 MB, `OCP` 103.0 MB, `cadquery_ocp_novtk.libs` 64.0 MB, `scipy` 46.5 MB, `vtkmodules`
42.9 MB, `numpy.libs` 20.2 MB, `scipy.libs` 19.3 MB, `matplotlib` 13.7 MB (pyvista needs it),
`PIL` 12.9 MB, `numpy` 6.1 MB, `pydantic_core` 5.5 MB.

Size growth from OCP: compared with the SciPy run, the onedir bundle grew by 167.0 MB
(+32 %) and 81 files, which is exactly `OCP` (103.0 MB) plus `cadquery_ocp_novtk.libs`
(64.0 MB, the OpenCASCADE libraries); the setup `.exe` grew by 28.8 MB (+25 %) and the zipped
CI artifact by 46.5 MB. OCP is now the third largest part of the bundle. Before that, SciPy
(`mrfoundry.mesh` needs it) added 65.8 MB to the onedir bundle and 21.8 MB to the setup
`.exe`. The owner accepted both increases. Since the first run the setup `.exe` has grown
from 95.7 MB to 146.3 MB.

For comparison, the same spec on Linux (sanity check in a dev container, not CI) gives a
1227 MB onedir bundle with OCP (756 MB with SciPy, without OCP): the Linux VTK, Qt and
OpenCASCADE wheels are larger.

## Start-up time

Wall-clock time of `mrfoundry.exe --smoke-test`, from process start to exit, measured by the
workflow around the process. A run covers: Python and library start-up, OpenGL check, main
window built and shown, one frame rendered (or the render skipped), switch to Polish, window
closed; since `acf8797` also the analysis of the demo solid and the STEP round trip (see
below), so the times of that run include about 0.75 s of work the earlier runs did not do.

| Run | OpenGL found by the app | 3D view | With OCP (`acf8797`) | With SciPy (`e9a203a`) | First run (`1bbc21f`) |
| --- | --- | --- | --- | --- | --- |
| Bundle, first start (cold file cache) | 3.0, Mesa 11.2.2 llvmpipe (Qt's fallback `opengl32sw.dll`) | skipped | 4.95 s | 3.74 s | 2.56 s |
| Bundle, second start | same | skipped | 3.83 s | 2.82 s | 2.16 s |
| Bundle, `QT_OPENGL=software` | same | skipped | 3.71 s | 2.82 s | 2.05 s |
| Bundle + Mesa 26.3.1 llvmpipe `opengl32.dll` next to the exe | 4.6 core, llvmpipe | frame rendered (1024 x 634 px; first run 1024 x 666 px) | 5.34 s | 4.37 s | 3.55 s |
| Installed by the setup `.exe` (silent, per user) | 3.0, Mesa 11.2.2 llvmpipe | skipped | 4.12 s | 3.08 s | 2.84 s |

Inside the process (smoke test log of the run with OCP), the window is shown 0.17 to 0.20 s
after the modules are imported on a warm start and 0.94 s on the first start; with Mesa
llvmpipe, building the 3D view and rendering the first frame take about 1.6 s. Most of the
3.7 to 5.3 s is therefore loading Python, Qt, VTK, NumPy, SciPy and OCP. Times on a shared
CI runner vary between runs, so the differences between the runs are only a rough measure of
what the larger bundle costs.

## M0 path in the bundle

From the smoke test logs of the run with OCP (`acf8797`); every bundled run logged both
lines, which the workflow requires:

| Run | Analysis of the demo solid (grid + distance field) | STEP write + read back (OCP) |
| --- | --- | --- |
| Bundle, first start | 0.017 s | 0.772 s |
| Bundle, second start | 0.013 s | 0.714 s |
| Bundle, `QT_OPENGL=software` | 0.014 s | 0.711 s |
| Bundle + Mesa llvmpipe | 0.014 s | 0.721 s |
| Installed by the setup `.exe` | 0.016 s | 0.761 s |

The analysis gives the same result in every run: grid 17 x 12 x 13 cells (852 inside),
spacing 8.000 x 8.000 x 8.182 mm, max distance 24.545 mm, no warnings. The STEP round trip
writes a 19321-byte STEP file, reads it back with a relative volume change of 3.9e-15 and,
through the `mrf-cad` STEP reader entry point, gets a 156-triangle surface mesh. The STEP time
includes loading the OpenCASCADE libraries on first use. (These runs predate ADR 0008: the
smoke test now reads the file back through `mrfoundry.workflow.import_casting_model`, and the
entry point is gone.)

Other times in the job with OCP: PyInstaller build 155.7 s, Inno Setup build 138.7 s, silent
install 20.1 s (with SciPy: 150.7 s, 108.5 s and 15.6 s; first run: 104.9 s, 80.4 s and
15.1 s).

## Findings

- The runner has no GPU driver. Qt then falls back on its own to `opengl32sw.dll`, which
  PySide6 ships and the bundle contains; it is an old Mesa (11.2.2) that gives only OpenGL
  3.0, below VTK's 3.2. The app detects this before creating the 3D view (a first attempt that
  asked VTK instead of Qt crashed with an access violation), opens the window with a message
  in place of the 3D view and exits the smoke test with 0.
- With a current Mesa llvmpipe (`opengl32.dll` 26.3.1 from mesa-dist-win, test only) the 3D
  view renders. Replacing PySide6's `opengl32sw.dll` in the bundle with a current Mesa build
  would give users without a GPU driver a working, slow 3D view. That is a packaging decision
  (extra size, a third-party binary to track) for a new ADR; it is not done here.
- The workflow downloads the latest mesa-dist-win release for the test, so the Mesa version
  in that row can change between runs; the job summary records the archive name.

## Still to check on a real Windows PC

CI cannot show these; they need a person at a Windows 10/11 PC:

- SmartScreen: the setup `.exe` and `mrfoundry.exe` are not code-signed. Expect the "Windows
  protected your PC" prompt on first run of a downloaded setup; record what the user sees and
  whether "Run anyway" is offered. Code signing (certificate type, cost) is open.
- Microsoft Defender: whether real-time protection flags or slows the unsigned PyInstaller
  bootloader, and the first-start time with a cold Defender cache (the 5.0 s above is a CI
  runner, probably with scanning tuned differently).
- A PC without a GPU driver (for example a fresh install with only the Microsoft Basic
  Display Adapter, or a virtual machine without 3D acceleration): the window must open with
  the "3D view is not available" message, in English and Polish, and nothing may crash.
- A PC with a GPU driver: the 3D view renders and rotates, and start-up time on an ordinary
  office PC (HDD versus SSD, cold and warm start).
- Install for all users (administrator) versus per user, the Start menu entry, the optional
  desktop icon, uninstall leaving no files behind, and an upgrade over an older version
  (same `AppId`).
- High-DPI scaling (125 %, 150 %) and a Polish Windows locale (the app picks Polish by
  default).
