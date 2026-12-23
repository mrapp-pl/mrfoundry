"""The demo solid shown at start-up: a box with a cylinder standing on its top face.

The solid is one closed triangulated surface. Where the cylinder stands on the box there is
no inner wall: the top face of the box is a rectangle with a circular hole, and the
cylinder's own bottom cap is left out. The mesh is built from plain arrays, without
OpenCASCADE and without SciPy, so that the start-up does not load either (ADR 0008).
"""

from __future__ import annotations

import math
from typing import Final

import numpy as np
import pyvista as pv
from numpy.typing import NDArray

__all__ = [
    "DEMO_BOX_SIZE_M",
    "DEMO_COLOR",
    "DEMO_CYLINDER_HEIGHT_M",
    "DEMO_CYLINDER_RADIUS_M",
    "DEMO_CYLINDER_RESOLUTION",
    "demo_solid",
]

# Pure display geometry, in meters. The box spans x and y symmetrically around the origin and
# z from 0 to its height; the cylinder stands on the middle of the top face.
DEMO_BOX_SIZE_M: Final = (0.12, 0.08, 0.04)
DEMO_CYLINDER_RADIUS_M: Final = 0.02
DEMO_CYLINDER_HEIGHT_M: Final = 0.05
DEMO_CYLINDER_RESOLUTION: Final = 64
"""Number of sides of the cylinder's polygon; it is inscribed in the true circle."""
DEMO_COLOR: Final = "lightsteelblue"


def demo_solid() -> pv.PolyData:
    """Return the demo solid as one closed surface (triangles, outward normals, meters)."""
    box_x_m, box_y_m, box_z_m = DEMO_BOX_SIZE_M
    half_x_m, half_y_m = box_x_m / 2, box_y_m / 2
    sides = DEMO_CYLINDER_RESOLUTION
    top_m = box_z_m + DEMO_CYLINDER_HEIGHT_M
    angles = 2 * math.pi * np.arange(sides) / sides
    ring_xy = DEMO_CYLINDER_RADIUS_M * np.column_stack([np.cos(angles), np.sin(angles)])

    # Vertex layout: 4 top corners and 4 bottom corners of the box (counterclockwise seen
    # from above, starting at +x +y), the polygon at the foot of the cylinder, the polygon
    # at its top, and the center of the top cap.
    corner_xy = np.array([(half_x_m, half_y_m), (-half_x_m, half_y_m)])
    corner_xy = np.vstack([corner_xy, -corner_xy])
    corner_top = np.column_stack([corner_xy, np.full(4, box_z_m)])
    corner_bottom = np.column_stack([corner_xy, np.zeros(4)])
    foot = np.column_stack([ring_xy, np.full(sides, box_z_m)])
    head = np.column_stack([ring_xy, np.full(sides, top_m)])
    vertices = np.vstack([corner_top, corner_bottom, foot, head, [[0.0, 0.0, top_m]]])
    top_corner = np.arange(4)
    bottom_corner = 4 + np.arange(4)
    foot_index = 8 + np.arange(sides)
    head_index = 8 + sides + np.arange(sides)
    cap_center = 8 + 2 * sides

    triangles: list[tuple[int, int, int]] = []

    def add(a: int, b: int, c: int, inside_point: tuple[float, float, float]) -> None:
        """Add a triangle, turned so that its normal points away from ``inside_point``."""
        pa, pb, pc = vertices[a], vertices[b], vertices[c]
        normal = np.cross(pb - pa, pc - pa)
        away = float(np.dot(normal, (pa + pb + pc) / 3 - np.array(inside_point)))
        triangles.append((a, b, c) if away > 0 else (a, c, b))

    box_center = (0.0, 0.0, box_z_m / 2)
    # Bottom and four sides of the box.
    add(bottom_corner[0], bottom_corner[1], bottom_corner[2], box_center)
    add(bottom_corner[0], bottom_corner[2], bottom_corner[3], box_center)
    for i in range(4):
        j = (i + 1) % 4
        add(top_corner[i], top_corner[j], bottom_corner[j], box_center)
        add(top_corner[i], bottom_corner[j], bottom_corner[i], box_center)
    # Side of the cylinder and its top cap.
    axis_point = (0.0, 0.0, (box_z_m + top_m) / 2)
    for k in range(sides):
        n = (k + 1) % sides
        add(foot_index[k], foot_index[n], head_index[n], axis_point)
        add(foot_index[k], head_index[n], head_index[k], axis_point)
        add(cap_center, head_index[k], head_index[n], axis_point)
    # The top face of the box: the ring between its rectangle and the cylinder's foot.
    below_top_face = (0.0, 0.0, -1.0)
    for a, b, c in _ring_between(corner_xy, ring_xy):
        add(
            top_corner[a] if a >= 0 else foot_index[-a - 1],
            top_corner[b] if b >= 0 else foot_index[-b - 1],
            top_corner[c] if c >= 0 else foot_index[-c - 1],
            below_top_face,
        )

    faces = np.hstack([np.full((len(triangles), 1), 3), np.array(triangles)]).ravel()
    return pv.PolyData(vertices, faces)


def _ring_between(
    outer_xy: NDArray[np.float64], inner_xy: NDArray[np.float64]
) -> list[tuple[int, int, int]]:
    """Triangulate the ring between a convex outer polygon and an inner polygon around it.

    Both are counterclockwise and star-shaped around the origin. ``outer_xy`` lists the
    corners; ``inner_xy`` starts at angle 0. The two outlines are stitched in the order of
    their angles (an outer corner takes over at the middle of its span to the next corner, where
    both see the same inner vertex): a triangle takes either one outer edge and one inner
    vertex, or one inner edge and one outer vertex. Outer corner ``i`` is index ``i`` and
    inner vertex ``k`` is index ``-k - 1`` in the result (the caller maps them); triangle
    orientation is not defined.
    """
    two_pi = 2 * math.pi
    outer_angle = np.arctan2(outer_xy[:, 1], outer_xy[:, 0]) % two_pi
    start = int(np.argmax(outer_angle))  # the last corner before angle 0 (+ 2 pi)
    order = [(start + i) % len(outer_xy) for i in range(len(outer_xy) + 1)]
    unwrapped = [float(outer_angle[c]) for c in order]
    unwrapped[0] -= two_pi
    # Corner ``o`` is the apex of the inner edges up to the middle of its span to the next
    # corner. An apex further along would see the inner edge through the hole.
    switch = [(unwrapped[i] + unwrapped[i + 1]) / 2 for i in range(len(order) - 1)]
    count = len(inner_xy)
    result: list[tuple[int, int, int]] = []
    o = 0
    k = 0
    while o < len(order) - 1 or k < count:
        next_outer = switch[o] if o < len(order) - 1 else math.inf
        next_inner = two_pi * (k + 1) / count if k < count else math.inf
        if next_inner <= next_outer:
            result.append((order[o], -(k % count) - 1, -((k + 1) % count) - 1))
            k += 1
        else:
            result.append((order[o], order[o + 1], -(k % count) - 1))
            o += 1
    return result
