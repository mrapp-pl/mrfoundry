"""Reproducibility of solids: rebuilding or exporting a solid must not change it (M1)."""

import math
from collections.abc import Callable
from pathlib import Path

import pytest
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.TopoDS import TopoDS_Shape

from mrfoundry.cad import (
    ShapeSignature,
    StepSchema,
    fuse_with_casting,
    make_box_with_cylinder,
    make_cylindrical_riser,
    read_step,
    shape_signature,
    write_step,
)

# Acceptance tolerance of the riser CAD spike (same as REL_TOL in test_solids.py): +-0.1 %.
REL_TOL = 1e-3
# Two builds of the same solid run the same OCCT code on the same input.
REBUILD_REL_TOL = 1e-9


def _riser() -> TopoDS_Shape:
    return make_cylindrical_riser(0.08, 0.12, 0.05, 0.02, (0.0, 0.0, 0.0), (0.0, 0.0, 1.0))


def _box_with_cylinder() -> TopoDS_Shape:
    return make_box_with_cylinder((0.1, 0.08, 0.05), 0.04, 0.04)


def _casting_with_riser() -> TopoDS_Shape:
    casting = BRepPrimAPI_MakeBox(0.2, 0.15, 0.1).Shape()
    riser = make_cylindrical_riser(0.06, 0.09, 0.04, 0.015, (0.1, 0.075, 0.1), (0.0, 0.0, 1.0))
    return fuse_with_casting(casting, riser)


BUILDERS: dict[str, Callable[[], TopoDS_Shape]] = {
    "riser": _riser,
    "box_with_cylinder": _box_with_cylinder,
    "casting_with_riser": _casting_with_riser,
}


def _counts(signature: ShapeSignature) -> tuple[int, int, int, int, int]:
    return (
        signature.solids,
        signature.shells,
        signature.faces,
        signature.edges,
        signature.vertices,
    )


@pytest.mark.parametrize("name", BUILDERS)
def test_building_twice_gives_same_signature(name: str) -> None:
    first = shape_signature(BUILDERS[name]())
    second = shape_signature(BUILDERS[name]())

    assert _counts(first) == _counts(second)
    assert second.volume_m3 == pytest.approx(first.volume_m3, rel=REBUILD_REL_TOL)
    assert second.area_m2 == pytest.approx(first.area_m2, rel=REBUILD_REL_TOL)


@pytest.mark.parametrize("schema", ["AP214", "AP242"])
@pytest.mark.parametrize("name", BUILDERS)
def test_step_round_trip_preserves_signature(name: str, schema: StepSchema, tmp_path: Path) -> None:
    original = shape_signature(BUILDERS[name]())
    path = tmp_path / f"{name}.step"

    write_step(BUILDERS[name](), path, schema)
    restored = shape_signature(read_step(path))

    assert restored.solids == original.solids
    assert restored.shells == original.shells
    assert restored.faces == original.faces
    assert restored.edges == original.edges
    assert restored.vertices == original.vertices
    assert restored.volume_m3 == pytest.approx(original.volume_m3, rel=REL_TOL)
    assert restored.area_m2 == pytest.approx(original.area_m2, rel=REL_TOL)


# Expected (solids, shells, faces, edges, vertices) of each builder, derived from geometry.
# Counts are of unique sub-shapes, so an edge shared by two faces counts once. OCCT models a
# full cylinder side as one face bounded by two circles and one seam edge; the seam occurs
# twice in the face's wire but is one edge, so each cylinder side adds exactly one seam edge
# on top of the textbook circles. Each circle has a single vertex, at the end of the seam.
# Every shape is one closed shell, hence 1 solid and 1 shell. Each count satisfies the
# Euler-Poincare relation V - E + F - R = 2, where R is the number of inner loops (a face
# with a hole, or an annulus).
EXPECTED_TOPOLOGY: dict[str, tuple[int, int, int, int, int]] = {
    # Neck cylinder (d = 0.05 m) under a wider body cylinder (d = 0.08 m), fused.
    # Faces (5): neck bottom disc, neck side, body bottom annulus, body side, body top disc.
    # Edges (6): 4 circles (neck bottom, neck top = annulus inner circle, body bottom outer,
    # body top) and 2 seams (one per cylinder side).
    # Vertices (4): one per circle. Euler: 4 - 6 + 5 - 1 (annulus) = 2.
    "riser": (1, 1, 5, 6, 4),
    # Box with a cylinder on its top face (see test_box_with_cylinder_regression_record).
    # Faces (8): 5 plain box faces, the top face with a circular hole, cylinder side, cap.
    # Edges (15): 12 box edges, junction circle, cylinder top circle, cylinder seam.
    # Vertices (10): 8 box corners and one per circle. Euler: 10 - 15 + 8 - 1 = 2.
    "box_with_cylinder": (1, 1, 8, 15, 10),
    # Box with a riser (neck d = 0.04 m, body d = 0.06 m) on its top face. The neck bottom
    # disc coincides with the part of the box top it covers and disappears in the union.
    # Faces (10): 5 plain box faces, box top with a hole, neck side, body bottom annulus,
    # body side, body top disc.
    # Edges (18): 12 box edges, 4 circles (box-neck junction, neck top, body bottom outer,
    # body top) and 2 seams. Vertices (12): 8 box corners and one per circle.
    # Euler: 12 - 18 + 10 - 2 (hole and annulus) = 2.
    "casting_with_riser": (1, 1, 10, 18, 12),
}
# Inner loops R of the Euler-Poincare relation above, per shape.
INNER_LOOPS = {"riser": 1, "box_with_cylinder": 1, "casting_with_riser": 2}


@pytest.mark.parametrize("name", BUILDERS)
def test_topology_counts_match_geometry(name: str) -> None:
    """Pin the exact counts: a wrong face, edge or vertex count must fail this test."""
    solids, shells, faces, edges, vertices = EXPECTED_TOPOLOGY[name]

    # The expected counts must be self-consistent before they are compared with OCCT.
    assert vertices - edges + faces - INNER_LOOPS[name] == 2 * solids
    assert _counts(shape_signature(BUILDERS[name]())) == (solids, shells, faces, edges, vertices)


def test_box_with_cylinder_regression_record() -> None:
    """The box-with-cylinder spike solid keeps its topology and its analytic measures.

    The expected counts were obtained by running, in the repository root::

        uv run python -c "from mrfoundry.cad import *; \
print(shape_signature(make_box_with_cylinder()))"

    which printed ``ShapeSignature(volume_m3=0.0004502654824574367,
    area_m2=0.03902654824574367, solids=1, shells=1, faces=8, edges=15, vertices=10)``
    (OCP from uv.lock). Faces: 6 box faces (the top one with a circular hole), the
    cylinder side and the cylinder top. Volume and area are compared with the closed-form
    values, not with the printed numbers.
    """
    size_x, size_y, size_z = 0.1, 0.08, 0.05
    diameter, height = 0.04, 0.04
    signature = shape_signature(make_box_with_cylinder((size_x, size_y, size_z), diameter, height))

    assert _counts(signature) == (1, 1, 8, 15, 10)
    top_disc_m2 = math.pi * diameter**2 / 4.0
    expected_volume = size_x * size_y * size_z + top_disc_m2 * height
    # The cylinder top disc has the area of the box-top disc it covers, so only its side adds.
    expected_area = (
        2.0 * (size_x * size_y + size_x * size_z + size_y * size_z) + math.pi * diameter * height
    )
    assert signature.volume_m3 == pytest.approx(expected_volume, rel=REBUILD_REL_TOL)
    assert signature.area_m2 == pytest.approx(expected_area, rel=REBUILD_REL_TOL)
