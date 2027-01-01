# Windows installer

The desktop app (`mrf-app`) ships to Windows as a PyInstaller **onedir** bundle wrapped in an
**Inno Setup** installer. CI builds both on pull requests and pushes to `main` that change their
inputs ([`.github/workflows/build-windows.yml`](../.github/workflows/build-windows.yml)).

| File | Purpose |
| --- | --- |
| `mrfoundry.spec` | PyInstaller spec: onedir bundle `dist/mrfoundry/` with `mrfoundry.exe` (GUI, no console) |
| `mrfoundry_app.py` | Entry script of the bundle (same as the `mrf-app` command) |
| `mrf_cli.py` | Entry script of `mrf.exe`, the console tool in the same bundle (same as the `mrf` command; shares `_internal\` with the GUI) |
| `mrfoundry.iss` | Inno Setup 6 script: `dist/installer/mrfoundry-cast-design-<version>-setup.exe` |

## Build

From the repository root, on Windows (PowerShell):

```powershell
uv sync --all-packages --locked --no-dev --group installer
uv run --no-sync python -m mrfoundry.app.translation_build
uv run --no-sync pyinstaller installer/mrfoundry.spec --noconfirm
$p = Start-Process dist\mrfoundry\mrfoundry.exe -ArgumentList '--smoke-test','--smoke-test-log','smoke.log' -Wait -PassThru
Get-Content smoke.log; "exit code: $($p.ExitCode)"
& "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe" /DAppVersion=0.0.0 installer\mrfoundry.iss
```

`mrfoundry.exe` is a GUI program, and PowerShell does not wait for one that is started with a plain
call. `Start-Process -Wait -PassThru` waits for the smoke test, so the log is complete and the exit
code is known. The test passed if the last line of the log ends with `PASSED` and the exit code is 0.

`--no-dev` keeps the `dev` group (pytest, jsonschema, ...) out of the environment, so PyInstaller
cannot bundle it through an optional import; `--no-sync` stops `uv run` from installing it again.

Inno Setup 6 comes from <https://jrsoftware.org/isinfo.php> or `choco install innosetup`.
`ISCC.exe` also takes `/DSourceDir=<onedir>` and `/DOutputDir=<dir>` (paths relative to
`installer/`).

The same PyInstaller command works on Linux (bundle `dist/mrfoundry/mrfoundry`), which is a
quick way to check the spec without Windows; run the bundle's smoke test there under
`xvfb-run -a`. `uv run --no-sync python tools/check_qt_gpl_only.py dist/mrfoundry` checks that
bundle too: it knows the Linux file names (`libQt6Charts.so.6`, `QtCharts.abi3.so`) and the
`PySide6/Qt/` layout of the Linux wheel.

## Bumping the build interpreter

The CI build pins the CPython patch version (`PYTHON_BUILD_VERSION` and `UV_PYTHON` in the
`env:` of `.github/workflows/build-windows.yml`; `.python-version` stays `3.13` for everything
else). It uses the python.org build that the `windows-latest` image provides, and
`UV_PYTHON_DOWNLOADS` is `never` there, so uv does not substitute a downloaded
python-build-standalone interpreter. The step "Check that the bundled interpreter is the pinned
one" requires the FileVersion of `python313.dll` in the bundle to equal the pin, and the pin to
equal `CPYTHON_NOTICES_FOR_PYTHON` in `tools/third_party_licenses.py`.

To bump it (for example when the runner image moves to a newer 3.13.x and the build fails with
"No interpreter found"), in one PR:

1. Read the version the image now provides in the log of a Build Windows run ("Using CPython ...").
2. Re-check the CPython-dependent notices in `tools/third_party_licenses.py` against the new tag
   (`Doc/license.rst`, `PCbuild/get_externals.bat` for libffi, xz and bzip2) and update the
   texts, URLs and pins there, then `CPYTHON_NOTICES_FOR_PYTHON`.
3. Set `PYTHON_BUILD_VERSION` and `UV_PYTHON` to the same version.
4. Update the tests in `tools/tests/test_third_party_licenses.py` that name the old version.

## What the bundle contains

- The app and its dependencies found by PyInstaller's import analysis, with the hooks of
  `pyinstaller-hooks-contrib` for PySide6, VTK and pyvista.
- `mrfoundry/app/i18n/*.qm`: the app's compiled UI translations. They are not committed:
  `pyside6-lrelease` builds them from the `.ts` sources. `uv sync` compiles them (the build
  hook of `mrf-app`, `packages/mrf-app/hatch_build.py`), and the CI builds compile them once
  more with the locked PySide6 before PyInstaller
  (`uv run --no-sync python -m mrfoundry.app.translation_build`). The spec stops when a
  `.qm` file is missing or older than its `.ts` file. The bundle holds no `.ts` file.
  Qt's own translations (`qtbase_*.qm`) come with the PySide6 hook.
- `mrfoundry/app/resources/mrfoundry-<size>.png`: the window icon images. The same images in
  `mrfoundry.ico` are the icon of `mrfoundry.exe` and `mrf.exe` (`icon=` in the spec, which
  also gives `.mrcast` files their icon) and of the setup program (`SetupIconFile` in the
  `.iss` script). All of them are built from the master artwork `mrfoundry.svg` by
  `tools/build_app_icon.py` and committed; after changing the SVG run
  `uv run python tools/build_app_icon.py`. The smoke test fails when the bundle has no icon
  images.
- The `mrf-app` package metadata (the About dialog shows its version).
- `docs/theory/refs.bib`: the public bibliography. `mrfoundry.app.source_keys.refs_bib_path`
  finds it under the bundle's resource root. The app checks the source keys a user enters
  against it, and it is the default `--bib` of `mrf profile check`.
- `docs/user/*.md`, and `docs/user/images` when that folder exists: the offline user guide of
  Help > User guide, found by `mrfoundry.app.help_viewer.user_guide_dir`. The spec stops when
  `docs/user` has no page.
- `mrfoundry/project/build_stamp.json`: the build stamp, written at build time by
  `write_build_stamp` with the commit the bundle is built from. The bundle has no `.git`, so
  `mrfoundry.project.build_identity` reads the build commit of a project's provenance from
  this file. When the commit is not known at build time, the stamp holds none and the
  provenance records it as "unknown".
- The package metadata of `TRACKED_DISTRIBUTIONS` in `tools/check_bundle_tool_versions.py`
  (workspace packages such as `mrf-core`, `mrf-geometry` and `mrf-mesh`, and libraries such as
  `numpy` and `scipy`). The provenance of a project records their versions in `tool_versions`
  through `importlib.metadata.version`, which needs a `*.dist-info` folder for each. That tool
  checks the built bundle for those folders.
- OCP (`cadquery-ocp-novtk`, OpenCASCADE) and `mrfoundry.cad`, for reading and writing STEP.
  The app opens STEP files with the reader of `mrfoundry.cad` (ADR 0008);
  `mrfoundry.app.model_readers` imports that package statically, inside the `read` method of
  its STEP reader. The spec lists it in `hiddenimports` anyway, as a guard, so the
  bundle keeps the STEP reader even if that import moves; the smoke test fails when the STEP
  reader is missing from the bundle.
  The OCP wheel has one extension module and the OpenCASCADE libraries in
  `cadquery_ocp_novtk.libs/`; PyInstaller finds both without a hook and keeps that directory
  name, which the wheel's own loader code expects. No OpenCASCADE data files are needed.
- SciPy: `mrfoundry.mesh` (ADR 0007) needs it.
- `mrfoundry.native` (`mrf-native`), our own C++ extension:
  `_internal\mrfoundry\native\_native.*.pyd`. No app code imports it yet, so the spec lists it in
  `hiddenimports`, and it adds the compiled module to `binaries`, because PyInstaller does not
  find that file in the editable install. The smoke test imports the module and fails when it is
  missing. The libraries compiled into it (nanobind, robin-map) have entries in the third-party
  notices, with the texts in `tools/notices_native.py`. On Windows the Visual C++ runtime is linked
  into the module (`packages/mrf-native/CMakeLists.txt`), so it needs no `MSVCP140.dll` or
  `VCRUNTIME140.dll`; the Universal CRT stays the one of Windows.
  `tools/check_native_module_dlls.py` reads the import table of the module and fails the build
  when it needs a DLL that is neither on the tool's list of Windows DLLs nor in a folder of the
  bundle where Windows looks for it. The smoke test cannot show this, because the CI runner has the
  runtime installed.
- `licenses/` next to the executable (installed to `{app}\licenses\`): `THIRD-PARTY-NOTICES.txt`
  and the license files of the bundled Python packages, and `LICENSE.txt`, a copy of the
  license of mrFOUNDRY. The spec generates the third-party files with
  `tools/third_party_licenses.py` from the metadata of the installed dependencies of `mrf-app`
  (name, version, declared license, home page, and the license files inside each
  package's `.dist-info`); nothing is typed by hand. A package that ships no license file is
  listed with the note "license file not found in package metadata". When a package ships only `LicenseRef-*` files that its declared license does not name (the Qt wheels ship only `LicenseRef-Qt-Commercial.txt`), the entry says so plainly. CI regenerates the
  notices, compares them with the bundle and checks the installed copy. To list them without
  a build: `uv run python tools/third_party_licenses.py build/licenses --check`. The file
  starts with the acknowledgements that bundled licenses require in the documentation
  (FreeType, IJG, Open CASCADE; `DOCUMENTATION_CREDITS`, also in
  [docs/third-party-credits.md](../docs/third-party-credits.md)). `cadquery-ocp-proxy`
  ships no license file; its upstream Apache-2.0 LICENSE comes from `BINDING_PACKAGES` in
  `tools/notices_ocp.py`. A license file that is not text (the OCP wheel has two Word files) is
  listed with its path, size and SHA-256 only; the copy next to the notices file is exact.

Not bundled: the public layer `data/materials` and `data/constants`. In a frozen app
`mrfoundry.app.cli_profile.public_layer` returns `None`. In the installed app, for example:

- `mrf profile check` has no default public layer. Unless both `--public-materials` and
  `--constants-dir` are given (one alone is not enough), it fails with "error: public layer
  not bundled: this installation has no data/materials and data/constants; give both with
  --public-materials and --constants-dir" and exit code 1.
- The alloy dialog offers no alloy. `alloy_offer` in `mrfoundry.app.alloy_dialog` returns
  `AlloyProblem.NO_PUBLIC_MATERIALS`, and the dialog says that the installation has no public
  materials.

Some of the bundled libraries are LGPL-licensed: Qt through PySide6 and shiboken6, `edt`, and
Open CASCADE Technology (OCCT, LGPL 2.1 with OCCT's own exception), which the STEP reader and
writer use. In the install folder they are separate files under `_internal\`, not packed into
`mrfoundry.exe` or `mrf.exe`, so they can be replaced by files of the same name: Qt's DLLs, the
Python extension modules, the Python modules of PySide6 and shiboken6 (`.py` files in
`_internal\PySide6\` and `_internal\shiboken6\`) and OCCT's `TK*.dll` libraries
(`_internal\cadquery_ocp_novtk.libs\`). The OCCT bindings (the `OCP` extension module) also hold
code compiled from OCCT header files. The shiboken6 library (`libshiboken6`) also has some
Python source of its own built in, which is replaced together with that library. The Build
Windows workflow runs `tools/check_bundle_loose_modules.py`, which fails when a PySide6 or
shiboken6 module is in a PYZ archive or one of the `.py` files listed in the tool is missing.
This is a statement of how the bundle is laid out, not a statement of license
terms. mrFOUNDRY itself is under the [PolyForm Noncommercial License 1.0.0](../LICENSE)
(ADR 0002): the setup shows it for acceptance, and the spec copies it to
`licenses\LICENSE.txt`.

Left out on purpose (see `excludes` in the spec): test and type-checking tools (mypy must
stay out: pyvista loads its mypy plugin when it finds mypy), Tk, other Qt bindings and
VTK-m (Viskores) accelerated filters (about 90 MB). The spec also filters files out of the
collected bundle: Qt Virtual Keyboard and Qt Data Visualization (both GPL only; Data
Visualization is not on Qt's licensing page list, its sources say
`LicenseRef-Qt-Commercial OR GPL-3.0-only`, see `tools/check_qt_gpl_only.py`; qtpy imports it
at start-up only inside `contextlib.suppress`, the app does not use it), the stray OpenSSL DLLs,
the UCRT copies, and
the Qt modules and plugins the app never loads on Windows (`UNUSED_QT`: Qt Quick, QML, PDF,
Network with its TLS plugins, image format and SVG icon plugins, Direct2D). That last list
comes from a measurement of the DLLs loaded by the running app (the spec comment says which
paths); CI fails if any of those files is back in the bundle or if a loaded Qt file is missing.
Before using a new Qt feature (for example JPEG images or networking), take its files off the
list.

## Upgrade, file association and command line

- **Upgrade:** `[InstallDelete]` removes `{app}\_internal` and `{app}\licenses` as the first
  step of an installation into a folder that already holds mrFOUNDRY (`Check: IsPreviousInstall`:
  `mrfoundry.exe` is there), so files of a previous version do not stay behind. In any other
  folder, e.g. one of another program, nothing is deleted (CI checks that a foreign
  `_internal\keep.txt` survives). Nothing else in the install folder is deleted.
- **`.mrcast` association:** written under `Software\Classes` with root `HKA`: `HKCU` in the
  default per-user install (no administrator rights), `HKLM` when the user picks an all-users
  install (CI installs with `/ALLUSERS` into a temp folder and checks the `HKLM` entries and
  their removal on uninstall). The `Applications\mrfoundry.exe` key is removed on uninstall
  too (`uninsdeletekey`; it survived before, found by CI run 47733530535).
  `ChangesAssociations=yes` refreshes Explorer. The open command is
  `mrfoundry.exe "%1"`; the app opens a `.mrcast` path given on its command line.
- **`mrf.exe`:** the command-line tool (`mrf --help`), a console executable in the same folder.
  It is not added to `PATH`.

CI checks all of this in the "[installer checks]" steps of the Windows workflow.

## What uninstall removes and what stays

The uninstaller removes what Inno Setup installed (the install folder contents, shortcuts, the
Uninstall entry and the `.mrcast` association) and, by decision of 2026-12-07, the per-user data
the app writes at run time (table below): the application folder in `%LOCALAPPDATA%` (log and Qt
shader cache) and the application's `QSettings` key in `HKCU`. Stays: files of the user in the
install folder (as with an upgrade, CI checks this) and the user's projects (`.mrcast` files),
which live wherever the user saved them and are never touched.

How: `[UninstallDelete]` has `Type: filesandordirs` for
`{localappdata}\mrapp\mrFOUNDRY Cast Design`
(<https://jrsoftware.org/ishelp/topic_uninstalldeletesection.htm>; `{localappdata}`:
<https://jrsoftware.org/ishelp/topic_consts.htm>), and `[Registry]` has an entry with
`Root: HKCU`, `Flags: uninsdeletekey` for `Software\mrapp\mrFOUNDRY Cast Design`
(<https://jrsoftware.org/ishelp/topic_registrysection.htm>; the flag is for keys private to the
application). `HKCU`, not `HKA`, because `QSettings` always writes to `HKCU`. The shared parent
folder `%LOCALAPPDATA%\mrapp` and parent key `HKCU\Software\mrapp` are not touched, so other mrapp
software keeps its data (an empty `mrapp` folder or key may remain). Because the key entry creates
the (empty) key at install, the uninstaller can delete it. `tools/tests/test_installer_uninstall_cleanup.py`
checks the entries and CI checks the removal ("[installer checks] uninstall").

Limitation: only the data of the user who runs the uninstaller is removed (`{localappdata}` and
`HKCU` are that user's). After an all-users install, data of other Windows users stays. If the
uninstaller is elevated as a different administrator account, that account's profile is used
instead (not tested).

The app (and Qt) write three per-user things at run time (code references are in
`packages/mrf-app/src/mrfoundry/app/`):

| What | Path (Windows, per-user) | Where it comes from |
| --- | --- | --- |
| Log file `mrfoundry.log` plus rotated copies `mrfoundry.log.1` to `.3` | `%LOCALAPPDATA%\mrapp\mrFOUNDRY Cast Design\` (`C:\Users\<USER>\AppData\Local\mrapp\mrFOUNDRY Cast Design`) | Folder: `QStandardPaths.AppLocalDataLocation` (`default_log_folder()` in `main.py`, passed to `setup_logging()` by `main()`), with organization `mrapp` (`ORGANIZATION_NAME` in `main.py`) and application name `mrFOUNDRY Cast Design` (`APP_NAME` in `main_window.py`), both set by `configure_application()` in `main.py`. File name: `LOG_FILE_NAME` in `logging_setup.py`; rotation: `_MAX_LOG_BYTES` and `_BACKUP_COUNT`, used by `configure_file_logging()` in `logging_setup.py` |
| Settings (UI language, key `ui/language`; recent projects, key `files/recent_projects`; foundry profile folder, key `profile/directory`; window size, position and maximized state, key `window/geometry`; dock layout, key `window/state`; computation settings, keys `compute/threads` and `compute/memory_budget_bytes`) | registry key `HKEY_CURRENT_USER\Software\mrapp\mrFOUNDRY Cast Design` (the key `ui/language` is the value `language` under the subkey `ui`; the key `files/recent_projects` is the value `recent_projects` under the subkey `files`; the key `profile/directory` is the value `directory` under the subkey `profile`; the key `window/geometry` is the value `geometry` under the subkey `window`; the key `window/state` is the value `state` under the subkey `window`; the key `compute/threads` is the value `threads` under the subkey `compute`; the key `compute/memory_budget_bytes` is the value `memory_budget_bytes` under the subkey `compute`) | `QSettings()` with no arguments (in `create_main_window()` in `main.py`), passed on to the main window: user scope, native format, names as above. Keys: `LANGUAGE_SETTINGS_KEY` in `languages.py`, `RECENT_PROJECTS_SETTINGS_KEY` in `recent_projects.py`, `PROFILE_DIR_SETTINGS_KEY` in `profile_setting.py`, `WINDOW_GEOMETRY_SETTINGS_KEY` and `WINDOW_STATE_SETTINGS_KEY` in `window_geometry.py`, and `THREADS_SETTINGS_KEY` and `MEMORY_SETTINGS_KEY` in `compute_settings.py` |
| Qt shader cache, folder `cache\qtshadercache-*` (seen: `cache\qtshadercache-x86_64-little_endian-llp64`) | inside the same folder: `%LOCALAPPDATA%\mrapp\mrFOUNDRY Cast Design\cache\` | Written by Qt itself (OpenGL program-binary cache), not by our code; it uses the same organization and application name. Seen on a development machine, not derived from Qt documentation |

The folder and key names were also checked by running the code on Windows
(`QStandardPaths` and `QSettings.fileName()` after `configure_application()`), and
`packages/mrf-app/tests/test_uninstall_leftovers.py` fails if the names in the code change.

Qt documentation: the Windows location of `AppLocalDataLocation` is
`C:/Users/<USER>/AppData/Local/<APPNAME>`, where `<APPNAME>` is "usually the organization
name, the application name, or both"
(<https://doc.qt.io/qt-6/qstandardpaths.html>; the page does not say which, so the
`mrapp\mrFOUNDRY Cast Design` form is what the check above printed). `QSettings` with the
default `NativeFormat` on Windows stores user settings under
`HKEY_CURRENT_USER\Software\<organization>\<application>`
(<https://doc.qt.io/qt-6/qsettings.html>).

Data of other Windows users (all-users install) can be removed by hand: the folder
`%LOCALAPPDATA%\mrapp\mrFOUNDRY Cast Design` and the registry key
`HKEY_CURRENT_USER\Software\mrapp\mrFOUNDRY Cast Design` in each profile.

## Release version

The app version, the About dialog and the installer all use one number: the `version` of
`packages/mrf-app/pyproject.toml`. `build-windows.yml` reads it with
`importlib.metadata.version('mrf-app')`, passes it to Inno Setup as `/DAppVersion`
(installer name `mrfoundry-cast-design-<version>-setup.exe`) and bundles the metadata for
the About dialog (`copy_metadata("mrf-app")` in the spec). Only the `mrf-app` version is used
as the release version. The spec also bundles the metadata of the other workspace packages in
`TRACKED_DISTRIBUTIONS` (`mrf-core`, `mrf-geometry` and others), but only for the provenance of
a project (see "What the bundle contains"), not for the release version.

`mrfoundry.exe` and `mrf.exe` also carry this number in their Windows version resource
(file Properties, Details): `FileVersion` and `ProductVersion` are the version, `ProductName`
is "mrFOUNDRY Cast Design", `CompanyName` is "mrapp" (the app's organization name). The spec
generates the resource with `tools/exe_version_info.py` and PyInstaller's `version=` argument;
the "Check the version resource of the executables" step of `build-windows.yml` compares it
with the expected version.

`release.yml` is triggered by any tag `v*`. Its first job, `check-version`, runs two checks
before anything is built: first that the tagged commit is on `main` (see below), then
`tools/check_release_version.py`, which fails the run when the tag version differs from that
`version`. Only canonical `vX.Y.Z` tags (digits only, no leading zeros) are releases; the
`version` must be written the same way. Anything else, such as a pre-release tag like
`v0.1.0-rc1`, fails at `check-version` (there is no pre-release support). Release steps:

1. Set `version` in `packages/mrf-app/pyproject.toml` to `X.Y.Z`, run `uv lock` and commit
   `uv.lock` too (it records the `mrf-app` version, and CI runs `uv sync --locked`, which
   fails on a stale lockfile), then merge the pull request.
2. Tag the merge commit `vX.Y.Z` and push the tag.

A release tag is only built from a commit that is already on `main`. The `check-version` job
(step "Check that the tagged commit is on main") runs `git merge-base --is-ancestor` against
`origin/main` and fails with `tag $TAG points to commit $GITHUB_SHA, which is not on main. Release
tags must be pushed on a commit that is already merged into main: merge the change first, then
tag the merge commit (or delete this tag and push the right one).` To fix it, merge the change
first and tag the merge commit, or delete the wrong tag and push the right one. The job checks
out the full history (`fetch-depth: 0`) so that `origin/main` is present for this check.

The on-main check (like the version check) lives in `release.yml` only (`build-windows.yml`
does not contain it) and its steps run only for a tag; in the pull request dry run they are skipped.
Locally, the version check runs as `python tools/check_release_version.py v0.1.0`.

## Smoke test

`mrfoundry.exe --smoke-test --smoke-test-log PATH` builds the main window, renders one frame
of the 3D view, builds the STL and STEP readers (this does not load OCP),
switches the UI to Polish (this checks that the `.qm` files are in the bundle), then runs the
M0 path without rendering: it generates the voxel grid of the demo solid and its distance
field (`mrfoundry.mesh`, `mrfoundry.analysis`) and logs the grid shape, the largest distance
and the time; and it writes a small STEP solid with `mrfoundry.cad` to a temporary directory
and reads it back, directly and through the app's model import path
(`mrfoundry.workflow.import_casting_model`; this checks that OCP is in the bundle and works
there). It also simulates the solidification of a small cube with made-up materials, writes the
results file and reads it back (`solidification:` in the log; this checks that h5py is in the bundle).
The bundle holds two HDF5 libraries, `_internal\h5py\hdf5.dll` of h5py and one of VTK in
`_internal\vtk.libs`; two child processes use both, one with h5py loaded first and one with VTK first
(`HDF5 load order:`). It writes a timestamped log and exits with 0 on success or 1 on failure. The CI job also
requires the lines of the analysis, the STEP round trip and the solidification in the log of every
bundled run, and it runs `mrf solidify` with the installed `mrf.exe`. A
watchdog ends a run that hangs (for example in a graphics driver) after 120 s. The GUI
executable has no console, so the log goes to the file.

The 3D view is a `QOpenGLWidget` in which VTK renders; it needs desktop OpenGL 3.2 with the
core profile, and the app checks for it with a Qt context of that format before creating the
view (`mrfoundry.app.opengl`). Without it (for example on a PC or CI runner without a GPU driver)
the app starts without the 3D view and says why in its place; the smoke test then logs
`3D view SKIPPED` with the reason and still passes. The same happens on request with the
environment variable `MRF_APP_DISABLE_3D_VIEW=1` (a workaround for a broken graphics driver).

The smoke test also renders the HTML and PDF report. A Qt platform without native windows
(`QT_QPA_PLATFORM=offscreen` or `minimal`) may have no fonts; there the PDF is skipped and the
log says `report: HTML N bytes, PDF skipped (no fonts on the <platform> platform)` while the
HTML report is still checked. On a native platform missing fonts fail the run.

The smoke test also analyzes a small STEP project in a child process, as the window does; in the
bundle the child is the same executable, started again. The result must be stored in the project
file. It then starts a second analysis and cancels it: the project file must stay unchanged, and
neither analysis may leave a temporary file. The run fails when the child does not start or when
both analyses together take longer than 60 s. The log line is
`child process: analysis stored in N s, second analysis canceled in N s, project file unchanged, no temporary file left`;
the CI job requires it in the log of every bundled run.

CI runs the smoke test four ways: on the bundle without `QT_OPENGL` (two starts), on the bundle
with `QT_OPENGL=software`, on the bundle with a current Mesa llvmpipe (`opengl32.dll` from
[mesa-dist-win](https://github.com/pal1000/mesa-dist-win) copied next to the exe for that step
only; it is not shipped), and on the app after a silent install of the setup `.exe`.

Only the run with the downloaded Mesa renders the 3D view. The runner has no GPU driver, so
without `QT_OPENGL` Qt falls back on its own to the bundled `opengl32sw.dll`, an old Mesa
llvmpipe that gives only OpenGL 3.0, below the required 3.2. The runs without `QT_OPENGL` (bundle
and installed app) and the `QT_OPENGL=software` run therefore use the same renderer, and all of
them skip the 3D view (see the findings in
[sprint0-installer.md](../docs/measurements/sprint0-installer.md#findings)).

## Signing

**State today: nothing is signed and no certificate exists.** The certificate type and its cost
are open decisions (sprint 0 report, SmartScreen section). The build is prepared so that adding
a certificate later is a configuration change, not a code change. A build is signed only when
`release.yml` calls `build-windows.yml` for a push of a `v*` tag (see "When signing runs");
in every other run (pull request, push to `main`, manual run, dry run) every signing step is
skipped and the setup `.exe` has the same content as before (CI checks that the installed file
list equals the bundle file list). A `v*` tag release with empty signing secrets fails; it is
never published unsigned silently. Until a certificate exists, a tag release therefore cannot
pass.

### What is signed, and in what order

1. **PyInstaller** writes `dist\mrfoundry\` (`mrfoundry.exe`, `mrf.exe`, `_internal\`). Its
   documentation describes code signing only for macOS (`--codesign-identity`, "macOS only";
   <https://pyinstaller.org/en/stable/usage.html>) and says nothing about signing Windows
   executables, so the Windows procedure below is ours, not PyInstaller's. The spec builds with
   `upx=False`, so no packer touches the files afterwards.
2. **`signtool sign`** signs our two executables, `mrfoundry.exe` and `mrf.exe`, and the
   compiled module of `mrf-native` (`_internal\mrfoundry\native\_native.*.pyd`), in place
   (`/fd SHA256`, an RFC 3161 timestamp with `/tr` and `/td SHA256`; current SignTool builds
   require `/fd` and `/td`; `/sha1 <thumbprint>` picks the certificate in the current user's
   store: <https://learn.microsoft.com/en-us/windows/win32/seccrypto/signtool>). The PFX is
   imported once with `Import-PfxCertificate` (password as a `SecureString`,
   <https://learn.microsoft.com/en-us/powershell/module/pki/import-pfxcertificate>) into
   `Cert:\CurrentUser\My`, so neither the PFX path nor its password is on any command line,
   and the certificates are removed from the store at the end of the job (also when it fails).
   `signtool.exe` is the x64 one of the newest Windows SDK folder, compared by version. This must happen after
   step 1 and before step 3, because the setup stores the files it is given. Third-party DLLs
   and `.pyd` files (Qt, CPython, OpenCASCADE, ...) are not re-signed: a vendor signature, where
   there is one, stays valid only while the file is unchanged.
3. **Inno Setup** compiles the setup. `SignTool=<name>` in `[Setup]` signs the setup `.exe`,
   "the uninstaller and any temporary self-copies Setup uses" (unless `SignedUninstaller` is
   `no`; its default is `yes` when `SignTool` is set), and, with the `sign` or `signonce` flag
   on `[Files]` entries, the source files
   (<https://jrsoftware.org/ishelp/topic_setup_signtool.htm>,
   <https://jrsoftware.org/ishelp/topic_setup_signeduninstaller.htm>). We do not use the `[Files]`
   flags: they would run the tool on every file of the bundle, including ones that cannot be
   signed. A named tool must be defined on the compiler command line (`/S<name>=<command>`,
   <https://jrsoftware.org/ishelp/topic_compilercmdline.htm>) or in the IDE; if it is not
   defined the compile fails. So `mrfoundry.iss` sets `SignTool` and `SignedUninstaller` only
   under `#ifdef SignToolName`, and CI passes `/DSignToolName=mrfsign` and
   `/Smrfsign=<command>` only when a certificate is configured. The command is
   `signtool sign ... /sha1 <thumbprint> $f`, with no secret in it.

The signed uninstaller keeps its messages in a separate `unins000.msg` file (Inno Setup
documentation, `SignedUninstaller`), so a signed setup installs that extra file next to
`unins000.exe`; the "installed files" check allows `unins*`.

### When signing runs

Only `release.yml` passes the input `sign` to `build-windows.yml`, and only as `true` for a push
of a `v*` tag. The build then also requires `github.event_name == 'push'` and a `refs/tags/v*`
ref (in a called workflow these are the caller's values), enters the GitHub Environment
`windows-signing`, and only then reads the signing secrets. A pull request (including one that
changes a workflow), a push to `main`, a manual run and the `release.yml` dry run are never
signed, whatever secrets exist, and their steps do not receive the secrets.

Setup, done by the maintainer in the repository settings (not done by any commit). Before the
first `v*` tag run, the Environment `windows-signing` must exist (Settings > Environments) with
"Deployment branches and tags" limited to the tag pattern `v*` (required reviewers are
optional), and the two secrets below must be stored in that environment, not as repository
secrets
(<https://docs.github.com/en/actions/managing-workflow-runs-and-deployments/managing-deployments/managing-environments-for-deployment>).
A tag ruleset that restricts who may create `v*` tags is recommended, because anyone who can
push such a tag starts a run that is allowed to use the environment.

`release.yml` forwards `secrets.WINDOWS_SIGN_PFX_BASE64` and `WINDOWS_SIGN_PFX_PASSWORD` to the
called workflow by name. GitHub's documentation for reusable workflows says that the caller
workflow must still pass the secret, that a secret can be passed by name even if it only exists
in the environment, and that an environment secret takes precedence over a repository or
organization secret of the same name
(<https://docs.github.com/en/actions/sharing-automations/reusing-workflows>, "Reuse workflows").
In a `v*` tag release, if `WINDOWS_SIGN_PFX_BASE64` is empty, or is set without the password or
the timestamp variable, the "Detect the code-signing configuration" step fails the job on
purpose; it never signs with a wrong certificate and never ships a silently unsigned release.

### Configuring it (what the maintainer has to provide)

| Item | Kind | Meaning |
| --- | --- | --- |
| `WINDOWS_SIGN_PFX_BASE64` | secret of the environment `windows-signing` | The code-signing certificate with its private key as a PFX file, base64-encoded |
| `WINDOWS_SIGN_PFX_PASSWORD` | secret of the environment `windows-signing` | Password of that PFX file |
| `WINDOWS_SIGN_TIMESTAMP_URL` | repository variable | RFC 3161 timestamp server of the certificate authority (no default: it comes from the provider) |

If the first secret is set and the other two are not, the build fails on purpose. Which secrets
are needed depends on the certificate: a PFX file is the simplest case. A certificate whose
private key stays on a hardware token or in a cloud service cannot be exported as a PFX, and
needs different `signtool` options (the signtool documentation lists `/csp` and `/kc` for a
key container, `/sha1` to pick a certificate in a store and `/dlib` for a signing DLL) and,
for a cloud service, the provider's own tooling; the "Import the signing certificate" and
"Sign the executables" steps and the `/Smrfsign` command in `build-windows.yml` would be
changed then. That is a decision for when the certificate is chosen.

Not verified, because no certificate was available: that `mrfoundry.exe` still starts after it
is signed (PyInstaller documents nothing about signing on Windows), and the exact `signtool` path and
`iscc` quoting on the runner. When the first certificate is configured, the smoke tests of the
signed bundle and of the installed app in `build-windows.yml` are the check; look at them first.

### Signature inventory in CI

The step "Inventory of Authenticode signatures" runs `Get-AuthenticodeSignature` on every
`.exe`, `.dll` and `.pyd` file of the bundle, the setup and the installed `unins*.exe`. It writes
a table to the job summary (owner "ours" or "third party", status, signer, count), a list of our
files, and the artifact `signature-inventory` (`signatures.csv`, every file). It records facts and
fails only when a certificate is configured and a file of ours is unsigned. The table of the
first run on this branch is in the pull request description.

## Native binaries inventory

The `Build Windows` workflow runs `tools/native_binaries_inventory.py` on the bundle
`dist\mrfoundry` and uploads the artifact `native-binaries-inventory`: `native-binaries.json`
and `native-binaries.md`. Every native file (`.dll`, `.pyd`, `.so`, `.dylib`) and every Qt message catalog (`.qm` under
`PySide6/translations/`) is listed with
its path, size, SHA-256 and the Python distribution that ships it (from the `RECORD` files),
or as unowned when none matches (CPython, the MSVC runtime, and similar). The files of our own
packages (`mrf-*`) are marked as own. The first lines of
the Markdown report go to the job summary. The workflow also runs on pushes to `main`
that change the bundle inputs, so `main` always has an inventory artifact to compare a pull request
against. The inventory states facts only; it draws no
license conclusion (issue #30).

## Measurements

Sizes and start-up times from CI: [docs/measurements/sprint0-installer.md](../docs/measurements/sprint0-installer.md).

Release checks on real GPUs (CI has none): [docs/measurements/hardware-matrix.md](../docs/measurements/hardware-matrix.md).
