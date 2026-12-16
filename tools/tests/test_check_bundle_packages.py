"""Tests for ``tools/check_bundle_packages.py``.

The name matching runs everywhere. The PYZ reading needs PyInstaller (build environment,
``installer`` group): those tests write a real CArchive with a PYZ using PyInstaller's own
writers and are skipped without it, unless ``MRF_REQUIRE_PYINSTALLER=1`` is set: then a
failed import is an error, so the job that runs them for PyInstaller (``build-windows.yml``)
cannot pass by skipping them.
"""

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


@pytest.fixture(scope="module")
def tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("check_bundle_packages", TOOL)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_forbidden_modules_match_the_top_level_name_only(tool: ModuleType) -> None:
    modules = [
        "setuptools",
        "setuptools._distutils.core",
        "_distutils_hack.override",
        "PyInstaller.loader",
        "mrfoundry.app.main",
        "numpy",
        "setuptools_scm_like",  # another package whose name only starts with "setuptools"
        "mypy_extensions",  # a runtime dependency of some packages, not mypy itself
        "pytesting",
    ]
    assert tool.forbidden_modules(modules) == [
        "PyInstaller.loader",
        "_distutils_hack.override",
        "setuptools",
        "setuptools._distutils.core",
    ]


def test_forbidden_internal_entries_folders_and_dist_info(tool: ModuleType) -> None:
    names = [
        "setuptools",
        "jsonschema_specifications-2025.9.1.dist-info",
        "rpds_py-0.30.0.dist-info",
        "rpds",
        "PySide6",
        "numpy-2.4.0.dist-info",
        "base_library.zip",
    ]
    assert tool.forbidden_internal_entries(names) == [
        "jsonschema_specifications-2025.9.1.dist-info",
        "rpds",
        "rpds_py-0.30.0.dist-info",
        "setuptools",
    ]


def test_group_by_top_level_counts_modules(tool: ModuleType) -> None:
    modules = ["setuptools", "setuptools._distutils.core", "setuptools.command", "_distutils_hack"]
    assert tool.group_by_top_level(modules) == "_distutils_hack: 1 module, setuptools: 3 modules"


def _pyinstaller_writers() -> ModuleType:
    """Return PyInstaller's archive writers; skip without them unless they are required."""
    if os.environ.get(REQUIRE_PYINSTALLER) == "1":
        return importlib.import_module(WRITERS)
    writers: ModuleType = pytest.importorskip(WRITERS)
    return writers


def test_a_missing_pyinstaller_skips_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(REQUIRE_PYINSTALLER, raising=False)
    monkeypatch.setitem(sys.modules, WRITERS, None)  # makes the import fail
    with pytest.raises(pytest.skip.Exception):
        _pyinstaller_writers()


def test_a_missing_pyinstaller_fails_when_required(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(REQUIRE_PYINSTALLER, "1")
    monkeypatch.setitem(sys.modules, WRITERS, None)
    # A skip is a BaseException that pytest.raises(ImportError) would let through, and the test
    # would then be reported as skipped: turn it into a failure.
    try:
        with pytest.raises(ImportError):
            _pyinstaller_writers()
    except pytest.skip.Exception:
        pytest.fail(f"{REQUIRE_PYINSTALLER}=1 must turn the skip into an import error")


def _write_exe(path: Path, modules: list[str], tmp_path: Path) -> None:
    """Write a CArchive with one PYZ holding ``modules``.

    The modules are written as namespace-package entries (source path None), which the writer
    stores without a code object; the reader lists them like any other module.
    """
    writers = _pyinstaller_writers()
    entries = [(name, None, "PYMODULE") for name in modules]
    pyz = tmp_path / f"{path.stem}.pyz"
    writers.ZlibArchiveWriter(str(pyz), entries)
    writers.CArchiveWriter(str(path), [("PYZ.pyz", str(pyz), False, "z")], "python313.dll")


WINDOWS_NAMES = ("mrfoundry.exe", "mrf.exe")
LINUX_NAMES = ("mrfoundry", "mrf")  # installer/mrfoundry.spec, built on Linux


def _bundle(
    tmp_path: Path, modules: list[str], executables: tuple[str, ...] = WINDOWS_NAMES
) -> Path:
    bundle = tmp_path / "mrfoundry"
    (bundle / "_internal" / "PySide6").mkdir(parents=True)
    for exe in executables:
        _write_exe(bundle / exe, modules, tmp_path)
    return bundle


def test_clean_bundle_passes(
    tool: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bundle = _bundle(tmp_path, ["mrfoundry", "mrfoundry.app", "numpy"])
    assert tool.main([str(bundle)]) == 0
    captured = capsys.readouterr()
    assert "mrfoundry.exe PYZ.pyz: 3 modules checked, forbidden: 0" in captured.out
    assert "mrf.exe PYZ.pyz: 3 modules checked, forbidden: 0" in captured.out
    assert captured.err == ""


def test_clean_linux_bundle_passes(
    tool: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bundle = _bundle(tmp_path, ["mrfoundry", "mrfoundry.app", "numpy"], LINUX_NAMES)
    assert tool.main([str(bundle)]) == 0
    captured = capsys.readouterr()
    assert "mrfoundry PYZ.pyz: 3 modules checked, forbidden: 0" in captured.out
    assert "mrf PYZ.pyz: 3 modules checked, forbidden: 0" in captured.out
    assert captured.err == ""


def test_setuptools_in_a_linux_bundle_fails(
    tool: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bundle = _bundle(tmp_path, ["mrfoundry", "setuptools"], LINUX_NAMES)
    assert tool.main([str(bundle)]) == 1
    err = capsys.readouterr().err
    assert "error: mrfoundry PYZ.pyz: dev or build-only modules in the PYZ" in err
    assert "error: mrf PYZ.pyz: dev or build-only modules in the PYZ" in err


def test_setuptools_in_the_pyz_fails(
    tool: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bundle = _bundle(tmp_path, ["mrfoundry", "setuptools", "_distutils_hack"])
    assert tool.main([str(bundle)]) == 1
    captured = capsys.readouterr()
    assert "mrfoundry.exe PYZ.pyz: dev or build-only modules in the PYZ" in captured.err
    assert "_distutils_hack: 1 module, setuptools: 1 module" in captured.err
    # each forbidden module is reported once per executable, on stderr only
    assert captured.err.count("setuptools") == 2
    assert "setuptools" not in captured.out


def test_a_pyz_without_the_app_fails(tool: ModuleType, tmp_path: Path) -> None:
    bundle = _bundle(tmp_path, ["numpy"])
    problems = tool.check_bundle(bundle)
    assert any("no mrfoundry module in the PYZ" in p for p in problems)


def test_missing_executable_fails(tool: ModuleType, tmp_path: Path) -> None:
    bundle = tmp_path / "mrfoundry"
    (bundle / "_internal").mkdir(parents=True)
    problems = tool.check_bundle(bundle)
    assert problems == [
        f"{bundle / 'mrfoundry.exe'} does not exist, nor does {bundle / 'mrfoundry'}",
        f"{bundle / 'mrf.exe'} does not exist, nor does {bundle / 'mrf'}",
    ]
    assert tool.main([str(bundle)]) == 1


def test_find_executables_takes_the_windows_or_the_linux_name(
    tool: ModuleType, tmp_path: Path
) -> None:
    # Placeholder files: find_executables only looks at the names, it does not read them.
    windows = tmp_path / "windows"
    windows.mkdir()
    for name in WINDOWS_NAMES:
        (windows / name).write_bytes(b"")
    assert tool.find_executables(windows) == ([windows / n for n in WINDOWS_NAMES], [])

    linux = tmp_path / "linux"
    linux.mkdir()
    for name in LINUX_NAMES:
        (linux / name).write_bytes(b"")
    assert tool.find_executables(linux) == ([linux / n for n in LINUX_NAMES], [])


def test_find_executables_prefers_the_windows_name_and_skips_folders(
    tool: ModuleType, tmp_path: Path
) -> None:
    (tmp_path / "mrfoundry.exe").write_bytes(b"")
    (tmp_path / "mrfoundry").write_bytes(b"")
    (tmp_path / "mrf").mkdir()  # a folder is not an executable
    found, problems = tool.find_executables(tmp_path)
    assert found == [tmp_path / "mrfoundry.exe"]
    assert problems == [f"{tmp_path / 'mrf.exe'} does not exist, nor does {tmp_path / 'mrf'}"]


# GPU vendor runtime libraries (FORBIDDEN_NATIVE_LIBRARIES). These tests replace pyz_modules,
# so they need no PyInstaller: only the file walk of the bundle folder is under test.

# One file per forbidden pattern: (pattern, path relative to the bundle). Upper and mixed case
# and nested folders show that the match ignores case and looks anywhere under the bundle.
GPU_RUNTIME_FILES = (
    ("OpenCL.dll", "_internal/OPENCL.DLL"),
    ("cudart*.dll", "_internal/torch/lib/cudart64_12.dll"),
    ("nvcuda.dll", "nvcuda.dll"),
    ("amdhip*.dll", "_internal/AmdHip64_6.dll"),
    ("sycl*.dll", "_internal/sycl8.dll"),
    ("libOpenCL.so*", "_internal/libOpenCL.so.1"),
    ("libcudart.so*", "_internal/nvidia/cuda_runtime/lib/libcudart.so.12"),
    ("libamdhip64.so*", "_internal/libamdhip64.so.6"),
    ("libsycl.so*", "_internal/libsycl.so"),
)


def _gpu_bundle(
    tool: ModuleType, tmp_path: Path, files: list[str], monkeypatch: pytest.MonkeyPatch
) -> Path:
    """A bundle folder with placeholder executables, a clean PYZ, and ``files`` (relative)."""
    bundle = tmp_path / "mrfoundry"
    (bundle / "_internal" / "PySide6").mkdir(parents=True)
    for exe in WINDOWS_NAMES:
        (bundle / exe).write_bytes(b"")
    for relative in files:
        path = bundle / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"")
    monkeypatch.setattr(tool, "pyz_modules", lambda exe: {"PYZ.pyz": ["mrfoundry", "numpy"]})
    return bundle


def test_every_forbidden_native_pattern_has_a_test_file(tool: ModuleType) -> None:
    assert tuple(pattern for pattern, _ in GPU_RUNTIME_FILES) == tool.FORBIDDEN_NATIVE_LIBRARIES


def test_a_bundle_without_gpu_runtimes_passes(
    tool: ModuleType,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # Native libraries the app does ship, and names that only look like a forbidden one.
    near_misses = [
        "_internal/PySide6/Qt6Core.dll",
        "_internal/vtkmodules/vtkCommonCore-9.4.dll",
        "_internal/libGL.so.1",
        "_internal/OpenCL.dll.txt",
        "_internal/myOpenCL.dll",
        "_internal/libOpenCLwrapper.so",
        "_internal/nvcuda.py",
        "_internal/cudart64_12.pdb",
        "_internal/mysycl8.dll",
    ]
    bundle = _gpu_bundle(tool, tmp_path, near_misses, monkeypatch)
    (bundle / "_internal" / "OpenCL.dll.d").mkdir()  # a folder never counts
    assert tool.forbidden_native_libraries(bundle) == []
    assert tool.main([str(bundle)]) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    assert "GPU vendor runtime libraries in the bundle: 0" in captured.out.splitlines()


@pytest.mark.parametrize(("pattern", "relative"), GPU_RUNTIME_FILES)
def test_a_gpu_runtime_library_fails_and_is_named(
    tool: ModuleType,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    pattern: str,
    relative: str,
) -> None:
    bundle = _gpu_bundle(tool, tmp_path, [relative], monkeypatch)
    assert tool.forbidden_native_libraries(bundle) == [(relative, pattern)]
    assert tool.main([str(bundle)]) == 1
    errors = capsys.readouterr().err.splitlines()
    assert errors == [
        f"error: GPU vendor runtime library in the bundle: {relative} (matches {pattern})"
    ]


def test_every_gpu_runtime_library_is_reported(
    tool: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    files = [relative for _, relative in GPU_RUNTIME_FILES]
    bundle = _gpu_bundle(tool, tmp_path, files, monkeypatch)
    problems = tool.check_bundle(bundle)
    assert problems == [
        f"GPU vendor runtime library in the bundle: {relative} (matches {pattern})"
        for pattern, relative in sorted(GPU_RUNTIME_FILES, key=lambda item: item[1])
    ]


def test_a_folder_that_cannot_be_read_is_an_error(tool: ModuleType, tmp_path: Path) -> None:
    # os.walk reports an unreadable folder (here: one that does not exist) through onerror; the
    # check raises instead of skipping it, so it cannot pass on a bundle it did not read in full.
    with pytest.raises(FileNotFoundError):
        tool.forbidden_native_libraries(tmp_path / "nowhere")
