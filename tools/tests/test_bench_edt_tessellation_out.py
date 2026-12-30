"""``--out`` of ``tools/bench_edt.py`` and ``tools/bench_tessellation.py`` is checked first (#1019).

Both tools used to measure every case and only then fail with ``FileNotFoundError`` or
``IsADirectoryError`` on a bad ``--out``. They now refuse it through ``parser.error`` (exit
code 2) before any case runs. The measurement entry points are replaced by stubs that record
calls, so the tests stay fast and show that nothing ran.
"""

from __future__ import annotations

import importlib.util
import sys
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

TOOLS = Path(__file__).resolve().parents[1]


def _load(file_name: str, module_name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(module_name, TOOLS / file_name)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def edt() -> ModuleType:
    return _load("bench_edt.py", "bench_edt_out_1019")


@pytest.fixture(scope="module")
def tessellation() -> ModuleType:
    return _load("bench_tessellation.py", "bench_tessellation_out_1019")


def _record(
    monkeypatch: pytest.MonkeyPatch, module: ModuleType, name: str, value: Any
) -> list[Any]:
    """Replace ``module.name`` by a stub that records its arguments and returns ``value``."""
    calls: list[Any] = []

    def stub(*args: Any) -> Any:
        calls.append(args)
        return value

    monkeypatch.setattr(module, name, stub)
    return calls


def _missing_folder(tmp_path: Path) -> tuple[Path, str]:
    return tmp_path / "nodir" / "x.json", "does not exist"


def _folder_is_a_file(tmp_path: Path) -> tuple[Path, str]:
    blocker = tmp_path / "file.txt"
    blocker.write_text("not a folder", encoding="utf-8")
    return blocker / "x.json", "is not a directory"


def _out_is_a_directory(tmp_path: Path) -> tuple[Path, str]:
    return tmp_path, "is a directory, not a file"


BAD_OUTS: list[Callable[[Path], tuple[Path, str]]] = [
    _missing_folder,
    _folder_is_a_file,
    _out_is_a_directory,
]
BAD_OUT_IDS = ["missing-folder", "folder-is-a-file", "out-is-a-directory"]


@pytest.mark.parametrize("bad_out", BAD_OUTS, ids=BAD_OUT_IDS)
def test_bench_edt_rejects_bad_out_before_any_case(
    edt: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    bad_out: Callable[[Path], tuple[Path, str]],
) -> None:
    runs = _record(monkeypatch, edt, "_run_isolated", {})
    out, message = bad_out(tmp_path)
    with pytest.raises(SystemExit) as raised:
        edt.main(["--t0", "--voxel-mm", "5", "--out", str(out)])
    assert raised.value.code == 2
    captured = capsys.readouterr()
    assert "argument --out:" in captured.err
    assert message in captured.err
    assert "running" not in captured.err
    assert runs == []
    assert not out.is_file()


@pytest.mark.parametrize("bad_out", BAD_OUTS, ids=BAD_OUT_IDS)
def test_bench_tessellation_rejects_bad_out_before_any_case(
    tessellation: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    bad_out: Callable[[Path], tuple[Path, str]],
) -> None:
    runs = _record(monkeypatch, tessellation, "run", [])
    out, message = bad_out(tmp_path)
    with pytest.raises(SystemExit) as raised:
        tessellation.main(["--cases", "cylinder", "--tolerances", "0.01", "--out", str(out)])
    assert raised.value.code == 2
    err = capsys.readouterr().err
    assert "argument --out:" in err
    assert message in err
    assert runs == []
    assert not out.is_file()


def test_bench_tessellation_writes_out_in_an_existing_folder(
    tessellation: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runs = _record(monkeypatch, tessellation, "run", [])
    out = tmp_path / "x.json"
    assert (
        tessellation.main(["--cases", "cylinder", "--tolerances", "0.01", "--out", str(out)]) == 0
    )
    assert runs == [(["cylinder"], [0.01])]
    assert out.is_file()
