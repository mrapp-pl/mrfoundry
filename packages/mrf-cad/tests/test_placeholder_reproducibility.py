"""Reproducibility of the PLACEHOLDER solids T1 and T4: rebuild, STEP round trip, topology.

Same checks as ``test_reproducibility.py`` (M1: volume, area, number of faces), for the
placeholder parts of ``mrfoundry.cad.placeholder_parts``. These are placeholders, not the real
parts; nothing here is a validation result. The expected numbers follow from the
``PLACEHOLDER_*`` constants, which are imported, not copied.
"""

import math
from collections.abc import Callable
from pathlib import Path

import pytest
from OCP.TopoDS import TopoDS_Shape

from mrfoundry.cad import (
    ShapeSignature,
    StepSchema,
    read_step,
    shape_signature,
    write_step,
)
from mrfoundry.cad.placeholder_parts import (
    PLACEHOLDER_NAMES,
    PLACEHOLDER_T1_HUB_HEIGHT_MM,
    PLACEHOLDER_T4_RIB_HEIGHT_MM,
    PLACEHOLDER_T4_RIB_THICKNESS_MM,
    PLACEHOLDER_T4_RIBS_ACROSS,
    PLACEHOLDER_T4_RIBS_ALONG,
    T1_DISC_DIAMETER_MM,
    T1_DISC_THICKNESS_MM,
    T1_HUB_DIAMETER_MM,
    T4_PLATE_LENGTH_MM,
    T4_PLATE_THICKNESS_MM,
    T4_PLATE_WIDTH_MM,
    make_placeholder_solid,
    t1_placeholder_volume_m3,
    t4_placeholder_volume_m3,
)
from mrfoundry.core.units import mm_to_m

# Same tolerances as test_reproducibility.py.
REL_TOL = 1e-3
REBUILD_REL_TOL = 1e-9


def _build(name: str) -> Callable[[], TopoDS_Shape]:
    return lambda: make_placeholder_solid(name)


def _counts(signature: ShapeSignature) -> tuple[int, int, int, int, int]:
    return (
        signature.solids,
        signature.shells,
        signature.faces,
        signature.edges,
        signature.vertices,
    )


@pytest.mark.parametrize("name", PLACEHOLDER_NAMES)
def test_building_twice_gives_same_signature(name: str) -> None:
    first = shape_signature(_build(name)())
    second = shape_signature(_build(name)())

    assert _counts(first) == _counts(second)
    assert second.volume_m3 == pytest.approx(first.volume_m3, rel=REBUILD_REL_TOL)
    assert second.area_m2 == pytest.approx(first.area_m2, rel=REBUILD_REL_TOL)


@pytest.mark.parametrize("schema", ["AP214", "AP242"])
@pytest.mark.parametrize("name", PLACEHOLDER_NAMES)
def test_step_round_trip_preserves_signature(name: str, schema: StepSchema, tmp_path: Path) -> None:
    original = shape_signature(_build(name)())
    path = tmp_path / f"{name}_placeholder.step"

    write_step(_build(name)(), path, schema)
    restored = shape_signature(read_step(path))

    assert _counts(restored) == _counts(original)
    assert restored.volume_m3 == pytest.approx(original.volume_m3, rel=REL_TOL)
    assert restored.area_m2 == pytest.approx(original.area_m2, rel=REL_TOL)


# Expected (solids, shells, faces, edges, vertices), derived from the geometry. Counts are of
# unique sub-shapes. A full cylinder side is one face with one seam edge, and each circle has
# one vertex. Every shape is one closed shell. Euler-Poincare: V - E + F - R = 2, with R the
# number of inner loops (a face with a hole, or an annulus).
EXPECTED_TOPOLOGY: dict[str, tuple[int, int, int, int, int]] = {
    # T1: hub cylinder on a disc cylinder, fused.
    # Faces (5): disc bottom, disc side, disc top annulus, hub side, hub top.
    # Edges (6): 4 circles (disc bottom, disc top = annulus outer, hub bottom = annulus
    # inner, hub top) and 2 seams. Vertices (4): one per circle. Euler: 4 - 6 + 5 - 1 = 2.
    "t1": (1, 1, 5, 6, 4),
    # T4: plate with 2 ribs along x and 3 across y (ribs run the full length or width and
    # cross each other), 12 plan cells = (2 + 1) * (3 + 1). Coplanar faces are merged.
    # Faces (52): plate bottom 1; plate top is split by the ribs into 12 cell faces; 4 end
    # faces (plate end plus the rib ends, one planar face each); rib top 1 (one face, a grid);
    # rib side faces 34 = along ribs 2 * 2 sides * 4 segments (cut by the 3 across ribs)
    # + across ribs 3 * 2 sides * 3 segments (cut by the 2 along ribs).
    # 1 + 12 + 4 + 1 + 34 = 52.
    # Vertices (96): plate bottom corners 4; cell corners at plate-top level 12 * 4 = 48;
    # rib-top level 44 = 48 cell corners minus the 4 plate corners, which have no rib.
    # 4 + 48 + 44 = 96.
    # Edges (144): bottom 4 + plate corner verticals 4 + cell edges at plate-top level 48
    # + rib verticals 44 + rib-top outer boundary 36 (44 vertices minus 8 on holes) + rib-top
    # hole boundaries 2 holes * 4 = 8. 4 + 4 + 48 + 44 + 36 + 8 = 144.
    # R = 2: only the 2 cells not touching the plate edge (2 middle columns, 1 middle row)
    # are enclosed by ribs and are holes of the rib-top face.
    # Euler: 96 - 144 + 52 - 2 = 2.
    "t4": (1, 1, 52, 144, 96),
}
# Inner loops R of the Euler-Poincare relation above, per shape.
INNER_LOOPS = {"t1": 1, "t4": 2}


@pytest.mark.parametrize("name", PLACEHOLDER_NAMES)
def test_topology_counts_match_geometry(name: str) -> None:
    """Pin the exact counts: a wrong face, edge or vertex count must fail this test."""
    solids, shells, faces, edges, vertices = EXPECTED_TOPOLOGY[name]

    # The expected counts must be self-consistent before they are compared with OCCT.
    assert vertices - edges + faces - INNER_LOOPS[name] == 2 * solids
    assert _counts(shape_signature(_build(name)())) == (solids, shells, faces, edges, vertices)


def test_t4_rib_counts_match_the_topology_derivation() -> None:
    """The face derivation above assumes 2 along and 3 across ribs; fail if constants change."""
    assert (PLACEHOLDER_T4_RIBS_ALONG, PLACEHOLDER_T4_RIBS_ACROSS) == (2, 3)


def test_t1_measures_match_closed_form() -> None:
    signature = shape_signature(make_placeholder_solid("t1"))
    disc_r = mm_to_m(T1_DISC_DIAMETER_MM) / 2.0
    hub_r = mm_to_m(T1_HUB_DIAMETER_MM) / 2.0
    disc_h = mm_to_m(T1_DISC_THICKNESS_MM)
    hub_h = mm_to_m(PLACEHOLDER_T1_HUB_HEIGHT_MM)
    # Disc bottom + disc top annulus + hub top = 2 pi R^2; plus the two sides.
    expected_area = 2.0 * math.pi * disc_r**2 + 2.0 * math.pi * disc_r * disc_h
    expected_area += 2.0 * math.pi * hub_r * hub_h

    assert signature.volume_m3 == pytest.approx(t1_placeholder_volume_m3(), rel=REBUILD_REL_TOL)
    assert signature.area_m2 == pytest.approx(expected_area, rel=REBUILD_REL_TOL)


def test_t4_measures_match_closed_form() -> None:
    signature = shape_signature(make_placeholder_solid("t4"))
    length = mm_to_m(T4_PLATE_LENGTH_MM)
    width = mm_to_m(T4_PLATE_WIDTH_MM)
    base = mm_to_m(T4_PLATE_THICKNESS_MM)
    rib_t = mm_to_m(PLACEHOLDER_T4_RIB_THICKNESS_MM)
    rib_h = mm_to_m(PLACEHOLDER_T4_RIB_HEIGHT_MM)
    n_along, n_across = PLACEHOLDER_T4_RIBS_ALONG, PLACEHOLDER_T4_RIBS_ACROSS
    # Plate bottom, plus exactly one upward face over every plan point (plate top or rib
    # top), plus the plate side walls, plus the rib walls. The rib footprint is the union of
    # strips: each strip has perimeter 2 * (long side + t), and every crossing of two strips
    # removes 4 * t of perimeter. Rib walls = footprint perimeter * rib height.
    footprint_perimeter = (
        n_along * 2.0 * (length + rib_t)
        + n_across * 2.0 * (width + rib_t)
        - n_along * n_across * 4.0 * rib_t
    )
    expected_area = (
        2.0 * length * width + 2.0 * (length + width) * base + footprint_perimeter * rib_h
    )

    assert signature.volume_m3 == pytest.approx(t4_placeholder_volume_m3(), rel=REBUILD_REL_TOL)
    assert signature.area_m2 == pytest.approx(expected_area, rel=REBUILD_REL_TOL)
