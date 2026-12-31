"""Type stub of the compiled nanobind module (src/native.cpp). Keep the two in sync."""

from typing import Any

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

    def nearest_in_grid(
        self,
        mask: NDArray[np.bool_],
        x_m: NDArray[np.float64],
        y_m: NDArray[np.float64],
        z_m: NDArray[np.float64],
        *,
        least_m: float = 0.0,
        threads: int = 1,
    ) -> tuple[NDArray[np.float32], NDArray[np.int32]]:
        """Return the answers of :meth:`nearest` for the voxels of a grid.

        They are the same to the last bit, but found faster: voxels that are close together share
        the search for the triangles near them.

        Args:
            mask: The voxels to work on, shape ``(nx, ny, nz)``.
            x_m: The coordinates of the voxel centers on the first axis, not decreasing.
            y_m: The same on the second axis.
            z_m: The same on the third axis.
            least_m: The smallest distance to return.
            threads: Number of threads to use, 1 to 1024. It does not change the result.

        Returns:
            ``(distance_m, triangle)``, both of shape ``(nx * ny * nz,)`` in C order: the distances
            rounded to float32 (infinite above its range), 0 outside ``mask``, and the rows of
            ``faces``, -1 outside.

        Raises:
            TypeError: An argument is not an array, or has another dtype.
            ValueError: Wrong shape, an array that is not C-contiguous, centers that
                decrease, are not finite or are above 2**240 m, or ``least_m`` or ``threads`` out
                of range.
        """

class FillingFlow:
    """Flow of a liquid with a free surface into a mold on a grid of cubic cells.

    The scheme is that of ``mrfoundry.flow.ReferenceFillingSolver``; ``mrfoundry.flow`` wraps this
    class. The object copies its arguments. Calls from several Python threads wait for each other.

    Args:
        open_cells: 1 for each cell that the liquid can fill, else 0; uint8, C-contiguous, shape
            ``(nx, ny, nz)``.
        inlet_cells: the same for the cells that are always full; no cell is both.
        initial_fill: share of each cell that holds liquid, 0 to 1; float64, the same shape.
        voxel_size_m: width of a cell.
        gravity_m_per_s2: three values.
        inlet_velocity_m_per_s: three values.
        inlet_stop_time_s: from this time on the inlets are closed; may be infinite.
        numbers: the numbers of the scheme by name (``mrfoundry.flow.scheme``).

    Raises:
        TypeError: An argument has another type or dtype.
        ValueError: A shape or a value that the flow could not be calculated with.
    """

    def __init__(
        self,
        open_cells: NDArray[np.uint8],
        inlet_cells: NDArray[np.uint8],
        initial_fill: NDArray[np.float64],
        voxel_size_m: float,
        gravity_m_per_s2: tuple[float, float, float],
        inlet_velocity_m_per_s: tuple[float, float, float],
        inlet_stop_time_s: float,
        numbers: dict[str, float | int],
    ) -> None: ...
    def advance(self, time_s: float, *, max_steps: int, threads: int = 1) -> bool:
        """Go on to exactly ``time_s``, or by ``max_steps`` steps if that is less.

        Returns whether the time was reached. The result does not depend on ``threads``. A
        RuntimeError says that the pressure or a fill could not be calculated. After that, this
        method and the ones that return fields raise it again.
        """

    def progress(self) -> dict[str, float | int | None]:
        """``time_s``, ``steps``, ``inflow_cells`` and ``rounded_cells`` (volumes in cells),
        ``full_time_s`` (None before the last fed region is full), ``pressure_cycles``,
        ``pressure_solutions`` and ``bytes`` (memory of the arrays)."""

    def fill(self) -> NDArray[np.float64]: ...
    def velocity_m_per_s(self) -> NDArray[np.float64]:
        """Shape ``(nx, ny, nz, 3)``."""

    def pressure_over_density_m2_per_s2(self) -> NDArray[np.float64]: ...

class ConductionStep:
    """One explicit step of heat conduction on a grid of cells, on the volumetric enthalpy.

    The scheme is that of ``mrfoundry.solid.conduction``; ``mrfoundry.solid`` wraps this class.
    The object keeps copies of its arguments and never changes, so several Python threads can use
    it at the same time.

    Args:
        material_ids: material ID of each cell, uint8, C-contiguous, shape ``(nx, ny, nz)``;
            0 is outside the domain.
        spacing_m: cell widths along x, y and z.
        materials: one tuple for each material ID that occurs: the ID; temperature and enthalpy at
            the nodes of its enthalpy curve; the linear and the quadratic term of each segment;
            how far outside the curve an enthalpy counts as its end; the temperatures and the
            values of its conductivity. The arrays are float64 with one dimension.
        contact_resistance_m2_k_per_w: symmetric matrix over pairs of material IDs, float64;
            infinite for ID 0.
        outer_faces: one tuple for each group of faces: flat indices of the cells (int64, none
            twice), the axis, the temperature behind the faces and the resistance to it.
        own_contacts: the faces that have a contact resistance of their own, at most one tuple for
            each axis: the axis, the flat index of the cell on the lower side of every face
            (int64, ascending) and the resistances (float64).
        contents: the cells that hold more or less than one cell volume of their material: flat
            indices (int64, ascending) and contents in cell volumes (float64). The enthalpies stay
            those of a unit volume of the material.

    Raises:
        TypeError: An argument has another type or dtype.
        ValueError: A shape or a value that a step could not compute with, for example a material
            ID without curves.
    """

    def __init__(
        self,
        material_ids: NDArray[np.uint8],
        spacing_m: tuple[float, float, float],
        materials: list[
            tuple[
                int,
                NDArray[np.float64],
                NDArray[np.float64],
                NDArray[np.float64],
                NDArray[np.float64],
                float,
                NDArray[np.float64],
                NDArray[np.float64],
            ]
        ],
        contact_resistance_m2_k_per_w: NDArray[np.float64],
        outer_faces: list[tuple[NDArray[np.int64], int, float, float]],
        own_contacts: list[tuple[int, NDArray[np.int64], NDArray[np.float64]]] = ...,
        contents: tuple[NDArray[np.int64], NDArray[np.float64]] | None = ...,
    ) -> None: ...
    def advance(
        self,
        old_enthalpy_j_per_m3: NDArray[np.float64],
        old_temperature_k: NDArray[np.float64],
        new_enthalpy_j_per_m3: NDArray[np.float64],
        new_temperature_k: NDArray[np.float64],
        time_step_s: float,
        *,
        threads: int = 1,
    ) -> float:
        """Write the state ``time_step_s`` later into the new arrays.

        The four arrays are float64, C-contiguous and of the shape of the grid. Values of the old
        ones outside the domain have no effect, whatever they are; the new ones get zero there.
        The GIL is released during the step; no other thread may change the arrays meanwhile.

        Args:
            old_enthalpy_j_per_m3: Enthalpy at the start.
            old_temperature_k: Temperature at the start.
            new_enthalpy_j_per_m3: Gets the enthalpy at the end.
            new_temperature_k: Gets the temperature at the end.
            time_step_s: Length of the step. The caller keeps it within the step limit.
            threads: Number of threads to use, 1 to 1024. Fewer run on a small grid or when the
                system gives no more. The result does not depend on it.

        Returns:
            The heat in J that entered the domain through its outer faces.

        Raises:
            TypeError: An array has another dtype, or an argument another type.
            ValueError: Wrong shape or layout, a new array that is read-only or shares memory
                with another one, ``time_step_s`` or ``threads`` out of range, or a value inside
                the domain that is not finite; nothing was written then. Also an enthalpy that
                left the curve of its material during the step; the new arrays are of no use
                then.
        """

    def advance_box(
        self,
        old_enthalpy_j_per_m3: NDArray[np.float64],
        old_temperature_k: NDArray[np.float64],
        new_enthalpy_j_per_m3: NDArray[np.float64],
        new_temperature_k: NDArray[np.float64],
        time_step_s: float,
        box_lower: tuple[int, int, int],
        box_upper: tuple[int, int, int],
        box_heat_j: tuple[NDArray[np.float64] | None, ...],
        *,
        threads: int = 1,
    ) -> float:
        """Like :meth:`advance`, for the cells of a box alone.

        The arrays are those of the whole grid. The layer of cells around the box gives its old
        temperatures, which are not checked; nothing else outside the box is read, and nothing
        there is written.

        Args:
            box_lower: Index of the first cell of the box along x, y and z.
            box_upper: Index after the last one.
            box_heat_j: The heat in J that leaves the box through its lower and upper side along
                x, then y, then z, is added here: for each side one value per face, float64,
                C-contiguous, over the other two axes. ``None`` for a side of the grid.

        Raises:
            ValueError: As in :meth:`advance`, and for a box or a ``box_heat_j`` that does not fit
                the grid, or whose arrays share memory.
        """

    def advance_around(
        self,
        old_enthalpy_j_per_m3: NDArray[np.float64],
        old_temperature_k: NDArray[np.float64],
        new_enthalpy_j_per_m3: NDArray[np.float64],
        new_temperature_k: NDArray[np.float64],
        time_step_s: float,
        box_lower: tuple[int, int, int],
        box_upper: tuple[int, int, int],
        box_heat_j: tuple[NDArray[np.float64] | None, ...],
        *,
        threads: int = 1,
    ) -> float:
        """Like :meth:`advance`, for the cells outside a box.

        The cells beyond the sides of the box get ``box_heat_j`` instead of the heat that the box
        would give them in this step. The cells of the box are neither read nor written.
        The arguments are those of :meth:`advance_box`; ``box_heat_j`` is not changed.
        """

class ColumnPieces:
    """The pieces of triangles in the columns of a voxel grid.

    Every triangle is clipped to one column of the grid, ``[i, i + 1] x [j, j + 1]`` in voxel units
    along x and y. A piece that is empty or lies in one side plane of its column is left out; the
    others keep the order of the triangles. ``mrfoundry.mesh.volume_fractions`` has the method.

    Args:
        triangles: Corners in voxel units, float64, shape ``(n, 3, 3)``, C-contiguous. They must be
            finite, which is not checked.
        column_x: Index ``i`` of the column of every triangle, int64, shape ``(n,)``.
        column_y: Index ``j``, the same.
        band_x: Distance along x within which a piece counts as lying at a side plane.
        band_y: The same along y.

    Raises:
        TypeError: An argument is not an array, or has another dtype.
        ValueError: Wrong shape or layout.
    """

    def __init__(
        self,
        triangles: NDArray[np.float64],
        column_x: NDArray[np.int64],
        column_y: NDArray[np.int64],
        band_x: float,
        band_y: float,
    ) -> None: ...
    @property
    def triangle(self) -> NDArray[np.int64]:
        """The row of the triangle that each piece is a part of."""

    @property
    def lowest(self) -> NDArray[np.float64]:
        """The smallest z of each piece."""

    @property
    def highest(self) -> NDArray[np.float64]:
        """The largest z of each piece."""

    @property
    def at_side(self) -> NDArray[np.bool_]:
        """Whether each piece lies within the band of one side plane of its column."""

    def area_and_moment(
        self, reference: NDArray[np.float64]
    ) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
        """Return the signed area of the projection of every piece along z (counterclockwise
        positive), and the integral of ``z - reference`` over it, one ``reference`` per piece."""

    def moment_below(
        self, piece: NDArray[np.int64], plane: NDArray[np.float64]
    ) -> NDArray[np.float64]:
        """Return the integral of ``z - plane`` over the part of a piece below a plane, for every
        pair of a row in the pieces and a height. ValueError when there is no such piece."""

def steepest_ascent(
    values_m: NDArray[np.float64],
    mask: NDArray[np.bool_],
    bodies: NDArray[np.int32] | None,
    distances_m: NDArray[np.float64],
    *,
    threads: int = 1,
) -> NDArray[np.uint8]:
    """Return, for every voxel of the mask in C order, the neighbor to which the values rise most
    steeply.

    The 26 neighbors are numbered in the order of their offsets, from ``(-1, -1, -1)`` to
    ``(1, 1, 1)``. The slope is the difference of the values divided by the distance. Of equal
    slopes the first wins; 255 means that no neighbor is higher. The codes do not depend on the
    number of threads.

    Args:
        values_m: A value for every voxel, shape ``(nx, ny, nz)``. A voxel outside the mask counts
            as 0, whatever it holds.
        mask: The voxels inside the solid.
        bodies: The body of every voxel, or ``None``. Only a neighbor in the same body counts.
        distances_m: The distance to each of the 26 neighbors.
        threads: Number of threads.

    Raises:
        TypeError: An argument is not an array, or has another dtype.
        ValueError: Wrong shape, an array that is not C-contiguous, or a bad number of threads.
    """

def basin_passes(
    basins: NDArray[np.int32], values_m: NDArray[np.float64], *, threads: int = 1
) -> tuple[NDArray[np.int64], NDArray[np.int64], NDArray[np.float64]]:
    """Return ``(first, second, value)`` for every two basins that have neighboring voxels.

    ``value`` is the highest pass: the largest ``min(values_m[u], values_m[v])`` over the
    neighboring voxels ``u`` and ``v`` of the two. ``first < second``, and the rows are in the
    order of ``(first, second)``. They do not depend on the number of threads.

    Args:
        basins: The basin of every voxel, shape ``(nx, ny, nz)``, negative outside the solid.
        values_m: A value for every voxel. Only those next to another basin are read; they must
            be finite. When 0.0 and -0.0 tie for the highest pass, either can be returned.
        threads: Number of threads.

    Raises:
        TypeError: An argument is not an array, or has another dtype.
        ValueError: Wrong shape, an array that is not C-contiguous, or a bad number of threads.
    """

def basins_of_ways(next: NDArray[np.integer[Any]]) -> NDArray[np.int32]:
    """Return, for every voxel, the number of the end of its way.

    The way of the voxel ``i`` leads to ``next[i]`` and on, to a voxel that points to itself. These
    ends are numbered from 0 in the order of their voxels.

    Args:
        next: The next voxel on the way of each, int32 or int64, shape ``(n,)``.

    Raises:
        TypeError: ``next`` is not an array, or has another dtype.
        ValueError: Wrong shape, an array that is not C-contiguous, or a way that leaves the list
            or leads back to itself.
    """

def cover_with_spheres(
    level: NDArray[np.uint8],
    radii_m: NDArray[np.float64],
    spacing_m: NDArray[np.float64],
    doubt: float,
    *,
    threads: int = 1,
) -> NDArray[np.uint8]:
    """Return, for every voxel in C order, whether its center lies in one of many spheres.

    3 means yes and 0 no. 2 means in doubt: for the sphere that reaches the voxel best, the squared
    distance and the squared radius differ by at most ``doubt`` times the square of the largest
    radius. The work does not depend on the number or the size of the spheres, and the result does
    not depend on the number of threads.

    Args:
        level: 0 for a voxel that is no center, ``i`` for the center of a sphere with the radius
            ``radii_m[i - 1]``; shape ``(nx, ny, nz)``.
        radii_m: The radii.
        spacing_m: The voxel edges along the three axes.
        doubt: Width of the band in doubt, from 0 to less than 1.
        threads: Number of threads.

    Raises:
        TypeError: An argument is not an array, or has another dtype.
        ValueError: Wrong shape, an array that is not C-contiguous, a level without a radius, or a
            number out of range.
    """

def climb_to_covered(
    values_m: NDArray[np.float64],
    mask: NDArray[np.bool_],
    codes: NDArray[np.uint8],
    distances_m: NDArray[np.float64],
    least_slope: float,
    covered: NDArray[np.uint8],
) -> NDArray[np.uint8]:
    """Return, for every voxel in C order, what its steepest ascent meets.

    The way of a voxel ends at a voxel without a higher neighbor, or where the slope is below
    ``least_slope``. The result is the largest value of ``covered`` on it, both ends included, up to
    the first 3. Voxels outside the mask keep their value of ``covered``.

    Args:
        values_m: A value for every voxel, shape ``(nx, ny, nz)``.
        mask: The voxels inside the solid.
        codes: The neighbor of the steepest ascent of every voxel of the mask, as
            :func:`steepest_ascent` returns it for these values.
        distances_m: The distance to each of the 26 neighbors.
        least_slope: The least slope that the way follows, above 0.
        covered: What :func:`cover_with_spheres` returns, in the shape of the grid.

    Raises:
        TypeError: An argument is not an array, or has another dtype.
        ValueError: Wrong shape, an array that is not C-contiguous, a code that leads out of the
            mask, or a number out of range.
    """

def fill_order(
    metal: NDArray[np.bool_],
    inlets: NDArray[np.int64],
    shares: NDArray[np.float64],
) -> tuple[NDArray[np.float64], int, float]:
    """Return the order in which metal fills a casting: level pools without inertia.

    The result is ``(reached, largest_fall, refused)``. ``reached`` holds for every cell, in C
    order, the metal poured, in cells, when the level stands at the middle of the cell; NaN outside
    the metal and where none arrives. ``largest_fall`` is the largest height in layers that metal
    comes down. ``refused`` is the metal, in cells, that arrived after everything connected to its
    inlet was full, until the last cell filled. The rules are in ``src/fill_order.hpp``.

    Args:
        metal: The cells to fill. The first axis is the height, the lowest layer first.
        inlets: The flat index of the metal cell of every inlet.
        shares: The part of the metal that each inlet brings, positive, adding up to 1.

    Raises:
        TypeError: An argument is not an array, or has another dtype.
        ValueError: Wrong shape, an array that is not C-contiguous, an inlet outside the metal, or
            shares that are not positive or do not add up to 1.
    """
