# PyInstaller spec of the desktop app, --onedir mode. See installer/README.md.
#
# Build from the repository root:
#     uv run --group installer pyinstaller installer/mrfoundry.spec --noconfirm
# Output: dist/mrfoundry/ (mrfoundry.exe on Windows, mrfoundry on Linux).
#
# PyInstaller runs this file with SPECPATH, Analysis, PYZ, EXE and COLLECT predefined.
# ruff: noqa: F821

from pathlib import Path

from PyInstaller.utils.hooks import copy_metadata

REPO_ROOT = Path(SPECPATH).parent
I18N_DIR = REPO_ROOT / "packages/mrf-app/src/mrfoundry/app/i18n"

# Compiled UI translations, at the path mrfoundry.app.languages looks for them. Qt's own
# translations (qtbase_*.qm) are collected by PyInstaller's PySide6 hook.
datas = [(str(qm), "mrfoundry/app/i18n") for qm in sorted(I18N_DIR.glob("*.qm"))]
# The About dialog reads the app version from the package metadata.
datas += copy_metadata("mrf-app")
# mrf-cad declares its STEP reader as an entry point (group "mrfoundry.geometry.readers");
# mrfoundry.geometry finds it through the package metadata, so the metadata must be bundled.
datas += copy_metadata("mrf-cad")

# Modules loaded only through that entry point, which PyInstaller's import analysis cannot see.
# OCP (cadquery-ocp-novtk) itself needs no hook: its single extension module is found through
# the imports of mrfoundry.cad, and PyInstaller collects the OpenCASCADE libraries it links
# against (cadquery_ocp_novtk.libs, a delvewheel/auditwheel directory) by binary analysis.
hiddenimports = ["mrfoundry.cad", "mrfoundry.cad.step_reader"]

# Not used by the app; some are optional imports of pyvista or of other libraries. Leaving
# out mypy also matters for correctness: pyvista imports its mypy plugin when mypy is found.
# OCP (OpenCASCADE) and SciPy must stay in the bundle: mrfoundry.cad reads and writes STEP
# with OCP, and mrfoundry.mesh (ADR 0007) imports SciPy.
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
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="mrfoundry",
)
