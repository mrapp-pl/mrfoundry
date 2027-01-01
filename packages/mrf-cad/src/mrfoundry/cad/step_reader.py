"""STEP reader for the surface mesh reader registry of ``mrfoundry.geometry``.

The packages below ``mrfoundry.cad`` must not import OCP, so they cannot read STEP files
themselves. The composition root (the desktop app and the ``mrf`` CLI) registers this
reader and passes the registry down (ADR 0008)::

    registry = ReaderRegistry([StlReader(), StepReader()])
    import_casting_model(path, registry=registry)

The reader is not published as a package entry point: the import of ``mrfoundry.cad`` by
the composition root is a static import that import-linter checks.
"""

from __future__ import annotations

import math
from dataclasses import replace
from pathlib import Path
from typing import Final

import numpy as np
from OCP.Bnd import Bnd_Box
from OCP.BRep import BRep_Builder
from OCP.BRepBndLib import BRepBndLib
from OCP.Precision import Precision
from OCP.TopAbs import TopAbs_FACE, TopAbs_SOLID
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS_Compound, TopoDS_Shape

from mrfoundry.cad.step_io import StepError, _read_step_with_findings
from mrfoundry.cad.step_open_joints import widest_open_joint
from mrfoundry.cad.step_units import StepLengthUnit
from mrfoundry.cad.tessellation import (
    TessellationError,
    UntriangulatedFaceError,
    tessellate,
)
from mrfoundry.core.units import (
    LENGTH_ZERO_BELOW_M,
    display_zero,
    format_significant,
    length_unit_scale_to_m,
    m_to_mm,
)
from mrfoundry.geometry.mesh_cleanup import drop_collapsed_triangles, separate_touching_bodies
from mrfoundry.geometry.model_readers import (
    ModelImportError,
    ReaderRegistry,
    SurfaceMeshReadResult,
)
from mrfoundry.geometry.surface_mesh import (
    PLAUSIBLE_DIAGONAL_RANGE_M,
    ImportWarning,
    ImportWarningCode,
    SurfaceMesh,
    check_surface_mesh,
)
from mrfoundry.geometry.triangle_orientation import orient_triangles

__all__ = [
    "DEFAULT_ANGULAR_DEFLECTION_RAD",
    "DEFAULT_RELATIVE_LINEAR_DEFLECTION",
    "StepReader",
    "register_step_reader",
]

DEFAULT_RELATIVE_LINEAR_DEFLECTION: Final = 1e-3
"""Default tessellation tolerance as a fraction of the bounding-box diagonal.

A numerical tolerance, not a physical constant: 0.1 % of the model size keeps curved
faces smooth without producing millions of triangles.
"""

DEFAULT_ANGULAR_DEFLECTION_RAD: Final = 0.5
"""Default largest angle between neighboring triangle normals (the OCCT default)."""

# Relative tolerance for comparing a requested unit with the unit declared in the file.
_UNIT_MATCH_RTOL: Final = 1e-9

_MIN_LINEAR_DEFLECTION_M: Final = Precision.Confusion_s()
"""Smallest linear deflection the OCCT mesher accepts, read from OCCT (``Precision::Confusion``).

The shapes are in meters, so this is a length in meters. ``BRepMesh_IncrementalMesh`` raises
``Standard_NumericError`` for a smaller deflection, which the relative deflection gives for a
model whose bounding-box diagonal is below about 0.1 mm (#242, finding 4).
"""


class StepReader:
    """Reads STEP (AP203/AP214/AP242) files and tessellates them into surface meshes.

    The length unit comes from the file. OCCT converts it to meters when the file is read;
    the declared unit is reported as ``source_unit`` for provenance. A file that declares no
    length unit is read in the unit the caller requests, or in millimeters when none is
    requested, with a ``unit_unknown`` warning.

    Bodies that are hidden in CAD are read as part of the casting, with a ``hidden_bodies``
    warning that gives their number. A part that is stored in two representations is read once
    when the file says that they are the same shape; when it does not and they are in the same
    place, both are read, with a ``several_representations`` warning.

    The warnings quote no text of the file and not its name, because the assistant shows them as
    words of the program (#2994): they say "the model file", and the name of a length unit only
    when it is short and plain (:attr:`~mrfoundry.cad.step_units.StepLengthUnit.message_name`).

    The tessellation tolerance is relative to the model size. For a model so small that it
    would fall below the smallest tolerance OCCT accepts (a bounding-box diagonal below about
    0.1 mm, typically a part drawn in meters in a file that declares millimeters), OCCT's
    smallest tolerance is used instead; such a model is far outside the plausible size range
    and gets the ``implausible_size`` warning.

    The faces are tessellated and their equal vertices merged across the whole shape. Triangles
    that collapse to a line (at the pole of a sphere, for example) are then removed, and
    solids that touch along shared edges get their own vertices again, so that each solid is
    checked for watertightness on its own (see :mod:`mrfoundry.geometry.mesh_cleanup`). Before
    that, triangles of a closed surface that face the other way than their neighbors are turned,
    with a warning (see :mod:`mrfoundry.geometry.triangle_orientation`).

    Those steps see only triangles, so they cannot tell solids apart that lie in the same place
    along all edges around a face: a solid that is stored twice, or two cylinders of different
    height on the same base circle (issue #2258). The file does say which face belongs to which
    solid. When the surface is not watertight after these steps, they are therefore repeated with
    equal vertices merged within each solid only, so that no solid can make another one look open.
    A solid that is open itself stays open.

    When the surface is still not watertight and the faces of a solid miss each other by more than
    the linear deflection, the ``not_watertight`` warning gives the width and the place of the
    widest gap (:mod:`mrfoundry.cad.step_open_joints`).
    """

    name = "step"
    suffixes = frozenset({".step", ".stp"})
    declares_units = True

    def __init__(
        self,
        relative_linear_deflection: float = DEFAULT_RELATIVE_LINEAR_DEFLECTION,
        angular_deflection_rad: float = DEFAULT_ANGULAR_DEFLECTION_RAD,
    ) -> None:
        for label, value in (
            ("relative_linear_deflection", relative_linear_deflection),
            ("angular_deflection_rad", angular_deflection_rad),
        ):
            # ``bool`` is an ``int`` subclass, so ``True`` would pass as ``1``.
            if isinstance(value, bool):
                raise ValueError(f"{label} must be a number, not a bool, got {value!r}")
            try:
                finite = math.isfinite(value)
            except OverflowError:
                # An ``int`` beyond the ``float`` range cannot be converted to test it.
                finite = False
            if not (finite and value > 0.0):
                raise ValueError(f"{label} must be positive and finite, got {value!r}")
        self.relative_linear_deflection = relative_linear_deflection
        self.angular_deflection_rad = angular_deflection_rad

    def read(self, path: Path, source_unit: str | None) -> SurfaceMeshReadResult:
        """Read a STEP file and return its tessellated surface in meters.

        Args:
            path: The STEP file.
            source_unit: The unit to read the file in when it declares no length unit
                (millimeters when ``None``). When the file declares a unit, the declared
                unit is used and a warning is added if ``source_unit`` differs from it.

        Raises:
            ModelImportError: The file cannot be read or tessellated, or it declares no
                length unit and ``source_unit`` is not a known length unit, or every
                triangle of its tessellation collapses to a line or a point. A file that is
                missing, is a directory or is not a regular file, or that the user may not
                read, is reported this way too; the :class:`OSError` or :class:`StepError`
                is its ``__cause__``.
        """
        try:
            shape, unit, findings = _read_step_with_findings(path, source_unit)
        except (StepError, OSError, ValueError) as exc:
            # ``OSError`` covers a missing file, a directory, a file the user may not read
            # (``PermissionError``, #1556) and any other operating system error of the read,
            # for example from starting the reader process: the file cannot be read.
            raise ModelImportError(str(exc)) from exc

        found: list[ImportWarning] = []
        if not unit.declared:
            assumed = (
                "millimeters were assumed"
                if source_unit is None
                else f"the requested unit '{unit.message_name}' was used"
            )
            found.append(
                ImportWarning(
                    ImportWarningCode.UNIT_UNKNOWN,
                    f"the model file declares no length unit; {assumed}",
                )
            )
        else:
            if unit.partly_declared:
                assumed = (
                    "the parts without one were not converted (their numbers were read as "
                    "meters, so they may be 1000 times too large)"
                    if unit.partly_in_meters
                    else "any numbers of the model without one, such as the positions of parts, "
                    "were read in the unit of other parts"
                )
                found.append(
                    ImportWarning(
                        ImportWarningCode.UNIT_UNKNOWN,
                        f"the model file declares a length unit for some parts only; {assumed}, "
                        f"'{unit.message_name}' is reported",
                    )
                )
            if not unit.consistent:
                found.append(
                    ImportWarning(
                        ImportWarningCode.UNIT_UNKNOWN,
                        "the model file declares different length units in different parts; "
                        "each part was converted with its own unit, "
                        f"'{unit.message_name}' is reported",
                    )
                )
        if (
            unit.declared
            and source_unit is not None
            and not _same_unit(source_unit, unit.scale_to_m)
        ):
            found.append(
                ImportWarning(
                    ImportWarningCode.UNIT_IGNORED,
                    f"the model file declares its length unit as '{unit.message_name}'; "
                    f"the requested unit '{source_unit}' was ignored",
                )
            )

        if pairs := findings.overlapping_representations:
            found.append(
                ImportWarning(
                    ImportWarningCode.SEVERAL_REPRESENTATIONS,
                    "the model file has a part with two shape representations in the same place "
                    f"({len(pairs)} found, first: {pairs[0]}); both were read, so if they show the "
                    "same part, the model has it twice: export the part again with only one of "
                    "them before you repair anything in the model",
                )
            )

        if findings.hidden_bodies:
            found.append(
                ImportWarning(
                    ImportWarningCode.HIDDEN_BODIES,
                    f"the model file has bodies that are hidden in CAD ({findings.hidden_bodies} "
                    "found); they were read as part of the casting, so its volume and modulus "
                    "include them; if they do not belong to it, delete them in CAD and export the "
                    "model again",
                )
            )

        diagonal_m = _bounding_box_diagonal_m(shape, path)
        # Checked before tessellating: OCCT rejects a deflection below its tolerance.
        linear_deflection_m = max(
            self.relative_linear_deflection * diagonal_m, _MIN_LINEAR_DEFLECTION_M
        )
        try:
            triangles = tessellate(shape, linear_deflection_m, self.angular_deflection_rad)
            mesh = SurfaceMesh.from_arrays(
                triangles.vertices_m, triangles.faces, source_unit=unit.name
            )
            facets = len(mesh.faces)
            mesh, collapsed = drop_collapsed_triangles(mesh)
            # Compared with the count before the cleanup: the cleaned mesh holds only the
            # triangles that were kept.
            if collapsed == facets:
                # The same message as for STL (issue #1657): nothing is left to check.
                raise ModelImportError(
                    f"{path} contains no triangles with an area: all {collapsed} facets "
                    "collapse to a line or a point (two or three equal corners); export the "
                    "model again"
                )
            oriented = orient_triangles(mesh)
            mesh, separated = separate_touching_bodies(oriented.mesh)
            if not mesh.is_watertight:
                parts = _solids_and_loose_faces(shape)
                if len(parts) > 1:
                    mesh, collapsed = self._mesh_part_by_part(parts, linear_deflection_m, unit.name)
                    oriented = orient_triangles(mesh)
                    # Edges where two parts touch are not shared here, so only those where
                    # bodies within one part touch are separated and counted.
                    mesh, separated = separate_touching_bodies(oriented.mesh)
        except ModelImportError:
            raise  # already names the file and the cause
        except UntriangulatedFaceError as exc:
            raise ModelImportError(
                f"cannot tessellate {path}: {exc}{_place_of_face(exc, unit)}; export the model "
                "as STL instead, or repair that face in CAD and export it again"
                f"{_size_hint(diagonal_m, unit.message_name)}"
            ) from exc
        except (TessellationError, ValueError) as exc:
            raise ModelImportError(
                f"cannot tessellate {path}: {exc}{_size_hint(diagonal_m, unit.message_name)}"
            ) from exc
        found.extend(oriented.warnings())
        checked = check_surface_mesh(
            mesh, source_unit=unit.message_name, deflection_m=linear_deflection_m
        )
        joint = (
            None
            if mesh.is_watertight
            else widest_open_joint(shape, linear_deflection_m, self.angular_deflection_rad)
        )
        if joint is not None:
            text = joint.message(unit.message_name, unit.scale_to_m)
            checked = [
                replace(warning, message=f"{warning.message}; {text}")
                if warning.code is ImportWarningCode.NOT_WATERTIGHT
                else warning
                for warning in checked
            ]
        found.extend(checked)
        return SurfaceMeshReadResult(
            mesh=mesh,
            source_unit=unit.name,
            scale_to_m=unit.scale_to_m,
            reader=self.name,
            warnings=tuple(found),
            parameters={
                "linear_deflection_m": linear_deflection_m,
                "angular_deflection_rad": self.angular_deflection_rad,
                "relative_linear_deflection": self.relative_linear_deflection,
                "collapsed_triangles_removed": collapsed,
                "triangles_turned": oriented.triangles_turned,
                "touching_body_edges_separated": separated,
                **({} if joint is None else joint.parameters()),
            },
        )

    def _mesh_part_by_part(
        self, parts: list[TopoDS_Shape], linear_deflection_m: float, unit_name: str
    ) -> tuple[SurfaceMesh, int]:
        """The surface of ``parts`` with equal vertices merged within each part only.

        The parts were tessellated together before, with the same deflections, and OCCT keeps
        that triangulation: the triangles are the same, only their vertices are not shared
        between parts.

        Returns:
            The surface and the number of collapsed triangles removed.
        """
        vertex_blocks = []
        face_blocks = []
        offset = 0
        collapsed = 0
        for part in parts:
            triangles = tessellate(part, linear_deflection_m, self.angular_deflection_rad)
            mesh = SurfaceMesh.from_arrays(triangles.vertices_m, triangles.faces)
            facets = len(mesh.faces)
            mesh, dropped = drop_collapsed_triangles(mesh)
            collapsed += dropped
            if dropped == facets:
                continue  # nothing of this part has an area
            vertex_blocks.append(mesh.vertices_m)
            face_blocks.append(mesh.faces + offset)
            offset += len(mesh.vertices_m)
        joined = SurfaceMesh.from_arrays(
            np.concatenate(vertex_blocks),
            np.concatenate(face_blocks),
            merge_vertices=False,
            source_unit=unit_name,
        )
        return joined, collapsed


def register_step_reader(registry: ReaderRegistry, reader: StepReader | None = None) -> None:
    """Add a STEP reader (the default one when ``reader`` is ``None``) to ``registry``.

    Raises:
        ValueError: ``registry`` already has a reader for ``.step`` or ``.stp``.
    """
    registry.register(reader if reader is not None else StepReader())


def _solids_and_loose_faces(shape: TopoDS_Shape) -> list[TopoDS_Shape]:
    """The solids of ``shape``, then one compound of the faces outside every solid, if any.

    The loose faces stay together, also when the file groups them into closed shells: a shell can
    be the wall of a cavity as well as a body, so two shells that share edges stay as they were.
    """
    parts: list[TopoDS_Shape] = []
    solids = TopExp_Explorer(shape, TopAbs_SOLID)
    while solids.More():
        # A solid without faces has nothing to tessellate.
        if TopExp_Explorer(solids.Current(), TopAbs_FACE).More():
            parts.append(solids.Current())
        solids.Next()
    faces = TopExp_Explorer(shape, TopAbs_FACE, TopAbs_SOLID)
    if faces.More():
        loose = TopoDS_Compound()
        builder = BRep_Builder()
        builder.MakeCompound(loose)
        while faces.More():
            builder.Add(loose, faces.Current())
            faces.Next()
        parts.append(loose)
    return parts


def _same_unit(source_unit: str, scale_to_m: float) -> bool:
    try:
        requested_m = length_unit_scale_to_m(source_unit)
    except ValueError:
        return False
    return math.isclose(requested_m, scale_to_m, rel_tol=_UNIT_MATCH_RTOL)


def _place_of_face(error: UntriangulatedFaceError, unit: StepLengthUnit) -> str:
    """Where the first face without triangles lies, in the length unit of the file, for a message.

    A CAD program does not show the number of a face, but it can measure coordinates.
    """
    if error.corners_m is None:
        return ""
    low, high = (
        "("
        + ", ".join(
            format_significant(display_zero(value_m, LENGTH_ZERO_BELOW_M) / unit.scale_to_m)
            for value_m in corner_m
        )
        + ")"
        for corner_m in error.corners_m
    )
    which = "it" if error.missing == 1 else "the first one"
    return (
        f"; {which} lies between the points {low} and {high} of the model, "
        f"measured in '{unit.message_name}'"
    )


def _size_hint(diagonal_m: float, unit_name: str) -> str:
    """A note on the model size for an error message, empty when the size is plausible."""
    if PLAUSIBLE_DIAGONAL_RANGE_M.contains(diagonal_m):
        return ""
    limits = PLAUSIBLE_DIAGONAL_RANGE_M
    return (
        f" (the model's bounding-box diagonal is {format_significant(m_to_mm(diagonal_m))} mm "
        f"when read in '{unit_name}', outside the plausible range {m_to_mm(limits.min):g} mm to "
        f"{m_to_mm(limits.max):g} mm; "
        "check the length unit of the file)"
    )


def _bounding_box_diagonal_m(shape: object, path: Path) -> float:
    """The diagonal of the bounding box of the faces of ``shape`` in meters.

    Only the faces are tessellated, so only they are measured: an infinite construction
    line next to a solid does not change the size. A shape without faces is measured
    whole, so that the tessellation error names its size.

    Raises:
        ModelImportError: The box is empty, or it is open or its diagonal is not finite.
            OCCT opens a box (and puts its corners at its own "infinite" value) when the
            geometry collapses below its tolerance, for example coordinates written with the
            wrong exponent or a unit with a zero factor (#1200), or when the geometry is
            unbounded. Such a box has no real size, so the message gives none.
    """
    box = Bnd_Box()
    faces = TopExp_Explorer(shape, TopAbs_FACE)
    while faces.More():
        BRepBndLib.Add_s(faces.Current(), box)
        faces.Next()
    if box.IsVoid():
        BRepBndLib.Add_s(shape, box)
    if box.IsVoid():
        raise ModelImportError("the STEP shape has an empty bounding box")
    diagonal_m = math.inf
    if not box.IsOpen():
        low, high = box.CornerMin(), box.CornerMax()
        diagonal_m = math.dist(low.Coord(), high.Coord())
    if not math.isfinite(diagonal_m):
        raise ModelImportError(
            f"the STEP geometry of {path} is degenerate (collapsed below the OCCT tolerance "
            "or unbounded), so it has no measurable size; check the length unit of the file "
            "and the model in CAD"
        )
    return diagonal_m
