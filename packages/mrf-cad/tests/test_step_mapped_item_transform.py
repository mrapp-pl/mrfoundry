"""A placement whose transformation OCCT applies wrong is rejected (#1335, #1866, #1896).

OCCT reads a ``MAPPED_ITEM`` with a ``CARTESIAN_TRANSFORMATION_OPERATOR_3D`` target wrong and
without a warning when the operator scales (it applies the inverse scale) or when its axes
form a left-handed frame (it turns the mirror into a rotation or drops it). ``read_step``
rejects such a file instead. The same holds for an assembly placement (a
``REPRESENTATION_RELATIONSHIP_WITH_TRANSFORMATION``) with such an operator, and for an operator
OCCT does not resolve, for example one written as a complex entity: OCCT leaves it out. A mapped
solid with another target or origin, and a component whose relationship is not in the form OCCT
reads, are rejected too. The STEP files here are a box written by :func:`write_step` to
``tmp_path``, its solid wrapped in a mapped item, or an assembly of two boxes; no CAD files are
committed.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from OCP.Bnd import Bnd_Box
from OCP.BRep import BRep_Builder
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.gp import gp_Trsf, gp_Vec
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS_Compound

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


# The operator of the tests below as a complex entity; OCCT does not resolve it.
_COMPLEX_OPERATOR = (
    "( CARTESIAN_TRANSFORMATION_OPERATOR(#9011,#9012,#9014,1.) "
    "CARTESIAN_TRANSFORMATION_OPERATOR_3D(#9013) FUNCTIONALLY_DEFINED_TRANSFORMATION('','') "
    "GEOMETRIC_REPRESENTATION_ITEM() REPRESENTATION_ITEM('') )"
)


def _simple_operator(scale: str) -> str:
    return f"CARTESIAN_TRANSFORMATION_OPERATOR_3D('','','',#9011,#9012,#9014,{scale},#9013)"


def _assembly(
    tmp_path: Path,
    name: str,
    operator: str | None = None,
    axes: tuple[str, str, str] = IDENTITY,
) -> Path:
    """Two boxes in an assembly, at x = 0.5 m and x = 5 m.

    ``operator`` replaces the ``ITEM_DEFINED_TRANSFORMATION`` that places the first box;
    ``None`` leaves the file as :func:`write_step` wrote it. The operator can use the axes
    #9011 to #9013 and the point #9014 at (500, 0, 0) mm.
    """
    box = BRepPrimAPI_MakeBox(*BOX_M).Shape()
    builder, compound = BRep_Builder(), TopoDS_Compound()
    builder.MakeCompound(compound)
    for x_m in (0.5, 5.0):
        trsf = gp_Trsf()
        trsf.SetTranslation(gp_Vec(x_m, 0.0, 0.0))
        builder.Add(compound, box.Moved(TopLoc_Location(trsf)))
    path = tmp_path / name
    write_step(compound, path)
    if operator is None:
        return path
    source, replaced = re.subn(
        r"= ITEM_DEFINED_TRANSFORMATION\([^;]*;",
        lambda _match: f"= {operator};",
        path.read_text(),
        count=1,
    )
    assert replaced == 1, "write_step changed the layout this test edits"
    extra = "".join(
        f"#{number} = DIRECTION('',({axis}));\n"
        for number, axis in zip((9011, 9012, 9013), axes, strict=True)
    )
    extra += "#9014 = CARTESIAN_POINT('',(500.,0.,0.));\n"
    path.write_text(source.replace("ENDSEC;\nEND-ISO", extra + "ENDSEC;\nEND-ISO"))
    return path


# Both boxes of the assembly: the first at x = 0.5 m, the second at x = 5 m.
_ASSEMBLY_BOUNDS_M = (0.5, 0.0, 0.0, 5.0 + BOX_M[0], BOX_M[1], BOX_M[2])


@pytest.mark.parametrize("operator", [None, _simple_operator("1."), _simple_operator("$")])
def test_an_assembly_placement_without_scale_or_mirror_is_accepted(
    tmp_path: Path, operator: str | None
) -> None:
    path = _assembly(tmp_path, "assembly.step", operator)
    assert volume_m3(read_step(path)) == pytest.approx(2 * BOX_VOLUME_M3)
    _assert_bounds(path, _ASSEMBLY_BOUNDS_M)


@pytest.mark.parametrize(
    ("operator", "axes", "reason"),
    [
        pytest.param(_simple_operator("2."), IDENTITY, r"scales by 2\.0", id="scale"),
        pytest.param(_simple_operator("1."), MIRROR_X, "left-handed frame", id="mirror-x"),
        pytest.param(_simple_operator("1."), MIRROR_Y, "left-handed frame", id="mirror-y"),
        pytest.param(_COMPLEX_OPERATOR, IDENTITY, "an entity OCCT does not know", id="complex"),
        pytest.param(
            "FUNCTIONALLY_DEFINED_TRANSFORMATION('','')",
            IDENTITY,
            "a StepRepr_FunctionallyDefinedTransformation",
            id="functional",
        ),
    ],
)
def test_an_assembly_placement_occt_applies_wrong_is_rejected(
    tmp_path: Path, operator: str, axes: tuple[str, str, str], reason: str
) -> None:
    path = _assembly(tmp_path, "assembly.step", operator, axes)
    # One placement of the two is wrong; the ITEM_DEFINED_TRANSFORMATION is not reported.
    with pytest.raises(StepError, match=rf"\(1 found, first: .*{reason}") as error:
        read_step(path)
    assert str(path) in str(error.value)
    with pytest.raises(ModelImportError, match=reason) as import_error:
        StepReader().read(path, None)
    assert str(path) in str(import_error.value)


def test_an_assembly_placement_without_an_operator_is_rejected(tmp_path: Path) -> None:
    path = _assembly(tmp_path, "assembly.step")
    source, replaced = re.subn(
        r"RELATIONSHIP_WITH_TRANSFORMATION\(#\d+\)",
        "RELATIONSHIP_WITH_TRANSFORMATION($)",
        path.read_text(),
        count=1,
    )
    assert replaced == 1, "write_step changed the layout this test edits"
    path.write_text(source)
    with pytest.raises(StepError, match="the transformation is missing or not resolved"):
        read_step(path)


def test_a_mapped_item_with_a_complex_entity_operator_is_rejected(tmp_path: Path) -> None:
    path = _mapped_box(tmp_path, "complex.step", IDENTITY, "1.", origin="500.,0.,0.")
    source = path.read_text()
    simple = _simple_operator("1.")
    assert simple in source
    path.write_text(source.replace(simple, _COMPLEX_OPERATOR))
    with pytest.raises(StepError, match="OCCT does not resolve it") as error:
        read_step(path)
    assert str(path) in str(error.value)
    with pytest.raises(ModelImportError, match="OCCT does not resolve it"):
        StepReader().read(path, None)


_COMPLEX_PLACEMENT = (
    "( AXIS2_PLACEMENT_3D(#9013,#9011) GEOMETRIC_REPRESENTATION_ITEM() PLACEMENT(#9014) "
    "REPRESENTATION_ITEM('') )"
)


@pytest.mark.parametrize("item", [1, 2])
@pytest.mark.parametrize(
    ("placement", "reason"),
    [
        pytest.param(_COMPLEX_PLACEMENT, "not an AXIS2_PLACEMENT_3D", id="complex"),
        pytest.param(_simple_operator("1."), "a StepGeom_CartesianTransf", id="operator"),
    ],
)
def test_an_item_defined_transformation_without_two_placements_is_rejected(
    tmp_path: Path, item: int, placement: str, reason: str
) -> None:
    items = "#9020,#9021" if item == 1 else "#9021,#9020"
    path = _assembly(tmp_path, "assembly.step", f"ITEM_DEFINED_TRANSFORMATION('','',{items})")
    extra = (
        f"#9020 = {placement};\n#9021 = AXIS2_PLACEMENT_3D('',#9014,#9013,#9011);\nENDSEC;\nEND-ISO"
    )
    path.write_text(path.read_text().replace("ENDSEC;\nEND-ISO", extra))
    with pytest.raises(StepError, match=rf"item {item} of the transformation is .*{reason}"):
        read_step(path)


def test_a_scaled_2d_operator_in_a_drawing_next_to_the_model_is_accepted(tmp_path: Path) -> None:
    """A drawing view may be scaled; it does not place the solid."""
    path = tmp_path / "drawing.step"
    write_step(BRepPrimAPI_MakeBox(*BOX_M).Shape(), path)
    extra = (
        "#9001 = MAPPED_ITEM('',#9002,#9010);\n"
        "#9002 = REPRESENTATION_MAP(#11,#10);\n"
        "#9004 = DRAUGHTING_MODEL('',(#9001),#345);\n"
        "#9010 = CARTESIAN_TRANSFORMATION_OPERATOR_2D('','','',#9011,#9012,#9014,2.);\n"
        "#9011 = DIRECTION('',(1.,0.));\n#9012 = DIRECTION('',(0.,1.));\n"
        "#9014 = CARTESIAN_POINT('',(0.,0.));\n"
    )
    path.write_text(path.read_text().replace("ENDSEC;\nEND-ISO", extra + "ENDSEC;\nEND-ISO"))
    _assert_bounds(path, (0.0, 0.0, 0.0, *BOX_M))


# A 2D operator moving by (500, 0) mm, with the entities it uses.
_OPERATOR_2D = "CARTESIAN_TRANSFORMATION_OPERATOR_2D('','','',#9021,#9022,#9024,1.)"
_ENTITIES_2D = (
    "#9021 = DIRECTION('',(1.,0.));\n#9022 = DIRECTION('',(0.,1.));\n"
    "#9024 = CARTESIAN_POINT('',(500.,0.));\n"
)


def _append(path: Path, entities: str) -> None:
    source = path.read_text()
    assert "ENDSEC;\nEND-ISO" in source
    path.write_text(source.replace("ENDSEC;\nEND-ISO", entities + "ENDSEC;\nEND-ISO"))


def _replace(path: Path, old: str, new: str) -> None:
    source = path.read_text()
    assert source.count(old) == 1, f"the layout this test edits changed: {old}"
    path.write_text(source.replace(old, new))


def _mapped_with_target(tmp_path: Path, target: str) -> Path:
    """The box of :func:`_mapped_box`, to be moved by 0.5 m in x, with another target."""
    path = _mapped_box(tmp_path, "target.step", IDENTITY, "1.", origin="500.,0.,0.")
    _replace(path, _simple_operator("1."), target)
    _append(path, _ENTITIES_2D)
    return path


def _assert_rejected(path: Path, reason: str) -> None:
    with pytest.raises(StepError, match=rf"\(1 found, first: {reason}") as error:
        read_step(path)
    assert str(path) in str(error.value)
    with pytest.raises(ModelImportError, match=reason) as import_error:
        StepReader().read(path, None)
    assert str(path) in str(import_error.value)


@pytest.mark.parametrize(
    ("target", "kind"),
    [
        pytest.param(_OPERATOR_2D, "StepGeom_CartesianTransformationOperator2d", id="2d-operator"),
        pytest.param(
            "CARTESIAN_TRANSFORMATION_OPERATOR('','','',#9011,#9012,#9014,1.)",
            "StepGeom_CartesianTransformationOperator",
            id="base-operator",
        ),
        pytest.param("CARTESIAN_POINT('',(500.,0.,0.))", "StepGeom_CartesianPoint", id="point"),
        pytest.param(
            "AXIS2_PLACEMENT_2D('',#9024,#9021)", "StepGeom_Axis2Placement2d", id="2d-placement"
        ),
    ],
)
def test_a_mapped_solid_with_a_target_occt_leaves_out_is_rejected(
    tmp_path: Path, target: str, kind: str
) -> None:
    path = _mapped_with_target(tmp_path, target)
    _assert_rejected(
        path, rf"StepRepr_MappedItem \(entity \d+ in the file\): the mapping target is a {kind},"
    )


_MOVED_PLACEMENT = "AXIS2_PLACEMENT_3D('',#9014,#9013,#9011)"


def test_a_mapped_solid_between_two_placements_is_accepted(tmp_path: Path) -> None:
    path = _mapped_with_target(tmp_path, _MOVED_PLACEMENT)
    _assert_bounds(path, (0.5, 0.0, 0.0, 0.5 + BOX_M[0], BOX_M[1], BOX_M[2]))


@pytest.mark.parametrize("origin", [_COMPLEX_PLACEMENT, "AXIS2_PLACEMENT_2D('',#9024,#9021)"])
def test_a_mapping_origin_occt_does_not_read_is_rejected(tmp_path: Path, origin: str) -> None:
    path = _mapped_with_target(tmp_path, _MOVED_PLACEMENT)
    _replace(path, "REPRESENTATION_MAP(#11,", "REPRESENTATION_MAP(#9030,")
    _append(path, f"#9030 = {origin};\n")
    _assert_rejected(
        path, r"StepRepr_MappedItem \(entity \d+ in the file\): the mapping origin is "
    )


def test_a_complex_mapping_origin_next_to_an_operator_is_accepted(tmp_path: Path) -> None:
    """OCCT does not use the mapping origin with an operator, so nothing is lost."""
    path = _mapped_with_target(tmp_path, _simple_operator("1."))
    _replace(path, "REPRESENTATION_MAP(#11,", "REPRESENTATION_MAP(#9030,")
    _append(path, f"#9030 = {_COMPLEX_PLACEMENT};\n")
    _assert_bounds(path, (0.5, 0.0, 0.0, 0.5 + BOX_M[0], BOX_M[1], BOX_M[2]))


# An origin with none, one and two coordinates; OCCT counts 2 for each of them.
_SHORT_ORIGINS = pytest.mark.parametrize(
    "origin", ["", "500.", "500.,0."], ids=["none", "one", "two"]
)


@_SHORT_ORIGINS
def test_a_mapped_item_with_a_short_operator_origin_is_rejected(
    tmp_path: Path, origin: str
) -> None:
    path = _mapped_box(tmp_path, "origin.step", IDENTITY, "1.", origin=origin)
    _assert_rejected(
        path,
        r"StepRepr_MappedItem \(entity \d+ in the file\): the origin of the transformation is "
        r"a point with fewer than 3 coordinates, not a 3D point",
    )


@_SHORT_ORIGINS
def test_an_assembly_placement_with_a_short_operator_origin_is_rejected(
    tmp_path: Path, origin: str
) -> None:
    path = _assembly(tmp_path, "assembly.step", _simple_operator("1."))
    _replace(
        path,
        "#9014 = CARTESIAN_POINT('',(500.,0.,0.));",
        f"#9014 = CARTESIAN_POINT('',({origin}));",
    )
    _assert_rejected(
        path,
        r"StepRepr_ShapeRepresentationRelationshipWithTransformation \(entity \d+ in the file\): "
        r"the origin of the transformation is a point with fewer than 3 coordinates, "
        r"not a 3D point",
    )


# The relationship that places a component, as ``write_step`` writes it: a complex entity.
_RELATIONSHIP = re.compile(
    r"\(\s*REPRESENTATION_RELATIONSHIP\('','',(#\d+),(#\d+)\)\s*"
    r"REPRESENTATION_RELATIONSHIP_WITH_TRANSFORMATION\((#\d+)\)\s*"
    r"SHAPE_REPRESENTATION_RELATIONSHIP\(\)\s*\)"
)
_SIMPLE_RELATIONSHIP = r"REPRESENTATION_RELATIONSHIP_WITH_TRANSFORMATION('','',\1,\2,\3)"
_GEOMETRIC_RELATIONSHIP = (
    r"( GEOMETRIC_REPRESENTATION_RELATIONSHIP() REPRESENTATION_RELATIONSHIP('','',\1,\2) "
    r"REPRESENTATION_RELATIONSHIP_WITH_TRANSFORMATION(\3) SHAPE_REPRESENTATION_RELATIONSHIP() )"
)


@pytest.mark.parametrize(
    ("relationship", "reason"),
    [
        pytest.param(_SIMPLE_RELATIONSHIP, "is a simple REPRESENTATION_RELATIONSHIP", id="simple"),
        pytest.param(_GEOMETRIC_RELATIONSHIP, "is missing or OCCT does not", id="geometric"),
    ],
)
def test_an_assembly_relationship_occt_reads_wrong_is_rejected(
    tmp_path: Path, relationship: str, reason: str
) -> None:
    path = _assembly(tmp_path, "assembly.step")
    source, replaced = _RELATIONSHIP.subn(relationship, path.read_text(), count=1)
    assert replaced == 1, "write_step changed the layout this test edits"
    path.write_text(source)
    _assert_rejected(
        path,
        r"StepShape_ContextDependentShapeRepresentation \(entity \d+ in the file\): "
        rf"the relationship that places the component {reason}",
    )


@pytest.mark.parametrize("relationship", [_SIMPLE_RELATIONSHIP, _GEOMETRIC_RELATIONSHIP])
def test_a_relationship_that_places_no_component_is_accepted(
    tmp_path: Path, relationship: str
) -> None:
    """The same relationships next to an intact assembly do not change what OCCT builds."""
    path = _assembly(tmp_path, "assembly.step")
    match = _RELATIONSHIP.search(path.read_text())
    assert match is not None, "write_step changed the layout this test edits"
    _append(path, f"#9100 = {match.expand(relationship)};\n")
    assert volume_m3(read_step(path)) == pytest.approx(2 * BOX_VOLUME_M3)
    _assert_bounds(path, _ASSEMBLY_BOUNDS_M)


def _with_second_relationship(tmp_path: Path, relationship: str) -> Path:
    """The assembly with a second relationship for the component that is already placed."""
    path = _assembly(tmp_path, "assembly.step")
    source = path.read_text()
    match = _RELATIONSHIP.search(source)
    use = re.search(r"CONTEXT_DEPENDENT_SHAPE_REPRESENTATION\(#\d+,(#\d+)\)", source)
    assert match is not None, "write_step changed the layout this test edits"
    assert use is not None, "write_step changed the layout this test edits"
    _append(
        path,
        f"#9100 = {match.expand(relationship)};\n"
        f"#9101 = CONTEXT_DEPENDENT_SHAPE_REPRESENTATION(#9100,{use.group(1)});\n",
    )
    return path


def test_a_second_unresolved_relationship_of_a_placed_component_is_accepted(
    tmp_path: Path,
) -> None:
    path = _with_second_relationship(tmp_path, _GEOMETRIC_RELATIONSHIP)
    assert volume_m3(read_step(path)) == pytest.approx(2 * BOX_VOLUME_M3)
    _assert_bounds(path, _ASSEMBLY_BOUNDS_M)


def test_a_second_simple_relationship_of_a_placed_component_is_rejected(tmp_path: Path) -> None:
    """OCCT replaces the right placement by none when the simple relationship comes last."""
    path = _with_second_relationship(tmp_path, _SIMPLE_RELATIONSHIP)
    _assert_rejected(path, r".*the relationship that places the component is a simple")


@pytest.mark.parametrize(
    "context",
    [
        pytest.param("GEOMETRIC_REPRESENTATION_CONTEXT('','',2)", id="2d"),
        pytest.param(
            "( GEOMETRIC_REPRESENTATION_CONTEXT(2) REPRESENTATION_CONTEXT('','') )",
            id="2d-not-resolved",
        ),
    ],
)
@pytest.mark.parametrize("nested", [False, True])
def test_a_solid_mapped_from_a_2d_context_with_a_2d_operator_is_rejected(
    tmp_path: Path, context: str, nested: bool
) -> None:
    """OCCT builds the solid whatever the context says, and leaves the 2D operator out."""
    path = _mapped_with_target(tmp_path, _OPERATOR_2D)
    solid = "ADVANCED_BREP_SHAPE_REPRESENTATION('',(#11,#15),"
    if nested:
        _replace(path, f"{solid}#345)", "SHAPE_REPRESENTATION('',(#11,#9080),#9060)")
        _append(
            path,
            "#9080 = MAPPED_ITEM('',#9081,#11);\n#9081 = REPRESENTATION_MAP(#11,#9082);\n"
            f"#9082 = {solid}#9060);\n",
        )
    else:
        _replace(path, f"{solid}#345)", f"{solid}#9060)")
    _append(path, f"#9060 = {context};\n")
    _assert_rejected(path, r".*the mapping target is a StepGeom_CartesianTransformationOperator2d")


@pytest.mark.parametrize(
    "context",
    [
        pytest.param("PARAMETRIC_REPRESENTATION_CONTEXT() ", id="parametric"),
        pytest.param("", id="plain"),
        pytest.param(
            "GLOBAL_UNIT_ASSIGNED_CONTEXT((#9070,#9071,#9072)) "
            "PARAMETRIC_REPRESENTATION_CONTEXT() ",
            id="units-and-parametric",
        ),
    ],
)
@pytest.mark.parametrize(
    "representation",
    ["GEOMETRICALLY_BOUNDED_2D_WIREFRAME_REPRESENTATION", "SHAPE_REPRESENTATION"],
)
def test_a_scaled_2d_wireframe_next_to_the_model_is_accepted(
    tmp_path: Path, representation: str, context: str
) -> None:
    """A mapped item in a 2D shape representation may use a scaled 2D operator.

    OCCT resolves only the first of the contexts.
    """
    path = tmp_path / "wireframe.step"
    write_step(BRepPrimAPI_MakeBox(*BOX_M).Shape(), path)
    _append(
        path,
        _ENTITIES_2D
        + f"#9060 = ( GEOMETRIC_REPRESENTATION_CONTEXT(2) {context}"
        + "REPRESENTATION_CONTEXT('2D SPACE','') );\n"
        "#9070 = ( LENGTH_UNIT() NAMED_UNIT(*) SI_UNIT(.MILLI.,.METRE.) );\n"
        "#9071 = ( NAMED_UNIT(*) PLANE_ANGLE_UNIT() SI_UNIT($,.RADIAN.) );\n"
        "#9072 = ( NAMED_UNIT(*) SI_UNIT($,.STERADIAN.) SOLID_ANGLE_UNIT() );\n"
        f"#9061 = {representation}('',(#9062,#9068),#9060);\n"
        "#9062 = MAPPED_ITEM('',#9063,#9064);\n"
        "#9063 = REPRESENTATION_MAP(#9068,#9065);\n"
        "#9064 = CARTESIAN_TRANSFORMATION_OPERATOR_2D('','','',#9021,#9022,#9024,2.);\n"
        f"#9065 = {representation}('',(#9066,#9068),#9060);\n"
        "#9066 = GEOMETRIC_CURVE_SET('',(#9067));\n"
        "#9067 = CIRCLE('',#9068,50.);\n"
        "#9068 = AXIS2_PLACEMENT_2D('',#9024,#9021);\n",
    )
    _assert_bounds(path, (0.0, 0.0, 0.0, *BOX_M))


# A symbol (a line of 20 mm), a map of it, the axes and the origin of the operators below.
_SYMBOL = (
    "#9500 = CARTESIAN_POINT('',(0.,0.,0.));\n#9505 = CARTESIAN_POINT('',(20.,0.,0.));\n"
    "#9501 = DIRECTION('',(1.,0.,0.));\n#9502 = DIRECTION('',(0.,1.,0.));\n"
    "#9503 = DIRECTION('',(0.,0.,1.));\n#9504 = AXIS2_PLACEMENT_3D('',#9500,#9503,#9501);\n"
    "#9506 = POLYLINE('',(#9500,#9505));\n#9600 = GEOMETRIC_CURVE_SET('',(#9506));\n"
    "#9601 = SHAPE_REPRESENTATION('symbol',(#9504,#9600),#345);\n"
    "#9602 = REPRESENTATION_MAP(#9504,#9601);\n"
)
_MAP_OF_THE_PART = "#9607 = REPRESENTATION_MAP(#11,#10);\n"
_SCALED_3D = "CARTESIAN_TRANSFORMATION_OPERATOR_3D('','','',#9501,#9502,#9500,2.5,#9503)"
_MIRRORED_3D = (
    "CARTESIAN_TRANSFORMATION_OPERATOR_3D('','','',#9501,#9502,#9500,1.,#9509);\n"
    "#9509 = DIRECTION('',(0.,0.,-1.))"
)
_COMPLEX_2D = (
    "( CARTESIAN_TRANSFORMATION_OPERATOR(#9507,#9508,#9510,2.) "
    "CARTESIAN_TRANSFORMATION_OPERATOR_2D() FUNCTIONALLY_DEFINED_TRANSFORMATION('','') "
    "GEOMETRIC_REPRESENTATION_ITEM() REPRESENTATION_ITEM('') );\n"
    "#9507 = DIRECTION('',(1.,0.));\n#9508 = DIRECTION('',(0.,1.));\n"
    "#9510 = CARTESIAN_POINT('',(0.,0.))"
)
# The symbol placed in a representation that is itself mapped by #9612.
_NESTED_SYMBOL = (
    "#9605 = SHAPE_REPRESENTATION('',(#9504,#9604),#345);\n"
    "#9611 = REPRESENTATION_MAP(#9504,#9605);\n#9612 = MAPPED_ITEM('',#9611,#9504);\n"
)


def _box_with(tmp_path: Path, source: str, operator: str, user: str) -> Path:
    """The box and a mapped item #9604 of ``source`` with ``operator``, used by ``user``."""
    path = tmp_path / "drawing.step"
    write_step(BRepPrimAPI_MakeBox(*BOX_M).Shape(), path)
    assert _BREP_REPRESENTATION in path.read_text(), "write_step changed the layout"
    _append(
        path,
        _SYMBOL
        + _MAP_OF_THE_PART
        + f"#9603 = {operator};\n#9604 = MAPPED_ITEM('',{source},#9603);\n"
        + user,
    )
    return path


@pytest.mark.parametrize(
    "operator",
    [
        pytest.param(_SCALED_3D, id="scaled"),
        pytest.param(_MIRRORED_3D, id="mirrored"),
        pytest.param(_COMPLEX_2D, id="complex-2d"),
    ],
)
@pytest.mark.parametrize("source", ["#9602", "#9607"], ids=["symbol", "part"])
@pytest.mark.parametrize(
    "user",
    [
        pytest.param("#9605 = DRAUGHTING_MODEL('',(#9504,#9604),#345);\n", id="drawing"),
        pytest.param("#9605 = DRAWING_SHEET_REVISION('',(#9604),#345,'1');\n", id="sheet"),
        pytest.param(
            _NESTED_SYMBOL + "#9613 = DRAUGHTING_MODEL('',(#9504,#9612),#345);\n",
            id="nested-in-a-drawing",
        ),
        pytest.param("#9605 = SHAPE_REPRESENTATION('',(#9504,#9604),#345);\n", id="not-used"),
    ],
)
def test_a_placement_occt_builds_no_shape_from_is_accepted(
    tmp_path: Path, source: str, operator: str, user: str
) -> None:
    """A drawing next to the model shows a symbol or a view of the part at a scale (#2290)."""
    path = _box_with(tmp_path, source, operator, user)
    assert volume_m3(read_step(path)) == pytest.approx(BOX_VOLUME_M3)
    _assert_bounds(path, (0.0, 0.0, 0.0, *BOX_M))


# Both ways that tie a representation to the product of the box.
_DEFINES_THE_PART = "SHAPE_DEFINITION_REPRESENTATION(#4,{0})"
_RELATES_TO_THE_PART = "SHAPE_REPRESENTATION_RELATIONSHIP('','',#10,{0})"


@pytest.mark.parametrize("tie", [_DEFINES_THE_PART, _RELATES_TO_THE_PART], ids=["sdr", "srr"])
@pytest.mark.parametrize("nested", [False, True])
@pytest.mark.parametrize(
    ("operator", "reason"),
    [
        pytest.param(_SCALED_3D, r"the transformation scales by 2\.5", id="scaled"),
        pytest.param(_MIRRORED_3D, "the axes of the transformation form a left", id="mirrored"),
        pytest.param(_COMPLEX_2D, "the transformation is missing or OCCT does not", id="complex"),
    ],
)
def test_a_placement_that_a_product_and_a_drawing_use_is_rejected(
    tmp_path: Path, tie: str, nested: bool, operator: str, reason: str
) -> None:
    """The drawing next to it does not hide a placement that OCCT builds."""
    user = _NESTED_SYMBOL + "#9613 = DRAUGHTING_MODEL('',(#9604,#9612),#345);\n"
    if nested:
        user += "#9614 = SHAPE_REPRESENTATION('',(#9504,#9612),#345);\n"
    user += f"#9615 = {tie.format('#9614' if nested else '#9605')};\n"
    path = _box_with(tmp_path, "#9607", operator, user)
    _assert_rejected(path, rf"StepRepr_MappedItem \(entity \d+ in the file\): {reason}")


def test_a_scaled_symbol_with_an_unresolved_context_is_rejected(tmp_path: Path) -> None:
    """OCCT builds its curves at the wrong scale, although the context does not say it is 3D."""
    user = (
        "#9605 = SHAPE_REPRESENTATION('',(#9504,#9604),#345);\n"
        "#9606 = SHAPE_DEFINITION_REPRESENTATION(#4,#9605);\n"
        "#9700 = ( GEOMETRIC_REPRESENTATION_CONTEXT(3) PARAMETRIC_REPRESENTATION_CONTEXT() "
        "REPRESENTATION_CONTEXT('','') );\n"
    )
    path = _box_with(tmp_path, "#9602", _SCALED_3D, user)
    _replace(path, "'symbol',(#9504,#9600),#345)", "'symbol',(#9504,#9600),#9700)")
    _assert_rejected(path, r".*the transformation scales by 2\.5")


def test_a_scaled_mapped_solid_in_a_component_of_an_assembly_is_rejected(tmp_path: Path) -> None:
    path = _assembly(tmp_path, "assembly.step")
    source, replaced = re.subn(
        r"= ADVANCED_BREP_SHAPE_REPRESENTATION\('',\((#\d+),(#\d+)\),(#\d+)\);",
        r"= SHAPE_REPRESENTATION('',(\1,#9604),\3);\n"
        r"#9608 = ADVANCED_BREP_SHAPE_REPRESENTATION('',(\1,\2),\3);\n"
        r"#9602 = REPRESENTATION_MAP(\1,#9608);\n"
        f"#9604 = MAPPED_ITEM('',#9602,#9603);\n#9603 = {_SCALED_3D};\n"
        "#9500 = CARTESIAN_POINT('',(0.,0.,0.));\n#9501 = DIRECTION('',(1.,0.,0.));\n"
        "#9502 = DIRECTION('',(0.,1.,0.));\n#9503 = DIRECTION('',(0.,0.,1.));",
        path.read_text(),
        count=1,
    )
    assert replaced == 1, "write_step changed the layout this test edits"
    path.write_text(source)
    _assert_rejected(path, r".*the transformation scales by 2\.5")


# A shell of the box as a surface model, and the map #9602 of a representation with it.
_SURFACE_MODEL = "#9511 = SHELL_BASED_SURFACE_MODEL('',(#16));\n"
_SURFACE = "MANIFOLD_SURFACE_SHAPE_REPRESENTATION('',(#9504,#9511),#345)"
_OUTER = "SHAPE_REPRESENTATION('',(#9504,#9604),#345)"
_DEFINITION = "SHAPE_DEFINITION_REPRESENTATION(#4,#9605)"


@pytest.mark.parametrize(
    ("mapped", "outer", "tie"),
    [
        pytest.param(
            _SURFACE,
            _OUTER,
            "( PROPERTY_DEFINITION_REPRESENTATION(#4,#9605) SHAPE_DEFINITION_REPRESENTATION() )",
            id="complex-definition",
        ),
        pytest.param(
            _SURFACE,
            _OUTER,
            "( GEOMETRIC_REPRESENTATION_RELATIONSHIP() REPRESENTATION_RELATIONSHIP('','',#10,#9605)"
            " SHAPE_REPRESENTATION_RELATIONSHIP() )",
            id="complex-relationship",
        ),
        pytest.param(_SURFACE, _OUTER, "PROPERTY_DEFINITION_REPRESENTATION(#4,#9605)", id="pdr"),
        pytest.param(
            _SURFACE, "REPRESENTATION('',(#9504,#9604),#345)", _DEFINITION, id="plain-outer"
        ),
        pytest.param(
            _SURFACE,
            "( MANIFOLD_SURFACE_SHAPE_REPRESENTATION() REPRESENTATION('',(#9504,#9604),#345) "
            "SHAPE_REPRESENTATION() )",
            _DEFINITION,
            id="complex-outer",
        ),
        pytest.param(
            "REPRESENTATION('',(#9504,#9511),#345)", _OUTER, _DEFINITION, id="plain-mapped"
        ),
        pytest.param(
            "( MANIFOLD_SURFACE_SHAPE_REPRESENTATION() REPRESENTATION('',(#9504,#9511),#345) "
            "SHAPE_REPRESENTATION() )",
            _OUTER,
            _DEFINITION,
            id="complex-mapped",
        ),
        pytest.param(
            _SURFACE,
            "SHAPE_REPRESENTATION('',(#9504,#9620),#345);\n#9620 = STYLED_ITEM('',(),#9604)",
            _DEFINITION,
            id="styled",
        ),
    ],
)
def test_a_scaled_surface_that_occt_may_leave_out_is_rejected(
    tmp_path: Path, mapped: str, outer: str, tie: str
) -> None:
    """The product asks for the surface, but OCCT drops it without a message (#2290)."""
    user = f"{_SURFACE_MODEL}#9605 = {outer};\n#9606 = {tie};\n"
    path = _box_with(tmp_path, "#9602", _SCALED_3D, user)
    _replace(path, "SHAPE_REPRESENTATION('symbol',(#9504,#9600),#345)", mapped)
    _assert_rejected(path, r".*the transformation scales by 2\.5")


@pytest.mark.parametrize(
    "drawing",
    [
        "( CHARACTERIZED_OBJECT('','') CHARACTERIZED_REPRESENTATION() DRAUGHTING_MODEL() "
        "REPRESENTATION('',(#9504,#9604),#345) )",
        # A combination OCCT has no class for.
        "( DRAUGHTING_MODEL() REPRESENTATION('',(#9504,#9604),#345) SHAPE_REPRESENTATION() "
        "TESSELLATED_SHAPE_REPRESENTATION() )",
    ],
    ids=["resolved", "not-resolved"],
)
def test_a_scaled_view_in_a_drawing_tied_to_the_product_is_accepted(
    tmp_path: Path, drawing: str
) -> None:
    """AP242 ties a drawing written as a complex entity to the product and to its shape."""
    user = (
        f"#9605 = {drawing};\n#9606 = PROPERTY_DEFINITION_REPRESENTATION(#4,#9605);\n"
        "#9608 = ( MECHANICAL_DESIGN_AND_DRAUGHTING_RELATIONSHIP() "
        "REPRESENTATION_RELATIONSHIP('','',#9605,#10) );\n"
    )
    path = _box_with(tmp_path, "#9607", _SCALED_3D, user)
    _assert_bounds(path, (0.0, 0.0, 0.0, *BOX_M))


def test_a_2d_operator_in_a_2d_representation_of_the_product_is_accepted(tmp_path: Path) -> None:
    user = (
        "#9605 = SHAPE_REPRESENTATION('',(#9504,#9604),#345);\n"
        "#9606 = SHAPE_DEFINITION_REPRESENTATION(#4,#9605);\n"
        "#9700 = GEOMETRIC_REPRESENTATION_CONTEXT('','',2);\n" + _ENTITIES_2D
    )
    path = _box_with(tmp_path, "#9602", _OPERATOR_2D, user)
    _replace(path, "'symbol',(#9504,#9600),#345)", "'symbol',(#9504,#9600),#9700)")
    assert volume_m3(read_step(path)) == pytest.approx(BOX_VOLUME_M3)
