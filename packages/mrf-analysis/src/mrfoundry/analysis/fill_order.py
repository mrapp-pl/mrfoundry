"""The order in which a casting fills: a preview without inertia (ADR 0023).

:func:`fill_order` gives for every voxel the time at which the metal level stands at its middle, and
the places that fill last, for a given volume flow through given ingates. **It is approximate.** It
computes no velocity and no filling time: the times are the poured volume over the given flow.

Method
------

Metal has no inertia and no friction, and air offers no resistance. Metal then lies in pools with
level surfaces, and three rules say where it goes (``mrf-native``, ``fill_order.hpp``):

1. It falls straight down to the first floor or liquid surface.
2. In a pool that is not full it raises the level. The volume decides the level, so none is lost.
3. On a floor, or on a pool that is full up to its rim, it spreads over the connected floor and full
   pools of that layer and leaves over all their open edges, in equal parts per voxel face. That is
   symmetric, but it is a rule, not physics: a real stream splits by its speed and width.

Voxels are connected over their faces. Each ingate brings its metal into one voxel. With several
ingates the flow is divided in proportion to their areas, or equally when no areas are given.

In a casting whose metal forms one pool this is the order of height. It says more where chambers are
joined only above a rim.

Limits
------

The model was compared with two flow solvers in a study of our own, on coarse grids and with
fictitious values, never with a real casting. :data:`MAX_JET_HEIGHT_RATIO` and
:data:`MIN_HEIGHT_TO_WIDTH` are **numerical limits of our own from that study**, not values from the
literature: TODO(source). Outside them, with several ingates and where metal falls, the result has a
warning.

- ``S = u^2 / (2 g H)`` compares the height to which a jet of the ingate velocity ``u`` could rise
  with the height ``H`` of the casting. For upright castings with one ingate whose metal forms one
  pool, the mean difference of the fill times from the main flow solver was 2 to 7 % of the pour up
  to ``S = 0.2``, 7 to 15 % up to 0.4, and up to 48 % above. ``u`` is the flow of an ingate over its
  area; it is not shown.
- Two chambers joined above a rim, at ``S`` up to 0.13: 6 to 9 % from the main solver and 8 to 13 %
  from the second one. The order of height alone was 14 to 17 % from the main one.
- Metal that comes down by one voxel cannot be told from the rounding of the grid and is not warned
  about: a coarse grid hides small falls.
- Flat castings: metal shoots over the floor as a thin layer that the model does not have. A lying
  ring (height to width 0.125) was wrong at ``S = 0.09``. The flattest casting that came out well
  was 72 mm high and 108 mm wide; the study has nothing in between, so everything flatter warns.
- Air is not in the model: a pocket without a vent fills.

All quantities are SI.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Final

import numpy as np
from numpy.typing import NDArray

from mrfoundry.analysis._checks import real_number_as_float
from mrfoundry.analysis._provenance import warning_provenance
from mrfoundry.core.limit_text import outside_limit_texts
from mrfoundry.core.validity import RuleWarning, ValidityRange, WarningCode
from mrfoundry.mesh import VoxelGrid
from mrfoundry.native import fill_order as native_fill_order

__all__ = [
    "FILL_FALL_QUANTITY",
    "FILL_FLAT_QUANTITY",
    "FILL_INGATES_QUANTITY",
    "FILL_JET_QUANTITY",
    "FILL_JET_UNKNOWN_QUANTITY",
    "FILL_ORDER_METHOD",
    "FILL_ORDER_VERSION",
    "FILL_REFUSED_QUANTITY",
    "FILL_UNREACHED_QUANTITY",
    "FLOW_INGATE_AREA_QUANTITY",
    "FLOW_MODEL_QUANTITY",
    "FLOW_VOLUME_QUANTITY",
    "LAST_SHARE",
    "MAX_JET_HEIGHT_RATIO",
    "MIN_HEIGHT_TO_WIDTH",
    "FillIngate",
    "FillOrder",
    "LastPlace",
    "PlacedIngate",
    "fill_order",
    "last_places",
]

FILL_ORDER_METHOD: Final = "level_pools"
"""Name of the method."""

FILL_ORDER_VERSION: Final = "1"
"""Version of the method: raised whenever the same input gives another result."""

MAX_JET_HEIGHT_RATIO: Final = 0.2
"""Largest ``S = u^2 / (2 g H)`` without a warning. A numerical limit of our own: TODO(source)."""

MIN_HEIGHT_TO_WIDTH: Final = 72.0 / 108.0
"""Smallest height of a casting over its larger horizontal extent without a warning: the flattest
casting of our study that came out well. A numerical limit of our own: TODO(source)."""

LAST_SHARE: Final = 0.1
"""Part of the metal that comes last and makes the last places. A choice of the display."""

FILL_INGATES_QUANTITY: Final = "fill_order_ingates"
"""Quantity of the warning about several ingates; its value is their number."""

FILL_FALL_QUANTITY: Final = "fill_order_fall_m"
"""Quantity of the warning about falling metal; its value is the largest height, in meters."""

FILL_FLAT_QUANTITY: Final = "fill_order_height_to_width"
"""Quantity of the warning about a flat casting; its value is height over width."""

FILL_JET_QUANTITY: Final = "fill_order_jet_height_ratio"
"""Quantity of the warning about a fast ingate; its value is the largest ``S``."""

FILL_JET_UNKNOWN_QUANTITY: Final = "fill_order_jet_not_checked"
"""Quantity of the warning that ``S`` is not known, for want of ingate areas or gravity."""

FILL_UNREACHED_QUANTITY: Final = "fill_order_unreached_share"
"""Quantity of the warning about metal voxels that no ingate reaches; its value is their share."""

FILL_REFUSED_QUANTITY: Final = "fill_order_refused_share"
"""Quantity of the warning about metal that found no room; its value is its share of the metal
poured until the last voxel filled."""

FLOW_MODEL_QUANTITY: Final = "fill_flow_model"
"""Quantity of the warning of the calculated flow about what its model leaves out. This one and the
two below are given by :func:`mrfoundry.workflow.simulate_filling`; they stand here so that a view
can name them without loading the solver."""

FLOW_INGATE_AREA_QUANTITY: Final = "fill_flow_ingate_area_ratio"
"""Quantity of the warning about an ingate that is larger or smaller on the grid; its value is the
area of its voxel faces over the given area."""

FLOW_VOLUME_QUANTITY: Final = "fill_flow_volume_ratio"
"""Quantity of the warning about a casting that is larger or smaller on the grid; its value is the
volume of the voxels over that of the surface mesh."""

_AXIS_TOLERANCE: Final = 1e-9
"""Largest part of the up direction across its axis: rounding only."""

Point = tuple[float, float, float]


@dataclass(frozen=True)
class FillIngate:
    """An ingate as given.

    Attributes:
        point_m: the lowest point where it meets the casting, in the coordinates of the grid. From a
            higher point the metal falls to the floor first, which the result reports.
        area_m2: its area, or ``None``. Either every ingate has one or none has.
    """

    point_m: Point
    area_m2: float | None = None


@dataclass(frozen=True)
class PlacedIngate:
    """An ingate on the grid.

    Attributes:
        given: the ingate as given.
        voxel: the metal voxel it fills, the one whose center is nearest to the point.
        center_m: the center of this voxel.
        flow_share: its part of the flow.
    """

    given: FillIngate
    voxel: tuple[int, int, int]
    center_m: Point
    flow_share: float

    @property
    def distance_m(self) -> float:
        """Distance from the given point to the center of the voxel."""
        return math.dist(self.given.point_m, self.center_m)


@dataclass(frozen=True)
class LastPlace:
    """Connected voxels that fill with the last :data:`LAST_SHARE` of the metal.

    A voxel counts when its middle does. On a grid so coarse that no middle does, the last places
    are the whole last level, which is more metal than that.

    Attributes:
        point_m: center of a voxel of the place that fills last in it, near their middle.
        volume_m3: volume of the place.
        poured_share: part of the metal that is poured when the level stands at the middle of its
            last voxel, as in :attr:`FillOrder.fill_time_s`; in a calculated flow, when that voxel
            fills for good.
    """

    point_m: Point
    volume_m3: float
    poured_share: float


@dataclass(frozen=True, eq=False)
class FillOrder:
    """The result of :func:`fill_order`: an approximate preview.

    The filling simulation of ``mrf-workflow`` returns its result in the same form, with another
    ``method``. The texts below are those of :func:`fill_order`.

    Attributes:
        grid: the voxel grid.
        up: the direction to the mold top, a unit vector along an axis of the grid.
        flow_m3_per_s: the given volume flow of all ingates together.
        gravity_m_per_s2: as given; only the check of the ingate velocity uses it.
        ingates: the ingates on the grid.
        fill_time_s: per voxel, the time from the start of the pour at which the level stands at its
            middle; NaN outside the metal and where no metal arrives. Read-only. It follows from the
            given flow: twice the flow gives half of every time.
        poured_volume_m3: metal poured until every reached voxel is full, in voxels: it includes the
            metal that found no room.
        largest_fall_m: largest height that metal comes down between an ingate or a rim and the
            surface it reaches, in whole voxels; ``None`` if the method does not know it.
        last_places: where the last metal goes, the latest first; see :attr:`last_places_share`.
        warnings: what limits the result.
        method: name of the method.
        method_version: its version.
    """

    grid: VoxelGrid
    up: Point
    flow_m3_per_s: float
    gravity_m_per_s2: float | None
    ingates: tuple[PlacedIngate, ...]
    fill_time_s: NDArray[np.float64]
    poured_volume_m3: float
    largest_fall_m: float | None
    last_places: tuple[LastPlace, ...]
    warnings: tuple[RuleWarning, ...]
    method: str = FILL_ORDER_METHOD
    method_version: str = FILL_ORDER_VERSION

    @property
    def title(self) -> str:
        """What the result is, in a few words."""
        if self.method == FILL_ORDER_METHOD:
            return "order of filling, preview"
        return "calculated filling"

    @property
    def last_places_share(self) -> float:
        """The part of the metal in all last places: about :data:`LAST_SHARE`, more or less by up to
        half a voxel layer, and more on a very coarse grid."""
        return math.fsum(place.volume_m3 for place in self.last_places) / self.poured_volume_m3

    @property
    def end_time_s(self) -> float:
        """The poured volume over the given flow, to scale :attr:`fill_time_s`. Not a result."""
        return self.poured_volume_m3 / self.flow_m3_per_s

    def to_provenance(self) -> dict[str, Any]:
        """JSON-serializable inputs, method and warnings."""
        limits = {
            "max_jet_height_ratio": MAX_JET_HEIGHT_RATIO,
            "min_height_to_width": MIN_HEIGHT_TO_WIDTH,
        }
        return {
            "method": self.method,
            "method_version": self.method_version,
            "approximate": True,
            "grid": self.grid.to_provenance(),
            "up": list(self.up),
            "flow_m3_per_s": self.flow_m3_per_s,
            "gravity_m_per_s2": self.gravity_m_per_s2,
            "ingates": [
                {
                    "point_m": list(ingate.given.point_m),
                    "area_m2": ingate.given.area_m2,
                    "voxel": list(ingate.voxel),
                    "flow_share": ingate.flow_share,
                }
                for ingate in self.ingates
            ],
            **(limits if self.method == FILL_ORDER_METHOD else {}),
            "warnings": [warning_provenance(warning) for warning in self.warnings],
        }


def fill_order(
    grid: VoxelGrid,
    up: Sequence[float],
    flow_m3_per_s: float,
    ingates: Sequence[FillIngate],
    *,
    gravity_m_per_s2: float | None = None,
) -> FillOrder:
    """The order in which the metal of ``grid`` fills (module docstring).

    Args:
        grid: Voxel grid of everything the metal fills.
        up: Direction to the mold top, against gravity; along an axis of the grid.
        flow_m3_per_s: Volume flow of all ingates together, constant over the pour. Where it is
            not, give the largest: the limit of the ingate velocity needs the peak.
        ingates: At least one.
        gravity_m_per_s2: Gravitational acceleration, only to check the ingate velocity.

    Raises:
        TypeError: A number is not a real number.
        ValueError: The grid has no metal, a number is not positive and finite, ``up`` is not
            along an axis, there is no ingate, only some ingates have an area, or a number is so
            extreme that the times or areas are not finite.
    """
    axis, upward = _up_axis(up)
    flow = _positive(flow_m3_per_s, "flow_m3_per_s")
    gravity = None if gravity_m_per_s2 is None else _positive(gravity_m_per_s2, "gravity_m_per_s2")
    if not grid.mask.any():
        raise ValueError("no voxel lies inside the casting; use a finer voxel spacing")
    placed = _placed(grid, _checked_ingates(ingates))

    # The native code wants the lowest layer first.
    def height_first(array: NDArray[Any]) -> NDArray[Any]:
        turned = np.moveaxis(array, axis, 0)
        return turned if upward else turned[::-1]

    metal = np.ascontiguousarray(height_first(grid.mask))
    cells = []
    for ingate in placed:
        layer = ingate.voxel[axis] if upward else grid.shape[axis] - 1 - ingate.voxel[axis]
        across = [n for i, n in enumerate(ingate.voxel) if i != axis]
        cells.append(int(np.ravel_multi_index((layer, *across), metal.shape)))
    reached, fall_layers, refused = native_fill_order(
        metal,
        np.array(cells, dtype=np.int64),
        np.array([ingate.flow_share for ingate in placed], dtype=np.float64),
    )
    # Views of the same axes: writing through ``height_first`` puts every voxel back in its place.
    poured = np.empty(grid.shape, dtype=np.float64)
    height_first(poured)[...] = reached.reshape(metal.shape)
    del reached, metal
    wet = np.isfinite(poured)
    total = float(np.count_nonzero(wet)) + refused
    if not math.isfinite(total * (grid.voxel_volume_m3 / flow)):
        raise ValueError(f"flow_m3_per_s is too small for this casting, got {flow!r}")
    places = last_places(grid, poured, wet, total)
    poured *= grid.voxel_volume_m3 / flow
    poured.flags.writeable = False
    fall_m = fall_layers * grid.spacing_m[axis]
    unreached = 1.0 - np.count_nonzero(wet) / grid.inside_count
    return FillOrder(
        grid=grid,
        up=_unit(axis, upward),
        flow_m3_per_s=flow,
        gravity_m_per_s2=gravity,
        ingates=placed,
        fill_time_s=poured,
        poured_volume_m3=total * grid.voxel_volume_m3,
        largest_fall_m=fall_m,
        last_places=places,
        warnings=_warnings(
            grid, axis, flow, gravity, placed, fall_m, unreached=unreached, refused=refused / total
        ),
    )


def _positive(value: float, name: str) -> float:
    number = real_number_as_float(value, name)
    if not (math.isfinite(number) and number > 0.0):
        raise ValueError(f"{name} must be positive and finite, got {number!r}")
    return number


def _unit(axis: int, upward: bool) -> Point:
    x, y, z = ((1.0 if upward else -1.0) if i == axis else 0.0 for i in range(3))
    return x, y, z


def _up_axis(up: Sequence[float]) -> tuple[int, bool]:
    """The axis that is up, and whether up is its positive direction."""
    vector = [real_number_as_float(value, "up") for value in up]
    if len(vector) != 3 or not all(math.isfinite(value) for value in vector) or not any(vector):
        raise ValueError(f"up must be a finite vector (x, y, z) other than zero, got {vector}")
    axis = max(range(3), key=lambda i: abs(vector[i]))
    if any(abs(v / vector[axis]) > _AXIS_TOLERANCE for i, v in enumerate(vector) if i != axis):
        raise ValueError(
            f"up must lie along an axis of the voxel grid, got {vector}: turn the model first"
        )
    return axis, vector[axis] > 0.0


def _checked_ingates(ingates: Sequence[FillIngate]) -> list[FillIngate]:
    if not ingates:
        raise ValueError("at least one ingate is needed")
    if len({ingate.area_m2 is None for ingate in ingates}) > 1:
        raise ValueError("give an area for every ingate or for none")
    checked = []
    for ingate in ingates:
        x, y, z = (real_number_as_float(value, "point_m") for value in ingate.point_m)
        if not all(math.isfinite(value) for value in (x, y, z)):
            raise ValueError(f"point_m must be finite, got {(x, y, z)}")
        area = None if ingate.area_m2 is None else _positive(ingate.area_m2, "area_m2")
        checked.append(FillIngate((x, y, z), area))
    return checked


def _placed(grid: VoxelGrid, ingates: Sequence[FillIngate]) -> tuple[PlacedIngate, ...]:
    areas = [1.0 if ingate.area_m2 is None else ingate.area_m2 for ingate in ingates]
    total = sum(areas)
    if not math.isfinite(total):
        raise ValueError("the areas of the ingates are too large")
    centers = [grid.centers_m(axis) for axis in range(3)]
    placed = []
    for ingate, area in zip(ingates, areas, strict=True):
        voxel = _nearest_metal(grid.mask, centers, ingate.point_m)
        x, y, z = (float(centers[axis][voxel[axis]]) for axis in range(3))
        placed.append(PlacedIngate(ingate, voxel, (x, y, z), area / total))
    return tuple(placed)


def _nearest_metal(
    mask: NDArray[np.bool_], centers: Sequence[NDArray[np.float64]], point: Point
) -> tuple[int, int, int]:
    """The metal voxel whose center is nearest to the point; the first of equal ones."""
    with np.errstate(over="ignore"):  # a point too far away gives infinity, refused below
        x, y, z = ((c - p) ** 2 for c, p in zip(centers, point, strict=True))
        across = y[:, None] + z[None, :]
    best, nearest = math.inf, (0, 0, 0)
    # One plane at a time, from the nearest one on, so that most planes need no look.
    for i in np.argsort(x, kind="stable").tolist():
        if x[i] >= best:
            break
        distances = np.where(mask[i], across, math.inf)
        flat = int(np.argmin(distances))
        j, k = divmod(flat, mask.shape[2])
        if x[i] + distances[j, k] < best:
            best, nearest = float(x[i] + distances[j, k]), (i, j, k)
    if not math.isfinite(best):
        raise ValueError(f"the ingate at {point} m is too far from the casting")
    return nearest


def last_places(
    grid: VoxelGrid, poured: NDArray[np.float64], wet: NDArray[np.bool_], total: float
) -> tuple[LastPlace, ...]:
    """The connected voxels above the last share of the metal, the latest first.

    Args:
        grid: the voxel grid.
        poured: per voxel the metal poured when it fills, in voxels.
        wet: the voxels that fill; ``poured`` counts only there.
        total: all metal poured, in voxels.
    """
    from scipy import ndimage  # heavy: keep it off the import path of the app and the CLI

    late = np.zeros(grid.shape, dtype=bool)
    np.greater(poured, (1.0 - LAST_SHARE) * total, out=late, where=wet)
    if not late.any():  # a coarse grid: the last level alone holds more, take it whole
        late = poured == np.nanmax(poured)
    labels, count = ndimage.label(late)
    places = []
    for label, box in enumerate(ndimage.find_objects(labels), start=1):
        inside = labels[box] == label
        times = np.where(inside, poured[box], -math.inf)
        latest = float(times.max())
        # The voxels of one level can differ in the last bits when several pools joined.
        last = np.argwhere(times >= latest * (1.0 - 1e-12))
        middle = last.mean(axis=0)
        cell = last[int(np.argmin(((last - middle) ** 2).sum(axis=1)))]
        x, y, z = (
            float(grid.origin_m[i] + (box[i].start + cell[i] + 0.5) * grid.spacing_m[i])
            for i in range(3)
        )
        volume = int(np.count_nonzero(inside)) * grid.voxel_volume_m3
        places.append((-latest, -volume, LastPlace((x, y, z), volume, latest / total)))
    assert len(places) == count
    return tuple(place for _, _, place in sorted(places, key=lambda entry: entry[:2]))


def _warnings(
    grid: VoxelGrid,
    axis: int,
    flow_m3_per_s: float,
    gravity_m_per_s2: float | None,
    ingates: Sequence[PlacedIngate],
    fall_m: float,
    *,
    unreached: float,
    refused: float,
) -> tuple[RuleWarning, ...]:
    warnings = []
    extents = [
        int(np.ptp(np.flatnonzero(grid.mask.any(axis=tuple({0, 1, 2} - {i}))))) + 1
        for i in range(3)
    ]
    sizes_m = [n * h for n, h in zip(extents, grid.spacing_m, strict=True)]
    height_m = sizes_m.pop(axis)
    if unreached > 0.0:
        warnings.append(
            RuleWarning(
                code=WarningCode.OUT_OF_RANGE,
                quantity=FILL_UNREACHED_QUANTITY,
                value=unreached,
                valid_range=ValidityRange(min=0.0, max=0.0, unit="1"),
                message=(
                    f"no metal reaches {_percent(unreached)} % of the casting: it is not joined to "
                    "an ingate over voxel faces and has no fill time; give it an ingate, or use a "
                    "finer voxel spacing if a thin wall leads to it"
                ),
            )
        )
    if refused > 0.0:
        warnings.append(
            RuleWarning(
                code=WarningCode.OUT_OF_RANGE,
                quantity=FILL_REFUSED_QUANTITY,
                value=refused,
                valid_range=ValidityRange(min=0.0, max=0.0, unit="1"),
                message=(
                    f"{_percent(refused)} % of the metal found no room: an ingate went on after "
                    "everything joined to it was full, while other parts still filled; the split "
                    "of the flow between the ingates does not fit the casting"
                ),
            )
        )
    if len(ingates) > 1:
        split = "in proportion to their areas" if ingates[0].given.area_m2 else "equally"
        warnings.append(
            RuleWarning(
                code=WarningCode.LOW_CONFIDENCE,
                quantity=FILL_INGATES_QUANTITY,
                value=float(len(ingates)),
                valid_range=ValidityRange(min=1.0, max=1.0, unit="1"),
                message=(
                    f"the flow is divided {split} between {len(ingates)} ingates; the real split "
                    "depends on speed and losses, which this preview does not have, so do not rely "
                    "on where their metal meets"
                ),
            )
        )
    layer_m = grid.spacing_m[axis]
    if fall_m > layer_m * 1.5:  # more than one whole layer
        warnings.append(
            RuleWarning(
                code=WarningCode.LOW_CONFIDENCE,
                quantity=FILL_FALL_QUANTITY,
                value=fall_m,
                valid_range=ValidityRange(min=0.0, max=layer_m, unit="m"),
                message=(
                    f"metal falls or runs down by up to {fall_m * 1e3:.3g} mm from the point of an "
                    "ingate or from a rim; the preview lets it arrive at once and without splashing"
                ),
            )
        )
    height_to_width = height_m / max(sizes_m)
    if height_to_width < MIN_HEIGHT_TO_WIDTH * (1.0 - _AXIS_TOLERANCE):
        ratio, limit = outside_limit_texts(
            height_to_width, MIN_HEIGHT_TO_WIDTH, side="below", value_spec=".2f", limit_spec=".2f"
        )
        warnings.append(
            RuleWarning(
                code=WarningCode.OUT_OF_RANGE,
                quantity=FILL_FLAT_QUANTITY,
                value=height_to_width,
                valid_range=ValidityRange(min=MIN_HEIGHT_TO_WIDTH, max=math.inf, unit="1"),
                message=(
                    f"the casting is flat as it lies in the mold: its height is {ratio} of its "
                    f"width, below {limit} (a limit from our own study, without a source); metal "
                    "can shoot over the floor, which the preview does not show"
                ),
            )
        )
    if gravity_m_per_s2 is None or ingates[0].given.area_m2 is None:
        warnings.append(
            RuleWarning(
                code=WarningCode.LOW_CONFIDENCE,
                quantity=FILL_JET_UNKNOWN_QUANTITY,
                message=(
                    "not checked whether the ingates are too fast for this preview: that needs the "
                    "area of every ingate and the gravitational acceleration"
                ),
            )
        )
        return tuple(warnings)
    # The same for every ingate, because their areas divide the flow.
    velocity = flow_m3_per_s / math.fsum(ingate.given.area_m2 or 0.0 for ingate in ingates)
    jet = velocity * velocity / (2.0 * gravity_m_per_s2 * height_m)
    if not jet <= MAX_JET_HEIGHT_RATIO:
        value, limit = outside_limit_texts(
            jet, MAX_JET_HEIGHT_RATIO, side="above", value_spec=".2g", limit_spec=".2g"
        )
        warnings.append(
            RuleWarning(
                code=WarningCode.OUT_OF_RANGE,
                quantity=FILL_JET_QUANTITY,
                value=jet,
                valid_range=ValidityRange(min=0.0, max=MAX_JET_HEIGHT_RATIO, unit="1"),
                message=(
                    f"the ingates are fast for the height of the casting: S = u^2/(2 g H) = "
                    f"{value}, above {limit} (a limit from our own study, without a source); the "
                    "metal jets and splashes, and the real order can be quite different"
                ),
            )
        )
    return tuple(warnings)


def _percent(share: float) -> str:
    return f"{share * 100.0:.2g}"
