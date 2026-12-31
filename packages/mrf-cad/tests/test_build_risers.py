"""Risers built from ``RiserSpec`` v1: fused with a box casting, or as separate solids.

All dimensions here are test values chosen to give simple geometry, not engineering
values for a real casting.
"""

import math
from collections.abc import Sequence

import pytest
from OCP.Bnd import Bnd_Box
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepGProp import BRepGProp
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.GeomAbs import GeomAbs_Plane
from OCP.GProp import GProp_GProps
from OCP.TopAbs import TopAbs_FACE, TopAbs_SOLID
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS, TopoDS_Compound, TopoDS_Shape

from mrfoundry.cad import (
    build_risers,
    is_closed_solid,
    is_valid,
    riser_solids_from_specs,
    shape_signature,
)
from mrfoundry.cad import risers as risers_module
from mrfoundry.cad.risers import CylinderRiserGeometry, geometry_from_spec
from mrfoundry.cad.solids import Vector3, make_cylindrical_riser
from mrfoundry.core.risers import RiserDimensions, RiserNeck, RiserPlacement, RiserSpec

VOLUME_RTOL = 1e-3  # the issue's acceptance band: +-0.1 % of the analytic volume
POINT_ATOL_M = 1e-9
BOX_M = (0.2, 0.15, 0.1)
UP = (0.0, 0.0, 1.0)


def _spec(
    riser_id: str,
    body_d_m: float,
    body_h_m: float,
    neck: RiserNeck | None,
    base_m: Vector3,
    axis: Vector3 = UP,
) -> RiserSpec:
    return RiserSpec(
        id=riser_id,
        kind="open",
        dimensions=RiserDimensions(body_d_m=body_d_m, body_h_m=body_h_m, neck=neck),
        placement=RiserPlacement(base_m=base_m, axis=axis),
    )


# Two risers on the top face of the box, 45 mm apart between the bodies.
WITH_NECK = _spec("top_a", 0.06, 0.09, RiserNeck(d_m=0.04, h_m=0.015), (0.05, 0.075, 0.1))
WITHOUT_NECK = _spec("top_b", 0.05, 0.08, None, (0.15, 0.075, 0.1))
SPECS = (WITH_NECK, WITHOUT_NECK)


def _box() -> TopoDS_Shape:
    return BRepPrimAPI_MakeBox(*BOX_M).Shape()


def _cylinder_m3(diameter_m: float, height_m: float) -> float:
    return math.pi * (diameter_m / 2.0) ** 2 * height_m


def _riser_m3(spec: RiserSpec) -> float:
    dimensions = spec.dimensions
    neck_m3 = (
        0.0 if dimensions.neck is None else _cylinder_m3(dimensions.neck.d_m, dimensions.neck.h_m)
    )
    return _cylinder_m3(dimensions.body_d_m, dimensions.body_h_m) + neck_m3


def _total_h_m(spec: RiserSpec) -> float:
    neck = spec.dimensions.neck
    return spec.dimensions.body_h_m + (0.0 if neck is None else neck.h_m)


def _along(point: Vector3, axis: Vector3, distance_m: float) -> Vector3:
    return (
        point[0] + axis[0] * distance_m,
        point[1] + axis[1] * distance_m,
        point[2] + axis[2] * distance_m,
    )


def _planar_faces(shape: TopoDS_Shape) -> list[tuple[Vector3, float]]:
    """Center of mass and area of every planar face."""
    faces: list[tuple[Vector3, float]] = []
    explorer = TopExp_Explorer(shape, TopAbs_FACE)
    while explorer.More():
        face = TopoDS.Face(explorer.Current())
        if BRepAdaptor_Surface(face).GetType() == GeomAbs_Plane:
            props = GProp_GProps()
            BRepGProp.SurfaceProperties_s(face, props)
            center = props.CentreOfMass()
            faces.append(((center.X(), center.Y(), center.Z()), props.Mass()))
        explorer.Next()
    return faces


def _has_disk(shape: TopoDS_Shape, center_m: Vector3, diameter_m: float) -> bool:
    """Whether ``shape`` has a planar face with this center and the area of this disk."""
    area_m2 = math.pi * (diameter_m / 2.0) ** 2
    return any(
        math.dist(center, center_m) < POINT_ATOL_M and area == pytest.approx(area_m2, rel=1e-9)
        for center, area in _planar_faces(shape)
    )


def _bounds(shape: TopoDS_Shape) -> tuple[Vector3, Vector3]:
    box = Bnd_Box()
    BRepBndLib.AddOptimal_s(shape, box, False, False)
    return box.CornerMin().Coord(), box.CornerMax().Coord()


def _children(compound: TopoDS_Compound) -> int:
    return int(compound.NbChildren())


# --- the adapter -------------------------------------------------------------------------


def test_spec_with_neck_maps_every_field() -> None:
    assert geometry_from_spec(WITH_NECK) == CylinderRiserGeometry(
        d_m=0.06, h_m=0.09, neck_d_m=0.04, neck_h_m=0.015, position_m=(0.05, 0.075, 0.1), axis=UP
    )


def test_spec_without_neck_maps_to_zero_neck_height_and_body_diameter() -> None:
    assert geometry_from_spec(WITHOUT_NECK) == CylinderRiserGeometry(
        d_m=0.05, h_m=0.08, neck_d_m=0.05, neck_h_m=0.0, position_m=(0.15, 0.075, 0.1), axis=UP
    )


def test_riser_without_neck_is_the_body_cylinder_alone() -> None:
    compound = riser_solids_from_specs((WITHOUT_NECK,))

    signature = shape_signature(compound)
    assert signature.solids == 1
    # A plain cylinder: two planar disks and one lateral face, no step between neck and body.
    assert signature.faces == 3
    assert signature.volume_m3 == pytest.approx(_cylinder_m3(0.05, 0.08), rel=1e-9)
    assert _has_disk(compound, (0.15, 0.075, 0.1), 0.05)
    assert _has_disk(compound, (0.15, 0.075, 0.18), 0.05)


def test_riser_with_neck_has_neck_at_base_and_body_on_top() -> None:
    compound = riser_solids_from_specs((WITH_NECK,))

    signature = shape_signature(compound)
    assert signature.solids == 1
    assert signature.volume_m3 == pytest.approx(_riser_m3(WITH_NECK), rel=1e-9)
    assert _has_disk(compound, (0.05, 0.075, 0.1), 0.04)  # neck base
    assert _has_disk(compound, (0.05, 0.075, 0.205), 0.06)  # body top


def test_kind_and_sleeve_do_not_change_the_geometry() -> None:
    blind_sleeved = WITH_NECK.model_copy(update={"kind": "blind", "sleeve_id": "sleeve_x"})

    assert geometry_from_spec(blind_sleeved) == geometry_from_spec(WITH_NECK)


# --- frame identity ----------------------------------------------------------------------


@pytest.mark.parametrize("spec", [WITH_NECK, WITHOUT_NECK], ids=lambda spec: spec.id)
def test_tilted_riser_keeps_base_point_and_axis_of_the_spec(spec: RiserSpec) -> None:
    axis = (0.6, 0.0, 0.8)
    tilted = spec.model_copy(
        update={"placement": RiserPlacement(base_m=(0.01, -0.02, 0.03), axis=axis)}
    )
    neck = spec.dimensions.neck
    base_d_m = spec.dimensions.body_d_m if neck is None else neck.d_m

    compound = riser_solids_from_specs((tilted,))

    assert _has_disk(compound, (0.01, -0.02, 0.03), base_d_m)
    top = _along((0.01, -0.02, 0.03), axis, _total_h_m(spec))
    assert _has_disk(compound, top, spec.dimensions.body_d_m)


def test_riser_on_a_side_face_is_placed_on_that_face_in_the_fused_solid() -> None:
    # The riser stands on the +x face of the box, pointing along +x.
    side = _spec(
        "side", 0.04, 0.05, RiserNeck(d_m=0.03, h_m=0.01), (0.2, 0.075, 0.05), (1.0, 0.0, 0.0)
    )

    fused = build_risers(_box(), (side,))

    low, high = _bounds(fused)
    assert low == pytest.approx((0.0, 0.0, 0.0), abs=POINT_ATOL_M)
    assert high == pytest.approx((0.2 + 0.06, 0.15, 0.1), abs=POINT_ATOL_M)
    assert _has_disk(fused, (0.26, 0.075, 0.05), 0.04)  # body top, centered on the base point


# --- fused with the casting --------------------------------------------------------------


def test_box_with_two_risers_from_specs_has_the_analytic_volume() -> None:
    fused = build_risers(_box(), SPECS)

    signature = shape_signature(fused)
    assert is_valid(fused)
    assert is_closed_solid(fused)
    assert signature.solids == 1
    expected = math.prod(BOX_M) + sum(_riser_m3(spec) for spec in SPECS)
    assert signature.volume_m3 == pytest.approx(expected, rel=VOLUME_RTOL)


def test_riser_away_from_the_casting_is_rejected_with_its_id() -> None:
    lifted = WITHOUT_NECK.model_copy(
        update={"placement": RiserPlacement(base_m=(0.15, 0.075, 0.101), axis=UP)}
    )

    with pytest.raises(ValueError, match=r"riser 'top_b' does not touch the casting"):
        build_risers(_box(), (WITH_NECK, lifted))


def _overlapping() -> tuple[RiserSpec, RiserSpec]:
    moved = WITHOUT_NECK.model_copy(
        update={"placement": RiserPlacement(base_m=(0.09, 0.075, 0.1), axis=UP)}
    )
    return WITH_NECK, moved


def test_overlapping_risers_are_rejected_with_both_ids() -> None:
    with pytest.raises(ValueError, match=r"riser 'top_a' and riser 'top_b' overlap"):
        build_risers(_box(), _overlapping())
    with pytest.raises(ValueError, match=r"riser 'top_a' and riser 'top_b' overlap"):
        riser_solids_from_specs(_overlapping())


def test_invalid_dimension_names_the_riser_id() -> None:
    # The spec accepts any positive float; the CAD kernel rejects a subnormal diameter.
    tiny = _spec("tiny", 5e-324, 0.05, None, (0.15, 0.075, 0.1))

    with pytest.raises(ValueError, match=r"riser 'tiny': d_m = 5e-324 must be a normal float"):
        build_risers(_box(), (WITH_NECK, tiny))
    with pytest.raises(ValueError, match=r"riser 'tiny': d_m = 5e-324 must be a normal float"):
        riser_solids_from_specs((WITH_NECK, tiny))


def test_a_riser_occt_builds_wrong_names_the_riser_id() -> None:
    # A riser body 2e-7 m tall on a 10 mm neck: OCCT builds it with the wrong volume (#1470).
    thin = _spec("thin", 0.05, 2e-7, RiserNeck(d_m=0.04, h_m=0.01), (0.15, 0.075, 0.1))

    with pytest.raises(RuntimeError, match=r"^riser 'thin': OCCT built riser with a volume"):
        build_risers(_box(), (WITH_NECK, thin))
    with pytest.raises(RuntimeError, match=r"^riser 'thin': OCCT built riser with a volume"):
        riser_solids_from_specs((WITH_NECK, thin))


def test_occt_failure_in_the_touch_check_names_the_riser_id() -> None:
    # Without a neck, OCCT builds the 2e-7 m riser, but cannot fuse it with the casting.
    flat = _spec("flat", 0.05, 2e-7, None, (0.15, 0.075, 0.1))

    with pytest.raises(
        RuntimeError,
        match=r"^fusing riser 'flat' with the casting to check that it touches it: OCCT boolean",
    ):
        build_risers(_box(), (WITH_NECK, flat))


def test_occt_failure_in_the_overlap_check_names_both_ids(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # No risers are known for which OCCT fails here, so the test replaces its result.
    class NotDone:
        def __init__(self, *_: object) -> None: ...

        def IsDone(self) -> bool:
            return False

    monkeypatch.setattr(risers_module, "BRepAlgoAPI_Common", NotDone)

    with pytest.raises(
        RuntimeError, match=r"^OCCT boolean intersection failed for risers 'top_a' and 'top_b'$"
    ):
        build_risers(_box(), SPECS)


def test_duplicate_ids_are_rejected_with_the_id() -> None:
    twin = WITHOUT_NECK.model_copy(update={"id": "top_a"})

    with pytest.raises(ValueError, match=r"duplicate riser id 'top_a'"):
        build_risers(_box(), (WITH_NECK, twin))
    with pytest.raises(ValueError, match=r"duplicate riser id 'top_a'"):
        riser_solids_from_specs((WITH_NECK, twin))


def test_no_specs_is_rejected_for_a_casting() -> None:
    with pytest.raises(ValueError, match="at least one riser"):
        build_risers(_box(), ())


# --- riser solids only -------------------------------------------------------------------


def test_riser_solids_from_specs_are_separate_valid_solids_in_order() -> None:
    compound = riser_solids_from_specs(SPECS)

    signature = shape_signature(compound)
    assert is_valid(compound)
    assert signature.solids == len(SPECS)
    expected = sum(_riser_m3(spec) for spec in SPECS)
    assert signature.volume_m3 == pytest.approx(expected, rel=VOLUME_RTOL)
    first, second = _solids(compound)
    assert shape_signature(first).volume_m3 == pytest.approx(_riser_m3(WITH_NECK), rel=1e-9)
    assert shape_signature(second).volume_m3 == pytest.approx(_riser_m3(WITHOUT_NECK), rel=1e-9)


def test_riser_solids_from_no_specs_is_an_empty_compound() -> None:
    result = riser_solids_from_specs(())

    assert isinstance(result, TopoDS_Compound)
    assert _children(result) == 0


def test_spec_riser_equals_the_directly_built_riser() -> None:
    direct = make_cylindrical_riser(0.06, 0.09, 0.04, 0.015, (0.05, 0.075, 0.1), UP)
    (from_spec,) = _solids(riser_solids_from_specs((WITH_NECK,)))

    assert shape_signature(from_spec) == shape_signature(direct)


def _solids(compound: TopoDS_Shape) -> Sequence[TopoDS_Shape]:
    found: list[TopoDS_Shape] = []
    explorer = TopExp_Explorer(compound, TopAbs_SOLID)
    while explorer.More():
        found.append(explorer.Current())
        explorer.Next()
    return found
