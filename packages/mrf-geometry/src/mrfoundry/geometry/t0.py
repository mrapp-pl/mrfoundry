"""Parametric T0 reference solids with analytic properties.

T0 is the set of simple validation solids: cube, cylinder, plate, sphere and the T, L and X
junctions built from plates. Each solid is generated in code as a closed
:class:`~mrfoundry.geometry.surface_mesh.SurfaceMesh`,
so no geometry files are committed, and carries closed-form values for its volume, surface
area, modulus (V/A) and the radius of the largest inscribed sphere.

All lengths are in meters (SI). The numbers used here are pure geometry; none of them is a
physical constant.

The inscribed radius of a junction comes from the largest circle inscribed in its
cross-section (the radius of a ball inside a prism of depth ``d`` is
``min(r_section, d / 2)``):

* L junction, plate thickness ``t``: the circle sits in the corner, touches both outer walls
  and the reentrant corner: ``r = (2 - sqrt(2)) * t``.
* T junction: the circle sits on the symmetry axis, touches the outer flange face and both
  reentrant corners: ``r = 5 * t / 8``.
* X junction: the circle is centered and touches all four reentrant corners:
  ``r = t / sqrt(2)``.

These values hold only when the arms are long enough for the circle to fit; otherwise
``inscribed_radius_m`` is ``None``.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import numpy as np
from numpy.typing import NDArray

from mrfoundry.core.limit_text import outside_limit_texts
from mrfoundry.geometry.surface_mesh import SurfaceMesh

if TYPE_CHECKING:
    import trimesh

Box = tuple[tuple[float, float, float], tuple[float, float, float]]
"""Axis-aligned box given as ``(min_corner_m, max_corner_m)``."""


@dataclass(frozen=True)
class T0Solid:
    """A T0 reference solid: a closed mesh plus its analytic properties.

    Attributes:
        name: Short identifier of the solid, e.g. ``"cube"``.
        mesh: Closed surface mesh in meters.
        volume_m3: Analytic volume of the ideal solid.
        area_m2: Analytic surface area of the ideal solid.
        inscribed_radius_m: Radius of the largest inscribed sphere of the ideal solid, or
            ``None`` when no exact closed form is given for these parameters.
        parameters: Input parameters, in meters, keyed by name.
    """

    name: str
    mesh: SurfaceMesh
    volume_m3: float
    area_m2: float
    inscribed_radius_m: float | None
    parameters: dict[str, float] = field(default_factory=dict)

    @property
    def modulus_m(self) -> float:
        """Geometric modulus V/A of the ideal solid."""
        return self.volume_m3 / self.area_m2

    @property
    def mesh_inscribed_radius_m(self) -> float | None:
        """Radius of the largest sphere inside :attr:`mesh`, ``None`` as :attr:`inscribed_radius_m`.

        The flat faces of a mesh cut into a round solid, so the largest sphere inside the mesh is
        smaller than the ideal one. The round solids are convex and symmetric about the origin: the
        largest sphere is centered there and touches the nearest face plane. The other solids have
        only flat faces, and the mesh is the solid.
        """
        if self.name not in ("cylinder", "sphere"):
            return self.inscribed_radius_m
        corners_m = self.mesh.triangles_m
        normal = np.cross(corners_m[:, 1] - corners_m[:, 0], corners_m[:, 2] - corners_m[:, 0])
        normal /= np.linalg.norm(normal, axis=1, keepdims=True)
        return float(np.abs(np.einsum("ij,ij->i", normal, corners_m[:, 0])).min())


def _require_positive(**values: float) -> None:
    for name, value in values.items():
        if not (math.isfinite(value) and value > 0.0):
            raise ValueError(f"{name} must be a positive finite length, got {value!r}")


def _surface(mesh: trimesh.Trimesh) -> SurfaceMesh:
    """Wrap a closed trimesh built here; vertices are already merged, so keep them as they are."""
    return SurfaceMesh.from_arrays(mesh.vertices, mesh.faces, merge_vertices=False)


def boxes_union_mesh(boxes: Sequence[Box]) -> trimesh.Trimesh:
    """Build a closed mesh of the union of axis-aligned boxes.

    The boxes are cut into cells along every box face plane; the faces between occupied
    and empty cells form the boundary. The result is watertight and has outward normals,
    without the need for a boolean engine.

    The mesh is built with trimesh's vertex merging, which joins coordinates closer than
    its merge tolerance (``trimesh.tol.merge``, 1e-8 m). A feature that small, such as a
    box edge or the gap between two box faces, would collapse and leave the mesh open, so
    it is rejected up front. trimesh merges by rounding each coordinate, multiplied by the
    inverse of that tolerance, to a 64-bit integer. Corners too far from the origin for that
    integer, about 9.2e10 m, are rejected, and so are two face planes more than the
    tolerance apart that round to the same integer all the same, which float rounding can
    do far from the origin.

    The union must also be a manifold solid along every edge. Where two occupied cells
    meet only along an edge and the two other cells around that edge are empty (a 2 x 2
    checkerboard of cells in a plane across the edge), four boundary faces share the edge
    and the mesh is not watertight; such a union is rejected too. Boxes that meet only at a
    corner are accepted: the mesh is still watertight there.

    Args:
        boxes: Boxes as ``(min_corner_m, max_corner_m)`` pairs.

    Returns:
        A watertight mesh of the union.

    Raises:
        ValueError: No box is given, a corner is not finite, a box has
            ``max_corner <= min_corner`` on some axis, two distinct face planes along an
            axis are no farther apart than the merge tolerance, a corner is too far from
            the origin for the vertex merge, two face planes round to the same point of
            the vertex merge grid, or the union meets itself only along an edge.
        RuntimeError: The mesh is not watertight all the same. The checks above cover every
            cause known for the vertex merge of the trimesh version in use; this is a
            safeguard against a change in how trimesh merges vertices.
    """
    if not boxes:
        raise ValueError("at least one box is required")
    lo = np.array([b[0] for b in boxes], dtype=np.float64)
    hi = np.array([b[1] for b in boxes], dtype=np.float64)
    if not (np.all(np.isfinite(lo)) and np.all(np.isfinite(hi))):
        raise ValueError("every box corner must be finite")
    if np.any(hi <= lo):
        raise ValueError("every box must have max_corner > min_corner on all axes")

    import trimesh  # heavy: keep it off the import path of the CLI

    planes = [np.unique(np.concatenate([lo[:, a], hi[:, a]])) for a in range(3)]
    merge_tolerance_m = float(trimesh.tol.merge)
    for axis, axis_planes in enumerate(planes):
        smallest_m = float(np.min(np.diff(axis_planes)))
        if smallest_m <= merge_tolerance_m:
            raise ValueError(
                f"box faces along {'xyz'[axis]} are {smallest_m:.3g} m apart, which is not "
                f"more than the vertex merge tolerance of {merge_tolerance_m:.3g} m; make "
                "every box and every gap between box faces larger"
            )
    _require_distinct_merge_keys(planes, merge_tolerance_m)
    mids = [0.5 * (p[:-1] + p[1:]) for p in planes]
    cx, cy, cz = np.meshgrid(*mids, indexing="ij")
    occupied = np.zeros(cx.shape, dtype=bool)
    for b_lo, b_hi in zip(lo, hi, strict=True):
        occupied |= (
            (cx > b_lo[0])
            & (cx < b_hi[0])
            & (cy > b_lo[1])
            & (cy < b_hi[1])
            & (cz > b_lo[2])
            & (cz < b_hi[2])
        )
    _require_manifold_edges(occupied, planes)
    padded = np.pad(occupied, 1, constant_values=False)

    vertices: list[NDArray[np.float64]] = []
    faces: list[list[int]] = []
    corners_2d = ((0, 0), (1, 0), (1, 1), (0, 1))
    for axis in range(3):
        b_axis, c_axis = (axis + 1) % 3, (axis + 2) % 3
        for direction in (-1, 1):
            shifted = np.roll(padded, -direction, axis=axis)
            boundary = (padded & ~shifted)[1:-1, 1:-1, 1:-1]
            for idx in np.argwhere(boundary):
                face_coord = planes[axis][idx[axis] + (1 if direction > 0 else 0)]
                quad = []
                for db, dc in corners_2d:
                    v = np.empty(3)
                    v[axis] = face_coord
                    v[b_axis] = planes[b_axis][idx[b_axis] + db]
                    v[c_axis] = planes[c_axis][idx[c_axis] + dc]
                    quad.append(v)
                if direction < 0:
                    quad.reverse()
                base = len(vertices)
                vertices.extend(quad)
                faces.append([base, base + 1, base + 2])
                faces.append([base, base + 2, base + 3])

    mesh = trimesh.Trimesh(vertices=np.array(vertices), faces=np.array(faces), process=True)
    # Every edge of the cell grid carries 0 or 2 boundary faces once the checkerboards are
    # rejected, and _require_distinct_merge_keys keeps distinct vertices apart when trimesh
    # merges them, so no input is known to reach this branch. It mirrors the vertex merge
    # of the trimesh version in use, though; the check stays in case trimesh changes it.
    if not mesh.is_watertight:  # pragma: no cover - safeguard, see the comment above
        raise RuntimeError("box union mesh is not watertight")
    return mesh


def _require_distinct_merge_keys(
    planes: list[NDArray[np.float64]], merge_tolerance_m: float
) -> None:
    """Reject face planes that trimesh's vertex merge would join or cannot represent.

    trimesh (``trimesh.grouping.merge_vertices``) multiplies every coordinate by
    ``10**digits``, with ``digits`` taken from the merge tolerance, rounds it and casts it
    to a 64-bit integer; vertices with equal integers are merged. A value past the int64
    range does not survive the cast, and two distinct planes that round to the same integer
    are joined; either leaves the mesh open.
    """
    import trimesh

    scale = 10.0 ** trimesh.util.decimal_to_digits(merge_tolerance_m)
    int64_limit = float(np.iinfo(np.int64).max)
    names = "xyz"
    for axis, axis_planes in enumerate(planes):
        scaled = axis_planes * scale
        farthest = int(np.argmax(np.abs(scaled)))
        if abs(scaled[farthest]) >= int64_limit:
            distance_text, limit_text = outside_limit_texts(
                abs(axis_planes[farthest]),
                int64_limit / scale,
                side="above",
                value_spec=".3g",
                limit_spec=".3g",
            )
            raise ValueError(
                f"a box face along {names[axis]} lies {distance_text} m from the origin, at or "
                f"beyond the {limit_text} m limit of what the vertex merge of trimesh can "
                f"represent at its tolerance of {merge_tolerance_m:.3g} m; move the boxes closer "
                "to the origin"
            )
        keys = np.round(scaled)
        same = np.flatnonzero(keys[1:] == keys[:-1])
        if same.size:
            i = int(same[0])
            raise ValueError(
                f"box faces along {names[axis]} at {axis_planes[i]!r} m and "
                f"{axis_planes[i + 1]!r} m round to the same point of the vertex merge grid "
                f"of trimesh ({merge_tolerance_m:.3g} m); move them farther apart"
            )


def _require_manifold_edges(occupied: NDArray[np.bool_], planes: list[NDArray[np.float64]]) -> None:
    """Reject a union whose cells meet only along an edge.

    Four cells of the grid share each inner edge. Their boundary faces at the edge number
    0, 2 or 4; there are 4 only when the cells form a checkerboard: occupied on one
    diagonal, empty on the other. An edge on the outside of the grid has at most two
    occupied cells around it and cannot be such an edge.
    """
    names = "xyz"
    for axis in range(3):
        b_axis, c_axis = (axis + 1) % 3, (axis + 2) % 3
        # Cells indexed (along the edge, across it on b, across it on c).
        grid = np.moveaxis(occupied, (axis, b_axis, c_axis), (0, 1, 2))
        checkerboard = (
            (grid[:, :-1, :-1] == grid[:, 1:, 1:])
            & (grid[:, 1:, :-1] == grid[:, :-1, 1:])
            & (grid[:, :-1, :-1] != grid[:, 1:, :-1])
        )
        if checkerboard.any():
            _, i_b, i_c = np.argwhere(checkerboard)[0]
            raise ValueError(
                f"the boxes meet only along an edge parallel to {names[axis]}, at "
                f"{names[b_axis]} = {planes[b_axis][i_b + 1]:.6g} m and "
                f"{names[c_axis]} = {planes[c_axis][i_c + 1]:.6g} m, so their union is not a "
                "closed solid there; make the boxes overlap along that edge or move them apart"
            )


def cube(edge_m: float) -> T0Solid:
    """Cube with edge ``a``: V = a^3, A = 6 a^2, M = a/6, inscribed radius a/2."""
    _require_positive(edge_m=edge_m)
    half = edge_m / 2.0
    mesh = boxes_union_mesh([((-half, -half, -half), (half, half, half))])
    return T0Solid(
        name="cube",
        mesh=_surface(mesh),
        volume_m3=edge_m**3,
        area_m2=6.0 * edge_m**2,
        inscribed_radius_m=half,
        parameters={"edge_m": edge_m},
    )


def plate(thickness_m: float, length_m: float, width_m: float) -> T0Solid:
    """Rectangular plate (box), thickness along z.

    The inscribed radius is half of the smallest of the three dimensions.
    """
    _require_positive(thickness_m=thickness_m, length_m=length_m, width_m=width_m)
    t, length, w = thickness_m, length_m, width_m
    mesh = boxes_union_mesh([((-length / 2, -w / 2, -t / 2), (length / 2, w / 2, t / 2))])
    return T0Solid(
        name="plate",
        mesh=_surface(mesh),
        volume_m3=t * length * w,
        area_m2=2.0 * (length * w + length * t + w * t),
        inscribed_radius_m=min(t, length, w) / 2.0,
        parameters={"thickness_m": t, "length_m": length, "width_m": w},
    )


def _cylinder_mesh(radius_m: float, height_m: float, sections: int) -> trimesh.Trimesh:
    """Closed prism over a regular polygon inscribed in the circle, centered at the origin.

    Built in code, like :func:`boxes_union_mesh`: ``trimesh.creation.cylinder`` drops every
    triangle whose area in square meters is below its merge tolerance (a length, 1e-8), so
    with 256 sides it returned a cylinder without caps for radii below about 0.9 mm, and
    without side faces either below about 0.45 mm for a height of four radii (issue #239).
    The vertices are the bottom and top centers and the polygon corners at angles
    ``2 pi k / n`` from the x axis; each cap is a fan around its center and each side a
    quad split along the same diagonal as trimesh splits it, so the solid is the one
    trimesh builds for larger radii.
    """
    n = sections
    half = height_m / 2.0
    theta = np.linspace(0.0, 2.0 * np.pi, n + 1)[:-1]
    ring = np.column_stack([np.cos(theta) * radius_m, np.sin(theta) * radius_m])
    vertices = np.vstack(
        [
            [[0.0, 0.0, -half], [0.0, 0.0, half]],
            np.column_stack([ring, np.full(n, -half)]),
            np.column_stack([ring, np.full(n, half)]),
        ]
    )
    k = np.arange(n)
    nxt = (k + 1) % n
    bottom, bottom_next = 2 + k, 2 + nxt
    top, top_next = 2 + n + k, 2 + n + nxt
    faces = np.vstack(
        [
            np.column_stack([np.zeros(n, dtype=np.int64), bottom_next, bottom]),
            np.column_stack([np.ones(n, dtype=np.int64), top, top_next]),
            np.column_stack([bottom, bottom_next, top]),
            np.column_stack([top, bottom_next, top_next]),
        ]
    )
    import trimesh

    mesh = trimesh.Trimesh(vertices=vertices, faces=faces, process=False)
    if not mesh.is_watertight:  # pragma: no cover - guarded by construction
        raise RuntimeError("cylinder mesh is not watertight")
    return mesh


def cylinder(radius_m: float, height_m: float, sections: int = 256) -> T0Solid:
    """Solid cylinder along z.

    The analytic values describe the ideal cylinder. The mesh is a prism over a regular
    polygon with ``sections`` sides inscribed in the circle, so its volume is smaller by a
    factor ``sin(2 pi / n) / (2 pi / n)`` (about 0.01 % for the default 256 sides).
    The inscribed radius is ``min(r, h / 2)``.
    """
    _require_positive(radius_m=radius_m, height_m=height_m)
    if sections < 3:
        raise ValueError("sections must be at least 3")
    r, h = radius_m, height_m
    mesh = _cylinder_mesh(r, h, sections)
    return T0Solid(
        name="cylinder",
        mesh=_surface(mesh),
        volume_m3=math.pi * r**2 * h,
        area_m2=2.0 * math.pi * r**2 + 2.0 * math.pi * r * h,
        inscribed_radius_m=min(r, h / 2.0),
        parameters={"radius_m": r, "height_m": h},
    )


def sphere(radius_m: float, subdivisions: int = 4) -> T0Solid:
    """Sphere: V = 4/3 pi r^3, A = 4 pi r^2, M = r/3, inscribed radius r.

    The mesh is an icosphere with vertices on the sphere, so it lies slightly inside the
    ideal sphere; more ``subdivisions`` bring it closer. With 0 subdivisions it is the
    icosahedron of 20 faces; each subdivision splits every face into four.

    Raises:
        ValueError: ``radius_m`` is not a positive finite length, or ``subdivisions`` is
            not a non-negative integer (a ``bool`` is not accepted as one).
    """
    _require_positive(radius_m=radius_m)
    if (
        isinstance(subdivisions, bool)
        or not isinstance(subdivisions, (int, np.integer))
        or subdivisions < 0
    ):
        raise ValueError(f"subdivisions must be a non-negative integer, got {subdivisions!r}")
    r = radius_m
    import trimesh

    mesh = trimesh.creation.icosphere(subdivisions=subdivisions, radius=r)
    return T0Solid(
        name="sphere",
        mesh=_surface(mesh),
        volume_m3=4.0 / 3.0 * math.pi * r**3,
        area_m2=4.0 * math.pi * r**2,
        inscribed_radius_m=r,
        parameters={"radius_m": r},
    )


def _prism_properties(
    section_area_m2: float, section_perimeter_m: float, depth_m: float
) -> tuple[float, float]:
    """Volume and surface area of a straight prism over a planar section."""
    volume = section_area_m2 * depth_m
    area = 2.0 * section_area_m2 + section_perimeter_m * depth_m
    return volume, area


def l_junction(thickness_m: float, leg_m: float, depth_m: float) -> T0Solid:
    """L junction: two plates of thickness ``t`` meeting at a right-angle corner.

    The cross-section lies in the xy plane with the outer corner at the origin; each leg
    has outer length ``leg_m`` (measured from the outer corner). The section is
    extruded along z by ``depth_m``.
    """
    _require_positive(thickness_m=thickness_m, leg_m=leg_m, depth_m=depth_m)
    t, leg, d = thickness_m, leg_m, depth_m
    if leg <= t:
        raise ValueError("leg_m must be greater than thickness_m")
    mesh = boxes_union_mesh([((0.0, 0.0, 0.0), (leg, t, d)), ((0.0, 0.0, 0.0), (t, leg, d))])
    section_area = 2.0 * leg * t - t**2
    # The L section is orthogonally convex, so its perimeter equals that of its
    # leg x leg bounding square.
    volume, area = _prism_properties(section_area, 4.0 * leg, d)
    r_section = (2.0 - math.sqrt(2.0)) * t
    # The corner circle needs room along each leg: leg >= 2 r_section. Shorter legs
    # change the shape of the largest circle; no closed form is given for them.
    inscribed = min(r_section, d / 2.0) if leg >= 2.0 * r_section else None
    return T0Solid(
        name="l_junction",
        mesh=_surface(mesh),
        volume_m3=volume,
        area_m2=area,
        inscribed_radius_m=inscribed,
        parameters={"thickness_m": t, "leg_m": leg, "depth_m": d},
    )


def t_junction(
    thickness_m: float, flange_width_m: float, web_height_m: float, depth_m: float
) -> T0Solid:
    """T junction: a web plate meeting the middle of a flange plate at a right angle.

    Both plates have thickness ``t``. The flange spans ``flange_width_m`` along x with its
    outer face at y = 0; the web stands on the inner flange face and has height
    ``web_height_m`` (measured from that face). The section is extruded along z by
    ``depth_m``.
    """
    _require_positive(
        thickness_m=thickness_m,
        flange_width_m=flange_width_m,
        web_height_m=web_height_m,
        depth_m=depth_m,
    )
    t, w, h, d = thickness_m, flange_width_m, web_height_m, depth_m
    if w <= t:
        raise ValueError("flange_width_m must be greater than thickness_m")
    mesh = boxes_union_mesh(
        [((-w / 2, 0.0, 0.0), (w / 2, t, d)), ((-t / 2, t, 0.0), (t / 2, t + h, d))]
    )
    section_area = w * t + h * t
    # The T section is orthogonally convex: perimeter of its w x (t + h) bounding box.
    volume, area = _prism_properties(section_area, 2.0 * (w + t + h), d)
    r_section = 5.0 * t / 8.0
    # The circle is centered at (0, 5t/8) and reaches x = +-5t/8 and y = 5t/4.
    fits = w / 2.0 >= r_section and t + h >= 2.0 * r_section
    inscribed = min(r_section, d / 2.0) if fits else None
    return T0Solid(
        name="t_junction",
        mesh=_surface(mesh),
        volume_m3=volume,
        area_m2=area,
        inscribed_radius_m=inscribed,
        parameters={"thickness_m": t, "flange_width_m": w, "web_height_m": h, "depth_m": d},
    )


def x_junction(thickness_m: float, span_m: float, depth_m: float) -> T0Solid:
    """X junction: two plates of thickness ``t`` crossing at right angles at their middles.

    Each plate spans ``span_m`` in the xy plane, centered at the origin. The section is
    extruded along z by ``depth_m``.
    """
    _require_positive(thickness_m=thickness_m, span_m=span_m, depth_m=depth_m)
    t, s, d = thickness_m, span_m, depth_m
    if s <= t:
        raise ValueError("span_m must be greater than thickness_m")
    mesh = boxes_union_mesh(
        [((-s / 2, -t / 2, 0.0), (s / 2, t / 2, d)), ((-t / 2, -s / 2, 0.0), (t / 2, s / 2, d))]
    )
    section_area = 2.0 * s * t - t**2
    # The X section is orthogonally convex: perimeter of its s x s bounding square.
    volume, area = _prism_properties(section_area, 4.0 * s, d)
    r_section = t / math.sqrt(2.0)
    inscribed = min(r_section, d / 2.0) if s / 2.0 >= r_section else None
    return T0Solid(
        name="x_junction",
        mesh=_surface(mesh),
        volume_m3=volume,
        area_m2=area,
        inscribed_radius_m=inscribed,
        parameters={"thickness_m": t, "span_m": s, "depth_m": d},
    )
