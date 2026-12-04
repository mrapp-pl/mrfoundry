# Sprint 0: Windows installer measurements

Measured by the `Build Windows` workflow ([`.github/workflows/build-windows.yml`](../../.github/workflows/build-windows.yml)),
run [47382483489](https://github.com/mrapp-pl/mrfoundry/actions/runs/47382483489) (job
[145213982492](https://github.com/mrapp-pl/mrfoundry/actions/runs/47382483489/job/145213982492)),
commit `e9a203a`, 2026-12-04: the app with the distance-field preview (`mrfoundry.mesh`,
`mrfoundry.analysis`), so SciPy is in the bundle. The first measurement, before the preview
and without SciPy, is run
[47331477846](https://github.com/mrapp-pl/mrfoundry/actions/runs/47331477846) (job
[145035922264](https://github.com/mrapp-pl/mrfoundry/actions/runs/47331477846/job/145035922264)),
commit `1bbc21f`, same day; its numbers are kept below for comparison. How the build works:
[installer/README.md](../../installer/README.md).

## Environment

- GitHub-hosted `windows-latest` runner: Windows Server 2025 (10.0.26100), no GPU.
- Python 3.13.17, PySide6 6.12.1, VTK 9.7.2, pyvista 0.49.3, SciPy 1.18.1, PyInstaller 6.22.3
  (versions from `uv.lock`). Inno Setup 6 was already installed on the runner image.
- App version `0.0.0`. OCP (OpenCASCADE) is not in the bundle yet (the app does not import
  `mrfoundry.cad`).

## Sizes

| Item | With SciPy (`e9a203a`) | First run, no SciPy (`1bbc21f`) |
| --- | --- | --- |
| Onedir bundle `dist/mrfoundry/` | 522.4 MB, 1601 files | 443.1 MB, 1493 files |
| Setup `.exe` (Inno Setup, LZMA2 max, solid) | 117.5 MB | 95.7 MB |
| CI artifact: onedir bundle (zip) | 187.6 MB | 161.1 MB |

Largest parts of the onedir bundle (`_internal/`): `vtk.libs` 201.1 MB, `PySide6` 103.7 MB,
`scipy` 46.5 MB, `vtkmodules` 42.9 MB, `numpy.libs` 20.2 MB, `scipy.libs` 19.3 MB,
`matplotlib` 13.7 MB (pyvista needs it), `PIL` 12.9 MB, `numpy` 6.1 MB. Since the first
run the bundle grew by 79.3 MB, of which `scipy` and `scipy.libs` (`mrfoundry.mesh` needs
SciPy) are 65.8 MB, and the setup `.exe` grew by 21.8 MB; the owner accepted this growth.

For comparison, the same spec on Linux (sanity check in a dev container, not CI) gives a
756 MB onedir bundle: the Linux VTK and Qt wheels are larger.

## Start-up time

Wall-clock time of `mrfoundry.exe --smoke-test`, from process start to exit, measured by the
workflow around the process. A run covers: Python and library start-up, OpenGL check, main
window built and shown, one frame rendered (or the render skipped), switch to Polish, window
closed.

| Run | OpenGL found by the app | 3D view | Time with SciPy (`e9a203a`) | First run (`1bbc21f`) |
| --- | --- | --- | --- | --- |
| Bundle, first start (cold file cache) | 3.0, Mesa 11.2.2 llvmpipe (Qt's fallback `opengl32sw.dll`) | skipped | 3.74 s | 2.56 s |
| Bundle, second start | same | skipped | 2.82 s | 2.16 s |
| Bundle, `QT_OPENGL=software` | same | skipped | 2.82 s | 2.05 s |
| Bundle + Mesa 26.3.1 llvmpipe `opengl32.dll` next to the exe | 4.6 core, llvmpipe | frame rendered (1024 x 634 px; first run 1024 x 666 px) | 4.37 s | 3.55 s |
| Installed by the setup `.exe` (silent, per user) | 3.0, Mesa 11.2.2 llvmpipe | skipped | 3.08 s | 2.84 s |

Inside the process (the smoke test log of the run with SciPy), the window is shown 0.17 to
0.19 s after the modules are imported on a warm start and 0.77 s on the first start; with
Mesa llvmpipe, building the 3D view and rendering the first frame take about 1.6 s. Most of
the 3 to 4.4 s is therefore loading Python, Qt, VTK, NumPy and SciPy. Times on a shared CI
runner vary between runs, so the difference to the first run is only a rough measure of
what the larger bundle costs.

Other times in the job with SciPy: PyInstaller build 150.7 s, Inno Setup build 108.5 s,
silent install 15.6 s (first run: 104.9 s, 80.4 s and 15.1 s).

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
  bootloader, and the first-start time with a cold Defender cache (the 3.7 s above is a CI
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
