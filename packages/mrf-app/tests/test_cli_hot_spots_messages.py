"""Messages of ``mrf hot-spots`` for cases that ``test_cli_hot_spots.py`` does not reach (#2656).

The models are fictitious: cubes of 40 mm, alone or joined by a thin bar.
"""

import io
from pathlib import Path

import pytest

from mrfoundry.app import cli
from mrfoundry.app.cli_hot_spots import _print_convergence_cost
from mrfoundry.app.hot_spot_cost import convergence_check_cost
from mrfoundry.geometry.t0 import boxes_union_mesh

Box = tuple[tuple[float, float, float], tuple[float, float, float]]

_CUBE: Box = ((0.0, 0.0, 0.0), (0.04, 0.04, 0.04))
_FAR_CUBE: Box = ((0.08, 0.0, 0.0), (0.12, 0.04, 0.04))
# No voxel center of the 4 mm grid lies in this bar of 1.5 mm, but one row of the 2 mm grid does.
_THIN_BAR: Box = ((0.04, 0.0162, 0.0162), (0.08, 0.0177, 0.0177))


def _analyzed(folder: Path, boxes: list[Box], *options: str) -> Path:
    stl, project = folder / "part.stl", folder / "part.mrcast"
    boxes_union_mesh(boxes).export(stl, file_type="stl")
    assert cli.main(["import", str(stl), "--unit", "m", "-o", str(project)]) == cli.EXIT_OK
    assert cli.main(["analyze", str(project), "--spacing-mm", "4", *options]) == cli.EXIT_OK
    return project


def test_a_chosen_analysis_without_a_distance_field_is_an_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    project = _analyzed(tmp_path, [_CUBE])
    assert cli.main(["analyze", str(project), "--spacing-mm", "4", "--no-field"]) == cli.EXIT_OK
    capsys.readouterr()
    assert cli.main(["hot-spots", str(project), "--analysis", "2"]) == cli.EXIT_ERROR
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == (
        "error: analysis 2 stored no distance field (it was run with --no-field)\n"
    )


@pytest.mark.parametrize(
    ("inside_voxels", "size", "memory", "note"),
    [
        (
            2_000_000,
            "16 000 000 inside voxels (2 000 000 at h times 8)",
            "1.5 GiB",
            "sizes like this were measured only on a plain block; shapes with many maxima need "
            "more time and memory",
        ),
        (
            4_000_000,
            "32 000 000 inside voxels and 32 000 000 cells in the box around the solid "
            "(4 000 000 and 4 000 000 at h, times 8)",
            "3.0 GiB",
            "the size is outside the measured sizes, so these figures are an extrapolation",
        ),
    ],
    ids=["only_block_measured", "not_measured"],
)
def test_the_cost_note_says_when_the_size_was_not_measured_on_every_shape(
    inside_voxels: int, size: str, memory: str, note: str
) -> None:
    err = io.StringIO()
    _print_convergence_cost(convergence_check_cost(inside_voxels, cells_at_h=inside_voxels), err)
    assert err.getvalue() == (
        f"note: the convergence check at h/2 runs on about {size}; the whole check took about "
        "5.0 to 41.4 s on the measurement computer for shapes with few triangles and 1 million "
        "inside voxels or more at h; a model with many triangles can take longer, even with "
        f"fewer voxels; memory estimate about {memory}, from the cells of the box and the "
        f"inside voxels at h; {note}; each figure comes from one computer only and is a "
        "rough guide: a slower computer takes longer\n"
    )


@pytest.mark.parametrize(
    ("inside_voxels", "cells", "size"),
    [
        (625_000, 2_499_999, "5 000 000 inside voxels (625 000 at h times 8)"),
        (
            126_440,
            3_486_000,
            "27 888 000 cells in the box around the solid (3 486 000 at h times 8)",
        ),
        (
            625_000,
            2_500_000,
            "5 000 000 inside voxels and 20 000 000 cells in the box around the solid (625 000 "
            "and 2 500 000 at h, times 8)",
        ),
    ],
    ids=["metal", "box", "both"],
)
def test_the_cost_note_names_the_size_that_caused_it(
    inside_voxels: int, cells: int, size: str
) -> None:
    err = io.StringIO()
    _print_convergence_cost(convergence_check_cost(inside_voxels, cells_at_h=cells), err)
    assert err.getvalue().startswith(
        f"note: the convergence check at h/2 runs on about {size}; the whole check took about "
    )


def test_a_zone_that_no_riser_feeds_is_printed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    project = _analyzed(tmp_path, [_CUBE, _FAR_CUBE])
    capsys.readouterr()
    assert cli.main(["hot-spots", str(project), "--riser-zone", "1"]) == cli.EXIT_OK
    assert capsys.readouterr().out.splitlines()[-3:] == [
        "feeding routes: riser zones 1",
        "route: zone 2 unfed",
        "unfed zones: 2",
    ]


def test_a_zone_that_is_fed_on_one_grid_only_is_printed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    project = _analyzed(tmp_path, [_CUBE, _FAR_CUBE, _THIN_BAR])
    capsys.readouterr()
    args = ["hot-spots", str(project), "--convergence", "--riser-zone", "1"]
    assert cli.main(args) == cli.EXIT_OK
    assert capsys.readouterr().out.splitlines()[-4:] == [
        "route: zone 2 unfed",
        "unfed zones: 2",
        "route match: zone 2 at h = zone 2 at h/2: unfed at h, fed at h/2",
        "route result: not converged: the feeding depends on the grid (zones: 2)",
    ]
