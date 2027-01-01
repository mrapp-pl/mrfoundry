"""Tests for ``tools/check_bundle_notices.py`` on synthetic bundles and distributions.

The bundle tests that write real PyInstaller archives are skipped without PyInstaller, unless
``MRF_REQUIRE_PYINSTALLER=1`` is set (as in ``test_check_bundle_packages.py``). The tests of an
unreadable executable replace the PyInstaller reader, so they run without PyInstaller.
"""

import importlib
import importlib.util
import os
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

TOOL = Path(__file__).resolve().parents[1] / "check_bundle_notices.py"
WRITERS = "PyInstaller.archive.writers"
REQUIRE_PYINSTALLER = "MRF_REQUIRE_PYINSTALLER"

INSTALLED = {
    "numpy": [("numpy", "2.4.0")],
    "scipy": [("scipy", "1.16.0")],
    "PySide6": [("PySide6", "6.10.0"), ("PySide6_Essentials", "6.10.0")],
    "mrfoundry": [("mrf-app", "0.1.0")],
    "mrf_core": [("mrf-core", "0.1.0")],
    "typing_extensions": [("typing_extensions", "4.15.0")],
}
NOTICES = "\n".join(["numpy 2.4.0", "scipy 1.16.0", "PySide6 6.10.0", "PySide6-Essentials 6.10.0"])


@pytest.fixture(scope="module")
def tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("check_bundle_notices", TOOL)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_internal_top_levels(tool: ModuleType) -> None:
    imports, dists = tool.internal_top_levels(
        ["numpy", "scipy-1.16.0.dist-info", "edt.cp313-win_amd64.pyd", "python313.dll", "x.txt"]
    )
    assert imports == {"numpy", "edt"}
    assert dists == {"scipy"}


def test_all_covered(tool: ModuleType) -> None:
    result = tool.check_coverage(
        ["numpy", "scipy", "PySide6", "mrfoundry", "mrf_core", "os", "pyimod01_archive"],
        [],
        INSTALLED,
        NOTICES,
    )
    assert result.missing == []
    assert [n for n, _ in result.covered] == ["numpy", "PySide6", "PySide6_Essentials", "scipy"]
    assert result.own == ["mrf-core", "mrfoundry"]
    assert result.stdlib == ["os"]
    assert result.no_distribution == ["pyimod01_archive"]


def test_missing_notice_is_named(tool: ModuleType) -> None:
    result = tool.check_coverage(["numpy", "typing_extensions"], [], INSTALLED, NOTICES)
    assert result.missing == [("typing_extensions", "4.15.0")]


def test_wrong_version_counts_as_missing(tool: ModuleType) -> None:
    result = tool.check_coverage(["numpy"], [], INSTALLED, "numpy 2.3.0\n")
    assert result.missing == [("numpy", "2.4.0")]


def test_names_are_compared_as_pep503(tool: ModuleType) -> None:
    result = tool.check_coverage(["typing_extensions"], [], INSTALLED, "typing-extensions 4.15.0")
    assert result.missing == []


def test_dist_info_without_import_name(tool: ModuleType) -> None:
    result = tool.check_coverage([], ["scipy", "ghost"], INSTALLED, "")
    assert result.missing == [("scipy", "1.16.0")]
    assert result.no_distribution == ["ghost (dist-info)"]


WINDOWS_NAMES = ("mrfoundry.exe", "mrf.exe")
LINUX_NAMES = ("mrfoundry", "mrf")  # installer/mrfoundry.spec, built on Linux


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


def _empty_bundle(tmp_path: Path, notices: str) -> Path:
    bundle = tmp_path / "mrfoundry"
    (bundle / "_internal" / "numpy").mkdir(parents=True)
    (bundle / "licenses").mkdir()
    (bundle / "licenses" / "THIRD-PARTY-NOTICES.txt").write_text(notices, encoding="utf-8")
    return bundle


def _bundle(
    tmp_path: Path,
    notices: str,
    modules: list[str],
    executables: tuple[str, ...] = WINDOWS_NAMES,
) -> Path:
    writers = _pyinstaller_writers()
    bundle = _empty_bundle(tmp_path, notices)
    for exe in executables:
        pyz = tmp_path / f"{exe}.pyz"
        writers.ZlibArchiveWriter(str(pyz), [(m, None, "PYMODULE") for m in modules])
        writers.CArchiveWriter(
            str(bundle / exe), [("PYZ.pyz", str(pyz), False, "z")], "python313.dll"
        )
    return bundle


def test_main_passes_and_fails(
    tool: ModuleType,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(tool, "installed_distributions", lambda: INSTALLED)
    bundle = _bundle(tmp_path, NOTICES, ["mrfoundry", "scipy.sparse", "typing"])
    assert tool.main([str(bundle)]) == 0
    assert "OK:" in capsys.readouterr().out

    bundle2 = _bundle(tmp_path / "b", "numpy 2.4.0\n", ["mrfoundry", "scipy.sparse"])
    assert tool.main([str(bundle2)]) == 1
    assert "error: scipy 1.16.0 is in the bundle but has no line" in capsys.readouterr().err


def test_linux_bundle_is_read(
    tool: ModuleType,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(tool, "installed_distributions", lambda: INSTALLED)
    bundle = _bundle(tmp_path, NOTICES, ["mrfoundry", "scipy.sparse", "typing"], LINUX_NAMES)
    assert tool.main([str(bundle)]) == 0
    out = capsys.readouterr().out
    # scipy and typing are only in the PYZ: they count only if the executables were read
    assert "OK:" in out
    assert "standard library: 1 modules" in out

    bundle2 = _bundle(tmp_path / "b", "numpy 2.4.0\n", ["mrfoundry", "scipy.sparse"], LINUX_NAMES)
    assert tool.main([str(bundle2)]) == 1
    assert "error: scipy 1.16.0 is in the bundle but has no line" in capsys.readouterr().err


def test_a_bundle_without_executables_fails(
    tool: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tool, "installed_distributions", lambda: INSTALLED)
    bundle = _empty_bundle(tmp_path, NOTICES)
    assert tool.check_bundle(bundle) == [
        f"{bundle / 'mrfoundry.exe'} does not exist, nor does {bundle / 'mrfoundry'}",
        f"{bundle / 'mrf.exe'} does not exist, nor does {bundle / 'mrf'}",
    ]


def _fake_reader(monkeypatch: pytest.MonkeyPatch, *, unreadable: tuple[str, ...]) -> None:
    """Fake ``PyInstaller.archive.readers``: it fails on the executables in ``unreadable``."""

    class FakeReader:
        def __init__(self, path: str) -> None:
            if Path(path).name in unreadable:
                raise RuntimeError("no magic pattern")
            self.toc = {"PYZ.pyz": (0, 0, 0, 0, "z")}

        def open_embedded_archive(self, name: str) -> SimpleNamespace:
            return SimpleNamespace(toc=dict.fromkeys(["mrfoundry", "scipy.sparse"]))

    readers = ModuleType("PyInstaller.archive.readers")
    readers.CArchiveReader = FakeReader  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "PyInstaller", ModuleType("PyInstaller"))
    monkeypatch.setitem(sys.modules, "PyInstaller.archive", ModuleType("PyInstaller.archive"))
    monkeypatch.setitem(sys.modules, "PyInstaller.archive.readers", readers)


@pytest.mark.parametrize(
    ("unreadable", "notices", "without_notice"),
    [
        # scipy is only in the PYZ: it is reported only if the other executable was still read
        (("mrfoundry.exe",), "", ["numpy 2.4.0", "scipy 1.16.0"]),
        (("mrf.exe",), "", ["numpy 2.4.0", "scipy 1.16.0"]),
        (WINDOWS_NAMES, "", ["numpy 2.4.0"]),
        (("mrf.exe",), NOTICES, []),
        ((), NOTICES, []),
    ],
)
def test_unreadable_executable_is_one_error_next_to_the_other_problems(
    tool: ModuleType,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    unreadable: tuple[str, ...],
    notices: str,
    without_notice: list[str],
) -> None:
    monkeypatch.setattr(tool, "installed_distributions", lambda: INSTALLED)
    bundle = _empty_bundle(tmp_path, notices)
    for exe in WINDOWS_NAMES:
        (bundle / exe).touch()
    _fake_reader(monkeypatch, unreadable=unreadable)

    assert tool.main([str(bundle)]) == (1 if unreadable else 0)
    out, err = capsys.readouterr()
    assert err.splitlines() == [
        f"error: {exe}: PyInstaller's reader cannot read the executable "
        "(RuntimeError: no magic pattern)"
        for exe in unreadable
    ] + [
        f"error: {dist} is in the bundle but has no line in {tool.NOTICES_RELATIVE}"
        for dist in without_notice
    ]
    # Unknown modules: neither the coverage line nor the last line may claim full coverage
    if unreadable:
        assert f"notices coverage (incomplete, modules not known: {', '.join(unreadable)}):" in out
        assert "OK:" not in out
    else:
        assert "notices coverage: 2 third-party distributions" in out
        assert "OK: every distribution" in out


def test_shared_folder_dists_that_are_not_in_the_bundle_are_listed(tool: ModuleType) -> None:
    installed = {"PySide6": [("PySide6_Essentials", "6.10.0"), ("PySide6_Addons", "6.10.0")]}
    result = tool.check_coverage(["PySide6"], [], installed, "PySide6-Essentials 6.10.0")
    assert result.missing == []
    assert result.not_in_bundle == ["pyside6-addons"]


def test_missing_notices_file_fails(tool: ModuleType, tmp_path: Path) -> None:
    (tmp_path / "_internal").mkdir()
    assert any("does not exist" in p for p in tool.check_bundle(tmp_path))
