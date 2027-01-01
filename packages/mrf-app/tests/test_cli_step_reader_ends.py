"""``mrf analyze``, ``mrf run`` and ``mrf mesh`` end the STEP reader once the model is read (#2914).

The reader is a process of its own that waits for a next read. The commands read one model, so
its memory is free while they calculate.
"""

import multiprocessing
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

import mrfoundry.mesh
import mrfoundry.workflow
from mrfoundry.app import cli
from mrfoundry.app.model_readers import close_idle_step_readers
from mrfoundry.cad import make_box_with_cylinder, write_step
from mrfoundry.workflow import distance_analysis


@pytest.fixture
def project(tmp_path: Path) -> Path:
    model, path = tmp_path / "part.step", tmp_path / "part.mrcast"
    write_step(make_box_with_cylinder(), model)
    assert cli.main(["import", str(model), "-o", str(path)]) == cli.EXIT_OK
    close_idle_step_readers()  # so that the command starts its own
    return path


@pytest.mark.parametrize(
    ("command", "import_module", "grid_module"),
    [
        ("analyze", distance_analysis, distance_analysis),
        ("run", distance_analysis, distance_analysis),
        ("mesh", mrfoundry.workflow, mrfoundry.mesh),
    ],
    ids=["analyze", "run", "mesh"],
)
def test_no_step_reader_is_left_when_the_grid_is_made(
    command: str,
    import_module: Any,
    grid_module: Any,
    project: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    others = {child.pid for child in multiprocessing.active_children()}

    def readers() -> int:
        return sum(child.pid not in others for child in multiprocessing.active_children())

    read_model: Callable[..., Any] = import_module.import_casting_model_from_project
    make_grid: Callable[..., Any] = grid_module.generate_voxel_grid
    after_read: list[int] = []
    at_grid: list[int] = []

    def noting_read(*args: Any, **kwargs: Any) -> Any:
        result = read_model(*args, **kwargs)
        after_read.append(readers())
        return result

    def noting_grid(*args: Any, **kwargs: Any) -> Any:
        at_grid.append(readers())
        return make_grid(*args, **kwargs)

    monkeypatch.setattr(import_module, "import_casting_model_from_project", noting_read)
    monkeypatch.setattr(grid_module, "generate_voxel_grid", noting_grid)
    assert cli.main([command, str(project), "--spacing-mm", "10"]) == cli.EXIT_OK

    assert after_read == [1]  # the check can see the reader, which has just read the model
    assert at_grid == [0]
    assert readers() == 0  # nothing after the grid has read a STEP model
