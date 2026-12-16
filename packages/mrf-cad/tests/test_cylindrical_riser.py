"""Cylindrical riser and casting fusion: validity, volume, STEP round trip, repeatability."""

import math
from pathlib import Path

import pytest
from OCP.Bnd import Bnd_Box
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.TopoDS import TopoDS_Shape, TopoDS_Solid

from mrfoundry.cad import (
    StepSchema,
    Vector3,
    fuse_with_casting,
    is_closed_solid,
    is_valid,
    make_cylindrical_riser,
    read_step,
    shape_from_step_bytes,
    shape_signature,
    shape_to_step_bytes,
    volume_m3,
    write_step,
)

# OCCT integrates B-rep volumes numerically; for a cylinder the error is far below this
# bound (the existing riser tests use 1e-3 as the acceptance tolerance, 1e-9 for rebuilds).
VOLUME_RTOL = 1e-6
D_M, H_M, NECK_D_M, NECK_H_M = 0.08, 0.12, 0.05, 0.02
AXES: dict[str, Vector3] = {"z": (0.0, 0.0, 1.0), "tilted": (1.0, 2.0, 2.0)}


def _cylinder_m3(diameter_m: float, height_m: float) -> float:
    return math.pi * (diameter_m / 2.0) ** 2 * height_m


def _riser(axis: Vector3 = (0.0, 0.0, 1.0)) -> TopoDS_Solid:
    return make_cylindrical_riser(D_M, H_M, NECK_D_M, NECK_H_M, (0.1, -0.2, 0.3), axis)


def _fused() -> TopoDS_Solid:
    casting = BRepPrimAPI_MakeBox(0.2, 0.15, 0.1).Shape()
    riser = make_cylindrical_riser(0.06, 0.09, 0.04, 0.015, (0.1, 0.075, 0.1), (0.0, 0.0, 1.0))
    return fuse_with_casting(casting, riser)


@pytest.mark.parametrize("axis", AXES.values(), ids=AXES)
def test_riser_is_valid_closed_solid_with_body_plus_neck_volume(axis: Vector3) -> None:
    riser = _riser(axis)

    assert is_valid(riser)
    assert is_closed_solid(riser)
    expected = _cylinder_m3(D_M, H_M) + _cylinder_m3(NECK_D_M, NECK_H_M)
    assert volume_m3(riser) == pytest.approx(expected, rel=VOLUME_RTOL)


def test_riser_without_neck_is_the_cylinder() -> None:
    riser = make_cylindrical_riser(D_M, H_M, NECK_D_M, 0.0, (0.0, 0.0, 0.0), (0.0, 0.0, 1.0))

    assert is_valid(riser)
    assert volume_m3(riser) == pytest.approx(_cylinder_m3(D_M, H_M), rel=VOLUME_RTOL)


def test_fused_with_casting_is_one_valid_closed_solid() -> None:
    fused = _fused()

    assert is_valid(fused)
    assert is_closed_solid(fused)
    assert shape_signature(fused).solids == 1
    # The neck base lies on the casting top face: the volumes add up.
    expected = 0.2 * 0.15 * 0.1 + _cylinder_m3(0.06, 0.09) + _cylinder_m3(0.04, 0.015)
    assert volume_m3(fused) == pytest.approx(expected, rel=VOLUME_RTOL)


def test_riser_away_from_casting_is_rejected() -> None:
    casting = BRepPrimAPI_MakeBox(0.2, 0.15, 0.1).Shape()
    riser = make_cylindrical_riser(0.06, 0.09, 0.04, 0.015, (0.1, 0.075, 0.5), (0.0, 0.0, 1.0))
    with pytest.raises(ValueError, match="solids"):
        fuse_with_casting(casting, riser)


@pytest.mark.parametrize("schema", ["AP214", "AP242"])
@pytest.mark.parametrize("axis", AXES.values(), ids=AXES)
def test_step_round_trip(axis: Vector3, schema: StepSchema, tmp_path: Path) -> None:
    original = shape_signature(_riser(axis))
    path = tmp_path / "riser.step"

    write_step(_riser(axis), path, schema)
    restored_shape = read_step(path)
    restored = shape_signature(restored_shape)

    assert is_valid(restored_shape)
    assert is_closed_solid(restored_shape)
    assert (restored.solids, restored.shells, restored.faces, restored.edges) == (
        original.solids,
        original.shells,
        original.faces,
        original.edges,
    )
    assert restored.volume_m3 == pytest.approx(original.volume_m3, rel=VOLUME_RTOL)
    assert restored.area_m2 == pytest.approx(original.area_m2, rel=VOLUME_RTOL)


@pytest.mark.parametrize("schema", ["AP214", "AP242"])
def test_step_bytes_round_trip_of_fused_casting(schema: StepSchema) -> None:
    fused = _fused()

    restored = shape_from_step_bytes(shape_to_step_bytes(fused, schema))

    assert is_valid(restored)
    assert volume_m3(restored) == pytest.approx(volume_m3(fused), rel=VOLUME_RTOL)


def test_rebuild_gives_same_signature() -> None:
    first, second = shape_signature(_riser()), shape_signature(_riser())

    assert (first.solids, first.shells, first.faces, first.edges, first.vertices) == (
        second.solids,
        second.shells,
        second.faces,
        second.edges,
        second.vertices,
    )
    assert second.volume_m3 == pytest.approx(first.volume_m3, rel=1e-9)
    assert second.area_m2 == pytest.approx(first.area_m2, rel=1e-9)


@pytest.mark.parametrize("field", ["d_m", "h_m", "neck_d_m"])
@pytest.mark.parametrize("bad", [0.0, -1.0, float("nan"), float("inf")])
def test_invalid_dimension_is_rejected(field: str, bad: float) -> None:
    kwargs: dict[str, float] = {"d_m": D_M, "h_m": H_M, "neck_d_m": NECK_D_M, "neck_h_m": NECK_H_M}
    kwargs[field] = bad
    with pytest.raises(ValueError, match="must be a finite positive number"):
        make_cylindrical_riser(**kwargs, position_m=(0.0, 0.0, 0.0), axis=(0.0, 0.0, 1.0))


@pytest.mark.parametrize("bad", [-0.001, float("nan"), float("inf")])
def test_invalid_neck_height_is_rejected(bad: float) -> None:
    with pytest.raises(ValueError, match="neck_h_m"):
        make_cylindrical_riser(D_M, H_M, NECK_D_M, bad, (0.0, 0.0, 0.0), (0.0, 0.0, 1.0))


def test_zero_axis_is_rejected() -> None:
    with pytest.raises(ValueError, match="axis"):
        _riser((0.0, 0.0, 0.0))


def _bounding_box_m(shape: TopoDS_Shape) -> tuple[float, ...]:
    box = Bnd_Box()
    BRepBndLib.Add_s(shape, box)
    return (*box.CornerMin().Coord(), *box.CornerMax().Coord())


@pytest.mark.parametrize(
    "axis",
    [
        (1.5e308, 1.5e308, 1.5e308),
        (-1.5e308, 1.5e308, -1.5e308),
        (5e-324, 5e-324, 5e-324),
        (10**308, 10**308, 10**308),
    ],
    ids=["overflowing-length", "overflowing-length-mixed-signs", "subnormal", "huge-int"],
)
def test_axis_with_extreme_finite_components_builds_the_normalized_riser(axis: Vector3) -> None:
    # Every case has three components of equal magnitude.
    ux, uy, uz = (math.copysign(1.0 / math.sqrt(3.0), component) for component in axis)
    expected_riser = _riser((ux, uy, uz))
    expected = shape_signature(expected_riser)

    actual_riser = _riser(axis)
    actual = shape_signature(actual_riser)

    assert (actual.solids, actual.shells, actual.faces, actual.edges, actual.vertices) == (
        expected.solids,
        expected.shells,
        expected.faces,
        expected.edges,
        expected.vertices,
    )
    assert actual.volume_m3 == pytest.approx(expected.volume_m3, rel=1e-9)
    assert actual.area_m2 == pytest.approx(expected.area_m2, rel=1e-9)
    # Same direction, not only the same size: the two bounding boxes coincide.
    assert _bounding_box_m(actual_riser) == pytest.approx(
        _bounding_box_m(expected_riser), abs=1e-12
    )
