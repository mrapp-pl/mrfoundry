"""Repair of single triangles that face the wrong way in a closed surface (issue #2520).

Triangles are oriented counterclockwise when seen from outside the solid. In a closed surface
two neighbors then run along their common edge in opposite directions. One triangle that does
not leaves the whole surface without a known orientation: the roles of the shells
(:mod:`mrfoundry.geometry.shells`) are unknown, and the voxel fill falls back to the parity
rule, for which the overlap of two bodies is empty. :func:`orient_triangles` turns such
triangles. The file readers call it before any check, so everything that reads an imported
surface (the fill, the cooling surface, the distances, the volume) sees the same triangles. The
file and its hash are not changed; the import warns and records the number of triangles turned.
**A surface built in code is not repaired by itself**: call :func:`orient_triangles` and show
its :meth:`~OrientedSurface.warnings`.

**What is certain.** Across an edge that two triangles share, one of them fixes the other. So
the triangles of a closed shell have only two consistent orientations, one the reverse of the
other, or none (a surface such as a Klein bottle).

**What is assumed.** The triangles alone do not tell which of the two is right. The one is taken
that **most of the area** of the shell has in the file. By area and not by number, because a
finely divided fillet that faces the wrong way can be most of the triangles. A single triangle
is always the minority, as no triangle of a closed shell has more area than all the others
together. What this decides depends on where the shell lies:

* A shell **outside all others** is a body either way, so its direction does not change the
  metal. Any majority will do. When the two areas differ by no more than rounding can explain, it
  is a tie and there is no repair: the choice would depend on the rounding of the file.
* A shell **inside another one**, or partly inside, is a cavity or a body, and only its direction
  tells. At least :data:`INNER_SHELL_MAJORITY` of its area must agree. The warning then names the
  shell and what it was taken for.

Only shells with triangles of both directions are looked at. A shell that is wrong as a whole is
consistent and stays as it is: an inverted body, or a cavity whose normals point the wrong way.
The checks of :func:`~mrfoundry.geometry.surface_mesh.check_surface_mesh` judge those.

**Rounding of the areas.** A file with float32 coordinates (STL) moves every coordinate by up to
half a unit in the last place, ``u = eps / 2 * largest |coordinate|``, so a corner by up to
``sqrt(3) u``. Moving one corner of a triangle by ``d`` changes its area by at most half the
opposite side times ``d``, so rounding all three changes it by at most ``sqrt(3) / 2 * u`` times
its perimeter (to first order in ``u``). The difference between the two areas of a shell is
uncertain by the sum of that over its triangles.

**Not repaired.** The surface is returned as it is, with no triangle turned, when any edge does
not have exactly two triangles (an open surface, bodies that share an edge or a face outline), and
when any shell cannot be oriented or has no sufficient majority.
:func:`~mrfoundry.geometry.surface_mesh.check_surface_mesh` then reports it.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from typing import Final

import numpy as np
from numpy.typing import NDArray

from mrfoundry.geometry.shells import (
    _INSIDE_OFFSET_FRACTION,
    _PIERCE_TOLERANCE_FRACTION,
    ShellRole,
    _enclosures,
    _ShellGeometry,
    _surfaces_cross,
    _test_points,
    find_shells,
)
from mrfoundry.geometry.surface_mesh import ImportWarning, ImportWarningCode, SurfaceMesh

__all__ = ["INNER_SHELL_MAJORITY", "OrientedSurface", "TurnedInnerShell", "orient_triangles"]

INNER_SHELL_MAJORITY: Final = 2.0 / 3.0
"""Smallest share of the area of a shell inside another one that must face one way for a repair.

A numerical parameter: a careful choice, not a measurement and not a physical constant. Below it
the direction, which decides between cavity and metal, is not taken from the file."""


@dataclass(frozen=True)
class TurnedInnerShell:
    """A shell inside another one, or partly inside, some triangles of which were turned.

    Attributes:
        role: What the shell was taken for: a body, or the wall of a cavity (void).
        triangles_turned: Number of its triangles that were turned.
        center_m: Center of its bounding box.
        extent_m: Edge lengths of its bounding box.
    """

    role: ShellRole
    triangles_turned: int
    center_m: tuple[float, float, float]
    extent_m: tuple[float, float, float]


@dataclass(frozen=True, eq=False)
class OrientedSurface:
    """The result of :func:`orient_triangles`.

    Attributes:
        mesh: The surface; the object that was given when no triangle was turned.
        triangles_turned: Number of triangles turned.
        inner_shells: The repaired shells that lie inside another one.
    """

    mesh: SurfaceMesh
    triangles_turned: int = 0
    inner_shells: tuple[TurnedInnerShell, ...] = ()

    def warnings(self) -> list[ImportWarning]:
        """The warning that triangles were turned; none when there are none."""
        if self.triangles_turned == 0:
            return []
        message = (
            f"{self.triangles_turned} of the {len(self.mesh.faces)} triangles of the surface "
            f"{'was' if self.triangles_turned == 1 else 'were'} turned to match the neighboring "
            "triangles; each closed shell now faces the way most of its area does in the file"
        )
        for shell in self.inner_shells:
            taken, other = (
                ("a cavity", "a body") if shell.role is ShellRole.VOID else ("a body", "a cavity")
            )
            center = ", ".join(f"{x:.4g}" for x in shell.center_m)
            extent = " x ".join(f"{x:.4g}" for x in shell.extent_m)
            message += (
                f"; the shell of {extent} m around ({center}) m, inside another one or partly "
                f"inside, was taken for {taken}: check that it is not {other}"
            )
        return [ImportWarning(ImportWarningCode.TRIANGLES_TURNED, message)]


def orient_triangles(mesh: SurfaceMesh) -> OrientedSurface:
    """Turn the triangles of a closed surface that face the other way than their neighbors.

    See the module docstring for the rule and for the surfaces that are left as they are. Only
    the order of the corners of a triangle changes, not the vertices or the order of the
    triangles.

    Args:
        mesh: A surface mesh whose equal vertices are merged, without collapsed triangles.
    """
    unchanged = OrientedSurface(mesh)
    faces = mesh.faces
    # One "use" per triangle side: the edge from corner k to corner k + 1.
    starts, ends = faces.reshape(-1), faces[:, [1, 2, 0]].reshape(-1)
    forward = starts < ends
    keys = np.minimum(starts, ends) * len(mesh.vertices_m) + np.maximum(starts, ends)
    del starts, ends
    # Every edge as often in one direction as in the other: nothing to turn. Two sorts, so
    # that a sound file pays little.
    if 2 * np.count_nonzero(forward) == len(forward) and np.array_equal(
        np.sort(keys[forward]), np.sort(keys[~forward])
    ):
        return unchanged
    uses = np.argsort(keys, kind="stable")
    ordered = keys[uses]
    if len(ordered) % 2 or np.any(ordered[::2] != ordered[1::2]):
        return unchanged  # an edge with an odd number of triangles
    if np.any(ordered[2::2] == ordered[:-2:2]):
        return unchanged  # an edge with four or more
    shells = _consistent_shells(len(faces), uses.reshape(-1, 2), forward)
    if shells is None:
        return unchanged
    shell, turned = shells
    corners = mesh.triangles_m
    sides = np.roll(corners, -1, axis=1) - corners
    area = 0.5 * np.linalg.norm(np.cross(sides[:, 0], sides[:, 1]), axis=1)
    perimeter = np.linalg.norm(sides, axis=2).sum(axis=1)
    total = np.bincount(shell, weights=area)
    wrong = np.bincount(shell, weights=area * turned)
    number = np.bincount(shell)
    number_turned = np.bincount(shell, weights=turned)
    mixed = (number_turned > 0) & (number_turned < number)
    # The areas that face each way, and how far rounding can shift their difference.
    difference = 2.0 * wrong - total
    corner_m = 0.5 * float(np.finfo(np.float32).eps) * float(np.abs(mesh.bounds_m).max())
    rounding = 0.5 * math.sqrt(3.0) * corner_m * np.bincount(shell, weights=perimeter)
    if np.any(mixed & (np.abs(difference) <= rounding)):
        return unchanged
    turned ^= np.where(mixed, difference > 0.0, number_turned > 0)[shell]
    repaired = replace(mesh, faces=np.where(turned[:, None], faces[:, ::-1], faces))
    inner: list[int] = []
    for k in np.flatnonzero(mixed).tolist():
        if _reaches_into_another(repaired, shell, k):
            if max(wrong[k], total[k] - wrong[k]) < INNER_SHELL_MAJORITY * total[k]:
                return unchanged
            inner.append(k)
    return OrientedSurface(
        repaired, int(np.count_nonzero(turned)), _described(repaired, shell, turned, inner)
    )


def _consistent_shells(
    count: int, neighbors: NDArray[np.int64], forward: NDArray[np.bool_]
) -> tuple[NDArray[np.int64], NDArray[np.bool_]] | None:
    """The shell of every triangle, and which triangles to turn for one of the two consistent
    orientations of each shell; ``None`` when a shell has none.

    Args:
        count: Number of triangles.
        neighbors: The two uses of every edge, shape ``(e, 2)``.
        forward: Whether each use runs from the lower to the higher vertex index.
    """
    from scipy.sparse import coo_array  # heavy: keep it off the import path of the CLI
    from scipy.sparse.csgraph import connected_components

    # Two nodes per triangle, as it is (t) and turned (t + count), linked to the state of the
    # neighbor that fits. A shell gives two components, one the reverse of the other; when both
    # nodes of a triangle are in one component, it cannot be oriented.
    first, second = neighbors.T
    same = count * (forward[first] == forward[second])
    a, b = first // 3, second // 3
    rows = np.concatenate([a, a + count])
    columns = np.concatenate([b + same, b + count - same])
    graph = coo_array((np.ones(len(rows), dtype=np.int8), (rows, columns)), shape=(2 * count,) * 2)
    _, state = connected_components(graph, directed=False)
    as_is, reverse = state[:count], state[count:]
    if np.any(as_is == reverse):
        return None
    _, shell = np.unique(np.minimum(as_is, reverse), return_inverse=True)
    return shell.ravel().astype(np.int64), as_is > reverse


def _reaches_into_another(mesh: SurfaceMesh, shell: NDArray[np.int64], k: int) -> bool:
    """Whether shell ``k`` lies inside another shell or partly inside.

    Partly inside when a test point of :mod:`.shells` lies in another shell, or when the two
    surfaces cross. Shells that only touch do neither.
    """
    diagonal = mesh.diagonal_m
    tolerance = _PIERCE_TOLERANCE_FRACTION * diagonal
    offset = _INSIDE_OFFSET_FRACTION * diagonal
    corners = mesh.triangles_m
    low = np.full((int(shell.max()) + 1, 3), np.inf)
    high = -low
    np.minimum.at(low, shell, corners.min(axis=1))
    np.maximum.at(high, shell, corners.max(axis=1))
    near = np.all((low <= high[k] + tolerance) & (low[k] <= high + tolerance), axis=1)
    near[k] = False
    if not near.any():
        return False

    def geometry(j: int) -> _ShellGeometry:
        rows = np.flatnonzero(shell == j)
        volume = float(np.linalg.det(corners[rows] - corners[rows[0], 0]).sum()) / 6.0
        return _ShellGeometry(mesh.vertices_m, mesh.faces[rows], corners[rows], volume)

    own = geometry(k)
    points = _test_points(own.triangles, own.orientation, diagonal)
    for j in np.flatnonzero(near).tolist():
        other = geometry(j)
        if (
            np.any(_enclosures(points, other, diagonal) != 0)
            or _surfaces_cross(own, other, tolerance, offset)
            or _surfaces_cross(other, own, tolerance, offset)
        ):
            return True
    return False


def _described(
    mesh: SurfaceMesh, shell: NDArray[np.int64], turned: NDArray[np.bool_], inner: list[int]
) -> tuple[TurnedInnerShell, ...]:
    """The shells ``inner`` with the roles they have in the repaired mesh."""
    if not inner:
        return ()
    structure = find_shells(mesh)
    found = []
    for k in inner:
        rows = np.flatnonzero(shell == k)
        corners = mesh.vertices_m[mesh.faces[rows]].reshape(-1, 3)
        low, high = corners.min(axis=0), corners.max(axis=0)
        cx, cy, cz = (0.5 * (low + high)).tolist()
        dx, dy, dz = (high - low).tolist()
        found.append(
            TurnedInnerShell(
                role=structure.shells[structure.face_shell[rows[0]]].role,
                triangles_turned=int(np.count_nonzero(turned[rows])),
                center_m=(cx, cy, cz),
                extent_m=(dx, dy, dz),
            )
        )
    return tuple(found)
