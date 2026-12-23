"""verify_step_file: validity of the read-back shape, and position of a shape without volume."""

import math
from collections.abc import Callable
from pathlib import Path

import pytest
from OCP.BRep import BRep_Builder
from OCP.BRepBuilderAPI import (
    BRepBuilderAPI_MakeEdge,
    BRepBuilderAPI_MakeFace,
    BRepBuilderAPI_Transform,
)
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.gp import gp_Ax1, gp_Dir, gp_Lin, gp_Pln, gp_Pnt, gp_Trsf, gp_Vec
from OCP.TopoDS import TopoDS_Compound, TopoDS_Shape, TopoDS_Shell

from mrfoundry.cad import (
    StepVerificationError,
    make_box_with_cylinder,
    step_io,
    verify_step_file,
    volume_m3,
    write_step,
)


def test_verify_step_file_reports_invalid_read_back_shape(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "part.step"
    write_step(make_box_with_cylinder(), path)
    monkeypatch.setattr(step_io, "is_valid", lambda _shape: False)

    with pytest.raises(StepVerificationError, match="BRepCheck_Analyzer"):
        verify_step_file(make_box_with_cylinder(), path)


def _flat_open_shell() -> TopoDS_Shell:
    """A 0.1 m by 0.2 m rectangle at z = 0 in a shell."""
    plane = gp_Pln(gp_Pnt(0.0, 0.0, 0.0), gp_Dir(0.0, 0.0, 1.0))
    shell = TopoDS_Shell()
    builder = BRep_Builder()
    builder.MakeShell(shell)
    builder.Add(shell, BRepBuilderAPI_MakeFace(plane, 0.0, 0.1, 0.0, 0.2).Face())
    return shell


def _moved(shape: TopoDS_Shape, offset_m: tuple[float, float, float]) -> TopoDS_Shape:
    trsf = gp_Trsf()
    trsf.SetTranslation(gp_Vec(*offset_m))
    return BRepBuilderAPI_Transform(shape, trsf, True).Shape()


def _rotated(
    shape: TopoDS_Shape,
    angle_rad: float,
    *,
    center_m: tuple[float, float, float],
    axis: tuple[float, float, float],
) -> TopoDS_Shape:
    trsf = gp_Trsf()
    trsf.SetRotation(gp_Ax1(gp_Pnt(*center_m), gp_Dir(*axis)), angle_rad)
    return BRepBuilderAPI_Transform(shape, trsf, True).Shape()


def _tilted_flat_open_shell() -> TopoDS_Shape:
    """The rectangle out of every coordinate plane: its OCCT volume is noise, not zero."""
    return _rotated(_flat_open_shell(), 0.7, center_m=(0.3, 0.1, 0.2), axis=(1.0, 2.0, 3.0))


@pytest.mark.parametrize("make_shell", [_flat_open_shell, _tilted_flat_open_shell])
def test_open_shell_without_volume_passes_and_a_moved_copy_fails(
    tmp_path: Path, make_shell: Callable[[], TopoDS_Shape]
) -> None:
    shell = make_shell()
    assert volume_m3(shell) == pytest.approx(0.0, abs=1e-15)
    path = tmp_path / "shell.step"

    write_step(shell, path, verify=True)

    with pytest.raises(StepVerificationError, match=r"center of mass moved by 8\.66 m"):
        verify_step_file(_moved(shell, (5.0, 5.0, 5.0)), path)


def test_open_shell_turned_about_its_own_center_fails(tmp_path: Path) -> None:
    """Same area and center of mass; only the inertia matrix of the surface differs."""
    path = tmp_path / "shell.step"
    write_step(_flat_open_shell(), path, verify=True)
    turned = _rotated(
        _flat_open_shell(), math.pi / 2, center_m=(0.05, 0.1, 0.0), axis=(0.0, 0.0, 1.0)
    )

    with pytest.raises(StepVerificationError, match="inertia matrix differs") as error:
        verify_step_file(turned, path)

    assert "center of mass" not in str(error.value)


def _next_to_an_infinite_line(shape: TopoDS_Shape) -> TopoDS_Compound:
    """``shape`` and an unbounded construction line along x, which opens the bounding box."""
    line = BRepBuilderAPI_MakeEdge(gp_Lin(gp_Pnt(0.0, 0.0, 0.0), gp_Dir(1.0, 0.0, 0.0))).Edge()
    compound = TopoDS_Compound()
    builder = BRep_Builder()
    builder.MakeCompound(compound)
    builder.Add(compound, shape)
    builder.Add(compound, line)
    return compound


@pytest.mark.parametrize("make_shape", [make_box_with_cylinder, _flat_open_shell])
def test_a_shape_moved_next_to_an_infinite_line_fails(
    tmp_path: Path, make_shape: Callable[[], TopoDS_Shape]
) -> None:
    """The line does not widen the position tolerance (#1866); the unmoved shape passes."""
    shape = make_shape()
    path = tmp_path / "part.step"

    write_step(_next_to_an_infinite_line(shape), path, verify=True)

    moved = _next_to_an_infinite_line(_moved(shape, (5.0, 5.0, 5.0)))
    with pytest.raises(StepVerificationError, match=r"center of mass moved by 8\.66 m"):
        verify_step_file(moved, path)


def test_a_solid_turned_next_to_an_infinite_line_fails(tmp_path: Path) -> None:
    """Same center of mass; only the inertia matrix differs, with a tolerance of its own."""
    path = tmp_path / "part.step"
    write_step(
        _next_to_an_infinite_line(BRepPrimAPI_MakeBox(0.1, 0.2, 0.3).Shape()), path, verify=True
    )
    turned = _rotated(
        BRepPrimAPI_MakeBox(0.1, 0.2, 0.3).Shape(),
        math.pi / 2,
        center_m=(0.05, 0.1, 0.15),
        axis=(0.0, 0.0, 1.0),
    )

    with pytest.raises(StepVerificationError, match="inertia matrix differs") as error:
        verify_step_file(_next_to_an_infinite_line(turned), path)

    assert "center of mass" not in str(error.value)
