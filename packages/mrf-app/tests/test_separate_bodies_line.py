"""The line about separate bodies of ``mrf import``, ``mrf info`` and ``mrf analyze`` (#3043)."""

from collections.abc import Sequence
from pathlib import Path

import pytest
import trimesh

from mrfoundry.app import cli
from mrfoundry.app.separate_bodies_text import separate_bodies_line
from mrfoundry.geometry import SurfaceMesh, shells
from mrfoundry.geometry.surface_mesh import check_surface_mesh

type Box = tuple[tuple[float, float, float], tuple[float, float, float]]

BLOCK: Box = ((0.0, 0.0, 0.0), (100.0, 80.0, 40.0))
FRAGMENT: Box = ((130.0, 0.0, 0.0), (133.0, 3.0, 3.0))
ON_TOP: Box = ((20.0, 20.0, 40.0), (40.0, 40.0, 60.0))
SUNK: Box = ((20.0, 20.0, 30.0), (40.0, 40.0, 60.0))
VOID: Box = ((40.0, 30.0, 10.0), (50.0, 40.0, 20.0))


def _model(boxes: Sequence[Box], voids: Sequence[Box] = ()) -> trimesh.Trimesh:
    parts = [trimesh.creation.box(bounds=box) for box in boxes]
    for box in voids:
        parts.append(trimesh.creation.box(bounds=box))
        parts[-1].invert()
    model = trimesh.util.concatenate(parts)
    assert isinstance(model, trimesh.Trimesh)
    return model


def _line(boxes: Sequence[Box], voids: Sequence[Box] = ()) -> str | None:
    model = _model(boxes, voids)
    mesh = SurfaceMesh.from_arrays(model.vertices / 1000.0, model.faces)
    codes = {warning.code for warning in check_surface_mesh(mesh, source_unit="mm")}
    return separate_bodies_line(mesh, codes)


@pytest.mark.parametrize(
    ("boxes", "voids", "line"),
    [
        ([BLOCK], [], None),
        ([BLOCK], [VOID], None),
        ([BLOCK, ON_TOP], [], None),  # they touch
        ([BLOCK, SUNK], [], None),  # they overlap
        ([FRAGMENT, BLOCK], [], "separate bodies: 2, of 320 cm3 and 0.027 cm3"),
        ([BLOCK, FRAGMENT], [VOID], "separate bodies: 2, of 319 cm3 and 0.027 cm3"),
        ([BLOCK, ON_TOP, FRAGMENT], [], "separate bodies: 2, of 328 cm3 and 0.027 cm3"),
        # The overlap of 4 cm3 counts twice in the sum of 332 cm3.
        ([BLOCK, SUNK, FRAGMENT], [], "separate bodies: 2, of at most 332 cm3 and 0.027 cm3"),
    ],
)
def test_bodies_that_touch_or_overlap_count_as_one(
    boxes: list[Box], voids: list[Box], line: str | None
) -> None:
    assert _line(boxes, voids) == line


def test_with_more_than_four_only_the_largest_and_the_smallest_are_listed() -> None:
    cubes: list[Box] = [
        ((200.0 * k, 0.0, 0.0), (200.0 * k + 10.0 * k, 10.0, 10.0)) for k in range(1, 6)
    ]
    assert _line(cubes[:4]) == "separate bodies: 4, of 4 cm3, 3 cm3, 2 cm3 and 1 cm3"
    assert _line(cubes) == "separate bodies: 5, the largest of 5 cm3 and the smallest of 1 cm3"


def test_an_open_surface_has_no_line() -> None:
    model = _model([BLOCK, FRAGMENT])
    mesh = SurfaceMesh.from_arrays(model.vertices / 1000.0, model.faces[1:])
    assert separate_bodies_line(mesh, ()) is None


def test_the_three_commands_print_the_line_and_search_the_shells_no_second_time(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    searched = []
    real = shells._find_shells

    def counted(mesh: SurfaceMesh) -> shells.ShellStructure:
        searched.append(len(mesh.faces))
        return real(mesh)

    monkeypatch.setattr(shells, "_find_shells", counted)
    stl, project = tmp_path / "part.stl", tmp_path / "part.mrcast"
    cube: Box = ((130.0, 0.0, 0.0), (150.0, 20.0, 20.0))
    _model([BLOCK, cube]).export(stl)
    line = "separate bodies: 2, of 320 cm3 and 8 cm3"
    for argv in (
        ["import", str(stl), "--unit", "mm", "-o", str(project)],
        ["analyze", str(project), "--spacing-mm", "5"],
        ["info", str(project)],
    ):
        searched.clear()
        assert cli.main(argv) == cli.EXIT_OK
        captured = capsys.readouterr()
        assert captured.out.splitlines().count(line) == 1, argv
        assert "separate bodies: " not in captured.err
        assert len(searched) == 1, argv


def test_a_model_of_one_body_prints_no_line(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    stl, project = tmp_path / "part.stl", tmp_path / "part.mrcast"
    _model([BLOCK]).export(stl)
    assert cli.main(["import", str(stl), "--unit", "mm", "-o", str(project)]) == cli.EXIT_OK
    assert "separate bodies" not in capsys.readouterr().out
