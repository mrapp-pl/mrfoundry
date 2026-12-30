"""Tests for ``tools/check_bundle_loose_modules.py`` and the setting of the spec it guards.

The tool reads the PYZ archives with ``pyz_modules`` of ``tools/check_bundle_packages.py``,
whose tests read real archives; here it, or the PyInstaller reader it uses, is replaced, so these
tests run without PyInstaller.
"""

import ast
import importlib.util
import struct
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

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


def fake_reader(monkeypatch: pytest.MonkeyPatch, *, unreadable: str, fails_in: str) -> None:
    """Fake ``PyInstaller.archive.readers``: it fails on the executable ``unreadable`` only.

    ``fails_in`` is ``"executable"`` (no archive at the end of the file), ``"PYZ"`` (the archive
    opens, the PYZ in it is damaged) or ``"names"`` (the PYZ opens, but its damaged table has a
    module name that is not a string).
    """

    class FakeReader:
        def __init__(self, path: str) -> None:
            self.damaged = Path(path).name == unreadable
            self.toc = {"PYZ.pyz": (0, 0, 0, 0, "z")}
            if self.damaged and fails_in == "executable":
                raise RuntimeError("no magic pattern")

        def open_embedded_archive(self, name: str) -> SimpleNamespace:
            if self.damaged and fails_in == "names":
                return SimpleNamespace(toc=dict.fromkeys([*CLEAN, 73]))
            if self.damaged:
                raise struct.error("damaged PYZ")
            return SimpleNamespace(toc=dict.fromkeys(CLEAN))

    readers = ModuleType("PyInstaller.archive.readers")
    readers.CArchiveReader = FakeReader  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "PyInstaller", ModuleType("PyInstaller"))
    monkeypatch.setitem(sys.modules, "PyInstaller.archive", ModuleType("PyInstaller.archive"))
    monkeypatch.setitem(sys.modules, "PyInstaller.archive.readers", readers)


@pytest.mark.parametrize("unreadable", ["mrfoundry.exe", "mrf.exe"])
@pytest.mark.parametrize(
    ("fails_in", "reason"),
    [
        ("executable", "RuntimeError: no magic pattern"),
        ("PYZ", "error: damaged PYZ"),  # struct.error has the class name "error"
        ("names", "TypeError: a module name in PYZ.pyz is not a string"),
    ],
)
def test_unreadable_executable_is_one_error_next_to_the_other_problems(
    tool: ModuleType,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    unreadable: str,
    fails_in: str,
    reason: str,
) -> None:
    bundle = make_bundle(tmp_path, tool)
    (bundle / "_internal/PySide6/support/deprecated.py").unlink()
    (bundle / "_internal/setuptools").mkdir()
    fake_reader(monkeypatch, unreadable=unreadable, fails_in=fails_in)
    readable = {"mrfoundry.exe": "mrf.exe", "mrf.exe": "mrfoundry.exe"}[unreadable]
    line = f"error: {unreadable}: PyInstaller's reader cannot read the executable ({reason})"

    assert tool.main([str(bundle)]) == 1
    out, err = capsys.readouterr()
    assert err.splitlines() == [
        "error: _internal/PySide6/support/deprecated.py is not a file in the bundle",
        line,
    ]
    assert f"{readable} PYZ.pyz: {len(CLEAN)} modules checked" in out

    assert tool.packages_tool.main([str(bundle)]) == 1
    out, err = capsys.readouterr()
    assert err.splitlines() == [
        "error: dev or build-only packages in _internal: setuptools",
        line,
    ]
    assert f"{readable} PYZ.pyz: {len(CLEAN)} modules checked" in out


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
