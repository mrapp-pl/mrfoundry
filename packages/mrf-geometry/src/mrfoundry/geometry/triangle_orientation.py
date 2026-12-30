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

* A shell **apart from all others** (it may touch them) is a body either way, so its direction
  does not change the metal. Any majority will do. When the two areas differ by no more than
  rounding can explain, it is a tie and there is no repair: the choice would depend on the
  rounding of the file.
* A shell that **lies in, contains or crosses another one**: directions tell cavities from bodies,
  that of an outer shell for the shells inside it as much as their own. At least
  :data:`RELATED_SHELL_MAJORITY` of its area must agree. The warning then names the shell, what
  it was taken for and what the shells inside it were taken for.
* A shell apart from all others can still decide whether the model counts as **inverted as a
  whole** (:mod:`mrfoundry.geometry.shells`), and with that whether a shell elsewhere is a cavity.
  Where it does, it is treated like the shells of the second case.

Only shells with triangles of both directions are looked at. A shell that is wrong as a whole is
consistent and stays as it is: an inverted body, or a cavity whose normals point the wrong way.
The checks of :func:`~mrfoundry.geometry.surface_mesh.check_surface_mesh` judge those.

**Rounding of the areas.** A file with float32 coordinates (STL) moves every coordinate by up to
half a unit in the last place, ``u = eps / 2 * largest |coordinate|``, so a corner by up to
``sqrt(3) u``. Moving one corner of a triangle by ``d`` changes its area by at most half the
opposite side times ``d``, so rounding all three changes it by at most ``sqrt(3) / 2 * u`` times
its perimeter (to first order in ``u``). The difference between the two areas of a shell is
uncertain by the sum of that over its triangles.

**Bodies that share an edge** have an edge with four triangles. They are repaired when the rest of
the surface tells the bodies apart whichever way the triangles face
(:func:`~mrfoundry.geometry.mesh_cleanup.separate_by_surface`, issue #2560): then there is one way
to split it into bodies, and the rules above orient each of them.

**Not repaired.** The surface is returned as it is, with no triangle turned, when it is open, when
bodies share an edge in another way (such as the whole outline of a contact face: the two faces in
it could belong to either body), and when any shell cannot be oriented or has no sufficient
majority.
:func:`~mrfoundry.geometry.surface_mesh.check_surface_mesh` then reports it.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from typing import Final

import numpy as np
from numpy.typing import NDArray

from mrfoundry.core.units import mm_text
from mrfoundry.geometry.mesh_cleanup import separate_by_surface
from mrfoundry.geometry.shells import (
    ShellRole,
    ShellStructure,
    _enclosures,
    _pierce_tolerance_m,
    _ShellGeometry,
    _surfaces_cross,
    _test_points,
    find_shells,
)
from mrfoundry.geometry.surface_mesh import ImportWarning, ImportWarningCode, SurfaceMesh

__all__ = [
    "RELATED_SHELL_MAJORITY",
    "OrientedSurface",
    "RepairedShell",
    "ShellSides",
    "orient_triangles",
    "shell_sides",
]

RELATED_SHELL_MAJORITY: Final = 2.0 / 3.0
"""Smallest share of the area of a shell that must face one way for a repair, when the shell lies
in, contains or crosses another one.

A numerical parameter: a careful choice, not a measurement and not a physical constant. Below it
the direction, which decides between cavity and metal, is not taken from the file."""

_SHELLS_NAMED: Final = 3
"""Number of repaired shells the warning describes; it gives the number of the others."""


_CHECK_ROLES: Final = "check that no cavity was taken for a body and no body for a cavity"


def _counted(cavities: int, bodies: int) -> str:
    """For example "2 cavities and 1 body"; a count of zero is left out."""
    return " and ".join(
        f"{count} {one if count == 1 else many}"
        for count, one, many in ((cavities, "cavity", "cavities"), (bodies, "body", "bodies"))
        if count
    )


@dataclass(frozen=True)
class RepairedShell:
    """A repaired shell whose direction decides between cavity and metal.

    Attributes:
        role: What the shell was taken for: a body, or the wall of a cavity (void).
        triangles_turned: Number of its triangles that were turned.
        agreeing_area_fraction: Share of its area that has the chosen direction in the file.
        center_m: Center of its bounding box.
        extent_m: Edge lengths of its bounding box.
        inside_another: Whether it lies completely inside another shell.
        bodies_crossed: Number of shells it lies partly in, or that lie partly in it, that were
            taken for bodies.
        cavities_crossed: Number of such shells that were taken for cavities.
        crossing_undecided: Whether the opposite direction of this shell would change the role of
            this shell or of one it crosses. Only examined for the shells the warning describes;
            ``True`` for the others that cross a shell.
        bodies_inside: Number of shells completely inside it that were taken for bodies.
        cavities_inside: Number of shells completely inside it that were taken for cavities.
    """

    role: ShellRole
    triangles_turned: int
    agreeing_area_fraction: float
    center_m: tuple[float, float, float]
    extent_m: tuple[float, float, float]
    inside_another: bool
    bodies_crossed: int
    cavities_crossed: int
    crossing_undecided: bool
    bodies_inside: int
    cavities_inside: int

    def description(self) -> str:
        """The shell, what it was taken for and what to check."""
        center = ", ".join(mm_text(x, 4) for x in self.center_m)
        extent = " x ".join(mm_text(x, 4) for x in self.extent_m)
        void = self.role is ShellRole.VOID
        taken, other = ("a cavity", "a body") if void else ("a body", "a cavity")
        found = []
        if self.inside_another:
            found.append(
                f"lies inside another one and was taken for {taken} (check that it is not {other})"
            )
        if self.cavities_crossed or (void and self.bodies_crossed):
            itself = "" if self.inside_another else f", and was itself taken for {taken}"
            found.append(
                "crosses other shells, which were taken for "
                f"{_counted(self.cavities_crossed, self.bodies_crossed)}{itself} ({_CHECK_ROLES})"
            )
        elif self.bodies_crossed:
            text = (
                "overlaps another one, as a riser sunk into a casting does, and was taken for "
                "metal like it"
            )
            if self.crossing_undecided:
                text += " (check that neither of them is a cavity)"
            found.append(text)
        if self.bodies_inside or self.cavities_inside:
            found.append(
                "contains other shells, which were taken for "
                f"{_counted(self.cavities_inside, self.bodies_inside)} ({_CHECK_ROLES})"
            )
        if not found:
            found.append(
                "lies apart from the others, but its direction decides whether the normals of the "
                "whole model count as inverted (check that the cavities of the other shells are "
                "empty)"
            )
        return f"the shell of {extent} mm around ({center}) mm {', and '.join(found)}"


@dataclass(frozen=True, eq=False)
class OrientedSurface:
    """The result of :func:`orient_triangles`.

    Attributes:
        mesh: The surface; the object that was given when no triangle was turned.
        triangles_turned: Number of triangles turned.
        shells_to_check: The repaired shells whose direction decides between cavity and metal,
            the one with the smallest majority first.
    """

    mesh: SurfaceMesh
    triangles_turned: int = 0
    shells_to_check: tuple[RepairedShell, ...] = ()

    def warnings(self) -> list[ImportWarning]:
        """The warning that triangles were turned; none when there are none."""
        if self.triangles_turned == 0:
            return []
        parts = [
            f"{self.triangles_turned} of the {len(self.mesh.faces)} triangles of the surface "
            f"{'was' if self.triangles_turned == 1 else 'were'} turned to match the neighboring "
            "triangles; each closed shell now faces the way most of its area does in the file"
        ]
        parts += [shell.description() for shell in self.shells_to_check[:_SHELLS_NAMED]]
        others = len(self.shells_to_check) - _SHELLS_NAMED
        if others > 0:
            parts.append(
                f"the same kind of check is needed for {others} more repaired "
                f"{'shell' if others == 1 else 'shells'}: look at the model in CAD"
            )
        return [ImportWarning(ImportWarningCode.TRIANGLES_TURNED, "; ".join(parts))]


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
        return _oriented_apart(mesh)  # an edge with four or more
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
    turned ^= (difference > 0.0)[shell]
    repaired = replace(mesh, faces=np.where(turned[:, None], faces[:, ::-1], faces))
    # A closed shell can have no area; it is never mixed here, as that is a tie.
    agreeing = np.maximum(wrong, total - wrong) / np.where(total > 0.0, total, 1.0)
    relations = _Relations(repaired, shell)
    rows = np.flatnonzero(mixed).tolist()
    related = {k: relation for k in rows if (relation := relations.of(k)) is not None}
    apart = [k for k in rows if k not in related]
    if _decide_the_roles(repaired, shell, apart):
        related |= {k: _Relation() for k in apart}
    if any(agreeing[k] < RELATED_SHELL_MAJORITY for k in related):
        return unchanged
    return OrientedSurface(
        repaired,
        int(np.count_nonzero(turned)),
        _described(repaired, relations, related, turned, agreeing),
    )


def _oriented_apart(mesh: SurfaceMesh) -> OrientedSurface:
    """:func:`orient_triangles` for bodies that share edges: each body by itself, when the
    surface tells them apart whichever way the triangles face, else nothing is turned."""
    separated = separate_by_surface(mesh)
    if separated is None:
        return OrientedSurface(mesh)
    result = orient_triangles(separated)
    if result.triangles_turned == 0:
        return OrientedSurface(mesh)
    # The vertices stay shared: separating the bodies is left to the next step of the import.
    turned = np.any(result.mesh.faces != separated.faces, axis=1)
    faces = np.where(turned[:, None], mesh.faces[:, ::-1], mesh.faces)
    return replace(result, mesh=replace(mesh, faces=faces))


@dataclass(frozen=True)
class ShellSides:
    """The side of every triangle on which its own closed shell lies (:func:`shell_sides`).

    Attributes:
        face_shell: The shell of every triangle.
        outward: 1 where the normal of the triangle, as listed, points out of the region that its
            shell encloses, and -1 where it points into it.
    """

    face_shell: NDArray[np.int64]
    outward: NDArray[np.int8]


def shell_sides(mesh: SurfaceMesh) -> ShellSides | None:
    """On which side of every triangle the region lies that its own shell encloses.

    It does not need consistently oriented triangles, since every closed shell has an inside. This
    does not tell the material: a shell can be a void, and shells can overlap.

    Args:
        mesh: A closed surface mesh.

    Returns:
        The sides; ``None`` when an edge does not tell which triangles belong together (bodies
        that share edges and that :func:`~.mesh_cleanup.separate_by_surface` cannot tell apart), or
        when a shell has no inside.
    """
    faces = mesh.faces
    starts, ends = faces.reshape(-1), faces[:, [1, 2, 0]].reshape(-1)
    keys = np.minimum(starts, ends) * len(mesh.vertices_m) + np.maximum(starts, ends)
    uses = np.argsort(keys, kind="stable")
    ordered = keys[uses]
    if len(ordered) % 2 or np.any(ordered[::2] != ordered[1::2]):
        return None
    if np.any(ordered[2::2] == ordered[:-2:2]):
        separated = separate_by_surface(mesh)
        return None if separated is None else shell_sides(separated)
    shells = _consistent_shells(len(faces), uses.reshape(-1, 2), starts < ends)
    if shells is None:
        return None
    shell, turned = shells
    sign = np.where(turned, -1, 1)
    volumes = np.linalg.det(mesh.triangles_m - mesh.bounds_m.mean(axis=0))
    total = np.bincount(shell, weights=sign * volumes)
    if np.any(total == 0.0):
        return None
    return ShellSides(shell, (sign * np.sign(total)[shell]).astype(np.int8))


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


@dataclass
class _Relation:
    """Where a shell lies in relation to the others."""

    inside: bool = False
    crosses: list[int] = field(default_factory=list)
    contains: list[int] = field(default_factory=list)


class _Relations:
    """The tests of :mod:`.shells` between pairs of shells, with what they share kept."""

    def __init__(self, mesh: SurfaceMesh, shell: NDArray[np.int64]) -> None:
        self.mesh = mesh
        self.corners = mesh.triangles_m
        self.diagonal_m = mesh.diagonal_m
        self.contact_m = mesh.contact_tolerance_m
        order = np.argsort(shell, kind="stable")
        starts = np.flatnonzero(np.diff(shell[order], prepend=-1))
        self.members = np.split(order, starts[1:])
        self.low = np.minimum.reduceat(self.corners.min(axis=1)[order], starts)
        self.high = np.maximum.reduceat(self.corners.max(axis=1)[order], starts)
        self.known: dict[int, tuple[_ShellGeometry, NDArray[np.float64]]] = {}

    def shell(self, k: int) -> tuple[_ShellGeometry, NDArray[np.float64]]:
        """Shell ``k`` and its test points."""
        if k not in self.known:
            rows = self.members[k]
            corners = self.corners[rows]
            volume = float(np.linalg.det(corners - corners[0, 0]).sum()) / 6.0
            self.known[k] = (
                _ShellGeometry(self.mesh.vertices_m, self.mesh.faces[rows], corners, volume),
                _test_points(corners, volume, self.contact_m),
            )
        return self.known[k]

    def of(self, k: int) -> _Relation | None:
        """How shell ``k`` lies to the others, or ``None`` when it is apart from all of them.

        Shells that only touch are apart.
        """
        tolerance = _pierce_tolerance_m(self.mesh)
        offset = self.contact_m
        near = np.all(
            (self.low <= self.high[k] + tolerance) & (self.low[k] <= self.high + tolerance), axis=1
        )
        near[k] = False
        found = _Relation()
        for j in np.flatnonzero(near).tolist():
            own, points = self.shell(k)
            other, other_points = self.shell(j)
            within = _enclosures(points, other, self.diagonal_m) != 0
            around = _enclosures(other_points, own, self.diagonal_m) != 0
            if (
                (within.any() and not within.all())
                or (around.any() and not around.all())
                or _surfaces_cross(own, other, tolerance, offset)
                or _surfaces_cross(other, own, tolerance, offset)
            ):
                found.crosses.append(j)
            elif within.any():
                found.inside = True
            elif around.any():
                found.contains.append(j)
        return found if found.crosses or found.inside or found.contains else None


def _decide_the_roles(mesh: SurfaceMesh, shell: NDArray[np.int64], apart: list[int]) -> bool:
    """Whether the direction of the shells ``apart`` changes the role of any shell.

    They have nothing to do with the others, but one of them that faces outwards tells that the
    model is not inverted as a whole.
    """
    if not apart:
        return False
    own = np.isin(shell, apart)
    roles = []
    volumes = np.linalg.det(mesh.triangles_m - mesh.bounds_m.mean(axis=0)) / 6.0
    signs = np.sign(np.bincount(shell, weights=volumes))
    others = np.delete(signs, apart)
    if not (np.any(others > 0.0) and np.any(others < 0.0)):
        return False  # no cavity among the others, whichever way they are read
    for sign in (1.0, -1.0):
        turn = own & (signs[shell] != sign)
        faces = np.where(turn[:, None], mesh.faces[:, ::-1], mesh.faces)
        roles.append([s.role for s in find_shells(replace(mesh, faces=faces)).shells])
    return roles[0] != roles[1]


def _described(
    mesh: SurfaceMesh,
    relations: _Relations,
    related: dict[int, _Relation],
    turned: NDArray[np.bool_],
    agreeing: NDArray[np.float64],
) -> tuple[RepairedShell, ...]:
    """The shells ``related`` with the roles the shells have in the repaired mesh."""
    if not related:
        return ()
    structure = find_shells(mesh)

    def role(k: int, among: ShellStructure = structure) -> ShellRole:
        return among.shells[int(among.face_shell[relations.members[k][0]])].role

    def undecided(k: int, crossed: list[int]) -> bool:
        faces = np.array(mesh.faces)
        faces[relations.members[k]] = faces[relations.members[k], ::-1]
        opposite = find_shells(replace(mesh, faces=faces))
        return any(role(j) is not role(j, opposite) for j in (k, *crossed))

    found = []
    weakest_first = sorted(related.items(), key=lambda item: float(agreeing[item[0]]))
    for place, (k, relation) in enumerate(weakest_first):
        crossed = [role(j) for j in relation.crosses]
        inside = [role(j) for j in relation.contains]
        low, high = relations.low[k], relations.high[k]
        cx, cy, cz = (0.5 * (low + high)).tolist()
        dx, dy, dz = (high - low).tolist()
        found.append(
            RepairedShell(
                role=role(k),
                triangles_turned=int(np.count_nonzero(turned[relations.members[k]])),
                agreeing_area_fraction=float(agreeing[k]),
                center_m=(cx, cy, cz),
                extent_m=(dx, dy, dz),
                inside_another=relation.inside,
                bodies_crossed=crossed.count(ShellRole.BODY),
                cavities_crossed=crossed.count(ShellRole.VOID),
                crossing_undecided=bool(crossed)
                and (place >= _SHELLS_NAMED or undecided(k, relation.crosses)),
                bodies_inside=inside.count(ShellRole.BODY),
                cavities_inside=inside.count(ShellRole.VOID),
            )
        )
    return tuple(found)
