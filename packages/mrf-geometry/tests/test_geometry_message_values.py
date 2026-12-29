"""A value outside its limit never reads as the limit in a geometry message (issue #1765)."""

import math

import pytest

from mrfoundry.geometry import t0
from mrfoundry.geometry.surface_mesh import (
    PLAUSIBLE_DIAGONAL_RANGE_M,
    ImportWarningCode,
    SurfaceMesh,
    check_surface_mesh,
)

# trimesh merges vertices as 64-bit integers of coordinate / 1e-8 m.
MERGE_REACH_M = 2.0**63 / 1e8


def _box(diagonal_m: float) -> SurfaceMesh:
    side_m = diagonal_m / math.sqrt(3.0)
    mesh = t0.boxes_union_mesh([((0.0, 0.0, 0.0), (side_m, side_m, side_m))])
    return SurfaceMesh.from_arrays(mesh.vertices, mesh.faces, merge_vertices=False)


@pytest.mark.parametrize(
    ("diagonal_m", "text"),
    [
        (12.0, "12000"),
        (1983.4312, "1983430"),  # a model in millimeters read in meters
        (999.9997, "1000000"),
        (10.0000004, "10000.0004"),
        (0.0005, "0.5"),
        (0.0009999999, "0.9999999"),
    ],
)
def test_an_implausible_diagonal_reads_outside_the_plausible_range(
    diagonal_m: float, text: str
) -> None:
    (warning,) = check_surface_mesh(_box(diagonal_m), source_unit="m")
    assert warning.code is ImportWarningCode.IMPLAUSIBLE_SIZE
    assert (
        f"diagonal is {text} mm when read in 'm', outside the plausible range 1 mm to 10000 mm;"
        in warning.message
    )


def test_the_plausible_range_in_the_message_is_the_one_checked() -> None:
    assert (PLAUSIBLE_DIAGONAL_RANGE_M.min, PLAUSIBLE_DIAGONAL_RANGE_M.max) == (0.001, 10.0)


@pytest.mark.parametrize(
    ("far_m", "texts"),
    [
        (1e12, ("1e+12", "9.22e+10")),
        (9.2234e10, ("9.223e+10", "9.22e+10")),
        # A coordinate on the limit is too far already.
        (MERGE_REACH_M, ("9.22e+10", "9.22e+10")),
    ],
)
def test_a_face_beyond_the_vertex_merge_reads_at_or_beyond_its_limit(
    far_m: float, texts: tuple[str, str]
) -> None:
    with pytest.raises(ValueError, match="from the origin") as error:
        t0.boxes_union_mesh([((0.0, 0.0, 0.0), (far_m, 1.0, 1.0))])
    assert f"lies {texts[0]} m from the origin, at or beyond the {texts[1]} m limit" in str(
        error.value
    )
