"""A mapped item whose transformation operator scales or mirrors is rejected (#1335).

OCCT reads a ``MAPPED_ITEM`` with a ``CARTESIAN_TRANSFORMATION_OPERATOR_3D`` target wrong and
without a warning when the operator scales (it applies the inverse scale) or when its axes
form a left-handed frame (it turns the mirror into a rotation or drops it). ``read_step``
rejects such a file instead. The STEP files here are a box written by :func:`write_step` to
``tmp_path``, its solid wrapped in a mapped item; no CAD files are committed.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from OCP.Bnd import Bnd_Box
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox

from mrfoundry.cad import StepError, StepReader, read_step, write_step
from mrfoundry.cad.solids import volume_m3
from mrfoundry.geometry.model_readers import ModelImportError

BOX_M = (0.1, 0.2, 0.3)
BOX_VOLUME_M3 = BOX_M[0] * BOX_M[1] * BOX_M[2]
# OCCT widens a bounding box by the tolerance of the shape (1e-7 m for this box).
BOUNDS_ATOL_M = 1e-6

IDENTITY = ("1.,0.,0.", "0.,1.,0.", "0.,0.,1.")
MIRROR_X = ("-1.,0.,0.", "0.,1.,0.", "0.,0.,1.")
MIRROR_Y = ("1.,0.,0.", "0.,-1.,0.", "0.,0.,1.")
MIRROR_Z = ("1.,0.,0.", "0.,1.,0.", "0.,0.,-1.")
# A 180 degree turn about z: two axes reversed, still a right-handed frame.
TURN_Z = ("-1.,0.,0.", "0.,-1.,0.", "0.,0.,1.")

_BREP_REPRESENTATION = "#10 = ADVANCED_BREP_SHAPE_REPRESENTATION('',(#11,#15),#345);"


def _mapped_box(
    tmp_path: Path,
    name: str,
    axes: tuple[str, str, str] | None,
    scale: str,
    origin: str = "0.,0.,0.",
) -> Path:
    """A box whose solid is placed by a mapped item with the given operator.

    ``axes`` of ``None`` leaves all three axes of the operator out (``$``); ``scale`` is
    written as given, ``$`` for an omitted scale.
    """
    box = tmp_path / "box.step"
    if not box.exists():
        write_step(BRepPrimAPI_MakeBox(*BOX_M).Shape(), box)
    source = box.read_text()
    assert _BREP_REPRESENTATION in source, "write_step changed the layout this test edits"
    source = source.replace(
        _BREP_REPRESENTATION, "#10 = SHAPE_REPRESENTATION('',(#11,#9001),#345);"
    )
    if axes is None:
        operator = f"#9010 = CARTESIAN_TRANSFORMATION_OPERATOR_3D('','','',$,$,#9014,{scale},$);\n"
        directions = ""
    else:
        operator = (
            f"#9010 = CARTESIAN_TRANSFORMATION_OPERATOR_3D("
            f"'','','',#9011,#9012,#9014,{scale},#9013);\n"
        )
        directions = (
            f"#9011 = DIRECTION('',({axes[0]}));\n"
            f"#9012 = DIRECTION('',({axes[1]}));\n"
            f"#9013 = DIRECTION('',({axes[2]}));\n"
        )
    extra = (
        "#9001 = MAPPED_ITEM('',#9002,#9010);\n"
        "#9002 = REPRESENTATION_MAP(#11,#9003);\n"
        "#9003 = ADVANCED_BREP_SHAPE_REPRESENTATION('',(#11,#15),#345);\n"
        + operator
        + directions
        + f"#9014 = CARTESIAN_POINT('',({origin}));\n"
    )
    path = tmp_path / name
    path.write_text(source.replace("ENDSEC;\nEND-ISO", extra + "ENDSEC;\nEND-ISO"))
    return path


def _bounds_m(path: Path) -> tuple[float, ...]:
    box = Bnd_Box()
    BRepBndLib.Add_s(read_step(path), box)
    low, high = box.CornerMin(), box.CornerMax()
    return (low.X(), low.Y(), low.Z(), high.X(), high.Y(), high.Z())


def _assert_bounds(path: Path, expected: tuple[float, ...]) -> None:
    assert _bounds_m(path) == pytest.approx(expected, abs=BOUNDS_ATOL_M)


def test_an_identity_operator_reads_the_box_unchanged(tmp_path: Path) -> None:
    path = _mapped_box(tmp_path, "identity.step", IDENTITY, "1.")
    assert volume_m3(read_step(path)) == pytest.approx(BOX_VOLUME_M3)
    _assert_bounds(path, (0.0, 0.0, 0.0, *BOX_M))


def test_a_translation_reads_the_box_moved(tmp_path: Path) -> None:
    # The file is in millimeters: 500 mm is 0.5 m.
    path = _mapped_box(tmp_path, "moved.step", IDENTITY, "1.", origin="500.,0.,0.")
    _assert_bounds(path, (0.5, 0.0, 0.0, 0.5 + BOX_M[0], BOX_M[1], BOX_M[2]))


def test_omitted_axes_and_scale_read_the_box_unchanged(tmp_path: Path) -> None:
    path = _mapped_box(tmp_path, "defaults.step", None, "$")
    _assert_bounds(path, (0.0, 0.0, 0.0, *BOX_M))


def test_a_scale_within_rounding_of_one_is_accepted(tmp_path: Path) -> None:
    path = _mapped_box(tmp_path, "rounded.step", IDENTITY, "0.99999999999")
    assert volume_m3(read_step(path)) == pytest.approx(BOX_VOLUME_M3)


def test_a_right_handed_rotation_is_accepted(tmp_path: Path) -> None:
    path = _mapped_box(tmp_path, "turned.step", TURN_Z, "1.")
    _assert_bounds(path, (-BOX_M[0], -BOX_M[1], 0.0, 0.0, 0.0, BOX_M[2]))


@pytest.mark.parametrize("scale", ["2.", "0.5", "-1."])
def test_a_scaling_operator_is_rejected(tmp_path: Path, scale: str) -> None:
    path = _mapped_box(tmp_path, "scaled.step", IDENTITY, scale)
    with pytest.raises(StepError, match="scales by") as error:
        read_step(path)
    assert str(path) in str(error.value)


def test_a_scale_just_outside_rounding_of_one_is_printed_in_full(tmp_path: Path) -> None:
    # Six significant digits would print 1.0000001 as "1" and contradict the reason.
    path = _mapped_box(tmp_path, "nearly_one.step", IDENTITY, "1.0000001")
    with pytest.raises(StepError, match=r"scales by 1\.0000001,") as error:
        read_step(path)
    assert "scales by 1," not in str(error.value)


# Direction ratios need not be unit length; only the sign of the frame counts.
MIRROR_X_UNNORMALIZED = ("-2.,0.,0.", "0.,3.,0.", "0.,0.,5.")


@pytest.mark.parametrize(
    "axes",
    [MIRROR_X, MIRROR_Y, MIRROR_Z, MIRROR_X_UNNORMALIZED],
    ids=["x", "y", "z", "x-unnormalized"],
)
def test_a_mirroring_operator_is_rejected(tmp_path: Path, axes: tuple[str, str, str]) -> None:
    path = _mapped_box(tmp_path, "mirrored.step", axes, "1.")
    with pytest.raises(StepError, match="left-handed frame") as error:
        read_step(path)
    assert str(path) in str(error.value)


def test_the_step_reader_reports_a_scaling_operator_as_an_import_error(tmp_path: Path) -> None:
    path = _mapped_box(tmp_path, "scaled.step", IDENTITY, "2.")
    with pytest.raises(ModelImportError, match=r"scales by 2") as error:
        StepReader().read(path, None)
    assert str(path) in str(error.value)


def test_the_step_reader_reports_a_mirror_as_an_import_error(tmp_path: Path) -> None:
    path = _mapped_box(tmp_path, "mirrored.step", MIRROR_Y, "1.")
    with pytest.raises(ModelImportError, match="left-handed frame") as error:
        StepReader().read(path, None)
    assert str(path) in str(error.value)


def test_a_mirror_through_an_omitted_axis_is_rejected(tmp_path: Path) -> None:
    # Only axis3 = (0,0,-1) is given; axis1 and axis2 default to x and y (ISO 10303-42).
    path = _mapped_box(tmp_path, "mirrored.step", MIRROR_Z, "1.")
    source = path.read_text().replace(
        "CARTESIAN_TRANSFORMATION_OPERATOR_3D('','','',#9011,#9012,",
        "CARTESIAN_TRANSFORMATION_OPERATOR_3D('','','',$,$,",
    )
    path.write_text(source)
    with pytest.raises(StepError, match="left-handed frame"):
        read_step(path)
