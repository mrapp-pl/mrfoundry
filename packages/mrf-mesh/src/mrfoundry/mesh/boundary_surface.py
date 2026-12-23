"""The boundary surface of the inside voxels of a grid, for drawing the voxelized casting.

The Mesh step (ADR 0021, draft) shows the voxelized casting in 3D. It draws only the faces
between an inside voxel and an outside one (or the grid border), so the drawing grows with
the surface of the solid, not with its volume. :func:`voxel_boundary_surface` turns a voxel
mask and its grid geometry into that surface as a triangle mesh:

* the vertices are the lattice points (voxel corners) that some exposed face uses, each
  once, in meters;
* each exposed face is split into two triangles along the diagonal from its first corner,
  wound counterclockwise seen from outside the solid, so that the right-hand normal points
  along the face direction (out of the voxel);
* each triangle carries the ``(i, j, k)`` index of its voxel and its
  :class:`FaceDirection`.

Because every face is built from shared lattice points, the surface is watertight for any
mask: every directed edge is matched by its reverse. Where two voxels touch only along an
edge or at a corner, that edge or point belongs to both and the surface is not a manifold
there, but it is still closed. Voxels on the grid border expose their outer faces as if
the grid were surrounded by outside voxels.

The output is deterministic: triangles are grouped by voxel in C order of ``(i, j, k)``,
then by face direction, then the two triangles of each face; vertices are sorted by their
lattice index ``(i, j, k)`` in C order. The function is pure and vectorized; it holds no
face-count limit (how many faces a view can draw is the caller's question).
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum

import numpy as np
from numpy.typing import ArrayLike, NDArray

from mrfoundry.mesh.alignment import _real_triple

__all__ = ["FaceDirection", "VoxelBoundarySurface", "voxel_boundary_surface"]

_AXES = 3
_CORNERS_PER_FACE = 4


class FaceDirection(IntEnum):
    """Direction of a voxel face, out of its voxel.

    The value is ``2 * axis`` for the negative direction and ``2 * axis + 1`` for the
    positive one (axis 0 = x, 1 = y, 2 = z). :attr:`VoxelBoundarySurface.triangle_directions`
    stores these values as ``int8``.
    """

    MINUS_X = 0
    PLUS_X = 1
    MINUS_Y = 2
    PLUS_Y = 3
    MINUS_Z = 4
    PLUS_Z = 5

    @property
    def axis(self) -> int:
        """Grid axis normal to the face (0 = x, 1 = y, 2 = z)."""
        return int(self) // 2

    @property
    def sign(self) -> int:
        """``+1`` when the face looks along the positive axis, ``-1`` otherwise."""
        return 1 if int(self) % 2 else -1

    @property
    def normal(self) -> tuple[int, int, int]:
        """Unit outward normal of the face, in grid axes."""
        components = [0, 0, 0]
        components[self.axis] = self.sign
        x, y, z = components
        return x, y, z


def _corner_offsets() -> NDArray[np.int64]:
    """Lattice offsets of the four corners of each face from its voxel index.

    Shape ``(6, 4, 3)``, indexed by :class:`FaceDirection`. The corners go around the face
    counterclockwise seen from outside: for axis ``a`` and the next two axes ``u`` and ``v``
    in cyclic order (``e_u x e_v = e_a``), the positive face runs through ``0, e_u,
    e_u + e_v, e_v`` and the negative face through the same points in reverse.
    """
    table = np.zeros((len(FaceDirection), _CORNERS_PER_FACE, _AXES), dtype=np.int64)
    for direction in FaceDirection:
        axis = direction.axis
        u = np.eye(_AXES, dtype=np.int64)[(axis + 1) % _AXES]
        v = np.eye(_AXES, dtype=np.int64)[(axis + 2) % _AXES]
        corners = np.stack([np.zeros(_AXES, dtype=np.int64), u, u + v, v])
        if direction.sign > 0:
            corners[:, axis] += 1  # the face plane is the voxel's upper side
        else:
            corners = corners[::-1]
        table[direction] = corners
    return table


_CORNER_OFFSETS = _corner_offsets()

# Each quad (corners 0, 1, 2, 3) is split along the diagonal 0-2.
_QUAD_TRIANGLES = np.array([[0, 1, 2], [0, 2, 3]], dtype=np.intp)


@dataclass(frozen=True, eq=False)
class VoxelBoundarySurface:
    """Triangulated boundary of the inside voxels of a grid, in SI units.

    Build it with :func:`voxel_boundary_surface`. All arrays are read-only.

    Attributes:
        vertices_m: ``(V, 3)`` float64 lattice points used by the surface, in meters.
        triangles: ``(T, 3)`` int64 vertex indices, counterclockwise seen from outside.
        triangle_voxels: ``(T, 3)`` int64 ``(i, j, k)`` index of each triangle's voxel.
        triangle_directions: ``(T,)`` int8 :class:`FaceDirection` value of each triangle.
    """

    vertices_m: NDArray[np.float64]
    triangles: NDArray[np.int64]
    triangle_voxels: NDArray[np.int64]
    triangle_directions: NDArray[np.int8]

    @property
    def vertex_count(self) -> int:
        """Number of vertices."""
        return int(self.vertices_m.shape[0])

    @property
    def triangle_count(self) -> int:
        """Number of triangles (two per exposed face)."""
        return int(self.triangles.shape[0])

    @property
    def face_count(self) -> int:
        """Number of exposed voxel faces."""
        return self.triangle_count // 2


def _finite_triple(values: ArrayLike, name: str) -> NDArray[np.float64]:
    # Each value is checked before it is converted: a float64 array would read True as 1
    # and parse "0.5" (issue #1667).
    array = np.array(_real_triple(values, name), dtype=np.float64)
    if not np.all(np.isfinite(array)):
        raise ValueError(f"{name} must be finite, got {values!r}")
    return array


def _lattice_coordinates_m(
    origin: NDArray[np.float64], spacing: NDArray[np.float64], shape: tuple[int, ...]
) -> list[NDArray[np.float64]]:
    """Coordinates of the lattice points along each axis, checked to be finite and distinct.

    Finite inputs can still overflow (a huge origin or spacing) or collapse (a spacing too
    small to move away from a large origin); either would give a surface with infinite
    vertices or zero-area triangles, so it is refused instead.
    """
    coordinates = []
    for axis, count in enumerate(shape):
        with np.errstate(over="ignore", invalid="ignore"):
            points = origin[axis] + np.arange(count + 1, dtype=np.float64) * spacing[axis]
        if not np.all(np.isfinite(points)):
            raise ValueError(
                f"grid lattice along axis {axis} is not finite: origin_m={origin[axis]!r}, "
                f"spacing_m={spacing[axis]!r}, {count} voxels"
            )
        if np.any(np.diff(points) <= 0.0):
            raise ValueError(
                f"grid lattice points along axis {axis} are not distinct: "
                f"spacing_m={spacing[axis]!r} is too small next to origin_m={origin[axis]!r}"
            )
        coordinates.append(points)
    return coordinates


def _inside_mask(mask: ArrayLike) -> NDArray[np.bool_]:
    """The mask as booleans, refused unless it is boolean or integer with only 0 and 1.

    A cast would turn any nonzero value, NaN included, into an inside voxel, so a fraction
    field passed by mistake would be drawn as full voxels without an error.
    """
    array = np.asarray(mask)
    if array.dtype.kind == "b":
        return array
    if array.dtype.kind not in "iu":
        raise ValueError(
            f"mask must be boolean or integer with only 0 and 1, got dtype {array.dtype}"
        )
    invalid = (array != 0) & (array != 1)
    count = int(np.count_nonzero(invalid))
    if count:
        example = array[invalid].flat[0].item()
        holds = "voxel holds another value" if count == 1 else "voxels hold other values"
        raise ValueError(f"integer mask must hold only 0 and 1; {count} {holds}, e.g. {example}")
    return array.astype(bool)


def _read_only[T: np.generic](array: NDArray[T]) -> NDArray[T]:
    array.flags.writeable = False
    return array


def voxel_boundary_surface(
    mask: ArrayLike, origin_m: ArrayLike, spacing_m: ArrayLike
) -> VoxelBoundarySurface:
    """Boundary surface of the inside voxels of a grid.

    Voxel ``(i, j, k)`` spans ``origin_m + [i, j, k] * spacing_m`` to
    ``origin_m + [i + 1, j + 1, k + 1] * spacing_m``, as in
    :class:`~mrfoundry.mesh.VoxelGrid`. A face of an inside voxel is exposed when the
    neighbor across it is outside the solid or outside the grid.

    Args:
        mask: 3-D array, true for the voxels inside the solid: boolean, or integer with
            only the values 0 and 1. An empty mask (no inside voxel, or no voxel at all)
            gives an empty surface; its dtype is checked all the same, so an empty float
            array is refused.
        origin_m: Minimum corner of voxel ``(0, 0, 0)``; a scalar or three values.
        spacing_m: Voxel edge lengths along x, y and z; a scalar or three positive values.

    Returns:
        The surface, ordered as described in :mod:`mrfoundry.mesh.boundary_surface`.

    Raises:
        TypeError: If an origin or spacing value is not a real number or is a bool.
        ValueError: If the mask is not boolean or integer (a float mask is refused, NaN
            included, even when it holds only 0 and 1), or an integer mask holds a value
            other than 0 and 1, or the mask is not 3-D, or the origin or the spacing is not
            finite, or a spacing is not positive, or the lattice points of the grid (voxel
            corners) overflow or are not distinct along an axis. The grid geometry is
            checked whichever voxels the mask marks inside, none included.
    """
    inside = _inside_mask(mask)
    if inside.ndim != _AXES:
        raise ValueError(f"mask must be 3-D, got {inside.ndim} dimensions")
    origin = _finite_triple(origin_m, "origin_m")
    spacing = _finite_triple(spacing_m, "spacing_m")
    if np.any(spacing <= 0.0):
        raise ValueError(f"spacing_m must be positive, got {spacing_m!r}")
    lattice_shape = tuple(n + 1 for n in inside.shape)
    axis_coordinates_m = _lattice_coordinates_m(origin, spacing, inside.shape)

    # One layer of outside voxels around the grid exposes the faces on the grid border.
    padded = np.pad(inside, 1)
    voxel_parts: list[NDArray[np.int64]] = []
    direction_parts: list[NDArray[np.int8]] = []
    for direction in FaceDirection:
        neighbor: list[slice] = [slice(1, -1)] * _AXES
        neighbor[direction.axis] = slice(2, None) if direction.sign > 0 else slice(None, -2)
        exposed = inside & ~padded[tuple(neighbor)]
        voxels = np.argwhere(exposed).astype(np.int64, copy=False)
        voxel_parts.append(voxels)
        direction_parts.append(np.full(voxels.shape[0], direction, dtype=np.int8))
    face_voxels = np.concatenate(voxel_parts).reshape(-1, _AXES)
    face_directions = np.concatenate(direction_parts)

    # Group the faces by voxel in C order, then by direction (argwhere is already in C
    # order within each direction, so a stable sort on the voxel index suffices).
    flat_voxels = np.ravel_multi_index(tuple(face_voxels.T), inside.shape)
    order = np.argsort(flat_voxels, kind="stable")
    face_voxels = face_voxels[order]
    face_directions = face_directions[order]

    # Corners of each face as flat lattice indices (the voxel's own lattice point plus the
    # flat offset of each corner), merged so that faces share their vertices. Working on
    # flat indices avoids an (F, 4, 3) array of corner triples.
    lattice_strides = np.array(
        [int(np.prod(lattice_shape[axis + 1 :])) for axis in range(_AXES)], dtype=np.int64
    )
    flat_offsets = _CORNER_OFFSETS @ lattice_strides
    flat_voxel_points = np.asarray(
        np.ravel_multi_index(tuple(face_voxels.T), lattice_shape), dtype=np.int64
    )
    flat_corners = flat_voxel_points[:, None] + flat_offsets[face_directions]
    lattice_points, quad_vertices = np.unique(flat_corners, return_inverse=True)
    quads = quad_vertices.reshape(-1, _CORNERS_PER_FACE).astype(np.int64, copy=False)

    lattice = np.unravel_index(lattice_points, lattice_shape)
    vertices_m = np.stack(
        [axis_coordinates_m[axis][lattice[axis]] for axis in range(_AXES)], axis=1
    ).reshape(-1, _AXES)
    triangles = quads[:, _QUAD_TRIANGLES].reshape(-1, 3)

    return VoxelBoundarySurface(
        vertices_m=_read_only(np.ascontiguousarray(vertices_m, dtype=np.float64)),
        triangles=_read_only(np.ascontiguousarray(triangles, dtype=np.int64)),
        triangle_voxels=_read_only(np.repeat(face_voxels, 2, axis=0)),
        triangle_directions=_read_only(np.repeat(face_directions, 2)),
    )
