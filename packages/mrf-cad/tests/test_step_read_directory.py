"""``read_step`` says a directory is a directory, not a missing file (#796)."""

from __future__ import annotations

import errno
import os
from collections.abc import Callable
from pathlib import Path

import pytest
from OCP.TopoDS import TopoDS_Shape

from mrfoundry.cad import StepReader, read_step, read_step_with_unit
from mrfoundry.geometry.model_readers import ModelImportError

READERS: list[Callable[[Path], object]] = [read_step, read_step_with_unit]


def _link_to_directory(tmp_path: Path) -> Path:
    target = tmp_path / "folder"
    target.mkdir()
    link = tmp_path / "link.step"
    try:
        os.symlink(target, link, target_is_directory=True)
    except OSError as error:  # for example Windows without the symlink privilege
        pytest.skip(f"cannot create a symbolic link: {error}")
    return link


@pytest.mark.parametrize("reader", READERS, ids=["read_step", "read_step_with_unit"])
def test_a_directory_is_reported_as_a_directory(
    tmp_path: Path, reader: Callable[[Path], TopoDS_Shape]
) -> None:
    directory = tmp_path / "m.step"
    directory.mkdir()

    with pytest.raises(IsADirectoryError, match="directory") as caught:
        reader(directory)

    assert caught.value.errno == errno.EISDIR
    assert caught.value.filename == str(directory)
    # str() of an OSError shows the filename as its repr (doubled backslashes on Windows).
    assert repr(str(directory)) in str(caught.value)


@pytest.mark.parametrize("reader", READERS, ids=["read_step", "read_step_with_unit"])
def test_a_link_to_a_directory_is_reported_as_a_directory(
    tmp_path: Path, reader: Callable[[Path], TopoDS_Shape]
) -> None:
    link = _link_to_directory(tmp_path)

    with pytest.raises(IsADirectoryError) as caught:
        reader(link)

    assert caught.value.filename == str(link)


def test_a_string_path_to_a_directory_names_it(tmp_path: Path) -> None:
    directory = tmp_path / "m.step"
    directory.mkdir()

    with pytest.raises(IsADirectoryError) as caught:
        read_step(str(directory))

    assert caught.value.filename == str(directory)


@pytest.mark.parametrize("reader", READERS, ids=["read_step", "read_step_with_unit"])
def test_a_missing_file_is_still_not_found(
    tmp_path: Path, reader: Callable[[Path], TopoDS_Shape]
) -> None:
    with pytest.raises(FileNotFoundError, match="not found"):
        reader(tmp_path / "missing.step")


def test_the_step_reader_keeps_its_model_import_error(tmp_path: Path) -> None:
    directory = tmp_path / "m.step"
    directory.mkdir()

    with pytest.raises(ModelImportError, match="directory") as caught:
        StepReader().read(directory, None)

    assert isinstance(caught.value.__cause__, IsADirectoryError)
