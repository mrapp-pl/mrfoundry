"""``write_step`` names the target when it is a directory or its folder is missing (#692)."""

from __future__ import annotations

import errno
from pathlib import Path

import pytest
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.TopoDS import TopoDS_Shape

from mrfoundry.cad import step_io, write_step

EDGE_M = 0.1  # edge of the test box; any positive length works


def _box() -> TopoDS_Shape:
    return BRepPrimAPI_MakeBox(EDGE_M, EDGE_M, EDGE_M).Shape()


@pytest.fixture
def no_temp_file(monkeypatch: pytest.MonkeyPatch) -> list[object]:
    """Record every call to ``create_temp_file`` in ``step_io`` and fail it."""
    calls: list[object] = []

    def _fail(directory: object, prefix: str, suffix: str) -> tuple[int, str]:
        calls.append(directory)
        raise AssertionError("write_step created a temporary file")

    monkeypatch.setattr(step_io, "create_temp_file", _fail)
    return calls


def _tree(root: Path) -> list[str]:
    return sorted(p.relative_to(root).as_posix() for p in root.rglob("*"))


def test_an_existing_directory_is_rejected_by_name(
    tmp_path: Path, no_temp_file: list[object]
) -> None:
    target = tmp_path / "part.step"
    target.mkdir()

    with pytest.raises(IsADirectoryError) as caught:
        write_step(_box(), target)

    assert caught.value.errno == errno.EISDIR
    assert caught.value.filename == str(target)
    assert repr(str(target)) in str(caught.value)  # OSError quotes it with repr()
    assert ".tmp" not in str(caught.value)
    assert no_temp_file == []
    assert _tree(tmp_path) == ["part.step"]
    assert target.is_dir()


def test_a_missing_folder_is_rejected_by_name(tmp_path: Path, no_temp_file: list[object]) -> None:
    target = tmp_path / "missing" / "part.step"

    with pytest.raises(FileNotFoundError) as caught:
        write_step(_box(), target)

    assert caught.value.errno == errno.ENOENT
    assert caught.value.filename == str(target)
    assert repr(str(target)) in str(caught.value)  # OSError quotes it with repr()
    assert ".tmp" not in str(caught.value)
    assert no_temp_file == []
    assert _tree(tmp_path) == []


def test_a_parent_that_is_a_file_is_rejected_by_name(
    tmp_path: Path, no_temp_file: list[object]
) -> None:
    parent = tmp_path / "notes.txt"
    parent.write_text("not a folder", encoding="utf-8")
    target = parent / "part.step"

    with pytest.raises(NotADirectoryError) as caught:
        write_step(_box(), target)

    assert caught.value.errno == errno.ENOTDIR
    assert caught.value.filename == str(target)
    assert repr(str(target)) in str(caught.value)  # OSError quotes it with repr()
    assert no_temp_file == []
    assert _tree(tmp_path) == ["notes.txt"]


def test_a_string_path_to_a_directory_is_rejected_by_name(
    tmp_path: Path, no_temp_file: list[object]
) -> None:
    target = tmp_path / "out"
    target.mkdir()

    with pytest.raises(IsADirectoryError) as caught:
        write_step(_box(), str(target))

    assert caught.value.filename == str(target)
    assert no_temp_file == []


def test_a_valid_target_still_writes_the_file(tmp_path: Path) -> None:
    target = tmp_path / "part.step"

    write_step(_box(), target)

    assert target.is_file()
    assert _tree(tmp_path) == ["part.step"]
