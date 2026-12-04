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
    assert restored.volume_m3 == pytest.approx(original.volume_m3, rel=REL_TOL)
    assert restored.area_m2 == pytest.approx(original.area_m2, rel=REL_TOL)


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
