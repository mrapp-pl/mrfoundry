"""Loading of surface meshes (triangulated surfaces) in SI units.

A surface mesh is the triangulated boundary of a casting model. It is an input to the
computational mesh generator in ``mrfoundry.mesh``; it is not itself a computational mesh.

STEP and other B-rep formats are not loaded here; ``mrf-cad`` owns Open CASCADE.
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import trimesh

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
