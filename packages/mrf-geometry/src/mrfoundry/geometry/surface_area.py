"""When the area of a surface mesh is not the surface area of the metal.

:attr:`SurfaceMesh.area_m2 <mrfoundry.geometry.SurfaceMesh.area_m2>` adds up all triangles. Where
separate bodies touch or overlap, some of them lie inside the metal, and the sum is too large.
:func:`surface_area_problem` finds these models.

The window and ``mrf info`` follow the same rule with code of their own
(``mrfoundry.app.mesh_numbers``); ``test_surface_area_rule.py`` of ``mrf-app`` compares the two.
"""

from __future__ import annotations

from collections.abc import Iterable
from enum import StrEnum
from weakref import WeakKeyDictionary

from mrfoundry.geometry.surface_mesh import ImportWarning, ImportWarningCode, SurfaceMesh
from mrfoundry.geometry.touching_faces import (
    TouchingFaces,
    bodies_may_meet,
    check_touching_faces,
)

__all__ = ["SurfaceAreaProblem", "surface_area_problem"]


class SurfaceAreaProblem(StrEnum):
    """Why the area of a mesh is not, or may not be, the surface area of the metal."""

    BODIES_OVERLAP = "bodies_overlap"
    """Separate bodies overlap: parts of their surfaces lie inside the metal."""
    RUNS_THROUGH_ITSELF = "runs_through_itself"
    """The surface runs through itself: parts of it lie inside the metal."""
    BODIES_TOUCH = "bodies_touch"
    """Separate bodies touch: the faces where they touch lie inside the metal. Voids that touch each
    other, or the outside of their body, count too: those faces bound no metal."""
    NOT_CHECKED = "not_checked"
    """Bodies may touch or overlap, but it could not be checked: the search reached its work limit,
    or the normals of the bodies are wrong and the bodies are not clearly apart."""


def surface_area_problem(
    mesh: SurfaceMesh, warnings: Iterable[ImportWarning]
) -> SurfaceAreaProblem | None:
    """Why ``mesh.area_m2`` is not the surface area of the metal; ``None`` when it can be given.

    Args:
        mesh: The imported model.
        warnings: All warnings of its import. Overlaps are not looked for here: the import has
            done it. An overlap is named before a surface that runs through itself.

    The area of an open surface is given unchecked. So is that of a single body whose triangles do
    not face the same way, though the import has not looked whether it runs through itself. Bodies
    that touch on curved faces are found only where their triangles lie in one plane
    (:func:`~mrfoundry.geometry.touching_faces.check_touching_faces`).

    The search takes seconds for a million triangles. Its answer is kept as long as the mesh.
    """
    codes = {warning.code for warning in warnings}
    if ImportWarningCode.OVERLAPPING_SHELLS in codes:
        return SurfaceAreaProblem.BODIES_OVERLAP
    if ImportWarningCode.SELF_CROSSING in codes:
        return SurfaceAreaProblem.RUNS_THROUGH_ITSELF
    if not mesh.is_watertight:
        return None
    if codes & {ImportWarningCode.INCONSISTENT_WINDING, ImportWarningCode.INVERTED}:
        # The search means nothing for wrong normals, and after the first of the two warnings the
        # import has not looked for overlaps either.
        may_meet = _MAY_MEET.get(mesh)
        if may_meet is None:
            may_meet = _MAY_MEET[mesh] = bodies_may_meet(mesh)
        return SurfaceAreaProblem.NOT_CHECKED if may_meet else None
    touching = _TOUCHING.get(mesh)
    if touching is None:
        touching = _TOUCHING[mesh] = check_touching_faces(mesh)
    return _OF_SEARCH[touching]


_OF_SEARCH = {
    TouchingFaces.FOUND: SurfaceAreaProblem.BODIES_TOUCH,
    TouchingFaces.NOT_FOUND: None,
    TouchingFaces.STOPPED: SurfaceAreaProblem.NOT_CHECKED,
}

# The answers for each mesh. A mesh is immutable and compared by identity, so none goes stale.
_MAY_MEET: WeakKeyDictionary[SurfaceMesh, bool] = WeakKeyDictionary()
_TOUCHING: WeakKeyDictionary[SurfaceMesh, TouchingFaces] = WeakKeyDictionary()
