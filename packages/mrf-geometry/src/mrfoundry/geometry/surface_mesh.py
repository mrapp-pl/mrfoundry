"""Triangulated surface of a casting model in meters.

A *surface mesh* is the triangulated boundary of a solid, as read from an STL file or
tessellated from a STEP solid. It is not a computational mesh: voxel grids and other
computational meshes are built from it elsewhere.

:class:`SurfaceMesh` is the only surface-mesh type of mrFOUNDRY (ADR 0008): T0 reference
solids, imported STL and STEP models and the meshes handed to ``mrfoundry.mesh`` all use it.

This module also holds the one check run on every imported surface mesh: plausibility of the
overall size (a common sign of a wrong length unit), watertightness, orientation (of the
whole surface and of each separate body), bodies that run through themselves and overlapping
bodies. The last two checks need a watertight, consistently oriented surface; when they are skipped
and the surface has several shells, the warning about the surface says that overlaps were not
checked.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from enum import StrEnum
from functools import cached_property
from typing import TYPE_CHECKING, Any, Final

import numpy as np
from numpy.typing import ArrayLike, NDArray

from mrfoundry.core.limit_text import outside_limit_texts
from mrfoundry.core.units import cm3_text, m_to_mm, mm_text
from mrfoundry.core.validity import ValidityRange
from mrfoundry.project import ProvenanceStep

if TYPE_CHECKING:
    import trimesh

    from mrfoundry.geometry.shells import ShellStructure

__all__ = [
    "PLAUSIBLE_DIAGONAL_RANGE_M",
    "VOLUME_UNRELIABLE_CODES",
    "ImportWarning",
    "ImportWarningCode",
    "SurfaceMesh",
    "check_surface_mesh",
    "contact_tolerance_m",
]

PLAUSIBLE_DIAGONAL_RANGE_M: Final = ValidityRange(min=1e-3, max=10.0, unit="m")
"""Bounding-box diagonals a casting model is expected to have, 1 mm to 10 m.

A software sanity limit, not a physical constant: a model outside this range was most
likely imported with the wrong length unit (for example millimeters read as meters).
"""


CONTACT_FRACTION: Final = 1e-6
"""Contact tolerance (:func:`contact_tolerance_m`) of a model near the origin, as a fraction of its
bounding-box diagonal: far below any wall a casting model has. A numerical tolerance, not a physical
constant."""

# Contact tolerance in float32 steps (2^-23) of the largest coordinate. An STL file rounds every
# coordinate by up to half a step, so a corner moves by up to 0.87 steps and two faces that touched
# come up to 1.7 steps apart. The value is about twice that: the bodies measured for issue #2825
# needed 2 steps, up to 100 m from the origin. A numerical tolerance, not a physical constant.
_CONTACT_FLOAT32_STEPS: Final = 4.0

# Largest contact tolerance, as a fraction of the bounding-box diagonal: a model with exact
# coordinates kilometers away keeps its walls and gaps. A model of 0.2 m reaches it about 400 m from
# the origin, where the coordinates of an STL file are only good to about 0.05 mm. A numerical
# tolerance, not a physical constant.
_MAX_CONTACT_FRACTION: Final = 1e-3


def contact_tolerance_m(points_m: NDArray[np.float64]) -> float:
    """Distance below which two surfaces of a model count as touching.

    :data:`CONTACT_FRACTION` of the bounding-box diagonal, or :data:`_CONTACT_FLOAT32_STEPS` steps
    of the single-precision numbers of an STL file at the largest coordinate, where that is more:
    for a model more than about two diagonals from the origin (issue #2825). It is about 5
    micrometers at 10 m, and never more than :data:`_MAX_CONTACT_FRACTION` of the diagonal.

    The precision of the source is not known here, so this holds for every model: also in one with
    exact coordinates, a gap below the tolerance is closed. A text file with fewer digits than a
    single-precision number has, such as seven significant digits, can round by more than this.

    Args:
        points_m: The vertices of the model, shape ``(..., 3)``.
    """
    points = points_m.reshape(-1, 3)
    low, high = points.min(axis=0), points.max(axis=0)
    step_m = float(np.finfo(np.float32).eps) * float(max(np.abs(low).max(), np.abs(high).max()))
    diagonal_m = float(np.linalg.norm(high - low))
    rounding_m = min(_CONTACT_FLOAT32_STEPS * step_m, _MAX_CONTACT_FRACTION * diagonal_m)
    return max(CONTACT_FRACTION * diagonal_m, rounding_m)


class ImportWarningCode(StrEnum):
    """Machine-readable kind of an :class:`ImportWarning`."""

    IMPLAUSIBLE_SIZE = "implausible_size"
    """The bounding-box diagonal is outside :data:`PLAUSIBLE_DIAGONAL_RANGE_M`."""
    NOT_WATERTIGHT = "not_watertight"
    """The surface has holes or non-manifold edges, so it does not enclose a volume."""
    INCONSISTENT_WINDING = "inconsistent_winding"
    """Neighboring triangles have opposite orientation, and the import could not repair it
    (:mod:`mrfoundry.geometry.triangle_orientation`)."""
    TRIANGLES_TURNED = "triangles_turned"
    """Triangles that faced the other way than their neighbors were turned at import
    (:mod:`mrfoundry.geometry.triangle_orientation`)."""
    INVERTED = "inverted"
    """The surface, or one of its separate bodies, is closed but its normals point inwards
    (negative volume), or it is flat and encloses no volume."""
    OVERLAPPING_SHELLS = "overlapping_shells"
    """Closed shells (separate bodies) intersect or lie inside one another."""
    SELF_CROSSING = "self_crossing"
    """The surface of a single body runs through itself."""
    UNIT_IGNORED = "unit_ignored"
    """The caller passed a length unit, but the file declares its own unit."""
    UNIT_UNKNOWN = "unit_unknown"
    """The file declares no length unit or an inconsistent one; an assumption was made."""
    HIDDEN_BODIES = "hidden_bodies"
    """The file has bodies that are hidden in CAD; they were read as part of the casting."""
    SEVERAL_REPRESENTATIONS = "several_representations"
    """A part of the file has two shapes in the same place; both were read."""


VOLUME_UNRELIABLE_CODES: Final = frozenset(
    {
        ImportWarningCode.INCONSISTENT_WINDING,
        ImportWarningCode.INVERTED,
        ImportWarningCode.OVERLAPPING_SHELLS,
        ImportWarningCode.SELF_CROSSING,
    }
)
"""Import warnings after which :attr:`SurfaceMesh.volume_m3`, the signed volume enclosed by
the surface, is not the volume of the casting (inverted bodies subtract, overlaps and the places
where a body runs through itself count twice). The CLI and the GUI withhold the volume after
them."""


@dataclass(frozen=True)
class ImportWarning:
    """A problem found while importing a casting model. The import still succeeded."""

    code: ImportWarningCode
    message: str

    def __str__(self) -> str:
        return self.message


@dataclass(frozen=True, eq=False)
class SurfaceMesh:
    """A triangulated surface in meters.

    Attributes:
        vertices_m: Vertex coordinates, shape ``(n, 3)``, read-only.
        faces: Vertex indices of the triangles, shape ``(m, 3)``, read-only. A triangle is
            oriented counterclockwise when seen from outside the solid.
        source_unit: Length unit the source file was drawn in (e.g. ``"mm"``), or ``None``
            for a surface built in code, such as a T0 reference solid.
        provenance: The import step that produced the surface (file, reader, unit, hash),
            or ``None`` for a surface built in code.

    Use :meth:`from_arrays` to build one; it validates the arrays and can merge duplicate
    vertices (STL files and per-face tessellations repeat the vertices of shared edges).
    """

    vertices_m: NDArray[np.float64]
    faces: NDArray[np.int64]
    source_unit: str | None = None
    provenance: ProvenanceStep | None = None

    def __post_init__(self) -> None:
        _validate_arrays(self.vertices_m, self.faces)
        # The dataclass is frozen; make the arrays read-only too. The constructor takes
        # ownership of the arrays it is given.
        self.vertices_m.setflags(write=False)
        self.faces.setflags(write=False)

    def __setstate__(self, state: dict[str, Any]) -> None:
        # Deep copies and ordinary pickles lose the flag. Without it, results that are kept with the
        # mesh are not used again (find_shells), as in the child processes of the app (#2894).
        self.__dict__.update(state)
        self.vertices_m.setflags(write=False)
        self.faces.setflags(write=False)

    @classmethod
    def from_arrays(
        cls,
        vertices_m: ArrayLike,
        faces: ArrayLike,
        *,
        merge_vertices: bool = True,
        source_unit: str | None = None,
    ) -> SurfaceMesh:
        """Build a surface mesh from coordinates in meters and triangle indices.

        The triangles are taken with the orientation they have. The file readers turn single
        triangles that face the other way than their neighbors; for arrays from another source
        call :func:`mrfoundry.geometry.triangle_orientation.orient_triangles` on the result.

        Args:
            vertices_m: Vertex coordinates in meters, shape ``(n, 3)``.
            faces: Triangle vertex indices, shape ``(m, 3)``.
            merge_vertices: Merge vertices whose coordinates are equal after rounding to the
                merge tolerance of trimesh (1e-8 m), so that triangles that share an edge
                also share its vertices. Needed for the watertightness check.
            source_unit: Length unit the source file was drawn in, if any.

        Raises:
            ValueError: The arrays have the wrong shape, contain non-finite coordinates or
                out-of-range indices, there are no triangles, or a triangle with
                three different corners lies too far from the origin (about 9e10 m) for its
                vertices to be merged.
        """
        vertices = np.array(vertices_m, dtype=np.float64, copy=True)
        triangles = np.array(faces, dtype=np.int64, copy=True)
        _validate_arrays(vertices, triangles)  # before trimesh sees the arrays
        if merge_vertices:
            import trimesh  # heavy: keep it off the import path of the CLI

            _require_mergeable(vertices[triangles])
            merged = trimesh.Trimesh(vertices=vertices, faces=triangles, process=False)
            # Only a triangle that has collapsed already can still be too far away.
            with np.errstate(invalid="ignore"):
                merged.merge_vertices()
            vertices = np.array(merged.vertices, dtype=np.float64, copy=True)
            triangles = np.array(merged.faces, dtype=np.int64, copy=True)
        return cls(vertices, triangles, source_unit=source_unit)

    def with_import(self, source_unit: str, provenance: ProvenanceStep) -> SurfaceMesh:
        """Return this surface with the source unit and provenance of its import.

        The coordinate arrays are shared, not copied (they are read-only), and so are the shells
        if the check of the import has found them.
        """
        # Imported here: the shells module builds on SurfaceMesh.
        from mrfoundry.geometry.shells import with_known_shells

        return with_known_shells(
            self, lambda: replace(self, source_unit=source_unit, provenance=provenance)
        )

    def to_trimesh(self) -> trimesh.Trimesh:
        """Return a trimesh copy of this surface (in meters)."""
        import trimesh

        return trimesh.Trimesh(
            vertices=np.array(self.vertices_m), faces=np.array(self.faces), process=False
        )

    @property
    def triangles_m(self) -> NDArray[np.float64]:
        """Corner coordinates of every triangle, shape ``(m, 3, 3)``."""
        triangles: NDArray[np.float64] = self.vertices_m[self.faces]
        return triangles

    @property
    def bounds_m(self) -> NDArray[np.float64]:
        """Axis-aligned bounding box, shape ``(2, 3)``: minimum corner, maximum corner."""
        bounds: NDArray[np.float64] = np.stack(
            [self.vertices_m.min(axis=0), self.vertices_m.max(axis=0)]
        )
        return bounds

    @property
    def extent_m(self) -> NDArray[np.float64]:
        """Bounding-box edge lengths along x, y and z, shape ``(3,)``."""
        bounds = self.bounds_m
        extent: NDArray[np.float64] = bounds[1] - bounds[0]
        return extent

    @property
    def diagonal_m(self) -> float:
        """Length of the bounding-box diagonal."""
        return float(np.linalg.norm(self.extent_m))

    @property
    def contact_tolerance_m(self) -> float:
        """Distance below which two surfaces count as touching (:func:`contact_tolerance_m`)."""
        return contact_tolerance_m(self.vertices_m)

    @cached_property
    def is_watertight(self) -> bool:
        """Whether every edge is shared by exactly two triangles.

        Computed once (the surface is immutable); :meth:`precompute_properties` fills it
        ahead of time, for example on a worker thread.
        """
        return bool(self.to_trimesh().is_watertight)

    @cached_property
    def area_m2(self) -> float:
        """Total surface area (computed once, like :attr:`is_watertight`)."""
        return float(self.to_trimesh().area)

    @cached_property
    def volume_m3(self) -> float:
        """Enclosed volume, signed: negative for an inverted closed surface.

        Only meaningful when :attr:`is_watertight` is true. Computed once, like
        :attr:`is_watertight`.
        """
        return _signed_volume_m3(self.to_trimesh())

    def precompute_properties(self) -> None:
        """Compute and keep :attr:`is_watertight`, :attr:`area_m2` and :attr:`volume_m3`.

        The values are the ones the properties return anyway; this only moves their cost
        (seconds for a few hundred thousand triangles) to the caller's thread, so that a GUI
        thread that later reads them only reads numbers. The volume is computed only for a
        watertight surface (it is meaningless otherwise and stays lazy). One trimesh copy
        serves all three values.
        """
        tri = self.to_trimesh()
        cache = self.__dict__
        cache["is_watertight"] = watertight = bool(tri.is_watertight)
        cache["area_m2"] = float(tri.area)
        if watertight:
            cache["volume_m3"] = _signed_volume_m3(tri)


def _signed_volume_m3(tri: trimesh.Trimesh) -> float:
    """Signed volume of a trimesh surface, without NumPy warnings when it is exactly zero.

    trimesh computes the center of mass together with the volume and divides by the volume.
    For a volume of zero, for example two equal bodies of opposite orientation, that prints a
    ``RuntimeWarning`` about a center nobody asked for. The volume itself is not affected.
    """
    with np.errstate(divide="ignore", invalid="ignore"):
        return float(tri.volume)


def check_surface_mesh(
    mesh: SurfaceMesh, *, source_unit: str, deflection_m: float | None = None
) -> list[ImportWarning]:
    """Run the plausibility and integrity checks on an imported surface mesh.

    Bodies that overlap or run through themselves are looked for only in a watertight,
    consistently oriented surface: on any other the test is not reliable
    (:func:`~mrfoundry.geometry.shells.overlapping_shells`).
    The message of the ``NOT_WATERTIGHT`` or ``INCONSISTENT_WINDING`` warning then says that
    overlaps were not checked, if the surface has more than one shell.

    Args:
        mesh: The imported surface, in meters.
        source_unit: The length unit the file was read in, used in the messages.
        deflection_m: Distance between the triangles and the surface they stand for that the mesher
            aimed at. By default the one in the import step of the mesh; a mesh without one (STL)
            has none.

    Returns:
        One warning per problem found, empty when the mesh looks fine.
    """
    found: list[ImportWarning] = []
    diagonal_m = mesh.diagonal_m
    if not PLAUSIBLE_DIAGONAL_RANGE_M.contains(diagonal_m):
        limits = PLAUSIBLE_DIAGONAL_RANGE_M
        diagonal_text, _ = (
            outside_limit_texts(m_to_mm(diagonal_m), m_to_mm(limits.max), side="above")
            if diagonal_m > limits.max
            else outside_limit_texts(m_to_mm(diagonal_m), m_to_mm(limits.min), side="below")
        )
        if "e" in diagonal_text:  # far from the range, so it cannot read as its limit
            diagonal_text = mm_text(diagonal_m)
        found.append(
            ImportWarning(
                ImportWarningCode.IMPLAUSIBLE_SIZE,
                f"the model's bounding-box diagonal is {diagonal_text} mm when read in "
                f"'{source_unit}', outside the plausible range "
                f"{m_to_mm(limits.min):g} mm to {m_to_mm(limits.max):g} mm; "
                "check the length unit of the file",
            )
        )
    tri = mesh.to_trimesh()
    if not tri.is_watertight:
        open_edges = _count_open_edges(mesh.faces)
        found.append(
            ImportWarning(
                ImportWarningCode.NOT_WATERTIGHT,
                f"the surface is not watertight ({open_edges} edges are not shared by "
                "exactly two triangles), so it does not enclose a volume; repair the model "
                f"in CAD before analysis{_overlap_not_checked_note(mesh)}",
            )
        )
    elif not tri.is_winding_consistent:
        found.append(
            ImportWarning(
                ImportWarningCode.INCONSISTENT_WINDING,
                "neighboring triangles have opposite orientation and were not turned; the "
                "volume is unreliable, and where bodies overlap, the voxel grid is empty, "
                "whatever its spacing; repair the orientation in CAD"
                f"{_overlap_not_checked_note(mesh)}",
            )
        )
    else:
        # Imported here: the shells module builds on SurfaceMesh.
        from mrfoundry.geometry.shells import find_shells, overlapping_shells

        structure = find_shells(mesh)
        overlapping = overlapping_shells(mesh, structure)
        # The flat shells change only the texts, so they are looked for only where there is one.
        flat = (
            _flat_shells(mesh, structure)
            if overlapping
            or mesh.volume_m3 <= 0.0
            or any(shell.volume_m3 <= 0.0 for shell in structure.shells)
            else frozenset[int]()
        )
        inverted = _inverted_warning(mesh, structure, flat)
        if inverted is not None:
            found.append(inverted)
        if deflection_m is None:
            deflection_m = recorded_deflection_m(mesh)
        crossing = _self_crossing_warning(mesh, structure, overlapping, deflection_m)
        if crossing is not None:
            found.append(crossing)
        if overlapping:
            found.append(_overlap_warning(mesh, structure, overlapping, flat))
    return found


def _inverted_warning(
    mesh: SurfaceMesh, structure: ShellStructure, flat: frozenset[int]
) -> ImportWarning | None:
    """Warning that the bodies of a closed surface, all or some of them, are inverted.

    The advice for the whole surface would turn the correct bodies inside out when only some
    are inverted, even if those are larger and the signed volume of the surface is negative
    (issue #2252). When no body is inverted but the surface encloses no volume, its voids are
    larger than its bodies. One of them can be a body that faces inwards and lies partly in
    another one: turning the whole surface would make a void of the correct body (issue #3030).

    A shell that faces inwards and lies inside no body is an inverted body, not a void
    (:mod:`mrfoundry.geometry.shells`), so the signed volume of the surface subtracts it.
    A ``flat`` shell has no inside to turn outwards, so it is to be deleted (issue #3081). Its
    volume is rounding: a flat shell alone gives a warning only when that is not above zero.
    """
    from mrfoundry.geometry.shells import ShellRole

    inverted = [
        index
        for index, shell in enumerate(structure.shells)
        if shell.role is ShellRole.BODY and shell.volume_m3 <= 0.0
    ]
    bodies = sum(shell.role is ShellRole.BODY for shell in structure.shells)
    only_flat = len(flat) == len(structure.shells) and mesh.volume_m3 <= 0.0
    if flat and (inverted or only_flat):
        turned = sum(index not in flat for index in inverted)
        return _flat_warning(len(flat), len(structure.shells), turned)
    if not inverted and mesh.volume_m3 <= 0.0:
        return ImportWarning(
            ImportWarningCode.INVERTED,
            "the voids of the surface enclose at least as much volume as its bodies (the volume is "
            "not positive), for example because voids overlap, or because a body whose normals "
            "point inwards counts as a void: if one is meant as a body, reverse the normals of "
            "that body in CAD, not those of the whole surface",
        )
    if len(inverted) == bodies:
        return ImportWarning(
            ImportWarningCode.INVERTED,
            "the surface is closed but its normals point inwards (volume is not positive)",
        )
    if not inverted:
        return None
    verb = "has" if len(inverted) == 1 else "have"
    return ImportWarning(
        ImportWarningCode.INVERTED,
        f"{len(inverted)} of the {bodies} bodies (closed shells) of the surface {verb} normals "
        "pointing inwards (volume is not positive); the volume enclosed by the surface "
        f"({cm3_text(mesh.volume_m3)} cm3) subtracts them instead of adding them, the bodies "
        f"enclose {cm3_text(structure.material_volume_m3)} cm3; fix the orientation in CAD",
    )


def _flat_shells(mesh: SurfaceMesh, structure: ShellStructure) -> frozenset[int]:
    """Indices of the closed shells that lie in one plane, such as two equal triangles back to
    back."""
    tolerance_m = mesh.contact_tolerance_m
    return frozenset(
        index
        for index, shell in enumerate(structure.shells)
        if _is_flat(mesh.vertices_m[mesh.faces[shell.face_indices]], tolerance_m)
    )


def _is_flat(corners_m: NDArray[np.float64], tolerance_m: float) -> bool:
    """Whether all corners of these triangles lie in the plane of the largest one."""
    normals = np.cross(corners_m[:, 1] - corners_m[:, 0], corners_m[:, 2] - corners_m[:, 0])
    lengths = np.linalg.norm(normals, axis=1)
    largest = int(np.argmax(lengths))
    if lengths[largest] == 0.0:  # no triangle has an area
        return True
    heights_m = (corners_m - corners_m[largest, 0]) @ (normals[largest] / lengths[largest])
    return bool(np.ptp(heights_m) <= tolerance_m)


def _flat_warning(flat: int, shells: int, inverted: int) -> ImportWarning:
    """Warning that ``flat`` of the ``shells`` enclose no volume, and ``inverted`` others face
    inwards."""
    example = "for example two equal triangles back to back"
    if shells == flat:
        text = (
            f"the surface is closed but flat ({example}), so it encloses no volume; export the "
            "casting from CAD as a solid"
        )
    elif flat == 1:
        text = (
            f"1 of the {shells} closed shells of the surface is flat and encloses no volume "
            f"({example}); delete it in CAD"
        )
    else:
        text = (
            f"{flat} of the {shells} closed shells of the surface are flat and enclose no volume "
            f"({example}); delete them in CAD"
        )
    if inverted:
        have = "1 other body has" if inverted == 1 else f"{inverted} other bodies have"
        text += (
            f"; {have} normals pointing inwards (volume is not positive); fix the orientation in "
            "CAD"
        )
    return ImportWarning(ImportWarningCode.INVERTED, text)


def _overlap_not_checked_note(mesh: SurfaceMesh) -> str:
    """End of a warning message for a surface whose shells were not checked for overlaps.

    Empty for a single shell. Only the shells are counted: their roles and the tests between
    them mean nothing here, and take long for a broken file with a shell per triangle.
    """
    # Imported here: the shells module builds on SurfaceMesh.
    from mrfoundry.geometry.shells import count_shells

    count = count_shells(mesh)
    if count < 2:
        return ""
    return (
        f"; overlapping bodies were not checked: the surface has {count} separate shells, and "
        "the check needs closed, consistently oriented ones"
    )


def recorded_deflection_m(mesh: SurfaceMesh) -> float:
    """The deflection a STEP file was tessellated with, from the import step; 0 without one."""
    if mesh.provenance is None:
        return 0.0
    value = mesh.provenance.parameters.get("reader_linear_deflection_m")
    return value if isinstance(value, float) else 0.0


CONTACT_GAP_DEFLECTIONS: Final = 1.0
"""Width of the gaps between two bodies that count as contact, in recorded deflections
(:func:`contact_gap_m`). The facets of both bodies have their corners on the same face, so as a rule
both lie on its inner side and are at most one deflection apart. Measured on 162 STEP models of
necks, balls and bosses that touch (issue #2673): surface in wider slits was at most 0.22 % of the
cooling area. Twice the deflection took more real gaps for contacts. A numerical parameter, not a
physical constant."""


def contact_gap_m(mesh: SurfaceMesh) -> float:
    """Width below which a gap between two bodies of an imported model counts as contact.

    Two bodies that touch along a curved face get facets that do not match, and each of them is up
    to the deflection of the tessellation away from the face. A gap no wider than that error says
    nothing about the model. The width is known only where the import recorded the deflection
    (STEP); otherwise, for an STL file, it is 0 and no gap counts as contact.
    """
    return CONTACT_GAP_DEFLECTIONS * recorded_deflection_m(mesh)


def _self_crossing_warning(
    mesh: SurfaceMesh, structure: ShellStructure, overlapping: tuple[int, ...], deflection_m: float
) -> ImportWarning | None:
    """Warning that a closed shell runs through itself, for a watertight, consistently oriented
    mesh.

    ``overlapping`` are the shells the overlap warning names. One of them that crosses itself only
    because the edges it shares with another body were paired the wrong way round is left to that
    warning: in CAD the bodies overlap.
    """
    # Imported here: these modules build on SurfaceMesh.
    from mrfoundry.geometry.self_crossing import find_self_crossings
    from mrfoundry.geometry.shells import ShellRole, self_crossing_shells

    crossings = find_self_crossings(mesh, structure, deflection_m=deflection_m)
    if crossings and overlapping:
        paired_wrongly = self_crossing_shells(mesh, structure)
        crossings = tuple(
            crossing
            for crossing in crossings
            if not (crossing.shell in overlapping and paired_wrongly[crossing.shell])
        )
    if not crossings:
        return None
    count = len(structure.shells)
    subject = (
        "the surface runs through itself"
        if count == 1
        else f"{len(crossings)} of the {count} closed shells of the surface run through themselves"
    )
    bodies, voids = (
        [c for c in crossings if (structure.shells[c.shell].role is ShellRole.VOID) is void]
        for void in (False, True)
    )
    # In a void the signs are the other way round. The analysis leaves out what a body encloses
    # inside out, and fills it in a void.
    parts = (
        ("counts about {} cm3 more than once", sum(c.repeated_volume_m3 for c in bodies)),
        (
            "subtracts about {} cm3 of a void more than once",
            sum(c.repeated_volume_m3 for c in voids),
        ),
        (
            "subtracts about {} cm3 where it is turned inside out, which the analysis leaves out",
            sum(c.inside_out_volume_m3 for c in bodies),
        ),
        (
            "adds about {} cm3 where a void is turned inside out, which the analysis fills with "
            "metal",
            sum(c.inside_out_volume_m3 for c in voids),
        ),
    )
    counted = [text.format(cm3_text(volume_m3, 3)) for text, volume_m3 in parts if volume_m3 > 0.0]
    # What is enclosed twice is metal once in the analysis, and the faces in it do not cool.
    inside_out = any(crossing.inside_out_volume_m3 > 0.0 for crossing in crossings)
    wrong_modulus = ", so the modulus is wrong there" if inside_out else ""
    return ImportWarning(
        ImportWarningCode.SELF_CROSSING,
        f"{subject}; the volume enclosed by the surface "
        f"({cm3_text(mesh.volume_m3)} cm3) "
        f"{' and '.join(counted)}{wrong_modulus}; join the parts that run through each other into "
        "one solid in CAD, or repair the part that is turned inside out",
    )


def _overlap_warning(
    mesh: SurfaceMesh,
    structure: ShellStructure,
    overlapping: tuple[int, ...],
    flat: frozenset[int],
) -> ImportWarning:
    """Warning that closed shells overlap, for a watertight, consistently oriented mesh.

    A void whose normals point the wrong way has the same triangles as a body inside another one
    (issue #2522), so the text names both. The usual case, a riser drawn as a second body, comes
    first, and the same sentence excepts the void, because merging deletes it.
    The other way round, a body whose normals point the wrong way counts as a void when at least
    half of its test points lie in another body, and is cut out of the metal (issue #3030). A sound
    void that a body crosses is named in the same way: the shells do not tell them apart.
    A ``flat`` shell is neither a body nor a void, whatever its normals (issue #3081). When only one
    other shell is left, nothing else overlaps.
    """
    # Imported here: the shells module builds on SurfaceMesh.
    from mrfoundry.geometry.shells import ShellRole

    text = (
        f"{len(overlapping)} of the {len(structure.shells)} closed shells of the surface "
        "(separate bodies) intersect or lie inside one another"
    )
    shells = [structure.shells[k] for k in overlapping if k not in flat]
    without_volume = len(overlapping) - len(shells)
    if without_volume:
        one = without_volume == 1
        text += (
            f"; {without_volume} of them {'is' if one else 'are'} flat without any volume: "
            f"delete {'it' if one else 'them'} in CAD"
        )
        if len(shells) <= 1:
            text += " and import the model again"
            return ImportWarning(ImportWarningCode.OVERLAPPING_SHELLS, text)
    # With the outer body turned inside out, the normals of a sound void look wrong as well.
    inverted = any(s.role is ShellRole.BODY and s.volume_m3 < 0.0 for s in shells)
    first = "first correct the bodies whose normals point inwards; then, " if inverted else ""
    voids = sum(s.role is ShellRole.VOID for s in shells)
    if voids:
        what = (
            "1 of them counts as a void because of the direction of its normals"
            if voids == 1
            else f"{voids} of them count as voids because of the direction of their normals"
        )
        text += (
            f"; {what}, and the analysis cuts {'it' if voids == 1 else 'them'} out of the metal "
            "where no other body fills it: if one is meant as a body, reverse its normals"
        )
    return ImportWarning(
        ImportWarningCode.OVERLAPPING_SHELLS,
        f"{text}; the analysis uses "
        "the union of the bodies, and the volume enclosed by the surface "
        f"({cm3_text(mesh.volume_m3)} cm3) is not that of the "
        f"{'metal' if voids else 'union'}; {first}merge the bodies that form one "
        "casting in CAD and import the model again, but do not merge a void or the space of a "
        "core, which would delete it: the normals of a void must point into it, else it is filled "
        "with metal, so reverse them if they do not",
    )


def _validate_arrays(vertices: NDArray[np.float64], faces: NDArray[np.int64]) -> None:
    if vertices.ndim != 2 or vertices.shape[1] != 3 or vertices.dtype != np.float64:
        raise ValueError(f"vertices_m must be a float64 (n, 3) array, got {vertices.shape}")
    if faces.ndim != 2 or faces.shape[1] != 3 or faces.dtype != np.int64:
        raise ValueError(f"faces must be an int64 (m, 3) array, got {faces.shape}")
    if len(faces) == 0:
        raise ValueError("a surface mesh needs at least one triangle")
    if not np.all(np.isfinite(vertices)):
        raise ValueError("vertex coordinates must be finite")
    if faces.min() < 0 or faces.max() >= len(vertices):
        raise ValueError("face indices must refer to existing vertices")


def _require_mergeable(corners_m: NDArray[np.float64]) -> None:
    """Reject triangles so far from the origin that trimesh would merge different corners.

    trimesh divides every coordinate by its merge tolerance and casts the result to a 64-bit
    integer. All values past the int64 range become the same integer, so separate bodies
    would be merged into one (issue #2253). A triangle with two equal corners has collapsed
    anyway and the readers remove it, so it may lie anywhere.
    """
    import trimesh

    first, second, third = corners_m[:, 0], corners_m[:, 1], corners_m[:, 2]
    collapsed = (
        (first == second).all(axis=1) | (second == third).all(axis=1) | (third == first).all(axis=1)
    )
    scale = 10.0 ** trimesh.util.decimal_to_digits(trimesh.tol.merge)
    limit_m = float(np.iinfo(np.int64).max) / scale
    farthest_m = float(np.abs(corners_m[~collapsed]).max(initial=0.0))
    if farthest_m >= limit_m:
        raise ValueError(
            f"a vertex has a coordinate of {farthest_m:.3g} m, beyond the {limit_m:.3g} m up to "
            "which vertices can be merged; check the coordinates and the length unit of the model"
        )


def _count_open_edges(faces: NDArray[np.int64]) -> int:
    """Number of distinct edges not used by exactly two triangles."""
    edges = np.sort(faces[:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2), axis=1)
    _, counts = np.unique(edges, axis=0, return_counts=True)
    return int(np.count_nonzero(counts != 2))
