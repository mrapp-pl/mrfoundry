"""Tests for ``tools/compare_bundles.py`` (fake bundles in ``tmp_path``)."""

import hashlib
import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

import pytest

TOOL = Path(__file__).resolve().parents[1] / "compare_bundles.py"


@pytest.fixture(scope="module")
def tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("compare_bundles", TOOL)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses looks the module up
    spec.loader.exec_module(module)
    return module


def _put(root: Path, rel: str, data: bytes) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


@pytest.fixture
def bundles(tmp_path: Path) -> tuple[Path, Path]:
    a, b = tmp_path / "a", tmp_path / "b"
    for root in (a, b):
        _put(root, "mrfoundry.exe", b"same")
        _put(root, "_internal/lib/same.dll", b"dll")
    _put(a, "_internal/x.pyd", b"AAAA0000")
    _put(b, "_internal/x.pyd", b"AAAB0001")  # same size, bytes 3 and 7 differ
    _put(a, "_internal/y.pyz", b"short")
    _put(b, "_internal/y.pyz", b"longer content")  # sizes differ
    _put(a, "only_a.txt", b"a")
    _put(b, "sub/only_b", b"bb")
    return a, b


def test_compare_classifies_files(tool: ModuleType, bundles: tuple[Path, Path]) -> None:
    result = tool.compare(*bundles)
    assert result.identical == ["_internal/lib/same.dll", "mrfoundry.exe"]
    by_path = {d.path: d for d in result.different}
    assert sorted(by_path) == ["_internal/x.pyd", "_internal/y.pyz"]
    pyd = by_path["_internal/x.pyd"]
    assert (pyd.differing_bytes, pyd.first_difference_offset) == (2, 3)
    assert pyd.a.sha256 == hashlib.sha256(b"AAAA0000").hexdigest()
    assert pyd.b.size == 8
    pyz = by_path["_internal/y.pyz"]
    assert (pyz.differing_bytes, pyz.first_difference_offset) == (None, None)
    assert list(result.missing) == ["only_a.txt"]
    assert result.missing["only_a.txt"].size == 1
    assert list(result.extra) == ["sub/only_b"]
    assert not result.is_identical


def test_identical_bundles(tool: ModuleType, tmp_path: Path) -> None:
    a, b = tmp_path / "a", tmp_path / "b"
    for root in (a, b):
        _put(root, "f.dll", b"x")
    result = tool.compare(a, b)
    assert result.is_identical
    assert "Bundles identical: **yes**" in tool.render_markdown(result)


def test_difference_across_chunk_boundary(
    tool: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tool, "CHUNK", 4)
    a, b = tmp_path / "a", tmp_path / "b"
    _put(a, "f.bin", b"0123456789")
    _put(b, "f.bin", b"0123X56Y89")
    (diff,) = tool.compare(a, b).different
    assert (diff.differing_bytes, diff.first_difference_offset) == (2, 4)


def test_json_and_markdown(tool: ModuleType, bundles: tuple[Path, Path]) -> None:
    result = tool.compare(*bundles)
    data = json.loads(tool.render_json(result))
    assert data["identical_bundles"] is False
    assert data["counts"] == {"identical": 2, "different": 2, "missing": 1, "extra": 1}
    assert data["different_by_extension"] == {".pyd": 1, ".pyz": 1}
    assert data["extra_by_extension"] == {"(no extension)": 1}
    assert data["missing"]["only_a.txt"]["sha256"] == hashlib.sha256(b"a").hexdigest()
    md = tool.render_markdown(result)
    assert "## Different files (2)" in md
    assert "## Only in A (missing from B) (1)" in md
    assert "## Only in B (extra) (1)" in md
    assert "`_internal/x.pyd`" in md
    assert "(sizes differ)" in md


def test_main_writes_reports_and_exit_codes(
    tool: ModuleType, bundles: tuple[Path, Path], tmp_path: Path
) -> None:
    out = tmp_path / "out"
    a, b = (str(p) for p in bundles)
    assert tool.main([a, b, str(out)]) == 0
    assert (out / tool.JSON_NAME).is_file()
    assert (out / tool.MARKDOWN_NAME).is_file()
    assert tool.main([a, b, str(out), "--fail-on-diff"]) == 1
    assert tool.main([a, a, str(out), "--fail-on-diff"]) == 0
    assert tool.main([a, str(tmp_path / "nope"), str(out)]) == 2


def test_main_refuses_an_empty_bundle(
    tool: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    a, b = tmp_path / "a", tmp_path / "b"
    _put(a, "f.dll", b"x")
    (b / "_internal" / "empty").mkdir(parents=True)  # folders, but no file
    out = tmp_path / "out"
    for args in ([a, b], [b, a], [b, b]):
        assert tool.main([str(args[0]), str(args[1]), str(out), "--fail-on-diff"]) == 2
        assert f"error: {b} holds no file" in capsys.readouterr().err
    assert not out.exists()


@pytest.mark.parametrize("output", ["file", "file/sub"])
def test_main_refuses_an_output_path_at_or_under_a_file(
    tool: ModuleType,
    bundles: tuple[Path, Path],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    output: str,
) -> None:
    (tmp_path / "file").write_text("not a folder", encoding="utf-8")

    def no_compare(*_args: object) -> None:
        raise AssertionError("compare must not run")

    monkeypatch.setattr(tool, "compare", no_compare)
    a, b = (str(p) for p in bundles)
    assert tool.main([a, b, str(tmp_path / output)]) == 2
    err = capsys.readouterr().err
    assert err.startswith(f"error: cannot create {tmp_path / output}: ")
    assert "Traceback" not in err
    assert (tmp_path / "file").read_text(encoding="utf-8") == "not a folder"
