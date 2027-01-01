"""Characterization tests of the STEP reader for assemblies, several bodies and bare shells.

They record what the reader does today (volume, bounding box, import warnings, placement of
instances); they are not a specification. If a result is wrong, the test says so and is
marked ``xfail(strict=True)``, and the fix belongs in a separate change.

All STEP files are generated in ``tmp_path`` with OCP, in millimeters; no CAD files are
committed.
"""

from pathlib import Path

import numpy as np
import pytest
from OCP.BRep import BRep_Builder
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
from OCP.BRepBuilderAPI import (
    BRepBuilderAPI_MakeSolid,
    BRepBuilderAPI_Sewing,
    BRepBuilderAPI_Transform,
)
from OCP.BRepPrimAPI import (
    BRepPrimAPI_MakeBox,
    BRepPrimAPI_MakeCylinder,
    BRepPrimAPI_MakeSphere,
)
from OCP.gp import gp_Ax1, gp_Dir, gp_Pnt, gp_Trsf, gp_Vec
from OCP.STEPCAFControl import STEPCAFControl_Writer
from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer
from OCP.TCollection import TCollection_ExtendedString
from OCP.TDocStd import TDocStd_Document
from OCP.TopAbs import TopAbs_FACE, TopAbs_SHELL, TopAbs_SOLID
from OCP.TopExp import TopExp_Explorer
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS, TopoDS_Compound, TopoDS_Shape
from OCP.XCAFApp import XCAFApp_Application
from OCP.XCAFDoc import XCAFDoc_DocumentTool

from mrfoundry.cad import StepReader
from mrfoundry.geometry.model_readers import SurfaceMeshReadResult
from mrfoundry.geometry.surface_mesh import ImportWarningCode
from mrfoundry.mesh import VolumeMethod
from mrfoundry.workflow import analyze_casting_model

# Box edge lengths in millimeters (the unit the files are written in) and in meters.
BOX_MM = (100.0, 50.0, 20.0)
BOX_M = tuple(edge / 1000.0 for edge in BOX_MM)
BOX_VOLUME_M3 = float(np.prod(BOX_M))
GAP_MM = 300.0  # distance between the two instances along x
ATOL_M = 1e-9
RTOL = 1e-9


def _box() -> TopoDS_Shape:
    return BRepPrimAPI_MakeBox(*BOX_MM).Shape()


def _translation(x_mm: float, y_mm: float, z_mm: float) -> gp_Trsf:
    trsf = gp_Trsf()
    trsf.SetTranslation(gp_Vec(x_mm, y_mm, z_mm))
    return trsf


def _quarter_turn_about_z_then_move(x_mm: float) -> gp_Trsf:
    rotation = gp_Trsf()
    rotation.SetRotation(gp_Ax1(gp_Pnt(0.0, 0.0, 0.0), gp_Dir(0.0, 0.0, 1.0)), np.pi / 2)
    return _translation(x_mm, 0.0, 0.0).Multiplied(rotation)


def _write_assembly(path: Path, placements: list[gp_Trsf]) -> Path:
    """Write an XCAF assembly with one instance of a single box part per placement."""
    application = XCAFApp_Application.GetApplication_s()
    document = TDocStd_Document(TCollection_ExtendedString("XmlOcaf"))
    application.NewDocument(TCollection_ExtendedString("MDTV-XCAF"), document)
    shape_tool = XCAFDoc_DocumentTool.ShapeTool_s(document.Main())
    part = shape_tool.AddShape(_box(), False)
    assembly = shape_tool.NewShape()
    for placement in placements:
        shape_tool.AddComponent(assembly, part, TopLoc_Location(placement))
    shape_tool.UpdateAssemblies()
    writer = STEPCAFControl_Writer()
    assert writer.Transfer(document, STEPControl_AsIs)
    writer.Write(str(path))
    return path


def _write_shape(path: Path, shape: TopoDS_Shape) -> Path:
    writer = STEPControl_Writer()
    writer.Transfer(shape, STEPControl_AsIs)
    writer.Write(str(path))
    return path


def _compound(shapes: list[TopoDS_Shape]) -> TopoDS_Compound:
    builder = BRep_Builder()
    compound = TopoDS_Compound()
    builder.MakeCompound(compound)
    for shape in shapes:
        builder.Add(compound, shape)
    return compound


def _moved(shape: TopoDS_Shape, trsf: gp_Trsf) -> TopoDS_Shape:
    return BRepBuilderAPI_Transform(shape, trsf, True).Shape()


def _read(path: Path) -> SurfaceMeshReadResult:
    return StepReader().read(path, None)


def _codes(result: SurfaceMeshReadResult) -> list[ImportWarningCode]:
    return [warning.code for warning in result.warnings]


def _x_clusters_m(result: SurfaceMeshReadResult) -> list[tuple[float, float]]:
    """(min x, max x) of each group of vertices separated by a gap along x, in meters."""
    xs = np.unique(np.round(result.mesh.vertices_m[:, 0], 9))
    gaps = np.flatnonzero(np.diff(xs) > 1.2 * BOX_M[0])
    starts = np.concatenate([[0], gaps + 1])
    ends = np.concatenate([gaps, [len(xs) - 1]])
    return [(float(xs[s]), float(xs[e])) for s, e in zip(starts, ends, strict=True)]


def test_assembly_with_two_instances_of_one_part_places_both_instances(tmp_path: Path) -> None:
    path = _write_assembly(
        tmp_path / "assembly.step", [_translation(0, 0, 0), _translation(GAP_MM, 0, 0)]
    )
    result = _read(path)
    mesh = result.mesh

    assert mesh.is_watertight
    assert mesh.volume_m3 == pytest.approx(2 * BOX_VOLUME_M3, rel=RTOL)
    np.testing.assert_allclose(
        mesh.bounds_m,
        [[0.0, 0.0, 0.0], [GAP_MM / 1000.0 + BOX_M[0], BOX_M[1], BOX_M[2]]],
        atol=ATOL_M,
    )
    first, second = _x_clusters_m(result)
    np.testing.assert_allclose(first, (0.0, BOX_M[0]), atol=ATOL_M)
    np.testing.assert_allclose(second, (GAP_MM / 1000.0, GAP_MM / 1000.0 + BOX_M[0]), atol=ATOL_M)
    assert result.warnings == ()
    assert result.source_unit == "mm"
    assert result.parameters["collapsed_triangles_removed"] == 0


def test_assembly_instance_rotation_is_applied(tmp_path: Path) -> None:
    # The second instance is turned by 90 degrees about z, so its x extent is the box's y
    # edge and its y extent is the box's x edge.
    path = _write_assembly(
        tmp_path / "rotated.step", [_translation(0, 0, 0), _quarter_turn_about_z_then_move(GAP_MM)]
    )
    result = _read(path)

    assert result.mesh.volume_m3 == pytest.approx(2 * BOX_VOLUME_M3, rel=RTOL)
    first, second = _x_clusters_m(result)
    np.testing.assert_allclose(first, (0.0, BOX_M[0]), atol=ATOL_M)
    # A quarter turn maps x to y and y to -x, so the box spans [-50, 0] mm in x before the move.
    np.testing.assert_allclose(second, (GAP_MM / 1000.0 - BOX_M[1], GAP_MM / 1000.0), atol=ATOL_M)
    np.testing.assert_allclose(result.mesh.extent_m[1], BOX_M[0], atol=ATOL_M)
    assert result.warnings == ()


def test_assembly_with_coincident_instances_is_flagged_as_overlapping(tmp_path: Path) -> None:
    # Two instances at the same place: the reader neither merges nor rejects them. Each one
    # is closed (issue #2258), so the only warning is "overlapping shells" (not "not
    # watertight"), and the signed volume still counts the box twice.
    path = _write_assembly(tmp_path / "coincident.step", [_translation(0, 0, 0)] * 2)
    result = _read(path)

    assert result.mesh.volume_m3 == pytest.approx(2 * BOX_VOLUME_M3, rel=RTOL)
    np.testing.assert_allclose(result.mesh.extent_m, BOX_M, atol=ATOL_M)
    assert result.mesh.is_watertight
    assert _codes(result) == [ImportWarningCode.OVERLAPPING_SHELLS]


def test_compound_of_two_disjoint_solids_is_one_surface_with_both_bodies(tmp_path: Path) -> None:
    compound = _compound([_box(), _moved(_box(), _translation(GAP_MM, 0, 0))])
    result = _read(_write_shape(tmp_path / "compound.step", compound))
    mesh = result.mesh

    assert mesh.is_watertight
    assert mesh.volume_m3 == pytest.approx(2 * BOX_VOLUME_M3, rel=RTOL)
    np.testing.assert_allclose(
        mesh.bounds_m,
        [[0.0, 0.0, 0.0], [GAP_MM / 1000.0 + BOX_M[0], BOX_M[1], BOX_M[2]]],
        atol=ATOL_M,
    )
    assert len(_x_clusters_m(result)) == 2
    # No warning tells the user that the file holds several separate bodies.
    assert result.warnings == ()


def test_compound_of_overlapping_solids_warns_about_the_overlap(tmp_path: Path) -> None:
    compound = _compound([_box(), _moved(_box(), _translation(BOX_MM[0] / 2, 0, 0))])
    result = _read(_write_shape(tmp_path / "overlap.step", compound))

    assert _codes(result) == [ImportWarningCode.OVERLAPPING_SHELLS]
    # The enclosed volume counts the overlap twice.
    assert result.mesh.volume_m3 == pytest.approx(2 * BOX_VOLUME_M3, rel=RTOL)


Corner = tuple[float, float, float]


def _box_between(lo_mm: Corner, hi_mm: Corner) -> TopoDS_Shape:
    return BRepPrimAPI_MakeBox(gp_Pnt(*lo_mm), gp_Pnt(*hi_mm)).Shape()


def _boxes_between(*corners: tuple[Corner, Corner]) -> list[TopoDS_Shape]:
    return [_box_between(lo, hi) for lo, hi in corners]


def _riser_and_sleeve() -> list[TopoDS_Shape]:
    """A riser cylinder (r 30 mm) and a sleeve tube around it (r 30-40 mm), 100 mm high."""
    riser = BRepPrimAPI_MakeCylinder(30.0, 100.0).Shape()
    outer = BRepPrimAPI_MakeCylinder(40.0, 100.0).Shape()
    sleeve = BRepAlgoAPI_Cut(outer, BRepPrimAPI_MakeCylinder(30.0, 100.0).Shape()).Shape()
    return [riser, sleeve]


@pytest.mark.parametrize(
    ("corners", "volume_m3", "shared_edges"),
    [
        ((((0, 0, 0), (100, 100, 100)), ((0, 0, 100), (100, 100, 150))), 1.5e-3, 5),
        ((((0, 0, 0), (100, 100, 100)), ((100, 100, 0), (200, 200, 100))), 2e-3, 1),
        ((((0, 0, 0), (50, 100, 20)), ((50, 0, 0), (100, 100, 20))), 2e-4, 5),
    ],
    ids=["same-footprint-riser", "shared-edge", "split-plate"],
)
def test_compound_of_touching_boxes_is_watertight(
    tmp_path: Path,
    corners: tuple[tuple[Corner, Corner], ...],
    volume_m3: float,
    shared_edges: int,
) -> None:
    # Issue #242, finding 1: the solids share vertices along the edges where they touch.
    result = _read(_write_shape(tmp_path / "touching.step", _compound(_boxes_between(*corners))))

    assert result.warnings == ()
    assert result.mesh.is_watertight
    assert result.mesh.volume_m3 == pytest.approx(volume_m3, rel=RTOL)
    assert result.parameters["touching_body_edges_separated"] == shared_edges


def test_riser_and_sleeve_sharing_the_cylinder_face_are_watertight(tmp_path: Path) -> None:
    # Issue #242, finding 1: the sleeve's inner face is the riser's cylinder face.
    result = _read(_write_shape(tmp_path / "sleeve.step", _compound(_riser_and_sleeve())))

    assert result.warnings == ()
    assert result.mesh.is_watertight
    # The tessellation of the cylinder faces loses a little volume.
    assert result.mesh.volume_m3 == pytest.approx(np.pi * 0.04**2 * 0.1, rel=1e-2)
    separated = result.parameters["touching_body_edges_separated"]
    assert isinstance(separated, int)
    assert separated > 0


def test_closed_shell_without_a_solid_reads_like_the_solid(tmp_path: Path) -> None:
    explorer = TopExp_Explorer(_box(), TopAbs_SHELL)
    shell = explorer.Current()
    assert shell.ShapeType() == TopAbs_SHELL
    result = _read(_write_shape(tmp_path / "shell.step", shell))
    mesh = result.mesh

    assert mesh.is_watertight
    assert mesh.volume_m3 == pytest.approx(BOX_VOLUME_M3, rel=RTOL)
    np.testing.assert_allclose(mesh.extent_m, BOX_M, atol=ATOL_M)
    # A closed shell is indistinguishable from a solid: nothing says the file has no solid.
    assert result.warnings == ()


def _open_shell(box: TopoDS_Shape) -> TopoDS_Shape:
    """Five of the six faces of a box, sewn into one shell: 4 of its edges are open."""
    sewing = BRepBuilderAPI_Sewing()
    explorer = TopExp_Explorer(box, TopAbs_FACE)
    for _ in range(5):
        sewing.Add(explorer.Current())
        explorer.Next()
    sewing.Perform()
    return sewing.SewedShape()


def test_open_shell_warns_that_it_is_not_watertight(tmp_path: Path) -> None:
    result = _read(_write_shape(tmp_path / "open_shell.step", _open_shell(_box())))

    assert not result.mesh.is_watertight
    assert _codes(result) == [ImportWarningCode.NOT_WATERTIGHT]
    assert "4 edges" in result.warnings[0].message
    np.testing.assert_allclose(result.mesh.extent_m, BOX_M, atol=ATOL_M)


# --- Solids that touch along a curved face which they mesh differently ---------------------
#
# Issue #2258 was found with these models. Today the reader separates them by the rest of their
# surface (mrfoundry.geometry.mesh_cleanup), so they do not reach the merge within each solid;
# they guard the import and the analysis of the whole model.

BALL_RADIUS_MM = 30.0
BLOCK_MM = (100.0, 100.0, 50.0)
# The ball fills its socket, so the solids together are the block and half of the ball.
BALL_AND_BLOCK_VOLUME_M3 = float(np.prod(BLOCK_MM) + 2.0 / 3.0 * np.pi * BALL_RADIUS_MM**3) * 1e-9
# Both solids: the box without the disk of the socket's rim, the socket and the whole ball.
BALL_AND_BLOCK_AREA_M2 = (
    float(4.0e4 - np.pi * BALL_RADIUS_MM**2 + (2.0 + 4.0) * np.pi * BALL_RADIUS_MM**2) * 1e-6
)
# Chords cut off a little of each curved face.
TESSELLATION_RTOL = 1e-2


def _ball_in_socket() -> list[TopoDS_Shape]:
    """A block with a half-ball socket in its top face, and the ball that fills the socket."""
    x, y, z = BLOCK_MM
    block = _box_between((-x / 2, -y / 2, -z), (x / 2, y / 2, 0.0))
    socket = BRepPrimAPI_MakeSphere(BALL_RADIUS_MM).Shape()
    ball = BRepPrimAPI_MakeSphere(BALL_RADIUS_MM).Shape()
    return [BRepAlgoAPI_Cut(block, socket).Shape(), ball]


def _rotation(axis: Corner, angle_deg: float) -> gp_Trsf:
    trsf = gp_Trsf()
    trsf.SetRotation(gp_Ax1(gp_Pnt(0, 0, 0), gp_Dir(*axis)), float(np.radians(angle_deg)))
    return trsf


def _read_shapes(path: Path, shapes: list[TopoDS_Shape]) -> SurfaceMeshReadResult:
    return _read(_write_shape(path, _compound(shapes)))


@pytest.mark.parametrize(
    ("axis", "angle_deg"),
    [
        ((0, 0, 1), 0.0),
        ((1, 0, 0), 90.0),
        ((0, 1, 0), 35.0),
        ((1, 2, 3), 50.0),
        ((3, -1, 2), 130.0),
        ((-2, 1, 1), 200.0),
    ],
)
def test_ball_in_a_matching_socket_is_watertight(
    tmp_path: Path, axis: Corner, angle_deg: float
) -> None:
    pose = _rotation(axis, angle_deg)
    shapes = [_moved(shape, pose) for shape in _ball_in_socket()]
    result = _read_shapes(tmp_path / "ball.step", shapes)

    assert result.mesh.is_watertight
    # The chords of the two meshes cross, which is reported as an overlap (#2257).
    assert set(_codes(result)) <= {ImportWarningCode.OVERLAPPING_SHELLS}
    assert result.mesh.volume_m3 == pytest.approx(BALL_AND_BLOCK_VOLUME_M3, rel=TESSELLATION_RTOL)
    assert result.mesh.area_m2 == pytest.approx(BALL_AND_BLOCK_AREA_M2, rel=TESSELLATION_RTOL)
    # The triangles at the poles of the ball and of the socket are still removed.
    assert result.parameters["collapsed_triangles_removed"] == 3


def test_ball_in_a_matching_socket_can_be_analyzed(tmp_path: Path) -> None:
    mesh = _read_shapes(tmp_path / "ball.step", _ball_in_socket()).mesh
    modulus = analyze_casting_model(mesh, 2.5e-3).modulus

    assert modulus.volume_m3 == pytest.approx(BALL_AND_BLOCK_VOLUME_M3, rel=TESSELLATION_RTOL)
    assert modulus.surface_area_m2 == pytest.approx(BALL_AND_BLOCK_AREA_M2, rel=TESSELLATION_RTOL)


def test_cooling_area_of_a_ball_in_a_socket_leaves_out_the_surface_between_them(
    tmp_path: Path,
) -> None:
    mesh = _read_shapes(tmp_path / "ball.step", _ball_in_socket()).mesh
    modulus = analyze_casting_model(mesh, 2.5e-3).modulus

    # The socket and the lower half of the ball touch: together one whole sphere.
    contact_area_m2 = float(4.0 * np.pi * BALL_RADIUS_MM**2) * 1e-6
    assert modulus.cooling_area_m2 == pytest.approx(
        BALL_AND_BLOCK_AREA_M2 - contact_area_m2, rel=2e-2
    )


# --- Solids that share all edges around a face, and a solid that is stored twice (#2258) ---


@pytest.mark.parametrize(
    ("second_mm", "volume_mm3", "area_mm2"),
    [
        # The same box again: the metal is one box of 60 x 30 x 40 mm.
        ((60, 30, 40), 60 * 30 * 40, 2 * (60 * 30 + 60 * 40 + 30 * 40)),
        # A lower box on the same base, inside the first one.
        ((60, 30, 25), 60 * 30 * 40, 2 * (60 * 30 + 60 * 40 + 30 * 40)),
        # An L of equal height; the boxes share the edge at the origin and no whole face, so the
        # reader separates them without the merge within each solid.
        ((30, 60, 40), 2700 * 40, 2 * 2700 + 240 * 40),
    ],
    ids=["coincident", "same base", "shared edge"],
)
def test_modulus_of_overlapping_solids_that_share_an_edge_is_that_of_their_union(
    tmp_path: Path, second_mm: Corner, volume_mm3: float, area_mm2: float
) -> None:
    # The modulus must count neither the overlap twice nor the surface inside the metal (#2192).
    boxes = [_box_between((0, 0, 0), (60, 30, 40)), _box_between((0, 0, 0), second_mm)]
    result = _read_shapes(tmp_path / "overlap.step", boxes)
    modulus = analyze_casting_model(result.mesh, 2.5e-3).modulus

    assert _codes(result) == [ImportWarningCode.OVERLAPPING_SHELLS]
    assert modulus.modulus_m == pytest.approx(volume_mm3 / area_mm2 * 1e-3, rel=1e-6)


@pytest.mark.parametrize("pose", [((0, 0, 1), 0.0), ((1, 2, 3), 50.0)], ids=["plain", "turned"])
@pytest.mark.parametrize("second_height_mm", [100.0, 60.0], ids=["stored twice", "same base"])
def test_modulus_of_cylinders_on_the_same_base_circle_is_that_of_the_higher_one(
    tmp_path: Path, second_height_mm: float, pose: tuple[Corner, float]
) -> None:
    radius_mm, height_mm = 30.0, 100.0
    cylinders = [
        _moved(BRepPrimAPI_MakeCylinder(radius_mm, height).Shape(), _rotation(*pose))
        for height in (height_mm, second_height_mm)
    ]
    result = _read_shapes(tmp_path / "cylinders.step", cylinders)
    modulus = analyze_casting_model(result.mesh, 2.5e-3).modulus

    assert result.mesh.is_watertight
    assert _codes(result) == [ImportWarningCode.OVERLAPPING_SHELLS]
    # The volume is that of the union, although the bodies overlap (issue #1070), so there is
    # nothing to warn about. What is left of the error is the facets of the round face.
    assert modulus.volume_method is VolumeMethod.CUT_CELL_FRACTIONS
    assert modulus.warnings == ()
    exact_m = radius_mm * height_mm / (2.0 * (radius_mm + height_mm)) * 1e-3
    assert modulus.modulus_m == pytest.approx(exact_m, rel=3e-3)


@pytest.mark.parametrize("angle_deg", [0.0, 180.0], ids=["same mesh", "turned"])
def test_modulus_of_a_ball_stored_twice_is_that_of_one_ball(
    tmp_path: Path, angle_deg: float
) -> None:
    # Turned by 180 degrees, the second ball meshes the same surface differently: the cooling area
    # was then grossly wrong (#2601), which gave a modulus of 364.5 mm instead of 10 mm. The reader
    # separates that model without the merge within each solid; the one that is not turned needs it.
    ball = BRepPrimAPI_MakeSphere(BALL_RADIUS_MM).Shape()
    path = _write_shape(
        tmp_path / "balls.step", _compound([ball, _moved(ball, _rotation((1, 0, 0), angle_deg))])
    )
    # Coarse triangles keep the test fast.
    reader = StepReader(relative_linear_deflection=5e-3, angular_deflection_rad=0.7)
    result = reader.read(path, None)
    modulus = analyze_casting_model(result.mesh, 5e-3).modulus

    assert _codes(result) == [ImportWarningCode.OVERLAPPING_SHELLS]
    # V/A of a ball is a third of its radius.
    assert modulus.modulus_m == pytest.approx(BALL_RADIUS_MM / 3.0 * 1e-3, rel=2e-2)


# Two boxes at the same place share every edge whatever the tessellation tolerance is, so
# with them the reader always has to merge the vertices of each solid on its own.


def test_open_solid_next_to_solids_that_share_edges_is_still_not_watertight(
    tmp_path: Path,
) -> None:
    shell = _open_shell(_moved(_box(), _translation(GAP_MM, 0, 0)))
    solid = BRepBuilderAPI_MakeSolid(TopoDS.Shell(shell)).Solid()
    assert solid.ShapeType() == TopAbs_SOLID
    result = _read_shapes(tmp_path / "open_solid.step", [_box(), _box(), solid])

    assert not result.mesh.is_watertight
    assert _codes(result) == [ImportWarningCode.NOT_WATERTIGHT]
    # Only the edges that are really open are counted.
    assert "(4 edges" in result.warnings[0].message


def test_loose_closed_shell_next_to_solids_that_share_edges_is_kept(tmp_path: Path) -> None:
    # The faces outside every solid are read too, and merged with each other.
    shell = TopExp_Explorer(_moved(_box(), _translation(GAP_MM, 0, 0)), TopAbs_SHELL).Current()
    result = _read_shapes(tmp_path / "shell.step", [_box(), _box(), shell])

    assert result.mesh.is_watertight
    assert result.mesh.volume_m3 == pytest.approx(3 * BOX_VOLUME_M3, rel=RTOL)
