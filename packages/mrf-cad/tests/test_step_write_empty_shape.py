"""``write_step`` and ``verify_step_file`` with no geometry or no solid (#577, #586)."""

from __future__ import annotations

from pathlib import Path

import pytest
from OCP.BRep import BRep_Builder
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.gp import gp_Dir, gp_Lin, gp_Pnt
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer
from OCP.TopAbs import TopAbs_FACE, TopAbs_SHELL
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS_Compound, TopoDS_Shape, TopoDS_Shell

from mrfoundry.cad import StepVerificationError, read_step, write_step
from mrfoundry.cad.solids import shape_signature
from mrfoundry.cad.step_io import verify_step_file

EDGE_M = 0.1  # edge of the test box; any positive length works


def _compound(*shapes: TopoDS_Shape) -> TopoDS_Compound:
    compound = TopoDS_Compound()
    builder = BRep_Builder()
    builder.MakeCompound(compound)
    for shape in shapes:
        builder.Add(compound, shape)
    return compound


def _first(shape: TopoDS_Shape, kind: object) -> TopoDS_Shape:
    explorer = TopExp_Explorer(shape, kind)
    assert explorer.More()
    return explorer.Current()


def _box() -> TopoDS_Shape:
    return BRepPrimAPI_MakeBox(EDGE_M, EDGE_M, EDGE_M).Shape()


def _empty_shell() -> TopoDS_Shell:
    shell = TopoDS_Shell()
    BRep_Builder().MakeShell(shell)
    return shell


@pytest.mark.parametrize("kind", ["empty", "nested-empty", "empty-shell"])
@pytest.mark.parametrize("verify", [False, True], ids=["no-verify", "verify"])
def test_write_step_rejects_a_compound_without_geometry(
    tmp_path: Path, kind: str, verify: bool
) -> None:
    # Before #577 this raised OCCT's Standard_ConstructionError ("Bnd_Box is void") with
    # verify=True and wrote a STEP file without geometry with verify=False.
    inner = {"empty": (), "nested-empty": (_compound(),), "empty-shell": (_empty_shell(),)}
    shape = _compound(*inner[kind])
    target = tmp_path / "empty.step"
    with pytest.raises(ValueError, match="no geometry"):
        write_step(shape, target, verify=verify)
    assert list(tmp_path.iterdir()) == []


def test_write_step_rejecting_an_empty_compound_keeps_the_existing_target(
    tmp_path: Path,
) -> None:
    target = tmp_path / "part.step"
    target.write_bytes(b"previous contents")
    with pytest.raises(ValueError, match="no geometry"):
        write_step(_compound(), target, verify=True)
    assert target.read_bytes() == b"previous contents"
    assert list(tmp_path.iterdir()) == [target]


def test_write_step_of_a_face_compound_fails_verification_cleanly(tmp_path: Path) -> None:
    # A compound of faces has geometry, so it takes the read-back path, not the empty-shape
    # check: the read-back reports the mismatch (no raw OCCT error) and nothing is written.
    # This pins today's behavior; if face-only round-trips are ever fixed, change the test.
    face = _first(_box(), TopAbs_FACE)
    with pytest.raises(StepVerificationError, match="shell count"):
        write_step(_compound(face), tmp_path / "face.step", verify=True)
    assert list(tmp_path.iterdir()) == []


def test_write_step_does_not_reject_an_unbounded_edge(tmp_path: Path) -> None:
    # An infinite edge has an open, not a void, bounding box; it was written before #577.
    edge = BRepBuilderAPI_MakeEdge(gp_Lin(gp_Pnt(0.0, 0.0, 0.0), gp_Dir(1.0, 0.0, 0.0))).Shape()
    write_step(edge, tmp_path / "line.step")
    assert (tmp_path / "line.step").is_file()


def test_write_step_still_writes_a_shell_compound(tmp_path: Path) -> None:
    # The empty-shape check must not reject a shape with geometry but no solid.
    shell = _first(_box(), TopAbs_SHELL)
    target = tmp_path / "shell.step"
    write_step(_compound(shell), target, verify=True)
    signature = shape_signature(read_step(target))
    assert (signature.solids, signature.shells, signature.faces) == (0, 1, 6)


def _write_geometry_free_step(path: Path) -> None:
    # write_step refuses an empty compound, so the plain OCCT writer makes the file: it has
    # a product and a shape representation but no geometry.
    writer = STEPControl_Writer()
    assert writer.Transfer(_compound(), STEPControl_AsIs) == IFSelect_RetDone
    assert writer.Write(str(path)) == IFSelect_RetDone


@pytest.mark.parametrize("kind", ["null", "empty", "nested-empty", "empty-shell"])
def test_verify_step_file_rejects_a_shape_without_geometry(tmp_path: Path, kind: str) -> None:
    # Before #586 this raised OCCT's Standard_ConstructionError ("Bnd_Box is void").
    shapes = {
        "null": TopoDS_Shape(),
        "empty": _compound(),
        "nested-empty": _compound(_compound()),
        "empty-shell": _compound(_empty_shell()),
    }
    target = tmp_path / "box.step"
    write_step(_box(), target)
    with pytest.raises(ValueError, match=r"empty shape|no geometry"):
        verify_step_file(shapes[kind], target)


def test_verify_step_file_rejects_a_file_without_geometry(tmp_path: Path) -> None:
    # Before #586 this raised OCCT's Standard_ConstructionError ("Bnd_Box is void").
    target = tmp_path / "empty.step"
    _write_geometry_free_step(target)
    with pytest.raises(StepVerificationError, match="no geometry") as caught:
        verify_step_file(_box(), target)
    assert str(target) in str(caught.value)


def test_verify_step_file_still_accepts_a_matching_file(tmp_path: Path) -> None:
    target = tmp_path / "box.step"
    write_step(_box(), target)
    signature = verify_step_file(_box(), target)
    assert (signature.solids, signature.shells, signature.faces) == (1, 1, 6)
