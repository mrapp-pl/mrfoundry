"""Clean-up of a surface mesh after its equal vertices were merged across the whole file.

The readers merge vertices with equal coordinates (:meth:`SurfaceMesh.from_arrays`), so that
triangles sharing an edge also share its vertices and the watertightness check can see it.
The merge runs over the whole file, not per body, which has two side effects that this
module undoes before the import checks run:

* **Collapsed triangles.** A triangle whose corners coincide once equal vertices are merged
  (OCCT's nodes at the pole of a sphere, an STL facet with two equal corners) encloses no
  area, and its edges would count as unshared, so a closed surface would look open.
  :func:`drop_collapsed_triangles` removes them, and the vertices no kept triangle uses.
* **Bodies that touch.** Two separate bodies that share a corner, an edge or a whole face
  (a riser standing on a face of the casting with the same footprint, a plate split into
  two halves, a sleeve around a riser) get the same vertices along the shared edges, so
  such an edge is used by four triangles instead of two and the surface looks open
  although every body is closed. :func:`separate_touching_bodies` pairs the triangles of
  every such edge again, decides which body each triangle belongs to and gives every body
  its own copy of the shared vertices. Each body is then checked for watertightness on its
  own.

**Bodies known from the rest of their surface.** Two bodies that overlap can share an edge as well:
two bars of a frame that share a corner edge. Their faces lie in the same half-planes there, so
the angles cannot tell them apart. The rest of the surface can: triangles joined across edges with
exactly two uses belong to one body. Where the triangles at a shared edge fall into such groups of
two, one in each direction, the two of a group are partners, and the angles are not looked at.

**Pairing rule for the other edges.** Triangles are oriented counterclockwise when seen from
outside, so the material lies behind each triangle. Around an edge used by several triangles, the
partner of a triangle is the first triangle met when turning about the edge from the triangle into
its material: the one that closes the material wedge of its body. Only triangles that use the edge
in the opposite direction qualify (a closed, consistently oriented body uses each of its edges once
in each direction), and a triangle lying in the same half-plane (a face shared by two touching
bodies) counts as a full turn away. When this pairing is not one-to-one, or two candidates lie in
the same half-plane, the next rule is tried.

**Voids that touch.** Two voids that share a whole face (two cores that meet) have their material
on the outside: turning into it leads from the side of one void to the side of the other. So where
the rule above fails, the same rule is tried with the turn away from the material, which closes the
wedge of each void (issue #2966). At the edge where four voids meet, both rules pair all triangles,
and only the second gives closed voids. So when the surface is not watertight in the end, the two
rules are tried again in the other order, and that result is taken if it is watertight.

An edge that neither rule pairs is left as it is and the surface is reported as not watertight: for
example two coincident copies of the same body, which are not two touching bodies.
"""

from __future__ import annotations

from typing import Final

import numpy as np
from numpy.typing import NDArray

from mrfoundry.geometry.surface_mesh import SurfaceMesh

__all__ = ["drop_collapsed_triangles", "separate_by_surface", "separate_touching_bodies"]

_FULL_TURN_RAD: Final = 2.0 * np.pi


def drop_collapsed_triangles(mesh: SurfaceMesh) -> tuple[SurfaceMesh, int]:
    """Remove the triangles whose corners coincide once equal vertices are merged.

    Such a triangle encloses no area and its edges would count as unshared (see the module
    docstring). When a triangle is removed, only the vertices the kept triangles use remain
    (issue #1607): the corners of a facet collapsed far from the body (an all-zero STL
    record at the origin) would otherwise stay in the bounding box and its diagonal. The
    remaining vertices keep their order and the triangles are renumbered to match. A mesh
    without collapsed triangles, and a mesh made only of collapsed triangles, are returned
    unchanged (the same object), the latter so that the caller can report it instead of
    failing on an empty mesh.

    Args:
        mesh: A surface mesh whose equal vertices are merged.

    Returns:
        The mesh without collapsed triangles and the number of triangles removed.
    """
    faces = mesh.faces
    collapsed = (
        (faces[:, 0] == faces[:, 1]) | (faces[:, 1] == faces[:, 2]) | (faces[:, 0] == faces[:, 2])
    )
    count = int(np.count_nonzero(collapsed))
    if count == 0 or count == len(faces):
        return mesh, count
    # Sorted, so the vertices that remain keep their order.
    used, new_faces = np.unique(faces[~collapsed], return_inverse=True)
    kept = SurfaceMesh.from_arrays(
        mesh.vertices_m[used],
        new_faces.reshape(-1, 3),
        merge_vertices=False,
        source_unit=mesh.source_unit,
    )
    return kept, count


def separate_touching_bodies(mesh: SurfaceMesh) -> tuple[SurfaceMesh, int]:
    """Give separate bodies that share vertices along an edge their own vertices again.

    See the module docstring for the pairing rule. Edges used by two triangles, and edges
    whose triangles cannot be paired unambiguously, are kept as they are.

    Args:
        mesh: A surface mesh whose equal vertices are merged, without collapsed triangles.

    Returns:
        The mesh and the number of edges that were shared by touching bodies and are now
        separate. The mesh is returned unchanged (the same object) when that number is 0.
    """
    faces = mesh.faces
    vertex_count = len(mesh.vertices_m)
    # One "use" per triangle side: the edge from corner k to corner k + 1.
    starts = faces.reshape(-1)
    ends = faces[:, [1, 2, 0]].reshape(-1)
    lower = np.minimum(starts, ends)
    upper = np.maximum(starts, ends)
    _, edge_of_use, uses_per_edge = np.unique(
        lower * vertex_count + upper, return_inverse=True, return_counts=True
    )
    edge_of_use = edge_of_use.ravel()
    crowded = uses_per_edge[edge_of_use] > 2
    if not crowded.any():
        return mesh, 0

    crowded_uses = np.flatnonzero(crowded)
    forward = (starts == lower)[crowded_uses]
    by_surface = _pair_by_surface(crowded_uses, edge_of_use, forward, ~crowded)
    results: list[tuple[SurfaceMesh, int]] = []
    # The wedges of material before those of the voids, then the other way round (module docstring).
    for order in ((True, False), (False, True)):
        partner = by_surface.copy()
        for into_material in order:
            rest = np.flatnonzero(partner < 0)
            if not len(rest):
                break
            by_angle = _pair_crowded_uses(
                mesh, crowded_uses[rest], edge_of_use, lower, upper, into_material=into_material
            )
            found = by_angle >= 0
            partner[rest[found]] = rest[by_angle[found]]
        results.append(_separated(mesh, crowded_uses, partner, edge_of_use))
        if results[-1][0].is_watertight:
            return results[-1]
    return results[0]


def separate_by_surface(mesh: SurfaceMesh) -> SurfaceMesh | None:
    """The mesh with separate bodies, when the rest of their surface tells all of them apart.

    The first rule of the module docstring, without looking at the directions of the triangles:
    for a surface in which some of them face the wrong way
    (:mod:`mrfoundry.geometry.triangle_orientation`).

    Args:
        mesh: A surface mesh whose equal vertices are merged, without collapsed triangles.

    Returns:
        The separated mesh, with the triangles in the same order; ``None`` when it would not be
        watertight, or when no edge has more than two triangles.
    """
    faces = mesh.faces
    ends = np.sort(np.stack([faces, faces[:, [1, 2, 0]]], axis=2).reshape(-1, 2), axis=1)
    _, edge_of_use, uses_per_edge = np.unique(
        ends[:, 0] * len(mesh.vertices_m) + ends[:, 1], return_inverse=True, return_counts=True
    )
    edge_of_use = edge_of_use.ravel()
    crowded = uses_per_edge[edge_of_use] > 2
    if not crowded.any():
        return None
    uses = np.flatnonzero(crowded)
    separated, _ = _separated(
        mesh, uses, _pair_by_surface(uses, edge_of_use, None, ~crowded), edge_of_use
    )
    return separated if separated.is_watertight else None


def _separated(
    mesh: SurfaceMesh,
    crowded_uses: NDArray[np.int64],
    partner: NDArray[np.int64],
    edge_of_use: NDArray[np.int64],
) -> tuple[SurfaceMesh, int]:
    """The mesh with one copy of a vertex per body that uses it, and the number of edges that
    are no longer shared by bodies.

    Args:
        mesh: The surface mesh.
        crowded_uses: The uses of the edges with more than two uses.
        partner: Partner of each of them, as an index into ``crowded_uses``, or ``-1``.
        edge_of_use: Edge of every triangle side.
    """
    paired = partner >= 0
    if not paired.any():
        return mesh, 0
    faces = mesh.faces
    vertex_count, edge_total = len(mesh.vertices_m), int(edge_of_use.max()) + 1
    # Link every triangle side to the edge itself, or for a side that was paired, to the pair.
    # Triangles with a side linked to the same thing belong to one body.
    link = edge_of_use.copy()
    link[crowded_uses[paired]] = edge_total + np.minimum(
        crowded_uses[paired], crowded_uses[partner[paired]]
    )
    body_of_face = _joined_faces(link, edge_total + len(edge_of_use))
    # One copy of every vertex per body that uses it.
    keys = body_of_face[:, None] * vertex_count + faces
    unique_keys, new_faces = np.unique(keys.reshape(-1), return_inverse=True)
    separated = SurfaceMesh.from_arrays(
        mesh.vertices_m[unique_keys % vertex_count],
        new_faces.reshape(-1, 3),
        merge_vertices=False,
        source_unit=mesh.source_unit,
    )
    count = _crowded_edge_count(faces) - _crowded_edge_count(separated.faces)
    if count == 0:
        return mesh, 0
    return separated, count


def _joined_faces(link: NDArray[np.int64], link_count: int) -> NDArray[np.int64]:
    """Label of the group of triangles each triangle is joined to.

    Args:
        link: What each triangle side is linked to, three per triangle, below ``link_count``;
            two triangles with a side linked to the same number are joined.
        link_count: Size of the range of ``link``.
    """
    from scipy.sparse import coo_array  # heavy: keep it off the import path of the CLI
    from scipy.sparse.csgraph import connected_components

    face_count = len(link) // 3
    rows = np.repeat(np.arange(face_count, dtype=np.int64), 3)
    node_count = face_count + link_count
    graph = coo_array(
        (np.ones(len(rows), dtype=np.int8), (rows, face_count + link)),
        shape=(node_count, node_count),
    )
    _, labels = connected_components(graph, directed=False)
    return np.asarray(labels[:face_count], dtype=np.int64)


def _pair_by_surface(
    uses: NDArray[np.int64],
    edge_of_use: NDArray[np.int64],
    forward: NDArray[np.bool_] | None,
    sound: NDArray[np.bool_],
) -> NDArray[np.int64]:
    """Partner of every use of a crowded edge that the rest of the surface tells, else ``-1``.

    Args:
        uses: The uses of the edges with more than two uses.
        edge_of_use: Edge of every triangle side.
        forward: Whether each of ``uses`` runs from the lower to the upper vertex index: partners
            run in opposite directions. ``None`` when the directions are not reliable: then two
            partners can be any two of the four uses of one group, which stay one body anyway.
        sound: Whether the edge of a triangle side has at most two uses, one flag per side.

    Returns:
        Index into ``uses``, one per use. An edge is paired as a whole or not at all.
    """
    side_count = len(edge_of_use)
    edge_total = int(edge_of_use.max()) + 1
    # A side at a crowded edge is linked to nothing but itself.
    link = np.where(sound, edge_of_use, edge_total + np.arange(side_count))
    group = _joined_faces(link, edge_total + side_count)[uses // 3]
    edge = edge_of_use[uses]
    order = np.lexsort((group, edge) if forward is None else (forward, group, edge))
    partner = np.full(len(uses), -1, dtype=np.int64)
    # In this order the uses of an edge that can be paired come two by two: one group, first the
    # backward and then the forward use. A group with two of each comes backward, backward, forward,
    # forward: it does not tell which two belong together, and is not paired.
    edge, group = edge[order], group[order]
    starts = np.flatnonzero(np.r_[True, edge[1:] != edge[:-1]])
    sizes = np.diff(np.r_[starts, len(order)])
    place = np.arange(len(order)) - np.repeat(starts, sizes)
    first = np.flatnonzero(place % 2 == 0)
    first = first[first + 1 < len(order)]
    second = first + 1
    alike = (edge[first] == edge[second]) & (group[first] == group[second])
    if forward is not None:
        alike &= ~forward[order[first]] & forward[order[second]]
    good = np.zeros(len(order), dtype=bool)
    good[first[alike]] = good[second[alike]] = True
    whole = np.repeat(np.logical_and.reduceat(good, starts), sizes)
    pairs = first[alike & whole[first]]
    partner[order[pairs]] = order[pairs + 1]
    partner[order[pairs + 1]] = order[pairs]
    return partner


def _pair_crowded_uses(
    mesh: SurfaceMesh,
    uses: NDArray[np.int64],
    edge_of_use: NDArray[np.int64],
    lower: NDArray[np.int64],
    upper: NDArray[np.int64],
    *,
    into_material: bool,
) -> NDArray[np.int64]:
    """Partner of every use of an edge with more than two uses, as an index into ``uses``.

    ``-1`` for every use of an edge whose uses cannot all be paired one-to-one. The partner is
    looked for by turning about the edge into the material of the triangle, or away from it when
    ``into_material`` is false.
    """
    faces = mesh.faces
    vertices = mesh.vertices_m
    # A third corner of a triangle closer than this to the half-plane of another triangle around
    # their shared edge counts as lying in that half-plane (the face shared by two touching bodies).
    tolerance_m = mesh.contact_tolerance_m
    # Group the uses by edge.
    order = np.argsort(edge_of_use[uses], kind="stable")
    uses = uses[order]
    edges = edge_of_use[uses]
    group_start = np.flatnonzero(np.r_[True, edges[1:] != edges[:-1]])
    group_size = np.diff(np.r_[group_start, len(uses)])
    group_of = np.repeat(np.arange(len(group_start)), group_size)

    face = uses // 3
    corner = uses % 3
    third = faces[face, (corner + 2) % 3]
    # Whether the triangle runs along the edge from its lower to its upper vertex index.
    forward = faces[face, corner] == lower[uses]
    origin = vertices[lower[uses]]
    axis = vertices[upper[uses]] - origin
    axis /= np.linalg.norm(axis, axis=1)[:, None]
    # The half-plane of each triangle around the edge, as the unit vector from the edge
    # towards its third corner, and its angle about the edge.
    reach = vertices[third] - origin
    reach -= np.einsum("ij,ij->i", reach, axis)[:, None] * axis
    reach_m = np.linalg.norm(reach, axis=1)
    degenerate = reach_m <= tolerance_m
    reach /= np.where(degenerate, 1.0, reach_m)[:, None]
    first = reach[group_start[group_of]]
    second = np.cross(axis, first)
    angle = np.arctan2(np.einsum("ij,ij->i", reach, second), np.einsum("ij,ij->i", reach, first))
    # The material lies behind the triangle: turning about the edge towards it is the
    # negative sense for a triangle running from the lower to the upper vertex.
    sense = np.where(forward, -1.0, 1.0)
    if not into_material:
        sense = -sense

    # All ordered pairs (i, j) of uses of the same edge.
    sizes = group_size[group_of]
    i = np.repeat(np.arange(len(uses)), sizes)
    local = np.arange(len(i)) - np.repeat(np.cumsum(sizes) - sizes, sizes)
    j = group_start[group_of[i]] + local
    candidate = forward[i] != forward[j]
    i, j = i[candidate], j[candidate]
    turn = np.mod(sense[i] * (angle[j] - angle[i]), _FULL_TURN_RAD)
    # A triangle in the same half-plane is a full turn away (another body's shared face).
    same_plane = np.minimum(turn, _FULL_TURN_RAD - turn) * reach_m[j] <= tolerance_m
    turn = np.where(same_plane, _FULL_TURN_RAD, turn)

    partner = np.full(len(uses), -1, dtype=np.int64)
    ambiguous = np.zeros(len(uses), dtype=bool)
    if len(i):
        ranked = np.lexsort((turn, i))
        i, j, turn = i[ranked], j[ranked], turn[ranked]
        heads = np.flatnonzero(np.r_[True, i[1:] != i[:-1]])
        partner[i[heads]] = j[heads]
        # The runner-up of a use comes right after its best candidate.
        runner = heads + 1
        has_runner = runner < len(i)
        runner = runner[has_runner]
        same_use = i[runner] == i[heads[has_runner]]
        close = (turn[runner] - turn[heads[has_runner]]) * reach_m[j[runner]] <= tolerance_m
        ambiguous[i[runner[same_use & close]]] = True
    matched = partner >= 0
    mutual = np.zeros(len(uses), dtype=bool)
    mutual[matched] = partner[partner[matched]] == np.flatnonzero(matched)
    bad = ~mutual | ambiguous | degenerate
    bad_group = np.bincount(group_of, weights=bad, minlength=len(group_start)) > 0
    partner[bad_group[group_of]] = -1
    # Back to the order of the ``uses`` the caller passed in.
    result = np.full(len(uses), -1, dtype=np.int64)
    known = partner >= 0
    result[order[known]] = order[partner[known]]
    return result


def _crowded_edge_count(faces: NDArray[np.int64]) -> int:
    """Number of distinct edges used by more than two triangles."""
    edges = np.sort(faces[:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2), axis=1)
    _, counts = np.unique(edges, axis=0, return_counts=True)
    return int(np.count_nonzero(counts > 2))
