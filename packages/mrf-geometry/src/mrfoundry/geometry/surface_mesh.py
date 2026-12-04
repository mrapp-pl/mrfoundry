"""Triangulated surface of a casting model in meters.

A *surface mesh* is the triangulated boundary of a solid, as read from an STL file or
tessellated from a STEP solid. It is not a computational mesh: voxel grids and other
computational meshes are built from it elsewhere.

This module also holds the checks run on every imported surface mesh: plausibility of the
overall size (a common sign of a wrong length unit) and watertightness.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Final

import numpy as np
import trimesh
from numpy.typing import ArrayLike, NDArray

from mrfoundry.core.validity import ValidityRange

__all__ = [
    "MESH_SUFFIXES",
    "PLAUSIBLE_DIAGONAL_RANGE_M",
    "ImportWarning",
    "ImportWarningCode",
    "SurfaceMesh",
    "check_surface_mesh",
    "load_mesh",
]

PLAUSIBLE_DIAGONAL_RANGE_M: Final = ValidityRange(min=1e-3, max=10.0, unit="m")
"""Bounding-box diagonals a casting model is expected to have, 1 mm to 10 m.

A software sanity limit, not a physical constant: a model outside this range was most
likely imported with the wrong length unit (for example millimeters read as meters).
"""


class ImportWarningCode(StrEnum):
    """Machine-readable kind of an :class:`ImportWarning`."""

    IMPLAUSIBLE_SIZE = "implausible_size"
    """The bounding-box diagonal is outside :data:`PLAUSIBLE_DIAGONAL_RANGE_M`."""
    NOT_WATERTIGHT = "not_watertight"
    """The surface has holes or non-manifold edges, so it does not enclose a volume."""
    INCONSISTENT_WINDING = "inconsistent_winding"
    """Neighboring triangles have opposite orientation."""
    INVERTED = "inverted"
    """The surface is closed but its normals point inwards (negative volume)."""
    UNIT_IGNORED = "unit_ignored"
    """The caller passed a length unit, but the file declares its own unit."""
    UNIT_UNKNOWN = "unit_unknown"
    """The file declares no length unit or an inconsistent one; an assumption was made."""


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

    Use :meth:`from_arrays` to build one; it validates the arrays and can merge duplicate
    vertices (STL files and per-face tessellations repeat the vertices of shared edges).
    """

    vertices_m: NDArray[np.float64]
    faces: NDArray[np.int64]

    def __post_init__(self) -> None:
        _validate_arrays(self.vertices_m, self.faces)
        # The dataclass is frozen; make the arrays read-only too. The constructor takes
        # ownership of the arrays it is given.
        self.vertices_m.setflags(write=False)
        self.faces.setflags(write=False)

    @classmethod
    def from_arrays(
        cls, vertices_m: ArrayLike, faces: ArrayLike, *, merge_vertices: bool = True
    ) -> SurfaceMesh:
        """Build a surface mesh from coordinates in meters and triangle indices.

        Args:
            vertices_m: Vertex coordinates in meters, shape ``(n, 3)``.
            faces: Triangle vertex indices, shape ``(m, 3)``.
            merge_vertices: Merge vertices with equal coordinates, so that triangles that
                share an edge also share its vertices. Needed for the watertightness check.

        Raises:
            ValueError: The arrays have the wrong shape, contain non-finite coordinates or
                out-of-range indices, or there are no triangles.
        """
        vertices = np.array(vertices_m, dtype=np.float64, copy=True)
        triangles = np.array(faces, dtype=np.int64, copy=True)
        _validate_arrays(vertices, triangles)  # before trimesh sees the arrays
        if merge_vertices:
            merged = trimesh.Trimesh(vertices=vertices, faces=triangles, process=False)
            merged.merge_vertices()
            vertices = np.array(merged.vertices, dtype=np.float64, copy=True)
            triangles = np.array(merged.faces, dtype=np.int64, copy=True)
        return cls(vertices, triangles)

    def to_trimesh(self) -> trimesh.Trimesh:
        """Return a trimesh copy of this surface (in meters)."""
        return trimesh.Trimesh(
            vertices=np.array(self.vertices_m), faces=np.array(self.faces), process=False
        )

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
    def is_watertight(self) -> bool:
        """Whether every edge is shared by exactly two triangles."""
        return bool(self.to_trimesh().is_watertight)

    @property
    def area_m2(self) -> float:
        """Total surface area."""
        return float(self.to_trimesh().area)

    @property
    def volume_m3(self) -> float:
        """Enclosed volume, signed: negative for an inverted closed surface.

        Only meaningful when :attr:`is_watertight` is true.
        """
        return float(self.to_trimesh().volume)


def check_surface_mesh(mesh: SurfaceMesh, *, source_unit: str) -> list[ImportWarning]:
    """Run the plausibility and integrity checks on an imported surface mesh.

    Args:
        mesh: The imported surface, in meters.
        source_unit: The length unit the file was read in, used in the messages.

    Returns:
        One warning per problem found, empty when the mesh looks fine.
    """
    found: list[ImportWarning] = []
    diagonal_m = mesh.diagonal_m
    if not PLAUSIBLE_DIAGONAL_RANGE_M.contains(diagonal_m):
        limits = PLAUSIBLE_DIAGONAL_RANGE_M
        found.append(
            ImportWarning(
                ImportWarningCode.IMPLAUSIBLE_SIZE,
                f"the model's bounding-box diagonal is {diagonal_m:.6g} m when read in "
                f"'{source_unit}', outside the plausible range {limits.min:g} m to "
                f"{limits.max:g} m; check the length unit of the file",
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
                "in CAD before analysis",
            )
        )
    elif not tri.is_winding_consistent:
        found.append(
            ImportWarning(
                ImportWarningCode.INCONSISTENT_WINDING,
                "neighboring triangles have opposite orientation; the volume is unreliable",
            )
        )
    elif tri.volume <= 0.0:
        found.append(
            ImportWarning(
                ImportWarningCode.INVERTED,
                "the surface is closed but its normals point inwards (volume is not positive)",
            )
        )
    return found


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


def _count_open_edges(faces: NDArray[np.int64]) -> int:
    """Number of distinct edges not used by exactly two triangles."""
    edges = np.sort(faces[:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2), axis=1)
    _, counts = np.unique(edges, axis=0, return_counts=True)
    return int(np.count_nonzero(counts != 2))


MESH_SUFFIXES = frozenset({".stl", ".obj", ".ply", ".off"})
"""File suffixes that :func:`load_mesh` reads through trimesh."""


def load_mesh(path: str | Path, *, unit_m: float) -> trimesh.Trimesh:
    """Load a surface mesh file and convert its coordinates to meters.

    Mesh files carry no reliable length unit, so the caller states it explicitly, for
    example ``unit_m=1e-3`` for a file in millimeters.

    Args:
        path: Path to an STL, OBJ, PLY or OFF file.
        unit_m: Length of one file unit in meters.

    Returns:
        The surface mesh, scaled to meters.

    Raises:
        ValueError: For an unsupported suffix (STEP goes through ``mrf-cad``), an invalid
            unit or a file without triangles.
    """
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix not in MESH_SUFFIXES:
        raise ValueError(
            f"unsupported mesh format {suffix!r}; supported: {sorted(MESH_SUFFIXES)}. "
            "STEP and other CAD formats are loaded by mrf-cad."
        )
    if not (math.isfinite(unit_m) and unit_m > 0.0):
        raise ValueError(f"unit_m must be positive and finite, got {unit_m!r}")
    loaded = trimesh.load(path, force="mesh")
    if not isinstance(loaded, trimesh.Trimesh) or len(loaded.faces) == 0:
        raise ValueError(f"{path} contains no triangle mesh")
    return trimesh.Trimesh(
        vertices=np.asarray(loaded.vertices, dtype=np.float64) * unit_m,
        faces=np.asarray(loaded.faces),
        process=False,
    )
