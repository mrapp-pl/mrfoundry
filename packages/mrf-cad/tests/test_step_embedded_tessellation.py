"""Tests for STEP files that carry an AP242 tessellation (issue #834).

OCCT reads a tessellation stored in a STEP file onto the faces with a deflection of
``0.0``. A face that also has a surface must still be triangulated at the requested
deflection; a face without a surface (a tessellation-only file) keeps the triangulation
from the file. All STEP files are generated in ``tmp_path``; no CAD files are committed.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from OCP.BRep import BRep_Builder, BRep_Tool
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.gp import gp_Pnt
from OCP.Interface import Interface_Static
from OCP.Poly import Poly_Triangle, Poly_Triangulation
from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer
from OCP.TopAbs import TopAbs_FACE
from OCP.TopExp import TopExp_Explorer
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS, TopoDS_Face, TopoDS_Shape

from mrfoundry.cad import StepReader, make_t0_solid, read_step, tessellate, write_step
from mrfoundry.geometry import t0
from mrfoundry.geometry.model_readers import ModelImportError
from mrfoundry.geometry.surface_mesh import ImportWarningCode

_RADIUS_M = 0.05
# Deflection of the tessellation embedded in the file; coarser than StepReader's default.
_EMBEDDED_DEFLECTION_M = 1e-3
_ANGULAR_DEFLECTION_RAD = 0.5
_CUBE_EDGE_M = 0.1

_to_face = getattr(TopoDS, "Face", None) or TopoDS.Face_s


@contextmanager
def _writer_statics(**values: str) -> Iterator[None]:
    """Set STEP writer statics and restore their previous values afterwards."""
    STEPControl_Writer()  # initializes the STEP statics
    previous = {name: Interface_Static.CVal_s(name) for name in values}
    try:
        for name, value in values.items():
            assert Interface_Static.SetCVal_s(name, value)
        yield
    finally:
        for name, value in previous.items():
            Interface_Static.SetCVal_s(name, value)


def _write_ap242(shape: TopoDS_Shape, path: Path, tessellated: str) -> None:
    with _writer_statics(
        **{"write.step.schema": "AP242DIS", "write.step.tessellated": tessellated}
    ):
        writer = STEPControl_Writer()
        writer.Model().SetLocalLengthUnit(1000.0)
        writer.Transfer(shape, STEPControl_AsIs)
        writer.Write(str(path))


def _sphere_with_embedded_tessellation(path: Path) -> Path:
    """Write a sphere as B-rep plus an AP242 tessellation, as CAD systems can export it."""
    meshed = make_t0_solid(t0.sphere(_RADIUS_M))
    BRepMesh_IncrementalMesh(meshed, _EMBEDDED_DEFLECTION_M, False, _ANGULAR_DEFLECTION_RAD, False)
    _write_ap242(meshed, path, "On")
    return path


def _tessellation_only_cube(path: Path) -> Path:
    """Write a cube as one face with a triangulation and no surface."""
    corners = [
        (x, y, z)
        for x in (0.0, _CUBE_EDGE_M)
        for y in (0.0, _CUBE_EDGE_M)
        for z in (0.0, _CUBE_EDGE_M)
    ]
    quads = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]
    triangulation = Poly_Triangulation(len(corners), 2 * len(quads), False)
    for index, corner in enumerate(corners, start=1):
        triangulation.SetNode(index, gp_Pnt(*corner))
    index = 1
    for a, b, c, d in quads:
        for triangle in ((a, b, c), (a, c, d)):
            triangulation.SetTriangle(index, Poly_Triangle(*(i + 1 for i in triangle)))
            index += 1
    face = TopoDS_Face()
    BRep_Builder().MakeFace(face, triangulation)
    _write_ap242(face, path, "OnNoBRep")
    return path


def _tessellation_only_triangles(
    path: Path, triangles: list[tuple[tuple[float, float, float], ...]]
) -> Path:
    """Write one face without a surface, with the given triangles (corners in meters)."""
    triangulation = Poly_Triangulation(3 * len(triangles), len(triangles), False)
    for number, corners in enumerate(triangles):
        for offset, corner in enumerate(corners, start=1):
            triangulation.SetNode(3 * number + offset, gp_Pnt(*corner))
        first = 3 * number + 1
        triangulation.SetTriangle(number + 1, Poly_Triangle(first, first + 1, first + 2))
    face = TopoDS_Face()
    BRep_Builder().MakeFace(face, triangulation)
    _write_ap242(face, path, "OnNoBRep")
    return path


_ORIGIN = (0.0, 0.0, 0.0)
_X = (_CUBE_EDGE_M, 0.0, 0.0)
_Y = (0.0, _CUBE_EDGE_M, 0.0)
_Z = (0.0, 0.0, _CUBE_EDGE_M)


def _triangulations(shape: TopoDS_Shape) -> list[tuple[int, float, bool]]:
    """Triangle count, recorded deflection and whether a surface exists, per face."""
    found = []
    explorer = TopExp_Explorer(shape, TopAbs_FACE)
    while explorer.More():
        face = _to_face(explorer.Current())
        location = TopLoc_Location()
        triangulation = BRep_Tool.Triangulation_s(face, location)
        has_surface = BRep_Tool.Surface_s(face, location) is not None
        found.append((triangulation.NbTriangles(), triangulation.Deflection(), has_surface))
        explorer.Next()
    return found


def test_the_file_really_embeds_a_tessellation(tmp_path: Path) -> None:
    both = _sphere_with_embedded_tessellation(tmp_path / "both.step")
    assert "TRIANGULATED_FACE" in both.read_text()
    shape = read_step(both)
    # The precondition of the bug: OCCT puts the file's triangles onto the B-rep face.
    assert [(deflection, surface) for _, deflection, surface in _triangulations(shape)] == [
        (0.0, True)
    ]


def test_step_reader_ignores_the_embedded_tessellation(tmp_path: Path) -> None:
    plain = tmp_path / "plain.step"
    write_step(make_t0_solid(t0.sphere(_RADIUS_M)), plain)
    both = _sphere_with_embedded_tessellation(tmp_path / "both.step")

    from_plain = StepReader().read(plain, None)
    from_both = StepReader().read(both, None)

    assert len(from_both.mesh.faces) == len(from_plain.mesh.faces)
    assert from_both.mesh.volume_m3 == pytest.approx(from_plain.mesh.volume_m3, rel=1e-9)
    analytic_m3 = t0.sphere(_RADIUS_M).volume_m3
    assert from_both.mesh.volume_m3 == pytest.approx(analytic_m3, rel=1e-2)


def test_tessellate_refines_an_embedded_tessellation(tmp_path: Path) -> None:
    shape = read_step(_sphere_with_embedded_tessellation(tmp_path / "both.step"))
    embedded = _triangulations(shape)[0][0]

    coarse = len(tessellate(shape, 1e-2, _ANGULAR_DEFLECTION_RAD).faces)
    fine = len(tessellate(shape, 1e-4, _ANGULAR_DEFLECTION_RAD).faces)

    assert coarse < embedded < fine
    # The caller's shape now holds the mesher's triangulation, with its deflection recorded.
    ((count, deflection, _),) = _triangulations(shape)
    assert count == fine
    assert deflection > 0.0


def test_tessellate_reuses_a_finer_measured_triangulation() -> None:
    shape = make_t0_solid(t0.sphere(_RADIUS_M))
    BRepMesh_IncrementalMesh(shape, _EMBEDDED_DEFLECTION_M, False, _ANGULAR_DEFLECTION_RAD, False)
    ((existing, _, _),) = _triangulations(shape)

    assert len(tessellate(shape, 1e-2, _ANGULAR_DEFLECTION_RAD).faces) == existing
    assert len(tessellate(shape, 1e-4, _ANGULAR_DEFLECTION_RAD).faces) > existing


def test_a_tessellation_only_file_keeps_its_triangles(tmp_path: Path) -> None:
    path = _tessellation_only_cube(tmp_path / "cube.step")
    shape = read_step(path)
    assert [surface for _, _, surface in _triangulations(shape)] == [False]

    result = StepReader().read(path, None)

    assert len(result.mesh.faces) == 12
    assert result.mesh.volume_m3 == pytest.approx(_CUBE_EDGE_M**3, rel=1e-9)
    assert len(tessellate(shape, 1e-4, _ANGULAR_DEFLECTION_RAD).faces) == 12


@pytest.mark.filterwarnings("error::RuntimeWarning")
@pytest.mark.parametrize(
    "triangles",
    [
        [(_ORIGIN, _X, _X), (_Y, _Y, _Z)],  # two equal corners each
        [(_ORIGIN, _ORIGIN, _ORIGIN), (_X, _X, _X)],  # three equal corners each
        [(_X, _X, _X)],  # everything in one point
    ],
    ids=["lines", "points", "one-point"],
)
def test_a_model_of_collapsed_triangles_only_is_refused(
    tmp_path: Path, triangles: list[tuple[tuple[float, float, float], ...]]
) -> None:
    # Issue #1657: nothing is left to check, so no size or watertightness warnings.
    path = _tessellation_only_triangles(tmp_path / "collapsed.step", triangles)

    with pytest.raises(ModelImportError) as error:
        StepReader().read(path, None)

    assert str(error.value).startswith(
        f"{path} contains no triangles with an area: all {len(triangles)} facets collapse"
    )


def test_half_collapsed_triangles_are_removed_and_the_rest_is_imported(tmp_path: Path) -> None:
    path = _tessellation_only_triangles(
        tmp_path / "half.step", [(_ORIGIN, _X, _Y), (_ORIGIN, _Z, _Z)]
    )

    result = StepReader().read(path, None)

    assert len(result.mesh.faces) == 1
    assert result.parameters["collapsed_triangles_removed"] == 1


def test_a_triangle_that_faces_the_wrong_way_is_turned_with_a_warning(tmp_path: Path) -> None:
    # Issue #2520: a tetrahedron, one face of which has the opposite orientation.
    path = _tessellation_only_triangles(
        tmp_path / "turned.step",
        [(_ORIGIN, _Y, _X), (_ORIGIN, _X, _Z), (_ORIGIN, _Z, _Y), (_X, _Z, _Y)],
    )

    result = StepReader().read(path, None)

    assert result.parameters["triangles_turned"] == 1
    assert result.mesh.volume_m3 == pytest.approx(_CUBE_EDGE_M**3 / 6.0, rel=1e-6)
    assert ImportWarningCode.TRIANGLES_TURNED in [w.code for w in result.warnings]
