"""STEP files from which OCCT leaves out a solid or a face are rejected, not imported (#2259).

``TransferRoots`` counts a root as transferred even when a solid of it is missing, so the shape
came out incomplete without a message. Every STEP file here is written by :func:`write_step`
from fictitious parts and damaged textually in ``tmp_path``. No CAD files are committed.
"""

import re
from pathlib import Path

import pytest
from OCP.BRep import BRep_Builder
from OCP.BRepPrimAPI import (
    BRepPrimAPI_MakeBox,
    BRepPrimAPI_MakeCone,
    BRepPrimAPI_MakeCylinder,
    BRepPrimAPI_MakeSphere,
)
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
from OCP.STEPControl import STEPControl_Reader
from OCP.TopAbs import TopAbs_SOLID
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS_Compound, TopoDS_Shape

from mrfoundry.cad import StepError, StepReader, read_step, write_step
from mrfoundry.cad.solids import volume_m3
from mrfoundry.geometry.model_readers import ModelImportError

# Bound for volumes read back, as in test_step_roundtrip.py.
VOLUME_RTOL = 1e-6

INCOMPLETE = r"^STEP file has geometry OCCT could not transfer .*the geometry would be incomplete"


def _axis(x_m: float) -> gp_Ax2:
    return gp_Ax2(gp_Pnt(x_m, 0.0, 0.0), gp_Dir(0.0, 0.0, 1.0))


def _four_parts() -> TopoDS_Compound:
    """A box, a cylinder, a sphere and a cone next to each other, in meters."""
    compound = TopoDS_Compound()
    builder = BRep_Builder()
    builder.MakeCompound(compound)
    for part in (
        BRepPrimAPI_MakeBox(0.06, 0.05, 0.08).Shape(),
        BRepPrimAPI_MakeCylinder(_axis(0.15), 0.02, 0.1).Shape(),
        BRepPrimAPI_MakeSphere(gp_Pnt(0.3, 0.0, 0.0), 0.015).Shape(),
        BRepPrimAPI_MakeCone(_axis(0.45), 0.03, 0.01, 0.05).Shape(),
    ):
        builder.Add(compound, part)
    return compound


def _written_text(shape: TopoDS_Shape, tmp_path: Path) -> str:
    source = tmp_path / "source.step"
    write_step(shape, source)
    return source.read_text(encoding="latin-1")


def _write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "part.step"
    path.write_text(text, encoding="latin-1", newline="")
    return path


def _negative_radius(text: str, surface: str) -> str:
    """``text`` with the sign of the radius of the only ``surface`` entity changed."""
    damaged, count = re.subn(rf"({surface}\('',#\d+,)(\d)", r"\g<1>-\g<2>", text)
    assert count == 1
    return damaged


def _far_vertex(text: str) -> str:
    """``text`` with the x coordinate of the first vertex, one of the box, set to 1.E110."""
    vertex = re.search(r"VERTEX_POINT\('',(#\d+)\)", text)
    assert vertex is not None
    damaged, count = re.subn(
        rf"({vertex[1]} = CARTESIAN_POINT\('',\()[^,]+,", r"\g<1>1.E110,", text
    )
    assert count == 1
    return damaged


def _solid_count(shape: TopoDS_Shape) -> int:
    explorer = TopExp_Explorer(shape, TopAbs_SOLID)
    count = 0
    while explorer.More():
        count += 1
        explorer.Next()
    return count


def _transfer_fails(path: Path) -> list[str]:
    """The fails OCCT itself records in the transfer of ``path``."""
    reader = STEPControl_Reader()
    reader.ReadFile(str(path))
    reader.TransferRoots()
    checks = reader.WS().TransferReader().TransientProcess().CheckList(False)
    fails: list[str] = []
    checks.Start()
    while checks.More():
        check = checks.Value()
        fails.extend(check.CFail(number, True) for number in range(1, check.NbFails() + 1))
        checks.Next()
    return fails


def test_the_undamaged_file_reads_with_all_solids(tmp_path: Path) -> None:
    parts = _four_parts()
    shape = read_step(_write(tmp_path, _written_text(parts, tmp_path)))
    assert _solid_count(shape) == 4
    assert volume_m3(shape) == pytest.approx(volume_m3(parts), rel=VOLUME_RTOL)


def test_a_solid_without_its_only_face_is_rejected(tmp_path: Path) -> None:
    text = _negative_radius(_written_text(_four_parts(), tmp_path), "SPHERICAL_SURFACE")
    path = _write(tmp_path, text)
    with pytest.raises(StepError, match=INCOMPLETE) as caught:
        read_step(path)
    assert str(path) in str(caught.value)
    assert "StepShape_AdvancedFace" in str(caught.value)


def test_a_solid_whose_translation_fails_is_rejected(tmp_path: Path) -> None:
    path = _write(tmp_path, _far_vertex(_written_text(_four_parts(), tmp_path)))
    with pytest.raises(StepError, match=INCOMPLETE) as caught:
        read_step(path)
    assert str(path) in str(caught.value)
    assert "StepShape_ManifoldSolidBrep" in str(caught.value)


def test_a_solid_that_loses_one_of_its_faces_is_rejected(tmp_path: Path) -> None:
    cylinder = BRepPrimAPI_MakeCylinder(_axis(0.0), 0.02, 0.1).Shape()
    path = _write(
        tmp_path, _negative_radius(_written_text(cylinder, tmp_path), "CYLINDRICAL_SURFACE")
    )
    with pytest.raises(StepError, match=INCOMPLETE):
        read_step(path)


def test_the_step_reader_reports_the_loss_as_an_import_error(tmp_path: Path) -> None:
    text = _negative_radius(_written_text(_four_parts(), tmp_path), "SPHERICAL_SURFACE")
    with pytest.raises(ModelImportError, match=INCOMPLETE):
        StepReader().read(_write(tmp_path, text), None)


def test_a_fail_of_an_edge_occt_repairs_does_not_reject_the_file(tmp_path: Path) -> None:
    # The line of one box edge gets the direction of another one. OCCT records a fail for the
    # edge ("This edge has null arc length") and still builds the whole box.
    box = BRepPrimAPI_MakeBox(0.06, 0.05, 0.08).Shape()
    text = _written_text(box, tmp_path)
    edge = re.search(r"EDGE_CURVE\('',#\d+,#\d+,(#\d+),", text)
    assert edge is not None
    curve = re.search(rf"{edge[1]} = SURFACE_CURVE\('',(#\d+),", text)
    assert curve is not None
    line = re.search(rf"{curve[1]} = LINE\('',#\d+,(#\d+)\)", text)
    assert line is not None
    vector = re.search(rf"({line[1]} = VECTOR\('',)(#\d+),", text)
    assert vector is not None
    direction = re.search(rf"{vector[2]} = DIRECTION\('',\(([^)]*)\)\)", text)
    assert direction is not None
    other = re.search(
        rf"(#\d+) = DIRECTION\('',\((?!{re.escape(direction[1])})[^,)]*,[^,)]*,[^,)]*\)\)", text
    )
    assert other is not None
    path = _write(tmp_path, text.replace(vector[0], f"{vector[1]}{other[1]},", 1))
    assert any("null arc length" in fail for fail in _transfer_fails(path))
    assert volume_m3(read_step(path)) == pytest.approx(volume_m3(box), rel=VOLUME_RTOL)
