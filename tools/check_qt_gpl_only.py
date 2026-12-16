"""Check that the app bundle ships no Qt module that is available only under the GPL.

PLAN section 4 (PySide6 row): "LGPL-3.0 / GPL ... without Qt modules available only under GPL".
The module list below comes from Qt's own licensing page, section "Modules available under
GNU General Public License v3" (for open-source Qt, these modules are not offered under the
LGPL): https://doc.qt.io/qt-6/licensing.html (page "Qt Licensing | Qt 6.12", read 2026-12-06;
PySide6 6.12.1 wraps Qt 6.12). Re-read the page when PySide6 moves to another Qt minor version.

The page is not complete. ``GPL_ONLY_QT_MODULES_NOT_ON_PAGE`` adds modules that the page does
not list but whose own sources offer no LGPL: their SPDX headers say
``LicenseRef-Qt-Commercial OR GPL-3.0-only`` (optionally ``WITH Qt-GPL-exception-1.0``) and
neither their ``LICENSES/`` folder nor ``licenseRule.json`` offers LGPL for them. Each entry
names the file it was read from. Check these again on a Qt minor version change too.

The page names modules, not files. ``GPL_ONLY_QT_MODULES`` maps each module name from the page
to the file-name stem that Qt uses for it (``Qt6<stem>*.dll``, ``Qt<stem>*.pyd`` and plugins named
``qt<stem>*``). The stem is a naming convention, not text from the page. Files that do not follow
it are caught by ``GPL_ONLY_QT_FILES_OTHER_NAMES`` and by the QML folder of the module
(:func:`gpl_only_module_in_path`). Both wheel layouts are covered: Windows
(``Qt6Charts.dll``, ``PySide6/qml/``) and Linux (``libQt6Charts.so.6``, ``QtCharts.abi3.so``,
``libqtvirtualkeyboardplugin.so``, ``PySide6/Qt/qml/``). The PyInstaller spec
(``installer/mrfoundry.spec``) loads this file and drops the same files from the bundle, so the
lists live only here.

Usage (from the repository root)::

    uv run --no-sync python tools/check_qt_gpl_only.py BUNDLE_DIR [--warn-only]

Exit code 1 when a GPL-only module file is in the bundle (0 with ``--warn-only``, which prints a
GitHub Actions warning instead).
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

QT_LICENSING_URL = "https://doc.qt.io/qt-6/licensing.html"

# Module name as printed on the page -> lowercase file-name stem.
GPL_ONLY_QT_MODULES: dict[str, str] = {
    "Qt Canvas Painter": "canvaspainter",
    "Qt CoAP": "coap",
    "Qt Graphs": "graphs",
    "Qt GRPC": "grpc",
    "Qt HTTP Server": "httpserver",
    "Qt Lottie Animation": "lottie",
    "Qt MQTT": "mqtt",
    "Qt Network Authorization": "networkauth",
    "Qt Qml Compiler": "qmlcompiler",
    "Qt Quick 3D": "quick3d",
    "Qt Quick 3D Physics": "quick3dphysics",
    "Qt Quick Timeline": "quicktimeline",
    "Qt Virtual Keyboard": "virtualkeyboard",
    "Qt Wayland Compositor": "waylandcompositor",
}

# GPL-only modules that the licensing page does not list (see the module docstring).
# Module name -> lowercase file-name stem, same convention as above.
# Every Qt library in the PySide6 6.12.1 wheels was checked the same way (SPDX header of a
# source file of the library, LICENSES/ and the module rules of licenseRule.json at tag
# v6.12.1, 2026-12-07); these are the ones with no LGPL that the page does not list.
GPL_ONLY_QT_MODULES_NOT_ON_PAGE: dict[str, str] = {
    # "SPDX-License-Identifier: LicenseRef-Qt-Commercial OR GPL-3.0-only" in
    # https://github.com/qt/qtcharts/blob/v6.12.1/src/charts/qchart.cpp and
    # https://github.com/qt/qtcharts/blob/v6.12.1/src/chartsqml2/declarativeareaseries.cpp
    # (read 2026-12-07); licenseRule.json at that tag gives "src/" the same expression, and
    # LICENSES/ has BSD-3-Clause, GFDL-1.3-no-invariants-only, GPL-3.0-only and
    # LicenseRef-Qt-Commercial, no LGPL. Files: Qt6Charts.dll, Qt6ChartsQml.dll, QtCharts.pyd.
    "Qt Charts": "charts",
    # "SPDX-License-Identifier: LicenseRef-Qt-Commercial OR GPL-3.0-only" in
    # https://github.com/qt/qtdatavis3d/blob/v6.12.1/src/datavisualization/axis/qabstract3daxis.cpp
    # (read 2026-12-07); LICENSES/ at that tag has BSD-3-Clause, GFDL-1.3-no-invariants-only,
    # GPL-3.0-only, LicenseRef-Qt-Commercial and Qt-GPL-exception-1.0, no LGPL.
    "Qt Data Visualization": "datavisualization",
    # The Qt Designer libraries (Qt6Designer.dll, Qt6DesignerComponents.dll, QtDesigner.pyd):
    # "SPDX-License-Identifier: LicenseRef-Qt-Commercial OR GPL-3.0-only WITH
    # Qt-GPL-exception-1.0" in
    # https://github.com/qt/qttools/blob/v6.12.1/src/designer/src/lib/sdk/abstractformeditor.cpp
    # and .../src/designer/src/components/formeditor/formeditor.cpp (read 2026-12-07).
    # licenseRule.json at that tag gives "src/designer/" that expression; only
    # "src/designer/src/lib/uilib/" and "src/designer/src/plugins/" get the LGPL one. The
    # exception covers output of the tool, not linking, so this is no LGPL offer: the same
    # expression as Qt Qml Compiler (src/qmlcompiler/ in qtdeclarative), which the page lists.
    "Qt Designer": "designer",
}

ALL_GPL_ONLY_QT_MODULES: dict[str, str] = GPL_ONLY_QT_MODULES | GPL_ONLY_QT_MODULES_NOT_ON_PAGE

# Native files of GPL-only modules whose names do not start with ``qt`` + the module stem.
# "parent folder/file-name stem" (lowercase; the stem as :func:`_native_stem` gives it, without
# the ``lib`` prefix and the suffix) -> module name. Source: licenseRule.json at tag v6.12.1
# gives "src/" of qtquick3d and qtlottie "LicenseRef-Qt-Commercial OR GPL-3.0-only", and so do
# the SPDX headers of src/plugins/assetimporters/assimp/assimpimporter.cpp,
# src/plugins/qmldbg_quick3dprofiler/qquick3dprofileradapter.cpp (qtquick3d) and
# src/plugins/vectorimageformats/lottie/main.cpp (qtlottie) (read 2026-12-07). The names are
# the ones in the PySide6 6.12.1 wheels: assimp.dll in PySide6/plugins/ on Windows,
# libassimp.so in PySide6/Qt/plugins/ on Linux (and the same for the other two).
# TODO(source): the Linux wheel also ships Qt Wayland Compositor helpers whose names do not
# follow the stem (libQt6WaylandEglCompositorHwIntegration.so.6 and
# plugins/wayland-graphics-integration-server/libqt-wayland-compositor-*.so). Their license
# has not been read from the qtwayland sources yet, so they are not listed (issue #737).
GPL_ONLY_QT_FILES_OTHER_NAMES: dict[str, str] = {
    "assetimporters/assimp": "Qt Quick 3D",
    "qmltooling/qmldbg_quick3dprofiler": "Qt Quick 3D",
    "vectorimageformats/qlottievectorimage": "Qt Lottie Animation",
}

# Windows DLLs and Python extensions, macOS libraries, and Linux shared objects with an
# optional version after ``.so`` (``libQt6Charts.so.6``, ``libQt6Charts.so.6.12.1``).
_NATIVE_SUFFIX = re.compile(r"\.(?:dll|pyd|dylib|so(?:\.\d+)*)$")


def _module_for(rest: str) -> str | None:
    """The GPL-only module whose stem starts ``rest`` (longest stem wins), else ``None``."""
    matches = [
        (len(module_stem), module)
        for module, module_stem in ALL_GPL_ONLY_QT_MODULES.items()
        if rest.startswith(module_stem)
    ]
    return max(matches)[1] if matches else None  # quick3dphysics before quick3d


def _without_qt_prefix(name: str) -> str:
    for prefix in ("qt6", "qt"):
        if name.startswith(prefix):
            return name[len(prefix) :]
    return name


def _native_stem(filename: str) -> str | None:
    """Lowercase stem of a native file, without the Linux ``lib`` prefix, else ``None``.

    ``Qt6Charts.dll`` and ``libQt6Charts.so.6`` give ``qt6charts``; ``QtCharts.pyd`` and
    ``QtCharts.abi3.so`` give ``qtcharts``. Files that are not native give ``None``.
    """
    name = filename.lower()
    if not _NATIVE_SUFFIX.search(name):
        return None
    return name.split(".", 1)[0].removeprefix("lib")


def gpl_only_module(filename: str) -> str | None:
    """The GPL-only module a native file belongs to, judged by its name, else ``None``."""
    stem = _native_stem(filename)
    if stem is None or not stem.startswith("qt"):
        return None
    return _module_for(_without_qt_prefix(stem))


def _qml_module(parts: list[str]) -> str | None:
    """GPL-only module of a file under the QML folder of PySide6 (any file type), else ``None``.

    The QML folder is ``PySide6/qml/`` in the Windows wheel and ``PySide6/Qt/qml/`` in the
    Linux one. QML modules sit at ``qml/<URI as folders>``: ``QtCharts/``, ``QtDataVisualization/``,
    ``QtGraphs/``, ``QtQuick3D/``, ``QtQuick/VirtualKeyboard/``, ``QtQuick/Timeline/``. Their
    plugin DLLs do not follow the ``qt<stem>`` naming (``graphsplugin.dll``,
    ``virtualkeyboardplugin.dll``), so the folder decides. Only the first folder, and the
    second one below ``QtQuick``, are looked at: deeper ``designer`` folders are Qt Design
    Studio files of LGPL modules, not Qt Designer.
    """
    for i in range(len(parts) - 2):
        if parts[i] != "pyside6":
            continue
        if parts[i + 1] == "qml":
            folders = parts[i + 2 : -1]
            break
        if parts[i + 1 : i + 3] == ["qt", "qml"]:
            folders = parts[i + 3 : -1]
            break
    else:
        return None
    if not folders:
        return None
    first = _without_qt_prefix(folders[0])
    candidates = [first]
    if folders[0] == "qtquick" and len(folders) > 1:
        candidates += [first + folders[1], folders[1]]
    for candidate in candidates:
        module = _module_for(candidate)
        if module:
            return module
    return None


def gpl_only_module_in_path(path: str) -> str | None:
    """The GPL-only module a bundled file belongs to, else ``None``.

    ``path`` is relative (bundle path or PyInstaller destination name), with ``/`` or ``\\``.
    Checks the native file name (:func:`gpl_only_module`), the files of
    ``GPL_ONLY_QT_FILES_OTHER_NAMES`` and every file under ``PySide6/qml/`` or
    ``PySide6/Qt/qml/`` of a GPL-only QML module.
    """
    parts = [p for p in path.replace("\\", "/").lower().split("/") if p]
    if not parts:
        return None
    module = gpl_only_module(parts[-1])
    if module:
        return module
    stem = _native_stem(parts[-1])
    if stem is not None and len(parts) > 1:
        module = GPL_ONLY_QT_FILES_OTHER_NAMES.get(f"{parts[-2]}/{stem}")
        if module:
            return module
    return _qml_module(parts)


def find_gpl_only_files(bundle: Path) -> list[tuple[str, str]]:
    """``(posix path relative to bundle, module name)`` for each offending file, sorted."""
    found = []
    for path in sorted(bundle.rglob("*")):
        if path.is_file():
            rel = path.relative_to(bundle).as_posix()
            module = gpl_only_module_in_path(rel)
            if module:
                found.append((rel, module))
    return found


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("bundle", type=Path, help="onedir bundle directory (dist/mrfoundry)")
    parser.add_argument("--warn-only", action="store_true", help="report but exit 0")
    args = parser.parse_args(argv)
    if not args.bundle.is_dir():
        print(f"error: {args.bundle} is not a directory", file=sys.stderr)
        return 1
    found = find_gpl_only_files(args.bundle)
    if not found:
        print(
            f"OK: no GPL-only Qt module in {args.bundle} "
            f"(list: {QT_LICENSING_URL} plus {', '.join(GPL_ONLY_QT_MODULES_NOT_ON_PAGE)})"
        )
        return 0
    level = "warning" if args.warn_only else "error"
    print(
        f"::{level}::{len(found)} file(s) of Qt modules available only under the GPL in the bundle"
    )
    for rel, module in found:
        print(f"  {rel}  ({module})")
    print(
        f"Source of the module list: {QT_LICENSING_URL}, plus modules it does not list "
        "(GPL_ONLY_QT_MODULES_NOT_ON_PAGE in tools/check_qt_gpl_only.py)"
    )
    return 0 if args.warn_only else 1


if __name__ == "__main__":
    sys.exit(main())
