"""Tests for ``tools/exe_version_info.py``.

``test_text_loads_with_pyinstaller`` needs PyInstaller's version-resource module (installer
group; on Windows only, because it needs ``pefile``). It is skipped without it, unless
``MRF_REQUIRE_PYINSTALLER=1`` is set (as in ``test_check_bundle_packages.py``): then a failed
import is an error, so the step of ``build-windows.yml`` that runs it cannot pass by skipping it.
"""

import importlib
import importlib.util
import os
import sys
from pathlib import Path
from types import ModuleType

import pytest

TOOL = Path(__file__).resolve().parents[1] / "exe_version_info.py"
VERSIONINFO = "PyInstaller.utils.win32.versioninfo"
REQUIRE_PYINSTALLER = "MRF_REQUIRE_PYINSTALLER"


def _load_tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("exe_version_info", TOOL)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


tool = _load_tool()


def test_numeric_version() -> None:
    assert tool.numeric_version("1.22.333") == (1, 22, 333, 0)
    assert tool.numeric_version("0.0.0") == (0, 0, 0, 0)


@pytest.mark.parametrize("bad", ["1.2", "1.2.3.4", "01.2.3", "1.2.3rc1", "v1.2.3", "", "1.2.65536"])
def test_numeric_version_rejects(bad: str) -> None:
    with pytest.raises(ValueError, match="version"):
        tool.numeric_version(bad)


def test_text_has_strings_and_numbers() -> None:
    text = tool.version_info_text("1.2.3", file_name="mrf.exe", description="CLI")
    assert "StringStruct('FileVersion', '1.2.3')" in text
    assert "StringStruct('ProductVersion', '1.2.3')" in text
    assert "StringStruct('ProductName', 'mrFOUNDRY Cast Design')" in text
    assert "StringStruct('CompanyName', 'mrapp')" in text
    assert "StringStruct('OriginalFilename', 'mrf.exe')" in text
    assert "filevers=(1, 2, 3, 0)" in text
    assert "prodvers=(1, 2, 3, 0)" in text


def test_company_is_the_app_organization() -> None:
    main = Path(__file__).resolve().parents[2] / "packages/mrf-app/src/mrfoundry/app/main.py"
    assert f'ORGANIZATION_NAME = "{tool.COMPANY_NAME}"' in main.read_text(encoding="utf-8")


def _pyinstaller_versioninfo() -> ModuleType:
    """Return PyInstaller's version-resource module; skip without it unless it is required."""
    if os.environ.get(REQUIRE_PYINSTALLER) == "1":
        return importlib.import_module(VERSIONINFO)
    versioninfo: ModuleType = pytest.importorskip(VERSIONINFO)
    return versioninfo


def test_a_missing_pyinstaller_fails_when_required(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(REQUIRE_PYINSTALLER, "1")
    monkeypatch.setitem(sys.modules, VERSIONINFO, None)  # makes the import fail
    try:
        with pytest.raises(ImportError):
            _pyinstaller_versioninfo()
    except pytest.skip.Exception:
        pytest.fail(f"{REQUIRE_PYINSTALLER}=1 must turn the skip into an import error")


def test_text_loads_with_pyinstaller(tmp_path: Path) -> None:
    """PyInstaller (installer group) evaluates the file and can serialize the resource."""
    versioninfo = _pyinstaller_versioninfo()
    path = tool.write_version_file(
        tmp_path / "sub" / "v.txt", "4.5.6", file_name="mrfoundry.exe", description="App"
    )
    info = versioninfo.load_version_info_from_text_file(str(path))
    assert info.ffi.fileVersionMS == (4 << 16) | 5
    assert info.ffi.fileVersionLS == 6 << 16
    assert "4.5.6" in str(info)
    assert info.toRaw()
