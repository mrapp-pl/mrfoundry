"""Several cylindrical risers: separate solids and fusion with a box casting."""

import math
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest
from OCP.BRep import BRep_Builder
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.gp import gp_Pnt
from OCP.TopAbs import TopAbs_FACE
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS_Compound, TopoDS_Shape, TopoDS_Shell, TopoDS_Solid

from mrfoundry.cad import StepSchema, is_closed_solid, is_valid, shape_signature, write_step
from mrfoundry.cad import risers as risers_module
from mrfoundry.cad.risers import CylinderRiserGeometry, casting_with_risers, riser_solids
from mrfoundry.cad.solids import fuse_with_casting

VOLUME_RTOL = 1e-6
REBUILD_RTOL = 1e-9
BOX_M = (0.2, 0.15, 0.1)
UP = (0.0, 0.0, 1.0)
# Two risers on the top face of the box, 45 mm apart between the bodies.
RISERS = (
    CylinderRiserGeometry(0.06, 0.09, 0.04, 0.015, (0.05, 0.075, 0.1), UP),
    CylinderRiserGeometry(0.05, 0.08, 0.03, 0.0, (0.15, 0.075, 0.1), UP),
)


def _box() -> TopoDS_Shape:
    return BRepPrimAPI_MakeBox(*BOX_M).Shape()


def _cylinder_m3(diameter_m: float, height_m: float) -> float:
    return math.pi * (diameter_m / 2.0) ** 2 * height_m


def _riser_m3(riser: CylinderRiserGeometry) -> float:
    return _cylinder_m3(riser.d_m, riser.h_m) + _cylinder_m3(riser.neck_d_m, riser.neck_h_m)


def test_box_with_two_risers_is_one_valid_solid_with_summed_volume() -> None:
    fused = casting_with_risers(_box(), RISERS)

    signature = shape_signature(fused)
    assert is_valid(fused)
    assert is_closed_solid(fused)
    assert signature.solids == 1
    expected = math.prod(BOX_M) + sum(_riser_m3(riser) for riser in RISERS)
    assert signature.volume_m3 == pytest.approx(expected, rel=VOLUME_RTOL)


def test_rebuild_gives_same_signature() -> None:
    first = shape_signature(casting_with_risers(_box(), RISERS))
    second = shape_signature(casting_with_risers(_box(), RISERS))

    assert second.faces == first.faces
    assert (first.solids, first.shells, first.edges, first.vertices) == (
        second.solids,
        second.shells,
        second.edges,
        second.vertices,
    )
    assert second.volume_m3 == pytest.approx(first.volume_m3, rel=REBUILD_RTOL)
    assert second.area_m2 == pytest.approx(first.area_m2, rel=REBUILD_RTOL)


@pytest.mark.parametrize("schema", ["AP214", "AP242"])
def test_fused_casting_passes_step_verification(schema: StepSchema, tmp_path: Path) -> None:
    path = tmp_path / "casting_with_risers.step"

    write_step(casting_with_risers(_box(), RISERS), path, schema, verify=True)

    assert path.stat().st_size > 0


def test_riser_solids_are_separate_valid_solids() -> None:
    compound = riser_solids(RISERS)

    signature = shape_signature(compound)
    assert is_valid(compound)
    assert signature.solids == len(RISERS)
    expected = sum(_riser_m3(riser) for riser in RISERS)
    assert signature.volume_m3 == pytest.approx(expected, rel=VOLUME_RTOL)


def test_riser_solids_of_no_risers_is_an_empty_compound() -> None:
    result = riser_solids(())
    assert isinstance(result, TopoDS_Compound)
    assert result.NbChildren() == 0


def test_riser_moved_1_mm_away_is_rejected_with_its_index() -> None:
    lifted = replace(RISERS[1], position_m=(0.15, 0.075, 0.101))

    with pytest.raises(ValueError, match=r"riser 1 does not touch the casting"):
        casting_with_risers(_box(), (RISERS[0], lifted))


def test_riser_touching_only_another_riser_is_rejected() -> None:
    # The second riser stands on top of the first one, not on the casting.
    first = RISERS[0]
    on_top = CylinderRiserGeometry(0.03, 0.05, 0.02, 0.0, (0.05, 0.075, 0.205), UP)
    assert first.position_m[2] + first.neck_h_m + first.h_m == pytest.approx(0.205)

    with pytest.raises(ValueError, match=r"riser 1 does not touch the casting"):
        casting_with_risers(_box(), (first, on_top))


def test_overlapping_risers_are_rejected_with_both_indices() -> None:
    overlapping = replace(RISERS[1], position_m=(0.09, 0.075, 0.1))

    with pytest.raises(ValueError, match=r"riser 0 and riser 1 overlap"):
        casting_with_risers(_box(), (RISERS[0], overlapping))
    with pytest.raises(ValueError, match=r"riser 0 and riser 1 overlap"):
        riser_solids((RISERS[0], overlapping))


def test_invalid_riser_dimension_names_its_index() -> None:
    broken = replace(RISERS[1], d_m=0.0)

    with pytest.raises(ValueError, match=r"riser 1: d_m must be a finite positive number"):
        riser_solids((RISERS[0], broken))


def test_no_risers_is_rejected() -> None:
    with pytest.raises(ValueError, match="at least one riser"):
        casting_with_risers(_box(), ())


def test_risers_that_touch_each_other_and_the_casting_are_accepted() -> None:
    # Body 0 spans x 0.02-0.08 m; body 1 of radius 0.025 m at x 0.105 m is tangent to it.
    tangent = replace(RISERS[1], position_m=(0.105, 0.075, 0.1))

    fused = casting_with_risers(_box(), (RISERS[0], tangent))

    assert is_valid(fused)
    assert shape_signature(fused).solids == 1


def test_casting_of_two_disjoint_solids_is_rejected() -> None:
    far_box = BRepPrimAPI_MakeBox(gp_Pnt(1.0, 0.0, 0.0), 0.1, 0.1, 0.1).Shape()
    two_boxes = TopoDS_Compound()
    builder = BRep_Builder()
    builder.MakeCompound(two_boxes)
    builder.Add(two_boxes, _box())
    builder.Add(two_boxes, far_box)

    with pytest.raises(ValueError, match="the casting must be one valid solid"):
        casting_with_risers(two_boxes, RISERS)


# A riser body 2e-7 m tall on a 10 mm neck: OCCT builds it with the wrong volume (#1470).
_TOO_THIN = replace(RISERS[1], h_m=2e-7, neck_h_m=0.01)


def test_riser_solids_names_the_index_of_a_riser_occt_builds_wrong() -> None:
    with pytest.raises(RuntimeError, match=r"^riser 1: OCCT built riser with a volume") as info:
        riser_solids((RISERS[0], _TOO_THIN))

    assert isinstance(info.value.__cause__, RuntimeError)
    assert str(info.value) == f"riser 1: {info.value.__cause__}"


def test_casting_with_risers_names_the_index_of_a_riser_occt_builds_wrong() -> None:
    with pytest.raises(RuntimeError, match=r"^riser 1: OCCT built riser with a volume") as info:
        casting_with_risers(_box(), (RISERS[0], _TOO_THIN))

    assert isinstance(info.value.__cause__, RuntimeError)
    assert str(info.value) == f"riser 1: {info.value.__cause__}"


def test_occt_failure_in_the_touch_check_names_the_riser_index() -> None:
    # Without a neck, OCCT builds the 2e-7 m riser, but cannot fuse it with the casting.
    flat = replace(RISERS[1], h_m=2e-7)

    with pytest.raises(
        RuntimeError,
        match=r"^fusing riser 1 with the casting to check that it touches it: OCCT boolean",
    ) as info:
        casting_with_risers(_box(), (RISERS[0], flat))

    assert isinstance(info.value.__cause__, RuntimeError)


def test_occt_failure_in_the_fuse_loop_names_the_riser_index(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The touch check fuses each riser with the casting itself. The fuse loop fuses riser 0
    # with the casting itself, then riser 1 with the union of both: only that call fails.
    box = _box()

    def fuse(casting: TopoDS_Shape, riser: TopoDS_Shape) -> TopoDS_Shape:
        if casting is not box:
            raise RuntimeError("OCCT boolean union failed for casting with riser")
        return fuse_with_casting(casting, riser)

    monkeypatch.setattr(risers_module, "fuse_with_casting", fuse)

    with pytest.raises(
        RuntimeError, match=r"^fusing riser 1 with the casting: OCCT boolean union"
    ) as info:
        casting_with_risers(box, RISERS)

    assert isinstance(info.value.__cause__, RuntimeError)


class _OcctError(Exception):
    """Like OCP's OCCT exception classes, it derives directly from ``Exception``."""


def test_occt_exception_in_the_overlap_check_is_a_runtime_error_naming_both_risers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def common(*_: object) -> object:
        raise _OcctError("Standard_Failure")

    monkeypatch.setattr(risers_module, "BRepAlgoAPI_Common", common)

    with pytest.raises(
        RuntimeError,
        match=r"^OCCT failed to build the boolean intersection of risers 0 and 1: _OcctError",
    ) as info:
        riser_solids(RISERS)

    assert isinstance(info.value.__cause__, _OcctError)


# No risers are known for which OCCT fails in these places, so the tests replace its results.


def test_occt_failure_in_the_overlap_check_names_both_risers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class NotDone:
        def __init__(self, *_: object) -> None: ...

        def IsDone(self) -> bool:
            return False

    monkeypatch.setattr(risers_module, "BRepAlgoAPI_Common", NotDone)

    with pytest.raises(
        RuntimeError, match=r"^OCCT boolean intersection failed for risers 0 and 1$"
    ):
        casting_with_risers(_box(), RISERS)


def test_a_union_that_is_not_one_solid_names_the_riser_index(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    box = _box()

    def fuse(casting: TopoDS_Shape, riser: TopoDS_Shape) -> TopoDS_Shape:
        if casting is not box:
            raise ValueError("casting with riser has 2 solids, expected exactly 1")
        return fuse_with_casting(casting, riser)

    monkeypatch.setattr(risers_module, "fuse_with_casting", fuse)

    with pytest.raises(
        ValueError, match=r"^fusing riser 1 with the casting: casting with riser has 2 solids"
    ) as info:
        casting_with_risers(box, RISERS)

    assert isinstance(info.value.__cause__, ValueError)


def _solid_without_a_face() -> TopoDS_Shape:
    """A box that is open on one side, so ``BRepCheck`` finds it invalid."""
    builder = BRep_Builder()
    shell, solid = TopoDS_Shell(), TopoDS_Solid()
    builder.MakeShell(shell)
    faces = TopExp_Explorer(_box(), TopAbs_FACE)
    faces.Next()
    while faces.More():
        builder.Add(shell, faces.Current())
        faces.Next()
    builder.MakeSolid(solid)
    builder.Add(solid, shell)
    return solid


def _two_solids() -> TopoDS_Shape:
    return riser_solids(RISERS)


@pytest.mark.parametrize(
    ("result", "valid", "solids"), [(_solid_without_a_face, False, 1), (_two_solids, True, 2)]
)
def test_an_invalid_union_is_refused_with_the_riser_index(
    result: Callable[[], TopoDS_Shape], valid: bool, solids: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    box, wrong = _box(), result()
    assert (is_valid(wrong), shape_signature(wrong).solids) == (valid, solids)

    def fuse(casting: TopoDS_Shape, riser: TopoDS_Shape) -> TopoDS_Shape:
        return fuse_with_casting(casting, riser) if casting is box else wrong

    monkeypatch.setattr(risers_module, "fuse_with_casting", fuse)

    with pytest.raises(
        ValueError, match=r"^fusing riser 1 with the casting gave an invalid solid$"
    ):
        casting_with_risers(box, RISERS)
