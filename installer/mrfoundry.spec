# PyInstaller spec of the desktop app, --onedir mode. See installer/README.md.
#
# Build from the repository root (the bundle commands of the "Build" section of
# installer/README.md):
#     uv sync --all-packages --locked --no-dev --group installer
#     uv run --no-sync python -m mrfoundry.app.translation_build
#     uv run --no-sync pyinstaller installer/mrfoundry.spec --noconfirm
# `--no-dev` keeps the dev group out of the environment, so PyInstaller cannot bundle it
# through an optional import; `--no-sync` stops `uv run` from installing it again.
# Output: dist/mrfoundry/ (on Windows mrfoundry.exe, the GUI, and mrf.exe, the command-line
# tool; on Linux mrfoundry and mrf).
#
# PyInstaller runs this file with SPECPATH, Analysis, PYZ, EXE and COLLECT predefined.
# ruff: noqa: F821

import importlib.util
import shutil
import sys
from importlib.metadata import version as _dist_version
from pathlib import Path

from PyInstaller.utils.hooks import copy_metadata

REPO_ROOT = Path(SPECPATH).parent
I18N_DIR = REPO_ROOT / "packages/mrf-app/src/mrfoundry/app/i18n"
RESOURCES_DIR = REPO_ROOT / "packages/mrf-app/src/mrfoundry/app/resources"
# Icon of both executables (built by tools/build_app_icon.py, like the PNG files below).
ICON_ICO = RESOURCES_DIR / "mrfoundry.ico"

# Windows version resource of both executables (file Properties > Details). The version is
# the one the installer and the About dialog use: the installed metadata of mrf-app.
# tools/exe_version_info.py formats it; the files go to build/.
_ver_spec = importlib.util.spec_from_file_location(
    "exe_version_info", REPO_ROOT / "tools" / "exe_version_info.py"
)
_ver_tool = importlib.util.module_from_spec(_ver_spec)
sys.modules[_ver_spec.name] = _ver_tool
_ver_spec.loader.exec_module(_ver_tool)
BUILD_DIR = REPO_ROOT / "build"  # git-ignored; the spec has no WORKPATH
APP_VERSION = _dist_version("mrf-app")
GUI_VERSION_FILE = _ver_tool.write_version_file(
    BUILD_DIR / "version_info_mrfoundry.txt",
    APP_VERSION,
    file_name="mrfoundry.exe",
    description="mrFOUNDRY Cast Design",
)
CLI_VERSION_FILE = _ver_tool.write_version_file(
    BUILD_DIR / "version_info_mrf.txt",
    APP_VERSION,
    file_name="mrf.exe",
    description="mrFOUNDRY Cast Design command-line tool",
)

# Compiled UI translations, at the path mrfoundry.app.languages looks for them. Qt's own
# translations (qtbase_*.qm) are collected by PyInstaller's PySide6 hook. The .qm files are
# not committed: they are built from the .ts sources (uv sync runs the mrf-app build hook, and
# the CI builds run `python -m mrfoundry.app.translation_build` first). Stop when one is
# missing or older than its source rather than ship a bundle without that language.
_I18N_SOURCES = sorted(I18N_DIR.glob("*.ts"))
_I18N_MISSING = [
    ts.name
    for ts in _I18N_SOURCES
    if not ts.with_suffix(".qm").exists()
    or ts.with_suffix(".qm").stat().st_mtime < ts.stat().st_mtime
]
if not _I18N_SOURCES or _I18N_MISSING:
    raise SystemExit(
        f"missing or stale compiled translations for {_I18N_MISSING or 'no .ts files'} in "
        f"{I18N_DIR}; run: uv run --no-sync python -m mrfoundry.app.translation_build"
    )
datas = [(str(ts.with_suffix(".qm")), "mrfoundry/app/i18n") for ts in _I18N_SOURCES]
# Window icon images, at the path mrfoundry.app.app_icon looks for them.
datas += [(str(png), "mrfoundry/app/resources") for png in sorted(RESOURCES_DIR.glob("*.png"))]
# The bibliography the app checks user-supplied source keys against, at the path
# mrfoundry.app.source_keys.refs_bib_path looks for it.
datas += [(str(REPO_ROOT / "docs/theory/refs.bib"), "docs/theory")]
# The offline user guide of Help > User guide, at the path mrfoundry.app.help_viewer looks for
# it. Only docs/user/: the viewer shows links outside it as not available offline.
_USER_GUIDE_PAGES = sorted((REPO_ROOT / "docs/user").glob("*.md"))
if not _USER_GUIDE_PAGES:
    raise SystemExit("no user guide pages in docs/user")
datas += [(str(page), "docs/user") for page in _USER_GUIDE_PAGES]
if (REPO_ROOT / "docs/user/images").is_dir():
    datas += [(str(REPO_ROOT / "docs/user/images"), "docs/user/images")]
# The About dialog reads the app version from the package metadata.
datas += copy_metadata("mrf-app")
# Build stamp: the commit this bundle is built from and whether tracked files differed from it.
# The bundle has no .git, so the provenance of a project reads the commit from this file, which
# goes next to mrfoundry.project.build_identity (BUILD_STAMP_PATH). An unknown commit is
# stamped as null and recorded as "unknown".
from mrfoundry.project.build_identity import BUILD_STAMP_FILE_NAME, write_build_stamp

_stamp = write_build_stamp(BUILD_DIR / BUILD_STAMP_FILE_NAME, REPO_ROOT)
print(f"build stamp: commit {_stamp.label} (from {_stamp.source})")
datas += [(str(BUILD_DIR / BUILD_STAMP_FILE_NAME), "mrfoundry/project")]
# The provenance of a project records the versions of these distributions with
# importlib.metadata.version, which leaves out one that has no *.dist-info folder and says
# nothing. Run 47970751142 had the folders of mrf-app, mrf-mesh and mrf-report only. The names
# are listed in tools/check_bundle_tool_versions.py, which also checks the bundle for them.
_tracked_spec = importlib.util.spec_from_file_location(
    "check_bundle_tool_versions", REPO_ROOT / "tools" / "check_bundle_tool_versions.py"
)
_tracked_tool = importlib.util.module_from_spec(_tracked_spec)
sys.modules[_tracked_spec.name] = _tracked_tool
_tracked_spec.loader.exec_module(_tracked_tool)
for _distribution in _tracked_tool.TRACKED_DISTRIBUTIONS:
    datas += copy_metadata(_distribution)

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
    # setuptools is in the build environment only because PyInstaller requires it (installer
    # group); the runtime closure of the app does not have it, and CI runs the tests without
    # it. It still went into the bundle (_internal/setuptools, plus 131 setuptools and 2
    # _distutils_hack entries in the PYZ of mrfoundry.exe and of mrf.exe, run 47739817206):
    # on Python 3.12+ PyInstaller resolves an `import distutils` to setuptools._distutils
    # (PyInstaller/hooks/pre_safe_import_module/hook-distutils.py).
    "setuptools",
    "distutils",
    "pkg_resources",
    "_distutils_hack",
    # VTK-m (Viskores) accelerated filters: about 90 MB, not used by the app.
    "vtkmodules.vtkAcceleratorsVTKmCore",
    "vtkmodules.vtkAcceleratorsVTKmDataModel",
    "vtkmodules.vtkAcceleratorsVTKmFilters",
]

# mrfoundry.app.model_readers imports mrfoundry.cad statically, inside the read method of its
# STEP reader (ADR 0008). The spec lists it here anyway, as a guard, so the bundle keeps the
# STEP reader even if that import moves. OCP (cadquery-ocp-novtk) itself needs no hook: its single
# extension module is found through the imports of mrfoundry.cad, and PyInstaller collects
# the OpenCASCADE libraries it links against (cadquery_ocp_novtk.libs, a
# delvewheel/auditwheel directory) by binary analysis.
#
# mrfoundry.native (mrf-native, C++) has no static import in the app yet, so it is listed here.
hiddenimports = ["mrfoundry.cad", "mrfoundry.native"]
# Its compiled module needs its own entry: in the editable install that `uv sync` makes, the
# Python files are in packages/mrf-native/src and the compiled module is in site-packages.
# PyInstaller looks in the first folder only and reports the module as missing in its warnings
# file, without an error, so the bundle would hold a package that cannot be imported. The
# find_spec call imports mrfoundry.native, so the build stops here when the module is broken.
try:
    _native_spec = importlib.util.find_spec("mrfoundry.native._native")
except ImportError as error:
    raise SystemExit(
        f"cannot import mrfoundry.native ({error}); run: "
        "uv sync --all-packages --locked --no-dev --group installer"
    ) from error
binaries = [(_native_spec.origin, "mrfoundry/native")]

# The Python modules of PySide6 and shiboken6 (LGPL) stay out of the PYZ archives: "py" makes
# PyInstaller copy the source files into _internal/, so they are separate files like the Qt
# libraries (installer/README.md; "module_collection_mode" in the PyInstaller manual). The
# setting covers the submodules too. tools/check_bundle_loose_modules.py checks the bundle.
module_collection_mode = {"PySide6": "py", "shiboken6": "py"}


# The list of Qt modules available only under the GPL, and the rule that maps a bundled file
# to one of them, live in tools/check_qt_gpl_only.py (the CI check of the finished bundle).
# The spec loads it so that the filter below and the check use one list.
_gpl_spec = importlib.util.spec_from_file_location(
    "check_qt_gpl_only", REPO_ROOT / "tools" / "check_qt_gpl_only.py"
)
_gpl_tool = importlib.util.module_from_spec(_gpl_spec)
sys.modules[_gpl_spec.name] = _gpl_tool
_gpl_spec.loader.exec_module(_gpl_tool)


def without_gpl_only_qt(toc):
    """``toc`` without the files of the Qt modules available only under the GPL
    (``gpl_only_module_in_path`` of tools/check_qt_gpl_only.py: native files by name, and
    every file of the module's QML folder). The ones PyInstaller is known to collect:

    Qt Virtual Keyboard (Qt6VirtualKeyboard.dll, its platforminputcontexts plugin, QML
    modules) is available only under the GPL (Qt licensing,
    https://doc.qt.io/qt-6/licensing.html). The app does not use it: PyInstaller's PySide6
    hook collects the whole platforminputcontexts plugin folder with QtGui, and that
    brings in the plugin and the library it links against. Other input context plugins
    (for example the Linux ones) stay.

    Qt Data Visualization (Qt6DataVisualization.dll, QtDataVisualization.pyd) is not on that
    page's GPL-only list, but its sources are "LicenseRef-Qt-Commercial OR GPL-3.0-only"
    (SPDX headers of qt/qtdatavis3d at tag v6.12.1; see tools/check_qt_gpl_only.py). The app
    does not use it: qtpy (imported by pyvistaqt) imports it at start-up inside
    contextlib.suppress(ImportError, ...), so without the files the import fails quietly.
    PyInstaller follows that import, which is why the files were collected (CI run
    47728953057 bundled both).

    tools/check_qt_gpl_only.py fails the build if any GPL-only Qt file is left in the bundle.
    """
    return [e for e in toc if not _gpl_tool.gpl_only_module_in_path(e[0])]

# OpenSSL files that the bundle must not carry. Facts from CI (draft PR #164, runs
# 47696240829 and 47697757220): _internal/libssl-3-x64.dll and libcrypto-3-x64.dll were
# copied from C:\Program Files\MySQL\MySQL Server 8.4\bin on the windows-latest runner (which
# copy wins depends on the runner PATH). PyInstaller's QtNetwork hook collects them because
# the qopensslbackend TLS plugin is bundled. The app uses no Qt networking or TLS, so the
# plugin and the x64 pair go. CPython's own OpenSSL (the non-x64 pair from the Python DLLs
# folder, used by _ssl/_hashlib) is a different pair and stays. The Windows-native TLS
# plugins (qschannelbackend, qcertonlybackend) use no OpenSSL; they go with the rest of
# Qt Network in UNUSED_QT below.
STRAY_OPENSSL = ("libssl-3-x64.dll", "libcrypto-3-x64.dll", "qopensslbackend.dll")


def without_stray_openssl(toc):
    """``toc`` without the OpenSSL x64 DLLs and the Qt OpenSSL TLS plugin."""
    return [
        e for e in toc if e[0].lower().replace("\\", "/").rsplit("/", 1)[-1] not in STRAY_OPENSSL
    ]

# Qt files under PySide6/ that the app never loads (backlog D4, ADR 0008 bundle size).
# Measured on Windows only, so the names are the Windows ones; the Linux build is unchanged.
# Facts: the modules of the running bundle of CI run 47721324409 (PR #186) were listed during
# the smoke test, the GUI opening an analyzed STL and an analyzed STEP project, and mrf.exe
# import (STL, STEP), run, analyze, info, report and export-step; plus the dev app driven
# through import, analysis, field view, mold top, parting plane, save, report export,
# language switch, message boxes and file dialogs. None of these files was loaded in any
# run, nothing that stays in the bundle links against them (PE import and delay-import
# tables), and our code imports none of them:
# - Qt Quick and QML (Qt6Quick, Qt6Qml*): no module imports them; PyInstaller's PySide6
#   hooks add them as Qt dependencies.
# - Qt PDF (Qt6Pdf) and its image format plugin.
# - Qt Network (Qt6Network, QtNetwork.pyd) and the plugins that link it: TLS backends,
#   network information, TUIO touch input.
# - All image format plugins: the app's images are PNG, which QtGui reads without a plugin.
# - The SVG icon engine and image format plugins. Qt6Svg and QtSvg.pyd stay: matplotlib's
#   Qt backend imports QtSvg without a fallback.
# - The Direct2D platform plugin (the app runs on qwindows; qoffscreen and qminimal stay
#   because the smoke test supports those platforms).
# Qt Data Visualization was loaded (by an unused qtpy import) and is not listed here: it is
# removed as a GPL-only module by without_gpl_only_qt above.
UNUSED_QT = (
    "qt6quick.dll",
    "qt6qml.dll",
    "qt6qmlmeta.dll",
    "qt6qmlmodels.dll",
    "qt6qmlworkerscript.dll",
    "qt6pdf.dll",
    "qt6network.dll",
    "qtnetwork.pyd",
    "qcertonlybackend.dll",
    "qschannelbackend.dll",
    "qnetworklistmanager.dll",
    "qtuiotouchplugin.dll",
    "qgif.dll",
    "qicns.dll",
    "qico.dll",
    "qjpeg.dll",
    "qpdf.dll",
    "qsvg.dll",
    "qtga.dll",
    "qtiff.dll",
    "qwbmp.dll",
    "qwebp.dll",
    "qsvgicon.dll",
    "qdirect2d.dll",
)


def without_unused_qt(toc):
    """``toc`` without the UNUSED_QT files under PySide6/."""

    def unused(name):
        path = name.lower().replace("\\", "/")
        return path.startswith("pyside6/") and path.rsplit("/", 1)[-1] in UNUSED_QT

    return [e for e in toc if not unused(e[0])]

# Qt's own message catalogs (PySide6/translations/*.qm). PyInstaller's PySide6 hook collects
# the qt_*, qt_help_* and qtbase_* catalogs of every language Qt ships (99 files, about 7.1 MB
# in the PySide6 6.12.1 wheel). The app has two UI languages (SUPPORTED_LANGUAGES in
# mrfoundry.app.languages; a test keeps this tuple equal to it), so the others are dead weight.
# The languages stay, so the smoke test still loads qtbase_pl.qm.
QT_TRANSLATION_LANGUAGES = ("en", "pl")


def without_unused_qt_translations(toc):
    """``toc`` without the Qt catalogs under PySide6/translations/ of other languages."""

    def unused(name):
        path = name.lower().replace("\\", "/")
        if not (path.startswith("pyside6/") and "/translations/" in path and path.endswith(".qm")):
            return False
        stem = path.rsplit("/", 1)[-1][: -len(".qm")]
        return not stem.endswith(tuple("_" + lang for lang in QT_TRANSLATION_LANGUAGES))

    return [e for e in toc if not unused(e[0])]


# uv's own cache files in the dist-info folders of the workspace packages (uv_cache.json,
# file times of the sources) differ between two builds of the same commit, and so do the RECORD
# files that list them. importlib.metadata does not read them. See tools/bundle_metadata.py and
# docs/measurements/reproducible-build.md.
_meta_spec = importlib.util.spec_from_file_location(
    "bundle_metadata", REPO_ROOT / "tools" / "bundle_metadata.py"
)
_meta_tool = importlib.util.module_from_spec(_meta_spec)
sys.modules[_meta_spec.name] = _meta_tool
_meta_spec.loader.exec_module(_meta_tool)


def without_uv_cache(toc):
    """``toc`` without uv_cache.json; RECORD files lose the row of it (copies in build/)."""
    return _meta_tool.without_uv_cache(toc, BUILD_DIR / "dist_info_records")


# Universal C Runtime files that the bundle must not carry (issue #30, backlog C7).
# PyInstaller copies ucrtbase.dll and the api-ms-win-*.dll forwarders from the build
# machine's Windows (44 files in the checked CI bundle). The installer requires Windows 10
# (MinVersion=10.0 in installer/mrfoundry.iss), where the UCRT is part of the operating
# system. Microsoft, "Universal CRT deployment"
# (https://learn.microsoft.com/en-us/cpp/windows/universal-crt-deployment): "On Windows 10
# and Windows 11, the Universal CRT in the system directory is always used, even if an
# application includes an application-local copy of the Universal CRT." The page adds: "It's
# true even when the local copy is newer, because the Universal CRT is a core operating
# system component on Windows 10 and later." So the copies would never be loaded.
def is_ucrt_file(name):
    base = name.lower().replace("\\", "/").rsplit("/", 1)[-1]
    return base == "ucrtbase.dll" or (base.startswith("api-ms-win-") and base.endswith(".dll"))


def without_ucrt(toc):
    """``toc`` without ucrtbase.dll and the api-ms-win-*.dll forwarders."""
    return [e for e in toc if not is_ucrt_file(e[0])]


a = Analysis(
    [str(Path(SPECPATH) / "mrfoundry_app.py")],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    module_collection_mode=module_collection_mode,
)
a.binaries = without_gpl_only_qt(a.binaries)
a.datas = without_gpl_only_qt(a.datas)
a.binaries = without_stray_openssl(a.binaries)
a.datas = without_stray_openssl(a.datas)
a.binaries = without_unused_qt(a.binaries)
a.datas = without_unused_qt(a.datas)
a.binaries = without_unused_qt_translations(a.binaries)
a.datas = without_unused_qt_translations(a.datas)
a.binaries = without_ucrt(a.binaries)
a.datas = without_ucrt(a.datas)
a.datas = without_uv_cache(a.datas)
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
    version=str(GUI_VERSION_FILE),
)

# Second executable in the same folder: the command-line tool `mrf` (mrfoundry.app.cli_entry.main).
# It is a console program, so `mrf --help` prints to the terminal. Both executables go into
# one COLLECT ("Multipackaging with One-Folder Apps" in the PyInstaller manual, Spec Files:
# "use a shared COLLECT statement"), so they share one _internal folder.
cli_a = Analysis(
    [str(Path(SPECPATH) / "mrf_cli.py")],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    module_collection_mode=module_collection_mode,
)
cli_a.binaries = without_gpl_only_qt(cli_a.binaries)
cli_a.datas = without_gpl_only_qt(cli_a.datas)
cli_a.binaries = without_stray_openssl(cli_a.binaries)
cli_a.datas = without_stray_openssl(cli_a.datas)
cli_a.binaries = without_unused_qt(cli_a.binaries)
cli_a.datas = without_unused_qt(cli_a.datas)
cli_a.binaries = without_unused_qt_translations(cli_a.binaries)
cli_a.datas = without_unused_qt_translations(cli_a.datas)
cli_a.binaries = without_ucrt(cli_a.binaries)
cli_a.datas = without_ucrt(cli_a.datas)
cli_a.datas = without_uv_cache(cli_a.datas)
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
    version=str(CLI_VERSION_FILE),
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
# The license of mrFOUNDRY itself, next to the third-party notices.
shutil.copyfile(REPO_ROOT / "LICENSE", Path(DISTPATH) / "mrfoundry" / "licenses" / "LICENSE.txt")

# The finished bundle must hold no uv_cache.json (it could still arrive as a binary or by a hook).
_left = _meta_tool.find_uv_cache(Path(DISTPATH) / "mrfoundry")
if _left:
    raise SystemExit("uv_cache.json in the bundle: " + ", ".join(_left))
