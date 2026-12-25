"""Metamorphic audit of the calculations (a study, not a test).

A metamorphic check needs no reference value: it changes the input in a way whose effect on the
result follows from the equations, and compares the two results. Every casting and every number here
is fictitious.

``uv run python tools/audit_metamorphic.py KIND [NAME ...]``, with one of the kinds of ``CHECKS``,
prints one line for each check: the largest deviation from what must hold, and ``FAIL`` when it is
above the tolerance. The tolerances were written before the first run.

What must hold, and how exactly
-------------------------------

``exact``: a scale factor that is a power of 2 only changes the exponent of a floating-point
number, and the corners of the castings are multiples of 2**-20 m, so a shift by a multiple of it is
exact too. The results must then agree in every bit. A deviation shows an absolute tolerance or a
hidden length.

``rounding``: where the input itself is rounded, or numbers are added in another order, the results
must agree within 1e-9 relative. Changed after the first run: 2e-7 for radii, prominences and
necks, because the distance field is documented as single precision (``edt_field``), which was
missed at first.

Geometry (voxel edge scaled with the casting):

* scale by s: inscribed radii, necks, prominences and moduli go with s, areas with s**2, volumes
  with s**3; masks and zones stay. Exact for s = 2 and 1/1024, rounding for s = 1.7 and 0.3.
* with the automatic voxel edge (``geometry-auto``), which must follow the casting, and with one
  that does not fit the walls (``geometry-offgrid``), the same holds as with a fitting one;
* shift by whole voxels or by a fraction: nothing changes, because the grid starts at the bounding
  box. Exact for shifts that are exact in floating point, else rounding.
* turn by 90 degrees, mirror: the mask turns with the casting, exactly. Volumes, areas and the
  sorted radii within rounding. Zones too, but a voxel that is equally near to two zones may change
  sides: such voxels are counted and are no failure by themselves.
* order of triangles and of bodies: the same solid, so mask and radii are exact and sums within
  rounding.
* every triangle split in 4: the same surface. Mask exact, everything else within rounding.

Unit: a casting written in mm, cm, m and inch is the same one. STL holds single precision, so the
results must agree within 1e-5 relative (about 100 roundings of 6e-8), with the same mask.

Grid: a grid moved by a part of a voxel is another sampling of the same solid. The documented bounds
must hold: an inscribed radius is never above the true one and at most half a voxel diagonal
below it, and the volume from exact fractions and the surface area stay within 1e-6.

Gating (all lengths, also the levels, times s; densities, mu and g kept; masses go with s**3):

* effective heads go with s; the velocity sqrt(2 g H) and so the ingate velocity go with s**(1/2);
* choke = m / (rho mu tau sqrt(2 g H)): with an entered pour time kept, it goes with s**(5/2) and
  the flow with s**3; with tau = c sqrt(m) and c kept, tau goes with s**(3/2), the choke with s and
  the flow with s**(3/2); with tau times s**(1/2) all areas go with s**2 (Froude);
* g times 4 halves the choke and doubles the velocities. Both densities times 2 change no area,
  flow or velocity with an entered pour time;
* a turn or mirror of casting, ingates and up together, and a shift with the levels, change nothing.
  All within rounding; the scale factors 4 and 1/4 make even the roots exact in principle.

Solidification (voxel edge, sand and casting times s; contact coefficient h):

* s with h / s: all times go with s**2. With s = 2 every number of the scheme only changes its
  exponent, so exact; rounding for s = 1.7. With a contact resistance of practically zero
  (h = 1e12) h need not be scaled: within 1e-6.
* conductivities and h times c: times go with 1/c. Specific and latent heat times c: times go with
  c. Both exact for c = 2.
* turn, mirror, shift: the field of times turns with the casting. The fluxes are added in another
  order, so within rounding (1e-9; exact for a shift).
* half and quarter against whole, cut at planes of symmetry on voxel faces: the times of the cells
  that both have agree within rounding, with the time step of the whole. Changed after the first
  run: the step has to be given, and the warnings may differ, because the checks of the grid take
  half a wall for its thickness. ``docs/solidification-workflow.md`` ("Half a casting") says both.

What was found on main f322ab9
------------------------------

No defect. These lines still say ``FAIL``; each has a known cause and is left visible:

* A voxel center on a face counts as inside on the lower side and as outside on the upper side
  (:mod:`mrfoundry.mesh.voxelization`), so a mirrored casting can lose or gain that layer. All
  voxels that differ after a turn or mirror lie within 1e-13 voxels of a face. After the shift by
  0.1, 0.7, -0.3 m they lie within 0.002 voxels, inside the coordinate band. ``wedge`` in ``solid``
  fails for this reason only: its last time differs by up to 0.6 %.
* The largest effect is on ``two_bodies`` with its automatic voxel edge: 8 % more voxels and a last
  solidification time 6.8 % longer after mirroring. The cause is issue #2480 (inner walls do not
  fit the automatic grid).
* Deviations of 1e-16 to 5e-15 after an exact shift, when the voxel edge is no power of 2: the last
  digit of the voxel edge. 5.5e-9 for the volume of ``ring``: the coordinate band.
* ``blocks``, every triangle in 4: the zone moduli differ by 0.2 %. The surface at the border of two
  zones is shared out by samples, which follow the triangles; the sum of the areas stays.
* ``wedge``, voxel edge that does not fit: the warning ``hidden_section_thickness_m`` comes and goes
  with the triangles. It needs more than 1 % of about 500 surface samples, and that share moves
  between 0 and 1.8 %.
"""

from __future__ import annotations

import math
import sys
import tempfile
import tomllib
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field, replace
from functools import cache
from pathlib import Path
from typing import Any, Literal

import numpy as np
import trimesh

from mrfoundry.analysis.distance_analysis import analyze_distance_field
from mrfoundry.core.materials import ResolvedMaterial, load_materials
from mrfoundry.geometry import SurfaceMesh
from mrfoundry.geometry.model_readers import ReaderRegistry, StlReader
from mrfoundry.geometry.t0 import boxes_union_mesh
from mrfoundry.mesh.alignment import Alignment, ReferencePlane
from mrfoundry.mesh.generate import generate_voxel_grid
from mrfoundry.solid import OuterConditions, RunSettings, Side, SymmetryPlane
from mrfoundry.workflow import (
    FilterInput,
    GatingInputs,
    GatingRatioInput,
    IngateInput,
    LossCoefficientInput,
    ManualPourTime,
    SolidificationInputs,
    SourcedValue,
    SqrtMassPourTime,
    VelocityLimitInput,
    analyze_casting_model,
    analyze_hot_spots,
    calculate_gating,
    import_casting_model,
    run_solidification,
)

EXACT = 0.0
ROUNDING = 1e-9
FIELD_ROUNDING = 2e-7
U = 2.0**-8
"""Voxel edge of the castings, about 3.9 mm. Their boxes are whole numbers of it."""

AXES: tuple[Literal["x", "y", "z"], ...] = ("x", "y", "z")
Array = np.ndarray[Any, np.dtype[Any]]
Box = tuple[tuple[int, int, int], tuple[int, int, int]]

# ---------------------------------------------------------------------------
# Castings
# ---------------------------------------------------------------------------

BOXES: dict[str, list[Box]] = {
    "cube": [((-6, -6, 0), (6, 6, 12))],
    "plate": [((-12, -10, 0), (12, 10, 4))],
    "bar": [((-14, -4, 0), (14, 4, 8))],
    "l": [((0, 0, 0), (20, 8, 6)), ((0, 0, 0), (6, 8, 20))],
    "t": [((-12, -5, 0), (12, 5, 6)), ((-3, -5, 0), (3, 5, 18))],
    "x": [((-12, -3, 0), (12, 3, 10)), ((-3, -12, 0), (3, 12, 10))],
    "star": [((-11, -3, 8), (11, 3, 14)), ((-3, -11, 8), (3, 11, 14)), ((-3, -3, 0), (3, 3, 22))],
    "dumbbell": [((-16, -6, 0), (-4, 6, 12)), ((4, -6, 0), (16, 6, 12)), ((-4, -2, 4), (4, 2, 8))],
    "blocks": [
        ((0, 0, 0), (12, 12, 12)),
        ((12, 4, 4), (18, 8, 8)),
        ((18, 1, 1), (28, 11, 11)),
        ((28, 4, 4), (32, 8, 8)),
        ((32, 2, 2), (40, 10, 10)),
    ],
    "steps": [((0, 0, 0), (10, 10, 4)), ((10, 0, 0), (20, 10, 8)), ((20, 0, 0), (30, 10, 14))],
    "u": [((-10, -5, 0), (10, 5, 5)), ((-10, -5, 0), (-5, 5, 16)), ((5, -5, 0), (10, 5, 16))],
    "frame": [
        ((-12, -12, 0), (12, -6, 6)),
        ((-12, 6, 0), (12, 12, 6)),
        ((-12, -12, 0), (-6, 12, 6)),
        ((6, -12, 0), (12, 12, 6)),
    ],
    "table": [((-12, -8, 12), (12, 8, 18))]
    + [((x, y, 0), (x + 5, y + 5, 12)) for x in (-12, 7) for y in (-8, 3)],
}

SYMMETRIC_XY = ("cube", "plate", "bar", "t", "x", "star", "dumbbell", "u", "frame", "table")
"""Castings with planes of symmetry x = 0 and y = 0 on voxel faces."""


def _dyadic(vertices: Array) -> Array:
    return np.round(np.asarray(vertices, dtype=np.float64) * 2**20) / 2**20


def _mesh(source: trimesh.Trimesh) -> SurfaceMesh:
    return SurfaceMesh.from_arrays(_dyadic(source.vertices), np.asarray(source.faces))


def _box_mesh(boxes: Sequence[Box]) -> SurfaceMesh:
    scaled = [(tuple(U * v for v in low), tuple(U * v for v in high)) for low, high in boxes]
    return _mesh(boxes_union_mesh(scaled))  # type: ignore[arg-type]


def _joined(*meshes: SurfaceMesh) -> SurfaceMesh:
    offset, vertices, faces = 0, [], []
    for mesh in meshes:
        vertices.append(mesh.vertices_m)
        faces.append(mesh.faces + offset)
        offset += len(mesh.vertices_m)
    return SurfaceMesh.from_arrays(np.vstack(vertices), np.vstack(faces))


def _inside_out(mesh: SurfaceMesh) -> SurfaceMesh:
    return SurfaceMesh.from_arrays(mesh.vertices_m, mesh.faces[:, ::-1])


@cache
def castings() -> dict[str, SurfaceMesh]:
    """Eighteen fictitious castings and more: 13 of boxes, the rest curved, oblique or in parts."""
    wedge = np.array(
        [(0, 0, 0), (22, 0, 0), (0, 14, 0), (22, 14, 0), (3, 2, 16), (9, 2, 16), (3, 9, 11)]
    )
    cone = trimesh.creation.cylinder(8 * U, 16 * U, sections=48)
    vertices = cone.vertices.copy()
    vertices[:, :2] *= 1.0 - 0.5 * (vertices[:, 2:] + 8 * U) / (16 * U)
    one, two = [((0, 0, 0), (10, 10, 10))], [((14, 0, 0), (22, 8, 12))]
    outer, cavity = [((-10, -8, 0), (10, 8, 14))], [((-5, -3, 4), (5, 3, 9))]
    return {
        **{name: _box_mesh(boxes) for name, boxes in BOXES.items()},
        "cylinder": _mesh(trimesh.creation.cylinder(8 * U, 18 * U, sections=64)),
        "sphere": _mesh(trimesh.creation.icosphere(subdivisions=3, radius=9 * U)),
        "ring": _mesh(trimesh.creation.annulus(6 * U, 13 * U, 8 * U, sections=64)),
        "cone": _mesh(trimesh.Trimesh(vertices, cone.faces, process=False)),
        "wedge": _mesh(trimesh.convex.convex_hull(wedge * U)),
        "two_bodies": _joined(_box_mesh(one), _box_mesh(two)),
        "cavity": _joined(_box_mesh(outer), _inside_out(_box_mesh(cavity))),
    }


# ---------------------------------------------------------------------------
# Changes of the input
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Turn:
    """A turn or mirror: new axis i is old axis ``axes[i]``, times ``signs[i]``."""

    axes: tuple[int, int, int] = (0, 1, 2)
    signs: tuple[int, int, int] = (1, 1, 1)

    def points(self, points: Array) -> Array:
        return np.asarray(points)[..., list(self.axes)] * np.array(self.signs, dtype=np.float64)

    def grid(self, values: Array) -> Array:
        turned = np.transpose(values, self.axes)
        flips = [axis for axis, sign in enumerate(self.signs) if sign < 0]
        return np.flip(turned, tuple(flips)) if flips else turned

    def mesh(self, mesh: SurfaceMesh) -> SurfaceMesh:
        matrix = np.zeros((3, 3))
        matrix[range(3), self.axes] = self.signs
        faces = mesh.faces if np.linalg.det(matrix) > 0 else mesh.faces[:, ::-1]
        return SurfaceMesh.from_arrays(self.points(mesh.vertices_m), faces)


TURNS = {
    "mirror x": Turn(signs=(-1, 1, 1)),
    "mirror y": Turn(signs=(1, -1, 1)),
    "mirror z": Turn(signs=(1, 1, -1)),
    "turn about x": Turn((0, 2, 1), (1, -1, 1)),
    "turn about y": Turn((2, 1, 0), (1, 1, -1)),
    "turn about z": Turn((1, 0, 2), (-1, 1, 1)),
}


def _moved(
    mesh: SurfaceMesh, *, scale: float = 1.0, shift: Sequence[float] | Array = (0, 0, 0)
) -> Any:
    return SurfaceMesh.from_arrays(mesh.vertices_m * scale + np.array(shift), mesh.faces)


def _split(mesh: SurfaceMesh) -> SurfaceMesh:
    vertices, faces = trimesh.remesh.subdivide(mesh.vertices_m, mesh.faces)  # type: ignore[no-untyped-call]
    return SurfaceMesh.from_arrays(vertices, faces)


def _shuffled(mesh: SurfaceMesh) -> SurfaceMesh:
    rng = np.random.default_rng(7)
    faces = mesh.faces[rng.permutation(len(mesh.faces))]
    rolled = np.array([np.roll(face, rng.integers(3)) for face in faces])
    return SurfaceMesh.from_arrays(mesh.vertices_m, rolled)


def _bodies_reversed(mesh: SurfaceMesh) -> SurfaceMesh:
    order = np.arange(len(mesh.vertices_m))[::-1]
    return SurfaceMesh.from_arrays(mesh.vertices_m[::-1], order[mesh.faces][::-1])


# ---------------------------------------------------------------------------
# Reporting
# ---------------------------------------------------------------------------


@dataclass
class Report:
    """Largest deviation of every check of one comparison."""

    where: str
    failures: int = 0
    worst: dict[str, tuple[float, float]] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    def same(self, name: str, got: Any, expected: Any, tolerance: float) -> None:
        got, expected = np.asarray(got, dtype=float), np.asarray(expected, dtype=float)
        if got.shape != expected.shape:
            deviation = math.inf
            self.notes.append(f"{name}: shape {got.shape} instead of {expected.shape}")
        elif got.size == 0:
            deviation = 0.0
        else:
            unknown = np.isnan(expected)
            if not np.array_equal(np.isnan(got), unknown):
                deviation = math.inf
            else:
                error = np.abs(got - expected)[~unknown]
                size = np.abs(expected)[~unknown]
                largest = size.max(initial=0.0)
                deviation = float(error.max(initial=0.0) / largest) if largest > 0 else 0.0
                if largest == 0 and error.max(initial=0.0) > 0:
                    deviation = math.inf
        self.worst[name] = (deviation, tolerance)
        self.failures += deviation > tolerance

    def equal(self, name: str, got: Any, expected: Any) -> None:
        self.worst[name] = (0.0 if got == expected else math.inf, EXACT)
        if got != expected:
            self.failures += 1
            self.notes.append(f"{name}: {got} instead of {expected}")

    def print(self) -> int:
        failed = {name: pair for name, pair in self.worst.items() if pair[0] > pair[1]}
        largest = max((pair[0] for pair in self.worst.values()), default=0.0)
        text = f"{'FAIL' if failed else 'ok  '} {self.where}: "
        text += ", ".join(f"{n} {d:.2e} (allowed {t:.0e})" for n, (d, t) in failed.items()) or (
            f"largest deviation {largest:.1e}"
        )
        print(text, flush=True)
        for note in self.notes:
            print(f"       {note[:400]}", flush=True)
        return self.failures


# ---------------------------------------------------------------------------
# Geometry: modulus, inscribed radii, zones, necks
# ---------------------------------------------------------------------------


def _analyze(mesh: SurfaceMesh, spacing_m: float | None) -> tuple[Any, Any]:
    whole = analyze_casting_model(mesh, spacing_m)
    return whole, analyze_hot_spots(whole, mesh)


def _codes(warnings: Any) -> list[tuple[str, str]]:
    return sorted((str(w.code), w.quantity) for w in warnings)


def _compare_geometry(
    report: Report,
    base: tuple[Any, Any],
    other: tuple[Any, Any],
    *,
    s: float = 1.0,
    turn: Turn | None = None,
    radius_tolerance: float,
    sum_tolerance: float,
) -> None:
    turn = turn or Turn()
    (whole, zones), (whole2, zones2) = base, other
    grid, grid2 = whole.analysis.field.grid, whole2.analysis.field.grid
    mask = turn.grid(grid.mask)
    report.equal("shape of the grid", grid2.mask.shape, mask.shape)
    if grid2.mask.shape != mask.shape:
        return
    report.equal("voxels that differ", int(np.count_nonzero(grid2.mask != mask)), 0)
    report.same("modulus", whole2.modulus.modulus_m, s * whole.modulus.modulus_m, sum_tolerance)
    report.same("volume", zones2.voxel_volume_m3, s**3 * zones.voxel_volume_m3, sum_tolerance)
    report.equal("number of zones", len(zones2.zones), len(zones.zones))
    report.equal("warnings", _codes(zones2.warnings), _codes(zones.warnings))
    report.equal("warnings of the modulus", _codes(whole2.warnings), _codes(whole.warnings))
    if len(zones2.zones) != len(zones.zones):
        return
    if radius_tolerance == ROUNDING:
        radius_tolerance = FIELD_ROUNDING

    def values(analysis: Any, name: str) -> list[float]:
        numbers = [getattr(zone, name) for zone in analysis.zones]
        return sorted(math.nan if v is None else v for v in numbers)

    for name, power in (("inscribed_radius_m", 1), ("prominence_m", 1)):
        expected = s**power * np.array(values(zones, name))
        report.same(name, values(zones2, name), expected, radius_tolerance)
    necks = [np.array(sorted(n.neck_radius_m for n in z.necks)) for z in (zones, zones2)]
    report.same("necks", necks[1], s * necks[0], radius_tolerance)

    labels, labels2 = turn.grid(zones.hot_spots.zones), zones2.hot_spots.zones
    pairs = np.unique(np.stack([labels.ravel(), labels2.ravel()]), axis=1, return_counts=True)
    moved = labels.size - sum(
        int(pairs[1][pairs[0][0] == zone].max()) for zone in np.unique(labels)
    )
    if moved:
        share = moved / np.count_nonzero(labels)
        report.notes.append(f"{moved} voxels ({share:.1%}) belong to another zone")
        for name in ("volume_m3", "modulus_m", "cooling_area_m2"):
            power = {"volume_m3": 3, "modulus_m": 1, "cooling_area_m2": 2}[name]
            old, new = s**power * np.array(values(zones, name)), np.array(values(zones2, name))
            change = float(np.nanmax(np.abs(new - old) / np.abs(old)))
            report.notes.append(f"{name} of a zone changes by up to {change:.2%}")
        return
    for name, power in (("volume_m3", 3), ("modulus_m", 1), ("cooling_area_m2", 2)):
        expected = s**power * np.array(values(zones, name))
        report.same(f"{name} of the zones", values(zones2, name), expected, sum_tolerance)


def geometry(name: str, voxel_m: float | None = U) -> Iterator[Report]:
    mesh = castings()[name]
    base = _analyze(mesh, voxel_m)

    def check(label: str, changed: SurfaceMesh, radius: float, total: float, **how: Any) -> Report:
        report = Report(f"{name}, {label}")
        spacing = None if voxel_m is None else voxel_m * how.get("s", 1.0)
        _compare_geometry(
            report,
            base,
            _analyze(changed, spacing),
            radius_tolerance=radius,
            sum_tolerance=total,
            **how,
        )
        return report

    for s, tolerance in ((2.0, EXACT), (2.0**-10, EXACT), (1.7, ROUNDING), (0.3, ROUNDING)):
        yield check(f"scale {s:g}", _moved(mesh, scale=s), tolerance, tolerance, s=s)
    voxels = (17 * U, -5 * U, 3 * U)
    part = (0.3125 * U, 7.625 * U, -0.0625 * U)
    yield check("shift by whole voxels", _moved(mesh, shift=voxels), EXACT, EXACT)
    yield check("shift by part of a voxel", _moved(mesh, shift=part), EXACT, EXACT)
    yield check("shift 0.1, 0.7, -0.3 m", _moved(mesh, shift=(0.1, 0.7, -0.3)), ROUNDING, ROUNDING)
    for label, turn in TURNS.items():
        yield check(label, turn.mesh(mesh), ROUNDING, ROUNDING, turn=turn)
    yield check("triangles in another order", _shuffled(mesh), EXACT, ROUNDING)
    yield check("vertices and bodies reversed", _bodies_reversed(mesh), EXACT, ROUNDING)
    yield check("every triangle in 4", _split(mesh), ROUNDING, ROUNDING)


def unit(name: str) -> Iterator[Report]:
    mesh = castings()[name]
    readers = ReaderRegistry([StlReader()])
    results = {}
    with tempfile.TemporaryDirectory() as folder:
        for unit_name, size_m in (("m", 1.0), ("cm", 0.01), ("mm", 0.001), ("in", 0.0254)):
            path = Path(folder) / f"{unit_name}.stl"
            trimesh.Trimesh(mesh.vertices_m / size_m, mesh.faces, process=False).export(path)
            imported = import_casting_model(path, unit_name, registry=readers)
            results[unit_name] = _analyze(imported.mesh, U)
    base = _analyze(mesh, U)
    for unit_name, result in results.items():
        report = Report(f"{name}, STL in {unit_name}")
        _compare_geometry(report, base, result, radius_tolerance=1e-5, sum_tolerance=1e-5)
        yield report


def grid(name: str) -> Iterator[Report]:
    """The grid moved against the casting by parts of a voxel."""
    mesh = castings()[name]
    fine = max(z.inscribed_radius_m for z in _analyze(mesh, U / 4)[1].zones)
    slack = 0.5 * math.sqrt(3.0) * U / 4
    low = mesh.bounds_m[0]
    volume = area = None
    for step in ((0.0, 0.0, 0.0), (0.25, 0.5, 0.75), (0.5, 0.5, 0.5), (0.1, 0.2, 0.3)):
        planes = [
            ReferencePlane(name=axis, axis=axis, coordinate_m=float(low[i] + step[i] * U))
            for i, axis in enumerate(AXES)
        ]
        generated = generate_voxel_grid(mesh, U, alignment=Alignment.reference_planes(*planes))
        field_ = analyze_distance_field(generated, grid_generation_s=0.0).field
        zones = analyze_hot_spots(field_, mesh)
        report = Report(f"{name}, grid moved by {step} voxels")
        radius = max(z.inscribed_radius_m for z in zones.zones)
        half = 0.5 * math.sqrt(3.0) * U
        report.equal("radius above the true one", radius > fine + slack, False)
        report.equal("radius too low", radius < fine - half, False)
        total_area = math.fsum(z.cooling_area_m2 for z in zones.zones)
        if volume is None:
            volume, area = zones.voxel_volume_m3, total_area
        report.same("volume", zones.voxel_volume_m3, volume, 1e-6)
        report.same("cooling area", total_area, area, 1e-6)
        report.notes.append(f"zones {len(zones.zones)}, radius {radius / U:.3f} voxels")
        yield report


# ---------------------------------------------------------------------------
# Gating
# ---------------------------------------------------------------------------


def _value(value: float) -> SourcedValue:
    return SourcedValue(value, ("Fictitious2000",))


def _gating_inputs(mesh: SurfaceMesh, *, manual: bool, s: float = 1.0) -> GatingInputs:
    """Fictitious inputs; ``mesh`` is not scaled yet, ``s`` scales every length and mass."""
    (low, high) = mesh.bounds_m
    height = high[2] - low[2]
    bottom = mesh.vertices_m[np.argmin(mesh.vertices_m[:, 2])]
    middle = mesh.vertices_m[np.argmin(np.abs(mesh.vertices_m[:, 2] - low[2] - height / 2))]
    return GatingInputs(
        gate_level_m=float(low[2] + 0.25 * height) * s,
        metal_level_m=float(high[2] + 0.75 * height) * s,
        density_liquid_kg_per_m3=_value(7000.0),
        density_solid_kg_per_m3=_value(7500.0),
        gating_mass_kg=0.5 * s**3,
        loss_coefficient=LossCoefficientInput(
            value=0.5, source_keys=("Fictitious2000",), effective_head_method="fill_profile"
        ),
        gravity_m_per_s2=_value(9.8),
        mold_class="sand",
        pour_time=(
            ManualPourTime(pour_time_s=4.0)
            if manual
            else SqrtMassPourTime(coefficient_s_per_sqrt_kg=_value(1.5), mass_basis="gross_poured")
        ),
        gating_ratio=GatingRatioInput(
            ratio=(1.0, 2.0, 3.0), system_type="unpressurized", source_keys=("Fictitious2000",)
        ),
        velocity_limit=VelocityLimitInput(velocity_limit_m_per_s=_value(0.5), verified=True),
        ingates=[
            IngateInput(tuple(float(s * v) for v in point))  # type: ignore[arg-type]
            for point in (bottom, middle)
        ],
        riser_volumes_m3=(1e-4 * s**3,),
        filters=FilterInput(count=1, filter_to_choke_ratio=_value(3.0)),
    )


def _gating_values(
    mesh: SurfaceMesh, up: Sequence[float] | Array, inputs: GatingInputs
) -> dict[str, Any]:
    result = calculate_gating(mesh, up, inputs)
    value, sizing = result.value, result.value.sizing
    assert sizing is not None
    assert sizing.velocities is not None
    assert sizing.filters is not None
    return {
        "effective head": value.fill_head.effective_head_m,
        "literature head": value.literature_effective_head_m,
        "peak flow ratio": value.fill_head.peak_to_mean_flow_ratio,
        "filled share": value.fill_head.filled_volume_fraction,
        "mass": value.masses.gross_poured_mass_kg,
        "pour time": sizing.pour_time_s,
        "choke": sizing.choke_area_m2,
        "ingate area": sizing.areas.ingate_total_m2,
        "filter area": sizing.filters.required_m2,
        "flow": sizing.flow_m3_per_s,
        "velocities": [i.velocity_m_per_s for i in sizing.velocities.ingates],
        "ingate levels": [i.level_above_gate_m for i in value.ingates],
        "warnings": sorted(
            (str(w.code), w.quantity)
            for w in result.warnings
            if "ingate_velocity" not in w.quantity
        ),
    }


def _compare_gating(
    label: str, base: dict[str, Any], other: dict[str, Any], factors: dict[str, float]
) -> Report:
    report = Report(label)
    for name, value in base.items():
        if name == "warnings":
            report.equal(name, other[name], value)
        else:
            expected = factors.get(name, 1.0) * np.asarray(value)
            report.same(name, other[name], expected, ROUNDING)
    return report


def gating(name: str) -> Iterator[Report]:
    mesh, up = castings()[name], (0.0, 0.0, 1.0)
    for manual in (True, False):
        inputs = _gating_inputs(mesh, manual=manual)
        base = _gating_values(mesh, up, inputs)
        method = "entered pour time" if manual else "pour time from the mass"
        for s in (4.0, 0.25, 1.7, 0.03):
            tau = 1.0 if manual else s**1.5
            law = {
                "effective head": s,
                "literature head": s,
                "ingate levels": s,
                "mass": s**3,
                "pour time": tau,
                "flow": s**3 / tau,
                "velocities": s**0.5,
                **dict.fromkeys(("choke", "ingate area", "filter area"), s**2.5 / tau),
            }
            scaled = _gating_inputs(mesh, manual=manual, s=s)
            got = _gating_values(_moved(mesh, scale=s), up, scaled)
            yield _compare_gating(f"{name}, {method}, scale {s:g}", base, got, law)
            if manual:
                froude = replace(scaled, pour_time=ManualPourTime(pour_time_s=4.0 * s**0.5))
                got = _gating_values(_moved(mesh, scale=s), up, froude)
                law |= {"pour time": s**0.5, "flow": s**2.5}
                law |= dict.fromkeys(("choke", "ingate area", "filter area"), s**2)
                yield _compare_gating(f"{name}, Froude, scale {s:g}", base, got, law)
        got = _gating_values(mesh, up, replace(inputs, gravity_m_per_s2=_value(4 * 9.8)))
        areas = dict.fromkeys(("choke", "ingate area", "filter area"), 0.5)
        yield _compare_gating(f"{name}, {method}, g x 4", base, got, {**areas, "velocities": 2.0})
        if manual:
            heavy = replace(
                inputs,
                density_liquid_kg_per_m3=_value(14000.0),
                density_solid_kg_per_m3=_value(15000.0),
                gating_mass_kg=1.0,
            )
            got = _gating_values(mesh, up, heavy)
            yield _compare_gating(f"{name}, densities x 2", base, got, {"mass": 2.0})
        shift = np.array((0.1, 0.7, -0.3))
        moved = replace(
            inputs,
            gate_level_m=inputs.gate_level_m + shift[2],
            metal_level_m=inputs.metal_level_m + shift[2],
            ingates=[IngateInput(tuple(np.add(i.point_m, shift))) for i in inputs.ingates],
        )
        got = _gating_values(_moved(mesh, shift=shift), up, moved)
        yield _compare_gating(f"{name}, {method}, shift", base, got, {})
        for label, turn in TURNS.items():
            points = [IngateInput(tuple(turn.points(np.array(i.point_m)))) for i in inputs.ingates]
            turned_up = turn.points(np.array(up))
            got = _gating_values(turn.mesh(mesh), turned_up, replace(inputs, ingates=points))
            yield _compare_gating(f"{name}, {method}, {label}", base, got, {})
        for label, change in (("triangles in 4", _split), ("triangles shuffled", _shuffled)):
            got = _gating_values(change(mesh), up, inputs)
            yield _compare_gating(f"{name}, {method}, {label}", base, got, {})


# ---------------------------------------------------------------------------
# Solidification
# ---------------------------------------------------------------------------


def _property(
    name: str, unit: str, value: float, *, at: str = "", confidence: str = "medium"
) -> str:
    return (
        f'[[properties]]\nproperty = "{name}"\nunit = "{unit}"\nvalue = {value!r}\n'
        f'valid_range = {{ min = 0.0, max = {2 * value or 0.1!r}, unit = "{unit}" }}\n{at}'
        f'description = "Fictitious."\nconfidence = "{confidence}"\norigin = "literature"\n'
        'source = { bibtex_key = "Fictitious2000", page = "1" }\n\n'
    )


def _table(name: str, unit: str, low: float, high: float) -> str:
    """A property that depends on the temperature, so that the tables are used too."""
    return (
        f'[[tables]]\nproperty = "{name}"\nunit = "{unit}"\n'
        f"temperature_k = [200.0, 1000.0, 2500.0]\nvalues = [{low!r}, {high!r}, {high!r}]\n"
        'description = "Fictitious."\nconfidence = "medium"\norigin = "literature"\n'
        'source = { bibtex_key = "Fictitious2000", page = "1" }\n\n'
    )


def _materials(k: float = 1.0, c: float = 1.0, h: float = 500.0) -> dict[str, ResolvedMaterial]:
    """Fictitious alloy and sand: conductivities times ``k``, heats times ``c``."""
    at = "at_temperature_k = 300.0\n"
    density, conductivity = "density_solid_kg_per_m3", "thermal_conductivity_w_per_m_k"
    heat = "specific_heat_j_per_kg_k"
    files = {
        "a": 'id = "a"\nkind = "alloy"\nfamily = "cast_steel"\nthermal_model = "cp_latent"\n'
        'description = "Fictitious."\n\n'
        + _property(density, "kg/m3", 7000.0, at=at)
        + _table(conductivity, "W/(m*K)", 40.0 * k, 28.0 * k)
        + _table(heat, "J/(kg*K)", 500.0 * c, 700.0 * c)
        + _property("latent_heat_j_per_kg", "J/kg", 250000.0 * c)
        + _property("melting_temperature_k", "K", 1700.0),
        "m": 'id = "m"\nkind = "mold"\ndescription = "Fictitious."\n\n'
        + _property(density, "kg/m3", 1500.0, at=at)
        + _table(conductivity, "W/(m*K)", 0.6 * k, 0.9 * k)
        + _table(heat, "J/(kg*K)", 800.0 * c, 1100.0 * c)
        + _property("moisture_mass_fraction", "1", 0.0),
        "a_on_m": 'id = "a_on_m"\nkind = "interface"\nalloy_id = "a"\nmold_id = "m"\n'
        'description = "Fictitious."\n\n'
        + _property("heat_transfer_coefficient_w_per_m2_k", "W/(m2*K)", h, confidence="low"),
    }
    with tempfile.TemporaryDirectory() as folder:
        for name, text in files.items():
            tomllib.loads(text)
            (Path(folder) / f"{name}.toml").write_text(text, encoding="utf-8")
        return dict(load_materials(Path(folder)))


SAND = 8
"""Sand around the casting, in voxels."""


def _freeze(
    mesh: SurfaceMesh,
    materials: dict[str, ResolvedMaterial],
    *,
    s: float = 1.0,
    planes: int = 0,
    end_time_s: float = 4.0e4,
    time_step_s: float | None = None,
) -> Any:
    """Freeze ``mesh``; it is cut at x = 0 (``planes`` 1) and at y = 0 (2)."""
    sand: list[tuple[float, float]] = [(SAND * U * s,) * 2] * 3
    sides = (Side.X_MIN, Side.Y_MIN)[:planes]
    for axis in range(planes):
        sand[axis] = (0.0, SAND * U * s)
    run = run_solidification(
        mesh,
        SolidificationInputs(
            settings=RunSettings(
                end_time_s=end_time_s, stop_when_solid=True, time_step_s=time_step_s
            ),
            alloy_id="a",
            sand_material="m",
            pour_temperature_k=_value(1800.0),
            mold_temperature_k=_value(300.0),
            sand_thickness_m=sand,
            materials=materials,
            spacing_m=U * s,
            outer=OuterConditions(dict.fromkeys(sides, SymmetryPlane())) if sides else None,
        ),
    )
    return run


def _cut(boxes: Sequence[Box], planes: int) -> list[Box]:
    result = []
    for low, high in boxes:
        cut = tuple(max(v, 0) if axis < planes else v for axis, v in enumerate(low))
        if all(a < b for a, b in zip(cut, high, strict=True)):
            result.append((cut, high))
    return result  # type: ignore[return-value]


def solid(name: str) -> Iterator[Report]:
    mesh = castings()[name]
    base = _freeze(mesh, _materials())
    times = base.result.solidification_time_s
    assert base.regions[0].last_solidification_time_s is not None

    def check(
        label: str,
        run: Any,
        factor: float,
        tolerance: float,
        change: Callable[[Array], Array] = lambda values: values,
        of: Any = None,
    ) -> Report:
        report = Report(f"{name}, {label}")
        reference = base if of is None else of
        old, start = reference.result.solidification_time_s, reference.result.liquidus_time_s
        report.same("times", run.result.solidification_time_s, factor * change(old), tolerance)
        report.same("begin", run.result.liquidus_time_s, factor * change(start), tolerance)
        report.equal("warnings", _codes(run.warnings), _codes(reference.warnings))
        if factor != 1.0 or change(times).shape == times.shape:
            steps = [r.result.time_step.step_count for r in (run, reference)]
            report.notes += [f"steps {steps}"] if steps[0] != steps[1] else []
        return report

    long = 4.0e4
    for s, tolerance in ((2.0, EXACT), (0.25, EXACT), (1.7, ROUNDING)):
        run = _freeze(_moved(mesh, scale=s), _materials(h=500.0 / s), s=s, end_time_s=long * s**2)
        yield check(f"scale {s:g}, h / s", run, s**2, tolerance)
    perfect = _materials(h=1e12)
    reference = _freeze(mesh, perfect)
    run = _freeze(_moved(mesh, scale=1.7), perfect, s=1.7, end_time_s=long * 1.7**2)
    yield check("scale 1.7, no contact resistance", run, 1.7**2, 1e-6, of=reference)
    for c, tolerance in ((2.0, EXACT), (1.3, ROUNDING)):
        run = _freeze(mesh, _materials(k=c, h=500.0 * c), end_time_s=long / c)
        yield check(f"conductivities and h x {c:g}", run, 1.0 / c, tolerance)
        run = _freeze(mesh, _materials(c=c), end_time_s=long * c)
        yield check(f"specific and latent heat x {c:g}", run, c, tolerance)
    run = _freeze(_moved(mesh, shift=(17.3125 * U, -5 * U, 3.5 * U)), _materials())
    yield check("shift", run, 1.0, EXACT)
    for label, turn in TURNS.items():
        yield check(label, _freeze(turn.mesh(mesh), _materials()), 1.0, ROUNDING, turn.grid)
    yield check("every triangle in 4", _freeze(_split(mesh), _materials()), 1.0, EXACT)
    if name in SYMMETRIC_XY:
        for planes, label in ((1, "half against whole"), (2, "quarter against whole")):
            run = _freeze(
                _box_mesh(_cut(BOXES[name], planes)),
                _materials(),
                planes=planes,
                time_step_s=base.result.time_step.time_step_s,
            )
            report = Report(f"{name}, {label}")
            own = run.result.solidification_time_s
            part = times[tuple(slice(-n, None) for n in own.shape)]
            report.same("times", own, part, ROUNDING)
            other = set(_codes(run.warnings)) ^ set(_codes(base.warnings))
            report.notes += [f"warnings of only one of the two: {sorted(other)}"] if other else []
            yield report


CHECKS: dict[str, Callable[[str], Iterator[Report]]] = {
    "geometry": geometry,
    "geometry-auto": lambda name: geometry(name, None),
    "geometry-offgrid": lambda name: geometry(name, 0.77 * U),
    "unit": unit,
    "grid": grid,
    "gating": gating,
    "solid": solid,
}


def main(arguments: Sequence[str]) -> int:
    kind, *names = arguments
    failures = checks = 0
    for name in names or castings():
        try:
            for report in CHECKS[kind](name):
                failures += bool(report.print())
                checks += 1
        except Exception as error:
            failures += 1
            print(f"ERROR {name}: {type(error).__name__}: {error}", flush=True)
    print(f"{kind}: {checks} comparisons, {failures} with a deviation")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
