"""The line about separate bodies of ``mrf import``, ``mrf info`` and ``mrf analyze`` (#3043)."""

from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

import pytest
import trimesh

from mrfoundry.app import cli
from mrfoundry.app.separate_bodies_text import separate_bodies_line
from mrfoundry.geometry import SurfaceMesh, shells
from mrfoundry.geometry.surface_mesh import check_surface_mesh
from mrfoundry.project import ProvenanceStep

type Box = tuple[tuple[float, float, float], tuple[float, float, float]]

BLOCK: Box = ((0.0, 0.0, 0.0), (100.0, 80.0, 40.0))
FRAGMENT: Box = ((130.0, 0.0, 0.0), (133.0, 3.0, 3.0))
ON_TOP: Box = ((20.0, 20.0, 40.0), (40.0, 40.0, 60.0))
SUNK: Box = ((20.0, 20.0, 30.0), (40.0, 40.0, 60.0))
CROSSED: tuple[Box, Box] = (
    ((130.0, 0.0, 0.0), (140.0, 10.0, 10.0)),
    ((135.0, 0.0, 0.0), (145.0, 10.0, 10.0)),
)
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
        # Only the body whose parts overlap has a limit, the hollow one has its volume.
        (
            [BLOCK, *CROSSED],
            [VOID],
            "separate bodies: 2, of 319 cm3 and at most 2 cm3",
        ),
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


def test_limits_do_not_name_the_wrong_body_as_the_largest() -> None:
    # Four bars of 10 cm3, and two cubes of 8 cm3 that nearly coincide: together 8.4 cm3.
    bars: list[Box] = [((0.0, 50.0 * k, 0.0), (100.0, 50.0 * k + 10.0, 10.0)) for k in range(4)]
    cubes: list[Box] = [((200.0 + x, 0.0, 0.0), (220.0 + x, 20.0, 20.0)) for x in (0.0, 1.0)]
    assert _line(bars + cubes) == (
        "separate bodies: 5, the largest of at most 16 cm3 and the smallest of at most 10 cm3"
    )


@pytest.mark.parametrize(
    ("deflection_m", "line"),
    [
        (None, "separate bodies: 2, of 320 cm3 and 8 cm3"),
        (0.000005, "separate bodies: 2, of 320 cm3 and 8 cm3"),
        (0.00002, None),
    ],
)
def test_a_gap_within_the_tessellation_error_of_a_step_file_does_not_separate(
    deflection_m: float | None, line: str | None
) -> None:
    # A gap of 0.01 mm between two bodies that touch in CAD (issue #2673).
    model = _model([BLOCK, ((20.0, 20.0, 40.01), (40.0, 40.0, 60.01))])
    mesh = SurfaceMesh.from_arrays(model.vertices / 1000.0, model.faces)
    if deflection_m is not None:
        step = ProvenanceStep(
            name="import",
            timestamp=datetime(2026, 1, 1, tzinfo=UTC),
            parameters={"reader_linear_deflection_m": deflection_m},
        )
        mesh = mesh.with_import("mm", step)
    assert separate_bodies_line(mesh, ()) == line


def test_the_overlaps_are_searched_once(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = []
    real = shells._overlapping_shells

    def counted(mesh: SurfaceMesh, structure: shells.ShellStructure) -> tuple[int, ...]:
        calls.append(len(structure.shells))
        return real(mesh, structure)

    monkeypatch.setattr(shells, "_overlapping_shells", counted)
    assert _line([BLOCK, SUNK, FRAGMENT]) is not None
    assert calls == [3]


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
