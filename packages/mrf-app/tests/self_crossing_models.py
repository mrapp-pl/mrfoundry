"""Models of one closed body whose surface runs through itself, for the tests of the panels."""

from collections.abc import Sequence

import numpy as np
import trimesh

Path = Sequence[tuple[float, float]]

LOOP_MM: Path = ((0, 0), (200, 0), (200, 100), (100, 100), (100, -80))
"""The path of the bar of issue #2563: its last arm passes through the first."""


def wound_ring_path_mm(turns: int) -> Path:
    """A square ring of 100 mm that is wound over itself, a little smaller with every corner."""
    corners = [(-50.0, -50.0), (50.0, -50.0), (50.0, 50.0), (-50.0, 50.0)] * turns
    return [(x * (1 - 0.003 * k), y * (1 - 0.003 * k)) for k, (x, y) in enumerate(corners)]


def square_bar(path_mm: Path, section_mm: float = 20.0) -> trimesh.Trimesh:
    """A square bar along a path in the xy plane, with mitered corners, as one closed body."""
    path = np.array(path_mm, dtype=float)
    steps = np.diff(path, axis=0)
    steps /= np.linalg.norm(steps, axis=1)[:, None]
    normals = np.column_stack([-steps[:, 1], steps[:, 0]])
    half = section_mm / 2
    corners = []
    for k, point in enumerate(path):
        before, after = normals[max(k - 1, 0)], normals[min(k, len(normals) - 1)]
        side = half * (before + after) / (1.0 + before @ after)
        corners += [
            (*(point + u * side), v * half) for u, v in ((-1, -1), (1, -1), (1, 1), (-1, 1))
        ]
    last = len(corners) - 4
    faces = [(0, 2, 1), (0, 3, 2), (last, last + 1, last + 2), (last, last + 2, last + 3)]
    for near in range(last):
        far = near + 1 if near % 4 < 3 else near - 3
        faces += [(near, far, far + 4), (near, far + 4, near + 4)]
    bar = trimesh.Trimesh(corners, faces, process=False)
    if bar.volume < 0.0:
        bar.invert()
    return bar
