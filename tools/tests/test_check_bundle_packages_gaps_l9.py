"""Coverage gaps (round 3, L9) for ``tools/check_bundle_packages.py``: ``pyz_modules``.

``pyz_modules`` imports ``PyInstaller.archive.readers`` only when it runs. The tests put a small
fake reader module in ``sys.modules`` (CArchive table of contents with PYZ and non-PYZ entries),
so the PYZ selection and the embedded module lists are checked without PyInstaller installed.
"""

from __future__ import annotations

import importlib.util
import sys
import types
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

TOOL = Path(__file__).resolve().parents[1] / "check_bundle_packages.py"


def _load_tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("check_bundle_packages", TOOL)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault(spec.name, module)
    spec.loader.exec_module(module)
    return sys.modules[spec.name]


tool = _load_tool()


def _install_fake_reader(
    monkeypatch: pytest.MonkeyPatch, toc: dict[str, tuple[Any, ...]], embedded: dict[str, list[str]]
) -> list[str]:
    """Fake ``PyInstaller.archive.readers.CArchiveReader``; returns the paths it was opened with."""
    opened: list[str] = []

    class FakeEmbedded:
        def __init__(self, name: str) -> None:
            self.toc = dict.fromkeys(embedded[name])

    class FakeCArchiveReader:
        def __init__(self, path: str) -> None:
            opened.append(path)
            self.toc = toc

        def open_embedded_archive(self, name: str) -> FakeEmbedded:
            return FakeEmbedded(name)

    readers = types.ModuleType("PyInstaller.archive.readers")
    readers.CArchiveReader = FakeCArchiveReader  # type: ignore[attr-defined]
    archive = types.ModuleType("PyInstaller.archive")
    package = types.ModuleType("PyInstaller")
    monkeypatch.setitem(sys.modules, "PyInstaller", package)
    monkeypatch.setitem(sys.modules, "PyInstaller.archive", archive)
    monkeypatch.setitem(sys.modules, "PyInstaller.archive.readers", readers)
    return opened


def test_pyz_modules_keeps_only_pyz_entries_and_their_modules(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    toc = {
        "PYZ-00.pyz": ("PYZ-00.pyz", 0, 0, tool.PKG_ITEM_PYZ),
        "base_library.zip": ("base_library.zip", 0, 0, "s"),  # not a PYZ entry
        "mrfoundry.exe": ("mrfoundry.exe", 0, 0, "x"),
        "PYZ-01.pyz": ("PYZ-01.pyz", 0, 0, tool.PKG_ITEM_PYZ),
    }
    embedded = {
        "PYZ-00.pyz": ["mrfoundry.app.main", "numpy.core"],
        "PYZ-01.pyz": ["setuptools.command"],
    }
    opened = _install_fake_reader(monkeypatch, toc, embedded)
    exe = tmp_path / "mrfoundry.exe"

    archives = tool.pyz_modules(exe)

    assert opened == [str(exe)]
    assert archives == {
        "PYZ-00.pyz": ["mrfoundry.app.main", "numpy.core"],
        "PYZ-01.pyz": ["setuptools.command"],
    }


def test_pyz_modules_is_empty_without_pyz_entries(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    toc = {"mrf.exe": ("mrf.exe", 0, 0, "x")}
    _install_fake_reader(monkeypatch, toc, {})
    assert tool.pyz_modules(tmp_path / "mrf.exe") == {}


def test_check_bundle_reports_forbidden_modules_found_through_pyz_modules(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    bundle = tmp_path / "dist"
    internal = bundle / "_internal"
    internal.mkdir(parents=True)
    (internal / "numpy").mkdir()
    for exe_name in tool.EXECUTABLES:
        (bundle / exe_name).write_bytes(b"MZ")
    toc = {"PYZ-00.pyz": ("PYZ-00.pyz", 0, 0, tool.PKG_ITEM_PYZ)}
    embedded = {"PYZ-00.pyz": ["mrfoundry.app.main", "setuptools.command", "setuptools.x"]}
    _install_fake_reader(monkeypatch, toc, embedded)

    problems = tool.check_bundle(bundle)

    assert problems == [
        f"{exe} PYZ-00.pyz: dev or build-only modules in the PYZ (setuptools: 2 modules)"
        for exe in tool.EXECUTABLES
    ]


def test_check_bundle_flags_a_pyz_without_the_app_package(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    bundle = tmp_path / "dist"
    (bundle / "_internal").mkdir(parents=True)
    for exe_name in tool.EXECUTABLES:
        (bundle / exe_name).write_bytes(b"MZ")
    toc = {"PYZ-00.pyz": ("PYZ-00.pyz", 0, 0, tool.PKG_ITEM_PYZ)}
    _install_fake_reader(monkeypatch, toc, {"PYZ-00.pyz": ["numpy.core"]})

    problems = tool.check_bundle(bundle)

    assert problems == [
        f"{exe_name} PYZ-00.pyz: no {tool.EXPECTED_TOP_LEVEL} module in the PYZ"
        for exe_name in tool.EXECUTABLES
    ]
