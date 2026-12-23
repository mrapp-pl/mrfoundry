"""Tests for ``tools/check_native_module_dlls.py``.

Most tests replace the function that reads import tables. ``test_read_imports_of_the_python_dll``
reads a real file with ``pefile`` and is skipped without it, unless ``MRF_REQUIRE_PYINSTALLER=1``
is set (as in ``test_exe_version_info.py``).
"""

import importlib
import importlib.util
import os
import sys
from collections.abc import Callable
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[2]
MODULE = "_internal/mrfoundry/native/_native.cp313-win_amd64.pyd"
STATIC_IMPORTS = ["python313.dll", "api-ms-win-crt-heap-l1-1-0.dll", "KERNEL32.dll"]


def _load_tool() -> ModuleType:
    path = ROOT / "tools/check_native_module_dlls.py"
    spec = importlib.util.spec_from_file_location("check_native_module_dlls", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


tool = _load_tool()


def make_bundle(root: Path, *extra: str) -> Path:
    for name in (MODULE, "mrf.exe", "_internal/python313.dll", *extra):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"")
    return root


def reader(imports: dict[str, list[str]]) -> Callable[[Path], list[str]]:
    return lambda path: imports[path.name]


def native(*imports: str) -> dict[str, list[str]]:
    return {"_native.cp313-win_amd64.pyd": list(imports)}


def test_a_module_without_the_visual_cpp_runtime_passes(tmp_path: Path) -> None:
    # The imports of python313.dll are not read: reader() has no entry for it.
    assert tool.check_bundle(make_bundle(tmp_path), reader(native(*STATIC_IMPORTS))) == []


def test_a_missing_runtime_dll_is_a_problem(tmp_path: Path) -> None:
    problems = tool.check_bundle(
        make_bundle(tmp_path), reader(native(*STATIC_IMPORTS, "MSVCP140.dll"))
    )
    assert len(problems) == 1
    assert "imports MSVCP140.dll" in problems[0]


def test_a_copy_in_the_folder_of_another_package_does_not_count(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    copies = ["_internal/PySide6/MSVCP140.dll", "_internal/numpy.libs/msvcp140-0a1b2c.dll"]
    problems = tool.check_bundle(make_bundle(tmp_path, *copies), reader(native("MSVCP140.dll")))
    assert len(problems) == 1
    out = capsys.readouterr().out
    for copy in copies:
        assert f"  {copy}\n" in out


@pytest.mark.parametrize(
    "place",
    ["_internal/mrfoundry/native/msvcp140.dll", "_internal/msvcp140.dll", "msvcp140.dll"],
)
def test_a_dll_where_windows_looks_for_it_passes(tmp_path: Path, place: str) -> None:
    imports = native("MSVCP140.dll") | {"msvcp140.dll": ["KERNEL32.dll"]}
    assert tool.check_bundle(make_bundle(tmp_path, place), reader(imports)) == []


def test_the_imports_of_a_bundled_dll_are_checked_too(tmp_path: Path) -> None:
    bundle = make_bundle(tmp_path, "_internal/msvcp140.dll")
    imports = native("MSVCP140.dll") | {"msvcp140.dll": ["VCRUNTIME140.dll", "MSVCP140.dll"]}
    problems = tool.check_bundle(bundle, reader(imports))
    assert len(problems) == 1
    assert problems[0].startswith("msvcp140.dll imports VCRUNTIME140.dll")


def test_a_bundle_without_the_module_is_a_problem(tmp_path: Path) -> None:
    bundle = make_bundle(tmp_path)
    (bundle / MODULE).unlink()
    assert tool.check_bundle(bundle, reader({})) == [
        "expected one _internal/mrfoundry/native/_native.*.pyd, found 0"
    ]


def test_an_empty_import_table_is_a_problem(tmp_path: Path) -> None:
    assert len(tool.check_bundle(make_bundle(tmp_path), reader(native()))) == 1


def test_main_fails_on_a_problem(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    bundle = make_bundle(tmp_path)
    monkeypatch.setattr(tool, "check_bundle", lambda _: ["broken"])
    assert tool.main([str(bundle)]) == 1
    assert "error: broken" in capsys.readouterr().err
    monkeypatch.setattr(tool, "check_bundle", lambda _: [])
    assert tool.main([str(bundle)]) == 0


def test_read_imports_of_the_python_dll() -> None:
    if os.environ.get("MRF_REQUIRE_PYINSTALLER") != "1":
        pytest.importorskip("pefile")
    if sys.platform != "win32":
        pytest.skip("needs a Windows DLL")
    name = f"python{sys.version_info.major}{sys.version_info.minor}.dll"
    imports = [i.lower() for i in tool.read_imports(Path(sys.base_prefix) / name)]
    assert "kernel32.dll" in imports
    assert "vcruntime140.dll" in imports


def test_build_windows_runs_the_check() -> None:
    workflow = (ROOT / ".github/workflows/build-windows.yml").read_text(encoding="utf-8")
    assert r"python tools/check_native_module_dlls.py dist\mrfoundry" in workflow


def test_the_module_links_the_visual_cpp_runtime_statically() -> None:
    cmake = (ROOT / "packages/mrf-native/CMakeLists.txt").read_text(encoding="utf-8")
    runtime = cmake.index('set(CMAKE_MSVC_RUNTIME_LIBRARY "MultiThreaded")')
    # Set later, it would not apply to nanobind's static library.
    assert runtime < cmake.index("nanobind_add_module(_native ")
    assert "/NODEFAULTLIB:libucrt.lib /DEFAULTLIB:ucrt.lib" in cmake


def test_the_notices_name_the_runtime_code_in_the_module() -> None:
    notices = (ROOT / "tools/third_party_licenses.py").read_text(encoding="utf-8")
    assert "is also linked into the compiled module of mrf-native" in notices
