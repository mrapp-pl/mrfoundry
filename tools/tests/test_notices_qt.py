"""Tests for ``tools/notices_qt.py`` and its use in ``tools/third_party_licenses.py``."""

import ast
import dataclasses
import hashlib
import importlib.util
import math
import re
import sys
from importlib.metadata import PackageNotFoundError, distribution
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

TOOL = Path(__file__).resolve().parents[1] / "third_party_licenses.py"
_FORBIDDEN_IN_DIRECTORY = re.compile(r'[\\/:*?"<>|]')


def _load_tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("third_party_licenses", TOOL)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses looks the module up
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def tool() -> ModuleType:
    return _load_tool()


@pytest.fixture(scope="module")
def qt(tool: ModuleType) -> ModuleType:
    module: ModuleType = tool._sibling_module("notices_qt")
    return module


def _notices(tool: ModuleType, qt: ModuleType, installed: str | None = None) -> list[Any]:
    found: list[Any] = qt.qt_notices(
        tool.PackageNotice, tool.LicenseFile, installed or qt.PYSIDE6_VERSION
    )
    return found


def _blob_sha1(data: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def test_verbatim_texts_have_the_upstream_git_blob(qt: ModuleType) -> None:
    for key, upstream in qt.TEXTS.items():
        assert upstream.text.strip(), key
        assert upstream.url.startswith("https://"), key
        if upstream.extract:
            # An extract cannot match the blob of the whole file it comes from.
            assert _blob_sha1(upstream.content) != upstream.blob, key
        else:
            assert _blob_sha1(upstream.content) == upstream.blob, key
    assert qt.git_blob_sha(b"") == "e69de29bb2d1d6434b8b29ae775ad8c2e48c5391"


def test_every_text_is_used_and_every_reference_exists(qt: ModuleType) -> None:
    used = [key for _, key in qt.QT_LICENSE_TEXTS]
    for tp in (*qt.THIRD_PARTY, *qt.OPENGL32SW_COMPONENTS):
        assert tp.files, tp.key
        used += [key for _, key in tp.files]
    assert set(used) == set(qt.TEXTS)
    keys = [tp.key for tp in qt.THIRD_PARTY]
    assert len(keys) == len(set(keys))
    referenced = [key for unit in qt.UNITS for key in unit.third_party]
    assert set(referenced) <= set(keys)


def test_lgpl_and_gpl_texts_are_the_qt_licenses_folder_files(qt: ModuleType) -> None:
    files = dict(qt.QT_LICENSE_TEXTS)
    lgpl = qt.TEXTS[files["LGPL-3.0-only.txt"]]
    gpl = qt.TEXTS[files["GPL-3.0-only.txt"]]
    assert lgpl.url == "https://github.com/qt/qtbase/blob/v6.12.1/LICENSES/LGPL-3.0-only.txt"
    assert "GNU LESSER GENERAL PUBLIC LICENSE" in lgpl.text
    assert "Version 3, 29 June 2007" in lgpl.text
    assert "GNU GENERAL PUBLIC LICENSE" in gpl.text
    assert "Version 3, 29 June 2007" in gpl.text


def test_units_list_each_bundle_file_once(qt: ModuleType) -> None:
    files = [f for unit in qt.UNITS for f in unit.files]
    assert len(files) == len(set(files))
    assert qt.OPENGL32SW not in files
    for f in files:
        assert f.startswith(("PySide6/", "shiboken6/")), f
        assert f.endswith((".dll", ".pyd", ".qm")), f
    names = [unit.name for unit in qt.UNITS]
    assert len(names) == len(set(names))
    for unit in qt.UNITS:
        assert unit.spdx_source.startswith("https://"), unit.name
        assert unit.spdx.startswith("LicenseRef-Qt-Commercial OR "), unit.name


def test_every_unit_is_lgpl_3_or_gpl(qt: ModuleType) -> None:
    # Qt Data Visualization (LicenseRef-Qt-Commercial OR GPL-3.0-only) left the bundle in #205.
    assert not [u.name for u in qt.UNITS if "LGPL-3.0-only" not in u.spdx]
    assert not [f for u in qt.UNITS for f in u.files if "DataVisualization" in f]


def test_notices_render_with_texts_and_safe_directories(tool: ModuleType, qt: ModuleType) -> None:
    found = _notices(tool, qt)
    directories = [n.directory for n in found]
    assert len(directories) == len({d.lower() for d in directories})
    assert not [d for d in directories if _FORBIDDEN_IN_DIRECTORY.search(d)]
    for notice in found:
        assert notice.license_note, notice.name
        for lf in notice.license_files:
            assert not _FORBIDDEN_IN_DIRECTORY.search(lf.relative_path), lf.relative_path
    text = tool.render_notices(found)
    assert f"License files: {tool.NO_LICENSE_FILE_NOTE}" not in text
    assert "GNU LESSER GENERAL PUBLIC LICENSE" in text
    assert "Brian Paul" in text  # Mesa
    assert "University of Illinois/NCSA" in text  # LLVM
    names = [n.name for n in found]
    assert names[0] == "Qt 6 and Qt for Python - LGPL-3.0 and GPL-3.0 texts"
    assert [n for n in names if n.startswith("Qt 6 - ")] == [
        f"Qt 6 - {unit.name}" for unit in qt.UNITS
    ]
    assert "Mesa llvmpipe (opengl32sw.dll)" in names
    assert "LLVM (in opengl32sw.dll)" in names
    assert "TODO(source)" not in found[0].license_note


def test_third_party_entries_follow_the_units(
    tool: ModuleType, qt: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    names = [n.name for n in _notices(tool, qt)]
    assert "HarfBuzz-NG (in Qt)" in names
    assert "Wintab API (in Qt)" in names
    gui = next(u for u in qt.UNITS if u.name == "Qt GUI")
    monkeypatch.setattr(qt, "UNITS", tuple(u for u in qt.UNITS if u is not gui))
    fewer = [n.name for n in _notices(tool, qt)]
    assert "HarfBuzz-NG (in Qt)" not in fewer
    assert "Qt 6 - Qt GUI" not in fewer
    assert "Wintab API (in Qt)" in fewer  # from the platform plugins
    assert len(names) - len(fewer) == 1 + len(gui.third_party)


def test_notices_flag_an_installed_pyside6_of_another_version(
    tool: ModuleType, qt: ModuleType
) -> None:
    for notice in _notices(tool, qt, "9.9.9"):
        assert notice.license_note.startswith("TODO(source): the installed PySide6 is 9.9.9")


def test_versions_are_safe_in_a_directory_name(qt: ModuleType) -> None:
    for tp in (*qt.THIRD_PARTY, *qt.OPENGL32SW_COMPONENTS):
        assert tp.version, tp.key
        assert not _FORBIDDEN_IN_DIRECTORY.search(tp.version), tp.key
        assert dataclasses.is_dataclass(tp)


def _pyside6_dir() -> Path | None:
    try:
        folder = Path(str(distribution("PySide6_Essentials").locate_file("PySide6")))
    except PackageNotFoundError:
        return None
    return folder if (folder / "opengl32sw.dll").is_file() else None


@pytest.mark.skipif(_pyside6_dir() is None, reason="the installed PySide6 is not the Windows wheel")
def test_opengl32sw_is_the_inventoried_file_and_states_its_versions(qt: ModuleType) -> None:
    folder = _pyside6_dir()
    assert folder is not None
    data = (folder / "opengl32sw.dll").read_bytes()
    assert hashlib.sha256(data).hexdigest() == qt.OPENGL32SW_SHA256
    assert b"Mesa 11.2.2" in data
    assert b"llvm-mc (based on LLVM 3.6.2)" in data
    # The third-party parts of LLVM that the remark says are linked in: the OpenBSD regex code
    # (lib/Support/regerror.c) and the md5 code (the round constants of lib/Support/MD5.cpp, which
    # RFC 1321 section 3.4 defines as the integer part of 4294967296 * abs(sin(i)), i in radians).
    assert b"llvm_regexec() failed to match" in data
    for i in range(1, 65):
        assert int(2**32 * abs(math.sin(i))).to_bytes(4, "little") in data, i
    for unit in qt.UNITS:
        for name in unit.files:
            assert (folder.parent / name).is_file(), name


def test_opengl32sw_remarks_name_the_recipe_and_the_linked_llvm_parts(qt: ModuleType) -> None:
    mesa, llvm = qt.OPENGL32SW_COMPONENTS
    assert f"/qt5/blob/v{qt.QT_VERSION}/coin/provisioning/" in qt.MESA_PROVISIONING_URL
    assert qt.MESA_PROVISIONING_URL in mesa.remark
    assert f"mesa_{mesa.version.replace('.', '_')}-signed" in mesa.remark
    assert "TODO(source)" not in mesa.remark
    # Only the LLVM version has no recipe; which parts are linked in is stated.
    assert llvm.remark.count("TODO(source)") == 1
    assert "TODO(source): no build recipe confirms it" in llvm.remark
    assert "OpenBSD regex code is linked in" in llvm.remark
    assert "so is the md5 code" in llvm.remark


def test_runtime_notices_include_qt_only_on_windows(tool: ModuleType, tmp_path: Path) -> None:
    (tmp_path / "LICENSE.txt").write_text("psf text\n")
    on_windows, _ = tool.runtime_notices(str(tmp_path), windows=True)
    names = [n.name for n in on_windows]
    assert "Qt 6 - Qt Core" in names
    assert "Mesa llvmpipe (opengl32sw.dll)" in names
    directories = [n.directory.lower() for n in on_windows]
    assert len(directories) == len(set(directories))
    elsewhere, _ = tool.runtime_notices(str(tmp_path), windows=False)
    assert [n.name for n in elsewhere] == ["CPython"]
    qt_names = {n.name for n in _notices(tool, tool._sibling_module("notices_qt"))}
    qt_only = [n for n in on_windows if n.name in qt_names]
    assert len(qt_only) == len(qt_names)
    out = tmp_path / "licenses"
    tool.write_output(qt_only, out)
    assert tool.check_output(qt_only, out) == []


_REPO = Path(__file__).resolve().parents[2]
_SPEC = _REPO / "installer" / "mrfoundry.spec"
_LANGUAGES = _REPO / "packages/mrf-app/src/mrfoundry/app/languages.py"


def _spec_namespace() -> dict[str, Any]:
    """Run the QT_TRANSLATION_LANGUAGES assignment and the filter function of the spec."""
    tree = ast.parse(_SPEC.read_text(encoding="utf-8"))
    wanted: list[ast.stmt] = [
        node
        for node in tree.body
        if (isinstance(node, ast.FunctionDef) and node.name == "without_unused_qt_translations")
        or (
            isinstance(node, ast.Assign)
            and any(getattr(t, "id", "") == "QT_TRANSLATION_LANGUAGES" for t in node.targets)
        )
    ]
    assert len(wanted) == 2
    namespace: dict[str, Any] = {}
    exec(compile(ast.Module(wanted, []), str(_SPEC), "exec"), namespace)
    return namespace


def _supported_languages() -> tuple[str, ...]:
    for node in ast.parse(_LANGUAGES.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.AnnAssign) and getattr(node.target, "id", "") == (
            "SUPPORTED_LANGUAGES"
        ):
            assert node.value is not None
            value: tuple[str, ...] = ast.literal_eval(node.value)
            return value
    raise AssertionError("SUPPORTED_LANGUAGES not found")


def test_spec_keeps_the_qt_catalogs_of_the_app_languages_only() -> None:
    namespace = _spec_namespace()
    assert set(namespace["QT_TRANSLATION_LANGUAGES"]) == set(_supported_languages())
    keep = namespace["without_unused_qt_translations"]
    toc = [
        (f"PySide6/translations/{name}.qm", "src", "DATA")
        for name in ("qtbase_pl", "qtbase_en", "qt_pl", "qt_help_en", "qtbase_pt_BR", "qt_zh_CN")
    ] + [
        ("PySide6/Qt6Core.dll", "src", "BINARY"),
        ("mrfoundry/app/i18n/mrfoundry_app_pl.qm", "src", "DATA"),
        ("PySide6\\translations\\qt_help_de.qm", "src", "DATA"),
    ]
    kept = [entry[0] for entry in keep(toc)]
    assert kept == [
        "PySide6/translations/qtbase_pl.qm",
        "PySide6/translations/qtbase_en.qm",
        "PySide6/translations/qt_pl.qm",
        "PySide6/translations/qt_help_en.qm",
        "PySide6/Qt6Core.dll",
        "mrfoundry/app/i18n/mrfoundry_app_pl.qm",
    ]


def test_translations_unit_lists_the_files_the_spec_keeps(tool: ModuleType, qt: ModuleType) -> None:
    languages = _spec_namespace()["QT_TRANSLATION_LANGUAGES"]
    unit = next(u for u in qt.UNITS if u.name.startswith("Qt translations"))
    expected = {
        f"PySide6/translations/{catalog}_{lang}.qm"
        for catalog in ("qt", "qt_help", "qtbase")
        for lang in languages
    }
    assert set(unit.files) == expected
    assert "PySide6/translations/qtbase_pl.qm" in unit.files  # the smoke test loads this one
    assert "qttranslations/blob/v6.12.1/licenseRule.json" in unit.spdx_source
    assert unit.third_party == ()
    notice = next(n for n in _notices(tool, qt) if n.name == f"Qt 6 - {unit.name}")
    assert notice.license_expression == qt.UNITS[0].spdx
    for fact in (
        "e74661e0e8c9fea8fc4a8fa1ee6f08610b5506f1",
        "103d429b814908015e7e44f9c9d9636ff0f29eea",
    ):
        assert fact in notice.license_note
    assert "inventory of" not in notice.license_note  # these files are not in the inventory
