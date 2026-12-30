"""A model named ``..stl`` is stored the same way on every Python version (#1864).

From Python 3.14 on, ``pathlib`` ignores all leading dots of a name when it looks for the
suffix. Every test here runs twice: with ``pathlib`` as installed, and with the rules of
Python 3.14 patched in, so that code which reads ``PurePath.suffix`` or ``stem`` fails here on
Python 3.13 too.
"""

from datetime import UTC, datetime
from pathlib import Path, PurePath

import pytest
import trimesh

from mrfoundry.geometry.model_readers import ReaderRegistry, StlReader
from mrfoundry.project import load_project
from mrfoundry.workflow import (
    create_project_from_import,
    import_casting_model,
    import_casting_model_from_project,
)
from mrfoundry.workflow.model_import import _safe_file_name

NOW = datetime(2026, 12, 23, 9, 0, tzinfo=UTC)
STL_ONLY = ReaderRegistry([StlReader()])


def _suffix_on_3_14(path: PurePath) -> str:
    """The suffix as Python 3.14 documents it: leading dots are ignored."""
    _, dot, last = path.name.lstrip(".").rpartition(".")
    return dot + last if dot else ""


@pytest.fixture(params=["as installed", "as on 3.14"], autouse=True)
def pathlib_rules(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    if request.param == "as on 3.14":
        monkeypatch.setattr(PurePath, "suffix", property(_suffix_on_3_14))
        monkeypatch.setattr(
            PurePath, "stem", property(lambda path: path.name.removesuffix(_suffix_on_3_14(path)))
        )


@pytest.mark.parametrize(
    ("name", "safe"),
    [
        ("..stl", "casting_model.stl"),
        ("...STEP", "casting_model.STEP"),
        ("..a.stl", "a.stl"),
        ("dir/..stl", "casting_model.stl"),
        (".stl", "stl"),  # just the suffix is a name
        ("part.stl.", "part.stl"),
        ("part.stl", "part.stl"),
    ],
)
def test_the_safe_name_keeps_the_suffix(name: str, safe: str) -> None:
    assert _safe_file_name(name) == safe


def test_a_project_of_a_model_with_leading_dots_reads_its_model_again(tmp_path: Path) -> None:
    source = tmp_path / "..stl"
    trimesh.creation.box(extents=[10.0, 10.0, 10.0]).export(source, file_type="stl")
    path = tmp_path / "box.mrcast"

    result = import_casting_model(source, "mm", registry=STL_ONLY, now=NOW)
    project = create_project_from_import(result, path, now=NOW)

    assert project.name == "."  # the stem of the file name
    assert project.casting_model is not None
    assert project.casting_model.path == "input/casting_model.stl"
    again = import_casting_model_from_project(load_project(path), STL_ONLY, now=NOW)
    assert again.sha256 == result.sha256
