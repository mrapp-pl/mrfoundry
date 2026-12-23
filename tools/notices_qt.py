"""Notices for Qt 6, Qt for Python (PySide6, Shiboken6) and ``opengl32sw.dll`` in the bundle.

The PySide6 wheels declare ``LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only`` but ship only
``LicenseRef-Qt-Commercial.txt`` (issue #30, comment 7438554470, point 4). This module adds:

- the LGPL-3.0 and GPL-3.0 texts, copied from the Qt sources at the tag of the Qt version that
  PySide6 6.12.1 wraps;
- one entry per group of Qt files in the bundle (``UNITS``), with the license expression from
  the SPDX header of one source file of that group;
- the third-party code that Qt lists for those groups (``qt_attribution.json`` files of the Qt
  sources; texts from the license files they name);
- Mesa llvmpipe (``opengl32sw.dll``, Qt's software OpenGL) and the LLVM code inside it.

Facts only: this file states what the sources say and draws no legal conclusion.

Which files are in the bundle: the ``native-binaries-inventory`` artifact of Build Windows run
47731828601 (main at f2e38fc, after PR #192 left unused Qt modules out of the bundle and PR #205
left out Qt Data Visualization). The Qt files listed in ``UNITS`` and opengl32sw.dll are exactly
the PySide6 and shiboken6 native files of that inventory (apart from the VC++ runtime DLLs, see the
Microsoft Visual C++ Runtime entry). The SHA-256 of Qt6Core.dll, Qt6Gui.dll and opengl32sw.dll in
the inventory equal those of the files in the locked PySide6 6.12.1 wheels.

Which Qt sources: the SPDX SBOMs inside the wheels (``pyside6_essentials-6.12.1.dist-info/
sboms/*.spdx``) name qtbase ``5af1a37e`` and qtsvg ``ce2d978``; on the GitHub mirrors these are
the ``v6.12.1`` tags.

Leaving a group of files out of the bundle is a one-line removal from ``UNITS``: third-party
entries are only emitted for the groups that remain.

Third-party entries of qtbase that are NOT listed, because their ``QtUsage`` (quoted) names a
platform or a module that is not in the bundle: Native Style for Android ("Used in Android
platform plugin."), Gradle wrapper (tools), forkfd ("Used on most Unix platforms in Qt Core."),
Pixman ("Used in Qt GUI on ARM NEON."), SQLite ("Used in Qt SQL Lite plugin."), DejaVu Fonts
("Used for WebAssembly platform."), XCB-XInput (XCB platform plugin), QEventDispatcher on macOS,
Cocoa Platform Plugin (macOS), libdbus-1 headers (Qt D-Bus), LibJPEG-turbo (qjpeg plugin), The
Public Suffix List and libpsl (Qt Network), and the Wayland, testlib and build-tool
(cmake/3rdparty) entries. qtsvg has no qt_attribution.json outside examples;
the one third-party statement of qtsvg (src/svg/REUSE.toml, for qsvghandler.cpp) has an entry.

Qt's own translation files (``PySide6/translations/*.qm``) are listed by the "Qt translations"
unit. They are in the native-binaries inventory (``tools/native_binaries_inventory.py`` lists
them next to the binaries); the unit's ``basis`` text says where the license expression comes
from (qttranslations v6.12.1 licenseRule.json, the .ts files have no header). The spec keeps
only the app's languages; PyInstaller's PySide6 hook collected 99 files (``qt_*.qm``,
``qt_help_*.qm``, ``qtbase_*.qm``) before that.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError, distribution
from typing import Any

PYSIDE6_VERSION = "6.12.1"  # the version all facts below were checked for
QT_VERSION = "6.12.1"
INVENTORY_RUN_URL = "https://github.com/mrapp-pl/mrfoundry/actions/runs/47731828601"
QT_LICENSING_PAGE = "https://doc.qt.io/qt-6/licensing.html"
QT_THIRD_PARTY_PAGE = "https://doc.qt.io/qt-6/licenses-used-in-qt.html"


@dataclass(frozen=True)
class UpstreamFile:
    """One upstream text: ``url`` is a permalink, ``blob`` the git blob SHA-1 of the file.

    ``extract`` is empty for a byte-for-byte copy of the file at ``url``; otherwise it says which
    part of that file the text is (``blob`` is then the SHA-1 of the whole source file).
    """

    url: str
    blob: str
    text: str
    extract: str = ""

    @property
    def content(self) -> bytes:
        return self.text.encode("utf-8")


@dataclass(frozen=True)
class ThirdParty:
    """Third-party code that Qt lists (one ``qt_attribution.json`` entry or one component)."""

    key: str
    name: str
    version: str
    license_id: str
    usage: str  # where Qt says it is used, quoted
    copyright: str  # the ``Copyright`` field of the attribution, quoted ("" when there is none)
    source: str  # URL of the attribution file (or the page listing the component)
    files: tuple[tuple[str, str], ...]  # (file name in the output, key in TEXTS)
    remark: str = ""


@dataclass(frozen=True)
class Unit:
    """A group of Qt files in the bundle that are listed and removed together."""

    name: str
    files: tuple[str, ...]  # paths under _internal/ (Qt files and PySide6 bindings)
    spdx: str  # the SPDX-License-Identifier of the Qt source file ``spdx_source``
    spdx_source: str
    third_party: tuple[str, ...] = ()  # ThirdParty keys
    remark: str = ""
    # Replaces the standard "inventory ... SPDX header" sentence of the notice, for a group whose
    # files are not in the native-binaries inventory or have no SPDX header.
    basis: str = ""


def git_blob_sha(content: bytes) -> str:
    """The git blob SHA-1 of ``content`` (what GitHub and GitLab report for a file)."""
    return hashlib.sha1(b"blob %d\0" % len(content) + content).hexdigest()


def _qt(repo: str, path: str) -> str:
    return f"https://github.com/qt/{repo}/blob/{_REFS[repo]}/{path}"


_REFS = {
    "qtbase": "v6.12.1",
    "qtdeclarative": "v6.12.1",
    "qtsvg": "v6.12.1",
    "qtimageformats": "v6.12.1",
    "qttranslations": "v6.12.1",
    "qtwebengine": "3a2e0225bb1a65795dcbd4b150279085d19d956a",
}
_PYSIDE = "https://code.qt.io/cgit/pyside/pyside-setup.git/tree/{}?h=v6.12.1"
_LGPL_OR_GPL = "LicenseRef-Qt-Commercial OR LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only"
_P = "PySide6/"
_PLUGINS = "PySide6/plugins/"
# Catalog names (without .qm) of the Qt translations that stay in the bundle: the catalogs that
# PyInstaller's PySide6 hook collects (qt, qt_help, qtbase) in the app's languages.
# installer/mrfoundry.spec drops all other languages; a test keeps the two in step.
QT_TRANSLATION_CATALOGS = tuple(
    f"{catalog}_{lang}" for catalog in ("qt", "qt_help", "qtbase") for lang in ("en", "pl")
)

# The PySide6 bindings (Qt*.pyd) carry the expression of their pyside-setup typesystem file
# (checked for QtCore and QtDataVisualization: _LGPL_OR_GPL); the Qt*.dll files and plugins
# carry the expression of the Qt source named in ``spdx_source``.
UNITS: tuple[Unit, ...] = (
    Unit(
        "Qt for Python runtime (PySide6 and Shiboken6)",
        (_P + "pyside6.abi3.dll", "shiboken6/shiboken6.abi3.dll", "shiboken6/Shiboken.pyd"),
        _LGPL_OR_GPL,
        _PYSIDE.format("sources/pyside6/libpyside/pyside.cpp"),
        remark=(
            "libshiboken (sources/shiboken6/libshiboken/basewrapper.cpp) carries the same "
            "expression."
        ),
    ),
    Unit(
        "Qt Core",
        (_P + "Qt6Core.dll", _P + "QtCore.pyd"),
        _LGPL_OR_GPL,
        _qt("qtbase", "src/corelib/kernel/qobject.cpp"),
        (
            "blake2",
            "doubleconversion",
            "easing",
            "md4",
            "md5",
            "pcre2",
            "pcre2-sljit",
            "rfc6234",
            "sha1",
            "sha3_endian",
            "sha3_keccak",
            "siphash",
            "tinycbor",
            "zlib",
            "tlexpected",
            "tika-mimetypes",
            "unicode-character-database",
            "unicode-cldr",
        ),
    ),
    Unit(
        "Qt GUI",
        (_P + "Qt6Gui.dll", _P + "QtGui.pyd"),
        _LGPL_OR_GPL,
        _qt("qtbase", "src/gui/kernel/qguiapplication.cpp"),
        (
            "aglfn",
            "d3d12memoryallocator",
            "emoji-segmenter",
            "freetype",
            "freetype-zlib",
            "freetype-bdf",
            "freetype-pcf",
            "grayraster",
            "harfbuzz-ng",
            "icc-srgb-color-profile",
            "libpng",
            "md4c",
            "opengl-headers",
            "opengl-es2-headers",
            "rhi-miniengine-d3d12-mipmap",
            "smooth-scaling-algorithm",
            "vulkan-xml-spec",
            "vulkanmemoryallocator",
            "xserverhelper",
            "xsvg",
        ),
        remark=(
            "Qt's libpng attribution says 'Used in the qpng image plugin'; the bundle has no "
            "qpng plugin, and Qt6Gui.dll contains libpng message strings ('libpng warning')."
        ),
    ),
    Unit(
        "Qt GUI platform plugins (windows minimal offscreen)",
        (
            _PLUGINS + "platforms/qwindows.dll",
            _PLUGINS + "platforms/qminimal.dll",
            _PLUGINS + "platforms/qoffscreen.dll",
        ),
        _LGPL_OR_GPL,
        _qt("qtbase", "src/plugins/platforms/windows/qwindowsintegration.cpp"),
        ("wintab",),
    ),
    Unit(
        "Qt OpenGL",
        (_P + "Qt6OpenGL.dll", _P + "QtOpenGL.pyd"),
        _LGPL_OR_GPL,
        _qt("qtbase", "src/opengl/qopenglbuffer.cpp"),
    ),
    Unit(
        "Qt OpenGL Widgets",
        (_P + "Qt6OpenGLWidgets.dll", _P + "QtOpenGLWidgets.pyd"),
        _LGPL_OR_GPL,
        _qt("qtbase", "src/openglwidgets/qopenglwidget.cpp"),
    ),
    Unit(
        "Qt Widgets",
        (_P + "Qt6Widgets.dll", _P + "QtWidgets.pyd", _PLUGINS + "styles/qmodernwindowsstyle.dll"),
        _LGPL_OR_GPL,
        _qt("qtbase", "src/widgets/kernel/qapplication.cpp"),
    ),
    Unit(
        "Qt SVG",
        (_P + "Qt6Svg.dll", _P + "QtSvg.pyd"),
        _LGPL_OR_GPL,
        _qt("qtsvg", "src/svg/qsvgrenderer.cpp"),
        ("qtsvg-usc-isi",),
    ),
    Unit(
        "Qt translations (qt, qt_help and qtbase catalogs, en and pl)",
        tuple(f"PySide6/translations/{name}.qm" for name in QT_TRANSLATION_CATALOGS),
        _LGPL_OR_GPL,
        _qt("qttranslations", "licenseRule.json"),
        basis=(
            "Compiled Qt message catalogs (.qm) of the languages the app supports "
            "(without_unused_qt_translations in installer/mrfoundry.spec), from the "
            "PySide6_Essentials "
            "6.12.1 wheel. They are listed in the native-binaries inventory. The qttranslations "
            "sources (tag v6.12.1) carry no license header: qtbase_pl.ts (blob "
            "e74661e0e8c9fea8fc4a8fa1ee6f08610b5506f1), qt_pl.ts (blob "
            "6aa54f385401acbacc5dc8d8c8532251c6cc46d0) and qt_help_pl.ts (blob "
            "f6650c1c64c8f3d78979575adb22a7c335025149) contain no SPDX, license or copyright "
            "line (qtbase_pl.ts only has the text of Qt's About dialog). The license expression "
            "is therefore the default entry ('All other files', file type 'module and plugin') "
            f"of {_qt('qttranslations', 'licenseRule.json')} (blob "
            "103d429b814908015e7e44f9c9d9636ff0f29eea). The LICENSES folder of qttranslations "
            "holds GPL-3.0-only, LicenseRef-Qt-Commercial, BSD-3-Clause and Qt-GPL-exception-1.0 "
            "but no LGPL-3.0 text; the LGPL-3.0 text is the one of qtbase (see the 'Qt 6 and Qt "
            "for Python - LGPL-3.0 and GPL-3.0 texts' entry). Checked: pyside6-lrelease 6.12.1 "
            "applied to those three .ts files gives .qm files byte-identical to qtbase_pl.qm, "
            "qt_pl.qm and qt_help_pl.qm of the wheel. The English catalogs are built from an "
            "empty .ts file (translations/CMakeLists.txt, generate_empty_ts_file) and hold no "
            "translated text."
        ),
        remark=(
            "Qt catalogs of other languages are left out of the bundle (99 qt, qt_help and "
            "qtbase files before, 6 now)."
        ),
    ),
)

# The names of these files are kept out of ``UNITS`` on purpose: they are not Qt modules.
OPENGL32SW = "PySide6/opengl32sw.dll"
OPENGL32SW_SHA256 = "f1bc949f81f758f4c22357cf157e30409caf104d3c6b7293c15bd27c79434b9b"


def installed_pyside6_version() -> str | None:
    """The version of the installed PySide6 distribution, or None."""
    try:
        return distribution("PySide6").version
    except PackageNotFoundError:
        return None


def _safe(name: str) -> str:
    """``name`` without characters that cannot be in a Windows folder name."""
    return "".join("-" if ch in '<>:"/\\|?*' else ch for ch in name)


def _version_todo(installed: str | None) -> str:
    if installed == PYSIDE6_VERSION:
        return ""
    return (
        f"TODO(source): the installed PySide6 is {installed}, not {PYSIDE6_VERSION}; the facts "
        f"below were checked for PySide6 {PYSIDE6_VERSION} (Qt {QT_VERSION}). "
    )


def _license_files(license_file_cls: Any, files: tuple[tuple[str, str], ...]) -> list[Any]:
    return [license_file_cls(name, TEXTS[key].content) for name, key in files]


def _texts_note(files: tuple[tuple[str, str], ...]) -> str:
    parts = []
    for name, key in files:
        source = TEXTS[key]
        how = f" ({source.extract})" if source.extract else " (verbatim)"
        parts.append(f"{name}: {source.url}{how}")
    return "Texts: " + "; ".join(parts) + "."


def qt_notices(notice_cls: Any, license_file_cls: Any, installed: str | None = None) -> list[Any]:
    """Notices for the Qt files in ``UNITS``, their third-party code and opengl32sw.dll.

    ``notice_cls`` and ``license_file_cls`` are ``PackageNotice`` and ``LicenseFile`` of
    ``third_party_licenses`` (passed in, so that this module does not import that tool).
    """
    version = installed_pyside6_version() if installed is None else installed
    todo = _version_todo(version)
    found: list[Any] = []
    found.append(
        notice_cls(
            name="Qt 6 and Qt for Python - LGPL-3.0 and GPL-3.0 texts",
            version=QT_VERSION,
            license_expression=None,
            license_field="texts of LGPL-3.0-only and GPL-3.0-only (see the Qt 6 entries)",
            classifiers=[],
            home_page="https://www.qt.io/",
            license_files=_license_files(license_file_cls, QT_LICENSE_TEXTS),
            note=(
                f"{todo}The license texts that the Qt module entries below refer to "
                "('Qt 6 - ...'). The LGPL-3.0 text incorporates the GPL-3.0 text by reference. "
                "The files are byte-identical in the LICENSES folders of qtbase and qtsvg "
                "v6.12.1 and pyside-setup v6.12.1. " + _texts_note(QT_LICENSE_TEXTS)
            ),
        )
    )
    users: dict[str, list[str]] = {}
    for unit in UNITS:
        for key in unit.third_party:
            users.setdefault(key, []).append(unit.name)
        listed = [_THIRD_PARTY[key].name for key in unit.third_party]
        if unit.basis:
            note = f"{todo}Files in the bundle (under _internal/): {', '.join(unit.files)}. "
            note += unit.basis + " "
        else:
            note = (
                f"{todo}Files in the bundle (under _internal/, inventory of {INVENTORY_RUN_URL}): "
                f"{', '.join(unit.files)}. License expression: the SPDX-License-Identifier of "
                f"{unit.spdx_source}. "
            )
        if listed:
            note += f"Third-party code that Qt lists for these files: {', '.join(listed)}. "
        if unit.remark:
            note += unit.remark
        found.append(
            notice_cls(
                name=f"Qt 6 - {unit.name}",
                version=QT_VERSION,
                license_expression=unit.spdx,
                license_field=None,
                classifiers=[],
                home_page="https://www.qt.io/",
                note=note.strip(),
            )
        )
    for key, unit_names in users.items():
        tp = _THIRD_PARTY[key]
        note = (
            f"{todo}Third-party code in {', '.join(unit_names)} (Qt {QT_VERSION}), as listed "
            f"in {tp.source}. Qt's usage statement: '{tp.usage}'. "
        )
        if tp.version == "unversioned":
            note += "The attribution states no version. "
        if tp.copyright:
            end = "" if tp.copyright.endswith(".") else "."
            note += f"Copyright (from the attribution): {tp.copyright}{end} "
        note += _texts_note(tp.files)
        if tp.remark:
            note += " " + tp.remark
        found.append(
            notice_cls(
                name=_safe(tp.name),
                version=tp.version,
                license_expression=tp.license_id,
                license_field=None,
                classifiers=[],
                home_page=tp.source,
                license_files=_license_files(license_file_cls, tp.files),
                note=note,
            )
        )
    for tp in OPENGL32SW_COMPONENTS:
        found.append(
            notice_cls(
                name=tp.name,
                version=tp.version,
                license_expression=None,
                license_field=tp.license_id,
                classifiers=[],
                home_page=tp.source,
                license_files=_license_files(license_file_cls, tp.files),
                note=f"{todo}{tp.usage} {tp.remark} {_texts_note(tp.files)}",
            )
        )
    return found


# --- Generated data: everything below was fetched by script from the URLs given. ---

QT_LICENSE_TEXTS: tuple[tuple[str, str], ...] = (
    ("LGPL-3.0-only.txt", "qtbase/LICENSES/LGPL-3.0-only.txt"),
    ("GPL-3.0-only.txt", "qtbase/LICENSES/GPL-3.0-only.txt"),
)

THIRD_PARTY: tuple[ThirdParty, ...] = (
    ThirdParty(
        key="blake2",
        name="BLAKE2 (reference implementation) (in Qt)",
        version="ed1974ea83433eba7b2d95c5dcd9ac33cb847913",
        license_id="CC0-1.0 OR Apache-2.0",
        usage="Used in Qt Core (QCryptographicHash).",
        copyright="Copyright 2012, Samuel Neves <sneves@dei.uc.pt>",
        source=(
            "https://github.com/qt/qtbase/blob/v6.12.1/src/3rdparty/blake2/qt_attribution.json"
        ),
        files=(("COPYING", "qtbase/src/3rdparty/blake2/COPYING"),),
        remark="",
    ),
    ThirdParty(
        key="doubleconversion",
        name="double-conversion (in Qt)",
        version="3.4.0",
        license_id="BSD-3-Clause",
        usage=(
            "Used in Qt Core. Configure with -system-doubleconversion or -no-doubleconversion to "
            "avoid."
        ),
        copyright="Copyright 2006-2012, the V8 project authors",
        source=(
            "https://github.com/qt/qtbase/blob/v6.12.1/src/3rdparty/double-conversion/qt_attribution.json"
        ),
        files=(("LICENSE", "qtbase/src/3rdparty/double-conversion/LICENSE"),),
        remark="",
    ),
    ThirdParty(
        key="easing",
        name="Easing Equations by Robert Penner (in Qt)",
        version="unversioned",
        license_id="BSD-3-Clause",
        usage="Used in Qt Core (QEasingCurve).",
        copyright="Copyright (c) 2001 Robert Penner",
        source=(
            "https://github.com/qt/qtbase/blob/v6.12.1/src/3rdparty/easing/qt_attribution.json"
        ),
        files=(("LICENSE", "qtbase/src/3rdparty/easing/LICENSE"),),
        remark="",
    ),
    ThirdParty(
        key="md4",
        name="MD4 (in Qt)",
        version="unversioned",
        license_id="CC0-1.0",
        usage="Used in Qt Core (QCryptographicHash).",
        copyright=(
            "Written by Alexander Peslyak - better known as Solar Designer <solar@openwall.com> - "
            "in 2001, and placed in the public domain. There's absolutely no warranty."
        ),
        source=("https://github.com/qt/qtbase/blob/v6.12.1/src/3rdparty/md4/qt_attribution.json"),
        files=(("CC0-1.0.txt", "qtbase/LICENSES/CC0-1.0.txt"),),
        remark=(
            "The attribution names no license file; the text is the file LICENSES/<id>.txt of "
            "qtbase for each license id in 'CC0-1.0'."
        ),
    ),
    ThirdParty(
        key="md5",
        name="MD5 (in Qt)",
        version="unversioned",
        license_id="CC0-1.0",
        usage="Used in Qt Core (QCryptographicHash).",
        copyright=(
            "Written by Colin Plumb in 1993, no copyright is claimed. Ian Jackson "
            "<ian@chiark.greenend.org.uk>."
        ),
        source=("https://github.com/qt/qtbase/blob/v6.12.1/src/3rdparty/md5/qt_attribution.json"),
        files=(("CC0-1.0.txt", "qtbase/LICENSES/CC0-1.0.txt"),),
        remark=(
            "The attribution names no license file; the text is the file LICENSES/<id>.txt of "
            "qtbase for each license id in 'CC0-1.0'."
        ),
    ),
    ThirdParty(
        key="pcre2",
        name="PCRE2 (in Qt)",
        version="10.49",
        license_id="LicenseRef-BSD-3-Clause-with-PCRE2-Binary-Like-Packages-Exception",
        usage="Used in Qt Core (QRegularExpression).",
        copyright=(
            "Copyright (c) 1997-2007 University of Cambridge; Copyright (c) 2007-2024 Philip "
            "Hazel; Copyright (c) 2010-2024 Zoltan Herczeg"
        ),
        source=("https://github.com/qt/qtbase/blob/v6.12.1/src/3rdparty/pcre2/qt_attribution.json"),
        files=(("LICENCE.md", "qtbase/src/3rdparty/pcre2/LICENCE.md"),),
        remark="",
    ),
    ThirdParty(
        key="pcre2-sljit",
        name="PCRE2 - Stack-less Just-In-Time Compiler (in Qt)",
        version="10.49",
        license_id="BSD-2-Clause",
        usage="Used in Qt Core (QRegularExpression).",
        copyright="Copyright Zoltan Herczeg",
        source=("https://github.com/qt/qtbase/blob/v6.12.1/src/3rdparty/pcre2/qt_attribution.json"),
        files=(("LICENSE-SLJIT", "qtbase/src/3rdparty/pcre2/LICENSE-SLJIT"),),
        remark="",
    ),
    ThirdParty(
        key="rfc6234",
        name="Secure Hash Algorithms SHA-384 and SHA-512 (in Qt)",
        version="unversioned",
        license_id="BSD-3-Clause",
        usage="Used in Qt Core (QCryptographicHash and QMessageAuthenticationCode)",
        copyright=(
            "Copyright (c) 2011 IETF Trust and the persons identified as authors of the code."
        ),
        source=(
            "https://github.com/qt/qtbase/blob/v6.12.1/src/3rdparty/rfc6234/qt_attribution.json"
        ),
        files=(("LICENSE", "qtbase/src/3rdparty/rfc6234/LICENSE"),),
        remark="",
    ),
    ThirdParty(
        key="sha1",
        name="Secure Hash Algorithm SHA-1 (in Qt)",
        version="unversioned",
        license_id="LicenseRef-SHA1-Public-Domain",
        usage="Used in Qt Core (QCryptographicHash).",
        copyright=(
            "Copyright (C) Dominik Reichl <dominik.reichl@t-online.de>; Copyright (C) 2016 The Qt "
            "Company Ltd"
        ),
        source=("https://github.com/qt/qtbase/blob/v6.12.1/src/3rdparty/sha1/qt_attribution.json"),
        files=(
            (
                "LicenseRef-SHA1-Public-Domain.txt",
                "qtbase/LICENSES/LicenseRef-SHA1-Public-Domain.txt",
            ),
        ),
        remark=(
            "The attribution names no license file; the text is the file LICENSES/<id>.txt of "
            "qtbase for each license id in 'LicenseRef-SHA1-Public-Domain'."
        ),
    ),
    ThirdParty(
        key="sha3_endian",
        name="Secure Hash Algorithm SHA-3 - brg_endian (in Qt)",
        version="1.0.0",
        license_id="BSD-2-Clause",
        usage="Used in Qt Core (QCryptographicHash).",
        copyright=("Copyright (c) 1998-2013, Brian Gladman, Worcester, UK. All rights reserved."),
        source=("https://github.com/qt/qtbase/blob/v6.12.1/src/3rdparty/sha3/qt_attribution.json"),
        files=(("BRG_ENDIAN_LICENSE", "qtbase/src/3rdparty/sha3/BRG_ENDIAN_LICENSE"),),
        remark="",
    ),
    ThirdParty(
        key="sha3_keccak",
        name="Secure Hash Algorithm SHA-3 - Keccak (in Qt)",
        version="3.2",
        license_id="CC0-1.0",
        usage="Used in Qt Core (QCryptographicHash).",
        copyright=(
            "Guido Bertoni, Joan Daemen, Michaël Peeters and Gilles Van Assche. To the extent "
            "possible under law, the implementers have waived all copyright and related or "
            "neighboring rights to the source code in this file."
        ),
        source=("https://github.com/qt/qtbase/blob/v6.12.1/src/3rdparty/sha3/qt_attribution.json"),
        files=(("CC0_LICENSE", "qtbase/src/3rdparty/sha3/CC0_LICENSE"),),
        remark="",
    ),
    ThirdParty(
        key="siphash",
        name="SipHash Algorithm (in Qt)",
        version="unversioned",
        license_id="CC0-1.0",
        usage="Used in Qt Core (QHash)",
        copyright=(
            "Copyright (C) 2012-2014 Jean-Philippe Aumasson; Copyright (C) 2012-2014 Daniel J. "
            "Bernstein <djb@cr.yp.to>; Copyright (C) 2016 Intel Corporation"
        ),
        source=(
            "https://github.com/qt/qtbase/blob/v6.12.1/src/3rdparty/siphash/qt_attribution.json"
        ),
        files=(("CC0-1.0.txt", "qtbase/LICENSES/CC0-1.0.txt"),),
        remark=(
            "The attribution names no license file; the text is the file LICENSES/<id>.txt of "
            "qtbase for each license id in 'CC0-1.0'."
        ),
    ),
    ThirdParty(
        key="tinycbor",
        name="TinyCBOR (in Qt)",
        version="7.1",
        license_id="MIT",
        usage="Used for QCborStreamReader and QCborStreamWriter.",
        copyright="Copyright (C) 2015-2026 Intel Corporation",
        source=(
            "https://github.com/qt/qtbase/blob/v6.12.1/src/3rdparty/tinycbor/qt_attribution.json"
        ),
        files=(("LICENSE", "qtbase/src/3rdparty/tinycbor/LICENSE"),),
        remark="",
    ),
    ThirdParty(
        key="zlib",
        name="Data Compression Library (zlib) (in Qt)",
        version="1.4",
        license_id="Zlib",
        usage=(
            "Optionally used in Qt Core and development tools. Configure with -system-zlib to "
            "avoid."
        ),
        copyright="(C) 1995-2026 Jean-loup Gailly and Mark Adler",
        source=("https://github.com/qt/qtbase/blob/v6.12.1/src/3rdparty/zlib/qt_attribution.json"),
        files=(("LICENSE", "qtbase/src/3rdparty/zlib/LICENSE"),),
        remark="",
    ),
    ThirdParty(
        key="tlexpected",
        name="tl-expected (in Qt)",
        version="41d3e1f48d682992a2230b2a715bca38b848b269",
        license_id="CC0-1.0",
        usage="Available as a private type in all Qt modules",
        copyright=(
            "To the extent possible under law, Sy Brand has waived all copyright and related or "
            "neighboring rights to the expected library. This work is published from: United "
            "Kingdom."
        ),
        source=("https://github.com/qt/qtbase/blob/v6.12.1/src/corelib/global/qt_attribution.json"),
        files=(("CC0-1.0.txt", "qtbase/LICENSES/CC0-1.0.txt"),),
        remark=(
            "The attribution names no license file; the text is the file LICENSES/<id>.txt of "
            "qtbase for each license id in 'CC0-1.0'."
        ),
    ),
    ThirdParty(
        key="tika-mimetypes",
        name="Apache Tika MimeType Definitions (in Qt)",
        version="c29724782854bb5a319f4a1940d0828a58ace3f9",
        license_id="Apache-2.0",
        usage=(
            "Qt Core uses a copy of the Apache Tika MimeType Definitions if shared-mime-info "
            "isn't installed on the system."
        ),
        copyright="Copyright 2026 The Apache Software Foundation",
        source=(
            "https://github.com/qt/qtbase/blob/v6.12.1/src/corelib/mimetypes/3rdparty/qt_attribution.json"
        ),
        files=(("Apache-2.0.txt", "qtbase/LICENSES/Apache-2.0.txt"),),
        remark=(
            "The attribution names no license file; the text is the file LICENSES/<id>.txt of "
            "qtbase for each license id in 'Apache-2.0'."
        ),
    ),
    ThirdParty(
        key="unicode-character-database",
        name="Unicode Character Database (UCD) (in Qt)",
        version="36",
        license_id="Unicode-3.0",
        usage=(
            "Qt Core uses data obtained from UCD files for working with characters and strings."
        ),
        copyright="Copyright (C) 1991-2025 Unicode, Inc.",
        source=("https://github.com/qt/qtbase/blob/v6.12.1/src/corelib/text/qt_attribution.json"),
        files=(("Unicode-3.0.txt", "qtbase/LICENSES/Unicode-3.0.txt"),),
        remark=(
            "The attribution names no license file; the text is the file LICENSES/<id>.txt of "
            "qtbase for each license id in 'Unicode-3.0'."
        ),
    ),
    ThirdParty(
        key="unicode-cldr",
        name="Unicode Common Locale Data Repository (CLDR) (in Qt)",
        version="v48.2",
        license_id="Unicode-3.0",
        usage="Used in Qt Core (QTimeZone, QLocale).",
        copyright="Copyright (C) 2004-2025 Unicode, Inc.",
        source=("https://github.com/qt/qtbase/blob/v6.12.1/src/corelib/text/qt_attribution.json"),
        files=(("Unicode-3.0.txt", "qtbase/LICENSES/Unicode-3.0.txt"),),
        remark=(
            "The attribution names no license file; the text is the file LICENSES/<id>.txt of "
            "qtbase for each license id in 'Unicode-3.0'."
        ),
    ),
    ThirdParty(
        key="aglfn",
        name="Adobe Glyph List For New Fonts (in Qt)",
        version="1.7",
        license_id="BSD-3-Clause",
        usage=(
            "Used by PDF generator to make it easier for reader applications to resolve the "
            "original contents of rendered text."
        ),
        copyright="Copyright 2002, 2003, 2005, 2006, 2008, 2010, 2015 Adobe Systems",
        source=("https://github.com/qt/qtbase/blob/v6.12.1/src/gui/text/qt_attribution.json"),
        files=(("LICENSE.AGLFN.txt", "qtbase/src/gui/text/LICENSE.AGLFN.txt"),),
        remark="",
    ),
    ThirdParty(
        key="d3d12memoryallocator",
        name="D3D12 Memory Allocator (in Qt)",
        version="v3.1.0",
        license_id="MIT",
        usage="Memory management for the D3D12 backend of QRhi.",
        copyright=("Copyright (c) 2019-2026 Advanced Micro Devices, Inc. All rights reserved."),
        source=(
            "https://github.com/qt/qtbase/blob/v6.12.1/src/3rdparty/D3D12MemoryAllocator/qt_attribution.json"
        ),
        files=(("LICENSE.txt", "qtbase/src/3rdparty/D3D12MemoryAllocator/LICENSE.txt"),),
        remark="",
    ),
    ThirdParty(
        key="emoji-segmenter",
        name="Emoji Segmenter (in Qt)",
        version="0.4.0",
        license_id="Apache-2.0",
        usage=(
            "Used in QtGui for parsing complex emoji sequences. Can be configured using the "
            "-emojisegmenter option."
        ),
        copyright="Copyright 2019 Google LLC",
        source=(
            "https://github.com/qt/qtbase/blob/v6.12.1/src/3rdparty/emoji-segmenter/qt_attribution.json"
        ),
        files=(("Apache-2.0.txt", "qtbase/LICENSES/Apache-2.0.txt"),),
        remark=(
            "The attribution names no license file; the text is the file LICENSES/<id>.txt of "
            "qtbase for each license id in 'Apache-2.0'."
        ),
    ),
    ThirdParty(
        key="freetype",
        name="Freetype 2 (in Qt)",
        version="2.15.0",
        license_id="FTL OR GPL-2.0-only",
        usage=(
            "Optionally used in Qt GUI and platform plugins. Configure with -no-freetype, or "
            "-system-freetype to avoid."
        ),
        copyright=(
            "Copyright (c) 2007-2014 Adobe Systems Incorporated; Copyright (c) 2004-2026 Albert "
            "Chin-A-Young; Copyright (c) 2018-2026 Armin Hasitzka, David Turner, Robert Wilhelm, "
            "and Werner Lemberg; Copyright (c) 2000 Computing Research Labs, New Mexico State "
            "University; Copyright (c) 1996-2026 David Turner, Robert Wilhelm, Dominik Röttsches, "
            "and Werner Lemberg; Copyright (c) 2004-2026 David Turner, Robert Wilhelm, Werner "
            "Lemberg and George Williams; Copyright (c) 2022-2026 David Turner, Robert Wilhelm, "
            "Werner Lemberg, and Moazin Khatti; Copyright (c) 2008-2026 David Turner, Robert "
            "Wilhelm, Werner Lemberg, and suzuki toshiya; Copyright (c) 2003-2026 David Turner, "
            "Robert Wilhelm, and Werner Lemberg; Copyright (c) 2005-2026 David Turner; Copyright "
            "(c) 2007-2026 Derek Clegg and Michael Toftdal; Copyright (c) 2007 Dmitry Timoshkov "
            "for Codeweavers; Copyright (c) 2001-2015 Francesco Zappa Nardelli; Copyright (c) "
            "2005, 2007, 2008, 2013 George Williams; Copyright (c) 2013-2026 Google, Inc. Google "
            "Author(s) Behdad Esfahbod and Stuart Gill; Copyright (c) 2013-2022 Google, Inc.; "
            "Copyright (c) 2003 Huw D M Davies for Codeweavers; Copyright (c) 2010-2026 Joel "
            "Klinghed; Copyright (c) 1996-2026 Just van Rossum, David Turner, Robert Wilhelm, and "
            "Werner Lemberg; Copyright (c) 2003-2026 Masatake YAMATO and Redhat K.K.; Copyright "
            "(c) 2004-2026 Masatake YAMATO, Redhat K.K, David Turner, Robert Wilhelm, and Werner "
            "Lemberg; Copyright (c) 2019-2026 Nikhil Ramakrishnan, David Turner, Robert Wilhelm, "
            "and Werner Lemberg; Copyright (c) 2009-2026 Oran Agra and Mickey Gabel; Copyright "
            "(c) 2007-2026 Rahul Bhalerao <rahul.bhalerao@redhat.com>; Copyright (c) 2002-2026 "
            "Roberto Alameda; Copyright (c) 2015-2026 Werner Lemberg; Copyright (c) 2004-2026 "
            "suzuki toshiya, Masatake YAMATO, Red Hat K.K., David Turner, Robert Wilhelm, and "
            "Werner Lemberg; Copyright (c) 2019 nyorain; Copyright (c) 2022-2026 David Turner, "
            "Robert Wilhelm, Werner Lemberg, George Williams, and Dominik Röttsches; Copyright "
            "(C) 2009, 2023 Red Hat, Inc."
        ),
        source=(
            "https://github.com/qt/qtbase/blob/v6.12.1/src/3rdparty/freetype/qt_attribution.json"
        ),
        files=(("LICENSE.txt", "qtbase/src/3rdparty/freetype/LICENSE.txt"),),
        remark="",
    ),
    ThirdParty(
        key="freetype-zlib",
        name="Freetype 2 - zlib (in Qt)",
        version="unversioned",
        license_id="Zlib",
        usage=(
            "Optionally used in Qt GUI and platform plugins. Configure with -no-freetype, or "
            "-system-freetype to avoid."
        ),
        copyright="Copyright (C) 1995-2024 Jean-loup Gailly and Mark Adler",
        source=(
            "https://github.com/qt/qtbase/blob/v6.12.1/src/3rdparty/freetype/qt_attribution.json"
        ),
        files=(("ZLIB-LICENSE.txt", "qtbase/src/3rdparty/freetype/ZLIB-LICENSE.txt"),),
        remark="",
    ),
    ThirdParty(
        key="freetype-bdf",
        name="Freetype 2 - BDF support (in Qt)",
        version="unversioned",
        license_id="MIT",
        usage=(
            "Optionally used in Qt GUI and platform plugins. Configure with -no-freetype, or "
            "-system-freetype to avoid."
        ),
        copyright=(
            "Copyright (c) 2000 Computing Research Labs, New Mexico State University; Copyright "
            "(c) 2001-2014 Francesco Zappa Nardelli"
        ),
        source=(
            "https://github.com/qt/qtbase/blob/v6.12.1/src/3rdparty/freetype/qt_attribution.json"
        ),
        files=(("BDF-LICENSE.txt", "qtbase/src/3rdparty/freetype/BDF-LICENSE.txt"),),
        remark="",
    ),
    ThirdParty(
        key="freetype-pcf",
        name="Freetype 2 - PCF support (in Qt)",
        version="unversioned",
        license_id="MIT AND MIT-open-group",
        usage=(
            "Optionally used in Qt GUI and platform plugins. Configure with -no-freetype, or "
            "-system-freetype to avoid."
        ),
        copyright=(
            "Copyright (c) 2001, 2012 David Turner, Robert Wilhelm, and Werner Lemberg; Copyright "
            "(c) 2000-2014 Francesco Zappa Nardelli; Copyright (c) 1990, 1994, 1998 The Open "
            "Group"
        ),
        source=(
            "https://github.com/qt/qtbase/blob/v6.12.1/src/3rdparty/freetype/qt_attribution.json"
        ),
        files=(("PCF-LICENSE.txt", "qtbase/src/3rdparty/freetype/PCF-LICENSE.txt"),),
        remark="",
    ),
    ThirdParty(
        key="grayraster",
        name="Anti-aliasing rasterizer from FreeType 2 (in Qt)",
        version="unversioned",
        license_id="FTL OR GPL-2.0-only",
        usage="Used in Qt GUI.",
        copyright=("Copyright 2000-2016 by David Turner, Robert Wilhelm, and Werner Lemberg."),
        source=("https://github.com/qt/qtbase/blob/v6.12.1/src/gui/painting/qt_attribution.json"),
        files=(("LICENSE.txt", "qtbase/src/3rdparty/freetype/LICENSE.txt"),),
        remark="",
    ),
    ThirdParty(
        key="harfbuzz-ng",
        name="HarfBuzz-NG (in Qt)",
        version="15.1.0",
        license_id="MIT",
        usage=(
            "Optionally used in Qt GUI. Configure with -system-harfbuzz to force the use of the "
            "system library, or -qt-harfbuzz to link statically to the library that is bundled "
            "with your Qt version."
        ),
        copyright=(
            "Copyright © 2010-2022 Google, Inc.; Copyright © 2015-2020 Ebrahim Byagowi; Copyright "
            "© 2019,2020 Facebook, Inc.; Copyright © 2012,2015 Mozilla Foundation; Copyright © "
            "2011 Codethink Limited; Copyright © 2008,2010 Nokia Corporation and/or its "
            "subsidiary(-ies); Copyright © 2009 Keith Stribley; Copyright © 2011 Martin Hosken "
            "and SIL International; Copyright © 2007 Chris Wilson; Copyright © "
            "2005,2006,2020,2021,2022,2023 Behdad Esfahbod; Copyright © "
            "2004,2007,2008,2009,2010,2013,2021,2022,2023 Red Hat, Inc.; Copyright © 1998-2005 "
            "David Turner and Werner Lemberg; Copyright © 2016 Igalia S.L.; Copyright © 2022 "
            "Matthias Clasen; Copyright © 2018,2021 Khaled Hosny; Copyright © 2018,2019,2020 "
            "Adobe, Inc; Copyright © 2013-2015 Alexei Podtelezhnikov"
        ),
        source=(
            "https://github.com/qt/qtbase/blob/v6.12.1/src/3rdparty/harfbuzz-ng/qt_attribution.json"
        ),
        files=(("COPYING", "qtbase/src/3rdparty/harfbuzz-ng/COPYING"),),
        remark="",
    ),
    ThirdParty(
        key="icc-srgb-color-profile",
        name="sRGB color profile icc file (in Qt)",
        version="unversioned",
        license_id="LicenseRef-ICC-License",
        usage=("Used in Qt Gui (Embedded into PDF/A-1b files generated by QPrinter/QPdfWriter)."),
        copyright="Copyright International Color Consortium, 2015",
        source=("https://github.com/qt/qtbase/blob/v6.12.1/src/3rdparty/icc/qt_attribution.json"),
        files=(("LICENSE.txt", "qtbase/src/3rdparty/icc/LICENSE.txt"),),
        remark="",
    ),
    ThirdParty(
        key="libpng",
        name="LibPNG (in Qt)",
        version="1.6.59",
        license_id="Libpng AND libpng-2.0",
        usage=(
            "Used in the qpng image plugin. Configure with -system-libpng or -no-libpng to avoid."
        ),
        copyright=(
            "Copyright (c) 1995-2026 The PNG Reference Library Authors; Copyright (c) 2000-2026 "
            "Cosmin Truta; Copyright (c) 1998-2018 Glenn Randers-Pehrson; Copyright (c) 1996-1997 "
            "Andreas Dilger; Copyright (c) 1995-1996 Guy Eric Schalnat, Group 42, Inc.; Copyright "
            "(c) 2000-2017 Simon-Pierre Cadieux; Copyright (c) 2000-2017 Eric S. Raymond; "
            "Copyright (c) 2000-2017 Mans Rullgard; Copyright (c) 2000-2017 Gilles Vollant; "
            "Copyright (c) 2000-2017 James Yu; Copyright (c) 2000-2017 Mandar Sahastrabuddhe; "
            "Copyright (c) 1998-2000 Tom Lane; Copyright (c) 1998-2000 Willem van Schaik; "
            "Copyright (c) 1996-1997 John Bowler; Copyright (c) 1996-1997 Kevin Bracey; Copyright "
            "(c) 1996-1997 Sam Bushell; Copyright (c) 1996-1997 Magnus Holmgren; Copyright (c) "
            "1996-1997 Greg Roelofs; Copyright (c) 1996-1997 Tom Tanner; Copyright (c) 1995-1996 "
            "Dave Martindale; Copyright (c) 1995-1996 Paul Schmidt; Copyright (c) 1995-1996 Tim "
            "Wegner"
        ),
        source=(
            "https://github.com/qt/qtbase/blob/v6.12.1/src/3rdparty/libpng/qt_attribution.json"
        ),
        files=(("LICENSE", "qtbase/src/3rdparty/libpng/LICENSE"),),
        remark="",
    ),
    ThirdParty(
        key="md4c",
        name="MD4C (in Qt)",
        version="0.6.0",
        license_id="MIT",
        usage=("Optionally used in QTextDocument if configured with textmarkdownreader."),
        copyright="Copyright © 2016-2026 Martin Mitáš",
        source=("https://github.com/qt/qtbase/blob/v6.12.1/src/3rdparty/md4c/qt_attribution.json"),
        files=(("LICENSE.md", "qtbase/src/3rdparty/md4c/LICENSE.md"),),
        remark="",
    ),
    ThirdParty(
        key="opengl-headers",
        name="OpenGL Headers (in Qt)",
        version="Revision 27684",
        license_id="MIT",
        usage="Used on Windows and Linux in the OpenGL related headers of Qt GUI.",
        copyright="Copyright (c) 2013-2014 The Khronos Group Inc.",
        source=("https://github.com/qt/qtbase/blob/v6.12.1/src/gui/opengl/qt_attribution.json"),
        files=(("LICENSE.KHRONOS.txt", "qtbase/src/gui/opengl/LICENSE.KHRONOS.txt"),),
        remark="",
    ),
    ThirdParty(
        key="opengl-es2-headers",
        name="OpenGL ES 2 Headers (in Qt)",
        version="Revision 27673",
        license_id="MIT",
        usage="Used on Windows and Linux in the OpenGL related headers of Qt GUI.",
        copyright="Copyright (c) 2013-2014 The Khronos Group Inc.",
        source=("https://github.com/qt/qtbase/blob/v6.12.1/src/gui/opengl/qt_attribution.json"),
        files=(("LICENSE.KHRONOS.txt", "qtbase/src/gui/opengl/LICENSE.KHRONOS.txt"),),
        remark="",
    ),
    ThirdParty(
        key="rhi-miniengine-d3d12-mipmap",
        name="Mipmap generator for D3D12 (in Qt)",
        version="0aa79bad78992da0b6a8279ddb9002c1753cb849",
        license_id="MIT",
        usage="Compute shader for mipmap generation with Direct 3D 12",
        copyright="Copyright (c) 2015 Microsoft",
        source=("https://github.com/qt/qtbase/blob/v6.12.1/src/gui/rhi/qt_attribution.json"),
        files=(("LICENSE.MiniEngine.txt", "qtbase/src/gui/rhi/LICENSE.MiniEngine.txt"),),
        remark="",
    ),
    ThirdParty(
        key="smooth-scaling-algorithm",
        name="Smooth Scaling Algorithm (in Qt)",
        version="unversioned",
        license_id="BSD-2-Clause AND Imlib2",
        usage="Used in Qt Gui (QImage::transformed() functions).",
        copyright=(
            "Copyright (C) 2004, 2005 Daniel M. Duley.; (C) Carsten Haitzler and various "
            "contributors.; (C) Willem Monsuwe <willem@stack.nl>"
        ),
        source=("https://github.com/qt/qtbase/blob/v6.12.1/src/gui/painting/qt_attribution.json"),
        files=(
            ("LICENSE.QIMAGETRANSFORM.txt", "qtbase/src/gui/painting/LICENSE.QIMAGETRANSFORM.txt"),
        ),
        remark="",
    ),
    ThirdParty(
        key="vulkan-xml-spec",
        name="Vulkan API Registry (in Qt)",
        version="1.4.308",
        license_id="Apache-2.0 OR MIT",
        usage=(
            "Used to dynamically generate the sources for the QVulkan(Device)Functions classes."
        ),
        copyright="Copyright (c) 2015-2025 The Khronos Group Inc.",
        source=("https://github.com/qt/qtbase/blob/v6.12.1/src/gui/vulkan/qt_attribution.json"),
        files=(("LICENSE.txt", "qtbase/src/gui/vulkan/LICENSE.txt"),),
        remark="",
    ),
    ThirdParty(
        key="vulkanmemoryallocator",
        name="Vulkan Memory Allocator (in Qt)",
        version="3.3.0",
        license_id="MIT",
        usage="Memory management for the Vulkan backend of QRhi.",
        copyright=("Copyright (c) 2017-2025 Advanced Micro Devices, Inc. All rights reserved."),
        source=(
            "https://github.com/qt/qtbase/blob/v6.12.1/src/3rdparty/VulkanMemoryAllocator/qt_attribution.json"
        ),
        files=(("LICENSE.txt", "qtbase/src/3rdparty/VulkanMemoryAllocator/LICENSE.txt"),),
        remark="",
    ),
    ThirdParty(
        key="xserverhelper",
        name="X Server helper (in Qt)",
        version="unversioned",
        license_id="X11 AND HPND",
        usage="Used in Qt GUI (QRegion).",
        copyright=(
            "Copyright (c) 1987, 1988 X Consortium; Copyright 1987, 1988 by Digital Equipment "
            "Corporation, Maynard, Massachusetts."
        ),
        source=("https://github.com/qt/qtbase/blob/v6.12.1/src/gui/painting/qt_attribution.json"),
        files=(("LICENSE.XCONSORTIUM.txt", "qtbase/src/gui/painting/LICENSE.XCONSORTIUM.txt"),),
        remark="",
    ),
    ThirdParty(
        key="xsvg",
        name="XSVG (in Qt)",
        version="0.2.1",
        license_id="HPND-sell-variant",
        usage="Used in the Qt GUI library.",
        copyright="Copyright 2002 USC/Information Sciences Institute",
        source=("https://github.com/qt/qtbase/blob/v6.12.1/src/gui/util/qt_attribution.json"),
        files=(("LICENSE.XSVG.txt", "qtbase/src/gui/util/LICENSE.XSVG.txt"),),
        remark="",
    ),
    ThirdParty(
        key="wintab",
        name="Wintab API (in Qt)",
        version="unversioned",
        license_id="LicenseRef-Lcs-Telegraphics",
        usage=(
            "Used in the Qt platform plugin for Windows. Configure with -no-feature-tabletevent "
            "to avoid."
        ),
        copyright="Copyright 1991-1998 by LCS/Telegraphics.",
        source=(
            "https://github.com/qt/qtbase/blob/v6.12.1/src/3rdparty/wintab/qt_attribution.json"
        ),
        files=(
            ("LicenseRef-Lcs-Telegraphics.txt", "qtbase/LICENSES/LicenseRef-Lcs-Telegraphics.txt"),
        ),
        remark=(
            "The attribution names no license file; the text is the file LICENSES/<id>.txt of "
            "qtbase for each license id in 'LicenseRef-Lcs-Telegraphics'."
        ),
    ),
    ThirdParty(
        key="qtsvg-usc-isi",
        name="USC ISI code in qsvghandler.cpp (in Qt)",
        version="unversioned",
        license_id="HPND-sell-variant",
        usage=(
            "src/svg/REUSE.toml annotates qsvghandler.cpp (part of Qt6Svg) with this copyright "
            "and license id, precedence 'aggregate', comment 'information from the "
            "qt_attribution.json are missing'"
        ),
        copyright="Copyright 2002 USC Information Sciences Institute",
        source="https://github.com/qt/qtsvg/blob/v6.12.1/src/svg/REUSE.toml",
        files=(("HPND-sell-variant.txt", "qtsvg/LICENSES/HPND-sell-variant.txt"),),
        remark="The text is the file LICENSES/HPND-sell-variant.txt of qtsvg v6.12.1.",
    ),
)
_THIRD_PARTY = {tp.key: tp for tp in THIRD_PARTY}

# The script with which Qt's CI (qt5.git, coin/provisioning) installs the prebuilt opengl32sw.dll;
# git blob cae1dab8be496d596e6443fe36cbc95b5af1e716 at the tag.
MESA_PROVISIONING_URL = (
    "https://github.com/qt/qt5/blob/v6.12.1/coin/provisioning/common/windows/mesa_llvmpipe.ps1"
)

OPENGL32SW_COMPONENTS: tuple[ThirdParty, ...] = (
    ThirdParty(
        key="mesa",
        name="Mesa llvmpipe (opengl32sw.dll)",
        version="11.2.2",
        license_id="MIT License and Boost Software License 1.0 (as stated by Qt)",
        usage=(
            "Qt's software OpenGL renderer, shipped in the bundle as PySide6/opengl32sw.dll "
            "(SHA-256 f1bc949f81f758f4c22357cf157e30409caf104d3c6b7293c15bd27c79434b9b, inventory "
            "of https://github.com/mrapp-pl/mrfoundry/actions/runs/47731828601). Qt documents it "
            "on the page Mesa llvmpipe (https://doc.qt.io/qt-6/qt-attribution-llvmpipe.html): "
            "'Shipped as part of the binary packages for Windows (opengl32sw.dll).'"
        ),
        copyright="",
        source="https://doc.qt.io/qt-6/qt-attribution-llvmpipe.html",
        files=(
            ("qt-attribution-llvmpipe.txt", "qtdoc/llvmpipe"),
            ("mesa-11.2.2-docs-license.html", "mesa/docs/license.html"),
        ),
        remark=(
            "Version: the DLL has no version resource; it contains the string 'Mesa 11.2.2'. Qt's "
            "page states no Mesa version, but the script that installs the DLL on Qt's CI machines "
            f"does: {MESA_PROVISIONING_URL} sets '$version = \"11_2_2\"' and downloads the "
            "prebuilt archive opengl32sw-64-mesa_11_2_2-signed_sha256.7z (SHA-1 "
            "58f948746696b17a594b2f542e87b0e831b28dc3). The script does not say that "
            "this is the DLL packaged with Qt, and the archive was not downloaded, so the bundled "
            "DLL has not been compared with the one in it. The two texts differ "
            "in wording (Qt's MIT text names Brian Paul in the disclaimer; Mesa 11.2.2's "
            "docs/license.html says 'THE AUTHORS OR COPYRIGHT HOLDERS'), so both are included."
        ),
    ),
    ThirdParty(
        key="llvm",
        name="LLVM (in opengl32sw.dll)",
        version="3.6.2",
        license_id="University of Illinois/NCSA Open Source License",
        usage=(
            "llvmpipe compiles shaders with LLVM, which is linked into PySide6/opengl32sw.dll "
            "(the DLL contains the string 'llvm-mc (based on LLVM 3.6.2)')."
        ),
        copyright="",
        source="https://github.com/llvm/llvm-project/tree/llvmorg-3.6.2/llvm",
        files=(
            ("LICENSE.TXT", "llvm/llvm/LICENSE.TXT"),
            ("COPYRIGHT.regex", "llvm/llvm/lib/Support/COPYRIGHT.regex"),
            ("ARM-LICENSE.TXT", "llvm/llvm/lib/Target/ARM/LICENSE.TXT"),
            ("MD5.cpp-license.txt", "llvm/md5"),
        ),
        remark=(
            "Version: the string in the DLL; TODO(source): no build recipe confirms it (the Qt CI "
            f"script {MESA_PROVISIONING_URL} downloads a prebuilt DLL and names only the Mesa "
            "version). "
            "LICENSE.TXT lists code under other licenses (Autoconf, Google Test, OpenBSD regex, "
            "pyyaml tests, ARM contributions, md5 contributions); the texts of the regex, ARM and "
            "md5 parts are included. Checked in the DLL against the sources at llvmorg-3.6.2: "
            "the OpenBSD regex code is linked in (the error table of lib/Support/regerror.c, "
            "e.g. 'llvm_regexec() failed to match'), and so is the md5 code (all 64 round "
            "constants of lib/Support/MD5.cpp, in code with the member layout of "
            "llvm/Support/MD5.h). No sign of the ARM or Google Test code was found: of "
            "the string literals of 14 or more characters in the C++ files of lib/Target/ARM that "
            "occur nowhere else in lib or include, and of those in utils/unittest/googletest, "
            "none is in the DLL as a complete string, while many from lib/Target/X86 are. "
            "The Autoconf and pyyaml parts are build scripts and test data, not library code."
        ),
    ),
)

TEXTS: dict[str, UpstreamFile] = {
    "qtbase/LICENSES/LGPL-3.0-only.txt": UpstreamFile(
        url="https://github.com/qt/qtbase/blob/v6.12.1/LICENSES/LGPL-3.0-only.txt",
        blob="65c5ca88a67c30becee01c5a8816d964b03862f9",
        text="""\
                   GNU LESSER GENERAL PUBLIC LICENSE
                       Version 3, 29 June 2007

 Copyright (C) 2007 Free Software Foundation, Inc. <http://fsf.org/>
 Everyone is permitted to copy and distribute verbatim copies
 of this license document, but changing it is not allowed.


  This version of the GNU Lesser General Public License incorporates
the terms and conditions of version 3 of the GNU General Public
License, supplemented by the additional permissions listed below.

  0. Additional Definitions.

  As used herein, "this License" refers to version 3 of the GNU Lesser
General Public License, and the "GNU GPL" refers to version 3 of the GNU
General Public License.

  "The Library" refers to a covered work governed by this License,
other than an Application or a Combined Work as defined below.

  An "Application" is any work that makes use of an interface provided
by the Library, but which is not otherwise based on the Library.
Defining a subclass of a class defined by the Library is deemed a mode
of using an interface provided by the Library.

  A "Combined Work" is a work produced by combining or linking an
Application with the Library.  The particular version of the Library
with which the Combined Work was made is also called the "Linked
Version".

  The "Minimal Corresponding Source" for a Combined Work means the
Corresponding Source for the Combined Work, excluding any source code
for portions of the Combined Work that, considered in isolation, are
based on the Application, and not on the Linked Version.

  The "Corresponding Application Code" for a Combined Work means the
object code and/or source code for the Application, including any data
and utility programs needed for reproducing the Combined Work from the
Application, but excluding the System Libraries of the Combined Work.

  1. Exception to Section 3 of the GNU GPL.

  You may convey a covered work under sections 3 and 4 of this License
without being bound by section 3 of the GNU GPL.

  2. Conveying Modified Versions.

  If you modify a copy of the Library, and, in your modifications, a
facility refers to a function or data to be supplied by an Application
that uses the facility (other than as an argument passed when the
facility is invoked), then you may convey a copy of the modified
version:

   a) under this License, provided that you make a good faith effort to
   ensure that, in the event an Application does not supply the
   function or data, the facility still operates, and performs
   whatever part of its purpose remains meaningful, or

   b) under the GNU GPL, with none of the additional permissions of
   this License applicable to that copy.

  3. Object Code Incorporating Material from Library Header Files.

  The object code form of an Application may incorporate material from
a header file that is part of the Library.  You may convey such object
code under terms of your choice, provided that, if the incorporated
material is not limited to numerical parameters, data structure
layouts and accessors, or small macros, inline functions and templates
(ten or fewer lines in length), you do both of the following:

   a) Give prominent notice with each copy of the object code that the
   Library is used in it and that the Library and its use are
   covered by this License.

   b) Accompany the object code with a copy of the GNU GPL and this license
   document.

  4. Combined Works.

  You may convey a Combined Work under terms of your choice that,
taken together, effectively do not restrict modification of the
portions of the Library contained in the Combined Work and reverse
engineering for debugging such modifications, if you also do each of
the following:

   a) Give prominent notice with each copy of the Combined Work that
   the Library is used in it and that the Library and its use are
   covered by this License.

   b) Accompany the Combined Work with a copy of the GNU GPL and this license
   document.

   c) For a Combined Work that displays copyright notices during
   execution, include the copyright notice for the Library among
   these notices, as well as a reference directing the user to the
   copies of the GNU GPL and this license document.

   d) Do one of the following:

       0) Convey the Minimal Corresponding Source under the terms of this
       License, and the Corresponding Application Code in a form
       suitable for, and under terms that permit, the user to
       recombine or relink the Application with a modified version of
       the Linked Version to produce a modified Combined Work, in the
       manner specified by section 6 of the GNU GPL for conveying
       Corresponding Source.

       1) Use a suitable shared library mechanism for linking with the
       Library.  A suitable mechanism is one that (a) uses at run time
       a copy of the Library already present on the user's computer
       system, and (b) will operate properly with a modified version
       of the Library that is interface-compatible with the Linked
       Version.

   e) Provide Installation Information, but only if you would otherwise
   be required to provide such information under section 6 of the
   GNU GPL, and only to the extent that such information is
   necessary to install and execute a modified version of the
   Combined Work produced by recombining or relinking the
   Application with a modified version of the Linked Version. (If
   you use option 4d0, the Installation Information must accompany
   the Minimal Corresponding Source and Corresponding Application
   Code. If you use option 4d1, you must provide the Installation
   Information in the manner specified by section 6 of the GNU GPL
   for conveying Corresponding Source.)

  5. Combined Libraries.

  You may place library facilities that are a work based on the
Library side by side in a single library together with other library
facilities that are not Applications and are not covered by this
License, and convey such a combined library under terms of your
choice, if you do both of the following:

   a) Accompany the combined library with a copy of the same work based
   on the Library, uncombined with any other library facilities,
   conveyed under the terms of this License.

   b) Give prominent notice with the combined library that part of it
   is a work based on the Library, and explaining where to find the
   accompanying uncombined form of the same work.

  6. Revised Versions of the GNU Lesser General Public License.

  The Free Software Foundation may publish revised and/or new versions
of the GNU Lesser General Public License from time to time. Such new
versions will be similar in spirit to the present version, but may
differ in detail to address new problems or concerns.

  Each version is given a distinguishing version number. If the
Library as you received it specifies that a certain numbered version
of the GNU Lesser General Public License "or any later version"
applies to it, you have the option of following the terms and
conditions either of that published version or of any later version
published by the Free Software Foundation. If the Library as you
received it does not specify a version number of the GNU Lesser
General Public License, you may choose any version of the GNU Lesser
General Public License ever published by the Free Software Foundation.

  If the Library as you received it specifies that a proxy can decide
whether future versions of the GNU Lesser General Public License shall
apply, that proxy's public statement of acceptance of any version is
permanent authorization for you to choose that version for the
Library.
""",
    ),
    "qtbase/LICENSES/GPL-3.0-only.txt": UpstreamFile(
        url="https://github.com/qt/qtbase/blob/v6.12.1/LICENSES/GPL-3.0-only.txt",
        blob="94a9ed024d3859793618152ea559a168bbcbb5e2",
        text="""\
                    GNU GENERAL PUBLIC LICENSE
                       Version 3, 29 June 2007

 Copyright (C) 2007 Free Software Foundation, Inc. <http://fsf.org/>
 Everyone is permitted to copy and distribute verbatim copies
 of this license document, but changing it is not allowed.

                            Preamble

  The GNU General Public License is a free, copyleft license for
software and other kinds of works.

  The licenses for most software and other practical works are designed
to take away your freedom to share and change the works.  By contrast,
the GNU General Public License is intended to guarantee your freedom to
share and change all versions of a program--to make sure it remains free
software for all its users.  We, the Free Software Foundation, use the
GNU General Public License for most of our software; it applies also to
any other work released this way by its authors.  You can apply it to
your programs, too.

  When we speak of free software, we are referring to freedom, not
price.  Our General Public Licenses are designed to make sure that you
have the freedom to distribute copies of free software (and charge for
them if you wish), that you receive source code or can get it if you
want it, that you can change the software or use pieces of it in new
free programs, and that you know you can do these things.

  To protect your rights, we need to prevent others from denying you
these rights or asking you to surrender the rights.  Therefore, you have
certain responsibilities if you distribute copies of the software, or if
you modify it: responsibilities to respect the freedom of others.

  For example, if you distribute copies of such a program, whether
gratis or for a fee, you must pass on to the recipients the same
freedoms that you received.  You must make sure that they, too, receive
or can get the source code.  And you must show them these terms so they
know their rights.

  Developers that use the GNU GPL protect your rights with two steps:
(1) assert copyright on the software, and (2) offer you this License
giving you legal permission to copy, distribute and/or modify it.

  For the developers' and authors' protection, the GPL clearly explains
that there is no warranty for this free software.  For both users' and
authors' sake, the GPL requires that modified versions be marked as
changed, so that their problems will not be attributed erroneously to
authors of previous versions.

  Some devices are designed to deny users access to install or run
modified versions of the software inside them, although the manufacturer
can do so.  This is fundamentally incompatible with the aim of
protecting users' freedom to change the software.  The systematic
pattern of such abuse occurs in the area of products for individuals to
use, which is precisely where it is most unacceptable.  Therefore, we
have designed this version of the GPL to prohibit the practice for those
products.  If such problems arise substantially in other domains, we
stand ready to extend this provision to those domains in future versions
of the GPL, as needed to protect the freedom of users.

  Finally, every program is threatened constantly by software patents.
States should not allow patents to restrict development and use of
software on general-purpose computers, but in those that do, we wish to
avoid the special danger that patents applied to a free program could
make it effectively proprietary.  To prevent this, the GPL assures that
patents cannot be used to render the program non-free.

  The precise terms and conditions for copying, distribution and
modification follow.

                       TERMS AND CONDITIONS

  0. Definitions.

  "This License" refers to version 3 of the GNU General Public License.

  "Copyright" also means copyright-like laws that apply to other kinds of
works, such as semiconductor masks.

  "The Program" refers to any copyrightable work licensed under this
License.  Each licensee is addressed as "you".  "Licensees" and
"recipients" may be individuals or organizations.

  To "modify" a work means to copy from or adapt all or part of the work
in a fashion requiring copyright permission, other than the making of an
exact copy.  The resulting work is called a "modified version" of the
earlier work or a work "based on" the earlier work.

  A "covered work" means either the unmodified Program or a work based
on the Program.

  To "propagate" a work means to do anything with it that, without
permission, would make you directly or secondarily liable for
infringement under applicable copyright law, except executing it on a
computer or modifying a private copy.  Propagation includes copying,
distribution (with or without modification), making available to the
public, and in some countries other activities as well.

  To "convey" a work means any kind of propagation that enables other
parties to make or receive copies.  Mere interaction with a user through
a computer network, with no transfer of a copy, is not conveying.

  An interactive user interface displays "Appropriate Legal Notices"
to the extent that it includes a convenient and prominently visible
feature that (1) displays an appropriate copyright notice, and (2)
tells the user that there is no warranty for the work (except to the
extent that warranties are provided), that licensees may convey the
work under this License, and how to view a copy of this License.  If
the interface presents a list of user commands or options, such as a
menu, a prominent item in the list meets this criterion.

  1. Source Code.

  The "source code" for a work means the preferred form of the work
for making modifications to it.  "Object code" means any non-source
form of a work.

  A "Standard Interface" means an interface that either is an official
standard defined by a recognized standards body, or, in the case of
interfaces specified for a particular programming language, one that
is widely used among developers working in that language.

  The "System Libraries" of an executable work include anything, other
than the work as a whole, that (a) is included in the normal form of
packaging a Major Component, but which is not part of that Major
Component, and (b) serves only to enable use of the work with that
Major Component, or to implement a Standard Interface for which an
implementation is available to the public in source code form.  A
"Major Component", in this context, means a major essential component
(kernel, window system, and so on) of the specific operating system
(if any) on which the executable work runs, or a compiler used to
produce the work, or an object code interpreter used to run it.

  The "Corresponding Source" for a work in object code form means all
the source code needed to generate, install, and (for an executable
work) run the object code and to modify the work, including scripts to
control those activities.  However, it does not include the work's
System Libraries, or general-purpose tools or generally available free
programs which are used unmodified in performing those activities but
which are not part of the work.  For example, Corresponding Source
includes interface definition files associated with source files for
the work, and the source code for shared libraries and dynamically
linked subprograms that the work is specifically designed to require,
such as by intimate data communication or control flow between those
subprograms and other parts of the work.

  The Corresponding Source need not include anything that users
can regenerate automatically from other parts of the Corresponding
Source.

  The Corresponding Source for a work in source code form is that
same work.

  2. Basic Permissions.

  All rights granted under this License are granted for the term of
copyright on the Program, and are irrevocable provided the stated
conditions are met.  This License explicitly affirms your unlimited
permission to run the unmodified Program.  The output from running a
covered work is covered by this License only if the output, given its
content, constitutes a covered work.  This License acknowledges your
rights of fair use or other equivalent, as provided by copyright law.

  You may make, run and propagate covered works that you do not
convey, without conditions so long as your license otherwise remains
in force.  You may convey covered works to others for the sole purpose
of having them make modifications exclusively for you, or provide you
with facilities for running those works, provided that you comply with
the terms of this License in conveying all material for which you do
not control copyright.  Those thus making or running the covered works
for you must do so exclusively on your behalf, under your direction
and control, on terms that prohibit them from making any copies of
your copyrighted material outside their relationship with you.

  Conveying under any other circumstances is permitted solely under
the conditions stated below.  Sublicensing is not allowed; section 10
makes it unnecessary.

  3. Protecting Users' Legal Rights From Anti-Circumvention Law.

  No covered work shall be deemed part of an effective technological
measure under any applicable law fulfilling obligations under article
11 of the WIPO copyright treaty adopted on 20 December 1996, or
similar laws prohibiting or restricting circumvention of such
measures.

  When you convey a covered work, you waive any legal power to forbid
circumvention of technological measures to the extent such circumvention
is effected by exercising rights under this License with respect to
the covered work, and you disclaim any intention to limit operation or
modification of the work as a means of enforcing, against the work's
users, your or third parties' legal rights to forbid circumvention of
technological measures.

  4. Conveying Verbatim Copies.

  You may convey verbatim copies of the Program's source code as you
receive it, in any medium, provided that you conspicuously and
appropriately publish on each copy an appropriate copyright notice;
keep intact all notices stating that this License and any
non-permissive terms added in accord with section 7 apply to the code;
keep intact all notices of the absence of any warranty; and give all
recipients a copy of this License along with the Program.

  You may charge any price or no price for each copy that you convey,
and you may offer support or warranty protection for a fee.

  5. Conveying Modified Source Versions.

  You may convey a work based on the Program, or the modifications to
produce it from the Program, in the form of source code under the
terms of section 4, provided that you also meet all of these conditions:

    a) The work must carry prominent notices stating that you modified
    it, and giving a relevant date.

    b) The work must carry prominent notices stating that it is
    released under this License and any conditions added under section
    7.  This requirement modifies the requirement in section 4 to
    "keep intact all notices".

    c) You must license the entire work, as a whole, under this
    License to anyone who comes into possession of a copy.  This
    License will therefore apply, along with any applicable section 7
    additional terms, to the whole of the work, and all its parts,
    regardless of how they are packaged.  This License gives no
    permission to license the work in any other way, but it does not
    invalidate such permission if you have separately received it.

    d) If the work has interactive user interfaces, each must display
    Appropriate Legal Notices; however, if the Program has interactive
    interfaces that do not display Appropriate Legal Notices, your
    work need not make them do so.

  A compilation of a covered work with other separate and independent
works, which are not by their nature extensions of the covered work,
and which are not combined with it such as to form a larger program,
in or on a volume of a storage or distribution medium, is called an
"aggregate" if the compilation and its resulting copyright are not
used to limit the access or legal rights of the compilation's users
beyond what the individual works permit.  Inclusion of a covered work
in an aggregate does not cause this License to apply to the other
parts of the aggregate.

  6. Conveying Non-Source Forms.

  You may convey a covered work in object code form under the terms
of sections 4 and 5, provided that you also convey the
machine-readable Corresponding Source under the terms of this License,
in one of these ways:

    a) Convey the object code in, or embodied in, a physical product
    (including a physical distribution medium), accompanied by the
    Corresponding Source fixed on a durable physical medium
    customarily used for software interchange.

    b) Convey the object code in, or embodied in, a physical product
    (including a physical distribution medium), accompanied by a
    written offer, valid for at least three years and valid for as
    long as you offer spare parts or customer support for that product
    model, to give anyone who possesses the object code either (1) a
    copy of the Corresponding Source for all the software in the
    product that is covered by this License, on a durable physical
    medium customarily used for software interchange, for a price no
    more than your reasonable cost of physically performing this
    conveying of source, or (2) access to copy the
    Corresponding Source from a network server at no charge.

    c) Convey individual copies of the object code with a copy of the
    written offer to provide the Corresponding Source.  This
    alternative is allowed only occasionally and noncommercially, and
    only if you received the object code with such an offer, in accord
    with subsection 6b.

    d) Convey the object code by offering access from a designated
    place (gratis or for a charge), and offer equivalent access to the
    Corresponding Source in the same way through the same place at no
    further charge.  You need not require recipients to copy the
    Corresponding Source along with the object code.  If the place to
    copy the object code is a network server, the Corresponding Source
    may be on a different server (operated by you or a third party)
    that supports equivalent copying facilities, provided you maintain
    clear directions next to the object code saying where to find the
    Corresponding Source.  Regardless of what server hosts the
    Corresponding Source, you remain obligated to ensure that it is
    available for as long as needed to satisfy these requirements.

    e) Convey the object code using peer-to-peer transmission, provided
    you inform other peers where the object code and Corresponding
    Source of the work are being offered to the general public at no
    charge under subsection 6d.

  A separable portion of the object code, whose source code is excluded
from the Corresponding Source as a System Library, need not be
included in conveying the object code work.

  A "User Product" is either (1) a "consumer product", which means any
tangible personal property which is normally used for personal, family,
or household purposes, or (2) anything designed or sold for incorporation
into a dwelling.  In determining whether a product is a consumer product,
doubtful cases shall be resolved in favor of coverage.  For a particular
product received by a particular user, "normally used" refers to a
typical or common use of that class of product, regardless of the status
of the particular user or of the way in which the particular user
actually uses, or expects or is expected to use, the product.  A product
is a consumer product regardless of whether the product has substantial
commercial, industrial or non-consumer uses, unless such uses represent
the only significant mode of use of the product.

  "Installation Information" for a User Product means any methods,
procedures, authorization keys, or other information required to install
and execute modified versions of a covered work in that User Product from
a modified version of its Corresponding Source.  The information must
suffice to ensure that the continued functioning of the modified object
code is in no case prevented or interfered with solely because
modification has been made.

  If you convey an object code work under this section in, or with, or
specifically for use in, a User Product, and the conveying occurs as
part of a transaction in which the right of possession and use of the
User Product is transferred to the recipient in perpetuity or for a
fixed term (regardless of how the transaction is characterized), the
Corresponding Source conveyed under this section must be accompanied
by the Installation Information.  But this requirement does not apply
if neither you nor any third party retains the ability to install
modified object code on the User Product (for example, the work has
been installed in ROM).

  The requirement to provide Installation Information does not include a
requirement to continue to provide support service, warranty, or updates
for a work that has been modified or installed by the recipient, or for
the User Product in which it has been modified or installed.  Access to a
network may be denied when the modification itself materially and
adversely affects the operation of the network or violates the rules and
protocols for communication across the network.

  Corresponding Source conveyed, and Installation Information provided,
in accord with this section must be in a format that is publicly
documented (and with an implementation available to the public in
source code form), and must require no special password or key for
unpacking, reading or copying.

  7. Additional Terms.

  "Additional permissions" are terms that supplement the terms of this
License by making exceptions from one or more of its conditions.
Additional permissions that are applicable to the entire Program shall
be treated as though they were included in this License, to the extent
that they are valid under applicable law.  If additional permissions
apply only to part of the Program, that part may be used separately
under those permissions, but the entire Program remains governed by
this License without regard to the additional permissions.

  When you convey a copy of a covered work, you may at your option
remove any additional permissions from that copy, or from any part of
it.  (Additional permissions may be written to require their own
removal in certain cases when you modify the work.)  You may place
additional permissions on material, added by you to a covered work,
for which you have or can give appropriate copyright permission.

  Notwithstanding any other provision of this License, for material you
add to a covered work, you may (if authorized by the copyright holders of
that material) supplement the terms of this License with terms:

    a) Disclaiming warranty or limiting liability differently from the
    terms of sections 15 and 16 of this License; or

    b) Requiring preservation of specified reasonable legal notices or
    author attributions in that material or in the Appropriate Legal
    Notices displayed by works containing it; or

    c) Prohibiting misrepresentation of the origin of that material, or
    requiring that modified versions of such material be marked in
    reasonable ways as different from the original version; or

    d) Limiting the use for publicity purposes of names of licensors or
    authors of the material; or

    e) Declining to grant rights under trademark law for use of some
    trade names, trademarks, or service marks; or

    f) Requiring indemnification of licensors and authors of that
    material by anyone who conveys the material (or modified versions of
    it) with contractual assumptions of liability to the recipient, for
    any liability that these contractual assumptions directly impose on
    those licensors and authors.

  All other non-permissive additional terms are considered "further
restrictions" within the meaning of section 10.  If the Program as you
received it, or any part of it, contains a notice stating that it is
governed by this License along with a term that is a further
restriction, you may remove that term.  If a license document contains
a further restriction but permits relicensing or conveying under this
License, you may add to a covered work material governed by the terms
of that license document, provided that the further restriction does
not survive such relicensing or conveying.

  If you add terms to a covered work in accord with this section, you
must place, in the relevant source files, a statement of the
additional terms that apply to those files, or a notice indicating
where to find the applicable terms.

  Additional terms, permissive or non-permissive, may be stated in the
form of a separately written license, or stated as exceptions;
the above requirements apply either way.

  8. Termination.

  You may not propagate or modify a covered work except as expressly
provided under this License.  Any attempt otherwise to propagate or
modify it is void, and will automatically terminate your rights under
this License (including any patent licenses granted under the third
paragraph of section 11).

  However, if you cease all violation of this License, then your
license from a particular copyright holder is reinstated (a)
provisionally, unless and until the copyright holder explicitly and
finally terminates your license, and (b) permanently, if the copyright
holder fails to notify you of the violation by some reasonable means
prior to 60 days after the cessation.

  Moreover, your license from a particular copyright holder is
reinstated permanently if the copyright holder notifies you of the
violation by some reasonable means, this is the first time you have
received notice of violation of this License (for any work) from that
copyright holder, and you cure the violation prior to 30 days after
your receipt of the notice.

  Termination of your rights under this section does not terminate the
licenses of parties who have received copies or rights from you under
this License.  If your rights have been terminated and not permanently
reinstated, you do not qualify to receive new licenses for the same
material under section 10.

  9. Acceptance Not Required for Having Copies.

  You are not required to accept this License in order to receive or
run a copy of the Program.  Ancillary propagation of a covered work
occurring solely as a consequence of using peer-to-peer transmission
to receive a copy likewise does not require acceptance.  However,
nothing other than this License grants you permission to propagate or
modify any covered work.  These actions infringe copyright if you do
not accept this License.  Therefore, by modifying or propagating a
covered work, you indicate your acceptance of this License to do so.

  10. Automatic Licensing of Downstream Recipients.

  Each time you convey a covered work, the recipient automatically
receives a license from the original licensors, to run, modify and
propagate that work, subject to this License.  You are not responsible
for enforcing compliance by third parties with this License.

  An "entity transaction" is a transaction transferring control of an
organization, or substantially all assets of one, or subdividing an
organization, or merging organizations.  If propagation of a covered
work results from an entity transaction, each party to that
transaction who receives a copy of the work also receives whatever
licenses to the work the party's predecessor in interest had or could
give under the previous paragraph, plus a right to possession of the
Corresponding Source of the work from the predecessor in interest, if
the predecessor has it or can get it with reasonable efforts.

  You may not impose any further restrictions on the exercise of the
rights granted or affirmed under this License.  For example, you may
not impose a license fee, royalty, or other charge for exercise of
rights granted under this License, and you may not initiate litigation
(including a cross-claim or counterclaim in a lawsuit) alleging that
any patent claim is infringed by making, using, selling, offering for
sale, or importing the Program or any portion of it.

  11. Patents.

  A "contributor" is a copyright holder who authorizes use under this
License of the Program or a work on which the Program is based.  The
work thus licensed is called the contributor's "contributor version".

  A contributor's "essential patent claims" are all patent claims
owned or controlled by the contributor, whether already acquired or
hereafter acquired, that would be infringed by some manner, permitted
by this License, of making, using, or selling its contributor version,
but do not include claims that would be infringed only as a
consequence of further modification of the contributor version.  For
purposes of this definition, "control" includes the right to grant
patent sublicenses in a manner consistent with the requirements of
this License.

  Each contributor grants you a non-exclusive, worldwide, royalty-free
patent license under the contributor's essential patent claims, to
make, use, sell, offer for sale, import and otherwise run, modify and
propagate the contents of its contributor version.

  In the following three paragraphs, a "patent license" is any express
agreement or commitment, however denominated, not to enforce a patent
(such as an express permission to practice a patent or covenant not to
sue for patent infringement).  To "grant" such a patent license to a
party means to make such an agreement or commitment not to enforce a
patent against the party.

  If you convey a covered work, knowingly relying on a patent license,
and the Corresponding Source of the work is not available for anyone
to copy, free of charge and under the terms of this License, through a
publicly available network server or other readily accessible means,
then you must either (1) cause the Corresponding Source to be so
available, or (2) arrange to deprive yourself of the benefit of the
patent license for this particular work, or (3) arrange, in a manner
consistent with the requirements of this License, to extend the patent
license to downstream recipients.  "Knowingly relying" means you have
actual knowledge that, but for the patent license, your conveying the
covered work in a country, or your recipient's use of the covered work
in a country, would infringe one or more identifiable patents in that
country that you have reason to believe are valid.

  If, pursuant to or in connection with a single transaction or
arrangement, you convey, or propagate by procuring conveyance of, a
covered work, and grant a patent license to some of the parties
receiving the covered work authorizing them to use, propagate, modify
or convey a specific copy of the covered work, then the patent license
you grant is automatically extended to all recipients of the covered
work and works based on it.

  A patent license is "discriminatory" if it does not include within
the scope of its coverage, prohibits the exercise of, or is
conditioned on the non-exercise of one or more of the rights that are
specifically granted under this License.  You may not convey a covered
work if you are a party to an arrangement with a third party that is
in the business of distributing software, under which you make payment
to the third party based on the extent of your activity of conveying
the work, and under which the third party grants, to any of the
parties who would receive the covered work from you, a discriminatory
patent license (a) in connection with copies of the covered work
conveyed by you (or copies made from those copies), or (b) primarily
for and in connection with specific products or compilations that
contain the covered work, unless you entered into that arrangement,
or that patent license was granted, prior to 28 March 2007.

  Nothing in this License shall be construed as excluding or limiting
any implied license or other defenses to infringement that may
otherwise be available to you under applicable patent law.

  12. No Surrender of Others' Freedom.

  If conditions are imposed on you (whether by court order, agreement or
otherwise) that contradict the conditions of this License, they do not
excuse you from the conditions of this License.  If you cannot convey a
covered work so as to satisfy simultaneously your obligations under this
License and any other pertinent obligations, then as a consequence you may
not convey it at all.  For example, if you agree to terms that obligate you
to collect a royalty for further conveying from those to whom you convey
the Program, the only way you could satisfy both those terms and this
License would be to refrain entirely from conveying the Program.

  13. Use with the GNU Affero General Public License.

  Notwithstanding any other provision of this License, you have
permission to link or combine any covered work with a work licensed
under version 3 of the GNU Affero General Public License into a single
combined work, and to convey the resulting work.  The terms of this
License will continue to apply to the part which is the covered work,
but the special requirements of the GNU Affero General Public License,
section 13, concerning interaction through a network will apply to the
combination as such.

  14. Revised Versions of this License.

  The Free Software Foundation may publish revised and/or new versions of
the GNU General Public License from time to time.  Such new versions will
be similar in spirit to the present version, but may differ in detail to
address new problems or concerns.

  Each version is given a distinguishing version number.  If the
Program specifies that a certain numbered version of the GNU General
Public License "or any later version" applies to it, you have the
option of following the terms and conditions either of that numbered
version or of any later version published by the Free Software
Foundation.  If the Program does not specify a version number of the
GNU General Public License, you may choose any version ever published
by the Free Software Foundation.

  If the Program specifies that a proxy can decide which future
versions of the GNU General Public License can be used, that proxy's
public statement of acceptance of a version permanently authorizes you
to choose that version for the Program.

  Later license versions may give you additional or different
permissions.  However, no additional obligations are imposed on any
author or copyright holder as a result of your choosing to follow a
later version.

  15. Disclaimer of Warranty.

  THERE IS NO WARRANTY FOR THE PROGRAM, TO THE EXTENT PERMITTED BY
APPLICABLE LAW.  EXCEPT WHEN OTHERWISE STATED IN WRITING THE COPYRIGHT
HOLDERS AND/OR OTHER PARTIES PROVIDE THE PROGRAM "AS IS" WITHOUT WARRANTY
OF ANY KIND, EITHER EXPRESSED OR IMPLIED, INCLUDING, BUT NOT LIMITED TO,
THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR
PURPOSE.  THE ENTIRE RISK AS TO THE QUALITY AND PERFORMANCE OF THE PROGRAM
IS WITH YOU.  SHOULD THE PROGRAM PROVE DEFECTIVE, YOU ASSUME THE COST OF
ALL NECESSARY SERVICING, REPAIR OR CORRECTION.

  16. Limitation of Liability.

  IN NO EVENT UNLESS REQUIRED BY APPLICABLE LAW OR AGREED TO IN WRITING
WILL ANY COPYRIGHT HOLDER, OR ANY OTHER PARTY WHO MODIFIES AND/OR CONVEYS
THE PROGRAM AS PERMITTED ABOVE, BE LIABLE TO YOU FOR DAMAGES, INCLUDING ANY
GENERAL, SPECIAL, INCIDENTAL OR CONSEQUENTIAL DAMAGES ARISING OUT OF THE
USE OR INABILITY TO USE THE PROGRAM (INCLUDING BUT NOT LIMITED TO LOSS OF
DATA OR DATA BEING RENDERED INACCURATE OR LOSSES SUSTAINED BY YOU OR THIRD
PARTIES OR A FAILURE OF THE PROGRAM TO OPERATE WITH ANY OTHER PROGRAMS),
EVEN IF SUCH HOLDER OR OTHER PARTY HAS BEEN ADVISED OF THE POSSIBILITY OF
SUCH DAMAGES.

  17. Interpretation of Sections 15 and 16.

  If the disclaimer of warranty and limitation of liability provided
above cannot be given local legal effect according to their terms,
reviewing courts shall apply local law that most closely approximates
an absolute waiver of all civil liability in connection with the
Program, unless a warranty or assumption of liability accompanies a
copy of the Program in return for a fee.

                     END OF TERMS AND CONDITIONS

            How to Apply These Terms to Your New Programs

  If you develop a new program, and you want it to be of the greatest
possible use to the public, the best way to achieve this is to make it
free software which everyone can redistribute and change under these terms.

  To do so, attach the following notices to the program.  It is safest
to attach them to the start of each source file to most effectively
state the exclusion of warranty; and each file should have at least
the "copyright" line and a pointer to where the full notice is found.

    <one line to give the program's name and a brief idea of what it does.>
    Copyright (C) <year>  <name of author>

    This program is free software: you can redistribute it and/or modify
    it under the terms of the GNU General Public License as published by
    the Free Software Foundation, either version 3 of the License, or
    (at your option) any later version.

    This program is distributed in the hope that it will be useful,
    but WITHOUT ANY WARRANTY; without even the implied warranty of
    MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
    GNU General Public License for more details.

    You should have received a copy of the GNU General Public License
    along with this program.  If not, see <http://www.gnu.org/licenses/>.

Also add information on how to contact you by electronic and paper mail.

  If the program does terminal interaction, make it output a short
notice like this when it starts in an interactive mode:

    <program>  Copyright (C) <year>  <name of author>
    This program comes with ABSOLUTELY NO WARRANTY; for details type `show w'.
    This is free software, and you are welcome to redistribute it
    under certain conditions; type `show c' for details.

The hypothetical commands `show w' and `show c' should show the appropriate
parts of the General Public License.  Of course, your program's commands
might be different; for a GUI interface, you would use an "about box".

  You should also get your employer (if you work as a programmer) or school,
if any, to sign a "copyright disclaimer" for the program, if necessary.
For more information on this, and how to apply and follow the GNU GPL, see
<http://www.gnu.org/licenses/>.

  The GNU General Public License does not permit incorporating your program
into proprietary programs.  If your program is a subroutine library, you
may consider it more useful to permit linking proprietary applications with
the library.  If this is what you want to do, use the GNU Lesser General
Public License instead of this License.  But first, please read
<http://www.gnu.org/philosophy/why-not-lgpl.html>.
""",
    ),
    "qtbase/src/3rdparty/blake2/COPYING": UpstreamFile(
        url="https://github.com/qt/qtbase/blob/v6.12.1/src/3rdparty/blake2/COPYING",
        blob="4133656d1ef98e70b04c05db69e7bc59347f1fa9",
        text="""\
CC0 1.0 Universal

Statement of Purpose

The laws of most jurisdictions throughout the world automatically confer
exclusive Copyright and Related Rights (defined below) upon the creator and
subsequent owner(s) (each and all, an "owner") of an original work of
authorship and/or a database (each, a "Work").

Certain owners wish to permanently relinquish those rights to a Work for the
purpose of contributing to a commons of creative, cultural and scientific
works ("Commons") that the public can reliably and without fear of later
claims of infringement build upon, modify, incorporate in other works, reuse
and redistribute as freely as possible in any form whatsoever and for any
purposes, including without limitation commercial purposes. These owners may
contribute to the Commons to promote the ideal of a free culture and the
further production of creative, cultural and scientific works, or to gain
reputation or greater distribution for their Work in part through the use and
efforts of others.

For these and/or other purposes and motivations, and without any expectation
of additional consideration or compensation, the person associating CC0 with a
Work (the "Affirmer"), to the extent that he or she is an owner of Copyright
and Related Rights in the Work, voluntarily elects to apply CC0 to the Work
and publicly distribute the Work under its terms, with knowledge of his or her
Copyright and Related Rights in the Work and the meaning and intended legal
effect of CC0 on those rights.

1. Copyright and Related Rights. A Work made available under CC0 may be
protected by copyright and related or neighboring rights ("Copyright and
Related Rights"). Copyright and Related Rights include, but are not limited
to, the following:

  i. the right to reproduce, adapt, distribute, perform, display, communicate,
  and translate a Work;

  ii. moral rights retained by the original author(s) and/or performer(s);

  iii. publicity and privacy rights pertaining to a person's image or likeness
  depicted in a Work;

  iv. rights protecting against unfair competition in regards to a Work,
  subject to the limitations in paragraph 4(a), below;

  v. rights protecting the extraction, dissemination, use and reuse of data in
  a Work;

  vi. database rights (such as those arising under Directive 96/9/EC of the
  European Parliament and of the Council of 11 March 1996 on the legal
  protection of databases, and under any national implementation thereof,
  including any amended or successor version of such directive); and

  vii. other similar, equivalent or corresponding rights throughout the world
  based on applicable law or treaty, and any national implementations thereof.

2. Waiver. To the greatest extent permitted by, but not in contravention of,
applicable law, Affirmer hereby overtly, fully, permanently, irrevocably and
unconditionally waives, abandons, and surrenders all of Affirmer's Copyright
and Related Rights and associated claims and causes of action, whether now
known or unknown (including existing as well as future claims and causes of
action), in the Work (i) in all territories worldwide, (ii) for the maximum
duration provided by applicable law or treaty (including future time
extensions), (iii) in any current or future medium and for any number of
copies, and (iv) for any purpose whatsoever, including without limitation
commercial, advertising or promotional purposes (the "Waiver"). Affirmer makes
the Waiver for the benefit of each member of the public at large and to the
detriment of Affirmer's heirs and successors, fully intending that such Waiver
shall not be subject to revocation, rescission, cancellation, termination, or
any other legal or equitable action to disrupt the quiet enjoyment of the Work
by the public as contemplated by Affirmer's express Statement of Purpose.

3. Public License Fallback. Should any part of the Waiver for any reason be
judged legally invalid or ineffective under applicable law, then the Waiver
shall be preserved to the maximum extent permitted taking into account
Affirmer's express Statement of Purpose. In addition, to the extent the Waiver
is so judged Affirmer hereby grants to each affected person a royalty-free,
non transferable, non sublicensable, non exclusive, irrevocable and
unconditional license to exercise Affirmer's Copyright and Related Rights in
the Work (i) in all territories worldwide, (ii) for the maximum duration
provided by applicable law or treaty (including future time extensions), (iii)
in any current or future medium and for any number of copies, and (iv) for any
purpose whatsoever, including without limitation commercial, advertising or
promotional purposes (the "License"). The License shall be deemed effective as
of the date CC0 was applied by Affirmer to the Work. Should any part of the
License for any reason be judged legally invalid or ineffective under
applicable law, such partial invalidity or ineffectiveness shall not
invalidate the remainder of the License, and in such case Affirmer hereby
affirms that he or she will not (i) exercise any of his or her remaining
Copyright and Related Rights in the Work or (ii) assert any associated claims
and causes of action with respect to the Work, in either case contrary to
Affirmer's express Statement of Purpose.

4. Limitations and Disclaimers.

  a. No trademark or patent rights held by Affirmer are waived, abandoned,
  surrendered, licensed or otherwise affected by this document.

  b. Affirmer offers the Work as-is and makes no representations or warranties
  of any kind concerning the Work, express, implied, statutory or otherwise,
  including without limitation warranties of title, merchantability, fitness
  for a particular purpose, non infringement, or the absence of latent or
  other defects, accuracy, or the present or absence of errors, whether or not
  discoverable, all to the greatest extent permissible under applicable law.

  c. Affirmer disclaims responsibility for clearing rights of other persons
  that may apply to the Work or any use thereof, including without limitation
  any person's Copyright and Related Rights in the Work. Further, Affirmer
  disclaims responsibility for obtaining any necessary consents, permissions
  or other rights required for any use of the Work.

  d. Affirmer understands and acknowledges that Creative Commons is not a
  party to this document and has no duty or obligation with respect to this
  CC0 or use of the Work.

For more information, please see
<http://creativecommons.org/publicdomain/zero/1.0/>


                                 Apache License
                           Version 2.0, January 2004
                        http://www.apache.org/licenses/

   TERMS AND CONDITIONS FOR USE, REPRODUCTION, AND DISTRIBUTION

   1. Definitions.

      "License" shall mean the terms and conditions for use, reproduction,
      and distribution as defined by Sections 1 through 9 of this document.

      "Licensor" shall mean the copyright owner or entity authorized by
      the copyright owner that is granting the License.

      "Legal Entity" shall mean the union of the acting entity and all
      other entities that control, are controlled by, or are under common
      control with that entity. For the purposes of this definition,
      "control" means (i) the power, direct or indirect, to cause the
      direction or management of such entity, whether by contract or
      otherwise, or (ii) ownership of fifty percent (50%) or more of the
      outstanding shares, or (iii) beneficial ownership of such entity.

      "You" (or "Your") shall mean an individual or Legal Entity
      exercising permissions granted by this License.

      "Source" form shall mean the preferred form for making modifications,
      including but not limited to software source code, documentation
      source, and configuration files.

      "Object" form shall mean any form resulting from mechanical
      transformation or translation of a Source form, including but
      not limited to compiled object code, generated documentation,
      and conversions to other media types.

      "Work" shall mean the work of authorship, whether in Source or
      Object form, made available under the License, as indicated by a
      copyright notice that is included in or attached to the work
      (an example is provided in the Appendix below).

      "Derivative Works" shall mean any work, whether in Source or Object
      form, that is based on (or derived from) the Work and for which the
      editorial revisions, annotations, elaborations, or other modifications
      represent, as a whole, an original work of authorship. For the purposes
      of this License, Derivative Works shall not include works that remain
      separable from, or merely link (or bind by name) to the interfaces of,
      the Work and Derivative Works thereof.

      "Contribution" shall mean any work of authorship, including
      the original version of the Work and any modifications or additions
      to that Work or Derivative Works thereof, that is intentionally
      submitted to Licensor for inclusion in the Work by the copyright owner
      or by an individual or Legal Entity authorized to submit on behalf of
      the copyright owner. For the purposes of this definition, "submitted"
      means any form of electronic, verbal, or written communication sent
      to the Licensor or its representatives, including but not limited to
      communication on electronic mailing lists, source code control systems,
      and issue tracking systems that are managed by, or on behalf of, the
      Licensor for the purpose of discussing and improving the Work, but
      excluding communication that is conspicuously marked or otherwise
      designated in writing by the copyright owner as "Not a Contribution."

      "Contributor" shall mean Licensor and any individual or Legal Entity
      on behalf of whom a Contribution has been received by Licensor and
      subsequently incorporated within the Work.

   2. Grant of Copyright License. Subject to the terms and conditions of
      this License, each Contributor hereby grants to You a perpetual,
      worldwide, non-exclusive, no-charge, royalty-free, irrevocable
      copyright license to reproduce, prepare Derivative Works of,
      publicly display, publicly perform, sublicense, and distribute the
      Work and such Derivative Works in Source or Object form.

   3. Grant of Patent License. Subject to the terms and conditions of
      this License, each Contributor hereby grants to You a perpetual,
      worldwide, non-exclusive, no-charge, royalty-free, irrevocable
      (except as stated in this section) patent license to make, have made,
      use, offer to sell, sell, import, and otherwise transfer the Work,
      where such license applies only to those patent claims licensable
      by such Contributor that are necessarily infringed by their
      Contribution(s) alone or by combination of their Contribution(s)
      with the Work to which such Contribution(s) was submitted. If You
      institute patent litigation against any entity (including a
      cross-claim or counterclaim in a lawsuit) alleging that the Work
      or a Contribution incorporated within the Work constitutes direct
      or contributory patent infringement, then any patent licenses
      granted to You under this License for that Work shall terminate
      as of the date such litigation is filed.

   4. Redistribution. You may reproduce and distribute copies of the
      Work or Derivative Works thereof in any medium, with or without
      modifications, and in Source or Object form, provided that You
      meet the following conditions:

      (a) You must give any other recipients of the Work or
          Derivative Works a copy of this License; and

      (b) You must cause any modified files to carry prominent notices
          stating that You changed the files; and

      (c) You must retain, in the Source form of any Derivative Works
          that You distribute, all copyright, patent, trademark, and
          attribution notices from the Source form of the Work,
          excluding those notices that do not pertain to any part of
          the Derivative Works; and

      (d) If the Work includes a "NOTICE" text file as part of its
          distribution, then any Derivative Works that You distribute must
          include a readable copy of the attribution notices contained
          within such NOTICE file, excluding those notices that do not
          pertain to any part of the Derivative Works, in at least one
          of the following places: within a NOTICE text file distributed
          as part of the Derivative Works; within the Source form or
          documentation, if provided along with the Derivative Works; or,
          within a display generated by the Derivative Works, if and
          wherever such third-party notices normally appear. The contents
          of the NOTICE file are for informational purposes only and
          do not modify the License. You may add Your own attribution
          notices within Derivative Works that You distribute, alongside
          or as an addendum to the NOTICE text from the Work, provided
          that such additional attribution notices cannot be construed
          as modifying the License.

      You may add Your own copyright statement to Your modifications and
      may provide additional or different license terms and conditions
      for use, reproduction, or distribution of Your modifications, or
      for any such Derivative Works as a whole, provided Your use,
      reproduction, and distribution of the Work otherwise complies with
      the conditions stated in this License.

   5. Submission of Contributions. Unless You explicitly state otherwise,
      any Contribution intentionally submitted for inclusion in the Work
      by You to the Licensor shall be under the terms and conditions of
      this License, without any additional terms or conditions.
      Notwithstanding the above, nothing herein shall supersede or modify
      the terms of any separate license agreement you may have executed
      with Licensor regarding such Contributions.

   6. Trademarks. This License does not grant permission to use the trade
      names, trademarks, service marks, or product names of the Licensor,
      except as required for reasonable and customary use in describing the
      origin of the Work and reproducing the content of the NOTICE file.

   7. Disclaimer of Warranty. Unless required by applicable law or
      agreed to in writing, Licensor provides the Work (and each
      Contributor provides its Contributions) on an "AS IS" BASIS,
      WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or
      implied, including, without limitation, any warranties or conditions
      of TITLE, NON-INFRINGEMENT, MERCHANTABILITY, or FITNESS FOR A
      PARTICULAR PURPOSE. You are solely responsible for determining the
      appropriateness of using or redistributing the Work and assume any
      risks associated with Your exercise of permissions under this License.

   8. Limitation of Liability. In no event and under no legal theory,
      whether in tort (including negligence), contract, or otherwise,
      unless required by applicable law (such as deliberate and grossly
      negligent acts) or agreed to in writing, shall any Contributor be
      liable to You for damages, including any direct, indirect, special,
      incidental, or consequential damages of any character arising as a
      result of this License or out of the use or inability to use the
      Work (including but not limited to damages for loss of goodwill,
      work stoppage, computer failure or malfunction, or any and all
      other commercial damages or losses), even if such Contributor
      has been advised of the possibility of such damages.

   9. Accepting Warranty or Additional Liability. While redistributing
      the Work or Derivative Works thereof, You may choose to offer,
      and charge a fee for, acceptance of support, warranty, indemnity,
      or other liability obligations and/or rights consistent with this
      License. However, in accepting such obligations, You may act only
      on Your own behalf and on Your sole responsibility, not on behalf
      of any other Contributor, and only if You agree to indemnify,
      defend, and hold each Contributor harmless for any liability
      incurred by, or claims asserted against, such Contributor by reason
      of your accepting any such warranty or additional liability.

   END OF TERMS AND CONDITIONS

   APPENDIX: How to apply the Apache License to your work.

      To apply the Apache License to your work, attach the following
      boilerplate notice, with the fields enclosed by brackets "[]"
      replaced with your own identifying information. (Don't include
      the brackets!)  The text should be enclosed in the appropriate
      comment syntax for the file format. We also recommend that a
      file or class name and description of purpose be included on the
      same "printed page" as the copyright notice for easier
      identification within third-party archives.

   Copyright [yyyy] [name of copyright owner]

   Licensed under the Apache License, Version 2.0 (the "License");
   you may not use this file except in compliance with the License.
   You may obtain a copy of the License at

       http://www.apache.org/licenses/LICENSE-2.0

   Unless required by applicable law or agreed to in writing, software
   distributed under the License is distributed on an "AS IS" BASIS,
   WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
   See the License for the specific language governing permissions and
   limitations under the License.
""",
    ),
    "qtbase/src/3rdparty/double-conversion/LICENSE": UpstreamFile(
        url=("https://github.com/qt/qtbase/blob/v6.12.1/src/3rdparty/double-conversion/LICENSE"),
        blob="933718a9ef9dae4cb4afa56e490211760d8a949f",
        text="""\
Copyright 2006-2011, the V8 project authors. All rights reserved.
Redistribution and use in source and binary forms, with or without
modification, are permitted provided that the following conditions are
met:

    * Redistributions of source code must retain the above copyright
      notice, this list of conditions and the following disclaimer.
    * Redistributions in binary form must reproduce the above
      copyright notice, this list of conditions and the following
      disclaimer in the documentation and/or other materials provided
      with the distribution.
    * Neither the name of Google Inc. nor the names of its
      contributors may be used to endorse or promote products derived
      from this software without specific prior written permission.

THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS
"AS IS" AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT
LIMITED TO, THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR
A PARTICULAR PURPOSE ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT
OWNER OR CONTRIBUTORS BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL,
SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT
LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS OF USE,
DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND ON ANY
THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT
(INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE
OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.
""",
    ),
    "qtbase/src/3rdparty/easing/LICENSE": UpstreamFile(
        url="https://github.com/qt/qtbase/blob/v6.12.1/src/3rdparty/easing/LICENSE",
        blob="5dc85c4712b3b1db970e09ca67f5af461680345e",
        text="""\
Copyright (c) 2001 Robert Penner
All rights reserved.

Redistribution and use in source and binary forms, with or without modification,
are permitted provided that the following conditions are met:

    * Redistributions of source code must retain the above copyright notice,
      this list of conditions and the following disclaimer.
    * Redistributions in binary form must reproduce the above copyright notice,
      this list of conditions and the following disclaimer in the documentation
      and/or other materials provided with the distribution.
    * Neither the name of the author nor the names of contributors may be used
      to endorse or promote products derived from this software without specific
      prior written permission.

THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS" AND
ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE IMPLIED
WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE ARE
DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT OWNER OR CONTRIBUTORS BE LIABLE FOR
ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES
(INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES;
LOSS OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND ON
ANY THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT
(INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE OF THIS
SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.
""",
    ),
    "qtbase/LICENSES/CC0-1.0.txt": UpstreamFile(
        url="https://github.com/qt/qtbase/blob/v6.12.1/LICENSES/CC0-1.0.txt",
        blob="0e259d42c996742e9e3cba14c677129b2c1b6311",
        text="""\
Creative Commons Legal Code

CC0 1.0 Universal

    CREATIVE COMMONS CORPORATION IS NOT A LAW FIRM AND DOES NOT PROVIDE
    LEGAL SERVICES. DISTRIBUTION OF THIS DOCUMENT DOES NOT CREATE AN
    ATTORNEY-CLIENT RELATIONSHIP. CREATIVE COMMONS PROVIDES THIS
    INFORMATION ON AN "AS-IS" BASIS. CREATIVE COMMONS MAKES NO WARRANTIES
    REGARDING THE USE OF THIS DOCUMENT OR THE INFORMATION OR WORKS
    PROVIDED HEREUNDER, AND DISCLAIMS LIABILITY FOR DAMAGES RESULTING FROM
    THE USE OF THIS DOCUMENT OR THE INFORMATION OR WORKS PROVIDED
    HEREUNDER.

Statement of Purpose

The laws of most jurisdictions throughout the world automatically confer
exclusive Copyright and Related Rights (defined below) upon the creator
and subsequent owner(s) (each and all, an "owner") of an original work of
authorship and/or a database (each, a "Work").

Certain owners wish to permanently relinquish those rights to a Work for
the purpose of contributing to a commons of creative, cultural and
scientific works ("Commons") that the public can reliably and without fear
of later claims of infringement build upon, modify, incorporate in other
works, reuse and redistribute as freely as possible in any form whatsoever
and for any purposes, including without limitation commercial purposes.
These owners may contribute to the Commons to promote the ideal of a free
culture and the further production of creative, cultural and scientific
works, or to gain reputation or greater distribution for their Work in
part through the use and efforts of others.

For these and/or other purposes and motivations, and without any
expectation of additional consideration or compensation, the person
associating CC0 with a Work (the "Affirmer"), to the extent that he or she
is an owner of Copyright and Related Rights in the Work, voluntarily
elects to apply CC0 to the Work and publicly distribute the Work under its
terms, with knowledge of his or her Copyright and Related Rights in the
Work and the meaning and intended legal effect of CC0 on those rights.

1. Copyright and Related Rights. A Work made available under CC0 may be
protected by copyright and related or neighboring rights ("Copyright and
Related Rights"). Copyright and Related Rights include, but are not
limited to, the following:

  i. the right to reproduce, adapt, distribute, perform, display,
     communicate, and translate a Work;
 ii. moral rights retained by the original author(s) and/or performer(s);
iii. publicity and privacy rights pertaining to a person's image or
     likeness depicted in a Work;
 iv. rights protecting against unfair competition in regards to a Work,
     subject to the limitations in paragraph 4(a), below;
  v. rights protecting the extraction, dissemination, use and reuse of data
     in a Work;
 vi. database rights (such as those arising under Directive 96/9/EC of the
     European Parliament and of the Council of 11 March 1996 on the legal
     protection of databases, and under any national implementation
     thereof, including any amended or successor version of such
     directive); and
vii. other similar, equivalent or corresponding rights throughout the
     world based on applicable law or treaty, and any national
     implementations thereof.

2. Waiver. To the greatest extent permitted by, but not in contravention
of, applicable law, Affirmer hereby overtly, fully, permanently,
irrevocably and unconditionally waives, abandons, and surrenders all of
Affirmer's Copyright and Related Rights and associated claims and causes
of action, whether now known or unknown (including existing as well as
future claims and causes of action), in the Work (i) in all territories
worldwide, (ii) for the maximum duration provided by applicable law or
treaty (including future time extensions), (iii) in any current or future
medium and for any number of copies, and (iv) for any purpose whatsoever,
including without limitation commercial, advertising or promotional
purposes (the "Waiver"). Affirmer makes the Waiver for the benefit of each
member of the public at large and to the detriment of Affirmer's heirs and
successors, fully intending that such Waiver shall not be subject to
revocation, rescission, cancellation, termination, or any other legal or
equitable action to disrupt the quiet enjoyment of the Work by the public
as contemplated by Affirmer's express Statement of Purpose.

3. Public License Fallback. Should any part of the Waiver for any reason
be judged legally invalid or ineffective under applicable law, then the
Waiver shall be preserved to the maximum extent permitted taking into
account Affirmer's express Statement of Purpose. In addition, to the
extent the Waiver is so judged Affirmer hereby grants to each affected
person a royalty-free, non transferable, non sublicensable, non exclusive,
irrevocable and unconditional license to exercise Affirmer's Copyright and
Related Rights in the Work (i) in all territories worldwide, (ii) for the
maximum duration provided by applicable law or treaty (including future
time extensions), (iii) in any current or future medium and for any number
of copies, and (iv) for any purpose whatsoever, including without
limitation commercial, advertising or promotional purposes (the
"License"). The License shall be deemed effective as of the date CC0 was
applied by Affirmer to the Work. Should any part of the License for any
reason be judged legally invalid or ineffective under applicable law, such
partial invalidity or ineffectiveness shall not invalidate the remainder
of the License, and in such case Affirmer hereby affirms that he or she
will not (i) exercise any of his or her remaining Copyright and Related
Rights in the Work or (ii) assert any associated claims and causes of
action with respect to the Work, in either case contrary to Affirmer's
express Statement of Purpose.

4. Limitations and Disclaimers.

 a. No trademark or patent rights held by Affirmer are waived, abandoned,
    surrendered, licensed or otherwise affected by this document.
 b. Affirmer offers the Work as-is and makes no representations or
    warranties of any kind concerning the Work, express, implied,
    statutory or otherwise, including without limitation warranties of
    title, merchantability, fitness for a particular purpose, non
    infringement, or the absence of latent or other defects, accuracy, or
    the present or absence of errors, whether or not discoverable, all to
    the greatest extent permissible under applicable law.
 c. Affirmer disclaims responsibility for clearing rights of other persons
    that may apply to the Work or any use thereof, including without
    limitation any person's Copyright and Related Rights in the Work.
    Further, Affirmer disclaims responsibility for obtaining any necessary
    consents, permissions or other rights required for any use of the
    Work.
 d. Affirmer understands and acknowledges that Creative Commons is not a
    party to this document and has no duty or obligation with respect to
    this CC0 or use of the Work.
""",
    ),
    "qtbase/src/3rdparty/pcre2/LICENCE.md": UpstreamFile(
        url=("https://github.com/qt/qtbase/blob/v6.12.1/src/3rdparty/pcre2/LICENCE.md"),
        blob="f6fba35db25ba5a4326fa2f4a86a536a24392b30",
        text="""\
PCRE2 Licence
=============

| SPDX-License-Identifier: | BSD-3-Clause WITH PCRE2-exception |
|---------|-------|

PCRE2 is a library of functions to support regular expressions whose syntax
and semantics are as close as possible to those of the Perl 5 language.

Releases 10.00 and above of PCRE2 are distributed under the terms of the "BSD"
licence, as specified below, with one exemption for certain binary
redistributions. The documentation for PCRE2, supplied in the "doc" directory,
is distributed under the same terms as the software itself. The data in the
testdata directory is not copyrighted and is in the public domain.

The basic library functions are written in C and are freestanding. Also
included in the distribution is a just-in-time compiler that can be used to
optimize pattern matching. This is an optional feature that can be omitted when
the library is built. The just-in-time compiler is separately licensed under the
"2-clause BSD" licence.


COPYRIGHT
---------

### The basic library functions

    Written by:       Philip Hazel
    Email local part: Philip.Hazel
    Email domain:     gmail.com

    Retired from University of Cambridge Computing Service,
    Cambridge, England.

    Copyright (c) 1997-2007 University of Cambridge
    Copyright (c) 2007-2024 Philip Hazel
    All rights reserved.

### PCRE2 Just-In-Time compilation support

    Written by:       Zoltan Herczeg
    Email local part: hzmester
    Email domain:     freemail.hu

    Copyright (c) 2010-2024 Zoltan Herczeg
    All rights reserved.

### Stack-less Just-In-Time compiler

    Written by:       Zoltan Herczeg
    Email local part: hzmester
    Email domain:     freemail.hu

    Copyright (c) 2009-2024 Zoltan Herczeg
    All rights reserved.

The code in the `deps/sljit` directory has its own LICENSE file.

### All other contributions

Many other contributors have participated in the authorship of PCRE2. As PCRE2
has never required a Contributor Licensing Agreement, or other copyright
assignment agreement, all contributions have copyright retained by each
original contributor or their employer.


THE "BSD" LICENCE
-----------------

Redistribution and use in source and binary forms, with or without
modification, are permitted provided that the following conditions are met:

* Redistributions of source code must retain the above copyright notices,
  this list of conditions and the following disclaimer.

* Redistributions in binary form must reproduce the above copyright
  notices, this list of conditions and the following disclaimer in the
  documentation and/or other materials provided with the distribution.

* Neither the name of the University of Cambridge nor the names of any
  contributors may be used to endorse or promote products derived from this
  software without specific prior written permission.

THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS"
AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE
IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE
ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT OWNER OR CONTRIBUTORS BE
LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR
CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF
SUBSTITUTE GOODS OR SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS
INTERRUPTION) HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN
CONTRACT, STRICT LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE)
ARISING IN ANY WAY OUT OF THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF THE
POSSIBILITY OF SUCH DAMAGE.


EXEMPTION FOR BINARY LIBRARY-LIKE PACKAGES
------------------------------------------

The second condition in the BSD licence (covering binary redistributions) does
not apply all the way down a chain of software. If binary package A includes
PCRE2, it must respect the condition, but if package B is software that
includes package A, the condition is not imposed on package B unless it uses
PCRE2 independently.
""",
    ),
    "qtbase/src/3rdparty/pcre2/LICENSE-SLJIT": UpstreamFile(
        url=("https://github.com/qt/qtbase/blob/v6.12.1/src/3rdparty/pcre2/LICENSE-SLJIT"),
        blob="0aaecaaa28677aa1d3d69025ffab957131eca25d",
        text="""\
/*
 *    Stack-less Just-In-Time compiler
 *
 *    Copyright Zoltan Herczeg (hzmester@freemail.hu). All rights reserved.
 *
 * Redistribution and use in source and binary forms, with or without modification, are
 * permitted provided that the following conditions are met:
 *
 *   1. Redistributions of source code must retain the above copyright notice, this list of
 *      conditions and the following disclaimer.
 *
 *   2. Redistributions in binary form must reproduce the above copyright notice, this list
 *      of conditions and the following disclaimer in the documentation and/or other materials
 *      provided with the distribution.
 *
 * THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDER(S) AND CONTRIBUTORS ``AS IS'' AND ANY
 * EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE IMPLIED WARRANTIES
 * OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE ARE DISCLAIMED. IN NO EVENT
 * SHALL THE COPYRIGHT HOLDER(S) OR CONTRIBUTORS BE LIABLE FOR ANY DIRECT, INDIRECT,
 * INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT LIMITED
 * TO, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS OF USE, DATA, OR PROFITS; OR
 * BUSINESS INTERRUPTION) HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN
 * CONTRACT, STRICT LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN
 * ANY WAY OUT OF THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.
 */
""",
    ),
    "qtbase/src/3rdparty/rfc6234/LICENSE": UpstreamFile(
        url="https://github.com/qt/qtbase/blob/v6.12.1/src/3rdparty/rfc6234/LICENSE",
        blob="7075960ee2352927c085b342778cad0921e41e59",
        text="""\
Copyright (c) 2011 IETF Trust and the persons identified as
authors of the code.  All rights reserved.

Redistribution and use in source and binary forms, with or
without modification, are permitted provided that the following
conditions are met:

- Redistributions of source code must retain the above
  copyright notice, this list of conditions and
  the following disclaimer.

- Redistributions in binary form must reproduce the above
  copyright notice, this list of conditions and the following
  disclaimer in the documentation and/or other materials provided
  with the distribution.

- Neither the name of Internet Society, IETF or IETF Trust, nor
  the names of specific contributors, may be used to endorse or
  promote products derived from this software without specific
  prior written permission.

THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND
CONTRIBUTORS "AS IS" AND ANY EXPRESS OR IMPLIED WARRANTIES,
INCLUDING, BUT NOT LIMITED TO, THE IMPLIED WARRANTIES OF
MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE ARE
DISCLAIMED.  IN NO EVENT SHALL THE COPYRIGHT OWNER OR
CONTRIBUTORS BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL,
SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT
NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES;
LOSS OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION)
HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN
CONTRACT, STRICT LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR
OTHERWISE) ARISING IN ANY WAY OUT OF THE USE OF THIS SOFTWARE,
EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.
""",
    ),
    "qtbase/LICENSES/LicenseRef-SHA1-Public-Domain.txt": UpstreamFile(
        url=(
            "https://github.com/qt/qtbase/blob/v6.12.1/LICENSES/LicenseRef-SHA1-Public-Domain.txt"
        ),
        blob="2ebbf9a78ad592c705e5b6e22e20cfb8f1d11abf",
        text="""\
100% free public domain implementation of the SHA-1 algorithm
by Dominik Reichl <dominik.reichl@t-online.de>
Web: http://www.dominik-reichl.de/
""",
    ),
    "qtbase/src/3rdparty/sha3/BRG_ENDIAN_LICENSE": UpstreamFile(
        url=("https://github.com/qt/qtbase/blob/v6.12.1/src/3rdparty/sha3/BRG_ENDIAN_LICENSE"),
        blob="175347c263695d49a36af6ff40d4893753ae0867",
        text="""\
Copyright (c) 1998-2013, Brian Gladman, Worcester, UK. All rights reserved.

The redistribution and use of this software (with or without changes)
is allowed without the payment of fees or royalties provided that:

  source code distributions include the above copyright notice, this
  list of conditions and the following disclaimer;

  binary distributions include the above copyright notice, this list
  of conditions and the following disclaimer in their documentation.

This software is provided 'as is' with no explicit or implied warranties
in respect of its operation, including, but not limited to, correctness
and fitness for purpose.
""",
    ),
    "qtbase/src/3rdparty/sha3/CC0_LICENSE": UpstreamFile(
        url=("https://github.com/qt/qtbase/blob/v6.12.1/src/3rdparty/sha3/CC0_LICENSE"),
        blob="cff12c3d88965af8aff06e83420b546ea9b54f02",
        text="""\
CREATIVE COMMONS CORPORATION IS NOT A LAW FIRM AND DOES NOT PROVIDE LEGAL SERVICES. DISTRIBUTION OF
THIS DOCUMENT DOES NOT CREATE AN ATTORNEY-CLIENT RELATIONSHIP. CREATIVE COMMONS PROVIDES THIS
INFORMATION ON AN "AS-IS" BASIS. CREATIVE COMMONS MAKES NO WARRANTIES REGARDING THE USE OF THIS
DOCUMENT OR THE INFORMATION OR WORKS PROVIDED HEREUNDER, AND DISCLAIMS LIABILITY FOR DAMAGES
RESULTING FROM THE USE OF THIS DOCUMENT OR THE INFORMATION OR WORKS PROVIDED HEREUNDER.

Statement of Purpose

The laws of most jurisdictions throughout the world automatically confer exclusive Copyright and
Related Rights (defined below) upon the creator and subsequent owner(s) (each and all, an "owner")
of an original work of authorship and/or a database (each, a "Work").

Certain owners wish to permanently relinquish those rights to a Work for the purpose of contributing
to a commons of creative, cultural and scientific works ("Commons") that the public can reliably and
without fear of later claims of infringement build upon, modify, incorporate in other works, reuse
and redistribute as freely as possible in any form whatsoever and for any purposes, including
without limitation commercial purposes. These owners may contribute to the Commons to promote the
ideal of a free culture and the further production of creative, cultural and scientific works, or to
gain reputation or greater distribution for their Work in part through the use and efforts of
others.

For these and/or other purposes and motivations, and without any expectation of additional
consideration or compensation, the person associating CC0 with a Work (the "Affirmer"), to the
extent that he or she is an owner of Copyright and Related Rights in the Work, voluntarily elects to
apply CC0 to the Work and publicly distribute the Work under its terms, with knowledge of his or her
Copyright and Related Rights in the Work and the meaning and intended legal effect of CC0 on those
rights.

1. Copyright and Related Rights. A Work made available under CC0 may be protected by copyright and
   related or neighboring rights ("Copyright and Related Rights"). Copyright and Related Rights
   include, but are not limited to, the following:

  i. the right to reproduce, adapt, distribute, perform, display, communicate, and translate a Work;

  ii. moral rights retained by the original author(s) and/or performer(s);

  iii. publicity and privacy rights pertaining to a person's image or likeness depicted in a Work;

  iv. rights protecting against unfair competition in regards to a Work, subject to the limitations
      in paragraph 4(a), below;

  v. rights protecting the extraction, dissemination, use and reuse of data in a Work;

  vi. database rights (such as those arising under Directive 96/9/EC of the European Parliament and
      of the Council of 11 March 1996 on the legal protection of databases, and under any national
      implementation thereof, including any amended or successor version of such directive); and

  vii. other similar, equivalent or corresponding rights throughout the world based on applicable
       law or treaty, and any national implementations thereof.

2. Waiver. To the greatest extent permitted by, but not in contravention of, applicable law,
   Affirmer hereby overtly, fully, permanently, irrevocably and unconditionally waives, abandons,
   and surrenders all of Affirmer's Copyright and Related Rights and associated claims and causes of
   action, whether now known or unknown (including existing as well as future claims and causes of
   action), in the Work (i) in all territories worldwide, (ii) for the maximum duration provided by
   applicable law or treaty (including future time extensions), (iii) in any current or future
   medium and for any number of copies, and (iv) for any purpose whatsoever, including without
   limitation commercial, advertising or promotional purposes (the "Waiver"). Affirmer makes the
   Waiver for the benefit of each member of the public at large and to the detriment of Affirmer's
   heirs and successors, fully intending that such Waiver shall not be subject to revocation,
   rescission, cancellation, termination, or any other legal or equitable action to disrupt the
   quiet enjoyment of the Work by the public as contemplated by Affirmer's express Statement of
   Purpose.

3. Public License Fallback. Should any part of the Waiver for any reason be judged legally invalid
   or ineffective under applicable law, then the Waiver shall be preserved to the maximum extent
   permitted taking into account Affirmer's express Statement of Purpose. In addition, to the extent
   the Waiver is so judged Affirmer hereby grants to each affected person a royalty-free, non
   transferable, non sublicensable, non exclusive, irrevocable and unconditional license to exercise
   Affirmer's Copyright and Related Rights in the Work (i) in all territories worldwide, (ii) for
   the maximum duration provided by applicable law or treaty (including future time extensions),
   (iii) in any current or future medium and for any number of copies, and (iv) for any purpose
   whatsoever, including without limitation commercial, advertising or promotional purposes (the
   "License"). The License shall be deemed effective as of the date CC0 was applied by Affirmer to
   the Work. Should any part of the License for any reason be judged legally invalid or ineffective
   under applicable law, such partial invalidity or ineffectiveness shall not invalidate the
   remainder of the License, and in such case Affirmer hereby affirms that he or she will not (i)
   exercise any of his or her remaining Copyright and Related Rights in the Work or (ii) assert any
   associated claims and causes of action with respect to the Work, in either case contrary to
   Affirmer's express Statement of Purpose.

4. Limitations and Disclaimers.

a. No trademark or patent rights held by Affirmer are waived, abandoned, surrendered, licensed or
   otherwise affected by this document.

b. Affirmer offers the Work as-is and makes no representations or warranties of any kind concerning
   the Work, express, implied, statutory or otherwise, including without limitation warranties of
   title, merchantability, fitness for a particular purpose, non infringement, or the absence of
   latent or other defects, accuracy, or the present or absence of errors, whether or not
   discoverable, all to the greatest extent permissible under applicable law.

c. Affirmer disclaims responsibility for clearing rights of other persons that may apply to the Work
   or any use thereof, including without limitation any person's Copyright and Related Rights in the
   Work. Further, Affirmer disclaims responsibility for obtaining any necessary consents,
   permissions or other rights required for any use of the Work.

d. Affirmer understands and acknowledges that Creative Commons is not a party to this document and
   has no duty or obligation with respect to this CC0 or use of the Work.
""",
    ),
    "qtbase/src/3rdparty/tinycbor/LICENSE": UpstreamFile(
        url=("https://github.com/qt/qtbase/blob/v6.12.1/src/3rdparty/tinycbor/LICENSE"),
        blob="4aad977ceb5eff86d2e86b6e22c6626e27c2e388",
        text="""\
MIT License

Copyright (c) 2017 Intel Corporation

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
""",
    ),
    "qtbase/src/3rdparty/zlib/LICENSE": UpstreamFile(
        url="https://github.com/qt/qtbase/blob/v6.12.1/src/3rdparty/zlib/LICENSE",
        blob="9c57e18006ec54be5d52d0bd4ff04cd5432c975f",
        text="""\
  This software is provided 'as-is', without any express or implied
  warranty.  In no event will the authors be held liable for any damages
  arising from the use of this software.

  Permission is granted to anyone to use this software for any purpose,
  including commercial applications, and to alter it and redistribute it
  freely, subject to the following restrictions:

  1. The origin of this software must not be misrepresented; you must not
     claim that you wrote the original software. If you use this software
     in a product, an acknowledgment in the product documentation would be
     appreciated but is not required.
  2. Altered source versions must be plainly marked as such, and must not be
     misrepresented as being the original software.
  3. This notice may not be removed or altered from any source distribution.

  Jean-loup Gailly        Mark Adler
  jloup@gzip.org          madler@alumni.caltech.edu

If you use the zlib library in a product, we would appreciate *not* receiving
lengthy legal documents to sign.  The sources are provided for free but without
warranty of any kind.  The library has been entirely written by Jean-loup
Gailly and Mark Adler; it does not include third-party code.

If you redistribute modified sources, we would appreciate that you include in
the file ChangeLog history information documenting your changes.  Please read
the FAQ for more information on the distribution of modified source versions.

""",
    ),
    "qtbase/LICENSES/Apache-2.0.txt": UpstreamFile(
        url="https://github.com/qt/qtbase/blob/v6.12.1/LICENSES/Apache-2.0.txt",
        blob="136d90045663ab0acaeff2a3ecf0013c968de8c9",
        text="""\
Apache License
Version 2.0, January 2004
http://www.apache.org/licenses/

TERMS AND CONDITIONS FOR USE, REPRODUCTION, AND DISTRIBUTION

    1. Definitions.

        "License" shall mean the terms and conditions for use, reproduction, and distribution as defined by Sections 1 through 9 of this document.

        "Licensor" shall mean the copyright owner or entity authorized by the copyright owner that is granting the License.

        "Legal Entity" shall mean the union of the acting entity and all other entities that control, are controlled by, or are under common control with that entity. For the purposes of this definition, "control" means (i) the power, direct or indirect, to cause the direction or management of such entity, whether by contract or otherwise, or (ii) ownership of fifty percent (50%) or more of the outstanding shares, or (iii) beneficial ownership of such entity.

        "You" (or "Your") shall mean an individual or Legal Entity exercising permissions granted by this License.

        "Source" form shall mean the preferred form for making modifications, including but not limited to software source code, documentation source, and configuration files.

        "Object" form shall mean any form resulting from mechanical transformation or translation of a Source form, including but not limited to compiled object code, generated documentation, and conversions to other media types.

        "Work" shall mean the work of authorship, whether in Source or Object form, made available under the License, as indicated by a copyright notice that is included in or attached to the work (an example is provided in the Appendix below).

        "Derivative Works" shall mean any work, whether in Source or Object form, that is based on (or derived from) the Work and for which the editorial revisions, annotations, elaborations, or other modifications represent, as a whole, an original work of authorship. For the purposes of this License, Derivative Works shall not include works that remain separable from, or merely link (or bind by name) to the interfaces of, the Work and Derivative Works thereof.

        "Contribution" shall mean any work of authorship, including the original version of the Work and any modifications or additions to that Work or Derivative Works thereof, that is intentionally submitted to Licensor for inclusion in the Work by the copyright owner or by an individual or Legal Entity authorized to submit on behalf of the copyright owner. For the purposes of this definition, "submitted" means any form of electronic, verbal, or written communication sent to the Licensor or its representatives, including but not limited to communication on electronic mailing lists, source code control systems, and issue tracking systems that are managed by, or on behalf of, the Licensor for the purpose of discussing and improving the Work, but excluding communication that is conspicuously marked or otherwise designated in writing by the copyright owner as "Not a Contribution."

        "Contributor" shall mean Licensor and any individual or Legal Entity on behalf of whom a Contribution has been received by Licensor and subsequently incorporated within the Work.
    2. Grant of Copyright License. Subject to the terms and conditions of this License, each Contributor hereby grants to You a perpetual, worldwide, non-exclusive, no-charge, royalty-free, irrevocable copyright license to reproduce, prepare Derivative Works of, publicly display, publicly perform, sublicense, and distribute the Work and such Derivative Works in Source or Object form.
    3. Grant of Patent License. Subject to the terms and conditions of this License, each Contributor hereby grants to You a perpetual, worldwide, non-exclusive, no-charge, royalty-free, irrevocable (except as stated in this section) patent license to make, have made, use, offer to sell, sell, import, and otherwise transfer the Work, where such license applies only to those patent claims licensable by such Contributor that are necessarily infringed by their Contribution(s) alone or by combination of their Contribution(s) with the Work to which such Contribution(s) was submitted. If You institute patent litigation against any entity (including a cross-claim or counterclaim in a lawsuit) alleging that the Work or a Contribution incorporated within the Work constitutes direct or contributory patent infringement, then any patent licenses granted to You under this License for that Work shall terminate as of the date such litigation is filed.
    4. Redistribution. You may reproduce and distribute copies of the Work or Derivative Works thereof in any medium, with or without modifications, and in Source or Object form, provided that You meet the following conditions:
        (a) You must give any other recipients of the Work or Derivative Works a copy of this License; and
        (b) You must cause any modified files to carry prominent notices stating that You changed the files; and
        (c) You must retain, in the Source form of any Derivative Works that You distribute, all copyright, patent, trademark, and attribution notices from the Source form of the Work, excluding those notices that do not pertain to any part of the Derivative Works; and
        (d) If the Work includes a "NOTICE" text file as part of its distribution, then any Derivative Works that You distribute must include a readable copy of the attribution notices contained within such NOTICE file, excluding those notices that do not pertain to any part of the Derivative Works, in at least one of the following places: within a NOTICE text file distributed as part of the Derivative Works; within the Source form or documentation, if provided along with the Derivative Works; or, within a display generated by the Derivative Works, if and wherever such third-party notices normally appear. The contents of the NOTICE file are for informational purposes only and do not modify the License. You may add Your own attribution notices within Derivative Works that You distribute, alongside or as an addendum to the NOTICE text from the Work, provided that such additional attribution notices cannot be construed as modifying the License.

        You may add Your own copyright statement to Your modifications and may provide additional or different license terms and conditions for use, reproduction, or distribution of Your modifications, or for any such Derivative Works as a whole, provided Your use, reproduction, and distribution of the Work otherwise complies with the conditions stated in this License.
    5. Submission of Contributions. Unless You explicitly state otherwise, any Contribution intentionally submitted for inclusion in the Work by You to the Licensor shall be under the terms and conditions of this License, without any additional terms or conditions. Notwithstanding the above, nothing herein shall supersede or modify the terms of any separate license agreement you may have executed with Licensor regarding such Contributions.
    6. Trademarks. This License does not grant permission to use the trade names, trademarks, service marks, or product names of the Licensor, except as required for reasonable and customary use in describing the origin of the Work and reproducing the content of the NOTICE file.
    7. Disclaimer of Warranty. Unless required by applicable law or agreed to in writing, Licensor provides the Work (and each Contributor provides its Contributions) on an "AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied, including, without limitation, any warranties or conditions of TITLE, NON-INFRINGEMENT, MERCHANTABILITY, or FITNESS FOR A PARTICULAR PURPOSE. You are solely responsible for determining the appropriateness of using or redistributing the Work and assume any risks associated with Your exercise of permissions under this License.
    8. Limitation of Liability. In no event and under no legal theory, whether in tort (including negligence), contract, or otherwise, unless required by applicable law (such as deliberate and grossly negligent acts) or agreed to in writing, shall any Contributor be liable to You for damages, including any direct, indirect, special, incidental, or consequential damages of any character arising as a result of this License or out of the use or inability to use the Work (including but not limited to damages for loss of goodwill, work stoppage, computer failure or malfunction, or any and all other commercial damages or losses), even if such Contributor has been advised of the possibility of such damages.
    9. Accepting Warranty or Additional Liability. While redistributing the Work or Derivative Works thereof, You may choose to offer, and charge a fee for, acceptance of support, warranty, indemnity, or other liability obligations and/or rights consistent with this License. However, in accepting such obligations, You may act only on Your own behalf and on Your sole responsibility, not on behalf of any other Contributor, and only if You agree to indemnify, defend, and hold each Contributor harmless for any liability incurred by, or claims asserted against, such Contributor by reason of your accepting any such warranty or additional liability.

END OF TERMS AND CONDITIONS

APPENDIX: How to apply the Apache License to your work.

To apply the Apache License to your work, attach the following boilerplate notice, with the fields enclosed by brackets "[]" replaced with your own identifying information. (Don't include the brackets!) The text should be enclosed in the appropriate comment syntax for the file format. We also recommend that a file or class name and description of purpose be included on the same "printed page" as the copyright notice for easier identification within third-party archives.

Copyright [yyyy] [name of copyright owner]

Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at

http://www.apache.org/licenses/LICENSE-2.0

Unless required by applicable law or agreed to in writing, software
distributed under the License is distributed on an "AS IS" BASIS,
WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
See the License for the specific language governing permissions and
limitations under the License.
""",  # noqa: E501
    ),
    "qtbase/LICENSES/Unicode-3.0.txt": UpstreamFile(
        url="https://github.com/qt/qtbase/blob/v6.12.1/LICENSES/Unicode-3.0.txt",
        blob="739715c45cf49d00f3b3832cb353f8ffd385eb22",
        text="""\
UNICODE LICENSE V3

COPYRIGHT AND PERMISSION NOTICE

Copyright © 2004-2023 Unicode, Inc.

NOTICE TO USER: Carefully read the following legal agreement. BY
DOWNLOADING, INSTALLING, COPYING OR OTHERWISE USING DATA FILES, AND/OR
SOFTWARE, YOU UNEQUIVOCALLY ACCEPT, AND AGREE TO BE BOUND BY, ALL OF THE
TERMS AND CONDITIONS OF THIS AGREEMENT. IF YOU DO NOT AGREE, DO NOT
DOWNLOAD, INSTALL, COPY, DISTRIBUTE OR USE THE DATA FILES OR SOFTWARE.

Permission is hereby granted, free of charge, to any person obtaining a
copy of data files and any associated documentation (the "Data Files") or
software and any associated documentation (the "Software") to deal in the
Data Files or Software without restriction, including without limitation
the rights to use, copy, modify, merge, publish, distribute, and/or sell
copies of the Data Files or Software, and to permit persons to whom the
Data Files or Software are furnished to do so, provided that either (a)
this copyright and permission notice appear with all copies of the Data
Files or Software, or (b) this copyright and permission notice appear in
associated Documentation.

THE DATA FILES AND SOFTWARE ARE PROVIDED "AS IS", WITHOUT WARRANTY OF ANY
KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF
MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT OF
THIRD PARTY RIGHTS.

IN NO EVENT SHALL THE COPYRIGHT HOLDER OR HOLDERS INCLUDED IN THIS NOTICE
BE LIABLE FOR ANY CLAIM, OR ANY SPECIAL INDIRECT OR CONSEQUENTIAL DAMAGES,
OR ANY DAMAGES WHATSOEVER RESULTING FROM LOSS OF USE, DATA OR PROFITS,
WHETHER IN AN ACTION OF CONTRACT, NEGLIGENCE OR OTHER TORTIOUS ACTION,
ARISING OUT OF OR IN CONNECTION WITH THE USE OR PERFORMANCE OF THE DATA
FILES OR SOFTWARE.

Except as contained in this notice, the name of a copyright holder shall
not be used in advertising or otherwise to promote the sale, use or other
dealings in these Data Files or Software without prior written
authorization of the copyright holder.
""",
    ),
    "qtbase/src/gui/text/LICENSE.AGLFN.txt": UpstreamFile(
        url=("https://github.com/qt/qtbase/blob/v6.12.1/src/gui/text/LICENSE.AGLFN.txt"),
        blob="50abffca157c2b31aabcdc880a008ff8c15197c5",
        text="""\
Redistribution and use in source and binary forms, with or without
modification, are permitted provided that the following conditions are
met:

Redistributions of source code must retain the above copyright notice,
this list of conditions and the following disclaimer.

Redistributions in binary form must reproduce the above copyright
notice, this list of conditions and the following disclaimer in the
documentation and/or other materials provided with the distribution.

Neither the name of Adobe Systems Incorporated nor the names of its
contributors may be used to endorse or promote products derived from
this software without specific prior written permission.

THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS
"AS IS" AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT
LIMITED TO, THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR
A PARTICULAR PURPOSE ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT
HOLDER OR CONTRIBUTORS BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL,
SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT
LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS OF USE,
DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND ON ANY
THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT
(INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE
OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.
""",
    ),
    "qtbase/src/3rdparty/D3D12MemoryAllocator/LICENSE.txt": UpstreamFile(
        url=(
            "https://github.com/qt/qtbase/blob/v6.12.1/src/3rdparty/D3D12MemoryAllocator/LICENSE.txt"
        ),
        blob="3d5a69a6f5695507ecc9c412c783ca60572bf878",
        text="""\
Copyright (c) 2019-2026 Advanced Micro Devices, Inc. All rights reserved.

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in
all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT.  IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN
THE SOFTWARE.
""",
    ),
    "qtbase/src/3rdparty/freetype/LICENSE.txt": UpstreamFile(
        url=("https://github.com/qt/qtbase/blob/v6.12.1/src/3rdparty/freetype/LICENSE.txt"),
        blob="824f5c61290dec89f70df254990cb2a9e40fd6a9",
        text="""\
FREETYPE LICENSES
-----------------

The FreeType  2 font  engine is  copyrighted work  and cannot  be used
legally without  a software  license.  In order  to make  this project
usable to  a vast majority of  developers, we distribute it  under two
mutually exclusive open-source licenses.

This means that *you* must choose  *one* of the two licenses described
below, then obey all its terms and conditions when using FreeType 2 in
any of your projects or products.

  - The FreeType License,  found in the file  `docs/FTL.TXT`, which is
    similar to the  original BSD license *with*  an advertising clause
    that forces  you to explicitly  cite the FreeType project  in your
    product's  documentation.  All  details are  in the  license file.
    This license is suited to products which don't use the GNU General
    Public License.

    Note that  this license  is compatible to  the GNU  General Public
    License version 3, but not version 2.

  - The   GNU   General   Public   License   version   2,   found   in
    `docs/GPLv2.TXT`  (any  later  version  can  be  used  also),  for
    programs  which  already  use  the  GPL.  Note  that  the  FTL  is
    incompatible with GPLv2 due to its advertisement clause.

The contributed  BDF and PCF  drivers come  with a license  similar to
that  of the  X Window  System.   It is  compatible to  the above  two
licenses (see files `src/bdf/README`  and `src/pcf/README`).  The same
holds   for   the   source    code   files   `src/base/fthash.c`   and
`include/freetype/internal/fthash.h`; they wer part  of the BDF driver
in earlier FreeType versions.

The gzip  module uses the  zlib license (see  `src/gzip/zlib.h`) which
too is compatible to the above two licenses.

The  MD5 checksum  support  (only used  for  debugging in  development
builds) is in the public domain.

-- FTL.TXT --

The FreeType Project LICENSE
----------------------------

        2006-Jan-27

Copyright 1996-2002, 2006 by
David Turner, Robert Wilhelm, and Werner Lemberg



Introduction
============

The FreeType  Project is distributed in  several archive packages;
some of them may contain, in addition to the FreeType font engine,
various tools and  contributions which rely on, or  relate to, the
FreeType Project.

This  license applies  to all  files found  in such  packages, and
which do not  fall under their own explicit  license.  The license
affects  thus  the  FreeType   font  engine,  the  test  programs,
documentation and makefiles, at the very least.

This  license   was  inspired  by  the  BSD,   Artistic,  and  IJG
(Independent JPEG  Group) licenses, which  all encourage inclusion
and  use of  free  software in  commercial  and freeware  products
alike.  As a consequence, its main points are that:

o We don't promise that this software works. However, we will be
interested in any kind of bug reports. (`as is' distribution)

o You can  use this software for whatever you  want, in parts or
full form, without having to pay us. (`royalty-free' usage)

o You may not pretend that  you wrote this software.  If you use
it, or  only parts of it,  in a program,  you must acknowledge
somewhere  in  your  documentation  that  you  have  used  the
FreeType code. (`credits')

We  specifically  permit  and  encourage  the  inclusion  of  this
software, with  or without modifications,  in commercial products.
We  disclaim  all warranties  covering  The  FreeType Project  and
assume no liability related to The FreeType Project.


Finally,  many  people  asked  us  for  a  preferred  form  for  a
credit/disclaimer to use in compliance with this license.  We thus
encourage you to use the following text:

""\"
Portions of this software are copyright © <year> The FreeType
Project (www.freetype.org).  All rights reserved.
""\"

Please replace <year> with the value from the FreeType version you
actually use.


Legal Terms
===========

0. Definitions
--------------

Throughout this license,  the terms `package', `FreeType Project',
and  `FreeType  archive' refer  to  the  set  of files  originally
distributed  by the  authors  (David Turner,  Robert Wilhelm,  and
Werner Lemberg) as the `FreeType Project', be they named as alpha,
beta or final release.

`You' refers to  the licensee, or person using  the project, where
`using' is a generic term including compiling the project's source
code as  well as linking it  to form a  `program' or `executable'.
This  program is  referred to  as  `a program  using the  FreeType
engine'.

This  license applies  to all  files distributed  in  the original
FreeType  Project,   including  all  source   code,  binaries  and
documentation,  unless  otherwise  stated   in  the  file  in  its
original, unmodified form as  distributed in the original archive.
If you are  unsure whether or not a particular  file is covered by
this license, you must contact us to verify this.

The FreeType  Project is copyright (C) 1996-2000  by David Turner,
Robert Wilhelm, and Werner Lemberg.  All rights reserved except as
specified below.

1. No Warranty
--------------

THE FREETYPE PROJECT  IS PROVIDED `AS IS' WITHOUT  WARRANTY OF ANY
KIND, EITHER  EXPRESS OR IMPLIED,  INCLUDING, BUT NOT  LIMITED TO,
WARRANTIES  OF  MERCHANTABILITY   AND  FITNESS  FOR  A  PARTICULAR
PURPOSE.  IN NO EVENT WILL ANY OF THE AUTHORS OR COPYRIGHT HOLDERS
BE LIABLE  FOR ANY DAMAGES CAUSED  BY THE USE OR  THE INABILITY TO
USE, OF THE FREETYPE PROJECT.

2. Redistribution
-----------------

This  license  grants  a  worldwide, royalty-free,  perpetual  and
irrevocable right  and license to use,  execute, perform, compile,
display,  copy,   create  derivative  works   of,  distribute  and
sublicense the  FreeType Project (in  both source and  object code
forms)  and  derivative works  thereof  for  any  purpose; and  to
authorize others  to exercise  some or all  of the  rights granted
herein, subject to the following conditions:

o Redistribution of  source code  must retain this  license file
(`FTL.TXT') unaltered; any  additions, deletions or changes to
the original  files must be clearly  indicated in accompanying
documentation.   The  copyright   notices  of  the  unaltered,
original  files must  be  preserved in  all  copies of  source
files.

o Redistribution in binary form must provide a  disclaimer  that
states  that  the software is based in part of the work of the
FreeType Team,  in  the  distribution  documentation.  We also
encourage you to put an URL to the FreeType web page  in  your
documentation, though this isn't mandatory.

These conditions  apply to any  software derived from or  based on
the FreeType Project,  not just the unmodified files.   If you use
our work, you  must acknowledge us.  However, no  fee need be paid
to us.

3. Advertising
--------------

Neither the  FreeType authors and  contributors nor you  shall use
the name of the  other for commercial, advertising, or promotional
purposes without specific prior written permission.

We suggest,  but do not require, that  you use one or  more of the
following phrases to refer  to this software in your documentation
or advertising  materials: `FreeType Project',  `FreeType Engine',
`FreeType library', or `FreeType Distribution'.

As  you have  not signed  this license,  you are  not  required to
accept  it.   However,  as  the FreeType  Project  is  copyrighted
material, only  this license, or  another one contracted  with the
authors, grants you  the right to use, distribute,  and modify it.
Therefore,  by  using,  distributing,  or modifying  the  FreeType
Project, you indicate that you understand and accept all the terms
of this license.

4. Contacts
-----------

There are two mailing lists related to FreeType:

o freetype@nongnu.org

Discusses general use and applications of FreeType, as well as
future and  wanted additions to the  library and distribution.
If  you are looking  for support,  start in  this list  if you
haven't found anything to help you in the documentation.

o freetype-devel@nongnu.org

Discusses bugs,  as well  as engine internals,  design issues,
specific licenses, porting, etc.

Our home page can be found at

https://www.freetype.org


--- end of FTL.TXT ---

--- GPLv2.TXT ---

\t\t    GNU GENERAL PUBLIC LICENSE
\t\t       Version 2, June 1991

 Copyright (C) 1989, 1991 Free Software Foundation, Inc.
     51 Franklin St, Fifth Floor, Boston, MA  02110-1301  USA
 Everyone is permitted to copy and distribute verbatim copies
 of this license document, but changing it is not allowed.

\t\t\t    Preamble

  The licenses for most software are designed to take away your
freedom to share and change it.  By contrast, the GNU General Public
License is intended to guarantee your freedom to share and change free
software--to make sure the software is free for all its users.  This
General Public License applies to most of the Free Software
Foundation's software and to any other program whose authors commit to
using it.  (Some other Free Software Foundation software is covered by
the GNU Library General Public License instead.)  You can apply it to
your programs, too.

  When we speak of free software, we are referring to freedom, not
price.  Our General Public Licenses are designed to make sure that you
have the freedom to distribute copies of free software (and charge for
this service if you wish), that you receive source code or can get it
if you want it, that you can change the software or use pieces of it
in new free programs; and that you know you can do these things.

  To protect your rights, we need to make restrictions that forbid
anyone to deny you these rights or to ask you to surrender the rights.
These restrictions translate to certain responsibilities for you if you
distribute copies of the software, or if you modify it.

  For example, if you distribute copies of such a program, whether
gratis or for a fee, you must give the recipients all the rights that
you have.  You must make sure that they, too, receive or can get the
source code.  And you must show them these terms so they know their
rights.

  We protect your rights with two steps: (1) copyright the software, and
(2) offer you this license which gives you legal permission to copy,
distribute and/or modify the software.

  Also, for each author's protection and ours, we want to make certain
that everyone understands that there is no warranty for this free
software.  If the software is modified by someone else and passed on, we
want its recipients to know that what they have is not the original, so
that any problems introduced by others will not reflect on the original
authors' reputations.

  Finally, any free program is threatened constantly by software
patents.  We wish to avoid the danger that redistributors of a free
program will individually obtain patent licenses, in effect making the
program proprietary.  To prevent this, we have made it clear that any
patent must be licensed for everyone's free use or not licensed at all.

  The precise terms and conditions for copying, distribution and
modification follow.

\t\t    GNU GENERAL PUBLIC LICENSE
   TERMS AND CONDITIONS FOR COPYING, DISTRIBUTION AND MODIFICATION

  0. This License applies to any program or other work which contains
a notice placed by the copyright holder saying it may be distributed
under the terms of this General Public License.  The "Program", below,
refers to any such program or work, and a "work based on the Program"
means either the Program or any derivative work under copyright law:
that is to say, a work containing the Program or a portion of it,
either verbatim or with modifications and/or translated into another
language.  (Hereinafter, translation is included without limitation in
the term "modification".)  Each licensee is addressed as "you".

Activities other than copying, distribution and modification are not
covered by this License; they are outside its scope.  The act of
running the Program is not restricted, and the output from the Program
is covered only if its contents constitute a work based on the
Program (independent of having been made by running the Program).
Whether that is true depends on what the Program does.

  1. You may copy and distribute verbatim copies of the Program's
source code as you receive it, in any medium, provided that you
conspicuously and appropriately publish on each copy an appropriate
copyright notice and disclaimer of warranty; keep intact all the
notices that refer to this License and to the absence of any warranty;
and give any other recipients of the Program a copy of this License
along with the Program.

You may charge a fee for the physical act of transferring a copy, and
you may at your option offer warranty protection in exchange for a fee.

  2. You may modify your copy or copies of the Program or any portion
of it, thus forming a work based on the Program, and copy and
distribute such modifications or work under the terms of Section 1
above, provided that you also meet all of these conditions:

    a) You must cause the modified files to carry prominent notices
    stating that you changed the files and the date of any change.

    b) You must cause any work that you distribute or publish, that in
    whole or in part contains or is derived from the Program or any
    part thereof, to be licensed as a whole at no charge to all third
    parties under the terms of this License.

    c) If the modified program normally reads commands interactively
    when run, you must cause it, when started running for such
    interactive use in the most ordinary way, to print or display an
    announcement including an appropriate copyright notice and a
    notice that there is no warranty (or else, saying that you provide
    a warranty) and that users may redistribute the program under
    these conditions, and telling the user how to view a copy of this
    License.  (Exception: if the Program itself is interactive but
    does not normally print such an announcement, your work based on
    the Program is not required to print an announcement.)

These requirements apply to the modified work as a whole.  If
identifiable sections of that work are not derived from the Program,
and can be reasonably considered independent and separate works in
themselves, then this License, and its terms, do not apply to those
sections when you distribute them as separate works.  But when you
distribute the same sections as part of a whole which is a work based
on the Program, the distribution of the whole must be on the terms of
this License, whose permissions for other licensees extend to the
entire whole, and thus to each and every part regardless of who wrote it.

Thus, it is not the intent of this section to claim rights or contest
your rights to work written entirely by you; rather, the intent is to
exercise the right to control the distribution of derivative or
collective works based on the Program.

In addition, mere aggregation of another work not based on the Program
with the Program (or with a work based on the Program) on a volume of
a storage or distribution medium does not bring the other work under
the scope of this License.

  3. You may copy and distribute the Program (or a work based on it,
under Section 2) in object code or executable form under the terms of
Sections 1 and 2 above provided that you also do one of the following:

    a) Accompany it with the complete corresponding machine-readable
    source code, which must be distributed under the terms of Sections
    1 and 2 above on a medium customarily used for software interchange; or,

    b) Accompany it with a written offer, valid for at least three
    years, to give any third party, for a charge no more than your
    cost of physically performing source distribution, a complete
    machine-readable copy of the corresponding source code, to be
    distributed under the terms of Sections 1 and 2 above on a medium
    customarily used for software interchange; or,

    c) Accompany it with the information you received as to the offer
    to distribute corresponding source code.  (This alternative is
    allowed only for noncommercial distribution and only if you
    received the program in object code or executable form with such
    an offer, in accord with Subsection b above.)

The source code for a work means the preferred form of the work for
making modifications to it.  For an executable work, complete source
code means all the source code for all modules it contains, plus any
associated interface definition files, plus the scripts used to
control compilation and installation of the executable.  However, as a
special exception, the source code distributed need not include
anything that is normally distributed (in either source or binary
form) with the major components (compiler, kernel, and so on) of the
operating system on which the executable runs, unless that component
itself accompanies the executable.

If distribution of executable or object code is made by offering
access to copy from a designated place, then offering equivalent
access to copy the source code from the same place counts as
distribution of the source code, even though third parties are not
compelled to copy the source along with the object code.

  4. You may not copy, modify, sublicense, or distribute the Program
except as expressly provided under this License.  Any attempt
otherwise to copy, modify, sublicense or distribute the Program is
void, and will automatically terminate your rights under this License.
However, parties who have received copies, or rights, from you under
this License will not have their licenses terminated so long as such
parties remain in full compliance.

  5. You are not required to accept this License, since you have not
signed it.  However, nothing else grants you permission to modify or
distribute the Program or its derivative works.  These actions are
prohibited by law if you do not accept this License.  Therefore, by
modifying or distributing the Program (or any work based on the
Program), you indicate your acceptance of this License to do so, and
all its terms and conditions for copying, distributing or modifying
the Program or works based on it.

  6. Each time you redistribute the Program (or any work based on the
Program), the recipient automatically receives a license from the
original licensor to copy, distribute or modify the Program subject to
these terms and conditions.  You may not impose any further
restrictions on the recipients' exercise of the rights granted herein.
You are not responsible for enforcing compliance by third parties to
this License.

  7. If, as a consequence of a court judgment or allegation of patent
infringement or for any other reason (not limited to patent issues),
conditions are imposed on you (whether by court order, agreement or
otherwise) that contradict the conditions of this License, they do not
excuse you from the conditions of this License.  If you cannot
distribute so as to satisfy simultaneously your obligations under this
License and any other pertinent obligations, then as a consequence you
may not distribute the Program at all.  For example, if a patent
license would not permit royalty-free redistribution of the Program by
all those who receive copies directly or indirectly through you, then
the only way you could satisfy both it and this License would be to
refrain entirely from distribution of the Program.

If any portion of this section is held invalid or unenforceable under
any particular circumstance, the balance of the section is intended to
apply and the section as a whole is intended to apply in other
circumstances.

It is not the purpose of this section to induce you to infringe any
patents or other property right claims or to contest validity of any
such claims; this section has the sole purpose of protecting the
integrity of the free software distribution system, which is
implemented by public license practices.  Many people have made
generous contributions to the wide range of software distributed
through that system in reliance on consistent application of that
system; it is up to the author/donor to decide if he or she is willing
to distribute software through any other system and a licensee cannot
impose that choice.

This section is intended to make thoroughly clear what is believed to
be a consequence of the rest of this License.

  8. If the distribution and/or use of the Program is restricted in
certain countries either by patents or by copyrighted interfaces, the
original copyright holder who places the Program under this License
may add an explicit geographical distribution limitation excluding
those countries, so that distribution is permitted only in or among
countries not thus excluded.  In such case, this License incorporates
the limitation as if written in the body of this License.

  9. The Free Software Foundation may publish revised and/or new versions
of the General Public License from time to time.  Such new versions will
be similar in spirit to the present version, but may differ in detail to
address new problems or concerns.

Each version is given a distinguishing version number.  If the Program
specifies a version number of this License which applies to it and "any
later version", you have the option of following the terms and conditions
either of that version or of any later version published by the Free
Software Foundation.  If the Program does not specify a version number of
this License, you may choose any version ever published by the Free Software
Foundation.

  10. If you wish to incorporate parts of the Program into other free
programs whose distribution conditions are different, write to the author
to ask for permission.  For software which is copyrighted by the Free
Software Foundation, write to the Free Software Foundation; we sometimes
make exceptions for this.  Our decision will be guided by the two goals
of preserving the free status of all derivatives of our free software and
of promoting the sharing and reuse of software generally.

\t\t\t    NO WARRANTY

  11. BECAUSE THE PROGRAM IS LICENSED FREE OF CHARGE, THERE IS NO WARRANTY
FOR THE PROGRAM, TO THE EXTENT PERMITTED BY APPLICABLE LAW.  EXCEPT WHEN
OTHERWISE STATED IN WRITING THE COPYRIGHT HOLDERS AND/OR OTHER PARTIES
PROVIDE THE PROGRAM "AS IS" WITHOUT WARRANTY OF ANY KIND, EITHER EXPRESSED
OR IMPLIED, INCLUDING, BUT NOT LIMITED TO, THE IMPLIED WARRANTIES OF
MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE.  THE ENTIRE RISK AS
TO THE QUALITY AND PERFORMANCE OF THE PROGRAM IS WITH YOU.  SHOULD THE
PROGRAM PROVE DEFECTIVE, YOU ASSUME THE COST OF ALL NECESSARY SERVICING,
REPAIR OR CORRECTION.

  12. IN NO EVENT UNLESS REQUIRED BY APPLICABLE LAW OR AGREED TO IN WRITING
WILL ANY COPYRIGHT HOLDER, OR ANY OTHER PARTY WHO MAY MODIFY AND/OR
REDISTRIBUTE THE PROGRAM AS PERMITTED ABOVE, BE LIABLE TO YOU FOR DAMAGES,
INCLUDING ANY GENERAL, SPECIAL, INCIDENTAL OR CONSEQUENTIAL DAMAGES ARISING
OUT OF THE USE OR INABILITY TO USE THE PROGRAM (INCLUDING BUT NOT LIMITED
TO LOSS OF DATA OR DATA BEING RENDERED INACCURATE OR LOSSES SUSTAINED BY
YOU OR THIRD PARTIES OR A FAILURE OF THE PROGRAM TO OPERATE WITH ANY OTHER
PROGRAMS), EVEN IF SUCH HOLDER OR OTHER PARTY HAS BEEN ADVISED OF THE
POSSIBILITY OF SUCH DAMAGES.

\t\t     END OF TERMS AND CONDITIONS

\t    How to Apply These Terms to Your New Programs

  If you develop a new program, and you want it to be of the greatest
possible use to the public, the best way to achieve this is to make it
free software which everyone can redistribute and change under these terms.

  To do so, attach the following notices to the program.  It is safest
to attach them to the start of each source file to most effectively
convey the exclusion of warranty; and each file should have at least
the "copyright" line and a pointer to where the full notice is found.

    <one line to give the program's name and a brief idea of what it does.>
    Copyright (C) <year>  <name of author>

    This program is free software; you can redistribute it and/or modify
    it under the terms of the GNU General Public License as published by
    the Free Software Foundation; either version 2 of the License, or
    (at your option) any later version.

    This program is distributed in the hope that it will be useful,
    but WITHOUT ANY WARRANTY; without even the implied warranty of
    MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
    GNU General Public License for more details.

    You should have received a copy of the GNU General Public License
    along with this program; if not, write to the Free Software
    Foundation, Inc., 51 Franklin St, Fifth Floor, Boston, MA  02110-1301  USA


Also add information on how to contact you by electronic and paper mail.

If the program is interactive, make it output a short notice like this
when it starts in an interactive mode:

    Gnomovision version 69, Copyright (C) year  name of author
    Gnomovision comes with ABSOLUTELY NO WARRANTY; for details type `show w'.
    This is free software, and you are welcome to redistribute it
    under certain conditions; type `show c' for details.

The hypothetical commands `show w' and `show c' should show the appropriate
parts of the General Public License.  Of course, the commands you use may
be called something other than `show w' and `show c'; they could even be
mouse-clicks or menu items--whatever suits your program.

You should also get your employer (if you work as a programmer) or your
school, if any, to sign a "copyright disclaimer" for the program, if
necessary.  Here is a sample; alter the names:

  Yoyodyne, Inc., hereby disclaims all copyright interest in the program
  `Gnomovision' (which makes passes at compilers) written by James Hacker.

  <signature of Ty Coon>, 1 April 1989
  Ty Coon, President of Vice

This General Public License does not permit incorporating your program into
proprietary programs.  If your program is a subroutine library, you may
consider it more useful to permit linking proprietary applications with the
library.  If this is what you want to do, use the GNU Library General
Public License instead of this License.

--- end of GPLv2.TXT ---

""",
    ),
    "qtbase/src/3rdparty/freetype/ZLIB-LICENSE.txt": UpstreamFile(
        url=("https://github.com/qt/qtbase/blob/v6.12.1/src/3rdparty/freetype/ZLIB-LICENSE.txt"),
        blob="abbdfcc017787ab9737b2a649fad72cbd4dc5f63",
        text="""\
Copyright (C) 1995-2002 Jean-loup Gailly and Mark Adler

This software is provided 'as-is', without any express or implied
warranty.  In no event will the authors be held liable for any damages
arising from the use of this software.

Permission is granted to anyone to use this software for any purpose,
including commercial applications, and to alter it and redistribute it
freely, subject to the following restrictions:

1. The origin of this software must not be misrepresented; you must not
   claim that you wrote the original software. If you use this software
   in a product, an acknowledgment in the product documentation would be
   appreciated but is not required.
2. Altered source versions must be plainly marked as such, and must not be
   misrepresented as being the original software.
3. This notice may not be removed or altered from any source distribution.

Jean-loup Gailly        Mark Adler
jloup@gzip.org          madler@alumni.caltech.edu
""",
    ),
    "qtbase/src/3rdparty/freetype/BDF-LICENSE.txt": UpstreamFile(
        url=("https://github.com/qt/qtbase/blob/v6.12.1/src/3rdparty/freetype/BDF-LICENSE.txt"),
        blob="6fb375cf8bafbc336c72126ff692411bc5b1c476",
        text="""\
Copyright (C) 2001-2002 by Francesco Zappa Nardelli

Permission is hereby granted, free of charge, to any person obtaining
a copy of this software and associated documentation files (the
"Software"), to deal in the Software without restriction, including
without limitation the rights to use, copy, modify, merge, publish,
distribute, sublicense, and/or sell copies of the Software, and to
permit persons to whom the Software is furnished to do so, subject to
the following conditions:

The above copyright notice and this permission notice shall be
included in all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND,
EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF
MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT.
IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY
CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT,
TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE
SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.

*** Portions of the driver (that is, bdflib.c and bdf.h):

Copyright 2000 Computing Research Labs, New Mexico State University
Copyright 2001-2002, 2011 Francesco Zappa Nardelli

Permission is hereby granted, free of charge, to any person obtaining a
copy of this software and associated documentation files (the "Software"),
to deal in the Software without restriction, including without limitation
the rights to use, copy, modify, merge, publish, distribute, sublicense,
and/or sell copies of the Software, and to permit persons to whom the
Software is furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in
all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT.  IN NO EVENT SHALL
THE COMPUTING RESEARCH LAB OR NEW MEXICO STATE UNIVERSITY BE LIABLE FOR ANY
CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT
OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR
THE USE OR OTHER DEALINGS IN THE SOFTWARE.
""",
    ),
    "qtbase/src/3rdparty/freetype/PCF-LICENSE.txt": UpstreamFile(
        url=("https://github.com/qt/qtbase/blob/v6.12.1/src/3rdparty/freetype/PCF-LICENSE.txt"),
        blob="2668007a5c0223011084b23179d7d3275b5a013c",
        text="""\
Copyright (C) 2000 by Francesco Zappa Nardelli

Permission is hereby granted, free of charge, to any person obtaining
a copy of this software and associated documentation files (the
"Software"), to deal in the Software without restriction, including
without limitation the rights to use, copy, modify, merge, publish,
distribute, sublicense, and/or sell copies of the Software, and to
permit persons to whom the Software is furnished to do so, subject to
the following conditions:

The above copyright notice and this permission notice shall be
included in all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND,
EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF
MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT.
IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY
CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT,
TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE
SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.

--

Copyright 1990, 1994, 1998  The Open Group

Permission to use, copy, modify, distribute, and sell this software and its
documentation for any purpose is hereby granted without fee, provided that
the above copyright notice appear in all copies and that both that
copyright notice and this permission notice appear in supporting
documentation.

The above copyright notice and this permission notice shall be included in
all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT.  IN NO EVENT SHALL THE
OPEN GROUP BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN
AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN
CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.

Except as contained in this notice, the name of The Open Group shall not be
used in advertising or otherwise to promote the sale, use or other dealings
in this Software without prior written authorization from The Open Group.
""",
    ),
    "qtbase/src/3rdparty/harfbuzz-ng/COPYING": UpstreamFile(
        url=("https://github.com/qt/qtbase/blob/v6.12.1/src/3rdparty/harfbuzz-ng/COPYING"),
        blob="1dd917e9f2e72167de69e3b5dadbc4e7db417da1",
        text="""\
HarfBuzz is licensed under the so-called "Old MIT" license.  Details follow.
For parts of HarfBuzz that are licensed under different licenses see individual
files names COPYING in subdirectories where applicable.

Copyright © 2010-2022  Google, Inc.
Copyright © 2015-2020  Ebrahim Byagowi
Copyright © 2019,2020  Facebook, Inc.
Copyright © 2012,2015  Mozilla Foundation
Copyright © 2011  Codethink Limited
Copyright © 2008,2010  Nokia Corporation and/or its subsidiary(-ies)
Copyright © 2009  Keith Stribley
Copyright © 2011  Martin Hosken and SIL International
Copyright © 2007  Chris Wilson
Copyright © 2005,2006,2020,2021,2022,2023  Behdad Esfahbod
Copyright © 2004,2007,2008,2009,2010,2013,2021,2022,2023  Red Hat, Inc.
Copyright © 1998-2005  David Turner and Werner Lemberg
Copyright © 2016  Igalia S.L.
Copyright © 2022  Matthias Clasen
Copyright © 2018,2021  Khaled Hosny
Copyright © 2018,2019,2020  Adobe, Inc
Copyright © 2013-2015  Alexei Podtelezhnikov

For full copyright notices consult the individual files in the package.


Permission is hereby granted, without written agreement and without
license or royalty fees, to use, copy, modify, and distribute this
software and its documentation for any purpose, provided that the
above copyright notice and the following two paragraphs appear in
all copies of this software.

IN NO EVENT SHALL THE COPYRIGHT HOLDER BE LIABLE TO ANY PARTY FOR
DIRECT, INDIRECT, SPECIAL, INCIDENTAL, OR CONSEQUENTIAL DAMAGES
ARISING OUT OF THE USE OF THIS SOFTWARE AND ITS DOCUMENTATION, EVEN
IF THE COPYRIGHT HOLDER HAS BEEN ADVISED OF THE POSSIBILITY OF SUCH
DAMAGE.

THE COPYRIGHT HOLDER SPECIFICALLY DISCLAIMS ANY WARRANTIES, INCLUDING,
BUT NOT LIMITED TO, THE IMPLIED WARRANTIES OF MERCHANTABILITY AND
FITNESS FOR A PARTICULAR PURPOSE.  THE SOFTWARE PROVIDED HEREUNDER IS
ON AN "AS IS" BASIS, AND THE COPYRIGHT HOLDER HAS NO OBLIGATION TO
PROVIDE MAINTENANCE, SUPPORT, UPDATES, ENHANCEMENTS, OR MODIFICATIONS.
""",
    ),
    "qtbase/src/3rdparty/icc/LICENSE.txt": UpstreamFile(
        url="https://github.com/qt/qtbase/blob/v6.12.1/src/3rdparty/icc/LICENSE.txt",
        blob="e25b1d39f1ee489362fe15dae6b01b9522735dc7",
        text="""\
For the file sRGB2014.icc:

Copyright International Color Consortium, 2015

This profile is made available by the International Color Consortium, and may be copied,
distributed, embedded, made, used, and sold without restriction. Altered versions of this
profile shall have the original identification and copyright information removed and
shall not be misrepresented as the original profile.

(original source location: http://www.color.org/srgbprofiles.xalter)
""",
    ),
    "qtbase/src/3rdparty/libpng/LICENSE": UpstreamFile(
        url="https://github.com/qt/qtbase/blob/v6.12.1/src/3rdparty/libpng/LICENSE",
        blob="1b765ae9f96abea77d3d9a88c543e3b5f4725813",
        text="""\
COPYRIGHT NOTICE, DISCLAIMER, and LICENSE
=========================================

PNG Reference Library License version 2
---------------------------------------

 * Copyright (c) 1995-2026 The PNG Reference Library Authors.
 * Copyright (c) 2018-2026 Cosmin Truta.
 * Copyright (c) 2000-2002, 2004, 2006-2018 Glenn Randers-Pehrson.
 * Copyright (c) 1996-1997 Andreas Dilger.
 * Copyright (c) 1995-1996 Guy Eric Schalnat, Group 42, Inc.

The software is supplied "as is", without warranty of any kind,
express or implied, including, without limitation, the warranties
of merchantability, fitness for a particular purpose, title, and
non-infringement.  In no event shall the Copyright owners, or
anyone distributing the software, be liable for any damages or
other liability, whether in contract, tort or otherwise, arising
from, out of, or in connection with the software, or the use or
other dealings in the software, even if advised of the possibility
of such damage.

Permission is hereby granted to use, copy, modify, and distribute
this software, or portions hereof, for any purpose, without fee,
subject to the following restrictions:

 1. The origin of this software must not be misrepresented; you
    must not claim that you wrote the original software.  If you
    use this software in a product, an acknowledgment in the product
    documentation would be appreciated, but is not required.

 2. Altered source versions must be plainly marked as such, and must
    not be misrepresented as being the original software.

 3. This Copyright notice may not be removed or altered from any
    source or altered source distribution.


PNG Reference Library License version 1 (for libpng 0.5 through 1.6.35)
-----------------------------------------------------------------------

libpng versions 1.0.7, July 1, 2000, through 1.6.35, July 15, 2018 are
Copyright (c) 2000-2002, 2004, 2006-2018 Glenn Randers-Pehrson, are
derived from libpng-1.0.6, and are distributed according to the same
disclaimer and license as libpng-1.0.6 with the following individuals
added to the list of Contributing Authors:

    Simon-Pierre Cadieux
    Eric S. Raymond
    Mans Rullgard
    Cosmin Truta
    Gilles Vollant
    James Yu
    Mandar Sahastrabuddhe
    Google Inc.
    Vadim Barkov

and with the following additions to the disclaimer:

    There is no warranty against interference with your enjoyment of
    the library or against infringement.  There is no warranty that our
    efforts or the library will fulfill any of your particular purposes
    or needs.  This library is provided with all faults, and the entire
    risk of satisfactory quality, performance, accuracy, and effort is
    with the user.

Some files in the "contrib" directory and some configure-generated
files that are distributed with libpng have other copyright owners, and
are released under other open source licenses.

libpng versions 0.97, January 1998, through 1.0.6, March 20, 2000, are
Copyright (c) 1998-2000 Glenn Randers-Pehrson, are derived from
libpng-0.96, and are distributed according to the same disclaimer and
license as libpng-0.96, with the following individuals added to the
list of Contributing Authors:

    Tom Lane
    Glenn Randers-Pehrson
    Willem van Schaik

libpng versions 0.89, June 1996, through 0.96, May 1997, are
Copyright (c) 1996-1997 Andreas Dilger, are derived from libpng-0.88,
and are distributed according to the same disclaimer and license as
libpng-0.88, with the following individuals added to the list of
Contributing Authors:

    John Bowler
    Kevin Bracey
    Sam Bushell
    Magnus Holmgren
    Greg Roelofs
    Tom Tanner

Some files in the "scripts" directory have other copyright owners,
but are released under this license.

libpng versions 0.5, May 1995, through 0.88, January 1996, are
Copyright (c) 1995-1996 Guy Eric Schalnat, Group 42, Inc.

For the purposes of this copyright and license, "Contributing Authors"
is defined as the following set of individuals:

    Andreas Dilger
    Dave Martindale
    Guy Eric Schalnat
    Paul Schmidt
    Tim Wegner

The PNG Reference Library is supplied "AS IS".  The Contributing
Authors and Group 42, Inc. disclaim all warranties, expressed or
implied, including, without limitation, the warranties of
merchantability and of fitness for any purpose.  The Contributing
Authors and Group 42, Inc. assume no liability for direct, indirect,
incidental, special, exemplary, or consequential damages, which may
result from the use of the PNG Reference Library, even if advised of
the possibility of such damage.

Permission is hereby granted to use, copy, modify, and distribute this
source code, or portions hereof, for any purpose, without fee, subject
to the following restrictions:

 1. The origin of this source code must not be misrepresented.

 2. Altered versions must be plainly marked as such and must not
    be misrepresented as being the original source.

 3. This Copyright notice may not be removed or altered from any
    source or altered source distribution.

The Contributing Authors and Group 42, Inc. specifically permit,
without fee, and encourage the use of this source code as a component
to supporting the PNG file format in commercial products.  If you use
this source code in a product, acknowledgment is not required but would
be appreciated.
""",
    ),
    "qtbase/src/3rdparty/md4c/LICENSE.md": UpstreamFile(
        url="https://github.com/qt/qtbase/blob/v6.12.1/src/3rdparty/md4c/LICENSE.md",
        blob="3baef6a38a10ed88ca55bb149907296ab7ff3462",
        text="""\

# The MIT License (MIT)

Copyright © 2016-2026 Martin Mitáš

Permission is hereby granted, free of charge, to any person obtaining a
copy of this software and associated documentation files (the “Software”),
to deal in the Software without restriction, including without limitation
the rights to use, copy, modify, merge, publish, distribute, sublicense,
and/or sell copies of the Software, and to permit persons to whom the
Software is furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included
in all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED “AS IS”, WITHOUT WARRANTY OF ANY KIND, EXPRESS
OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL
THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING
FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS
IN THE SOFTWARE.
""",
    ),
    "qtbase/src/gui/opengl/LICENSE.KHRONOS.txt": UpstreamFile(
        url=("https://github.com/qt/qtbase/blob/v6.12.1/src/gui/opengl/LICENSE.KHRONOS.txt"),
        blob="63b1e1f94076b2b8b0cc977a23d8430cc3ee4993",
        text="""\
Copyright (c) 2013-2014 The Khronos Group Inc.

Permission is hereby granted, free of charge, to any person obtaining a
copy of this software and/or associated documentation files (the
"Materials"), to deal in the Materials without restriction, including
without limitation the rights to use, copy, modify, merge, publish,
distribute, sublicense, and/or sell copies of the Materials, and to
permit persons to whom the Materials are furnished to do so, subject to
the following conditions:

The above copyright notice and this permission notice shall be included
in all copies or substantial portions of the Materials.

THE MATERIALS ARE PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND,
EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF
MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT.
IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY
CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT,
TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE
MATERIALS OR THE USE OR OTHER DEALINGS IN THE MATERIALS.
""",
    ),
    "qtbase/src/gui/rhi/LICENSE.MiniEngine.txt": UpstreamFile(
        url=("https://github.com/qt/qtbase/blob/v6.12.1/src/gui/rhi/LICENSE.MiniEngine.txt"),
        blob="b8b569d7746d98d07183806fb4af673fca6dfb57",
        text="""\
The MIT License (MIT)

Copyright (c) 2015 Microsoft

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.

""",
    ),
    "qtbase/src/gui/painting/LICENSE.QIMAGETRANSFORM.txt": UpstreamFile(
        url=(
            "https://github.com/qt/qtbase/blob/v6.12.1/src/gui/painting/LICENSE.QIMAGETRANSFORM.txt"
        ),
        blob="67c910826a99b2fe3c3e78c022c0aa56b102db1a",
        text="""\
qimagetransform.cpp was contributed by Daniel M. Duley based on code from Imlib2.

Copyright (C) 2004, 2005 Daniel M. Duley

Redistribution and use in source and binary forms, with or without
modification, are permitted provided that the following conditions
are met:

1. Redistributions of source code must retain the above copyright
   notice, this list of conditions and the following disclaimer.
2. Redistributions in binary form must reproduce the above copyright
   notice, this list of conditions and the following disclaimer in the
   documentation and/or other materials provided with the distribution.

THIS SOFTWARE IS PROVIDED BY THE AUTHOR ``AS IS'' AND ANY EXPRESS OR
IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE IMPLIED WARRANTIES
OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE ARE DISCLAIMED.
IN NO EVENT SHALL THE AUTHOR BE LIABLE FOR ANY DIRECT, INDIRECT,
INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT
NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS OF USE,
DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND ON ANY
THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT
(INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE OF
THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.



Imlib2 License

Copyright (C) 2000 Carsten Haitzler and various contributors (see
AUTHORS)

Permission is hereby granted, free of charge, to any person obtaining a
copy of this software and associated documentation files (the
"Software"), to deal in the Software without restriction, including
without limitation the rights to use, copy, modify, merge, publish,
distribute, sublicense, and/or sell copies of the Software, and to
permit persons to whom the Software is furnished to do so, subject to
the following conditions:

The above copyright notice and this permission notice shall be included
in all copies of the Software and its Copyright notices. In addition
publicly documented acknowledgment must be given that this software has
been used if no source code of this software is made available publicly.
This includes acknowledgments in either Copyright notices, Manuals,
Publicity and Marketing documents or any documentation provided with any
product containing this software. This License does not apply to any
software that links to the libraries provided by this software
(statically or dynamically), but only to the software provided.

Please see the COPYING.PLAIN for a plain-english explanation of this
notice and it's intent.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS
OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF
MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT.
IN NO EVENT SHALL THE AUTHORS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING
FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER
DEALINGS IN THE SOFTWARE.
""",
    ),
    "qtbase/src/gui/vulkan/LICENSE.txt": UpstreamFile(
        url="https://github.com/qt/qtbase/blob/v6.12.1/src/gui/vulkan/LICENSE.txt",
        blob="21dd179fc9ae5cfbce853b4d40803777f42865f3",
        text="""\
Copyright (c) 2015-2020 The Khronos Group Inc.

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in
all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT.  IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN
THE SOFTWARE.



Apache License
Version 2.0, January 2004
http://www.apache.org/licenses/

TERMS AND CONDITIONS FOR USE, REPRODUCTION, AND DISTRIBUTION

    1. Definitions.

        "License" shall mean the terms and conditions for use, reproduction, and distribution as defined by Sections 1 through 9 of this document.

        "Licensor" shall mean the copyright owner or entity authorized by the copyright owner that is granting the License.

        "Legal Entity" shall mean the union of the acting entity and all other entities that control, are controlled by, or are under common control with that entity. For the purposes of this definition, "control" means (i) the power, direct or indirect, to cause the direction or management of such entity, whether by contract or otherwise, or (ii) ownership of fifty percent (50%) or more of the outstanding shares, or (iii) beneficial ownership of such entity.

        "You" (or "Your") shall mean an individual or Legal Entity exercising permissions granted by this License.

        "Source" form shall mean the preferred form for making modifications, including but not limited to software source code, documentation source, and configuration files.

        "Object" form shall mean any form resulting from mechanical transformation or translation of a Source form, including but not limited to compiled object code, generated documentation, and conversions to other media types.

        "Work" shall mean the work of authorship, whether in Source or Object form, made available under the License, as indicated by a copyright notice that is included in or attached to the work (an example is provided in the Appendix below).

        "Derivative Works" shall mean any work, whether in Source or Object form, that is based on (or derived from) the Work and for which the editorial revisions, annotations, elaborations, or other modifications represent, as a whole, an original work of authorship. For the purposes of this License, Derivative Works shall not include works that remain separable from, or merely link (or bind by name) to the interfaces of, the Work and Derivative Works thereof.

        "Contribution" shall mean any work of authorship, including the original version of the Work and any modifications or additions to that Work or Derivative Works thereof, that is intentionally submitted to Licensor for inclusion in the Work by the copyright owner or by an individual or Legal Entity authorized to submit on behalf of the copyright owner. For the purposes of this definition, "submitted" means any form of electronic, verbal, or written communication sent to the Licensor or its representatives, including but not limited to communication on electronic mailing lists, source code control systems, and issue tracking systems that are managed by, or on behalf of, the Licensor for the purpose of discussing and improving the Work, but excluding communication that is conspicuously marked or otherwise designated in writing by the copyright owner as "Not a Contribution."

        "Contributor" shall mean Licensor and any individual or Legal Entity on behalf of whom a Contribution has been received by Licensor and subsequently incorporated within the Work.
    2. Grant of Copyright License. Subject to the terms and conditions of this License, each Contributor hereby grants to You a perpetual, worldwide, non-exclusive, no-charge, royalty-free, irrevocable copyright license to reproduce, prepare Derivative Works of, publicly display, publicly perform, sublicense, and distribute the Work and such Derivative Works in Source or Object form.
    3. Grant of Patent License. Subject to the terms and conditions of this License, each Contributor hereby grants to You a perpetual, worldwide, non-exclusive, no-charge, royalty-free, irrevocable (except as stated in this section) patent license to make, have made, use, offer to sell, sell, import, and otherwise transfer the Work, where such license applies only to those patent claims licensable by such Contributor that are necessarily infringed by their Contribution(s) alone or by combination of their Contribution(s) with the Work to which such Contribution(s) was submitted. If You institute patent litigation against any entity (including a cross-claim or counterclaim in a lawsuit) alleging that the Work or a Contribution incorporated within the Work constitutes direct or contributory patent infringement, then any patent licenses granted to You under this License for that Work shall terminate as of the date such litigation is filed.
    4. Redistribution. You may reproduce and distribute copies of the Work or Derivative Works thereof in any medium, with or without modifications, and in Source or Object form, provided that You meet the following conditions:
        (a) You must give any other recipients of the Work or Derivative Works a copy of this License; and
        (b) You must cause any modified files to carry prominent notices stating that You changed the files; and
        (c) You must retain, in the Source form of any Derivative Works that You distribute, all copyright, patent, trademark, and attribution notices from the Source form of the Work, excluding those notices that do not pertain to any part of the Derivative Works; and
        (d) If the Work includes a "NOTICE" text file as part of its distribution, then any Derivative Works that You distribute must include a readable copy of the attribution notices contained within such NOTICE file, excluding those notices that do not pertain to any part of the Derivative Works, in at least one of the following places: within a NOTICE text file distributed as part of the Derivative Works; within the Source form or documentation, if provided along with the Derivative Works; or, within a display generated by the Derivative Works, if and wherever such third-party notices normally appear. The contents of the NOTICE file are for informational purposes only and do not modify the License. You may add Your own attribution notices within Derivative Works that You distribute, alongside or as an addendum to the NOTICE text from the Work, provided that such additional attribution notices cannot be construed as modifying the License.

        You may add Your own copyright statement to Your modifications and may provide additional or different license terms and conditions for use, reproduction, or distribution of Your modifications, or for any such Derivative Works as a whole, provided Your use, reproduction, and distribution of the Work otherwise complies with the conditions stated in this License.
    5. Submission of Contributions. Unless You explicitly state otherwise, any Contribution intentionally submitted for inclusion in the Work by You to the Licensor shall be under the terms and conditions of this License, without any additional terms or conditions. Notwithstanding the above, nothing herein shall supersede or modify the terms of any separate license agreement you may have executed with Licensor regarding such Contributions.
    6. Trademarks. This License does not grant permission to use the trade names, trademarks, service marks, or product names of the Licensor, except as required for reasonable and customary use in describing the origin of the Work and reproducing the content of the NOTICE file.
    7. Disclaimer of Warranty. Unless required by applicable law or agreed to in writing, Licensor provides the Work (and each Contributor provides its Contributions) on an "AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied, including, without limitation, any warranties or conditions of TITLE, NON-INFRINGEMENT, MERCHANTABILITY, or FITNESS FOR A PARTICULAR PURPOSE. You are solely responsible for determining the appropriateness of using or redistributing the Work and assume any risks associated with Your exercise of permissions under this License.
    8. Limitation of Liability. In no event and under no legal theory, whether in tort (including negligence), contract, or otherwise, unless required by applicable law (such as deliberate and grossly negligent acts) or agreed to in writing, shall any Contributor be liable to You for damages, including any direct, indirect, special, incidental, or consequential damages of any character arising as a result of this License or out of the use or inability to use the Work (including but not limited to damages for loss of goodwill, work stoppage, computer failure or malfunction, or any and all other commercial damages or losses), even if such Contributor has been advised of the possibility of such damages.
    9. Accepting Warranty or Additional Liability. While redistributing the Work or Derivative Works thereof, You may choose to offer, and charge a fee for, acceptance of support, warranty, indemnity, or other liability obligations and/or rights consistent with this License. However, in accepting such obligations, You may act only on Your own behalf and on Your sole responsibility, not on behalf of any other Contributor, and only if You agree to indemnify, defend, and hold each Contributor harmless for any liability incurred by, or claims asserted against, such Contributor by reason of your accepting any such warranty or additional liability.

END OF TERMS AND CONDITIONS

APPENDIX: How to apply the Apache License to your work.

To apply the Apache License to your work, attach the following boilerplate notice, with the fields enclosed by brackets "[]" replaced with your own identifying information. (Don't include the brackets!) The text should be enclosed in the appropriate comment syntax for the file format. We also recommend that a file or class name and description of purpose be included on the same "printed page" as the copyright notice for easier identification within third-party archives.

Copyright [yyyy] [name of copyright owner]

Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at

http://www.apache.org/licenses/LICENSE-2.0

Unless required by applicable law or agreed to in writing, software
distributed under the License is distributed on an "AS IS" BASIS,
WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
See the License for the specific language governing permissions and
limitations under the License.
""",  # noqa: E501
    ),
    "qtbase/src/3rdparty/VulkanMemoryAllocator/LICENSE.txt": UpstreamFile(
        url=(
            "https://github.com/qt/qtbase/blob/v6.12.1/src/3rdparty/VulkanMemoryAllocator/LICENSE.txt"
        ),
        blob="67b0d01dcc324988001b825f3e89b0d01e8cb6f1",
        text="""\
Copyright (c) 2017-2019 Advanced Micro Devices, Inc. All rights reserved.

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in
all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT.  IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN
THE SOFTWARE.
""",
    ),
    "qtbase/src/gui/painting/LICENSE.XCONSORTIUM.txt": UpstreamFile(
        url=("https://github.com/qt/qtbase/blob/v6.12.1/src/gui/painting/LICENSE.XCONSORTIUM.txt"),
        blob="5d98625787e83d0a65b0b2230c7d7e6f682001f7",
        text="""\
Copyright (c) 1987, 1988  X Consortium

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in
all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT.  IN NO EVENT SHALL THE
X CONSORTIUM BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN
AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN
CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.

Except as contained in this notice, the name of the X Consortium shall not be
used in advertising or otherwise to promote the sale, use or other dealings
in this Software without prior written authorization from the X Consortium.


Copyright 1987, 1988 by Digital Equipment Corporation, Maynard, Massachusetts.

                        All Rights Reserved

Permission to use, copy, modify, and distribute this software and its
documentation for any purpose and without fee is hereby granted,
provided that the above copyright notice appear in all copies and that
both that copyright notice and this permission notice appear in
supporting documentation, and that the name of Digital not be
used in advertising or publicity pertaining to distribution of the
software without specific, written prior permission.

DIGITAL DISCLAIMS ALL WARRANTIES WITH REGARD TO THIS SOFTWARE, INCLUDING
ALL IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS, IN NO EVENT SHALL
DIGITAL BE LIABLE FOR ANY SPECIAL, INDIRECT OR CONSEQUENTIAL DAMAGES OR
ANY DAMAGES WHATSOEVER RESULTING FROM LOSS OF USE, DATA OR PROFITS,
WHETHER IN AN ACTION OF CONTRACT, NEGLIGENCE OR OTHER TORTIOUS ACTION,
ARISING OUT OF OR IN CONNECTION WITH THE USE OR PERFORMANCE OF THIS
SOFTWARE.
""",
    ),
    "qtbase/src/gui/util/LICENSE.XSVG.txt": UpstreamFile(
        url=("https://github.com/qt/qtbase/blob/v6.12.1/src/gui/util/LICENSE.XSVG.txt"),
        blob="9ad49316a65be2048c83c45f1f2b50420d198cbf",
        text="""\
Copyright  2002 USC/Information Sciences Institute

Permission to use, copy, modify, distribute, and sell this software
and its documentation for any purpose is hereby granted without
fee, provided that the above copyright notice appear in all copies
and that both that copyright notice and this permission notice
appear in supporting documentation, and that the name of
Information Sciences Institute not be used in advertising or
publicity pertaining to distribution of the software without
specific, written prior permission.  Information Sciences Institute
makes no representations about the suitability of this software for
any purpose.  It is provided "as is" without express or implied
warranty.

INFORMATION SCIENCES INSTITUTE DISCLAIMS ALL WARRANTIES WITH REGARD
TO THIS SOFTWARE, INCLUDING ALL IMPLIED WARRANTIES OF
MERCHANTABILITY AND FITNESS, IN NO EVENT SHALL INFORMATION SCIENCES
INSTITUTE BE LIABLE FOR ANY SPECIAL, INDIRECT OR CONSEQUENTIAL
DAMAGES OR ANY DAMAGES WHATSOEVER RESULTING FROM LOSS OF USE, DATA
OR PROFITS, WHETHER IN AN ACTION OF CONTRACT, NEGLIGENCE OR OTHER
TORTIOUS ACTION, ARISING OUT OF OR IN CONNECTION WITH THE USE OR
PERFORMANCE OF THIS SOFTWARE.
""",
    ),
    "qtbase/LICENSES/LicenseRef-Lcs-Telegraphics.txt": UpstreamFile(
        url=("https://github.com/qt/qtbase/blob/v6.12.1/LICENSES/LicenseRef-Lcs-Telegraphics.txt"),
        blob="6c03ad2aff71b8e39a282376bbd20179f5befbc5",
        text="""\
The text and information contained in this file may be freely used,
copied, or distributed without compensation or licensing restrictions.
""",
    ),
    "qtsvg/LICENSES/HPND-sell-variant.txt": UpstreamFile(
        url=("https://github.com/qt/qtsvg/blob/v6.12.1/LICENSES/HPND-sell-variant.txt"),
        blob="9ad49316a65be2048c83c45f1f2b50420d198cbf",
        text="""\
Copyright  2002 USC/Information Sciences Institute

Permission to use, copy, modify, distribute, and sell this software
and its documentation for any purpose is hereby granted without
fee, provided that the above copyright notice appear in all copies
and that both that copyright notice and this permission notice
appear in supporting documentation, and that the name of
Information Sciences Institute not be used in advertising or
publicity pertaining to distribution of the software without
specific, written prior permission.  Information Sciences Institute
makes no representations about the suitability of this software for
any purpose.  It is provided "as is" without express or implied
warranty.

INFORMATION SCIENCES INSTITUTE DISCLAIMS ALL WARRANTIES WITH REGARD
TO THIS SOFTWARE, INCLUDING ALL IMPLIED WARRANTIES OF
MERCHANTABILITY AND FITNESS, IN NO EVENT SHALL INFORMATION SCIENCES
INSTITUTE BE LIABLE FOR ANY SPECIAL, INDIRECT OR CONSEQUENTIAL
DAMAGES OR ANY DAMAGES WHATSOEVER RESULTING FROM LOSS OF USE, DATA
OR PROFITS, WHETHER IN AN ACTION OF CONTRACT, NEGLIGENCE OR OTHER
TORTIOUS ACTION, ARISING OUT OF OR IN CONNECTION WITH THE USE OR
PERFORMANCE OF THIS SOFTWARE.
""",
    ),
    "qtdoc/llvmpipe": UpstreamFile(
        url="https://github.com/qt/qtdoc/blob/v6.12.1/doc/src/legal/licenses.qdoc",
        blob="8f9205bc28895974961ff6a70fbe949f3d01c400",
        extract=(
            "the \\badcode blocks of page qt-attribution-llvmpipe.html, lines 215-307, with the "
            "4-space qdoc indentation removed"
        ),
        text="""\
Copyright (C) 1999-2007  Brian Paul.

Copyright (C) 1999-2007  Brian Paul   All Rights Reserved.

Permission is hereby granted, free of charge, to any person obtaining a
copy of this software and associated documentation files (the "Software"),
to deal in the Software without restriction, including without limitation
the rights to use, copy, modify, merge, publish, distribute, sublicense,
and/or sell copies of the Software, and to permit persons to whom the
Software is furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included
in all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS
OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT.  IN NO EVENT SHALL
BRIAN PAUL BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN
AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN
CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.

Copyright (c) 2013-2016 The Khronos Group Inc.

Permission is hereby granted, free of charge, to any person obtaining a
copy of this software and/or associated documentation files (the
"Materials"), to deal in the Materials without restriction, including
without limitation the rights to use, copy, modify, merge, publish,
distribute, sublicense, and/or sell copies of the Materials, and to
permit persons to whom the Materials are furnished to do so, subject to
the following conditions:

The above copyright notice and this permission notice shall be included
in all copies or substantial portions of the Materials.

THE MATERIALS ARE PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND,
EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF
MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT.
IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY
CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT,
TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE
MATERIALS OR THE USE OR OTHER DEALINGS IN THE MATERIALS.

C11 <threads.h> emulation library

(C) Copyright yohhoy 2012.
Distributed under the Boost Software License, Version 1.0.

Permission is hereby granted, free of charge, to any person or organization
obtaining a copy of the software and accompanying documentation covered by
this license (the "Software") to use, reproduce, display, distribute,
execute, and transmit the Software, and to prepare [[derivative work]]s of the
Software, and to permit third-parties to whom the Software is furnished to
do so, all subject to the following:

The copyright notices in the Software and this entire statement, including
the above license grant, this restriction and the following disclaimer,
must be included in all copies of the Software, in whole or in part, and
all derivative works of the Software, unless such copies or derivative
works are solely in the form of machine-executable object code generated by
a source language processor.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE, TITLE AND NON-INFRINGEMENT. IN NO EVENT
SHALL THE COPYRIGHT HOLDERS OR ANYONE DISTRIBUTING THE SOFTWARE BE LIABLE
FOR ANY DAMAGES OR OTHER LIABILITY, WHETHER IN CONTRACT, TORT OR OTHERWISE,
ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER
DEALINGS IN THE SOFTWARE.
""",
    ),
    "mesa/docs/license.html": UpstreamFile(
        url=("https://gitlab.freedesktop.org/mesa/mesa/-/blob/mesa-11.2.2/docs/license.html"),
        blob="d56823f6dd16e75cfa06d2901ca3a2becd968144",
        text="""\
<!DOCTYPE HTML PUBLIC "-//W3C//DTD HTML 4.01 Transitional//EN" "http://www.w3.org/TR/html4/loose.dtd">
<html lang="en">
<head>
  <meta http-equiv="content-type" content="text/html; charset=utf-8">
  <title>License / Copyright Information</title>
  <link rel="stylesheet" type="text/css" href="mesa.css">
</head>
<body>

<div class="header">
  <h1>The Mesa 3D Graphics Library</h1>
</div>

<iframe src="contents.html"></iframe>
<div class="content">

<h1>Disclaimer</h1>

<p>
Mesa is a 3-D graphics library with an API which is very similar to
that of <a href="http://www.opengl.org/">OpenGL</a>.*
To the extent that Mesa utilizes the OpenGL command syntax or state
machine, it is being used with authorization from <a
href="http://www.sgi.com/">Silicon Graphics,
Inc.</a>(SGI). However, the author does not possess an OpenGL license
from SGI, and makes no claim that Mesa is in any way a compatible
replacement for OpenGL or associated with SGI. Those who want a
licensed implementation of OpenGL should contact a licensed
vendor.
</p>

<p>
Please do not refer to the library as <em>MesaGL</em> (for legal
reasons). It's just <em>Mesa</em> or <em>The Mesa 3-D graphics
library</em>. <br>
</p>

<p>
* OpenGL is a trademark of <a href="http://www.sgi.com/"
>Silicon Graphics Incorporated</a>.
</p>



<h1>License / Copyright Information</h1>

<p>
The Mesa distribution consists of several components.  Different copyrights
and licenses apply to different components.  For example, some demo programs
are copyrighted by SGI, some of the Mesa device drivers are copyrighted by
their authors.  See below for a list of Mesa's main components and the license
for each.
</p>
<p>
The core Mesa library is licensed according to the terms of the MIT license.
This allows integration with the XFree86, Xorg and DRI projects.
</p>
<p>
The default Mesa license is as follows:
</p>

<pre>
Copyright (C) 1999-2007  Brian Paul   All Rights Reserved.

Permission is hereby granted, free of charge, to any person obtaining a
copy of this software and associated documentation files (the "Software"),
to deal in the Software without restriction, including without limitation
the rights to use, copy, modify, merge, publish, distribute, sublicense,
and/or sell copies of the Software, and to permit persons to whom the
Software is furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included
in all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS
OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT.  IN NO EVENT SHALL
THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
</pre>


<h1>Attention, Contributors</h1>

<p>
When contributing to the Mesa project you must agree to the licensing terms
of the component to which you're contributing.
The following section lists the primary components of the Mesa distribution
and their respective licenses.
</p>


<h1>Mesa Component Licenses</h1>

<pre>
Component         Location               License
------------------------------------------------------------------
Main Mesa code    src/mesa/              Mesa (MIT)

Device drivers    src/mesa/drivers/*     MIT, generally

Ext headers       include/GL/glext.h     Khronos
                  include/GL/glxext.h

C11 thread        include/c11/threads*.h Boost (permissive)
emulation
</pre>

<p>
In general, consult the source files for license terms.
</p>

</div>
</body>
</html>
""",
    ),
    "llvm/llvm/LICENSE.TXT": UpstreamFile(
        url=("https://github.com/llvm/llvm-project/blob/llvmorg-3.6.2/llvm/LICENSE.TXT"),
        blob="922092b05217e160241de38926df358159417fa1",
        text="""\
==============================================================================
LLVM Release License
==============================================================================
University of Illinois/NCSA
Open Source License

Copyright (c) 2003-2014 University of Illinois at Urbana-Champaign.
All rights reserved.

Developed by:

    LLVM Team

    University of Illinois at Urbana-Champaign

    http://llvm.org

Permission is hereby granted, free of charge, to any person obtaining a copy of
this software and associated documentation files (the "Software"), to deal with
the Software without restriction, including without limitation the rights to
use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies
of the Software, and to permit persons to whom the Software is furnished to do
so, subject to the following conditions:

    * Redistributions of source code must retain the above copyright notice,
      this list of conditions and the following disclaimers.

    * Redistributions in binary form must reproduce the above copyright notice,
      this list of conditions and the following disclaimers in the
      documentation and/or other materials provided with the distribution.

    * Neither the names of the LLVM Team, University of Illinois at
      Urbana-Champaign, nor the names of its contributors may be used to
      endorse or promote products derived from this Software without specific
      prior written permission.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS
FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT.  IN NO EVENT SHALL THE
CONTRIBUTORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS WITH THE
SOFTWARE.

==============================================================================
Copyrights and Licenses for Third Party Software Distributed with LLVM:
==============================================================================
The LLVM software contains code written by third parties.  Such software will
have its own individual LICENSE.TXT file in the directory in which it appears.
This file will describe the copyrights, license, and restrictions which apply
to that code.

The disclaimer of warranty in the University of Illinois Open Source License
applies to all code in the LLVM Distribution, and nothing in any of the
other licenses gives permission to use the names of the LLVM Team or the
University of Illinois to endorse or promote products derived from this
Software.

The following pieces of software have additional or alternate copyrights,
licenses, and/or restrictions:

Program             Directory
-------             ---------
Autoconf            llvm/autoconf
                    llvm/projects/ModuleMaker/autoconf
Google Test         llvm/utils/unittest/googletest
OpenBSD regex       llvm/lib/Support/{reg*, COPYRIGHT.regex}
pyyaml tests        llvm/test/YAMLParser/{*.data, LICENSE.TXT}
ARM contributions   llvm/lib/Target/ARM/LICENSE.TXT
md5 contributions   llvm/lib/Support/MD5.cpp llvm/include/llvm/Support/MD5.h
""",
    ),
    "llvm/llvm/lib/Support/COPYRIGHT.regex": UpstreamFile(
        url=(
            "https://github.com/llvm/llvm-project/blob/llvmorg-3.6.2/llvm/lib/Support/COPYRIGHT.regex"
        ),
        blob="a6392fd37c3dff2412c308a51d3f171785c12939",
        text="""\
$OpenBSD: COPYRIGHT,v 1.3 2003/06/02 20:18:36 millert Exp $

Copyright 1992, 1993, 1994 Henry Spencer.  All rights reserved.
This software is not subject to any license of the American Telephone
and Telegraph Company or of the Regents of the University of California.

Permission is granted to anyone to use this software for any purpose on
any computer system, and to alter it and redistribute it, subject
to the following restrictions:

1. The author is not responsible for the consequences of use of this
   software, no matter how awful, even if they arise from flaws in it.

2. The origin of this software must not be misrepresented, either by
   explicit claim or by omission.  Since few users ever read sources,
   credits must appear in the documentation.

3. Altered versions must be plainly marked as such, and must not be
   misrepresented as being the original software.  Since few users
   ever read sources, credits must appear in the documentation.

4. This notice may not be removed or altered.

=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=
/*-
 * Copyright (c) 1994
 *	The Regents of the University of California.  All rights reserved.
 *
 * Redistribution and use in source and binary forms, with or without
 * modification, are permitted provided that the following conditions
 * are met:
 * 1. Redistributions of source code must retain the above copyright
 *    notice, this list of conditions and the following disclaimer.
 * 2. Redistributions in binary form must reproduce the above copyright
 *    notice, this list of conditions and the following disclaimer in the
 *    documentation and/or other materials provided with the distribution.
 * 3. Neither the name of the University nor the names of its contributors
 *    may be used to endorse or promote products derived from this software
 *    without specific prior written permission.
 *
 * THIS SOFTWARE IS PROVIDED BY THE REGENTS AND CONTRIBUTORS ``AS IS'' AND
 * ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE
 * IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE
 * ARE DISCLAIMED.  IN NO EVENT SHALL THE REGENTS OR CONTRIBUTORS BE LIABLE
 * FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL
 * DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS
 * OR SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION)
 * HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT
 * LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY
 * OUT OF THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF
 * SUCH DAMAGE.
 *
 *	@(#)COPYRIGHT	8.1 (Berkeley) 3/16/94
 */
""",
    ),
    "llvm/llvm/lib/Target/ARM/LICENSE.TXT": UpstreamFile(
        url=(
            "https://github.com/llvm/llvm-project/blob/llvmorg-3.6.2/llvm/lib/Target/ARM/LICENSE.TXT"
        ),
        blob="68afea12ed44a79db2b4126fef910771d5b68673",
        text="""\
ARM Limited

Software Grant License Agreement ("Agreement")

Except for the license granted herein to you, ARM Limited ("ARM") reserves all
right, title, and interest in and to the Software (defined below).

Definition

"Software" means the code and documentation as well as any original work of
authorship, including any modifications or additions to an existing work, that
is intentionally submitted by ARM to llvm.org (http://llvm.org) ("LLVM") for
inclusion in, or documentation of, any of the products owned or managed by LLVM
(the "Work"). For the purposes of this definition, "submitted" means any form of
electronic, verbal, or written communication sent to LLVM or its
representatives, including but not limited to communication on electronic
mailing lists, source code control systems, and issue tracking systems that are
managed by, or on behalf of, LLVM for the purpose of discussing and improving
the Work, but excluding communication that is conspicuously marked otherwise.

1. Grant of Copyright License. Subject to the terms and conditions of this
   Agreement, ARM hereby grants to you and to recipients of the Software
   distributed by LLVM a perpetual, worldwide, non-exclusive, no-charge,
   royalty-free, irrevocable copyright license to reproduce, prepare derivative
   works of, publicly display, publicly perform, sublicense, and distribute the
   Software and such derivative works.

2. Grant of Patent License. Subject to the terms and conditions of this
   Agreement, ARM hereby grants you and to recipients of the Software
   distributed by LLVM a perpetual, worldwide, non-exclusive, no-charge,
   royalty-free, irrevocable (except as stated in this section) patent license
   to make, have made, use, offer to sell, sell, import, and otherwise transfer
   the Work, where such license applies only to those patent claims licensable
   by ARM that are necessarily infringed by ARM's Software alone or by
   combination of the Software with the Work to which such Software was
   submitted. If any entity institutes patent litigation against ARM or any
   other entity (including a cross-claim or counterclaim in a lawsuit) alleging
   that ARM's Software, or the Work to which ARM has contributed constitutes
   direct or contributory patent infringement, then any patent licenses granted
   to that entity under this Agreement for the Software or Work shall terminate
   as of the date such litigation is filed.

Unless required by applicable law or agreed to in writing, the software is
provided on an "AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND,
either express or implied, including, without limitation, any warranties or
conditions of TITLE, NON-INFRINGEMENT, MERCHANTABILITY, or FITNESS FOR A
PARTICULAR PURPOSE.
""",
    ),
    "llvm/md5": UpstreamFile(
        url=("https://github.com/llvm/llvm-project/blob/llvmorg-3.6.2/llvm/lib/Support/MD5.cpp"),
        blob="ceab580984d436fb52a760609aea3f5568d0f64d",
        extract="the license comment at the top of the file, lines 1-38",
        text="""\
/*
 * This code is derived from (original license follows):
 *
 * This is an OpenSSL-compatible implementation of the RSA Data Security, Inc.
 * MD5 Message-Digest Algorithm (RFC 1321).
 *
 * Homepage:
 * http://openwall.info/wiki/people/solar/software/public-domain-source-code/md5
 *
 * Author:
 * Alexander Peslyak, better known as Solar Designer <solar at openwall.com>
 *
 * This software was written by Alexander Peslyak in 2001.  No copyright is
 * claimed, and the software is hereby placed in the public domain.
 * In case this attempt to disclaim copyright and place the software in the
 * public domain is deemed null and void, then the software is
 * Copyright (c) 2001 Alexander Peslyak and it is hereby released to the
 * general public under the following terms:
 *
 * Redistribution and use in source and binary forms, with or without
 * modification, are permitted.
 *
 * There's ABSOLUTELY NO WARRANTY, express or implied.
 *
 * (This is a heavily cut-down "BSD license".)
 *
 * This differs from Colin Plumb's older public domain implementation in that
 * no exactly 32-bit integer data type is required (any 32-bit or wider
 * unsigned integer data type will do), there's no compile-time endianness
 * configuration, and the function prototypes match OpenSSL's.  No code from
 * Colin Plumb's implementation has been reused; this comment merely compares
 * the properties of the two independent implementations.
 *
 * The primary goals of this implementation are portability and ease of use.
 * It is meant to be fast, but not as fast as possible.  Some known
 * optimizations are not included to reduce source code size and avoid
 * compile-time configuration.
 */
""",
    ),
}
