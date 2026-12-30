"""Gating inputs derived from the analyzed casting model (ADR 0016, section 1).

The gating rules of :mod:`mrfoundry.rules.gating` take scalars. Three groups of them follow
from the casting model and are computed here, on the surface mesh of the casting
(:class:`~mrfoundry.geometry.SurfaceMesh`, in meters) and plain scalars:

Heights along the mold ``up`` vector
------------------------------------

:func:`casting_heights` projects the corners of every triangle of the surface mesh on the
unit vector ``up`` (the mold-top direction of the project's ``MoldOrientation``, pointing
against gravity while pouring). With ``bottom`` and ``top`` the smallest and the largest
projection:

* the casting height is ``C = top - bottom``;
* the height of the casting above the reference gate level ``L`` is ``P = top - L``,
  clamped to ``[0, C]``. A gate level above the casting (``P < 0``) or below it
  (``P > C``) gives an ``out_of_range`` warning on
  :data:`CASTING_HEIGHT_ABOVE_GATE_QUANTITY` (rule 11 in AGENTS.md), never a silent clamp.

``L`` is a height along ``up`` in the same frame: a point ``p`` of the model is at the
level ``dot(up, p)``. Its default is the offset of the parting plane, which the project
stores in exactly this frame (``PartingPlane.offset_m``: the plane holds the points with
``dot(up, p) == offset_m``), so the gate level of a gate at the parting plane is no new
input. The caller passes that offset as ``parting_plane_offset_m``; an explicit
``gate_level_m`` (an engineer's override) takes precedence over it. Without either the
function raises.

The heights come from the mesh vertices, not from a voxel grid, so they carry no voxel
error. For a faceted model of a curved surface they are those of the facets.

A level may be zero or negative, but a nonzero level must be a normal float, and so must
the casting height ``C`` and a nonzero height ``P`` above the gate level (checked before
the clamp): a subnormal float (nonzero but below the smallest normal float) has lost
precision and is rejected, as in the gating rules.

Ingate snapping
---------------

:func:`snap_ingates` moves every ingate point given by the engineer to the nearest point
of the surface mesh and reports the snap distance. The nearest point of each triangle is
the closest-point-on-triangle routine of Ericson (2005, *Real-Time Collision Detection*,
section 5.1.5, ``ClosestPtPointTriangle``), the exact point-to-triangle distance that
ADR 0015 uses for the distance to the surface. ``mrfoundry.native.TriangleBvh``, which gives
the distance field of a casting (:mod:`mrfoundry.mesh.surface_distance`), returns the distance
and the nearest triangle but not the nearest point, so
the routine used is ``trimesh.triangles.closest_point`` of the ``trimesh`` package (MIT
license) that :mod:`mrfoundry.geometry` already depends on. Every triangle is tested
(brute force), so the result is the exact nearest surface point up to floating-point
rounding; with a handful of ingates this costs one pass over the triangles per ingate. Of
several equally near triangles the one with the lowest index is reported.

TODO: once ``TriangleBvh`` also returns the nearest point, switch :func:`snap_ingates` to it,
so that the repository keeps one production implementation.

The level of a snapped ingate along ``up`` (``dot(up, snapped_point_m)``), which ADR 0016
needs to warn about ingates at several levels, is left to the caller (``mrf-workflow``).

Mass balance
------------

:func:`mass_balance` follows ADR 0016 section 1 (ADR 0010 assigns the solid density to the
casting and riser masses and the yield):

* casting mass = ``density_solid_kg_per_m3`` x the volume enclosed by the surface mesh
  (:func:`enclosed_volume_m3`, the signed volume of the closed mesh,
  :attr:`SurfaceMesh.volume_m3 <mrfoundry.geometry.SurfaceMesh.volume_m3>`);
* riser masses = the same density x the riser volumes (the M1 riser volumes);
* the gating mass is an input (no gating solids exist before the gating editor);
* gross poured mass = casting mass + riser masses + gating mass;
* yield = casting mass / gross poured mass.

Assumptions, which the report states with the result:

* the model is the part: no contraction (pattern) allowance is applied to its volume;
* the riser pipe (shrinkage cavity) is ignored: a riser counts with its full volume;
* the whole model is the casting: a model imported with its gating would count the
  gating twice, once in the volume and once in the gating mass;
* the density is the solid density for all three masses; the liquid density is used only
  to turn a mass flow into a volume flow (in the gating rules).

The density is an input: this module holds no material value (rule 2). The density and
the riser volumes must be normal floats, and so must a nonzero gating mass; a subnormal
input is rejected, as in the gating rules. Every computed mass and the yield must be a
normal float too: one that leaves the normal float range (an overflow to infinity, or an
underflow to a subnormal float or to zero) is rejected, never returned.

Inputs
------

A scalar input (a level, the density, a riser volume, the gating mass) is a Python
``int`` or ``float`` (``np.float64`` is a ``float``), as in
:mod:`mrfoundry.analysis.calibration`: a bool, another NumPy scalar, a ``Fraction`` or a
``Decimal`` raises ``TypeError``; convert it with ``float()`` first. The rules' input check
(``mrfoundry.rules.sources.check_finite``) accepts more: any real number
(:class:`numbers.Real`) except a bool, so also an ``np.float32``, an ``np.int64`` or a
``Fraction``. The riser volumes may also be a one-dimensional NumPy array, whose items
become Python numbers. The ``up`` vector and the ingate points are arrays (or nested
sequences) of ints or floats: a bool, string or other object component raises ``TypeError``
instead of being converted to a number.

Everything here is a pure function of its arguments: no I/O, no clock, no randomness. All
lengths are in meters, volumes in m3, masses in kg (rule 1).
"""

from __future__ import annotations

import math
import sys
from collections.abc import Callable, Sequence
from typing import Any, Final, Literal

import numpy as np
from numpy.typing import ArrayLike, NDArray
from pydantic import BaseModel, ConfigDict

from mrfoundry.core.limit_text import outside_limit_texts
from mrfoundry.core.units import format_significant, m_to_mm
from mrfoundry.core.validity import (
    Result,
    RuleWarning,
    ValidityRange,
    WarningCode,
    is_normal_positive,
)
from mrfoundry.geometry import SurfaceMesh
from mrfoundry.geometry.surface_mesh import (
    VOLUME_UNRELIABLE_CODES,
    ImportWarningCode,
    check_surface_mesh,
)
from mrfoundry.project import UNIT_LENGTH_TOLERANCE

__all__ = [
    "CASTING_HEIGHT_ABOVE_GATE_QUANTITY",
    "CastingHeights",
    "MassBalance",
    "SnappedIngate",
    "casting_heights",
    "enclosed_volume_m3",
    "mass_balance",
    "snap_ingates",
]

CASTING_HEIGHT_ABOVE_GATE_QUANTITY: Final = "casting_height_above_gate_m"
"""Quantity of the warning about a clamped ``P``; the same name as in the gating rules
(``mrfoundry.rules.gating.CASTING_HEIGHT_ABOVE_GATE_QUANTITY``), repeated here because
analysis does not import rules."""

ReferenceLevelSource = Literal["parting_plane", "given"]
"""Where the reference gate level came from: the parting plane offset (the default) or an
explicit ``gate_level_m``."""

_MODEL_CONFIG: Final = ConfigDict(frozen=True, extra="forbid")

_TRIANGLE_CHUNK: Final = 1 << 16
"""Triangles tested against one ingate point at a time. A software bound on the working
memory of the brute-force search (a few arrays of this many points), not a physical
quantity; it does not change the result."""

_NUMERIC_KINDS: Final = "iuf"
"""NumPy dtype kinds of the components accepted in ``up`` and the ingate points: signed
and unsigned integers and floats (not bools, strings, complex numbers or objects)."""

_NOT_NUMBERS: Final = "must hold int or float components"

_USUAL_DIGITS: Final = 6
"""Significant digits of a length in a warning message, as in :func:`format_significant`."""

Point3 = tuple[float, float, float]


class CastingHeights(BaseModel):
    """Heights of the casting along the mold ``up`` vector (:func:`casting_heights`).

    Attributes:
        casting_height_m: ``C``, the extent of the casting along ``up``.
        casting_height_above_gate_m: ``P``, the height of the casting above the reference
            gate level, clamped to ``[0, C]``.
        unclamped_height_above_gate_m: ``top_level_m - reference_level_m`` before the
            clamp; it differs from ``P`` when the gate level lies outside the casting.
        bottom_level_m: Lowest level of the casting along ``up`` (smallest projection).
        top_level_m: Highest level of the casting along ``up`` (largest projection).
        reference_level_m: The reference gate level ``L`` along ``up``.
        reference_level_source: ``"parting_plane"`` when ``L`` is the parting plane
            offset, ``"given"`` when it was given explicitly.
    """

    model_config = _MODEL_CONFIG

    casting_height_m: float
    casting_height_above_gate_m: float
    unclamped_height_above_gate_m: float
    bottom_level_m: float
    top_level_m: float
    reference_level_m: float
    reference_level_source: ReferenceLevelSource


class SnappedIngate(BaseModel):
    """An ingate point moved to the nearest point of the surface mesh (:func:`snap_ingates`).

    Attributes:
        index: Position of the ingate in the input.
        given_point_m: The point given by the engineer, in model coordinates.
        snapped_point_m: The nearest point of the surface mesh.
        snap_distance_m: Distance between the two points.
        triangle_index: Index (into ``mesh.faces``) of the triangle the snapped point
            lies on; the lowest such index when several are equally near.
    """

    model_config = _MODEL_CONFIG

    index: int
    given_point_m: Point3
    snapped_point_m: Point3
    snap_distance_m: float
    triangle_index: int


class MassBalance(BaseModel):
    """Masses of the poured metal and the yield (:func:`mass_balance`).

    The unit of its :class:`~mrfoundry.core.validity.Result`, ``"kg"``, is the unit of the
    primary quantity, the masses; every field carries its own unit in its name suffix
    (m3, kg/m3, kg), and ``yield_fraction`` is dimensionless.

    Attributes:
        density_solid_kg_per_m3: The solid density used for every mass.
        casting_volume_m3: Volume enclosed by the surface mesh of the casting.
        casting_mass_kg: ``density_solid_kg_per_m3 * casting_volume_m3``.
        riser_volumes_m3: The riser volumes, in input order.
        riser_masses_kg: ``density_solid_kg_per_m3`` times each riser volume.
        gating_mass_kg: The gating mass, as given.
        gross_poured_mass_kg: Casting mass + riser masses + gating mass.
        yield_fraction: Casting mass / gross poured mass, in ``(0, 1]``.
    """

    model_config = _MODEL_CONFIG

    density_solid_kg_per_m3: float
    casting_volume_m3: float
    casting_mass_kg: float
    riser_volumes_m3: tuple[float, ...]
    riser_masses_kg: tuple[float, ...]
    gating_mass_kg: float
    gross_poured_mass_kg: float
    yield_fraction: float


# ---------------------------------------------------------------------------
# Input checks
# ---------------------------------------------------------------------------


def _finite(value: object, *, name: str) -> float:
    # The input check of the calibration statistics: an int or a float (np.float64 is a
    # float), never a bool. The rules' check (mrfoundry.rules.sources.check_finite) is
    # wider: it takes any numbers.Real except a bool.
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise TypeError(f"{name} must be a number, got {type(value).__name__}")
    try:
        number = float(value)
    except OverflowError:
        raise ValueError(f"{name} = {value} is not a finite number") from None
    if not math.isfinite(number):
        raise ValueError(f"{name} = {value} is not a finite number")
    return number


def _not_subnormal(number: float, *, name: str) -> float:
    # number is finite and nonzero here; only its magnitude must be a normal float. The
    # message is the one of the gating rules (mrfoundry.rules.gating).
    if not is_normal_positive(abs(number)):
        raise ValueError(
            f"{name} = {number} must be a normal float, not subnormal (below the smallest "
            "normal float, so it has lost precision)"
        )
    return number


def _positive(value: object, *, name: str) -> float:
    number = _finite(value, name=name)
    if number <= 0.0:
        raise ValueError(f"{name} = {value} must be positive")
    return _not_subnormal(number, name=name)


def _non_negative(value: object, *, name: str) -> float:
    number = _finite(value, name=name)
    if number < 0.0:
        raise ValueError(f"{name} = {value} must not be negative")
    if number == 0.0:
        return number
    return _not_subnormal(number, name=name)


def _level(value: object, *, name: str) -> float:
    # A level along up may be zero or negative; a nonzero one must be a normal float.
    number = _finite(value, name=name)
    if number == 0.0:
        return number
    return _not_subnormal(number, name=name)


def _computed(value: float, *, name: str) -> float:
    # With valid inputs every computed height, mass and yield is positive and finite in
    # exact arithmetic. Only inputs at the edges of the float range overflow to inf,
    # underflow to zero, or give a subnormal float; never return that. The message is the
    # one of the gating rules (mrfoundry.rules.gating).
    if is_normal_positive(value):
        return value
    raise ValueError(
        f"{name} = {value} is outside the normal floating-point range: the inputs are too "
        "large or too small to compute it"
    )


def _mesh(mesh: object) -> SurfaceMesh:
    if not isinstance(mesh, SurfaceMesh):
        raise TypeError(f"mesh must be a SurfaceMesh, got {type(mesh).__name__}")
    return mesh


def _numeric_array(values: ArrayLike, *, name: str) -> NDArray[np.float64]:
    """Return ``values`` as a float64 array; its components must be ints or floats.

    A bool, a string or any other object (e.g. ``Fraction``, ``None``) is rejected before
    the conversion to float64, which would turn ``True`` into 1 and ``"0.15"`` into 0.15.
    A byte buffer (``bytes``, ``bytearray``, ``memoryview``), given as a whole or as an
    item, is rejected too: NumPy would read its bytes as unsigned ints. A list that mixes
    bools with numbers converts to a numeric array, so its items are checked one by one.
    An int beyond the int64 range makes NumPy hold the components as objects; they are
    then converted one by one, and an int too large for a float is rejected as not
    finite, as for the scalar inputs.
    """
    raw = np.asarray(values)
    # After the conversion, which rejects a list that contains itself.
    buffer = _byte_buffer(values)
    if buffer is not None:
        raise TypeError(f"{name} {_NOT_NUMBERS}, got a {type(buffer).__name__}")
    if raw.dtype.kind == "O":
        return _numeric_objects(raw, name=name)
    if raw.dtype.kind not in _NUMERIC_KINDS:
        raise TypeError(f"{name} {_NOT_NUMBERS}, got an array of dtype {raw.dtype}")
    if not isinstance(values, np.ndarray) and raw.size:
        items = np.asarray(values, dtype=object).ravel()
        if any(_is_bool(item) for item in items):
            raise TypeError(f"{name} {_NOT_NUMBERS}, got a bool component")
    return np.asarray(raw, dtype=np.float64)


def _byte_buffer(values: object) -> object | None:
    """Return the first byte buffer in ``values`` or its nested sequences, else ``None``.

    Iterating over a ``bytes``, ``bytearray`` or ``memoryview``, or converting it with
    NumPy, gives its bytes as ints, so a buffer is never taken as numbers. A NumPy array
    and a string are not searched.
    """
    if isinstance(values, bytes | bytearray | memoryview):
        return values
    if isinstance(values, Sequence) and not isinstance(values, str):
        for item in values:
            buffer = _byte_buffer(item)
            if buffer is not None:
                return buffer
    return None


def _is_bool(item: object) -> bool:
    # A 0-d bool array in a list is not a bool instance, but NumPy converts it to 1 or 0.
    if isinstance(item, np.ndarray):
        return bool(item.dtype.kind == "b")
    return isinstance(item, bool | np.bool_)


def _numeric_objects(raw: NDArray[np.object_], *, name: str) -> NDArray[np.float64]:
    """Convert an object array whose components are all ints or floats to float64."""
    numbers = []
    for item in raw.ravel():
        component = item.item() if isinstance(item, np.ndarray) and item.ndim == 0 else item
        if _is_bool(component) or not isinstance(component, int | float | np.integer | np.floating):
            raise TypeError(
                f"{name} {_NOT_NUMBERS}, got a component of type {type(component).__name__}"
            )
        try:
            numbers.append(float(component))
        except OverflowError:
            raise ValueError(f"{name} component {component} is not a finite number") from None
    return np.array(numbers, dtype=np.float64).reshape(raw.shape)


def _unit_vector(up: ArrayLike) -> NDArray[np.float64]:
    """Return ``up`` as a float64 array of shape ``(3,)``, checked to be a unit vector.

    The accepted deviation of the length from 1 is the project's
    :data:`~mrfoundry.project.UNIT_LENGTH_TOLERANCE`, so every mold orientation a
    project accepts is accepted here. The vector is used as given, not normalized.
    """
    vector = _numeric_array(up, name="up")
    if vector.shape != (3,):
        raise ValueError(f"up must be a vector of 3 components, got shape {vector.shape}")
    if not np.all(np.isfinite(vector)):
        raise ValueError(f"up = {vector.tolist()} has a component that is not finite")
    length = float(np.linalg.norm(vector))
    if length == 0.0:
        raise ValueError("up must not be the zero vector")
    if abs(length - 1.0) > UNIT_LENGTH_TOLERANCE:
        raise ValueError(f"up must be a unit vector, got length {length!r}")
    return vector


def _points(points_m: ArrayLike) -> NDArray[np.float64]:
    points = _numeric_array(points_m, name="ingate points")
    if points.ndim != 2 or points.shape[1] != 3:
        raise ValueError(
            f"ingate points must be an array of shape (k, 3), got shape {points.shape}"
        )
    if not np.all(np.isfinite(points)):
        bad = int(np.flatnonzero(~np.all(np.isfinite(points), axis=1))[0])
        raise ValueError(f"ingate point {bad} = {points[bad].tolist()} is not finite")
    return points


def _point3(values: NDArray[np.float64]) -> Point3:
    return (float(values[0]), float(values[1]), float(values[2]))


# ---------------------------------------------------------------------------
# Heights along up
# ---------------------------------------------------------------------------


def _level_text(level_mm: float, height_mm: float) -> str:
    """A level for a message, to about six digits of the casting height.

    Far from the origin six digits of the level itself would hide where it lies: 1234.5378 m
    next to a casting 0.1 m high would read 1234540 mm.
    """
    extra = 0
    # In millimeters a level near the largest float is infinite.
    if math.isfinite(level_mm) and abs(level_mm) > height_mm:
        extra = math.floor(math.log10(abs(level_mm)) - math.log10(height_mm)) + 1
    return format_significant(level_mm, min(_USUAL_DIGITS + extra, sys.float_info.dig))


def _outside_height_texts(above_mm: float, height_mm: float) -> tuple[str, str]:
    """A height above the gate level outside ``[0, height_mm]`` and that height, for a message.

    With the usual digits, or as many more as it takes for a value above ``height_mm`` to read
    as one.
    """
    texts = outside_limit_texts(above_mm, height_mm, side="above")
    usual = format_significant(above_mm), format_significant(height_mm)
    # The usual texts write a very small or large length without an exponent.
    return usual if texts == (f"{above_mm:.6g}", f"{height_mm:.6g}") else texts


def casting_heights(
    mesh: SurfaceMesh,
    up: ArrayLike,
    *,
    parting_plane_offset_m: float | None = None,
    gate_level_m: float | None = None,
) -> Result[CastingHeights]:
    """Return the casting height ``C`` and the height ``P`` above the reference gate level.

    Args:
        mesh: Surface mesh of the casting, in meters. Only the corners of its triangles
            are used, so vertices no triangle refers to do not count.
        up: Unit vector of the mold-top direction in model coordinates (the project's
            ``MoldOrientation.up``).
        parting_plane_offset_m: ``PartingPlane.offset_m`` of the project: the default
            reference gate level, used when ``gate_level_m`` is not given.
        gate_level_m: An explicit reference gate level along ``up``, in the same frame;
            it takes precedence over the parting plane offset.

    Returns:
        :class:`CastingHeights` in ``"m"``. When the gate level lies outside the casting,
        ``P`` is clamped to ``[0, C]`` and the result carries an ``out_of_range`` warning
        on :data:`CASTING_HEIGHT_ABOVE_GATE_QUANTITY` with the unclamped value. Any clamp
        warns, even one of a rounding residue: a tolerance would be an unsourced number.

    Raises:
        ValueError: ``up`` is not a finite unit vector of 3 components, neither level is
            given, a given level is not finite or is a nonzero subnormal float, the
            casting has no extent along ``up``, that extent is a subnormal float, or the
            height of the top above the gate level (``P`` before the clamp) is a nonzero
            subnormal float.
        TypeError: ``mesh`` is not a :class:`SurfaceMesh`, a component of ``up`` is not an
            int or a float (a bool, a string or another object), or a level is not an
            ``int`` or a ``float`` (``np.float64`` is a ``float``; a bool is rejected).
    """
    surface = _mesh(mesh)
    direction = _unit_vector(up)
    if gate_level_m is not None:
        level = _level(gate_level_m, name="gate_level_m")
        source: ReferenceLevelSource = "given"
        if parting_plane_offset_m is not None:
            _level(parting_plane_offset_m, name="parting_plane_offset_m")
    elif parting_plane_offset_m is not None:
        level = _level(parting_plane_offset_m, name="parting_plane_offset_m")
        source = "parting_plane"
    else:
        raise ValueError(
            "no reference gate level: give the parting plane offset (the default) or gate_level_m"
        )

    levels = surface.triangles_m.reshape(-1, 3) @ direction
    bottom = float(levels.min())
    top = float(levels.max())
    height = top - bottom
    if not height > 0.0:
        raise ValueError(f"the casting has no extent along up = {direction.tolist()}")
    _computed(height, name="casting_height_m")

    above = top - level
    if above != 0.0:
        # As in the gating rules, P may be zero but not a nonzero subnormal float; the
        # unclamped value is checked, so neither P nor its warning carries one.
        _not_subnormal(above, name="unclamped_height_above_gate_m")
    clamped = min(max(above, 0.0), height)
    warnings: tuple[RuleWarning, ...] = ()
    if clamped != above:
        side = "above the top" if above < 0.0 else "below the bottom"
        above_text, height_text = _outside_height_texts(m_to_mm(above), m_to_mm(height))
        warnings = (
            RuleWarning(
                code=WarningCode.OUT_OF_RANGE,
                quantity=CASTING_HEIGHT_ABOVE_GATE_QUANTITY,
                value=above,
                valid_range=ValidityRange(min=0.0, max=height, unit="m"),
                message=(
                    f"the reference gate level "
                    f"{_level_text(m_to_mm(level), m_to_mm(height))} mm lies {side} of "
                    f"the casting, so the casting height above it, "
                    f"{above_text} mm, is outside "
                    f"[0, {height_text}] mm (the casting height) and was "
                    f"clamped to {height_text if above > 0.0 else '0'} mm"
                ),
            ),
        )
    heights = CastingHeights(
        casting_height_m=height,
        casting_height_above_gate_m=clamped,
        unclamped_height_above_gate_m=above,
        bottom_level_m=bottom,
        top_level_m=top,
        reference_level_m=level,
        reference_level_source=source,
    )
    return Result[CastingHeights](value=heights, unit="m", warnings=warnings)


# ---------------------------------------------------------------------------
# Ingate snapping
# ---------------------------------------------------------------------------


def _nearest_on_surface(
    triangles: NDArray[np.float64], point: NDArray[np.float64]
) -> tuple[NDArray[np.float64], float, int]:
    """Return the nearest surface point to ``point``, its distance and its triangle index.

    When the squared distance to every triangle overflows to infinity, no triangle is
    nearer than another: the triangle index is then -1 and the distance is not finite,
    which the caller must reject.
    """
    best_point = triangles[0, 0]
    best_squared = math.inf
    best_index = -1
    # Ericson's ClosestPtPointTriangle for pairs of triangles (n, 3, 3) and points (n, 3),
    # as implemented by trimesh (which ships it without type annotations).
    from trimesh.triangles import closest_point  # heavy: keep it off the import path of the GUI

    closest_point_on_triangles: Callable[
        [NDArray[np.float64], NDArray[np.float64]], NDArray[np.float64]
    ] = closest_point
    # A point far enough from the mesh overflows the squared distances to inf, and the
    # closest-point routine then meets inf - inf (an invalid operation). The caller
    # rejects such a point, so NumPy's warnings on the way carry no information.
    with np.errstate(over="ignore", invalid="ignore"):
        for start in range(0, len(triangles), _TRIANGLE_CHUNK):
            chunk = triangles[start : start + _TRIANGLE_CHUNK]
            queries = np.broadcast_to(point, (len(chunk), 3))
            closest = np.asarray(closest_point_on_triangles(chunk, queries), dtype=np.float64)
            squared = np.einsum("ij,ij->i", closest - point, closest - point)
            local = int(np.argmin(squared))
            if squared[local] < best_squared:
                best_squared = float(squared[local])
                best_point = closest[local]
                best_index = start + local
        distance = float(np.linalg.norm(best_point - point))
    return best_point, distance, best_index


def snap_ingates(mesh: SurfaceMesh, points_m: ArrayLike) -> Result[tuple[SnappedIngate, ...]]:
    """Move every ingate point to the nearest point of the surface mesh.

    Args:
        mesh: Surface mesh of the casting, in meters.
        points_m: The ingate points given by the engineer, shape ``(k, 3)``, in model
            coordinates in meters. ``k`` may be 0.

    Returns:
        One :class:`SnappedIngate` per point, in input order, in ``"m"``. No warnings: how
        far a point may lie from the surface is the engineer's call, so the snap distance
        is reported, not judged.

    Raises:
        ValueError: ``points_m`` does not have shape ``(k, 3)``, holds a non-finite value,
            or holds a point so far from the mesh that its squared distance to every
            triangle overflows to infinity: a distance above about
            ``sqrt(sys.float_info.max)``, 1.3e154 m (a property of the float type), cannot
            be measured. The bound assumes a mesh of ordinary size: on a mesh with
            astronomically large coordinates the closest-point routine itself can overflow
            or lose precision, so a nearer point may be rejected or measured inexactly.
        TypeError: ``mesh`` is not a :class:`SurfaceMesh`, or a component of
            ``points_m`` is not an int or a float (a bool, a string or another object).
    """
    surface = _mesh(mesh)
    points = _points(points_m)
    triangles = surface.triangles_m
    snapped = []
    for index, point in enumerate(points):
        nearest, distance, triangle = _nearest_on_surface(triangles, point)
        if triangle < 0 or not math.isfinite(distance):
            raise ValueError(
                f"ingate point {index} = {point.tolist()} is too far from the surface mesh: "
                "its squared distance to the mesh is beyond the float range"
            )
        snapped.append(
            SnappedIngate(
                index=index,
                given_point_m=_point3(point),
                snapped_point_m=_point3(nearest),
                snap_distance_m=distance,
                triangle_index=triangle,
            )
        )
    return Result[tuple[SnappedIngate, ...]](value=tuple(snapped), unit="m")


# ---------------------------------------------------------------------------
# Mass balance
# ---------------------------------------------------------------------------


def _riser_volume_items(riser_volumes_m3: object) -> list[object]:
    """Return the riser volumes as a list of items, each checked later by :func:`_positive`.

    A NumPy array must be one-dimensional; its items become Python scalars. Any other
    sequence except a string or a byte buffer is taken item by item; the items of a byte
    buffer are its bytes, not volumes.
    """
    if isinstance(riser_volumes_m3, np.ndarray):
        if riser_volumes_m3.ndim != 1:
            raise ValueError(
                "riser_volumes_m3 must be one-dimensional, got an array of shape "
                f"{riser_volumes_m3.shape}"
            )
        items: list[object] = riser_volumes_m3.tolist()
        return items
    if isinstance(riser_volumes_m3, str | bytes | bytearray | memoryview) or not isinstance(
        riser_volumes_m3, Sequence
    ):
        raise TypeError(
            "riser_volumes_m3 must be a sequence of numbers or a one-dimensional array, got "
            f"{type(riser_volumes_m3).__name__}"
        )
    return list(riser_volumes_m3)


def enclosed_volume_m3(mesh: SurfaceMesh) -> float:
    """Return the volume enclosed by a closed, consistently oriented surface mesh.

    The volume is :attr:`SurfaceMesh.volume_m3 <mrfoundry.geometry.SurfaceMesh.volume_m3>`,
    the signed volume of the closed triangle mesh. It is returned only when it is the
    volume of the casting: the import check
    (:func:`~mrfoundry.geometry.surface_mesh.check_surface_mesh`) must find the surface
    watertight and must not report any of
    :data:`~mrfoundry.geometry.surface_mesh.VOLUME_UNRELIABLE_CODES` (inconsistent
    winding, an inverted body, overlapping bodies, a body that runs through itself), after
    which the CLI and the GUI withhold the volume too. The size plausibility warning of that
    check does not matter here and is ignored.

    Raises:
        ValueError: The surface is open, or its enclosed volume is not the casting volume.
        TypeError: ``mesh`` is not a :class:`SurfaceMesh`.
    """
    surface = _mesh(mesh)
    problems = [
        warning
        for warning in check_surface_mesh(surface, source_unit=surface.source_unit or "m")
        if warning.code is ImportWarningCode.NOT_WATERTIGHT
        or warning.code in VOLUME_UNRELIABLE_CODES
    ]
    if problems:
        details = "; ".join(warning.message for warning in problems)
        raise ValueError(f"the surface mesh does not enclose the casting volume: {details}")
    volume = surface.volume_m3
    if not volume > 0.0:  # pragma: no cover - the check above reports an inverted surface
        raise ValueError(f"the volume enclosed by the surface mesh, {volume} m3, is not positive")
    return volume


def mass_balance(
    mesh: SurfaceMesh,
    *,
    density_solid_kg_per_m3: float,
    riser_volumes_m3: Sequence[float] | NDArray[np.floating[Any]],
    gating_mass_kg: float,
) -> Result[MassBalance]:
    """Return the casting, riser, gating and gross poured masses and the yield.

    The assumptions (model is the part with no contraction allowance, riser pipe
    ignored, whole model is the casting, solid density throughout) are listed in the
    module docstring; the report states them with the result.

    Args:
        mesh: Closed surface mesh of the casting, in meters (:func:`enclosed_volume_m3`).
        density_solid_kg_per_m3: Solid density of the alloy (``density_solid_kg_per_m3``
            of its material record, ADR 0010), used for the casting and the risers.
        riser_volumes_m3: Volume of every riser, in m3: a sequence of numbers or a
            one-dimensional NumPy array; may be empty.
        gating_mass_kg: Mass of the gating system, as entered; may be 0.

    Returns:
        :class:`MassBalance` in ``"kg"``, the unit of the masses (each field carries its
        own unit; the yield is dimensionless). No warnings and no source keys: the
        density's source belongs to the material record the caller took it from.

    Raises:
        ValueError: The density or a riser volume is not a positive finite number or is
            a subnormal float, the riser volumes are an array that is not
            one-dimensional, the gating mass is negative, not finite or a nonzero
            subnormal float, the surface mesh does not enclose the casting volume, or a
            computed mass or the yield is outside the normal float range (a density so
            small or so large that a product leaves it).
        TypeError: An input has the wrong type: the mesh is not a :class:`SurfaceMesh`,
            the riser volumes are not a sequence or an array, or a scalar is not an
            ``int`` or a ``float`` (a bool is rejected).
    """
    density = _positive(density_solid_kg_per_m3, name="density_solid_kg_per_m3")
    risers = tuple(
        _positive(volume, name=f"riser_volumes_m3[{index}]")
        for index, volume in enumerate(_riser_volume_items(riser_volumes_m3))
    )
    gating = _non_negative(gating_mass_kg, name="gating_mass_kg")
    volume = enclosed_volume_m3(mesh)

    casting_mass = _computed(density * volume, name="casting_mass_kg")
    riser_masses = tuple(
        _computed(density * riser, name=f"riser_masses_kg[{index}]")
        for index, riser in enumerate(risers)
    )
    try:
        gross = math.fsum((casting_mass, *riser_masses, gating))
    except OverflowError:
        gross = math.inf
    if not math.isfinite(gross):
        raise ValueError("the gross poured mass is not a finite number")
    balance = MassBalance(
        density_solid_kg_per_m3=density,
        casting_volume_m3=volume,
        casting_mass_kg=casting_mass,
        riser_volumes_m3=risers,
        riser_masses_kg=riser_masses,
        gating_mass_kg=gating,
        gross_poured_mass_kg=gross,
        yield_fraction=_computed(casting_mass / gross, name="yield_fraction"),
    )
    return Result[MassBalance](value=balance, unit="kg")
