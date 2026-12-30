"""STEP files whose name is not valid UTF-8 are read and written (#1873)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.TopoDS import TopoDS_Shape

from mrfoundry.cad import StepError, read_step, shape_signature, write_step

NAME = os.fsdecode(b"pr\xff.step") if os.name != "nt" else "pr\udcff.step"


def _box() -> TopoDS_Shape:
    return BRepPrimAPI_MakeBox(0.1, 0.05, 0.02).Shape()


@pytest.fixture
def path(tmp_path: Path) -> Path:
    """A path in ``tmp_path`` whose name is not valid UTF-8; no file is there."""
    target = tmp_path / NAME
    try:
        target.write_bytes(b"")
    except (OSError, UnicodeError):
        pytest.skip("the file system does not accept a name that is not valid UTF-8")
    target.unlink()
    return target


def test_the_file_is_read_like_one_with_a_plain_name(tmp_path: Path, path: Path) -> None:
    plain = tmp_path / "plain.step"
    write_step(_box(), plain)
    path.write_bytes(plain.read_bytes())
    assert shape_signature(read_step(path)) == shape_signature(read_step(plain))


@pytest.mark.parametrize(
    "content", ["", "ISO-10303-21;\nHEADER;\nENDSEC;\nDATA;\n#1 = BOGUS(;\nENDSEC;\n"]
)
def test_a_damaged_file_is_reported_by_its_name(path: Path, content: str) -> None:
    path.write_text(content)
    with pytest.raises(StepError) as caught:
        read_step(path)
    assert str(path) in str(caught.value)


def test_the_file_is_written_and_verified(tmp_path: Path, path: Path) -> None:
    write_step(_box(), path, verify=True)
    assert [p.name for p in tmp_path.iterdir()] == [NAME]
    # The header is ASCII; the byte that is no character is U+FFFD there.
    assert rb"FILE_NAME('pr\X2\FFFD\X0\.step'" in path.read_bytes()
