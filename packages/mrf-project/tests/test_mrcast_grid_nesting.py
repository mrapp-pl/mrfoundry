"""A grid that the models accept must save and load back unchanged (#1408).

Pydantic validates a ``JsonValue`` nested one level deeper than its JSON serializer writes.
Without a check, such a grid validated and loaded, but ``save_project`` failed with
``PydanticSerializationError``, which is not a :class:`ProjectFileError`. The models now
reject a grid nested deeper than ``_MAX_GRID_NESTING``. The last tests check the serializer
depth against the installed pydantic, so an upgrade that changes it fails here.

The limit is the same on every platform (#1622): pydantic-core serializes 253 levels on
Linux and macOS but only 97 on Windows, so a deeper grid saved on one platform would be
reported as damaged on another.
"""

import json
import zipfile
from collections.abc import Callable
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError
from pydantic_core import PydanticSerializationError

from mrfoundry.project import (
    AnalysisInputRef,
    AnalysisRecord,
    CorruptedProjectError,
    Project,
    load_project,
    load_project_bytes,
    save_project,
)
from mrfoundry.project.models import _MAX_GRID_NESTING, _SERIALIZER_NESTING

NOW = datetime(2026, 1, 1, tzinfo=UTC)


def _in_lists(levels: int, inner: Any = 1) -> Any:
    value = inner
    for _ in range(levels):
        value = [value]
    return value


def _in_dicts(levels: int, inner: Any = 1) -> Any:
    value = inner
    for _ in range(levels):
        value = {"k": value}
    return value


def _mixed(levels: int) -> Any:
    # Half dicts inside half lists, next to a shallow sibling.
    return [0, _in_lists(levels // 2 - 1, _in_dicts(levels - levels // 2))]


def _empty_list_innermost(levels: int) -> Any:
    # An empty list adds no level for its (missing) items.
    return _in_lists(levels, [])


NESTINGS: dict[str, Callable[[int], Any]] = {
    "list": _in_lists,
    "dict": _in_dicts,
    "mixed": _mixed,
    "empty-list": _empty_list_innermost,
}


def _analysis(grid: dict[str, Any]) -> AnalysisRecord:
    return AnalysisRecord(
        name="a",
        version="1",
        created_at=NOW,
        input_model=AnalysisInputRef(
            path="input/part.stl", sha256="0" * 64, source_unit="mm", scale_to_m=0.001
        ),
        grid=grid,
        spacing_m=(0.001, 0.001, 0.001),
        max_distance_m=0.0,
        min_voxels_across_wall=1.0,
    )


def _project(analysis: AnalysisRecord) -> Project:
    return Project(name="p", created_at=NOW, modified_at=NOW, analyses=[analysis])


@pytest.mark.parametrize("nest", NESTINGS.values(), ids=NESTINGS.keys())
def test_the_deepest_accepted_grid_round_trips(nest: Callable[[int], Any], tmp_path: Path) -> None:
    project = _project(_analysis({"shape": [1, 2, 3], "x": nest(_MAX_GRID_NESTING)}))
    path = tmp_path / "p.mrcast"
    save_project(project, path, {})
    assert load_project(path).project == project


@pytest.mark.parametrize("nest", NESTINGS.values(), ids=NESTINGS.keys())
def test_a_grid_one_level_deeper_is_rejected(nest: Callable[[int], Any]) -> None:
    with pytest.raises(ValidationError, match="nested too deeply") as caught:
        _analysis({"shape": [1, 2, 3], "x": nest(_MAX_GRID_NESTING + 1)})
    assert caught.value.errors()[0]["type"] == "value_error"


def test_a_file_with_a_grid_one_level_deeper_is_damaged(tmp_path: Path) -> None:
    path = tmp_path / "p.mrcast"
    save_project(_project(_analysis({"x": 0})), path, {})
    buffer = BytesIO()
    with zipfile.ZipFile(path) as source, zipfile.ZipFile(buffer, "w") as target:
        for info in source.infolist():
            data = source.read(info)
            if info.filename == "project.json":
                document = json.loads(data)
                document["analyses"][0]["grid"]["x"] = _in_lists(_MAX_GRID_NESTING + 1)
                data = json.dumps(document).encode("utf-8")
            target.writestr(info, data)
    with pytest.raises(CorruptedProjectError, match="nested too deeply"):
        load_project_bytes(buffer.getvalue(), name=path)


@pytest.mark.parametrize("nest", NESTINGS.values(), ids=NESTINGS.keys())
def test_a_grid_nested_98_levels_is_rejected_on_every_platform(
    nest: Callable[[int], Any],
) -> None:
    # 97 levels is what pydantic-core serializes on Windows; a deeper grid saved on Linux
    # or macOS could not be opened there.
    with pytest.raises(ValidationError, match="nested too deeply"):
        _analysis({"x": nest(98)})


def test_a_grid_nested_97_levels_is_accepted_on_every_platform() -> None:
    _analysis({"x": _in_lists(97)})


# --- the serializer depth against the installed pydantic --------------------------------------------


def _unchecked_project(levels: int) -> Project:
    """A project whose grid nests ``levels`` deep, built without the models' checks."""
    analysis = _analysis({}).model_copy(update={"grid": {"x": _in_lists(levels)}})
    return _project(_analysis({})).model_copy(update={"analyses": [analysis]})


def test_pydantic_serializes_the_limit() -> None:
    _unchecked_project(_SERIALIZER_NESTING).model_dump_json()


def test_the_limit_is_not_deeper_than_pydantic_serializes() -> None:
    assert _MAX_GRID_NESTING <= _SERIALIZER_NESTING


def test_pydantic_does_not_serialize_one_level_more() -> None:
    # If this fails, pydantic writes deeper values now: change the offset in
    # _SERIALIZER_NESTING.
    with pytest.raises(PydanticSerializationError, match="depth"):
        _unchecked_project(_SERIALIZER_NESTING + 1).model_dump_json()
