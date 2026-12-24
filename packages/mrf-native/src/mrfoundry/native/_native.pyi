"""Type stub of the compiled nanobind module (src/native.cpp). Keep the two in sync."""

import numpy as np
from numpy.typing import NDArray

cpp_standard: int
"""The C++ standard the module was compiled with (the value of ``__cplusplus``)."""

def add(a: int, b: int) -> int:
    """Return a + b. Both arguments must fit in a signed 32-bit integer."""

class TriangleBvh:
    """Exact distance from points to the nearest triangle of a mesh.

    A tree over the triangles, with an axis-aligned bounding box and a slab along the mean normal
    for each group. It never changes after it is built, so several Python threads can query one
    tree at the same time. The tree holds a copy of the mesh; its memory is proportional to the
    number of triangles.

    The mesh can be any list of triangles: it does not have to be closed, and a triangle without
    an area counts as the segment or the point it is.

    Args:
        vertices_m: Vertex coordinates, float64, shape ``(v, 3)``.
        faces: Vertex indices of the triangles, int32 or int64, shape ``(t, 3)``, ``t >= 1``.

    Raises:
        TypeError: An argument is not an array, or has another dtype.
        ValueError: Wrong shape, no face, an index outside the vertices, or a coordinate that is
            not finite. Also coordinates whose squares do not fit in float64: one above
            2**240 m, or none (except zeros) of at least 2**-240 m.
    """

    # A second call for the same object is a TypeError: the tree never changes.
    def __init__(
        self, vertices_m: NDArray[np.float64], faces: NDArray[np.int32] | NDArray[np.int64]
    ) -> None: ...
    @property
    def triangle_count(self) -> int:
        """Number of triangles, the degenerate ones included."""

    def nearest(
        self, points_m: NDArray[np.float64], *, threads: int = 1
    ) -> tuple[NDArray[np.float64], NDArray[np.int32]]:
        """Return the distance to the nearest triangle, and that triangle, for every point.

        The distance is unsigned and exact up to rounding: it is computed in float64, and its
        error is a small multiple of ``eps * (distance + longest edge of the triangle)``. It is
        returned in float64, so that a caller who stores float32 rounds it once, and a caller
        who needs the full value has it.

        Among the triangles with the smallest computed distance, the one with the lowest row in
        ``faces`` is returned. The result does not depend on ``threads``.

        The GIL is released while it computes. A call cannot be interrupted, and it needs 12
        bytes per point for the result, so split a very large set of points into several calls.

        Args:
            points_m: Points, float64, shape ``(n, 3)``. Any strides; must not be changed during
                the call.
            threads: Number of threads to use, 1 to 1024. Fewer run when there are few points or
                when the system gives no more.

        Returns:
            ``(distance_m, triangle)``, both of shape ``(n,)``: the distances in meters and the
            rows of ``faces`` as int32.

        Raises:
            TypeError: ``points_m`` is not a float64 array, or ``threads`` is not an int.
            ValueError: Wrong shape, a coordinate that is not finite or above 2**240 m, or
                ``threads`` out of range.
        """
