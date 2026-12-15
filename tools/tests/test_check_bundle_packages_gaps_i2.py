"""Tests for ``tools/check_bundle_packages.py`` (I2): the checks of ``_internal`` and of the PYZ
archives, the command line, and the real PYZ reader.

Most tests replace :func:`pyz_modules` so that they need no PyInstaller; only the last one
reads a real CArchive and is skipped without PyInstaller (installer group), unless
``MRF_REQUIRE_PYINSTALLER=1`` is set (as in ``test_check_bundle_packages.py``): then a failed
import is an error, so the step of ``build-windows.yml`` that runs it cannot pass by skipping it."""

from __future__ import annotations

import importlib
import importlib.util
import os
import sys
from pathlib import Path
from types import ModuleType

import pytest

TOOL = Path(__file__).resolve().parents[1] / "check_bundle_packages.py"
WRITERS = "PyInstaller.archive.writers"
REQUIRE_PYINSTALLER = "MRF_REQUIRE_PYINSTALLER"


def _load_tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("check_bundle_packages_i2", TOOL)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


tool = _load_tool()


def _bundle(tmp_path: Path, entries: list[str]) -> Path:
    bundle = tmp_path / "mrfoundry"
    internal = bundle / "_internal"
    internal.mkdir(parents=True)
    for name in entries:
        (internal / name).mkdir()
    # Placeholder executables: the tests that call check_bundle replace pyz_modules, which
    # is the only thing that reads them.
    for exe in tool.EXECUTABLES:
        (bundle / exe).write_bytes(b"")
    return bundle


def _clean_pyz(monkeypatch: pytest.MonkeyPatch, modules: list[str]) -> None:
    monkeypatch.setattr(tool, "pyz_modules", lambda exe: {"PYZ.pyz": list(modules)})


def test_a_bundle_without_internal_folder_is_one_problem(tmp_path: Path) -> None:
    bundle = tmp_path / "mrfoundry"
    bundle.mkdir()
    assert tool.check_bundle(bundle) == [f"{bundle / '_internal'} does not exist"]


def test_forbidden_entries_in_internal_are_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    bundle = _bundle(
        tmp_path,
        ["PySide6", "numpy-2.0.dist-info", "jsonschema-4.0.dist-info", "rpds_py-0.30.dist-info"],
    )
    (bundle / "_internal" / "setuptools").mkdir()
    _clean_pyz(monkeypatch, ["mrfoundry"])
    problems = tool.check_bundle(bundle)
    assert problems == [
        "dev or build-only packages in _internal: "
        "jsonschema-4.0.dist-info, rpds_py-0.30.dist-info, setuptools"
    ]
    assert (
        "_internal: 5 entries checked, forbidden: "
        "jsonschema-4.0.dist-info, rpds_py-0.30.dist-info, setuptools"
    ) in capsys.readouterr().out


def test_an_executable_without_a_pyz_archive_is_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bundle = _bundle(tmp_path, [])
    monkeypatch.setattr(tool, "pyz_modules", lambda exe: {})
    assert tool.check_bundle(bundle) == [
        "mrfoundry.exe: no PYZ archive found",
        "mrf.exe: no PYZ archive found",
    ]


def test_an_empty_pyz_archive_is_reported_once_per_executable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bundle = _bundle(tmp_path, [])
    monkeypatch.setattr(tool, "pyz_modules", lambda exe: {"PYZ.pyz": []})
    assert tool.check_bundle(bundle) == [
        "mrfoundry.exe PYZ.pyz: the PYZ archive is empty",
        "mrf.exe PYZ.pyz: the PYZ archive is empty",
    ]


def test_clean_bundle_main_prints_ok(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    bundle = _bundle(tmp_path, ["PySide6"])
    _clean_pyz(monkeypatch, ["mrfoundry", "mrfoundry.app", "numpy"])
    assert tool.main([str(bundle)]) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    assert captured.out.splitlines()[-1] == (
        f"OK: none of {', '.join(tool.FORBIDDEN)} is in {bundle}"
    )


def test_forbidden_pyz_modules_are_listed_per_executable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    bundle = _bundle(tmp_path, ["PySide6"])
    _clean_pyz(monkeypatch, ["mrfoundry", "pytest", "pytest.mark", "_pytest.config"])
    assert tool.main([str(bundle)]) == 1
    errors = capsys.readouterr().err.splitlines()
    assert errors == [
        "error: mrfoundry.exe PYZ.pyz: dev or build-only modules in the PYZ "
        "(_pytest: 1 module, pytest: 2 modules)",
        "error: mrf.exe PYZ.pyz: dev or build-only modules in the PYZ "
        "(_pytest: 1 module, pytest: 2 modules)",
    ]


def test_main_on_a_missing_bundle_returns_one(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    missing = tmp_path / "nowhere"
    assert tool.main([str(missing)]) == 1
    assert capsys.readouterr().err.splitlines()[0] == (
        f"error: {missing / '_internal'} does not exist"
    )


def _pyinstaller_writers() -> ModuleType:
    """Return PyInstaller's archive writers; skip without them unless they are required."""
    if os.environ.get(REQUIRE_PYINSTALLER) == "1":
        return importlib.import_module(WRITERS)
    writers: ModuleType = pytest.importorskip(WRITERS)
    return writers


def test_a_missing_pyinstaller_fails_when_required(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(REQUIRE_PYINSTALLER, "1")
    monkeypatch.setitem(sys.modules, WRITERS, None)  # makes the import fail
    try:
        with pytest.raises(ImportError):
            _pyinstaller_writers()
    except pytest.skip.Exception:
        pytest.fail(f"{REQUIRE_PYINSTALLER}=1 must turn the skip into an import error")


def test_pyz_modules_reads_a_real_archive(tmp_path: Path) -> None:
    writers = _pyinstaller_writers()
    pyz = tmp_path / "PYZ.pyz"
    writers.ZlibArchiveWriter(
        str(pyz), [("mrfoundry", None, "PYMODULE"), ("numpy", None, "PYMODULE")]
    )
    exe = tmp_path / "app.exe"
    writers.CArchiveWriter(str(exe), [("PYZ.pyz", str(pyz), False, "z")], "python313.dll")
    archives = tool.pyz_modules(exe)
    assert list(archives) == ["PYZ.pyz"]
    assert sorted(archives["PYZ.pyz"]) == ["mrfoundry", "numpy"]
