# PyInstaller spec of the desktop app, --onedir mode. See installer/README.md.
#
# Build from the repository root:
#     uv run --group installer pyinstaller installer/mrfoundry.spec --noconfirm
# Output: dist/mrfoundry/ (on Windows mrfoundry.exe, the GUI, and mrf.exe, the command-line
# tool; on Linux mrfoundry and mrf).
#
# PyInstaller runs this file with SPECPATH, Analysis, PYZ, EXE and COLLECT predefined.
# ruff: noqa: F821

import importlib.util
import sys
from pathlib import Path

from PyInstaller.utils.hooks import copy_metadata

REPO_ROOT = Path(SPECPATH).parent
I18N_DIR = REPO_ROOT / "packages/mrf-app/src/mrfoundry/app/i18n"
RESOURCES_DIR = REPO_ROOT / "packages/mrf-app/src/mrfoundry/app/resources"
# Icon of both executables (built by tools/build_app_icon.py, like the PNG files below).
ICON_ICO = RESOURCES_DIR / "mrfoundry.ico"

# Compiled UI translations, at the path mrfoundry.app.languages looks for them. Qt's own
# translations (qtbase_*.qm) are collected by PyInstaller's PySide6 hook.
datas = [(str(qm), "mrfoundry/app/i18n") for qm in sorted(I18N_DIR.glob("*.qm"))]
# Window icon images, at the path mrfoundry.app.app_icon looks for them.
datas += [(str(png), "mrfoundry/app/resources") for png in sorted(RESOURCES_DIR.glob("*.png"))]
# The About dialog reads the app version from the package metadata.
datas += copy_metadata("mrf-app")

# Not used by the app; some are optional imports of pyvista or of other libraries. Leaving
# out mypy also matters for correctness: pyvista imports its mypy plugin when mypy is found.
# OCP (OpenCASCADE) and SciPy must stay in the bundle: the app reads STEP files with the
# reader of mrfoundry.cad (ADR 0008), which uses OCP, and mrfoundry.mesh (ADR 0007) imports
# SciPy.
excludes = [
    "tkinter",  # matplotlib stays: pyvista needs it (colors, colormaps)
    "IPython",
    "jupyter_client",
    "trame",
    "PyQt5",
    "PyQt6",
    "PySide2",
    "pytest",
    "hypothesis",
    "mypy",
    "mypyc",
    # VTK-m (Viskores) accelerated filters: about 90 MB, not used by the app.
    "vtkmodules.vtkAcceleratorsVTKmCore",
    "vtkmodules.vtkAcceleratorsVTKmDataModel",
    "vtkmodules.vtkAcceleratorsVTKmFilters",
]

# mrfoundry.app.model_readers loads mrfoundry.cad by name (ADR 0008), which PyInstaller's
# import analysis does not follow. OCP (cadquery-ocp-novtk) itself needs no hook: its single
# extension module is found through the imports of mrfoundry.cad, and PyInstaller collects
# the OpenCASCADE libraries it links against (cadquery_ocp_novtk.libs, a
# delvewheel/auditwheel directory) by binary analysis.
hiddenimports = ["mrfoundry.cad"]


def without_gpl_only_qt(toc):
    """``toc`` without the Qt Virtual Keyboard files (Qt6VirtualKeyboard.dll, its
    platforminputcontexts plugin, QML modules).

    Qt Virtual Keyboard is available only under the GPL (Qt licensing,
    https://doc.qt.io/qt-6/licensing.html). The app does not use it: PyInstaller's PySide6
    hook collects the whole platforminputcontexts plugin folder with QtGui, and that
    brings in the plugin and the library it links against. Other input context plugins
    (for example the Linux ones) stay. tools/check_qt_gpl_only.py fails the build if any
    GPL-only Qt file is left in the bundle.
    """
    return [e for e in toc if "virtualkeyboard" not in e[0].lower().replace("\\", "/")]

a = Analysis(
    [str(Path(SPECPATH) / "mrfoundry_app.py")],
    pathex=[],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
)
a.binaries = without_gpl_only_qt(a.binaries)
a.datas = without_gpl_only_qt(a.datas)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="mrfoundry",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,  # a GUI app: no console window on Windows
    disable_windowed_traceback=False,
    icon=str(ICON_ICO),  # also the icon of .mrcast files (DefaultIcon in mrfoundry.iss)
)

# Second executable in the same folder: the command-line tool `mrf` (mrfoundry.app.cli.main).
# It is a console program, so `mrf --help` prints to the terminal. Both executables go into
# one COLLECT ("Multipackaging with One-Folder Apps" in the PyInstaller manual, Spec Files:
# "use a shared COLLECT statement"), so they share one _internal folder.
cli_a = Analysis(
    [str(Path(SPECPATH) / "mrf_cli.py")],
    pathex=[],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
)
cli_a.binaries = without_gpl_only_qt(cli_a.binaries)
cli_a.datas = without_gpl_only_qt(cli_a.datas)
cli_pyz = PYZ(cli_a.pure)

cli_exe = EXE(
    cli_pyz,
    cli_a.scripts,
    [],
    exclude_binaries=True,
    name="mrf",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,  # a command-line tool: keeps the console of the calling terminal
    icon=str(ICON_ICO),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    cli_exe,
    cli_a.binaries,
    cli_a.datas,
    strip=False,
    upx=False,
    name="mrfoundry",
)

# Third-party license notices, generated from the metadata of the installed dependencies
# (tools/third_party_licenses.py) and written next to the executable as licenses/ (not into
# _internal/), where the installer picks them up. COLLECT above has already built the folder.
_spec = importlib.util.spec_from_file_location(
    "third_party_licenses", REPO_ROOT / "tools" / "third_party_licenses.py"
)
_licenses_tool = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = _licenses_tool  # dataclasses looks the module up
_spec.loader.exec_module(_licenses_tool)
_notices, _problems = _licenses_tool.collect_notices()
if _problems:
    raise SystemExit("third-party licenses: " + "; ".join(_problems))
_licenses_tool.write_output(_notices, Path(DISTPATH) / "mrfoundry" / "licenses")
