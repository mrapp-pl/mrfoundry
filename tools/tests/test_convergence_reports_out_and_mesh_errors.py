"""The convergence report tools check ``--out`` before any study and report unreadable meshes.

Issue #1020: ``tools/convergence_report.py`` and ``tools/hot_spot_convergence_report.py`` used
to run every study and print the tables before ``--out`` failed with a traceback, and
``convergence_report.py`` printed a traceback for a model file it could not read.
"""

from __future__ import annotations

import importlib.util
import sys
from collections.abc import Callable
from pathlib import Path
from types import ModuleType

import pytest

TOOLS = Path(__file__).resolve().parents[1]


def _load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, TOOLS / f"{name}.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # Dataclasses look their module up in sys.modules while the module executes.
    sys.modules.setdefault(spec.name, module)
    spec.loader.exec_module(module)
    return sys.modules[spec.name]


convergence_report = _load("convergence_report")
hot_spot_report = _load("hot_spot_convergence_report")

T0_ARGS = ["--t0-solids", "cube", "--voxel-mm", "20"]


def _forbid_studies(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make any study fail loudly, so a test proves the tool stopped before one."""
    from mrfoundry.analysis import convergence, hot_spot_convergence

    def no_study(*args: object, **kwargs: object) -> None:
        raise AssertionError("a study ran before the error")

    monkeypatch.setattr(convergence, "convergence_study", no_study)
    monkeypatch.setattr(hot_spot_convergence, "hot_spot_convergence", no_study)


def _bad_out_paths(tmp_path: Path) -> list[tuple[Path, str]]:
    a_file = tmp_path / "a_file"
    a_file.write_text("", encoding="utf-8")
    a_folder = tmp_path / "a_folder"
    a_folder.mkdir()
    return [
        (tmp_path / "nodir" / "x.json", "does not exist"),
        (a_file / "x.json", "is not a directory"),
        (a_folder, "is a directory, not a file"),
    ]


@pytest.mark.parametrize(
    ("main", "extra"),
    [
        (convergence_report.main, ["--t0"]),
        (hot_spot_report.main, []),
    ],
    ids=["convergence_report", "hot_spot_convergence_report"],
)
def test_a_bad_out_is_refused_before_any_study(
    main: Callable[[list[str]], int],
    extra: list[str],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _forbid_studies(monkeypatch)
    for out, reason in _bad_out_paths(tmp_path):
        with pytest.raises(SystemExit) as excinfo:
            main([*extra, *T0_ARGS, "--out", str(out)])
        assert excinfo.value.code == 2
        captured = capsys.readouterr()
        assert captured.out == ""
        assert "running" not in captured.err
        assert "error: argument --out:" in captured.err
        assert reason in captured.err
        assert "Traceback" not in captured.err


def test_a_good_out_in_an_existing_folder_is_accepted() -> None:
    # A file that does not exist yet in an existing folder is the normal case.
    assert convergence_report.out_path_error(Path(__file__).parent / "new.json") is None


@pytest.mark.parametrize(
    ("name", "content", "expected"),
    [
        ("zero.stl", b"", "too short to be an STL file"),
        ("model.xyz", b"solid", "model.xyz"),
    ],
    ids=["empty_stl", "unsupported_suffix"],
)
def test_an_unreadable_mesh_gives_one_error_line(
    name: str,
    content: bytes,
    expected: str,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _forbid_studies(monkeypatch)
    path = tmp_path / name
    path.write_bytes(content)
    with pytest.raises(SystemExit) as excinfo:
        convergence_report.main([str(path)])
    message = excinfo.value.code
    assert isinstance(message, str)  # SystemExit with a string exits with status 1
    assert message.startswith("error: ")
    assert "\n" not in message
    assert expected in message
    assert message.count(str(path)) == 1
    assert capsys.readouterr().out == ""


def test_an_unreadable_mesh_stops_before_the_t0_studies(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _forbid_studies(monkeypatch)
    path = tmp_path / "zero.stl"
    path.write_bytes(b"")
    with pytest.raises(SystemExit) as excinfo:
        convergence_report.main(["--t0", *T0_ARGS, str(path)])
    assert str(excinfo.value.code).startswith(f"error: {path}")


def test_error_line_names_the_subject_once_and_joins_lines() -> None:
    subject = Path("part.stl")
    assert convergence_report.error_line(subject, ValueError("bad\n  header")) == (
        "error: part.stl: bad header"
    )
    assert convergence_report.error_line(subject, ValueError("part.stl is empty")) == (
        "error: part.stl is empty"
    )


def test_a_failed_write_of_out_gives_one_error_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out = tmp_path / "x.json"

    def refuse(*args: object, **kwargs: object) -> int:
        raise PermissionError(13, "Permission denied", str(out))

    monkeypatch.setattr(Path, "write_text", refuse)
    with pytest.raises(SystemExit) as excinfo:
        convergence_report.write_out(out, [])
    message = str(excinfo.value.code)
    assert message.startswith("error: ")
    assert "Permission denied" in message
    assert message.count(str(out)) == 1
