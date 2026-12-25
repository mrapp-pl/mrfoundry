"""Sound solids of a STEP file whose triangulation by OCCT has holes.

For a few curved faces, OCCT's mesher leaves triangles out or adds wrong ones, although the solid
is closed and valid: some pipe elbows with flanges, for example, lose part of the outer torus
(#2525). The general surface check sees only the triangles, so it tells the engineer to repair a
model that has nothing wrong. :func:`explain_failed_triangulation` compares the solids with their
triangles and corrects that message. The surface stays as it is and stays not watertight, so the
analysis still refuses it.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace

import numpy as np
from OCP.BRep import BRep_Tool
from OCP.TopAbs import TopAbs_FACE, TopAbs_SOLID
from OCP.TopExp import TopExp_Explorer
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS_Shape

from mrfoundry.cad.solids import is_closed_solid, is_valid
from mrfoundry.cad.tessellation import TessellationError, _to_face, tessellate
from mrfoundry.geometry.mesh_cleanup import drop_collapsed_triangles, separate_touching_bodies
from mrfoundry.geometry.surface_mesh import ImportWarning, ImportWarningCode, SurfaceMesh

__all__ = ["explain_failed_triangulation"]


def explain_failed_triangulation(
    warnings: Sequence[ImportWarning],
    shape: TopoDS_Shape,
    mesh: SurfaceMesh,
    linear_deflection_m: float,
    angular_deflection_rad: float,
) -> tuple[ImportWarning, ...]:
    """Correct the ``NOT_WATERTIGHT`` warning when the solids are sound and their mesh is not.

    The warning is replaced by one with the same code when every face of ``shape`` belongs to a
    solid that OCCT finds closed and valid, and the triangles of at least one solid, taken alone,
    are not watertight. Otherwise the warnings are returned as they are: an open or invalid solid
    or a loose face has to be repaired in CAD, and sound solids whose own triangles are watertight
    only touch or overlap in a way that the joint surface cannot show (#2258). The shape is looked
    at only when there is such a warning, so a sound file costs nothing.

    Args:
        warnings: The import warnings of ``mesh``.
        shape: The shape that was tessellated, in meters.
        mesh: The surface made from it.
        linear_deflection_m: The deflection ``shape`` was tessellated with; OCCT then keeps its
            triangles.
        angular_deflection_rad: The angular deflection it was tessellated with.
    """
    if not any(warning.code is ImportWarningCode.NOT_WATERTIGHT for warning in warnings):
        return tuple(warnings)
    solids = _sound_solids(shape)
    if solids is None:
        return tuple(warnings)
    failed = sum(
        not _meshes_watertight(solid, linear_deflection_m, angular_deflection_rad)
        for solid in solids
    )
    if not failed:
        return tuple(warnings)
    message = _message(failed, len(solids), _count_open_edges(mesh))
    return tuple(
        replace(warning, message=message)
        if warning.code is ImportWarningCode.NOT_WATERTIGHT
        else warning
        for warning in warnings
    )


def _message(failed: int, solids: int, open_edges: int) -> str:
    if solids == 1:
        what = "the solid in the file is sound, but making triangles from it failed"
        overlaps = ""
    else:
        what = (
            f"the {solids} solids in the file are sound, but making triangles from {failed} of "
            "them failed"
        )
        overlaps = "; overlapping bodies were not checked"
    return (
        f"{what}: the surface is not watertight ({open_edges} edges are not shared by exactly two "
        "triangles), so it does not enclose a volume and cannot be analyzed; there is nothing to "
        "repair in the model, a way around it is to export it as STL from the CAD program and "
        f"import that file{overlaps}"
    )


def _sound_solids(shape: TopoDS_Shape) -> list[TopoDS_Shape] | None:
    """The solids of ``shape``, or ``None`` unless they are all sound and hold all its faces.

    A face without a surface brings its triangles from the file, so OCCT's mesher did not make
    them, and nothing says that the body is sound.
    """
    if TopExp_Explorer(shape, TopAbs_FACE, TopAbs_SOLID).More():
        return None  # a face outside every solid
    faces = TopExp_Explorer(shape, TopAbs_FACE)
    while faces.More():
        if BRep_Tool.Surface_s(_to_face(faces.Current()), TopLoc_Location()) is None:
            return None
        faces.Next()
    solids: list[TopoDS_Shape] = []
    explorer = TopExp_Explorer(shape, TopAbs_SOLID)
    while explorer.More():
        solid = explorer.Current()
        if not (is_closed_solid(solid) and is_valid(solid)):
            return None
        solids.append(solid)
        explorer.Next()
    return solids


def _meshes_watertight(
    solid: TopoDS_Shape, linear_deflection_m: float, angular_deflection_rad: float
) -> bool:
    """Whether the triangles of ``solid`` alone, cleaned as the reader does, are watertight."""
    try:
        triangles = tessellate(solid, linear_deflection_m, angular_deflection_rad)
        mesh = SurfaceMesh.from_arrays(triangles.vertices_m, triangles.faces)
        mesh, _ = drop_collapsed_triangles(mesh)
        mesh, _ = separate_touching_bodies(mesh)
    except (TessellationError, ValueError):
        return False
    return mesh.is_watertight


def _count_open_edges(mesh: SurfaceMesh) -> int:
    """Number of distinct edges not used by exactly two triangles, as the surface check counts."""
    edges = np.sort(mesh.faces[:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2), axis=1)
    _, counts = np.unique(edges, axis=0, return_counts=True)
    return int(np.count_nonzero(counts != 2))
