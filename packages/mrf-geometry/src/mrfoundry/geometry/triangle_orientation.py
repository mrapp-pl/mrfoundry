"""Repair of single triangles that face the wrong way in a closed surface (issue #2520).

Triangles are oriented counterclockwise when seen from outside the solid. In a closed surface
two neighbors then run along their common edge in opposite directions. One triangle that does
not leaves the whole surface without a known orientation: the roles of the shells
(:mod:`mrfoundry.geometry.shells`) are unknown, and the voxel fill falls back to the parity
rule, for which the overlap of two bodies is empty. :func:`orient_triangles` turns such
triangles at import, before touching bodies are separated and before any check, so everything
that reads the surface (the fill, the cooling surface, the distances, the volume) sees the
same triangles. The file and its hash are not changed; the import warns and records the number
of triangles turned.

**What is certain.** Across an edge that two triangles share, one of them fixes the other. So
the triangles of a closed shell have only two consistent orientations, one the reverse of the
other, or none (a surface such as a Klein bottle).

**What is assumed.** The triangles alone do not tell which of the two is right: a shell inside
a body can be the wall of a void or another body. The one is taken that keeps **more than half
of the triangles of the shell, by number and by area**, as the file has them. This assumes
that the file is right about most of the shell; it does not check it. Both measures must agree,
because each has a blind spot: a finely divided fillet that faces the wrong way is most of the
triangles but little area, and a large flat face is few triangles. A single wrong triangle is
always the minority of both, as no triangle of a closed shell has more area than all the others
together. A shell that is wrong as a whole is consistent, so it is left as it is: an inverted
body, or a void whose normals point the wrong way. The later checks judge those.

**Bodies that share edges.** An edge used by four or more triangles does not tell which of them
are neighbors. The triangles are first oriented within the patches that such edges bound. A
correct surface runs along every edge as often in one direction as in the other, so patches
are turned, the one that mends most first and then the one that changes the fewest triangles,
until that holds. The bodies are then separated
(:func:`~mrfoundry.geometry.mesh_cleanup.separate_touching_bodies`) and the rule above is
applied to each shell.

**Not repaired.** The surface is returned as it is, with no triangle turned, when any part of
it is open (an edge with an odd number of triangles), cannot be oriented, has no majority or two
that contradict each other, or has bodies that cannot be separated.
:func:`~mrfoundry.geometry.surface_mesh.check_surface_mesh` then reports it.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Final

import numpy as np
from numpy.typing import NDArray

from mrfoundry.geometry.mesh_cleanup import separate_touching_bodies
from mrfoundry.geometry.shells import _edge_connected_components, _edge_keys
from mrfoundry.geometry.surface_mesh import ImportWarning, ImportWarningCode, SurfaceMesh

__all__ = ["orient_triangles", "turned_triangles_warnings"]

# Numerical tolerance, not a physical constant: shares of the area of a shell closer to one half
# than this are a tie. Above the rounding of float32 STL coordinates.
_TIE_FRACTION: Final = 1e-6
# Patches turned one after the other at the edges of touching bodies. A software limit on the
# time spent on a badly broken file.
_MAX_PATCH_TURNS: Final = 1000


def orient_triangles(mesh: SurfaceMesh) -> tuple[SurfaceMesh, int]:
    """Turn the triangles of a closed surface that face the other way than their neighbors.

    See the module docstring for the rule and for the surfaces that are left as they are.

    Args:
        mesh: A surface mesh whose equal vertices are merged, without collapsed triangles.

    Returns:
        The mesh and the number of triangles turned. The mesh is the same object when that
        number is 0. The vertices and the order of the triangles do not change.
    """
    faces = mesh.faces
    count = len(faces)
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
        return mesh, 0
    _, edge, uses = np.unique(keys, return_inverse=True, return_counts=True)
    edge = edge.ravel()
    if np.any(uses % 2):
        return mesh, 0
    patches = _oriented_patches(count, edge, uses, forward)
    if patches is None:
        return mesh, 0
    patch, turned = patches
    shell = patch
    if np.any(uses > 2):
        balanced = _balanced(patch, turned, edge, uses, forward)
        if balanced is None:
            return mesh, 0
        turned = balanced
        separated, _ = separate_touching_bodies(_turn(mesh, turned))
        # Bodies that are still joined at an edge cannot be told apart.
        if 2 * len(np.unique(_edge_keys(separated.faces))) != len(keys):
            return mesh, 0
        shell = _edge_connected_components(separated.faces)
    against = _against_the_majority(mesh, shell, turned)
    if against is None:
        return mesh, 0
    turned = turned ^ against[shell]
    return _turn(mesh, turned), int(np.count_nonzero(turned))


def turned_triangles_warnings(turned: int, total: int) -> list[ImportWarning]:
    """The import warning that ``turned`` of ``total`` triangles were turned; none for 0."""
    if turned == 0:
        return []
    verb = "was" if turned == 1 else "were"
    return [
        ImportWarning(
            ImportWarningCode.TRIANGLES_TURNED,
            f"{turned} of the {total} triangles of the surface {verb} turned at import to match "
            "the neighboring triangles; each closed shell faces the way most of its triangles "
            "do in the file, which the import cannot check; if a result looks wrong, repair the "
            "orientation in CAD",
        )
    ]


def _turn(mesh: SurfaceMesh, turned: NDArray[np.bool_]) -> SurfaceMesh:
    return replace(mesh, faces=np.where(turned[:, None], mesh.faces[:, ::-1], mesh.faces))


def _oriented_patches(
    count: int, edge: NDArray[np.int64], uses: NDArray[np.int64], forward: NDArray[np.bool_]
) -> tuple[NDArray[np.int64], NDArray[np.bool_]] | None:
    """The patches joined across edges of two triangles, and one consistent orientation of each.

    Returns:
        The patch of every triangle and whether the triangle has to be turned for that
        orientation, of the two the one that turns fewer triangles; ``None`` when a patch
        cannot be oriented.
    """
    from scipy.sparse import coo_array  # heavy: keep it off the import path of the CLI
    from scipy.sparse.csgraph import connected_components

    # Two nodes per triangle, as it is (t) and turned (t + count), linked to the state of the
    # neighbor that fits. A patch gives two components, one the reverse of the other; when both
    # nodes of a triangle are in one component, it cannot be oriented.
    side = np.argsort(edge, kind="stable")
    first, second = side[uses[edge[side]] == 2].reshape(-1, 2).T
    same = count * (forward[first] == forward[second])
    a, b = first // 3, second // 3
    rows = np.concatenate([a, a + count])
    columns = np.concatenate([b + same, b + count - same])
    graph = coo_array((np.ones(len(rows), dtype=np.int8), (rows, columns)), shape=(2 * count,) * 2)
    _, state = connected_components(graph, directed=False)
    as_is, reverse = state[:count], state[count:]
    if np.any(as_is == reverse):
        return None
    _, patch = np.unique(np.minimum(as_is, reverse), return_inverse=True)
    patch = patch.ravel()
    turned = as_is > reverse
    most = 2 * np.bincount(patch, weights=turned) > np.bincount(patch)
    return patch, turned ^ most[patch]


def _balanced(
    patch: NDArray[np.int64],
    turned: NDArray[np.bool_],
    edge: NDArray[np.int64],
    uses: NDArray[np.int64],
    forward: NDArray[np.bool_],
) -> NDArray[np.bool_] | None:
    """``turned`` with whole patches reversed until every crowded edge is used as often in one
    direction as in the other; ``None`` when that is not reached."""
    crowded = np.flatnonzero(uses[edge] > 2)
    owner = patch[crowded // 3]
    direction = np.where(forward[crowded] ^ turned[crowded // 3], 1, -1)
    # The net direction of each patch along each crowded edge, once per pair of the two.
    _, row = np.unique(edge[crowded], return_inverse=True)
    patches = int(patch.max()) + 1
    pairs, pair = np.unique(row.ravel() * patches + owner, return_inverse=True)
    net = np.bincount(pair.ravel(), weights=direction).astype(np.int64)
    row, owner = pairs // patches, pairs % patches
    more = np.bincount(patch) - 2 * np.bincount(patch, weights=turned)  # turned by a reversal
    reverse = np.zeros(patches, dtype=bool)
    for _ in range(_MAX_PATCH_TURNS):
        excess = np.bincount(row, weights=net)
        if not excess.any():
            return turned ^ reverse[patch]
        gain = np.bincount(
            owner, weights=np.abs(excess[row]) - np.abs(excess[row] - 2 * net), minlength=patches
        )
        best = np.flatnonzero(gain == gain.max())
        if gain[best[0]] <= 0:
            return None
        chosen = best[np.argmin(more[best])]
        reverse[chosen] ^= True
        more[chosen] *= -1
        net[owner == chosen] *= -1
    return None


def _against_the_majority(
    mesh: SurfaceMesh, shell: NDArray[np.int64], turned: NDArray[np.bool_]
) -> NDArray[np.bool_] | None:
    """Whether ``turned`` turns most of the triangles of each shell, so that the reverse
    orientation is the one to take; ``None`` when a shell has no clear majority."""
    corners = mesh.triangles_m
    normals = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
    area = np.linalg.norm(normals, axis=1)
    number = np.bincount(shell)
    number_turned = np.bincount(shell, weights=turned)
    by_number = 2 * number_turned - number
    total = np.bincount(shell, weights=area)
    by_area = 2 * np.bincount(shell, weights=area * turned) - total
    mixed = (number_turned > 0) & (number_turned < number)
    clear = (by_number * by_area > 0) & (np.abs(by_area) > _TIE_FRACTION * total)
    if np.any(mixed & ~clear):
        return None
    against: NDArray[np.bool_] = by_number > 0
    return against
