"""The whole model from a part of it that is cut at planes of symmetry (issue #2553).

A model that is cut at a plane of symmetry has a face there that the casting does not have. Taken
for casting surface, it makes the modulus too small and can hide a hot spot. A program cannot tell
the cut from a real flat face, so the caller names the side of the bounding box that is cut, and
:func:`mirrored_model` gives the surface of the whole casting:

* The triangles in the plane of that side are left out. All others are copied as their mirror
  image, with the order of their corners reversed, so that the normals still point outwards.
* Both parts share the corners of the left-out face, so the surface is closed there.
* Everything else exists twice: a body or a void that does not reach the plane, and a body that
  touches it only at a point or along an edge.

Two sides across different axes are mirrored one after the other: a quarter gives the whole.

Rounding. A file can hold the corners of the cut face in single precision, so they can lie off the
plane by a few units in the last place. Corners within that distance (:data:`_PLANE_ULPS32`) count
as lying in the plane, and those of the cut face are moved onto it. No slit and no overlap is left
between the two parts.

What this cannot see: a flat face of the casting that lies in the same plane as the cut is left out
as well. The two parts are then joined there, although the casting has a surface, or two bodies
that touch.

All quantities are SI. The parameters are numerical tolerances, not physical constants.
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import replace
from enum import StrEnum
from typing import Final

import numpy as np
from numpy.typing import NDArray

from mrfoundry.geometry.surface_mesh import SurfaceMesh

__all__ = ["MIRRORED_SIDES_PARAMETER", "ModelSide", "mirrored_model"]

MIRRORED_SIDES_PARAMETER: Final = "mirrored_at_sides"
"""Parameter of the import step of a mirrored surface that names the sides, separated by commas."""

# Distance from the plane, in single-precision roundings of the largest coordinate, up to which a
# corner lies in it. A unit conversion and a shift of the model add a rounding each.
_PLANE_ULPS32: Final = 4.0
# Slope against the plane below which a triangle beside the cut face looks like a part of a cut
# face that is not flat (about one degree).
_MAX_UNEVEN_SLOPE: Final = 0.02


class ModelSide(StrEnum):
    """A side of the bounding box of a model."""

    X_MIN = "x_min"
    X_MAX = "x_max"
    Y_MIN = "y_min"
    Y_MAX = "y_max"
    Z_MIN = "z_min"
    Z_MAX = "z_max"

    @property
    def axis(self) -> int:
        """The axis across the side: 0 = x, 1 = y, 2 = z."""
        return "xyz".index(self.value[0])

    @property
    def at_maximum(self) -> bool:
        """Whether it is the side of the largest coordinate."""
        return self.value.endswith("max")


def mirrored_model(mesh: SurfaceMesh, cut_sides: Collection[ModelSide]) -> SurfaceMesh:
    """The whole model whose half, quarter or eighth ``mesh`` is (module docstring).

    Args:
        mesh: The closed surface of the part, in meters. Bodies that touch or overlap keep
            vertices of their own.
        cut_sides: The sides of its bounding box that lie in a plane of symmetry, at most one
            per axis. Their order does not matter.

    Returns:
        The closed surface of the whole model: first the kept triangles in their order, then
        their mirror images. ``mesh`` itself when no side is given. Its import step, with the hash
        of the file, gets the parameter :data:`MIRRORED_SIDES_PARAMETER`.

    Raises:
        ValueError: A side is unknown, or two sides lie across the same axis; the mesh is not
            closed; the model has no flat face in the plane of a side, or one that is not flat
            throughout; or the mirrored surface is not closed.
    """
    if isinstance(cut_sides, str):
        raise ValueError(f"cut_sides takes a collection of sides, got the text {cut_sides!r}")
    sides = sorted({ModelSide(side) for side in cut_sides})
    if len({side.axis for side in sides}) < len(sides):
        raise ValueError(
            f"only one side per axis can lie in a plane of symmetry, got {', '.join(sides)}"
        )
    if not sides:
        return mesh
    if not mesh.is_watertight:
        raise ValueError("the surface of the model is not closed, so it cannot be mirrored")
    whole = mesh
    for side in sides:
        whole = _mirrored(whole, side)
    step = mesh.provenance
    if step is not None:
        parameters = {**step.parameters, MIRRORED_SIDES_PARAMETER: ",".join(sides)}
        step = step.model_copy(update={"parameters": parameters})
    return replace(whole, source_unit=mesh.source_unit, provenance=step)


def _mirrored(mesh: SurfaceMesh, side: ModelSide) -> SurfaceMesh:
    axis = side.axis
    vertices, faces = np.array(mesh.vertices_m), mesh.faces
    low, high = mesh.bounds_m[:, axis].tolist()
    plane_m = high if side.at_maximum else low
    tolerance_m = _PLANE_ULPS32 * float(np.finfo(np.float32).eps) * float(np.abs(vertices).max())
    in_plane = np.abs(vertices[:, axis] - plane_m) <= tolerance_m
    cut = in_plane[faces].all(axis=1)
    across = _normals(vertices[faces[cut]])[:, axis]
    if not np.any(across != 0.0):
        raise ValueError(
            f"the model has no flat face on the side {side}, so it is not cut there at a plane of "
            "symmetry"
        )
    if bool(cut.all()):
        raise ValueError(f"the whole model lies in the plane of the side {side}")
    shared = np.zeros(len(vertices), dtype=bool)
    shared[faces[cut]] = True
    kept = faces[~cut]
    _check_flat(vertices, kept[shared[kept].any(axis=1)], side)

    vertices[shared, axis] = plane_m
    own = np.flatnonzero(~shared)
    image = vertices[own]
    image[:, axis] = 2.0 * plane_m - image[:, axis]
    index = np.arange(len(vertices))
    index[own] = len(vertices) + np.arange(len(own))
    corners = np.concatenate([vertices, image])
    whole = np.concatenate([kept, index[kept][:, ::-1]])
    # Corners inside the cut face belong to no triangle any more.
    used = np.zeros(len(corners), dtype=bool)
    used[whole] = True
    result = SurfaceMesh(corners[used], (np.cumsum(used) - 1)[whole])
    if not result.is_watertight:
        raise ValueError(
            f"the model mirrored at the side {side} is not closed: a part of it touches the plane "
            "of symmetry along an edge of the cut face; join it to the rest of the model there, or "
            "draw the whole model"
        )
    return result


def _normals(triangles_m: NDArray[np.float64]) -> NDArray[np.float64]:
    """Normals of the triangles, twice as long as their area."""
    edges = triangles_m[:, 1:] - triangles_m[:, :1]
    normals: NDArray[np.float64] = np.cross(edges[:, 0], edges[:, 1])
    return normals


def _check_flat(vertices: NDArray[np.float64], beside: NDArray[np.int64], side: ModelSide) -> None:
    """The triangles that touch the cut face may not go on from it almost in its plane."""
    normals = _normals(vertices[beside])
    across = np.abs(normals[:, side.axis])
    slope = np.linalg.norm(np.delete(normals, side.axis, axis=1), axis=1)
    if np.any((across > 0.0) & (slope <= _MAX_UNEVEN_SLOPE * across)):
        raise ValueError(
            f"the face of the model on the side {side} is not flat, so the two parts would not fit "
            "together; cut the model at the plane of symmetry again"
        )
