"""Tests for ``tools/check_bundle_loose_modules.py`` and the setting of the spec it guards.

The tool reads the PYZ archives with ``pyz_modules`` of ``tools/check_bundle_packages.py``,
whose tests read real archives; here it is replaced, so these tests run without PyInstaller.
"""

import ast
import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[2]
CLEAN = ["mrfoundry", "mrfoundry.app.main", "PySide6_like", "shibokensupport"]


@pytest.fixture(scope="module")
def tool() -> ModuleType:
    path = ROOT / "tools/check_bundle_loose_modules.py"
    spec = importlib.util.spec_from_file_location("check_bundle_loose_modules", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def make_bundle(root: Path, tool: ModuleType, *, suffix: str = ".exe") -> Path:
    for name in tool.REQUIRED_FILES:
        path = root / "_internal" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("", encoding="utf-8")
    for name in ("mrfoundry", "mrf"):
        (root / f"{name}{suffix}").write_bytes(b"")
    return root


def fake_archives(
    monkeypatch: pytest.MonkeyPatch, tool: ModuleType, modules: dict[str, list[str]]
) -> None:
    """Make ``pyz_modules`` return ``modules[<executable stem>]`` as the one PYZ."""
    monkeypatch.setattr(
        tool.packages_tool, "pyz_modules", lambda exe: {"PYZ.pyz": modules[exe.stem]}
    )


@pytest.mark.parametrize("suffix", [".exe", ""])
def test_clean_bundle_passes(
    tool: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, suffix: str
) -> None:
    bundle = make_bundle(tmp_path, tool, suffix=suffix)
    fake_archives(monkeypatch, tool, {"mrfoundry": CLEAN, "mrf": CLEAN})
    assert tool.check_bundle(bundle) == []
    assert tool.main([str(bundle)]) == 0


@pytest.mark.parametrize("executable", ["mrfoundry", "mrf"])
@pytest.mark.parametrize(
    "module", ["PySide6", "PySide6.support", "PySide6.support.deprecated", "shiboken6"]
)
def test_module_back_in_an_archive_fails(
    tool: ModuleType,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    executable: str,
    module: str,
) -> None:
    bundle = make_bundle(tmp_path, tool)
    modules = {"mrfoundry": CLEAN, "mrf": CLEAN}
    modules[executable] = [*CLEAN, module]
    fake_archives(monkeypatch, tool, modules)
    assert tool.check_bundle(bundle) == [
        f"{executable}.exe PYZ.pyz: modules that must be loose files: {module}"
    ]
    assert tool.main([str(bundle)]) == 1


def test_missing_loose_file_fails(
    tool: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bundle = make_bundle(tmp_path, tool)
    (bundle / "_internal/shiboken6/__init__.py").unlink()
    fake_archives(monkeypatch, tool, {"mrfoundry": CLEAN, "mrf": CLEAN})
    assert tool.check_bundle(bundle) == [
        "_internal/shiboken6/__init__.py is not a file in the bundle"
    ]


def test_missing_executable_and_wrong_archive_fail(
    tool: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bundle = make_bundle(tmp_path, tool)
    (bundle / "mrf.exe").unlink()
    fake_archives(monkeypatch, tool, {"mrfoundry": ["numpy"]})
    problems = tool.check_bundle(bundle)
    assert len(problems) == 2
    assert "mrf.exe does not exist" in problems[0]
    assert problems[1] == "mrfoundry.exe PYZ.pyz: no mrfoundry module in the PYZ"


def test_spec_collects_the_packages_as_source_files_for_both_executables(
    tool: ModuleType,
) -> None:
    tree = ast.parse((ROOT / "installer/mrfoundry.spec").read_text(encoding="utf-8"))
    modes = next(
        ast.literal_eval(node.value)
        for node in tree.body
        if isinstance(node, ast.Assign) and ast.unparse(node.targets[0]) == "module_collection_mode"
    )
    assert modes == dict.fromkeys(tool.PACKAGES, "py")
    analyses = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and ast.unparse(node.func) == "Analysis"
    ]
    assert len(analyses) == 2
    for call in analyses:
        keywords = {kw.arg: ast.unparse(kw.value) for kw in call.keywords}
        assert keywords.get("module_collection_mode") == "module_collection_mode"


def test_workflow_runs_the_check() -> None:
    text = (ROOT / ".github/workflows/build-windows.yml").read_text(encoding="utf-8")
    assert r"tools/check_bundle_loose_modules.py dist\mrfoundry" in text
