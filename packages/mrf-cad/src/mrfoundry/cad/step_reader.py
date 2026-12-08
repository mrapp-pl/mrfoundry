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
from pathlib import Path
from typing import Final

import numpy as np
from OCP.Bnd import Bnd_Box
from OCP.BRepBndLib import BRepBndLib

from mrfoundry.cad.step_io import StepError, read_step_with_unit
from mrfoundry.cad.tessellation import TessellationError, tessellate
from mrfoundry.core.units import length_unit_scale_to_m
from mrfoundry.geometry.model_readers import (
    ModelImportError,
    ReaderRegistry,
    SurfaceMeshReadResult,
)
from mrfoundry.geometry.surface_mesh import (
    ImportWarning,
    ImportWarningCode,
    SurfaceMesh,
    check_surface_mesh,
)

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


class StepReader:
    """Reads STEP (AP203/AP214/AP242) files and tessellates them into surface meshes.

    The length unit comes from the file. OCCT converts it to meters when the file is read;
    the declared unit is reported as ``source_unit`` for provenance.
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
            if not (math.isfinite(value) and value > 0.0):
                raise ValueError(f"{label} must be positive and finite, got {value!r}")
        self.relative_linear_deflection = relative_linear_deflection
        self.angular_deflection_rad = angular_deflection_rad

    def read(self, path: Path, source_unit: str | None) -> SurfaceMeshReadResult:
        """Read a STEP file and return its tessellated surface in meters.

        Args:
            path: The STEP file.
            source_unit: Ignored, because the file declares its own unit; a warning is
                added when it differs from the declared unit.

        Raises:
            ModelImportError: The file cannot be read or tessellated.
        """
        try:
            shape, unit = read_step_with_unit(path)
        except (StepError, FileNotFoundError) as exc:
            raise ModelImportError(str(exc)) from exc

        found: list[ImportWarning] = []
        if not unit.declared:
            found.append(
                ImportWarning(
                    ImportWarningCode.UNIT_UNKNOWN,
                    f"{path.name} declares no length unit; millimeters were assumed",
                )
            )
        else:
            if unit.partly_declared:
                found.append(
                    ImportWarning(
                        ImportWarningCode.UNIT_UNKNOWN,
                        f"{path.name} declares a length unit for some parts only; the parts "
                        "without one were not converted (their numbers were read as meters, "
                        f"so they may be 1000 times too large), '{unit.name}' is reported",
                    )
                )
            if not unit.consistent:
                found.append(
                    ImportWarning(
                        ImportWarningCode.UNIT_UNKNOWN,
                        f"{path.name} declares different length units in different parts; "
                        f"each part was converted with its own unit, '{unit.name}' is reported",
                    )
                )
        if source_unit is not None and not _same_unit(source_unit, unit.scale_to_m):
            found.append(
                ImportWarning(
                    ImportWarningCode.UNIT_IGNORED,
                    f"{path.name} declares its length unit as '{unit.name}'; "
                    f"the requested unit '{source_unit}' was ignored",
                )
            )

        diagonal_m = _bounding_box_diagonal_m(shape)
        linear_deflection_m = self.relative_linear_deflection * diagonal_m
        try:
            triangles = tessellate(shape, linear_deflection_m, self.angular_deflection_rad)
            mesh = SurfaceMesh.from_arrays(
                triangles.vertices_m, triangles.faces, source_unit=unit.name
            )
            mesh, collapsed = _drop_collapsed_triangles(mesh)
        except (TessellationError, ValueError) as exc:
            raise ModelImportError(f"cannot tessellate {path}: {exc}") from exc
        found.extend(check_surface_mesh(mesh, source_unit=unit.name))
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
            },
        )


def register_step_reader(registry: ReaderRegistry, reader: StepReader | None = None) -> None:
    """Add a STEP reader (the default one when ``reader`` is ``None``) to ``registry``.

    Raises:
        ValueError: ``registry`` already has a reader for ``.step`` or ``.stp``.
    """
    registry.register(reader if reader is not None else StepReader())


def _same_unit(source_unit: str, scale_to_m: float) -> bool:
    try:
        requested_m = length_unit_scale_to_m(source_unit)
    except ValueError:
        return False
    return math.isclose(requested_m, scale_to_m, rel_tol=_UNIT_MATCH_RTOL)


def _drop_collapsed_triangles(mesh: SurfaceMesh) -> tuple[SurfaceMesh, int]:
    """Remove the triangles whose corners coincide once equal vertices are merged.

    OCCT triangulates a face with a degenerate edge, such as a pole of a sphere, with
    distinct nodes at the same point, so a triangle along that edge collapses to a line
    when the vertices are merged. It encloses no area, and its edges would count as
    unshared, so the closed surface would look open. Returns the mesh and the number of
    triangles removed.
    """
    faces = mesh.faces
    collapsed = (
        (faces[:, 0] == faces[:, 1]) | (faces[:, 1] == faces[:, 2]) | (faces[:, 0] == faces[:, 2])
    )
    count = int(np.count_nonzero(collapsed))
    if count == 0 or count == len(faces):
        return mesh, count
    kept = SurfaceMesh.from_arrays(
        mesh.vertices_m, faces[~collapsed], merge_vertices=False, source_unit=mesh.source_unit
    )
    return kept, count


def _bounding_box_diagonal_m(shape: object) -> float:
    box = Bnd_Box()
    BRepBndLib.Add_s(shape, box)
    if box.IsVoid():
        raise ModelImportError("the STEP shape has an empty bounding box")
    low, high = box.CornerMin(), box.CornerMax()
    return math.dist(low.Coord(), high.Coord())
