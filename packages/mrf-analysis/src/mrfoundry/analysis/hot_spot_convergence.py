"""Grid convergence of the hot spots: the hot-spot set at spacing h and h/2 (ADR 0011).

ADR 0011 ("To verify") asks for the convergence h vs h/2 of the number and the positions of
the hot spots. :func:`hot_spot_convergence` runs the M0 study
(:func:`~mrfoundry.analysis.convergence.convergence_study`: two grids of the same surface
mesh, requested spacing ``h`` and ``h / 2``, same alignment), finds the hot spots on both
distance fields with :func:`~mrfoundry.analysis.hot_spots.find_hot_spots` and compares the
two sets with :func:`compare_hot_spots`:

* the number of hot spots at both spacings;
* the matched pairs, with the shift of the reported position and the change of the
  inscribed radius;
* the hot spots without a match on either grid.

When the counts differ or a hot spot is unmatched, the hot-spot set depends on the grid,
and the comparison carries a warning (rule 11).

Matching
--------

Every hot spot of the coarse grid is paired with the hot spot of the fine grid whose
reported position (:attr:`~mrfoundry.analysis.hot_spots.HotSpot.position_m`) is nearest.
The pair is a match only when the distance between the two positions is at most the
**match tolerance** of the pair (see below). A fine hot spot can be matched once: when two
coarse hot spots have the same nearest fine hot spot, the closer one gets it (ties go to
the lower zone label), and the other is unmatched; it is not moved on to its second
nearest, because then it would not be paired with the nearest one. Every fine hot spot that
no coarse hot spot matched is unmatched.

Match tolerance
---------------

The tolerance is derived from the grids, separately for every hot spot, as an upper bound
on how far the true location of the hot spot can lie from its reported position on that
grid (its **reach** ``r``). If the coarse and the fine hot spot describe the same true
maximum ``x*`` of the distance to the surface, the triangle inequality gives
``|p_coarse - p_fine| <= |p_coarse - x*| + |x* - p_fine| <= r_coarse + r_fine``, so the
tolerance of a pair is ``r_coarse + r_fine``. A larger distance means that the two hot
spots cannot be the same one, as far as the two grids can tell.

The reach of one hot spot follows from the accuracy of the distance field
(:mod:`.hot_spots`, "Threshold"). Let ``R`` be the true inscribed radius at ``x*``, ``g``
the voxel diagonal ``|spacing|`` of the grid, ``c`` the center of the voxel that holds
``x*`` and ``D`` the distance field of the grid:

1. Every point of a voxel lies within half a diagonal of its center
   (:data:`CELL_REACH_DIAGONALS`), so ``|x* - c| <= g / 2``. The true distance is
   1-Lipschitz, so the true distance at ``c`` is at least ``R - g / 2``.
2. The field never underestimates the true distance, so ``D(c) >= R - g / 2``.
3. The field overestimates the true distance by up to about half a diagonal, so the peak
   of the hot spot is at most ``R + g / 2``.
4. Together: ``D(c) >= D_peak - g``. The voxel ``c`` therefore lies in the **position
   region** of the hot spot: the connected set of voxels of its feeding zone, containing
   the peak, whose distance is at least ``D_peak - g``
   (:data:`POSITION_REGION_DEPTH_DIAGONALS` = 1 diagonal, the sum of the two half
   diagonals of steps 2 and 3). With the default prominence threshold (one diagonal) the
   position region is the core of the hot spot.

Hence ``|p - x*| <= |p - c| + |c - x*| <= max over the region of |p - v| + g / 2``: the
reach is the largest distance from the reported position to a voxel center of the
position region plus half a voxel diagonal. It is a few voxel diagonals for a compact hot
spot (2.5 diagonals for a cube whose faces lie on voxel faces) and spans the mid-plane of a
plate or the axis of a bar, where the position of the hot spot is not determined by the
geometry either. The bound inherits the "about" of step 3 (an approximate bound in
:mod:`.hot_spots`, "Threshold") and assumes that the voxel ``c`` lies in the feeding zone of
the hot spot and is connected to its peak above ``D_peak - g``. It is a numerical
tolerance derived from the grids, not a physical constant.

The inscribed radius of a pair is reported as a change, not checked against a bound: the
convergence of the maximum of the distance field is the M0 study.

All quantities are SI. Nothing here is a physical constant.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final, Literal

import numpy as np
from scipy import ndimage

from mrfoundry.analysis.convergence import REFINEMENT_FACTOR, ConvergenceStudy, convergence_study
from mrfoundry.analysis.hot_spots import (
    HOT_SPOT_METHOD,
    HOT_SPOT_METHOD_VERSION,
    HotSpot,
    HotSpotAnalysis,
    find_hot_spots,
)
from mrfoundry.core.validity import RuleWarning, ValidityRange, WarningCode
from mrfoundry.mesh import DEFAULT_ALIGNMENT, Alignment

if TYPE_CHECKING:
    from mrfoundry.geometry.surface_mesh import SurfaceMesh

__all__ = [
    "CELL_REACH_DIAGONALS",
    "HOT_SPOT_CONVERGENCE_NAME",
    "HOT_SPOT_CONVERGENCE_VERSION",
    "HOT_SPOT_COUNT_CHANGE_QUANTITY",
    "HOT_SPOT_UNMATCHED_QUANTITY",
    "POSITION_REGION_DEPTH_DIAGONALS",
    "GridName",
    "HotSpotComparison",
    "HotSpotConvergence",
    "HotSpotMatch",
    "UnmatchedHotSpot",
    "compare_hot_spots",
    "hot_spot_convergence",
    "position_reach_m",
]

HOT_SPOT_CONVERGENCE_NAME: Final = "mrfoundry.analysis.hot_spot_convergence"
"""Name of this comparison in the provenance."""

HOT_SPOT_CONVERGENCE_VERSION: Final = "1"
"""Version of the comparison. Bump it whenever the same two analyses would give different
matches or warnings."""

CELL_REACH_DIAGONALS: Final = 0.5
"""Largest distance from a voxel center to a point of its voxel, in voxel diagonals: the
half diagonal, a property of the box (module docstring, "Match tolerance", step 1)."""

POSITION_REGION_DEPTH_DIAGONALS: Final = 1.0
"""Depth of the position region below the peak, in voxel diagonals: half a diagonal for
the sampling of the true location (step 2) plus half a diagonal for the overestimate of
the distance field (step 3, :mod:`.hot_spots`, "Threshold"). A numerical tolerance derived
from the grid, not a physical constant (module docstring, "Match tolerance")."""

HOT_SPOT_COUNT_CHANGE_QUANTITY: Final = "hot_spot_count_change"
"""Quantity name of the warning about a different number of hot spots on the two grids
(fine count minus coarse count, valid only at 0)."""

HOT_SPOT_UNMATCHED_QUANTITY: Final = "hot_spot_unmatched"
"""Quantity name of the warning about a hot spot without a match on the other grid."""

GridName = Literal["coarse", "fine"]

_STRUCTURE_26: Final = np.ones((3, 3, 3), dtype=bool)


def _voxel_diagonal_m(analysis: HotSpotAnalysis) -> float:
    return math.sqrt(math.fsum(step * step for step in analysis.field.grid.spacing_m))


def position_reach_m(analysis: HotSpotAnalysis) -> tuple[float, ...]:
    """Reach of every hot spot: a bound on the distance from its reported position to its
    true location (module docstring, "Match tolerance").

    Args:
        analysis: Result of :func:`~mrfoundry.analysis.hot_spots.find_hot_spots`.

    Returns:
        One reach in meters per hot spot, in the order of the zone labels.
    """
    grid = analysis.field.grid
    values = analysis.field.values_m
    spacing = np.asarray(grid.spacing_m, dtype=np.float64)
    origin = np.asarray(grid.origin_m, dtype=np.float64)
    diagonal = _voxel_diagonal_m(analysis)
    depth = POSITION_REGION_DEPTH_DIAGONALS * diagonal
    boxes = ndimage.find_objects(analysis.zones)
    reach: list[float] = []
    for spot in analysis.hot_spots:
        box = boxes[spot.zone - 1]
        assert box is not None  # every zone holds at least its peak voxel
        start = np.array([s.start for s in box], dtype=np.int64)
        candidate = (analysis.zones[box] == spot.zone) & (
            values[box] >= spot.inscribed_radius_m - depth
        )
        labels, _ = ndimage.label(candidate, structure=_STRUCTURE_26)
        peak = tuple(int(i) for i in np.asarray(spot.peak_index, dtype=np.int64) - start)
        region = np.argwhere(labels == labels[peak]) + start
        centers = origin + (region + 0.5) * spacing
        farthest = float(np.linalg.norm(centers - np.asarray(spot.position_m), axis=1).max())
        reach.append(farthest + CELL_REACH_DIAGONALS * diagonal)
    return tuple(reach)


@dataclass(frozen=True)
class HotSpotMatch:
    """A hot spot of the coarse grid matched to one of the fine grid.

    Attributes:
        coarse_zone: Zone label of the hot spot on the coarse grid.
        fine_zone: Zone label of the hot spot on the fine grid.
        coarse_position_m: Reported position on the coarse grid.
        fine_position_m: Reported position on the fine grid.
        shift_m: Distance between the two positions.
        coarse_reach_m: Reach of the coarse hot spot (:func:`position_reach_m`).
        fine_reach_m: Reach of the fine hot spot.
        coarse_inscribed_radius_m: Inscribed radius on the coarse grid.
        fine_inscribed_radius_m: Inscribed radius on the fine grid.
    """

    coarse_zone: int
    fine_zone: int
    coarse_position_m: tuple[float, float, float]
    fine_position_m: tuple[float, float, float]
    shift_m: float
    coarse_reach_m: float
    fine_reach_m: float
    coarse_inscribed_radius_m: float
    fine_inscribed_radius_m: float

    @property
    def tolerance_m(self) -> float:
        """Match tolerance of the pair: the sum of the two reaches."""
        return self.coarse_reach_m + self.fine_reach_m

    @property
    def radius_change_m(self) -> float:
        """Inscribed radius on the fine grid minus the one on the coarse grid."""
        return self.fine_inscribed_radius_m - self.coarse_inscribed_radius_m

    def to_provenance(self) -> dict[str, Any]:
        """JSON-serializable record of the match."""
        return {
            "zones": {"coarse": self.coarse_zone, "fine": self.fine_zone},
            "position_m": {
                "coarse": list(self.coarse_position_m),
                "fine": list(self.fine_position_m),
            },
            "shift_m": self.shift_m,
            "reach_m": {"coarse": self.coarse_reach_m, "fine": self.fine_reach_m},
            "tolerance_m": self.tolerance_m,
            "inscribed_radius_m": {
                "coarse": self.coarse_inscribed_radius_m,
                "fine": self.fine_inscribed_radius_m,
            },
            "radius_change_m": self.radius_change_m,
        }


@dataclass(frozen=True)
class UnmatchedHotSpot:
    """A hot spot without a match on the other grid.

    Attributes:
        grid: The grid the hot spot was found on.
        zone: Its zone label on that grid.
        position_m: Its reported position.
        inscribed_radius_m: Its inscribed radius.
        reach_m: Its reach (:func:`position_reach_m`).
        nearest_zone: Zone label of the nearest hot spot on the other grid, ``None`` when
            the other grid has none.
        nearest_distance_m: Distance to that hot spot.
        nearest_tolerance_m: Match tolerance with that hot spot (the sum of the reaches).
            A distance within it means that the nearest hot spot was matched to a closer
            one.
        warning: The warning about the hot spot (rule 11).
    """

    grid: GridName
    zone: int
    position_m: tuple[float, float, float]
    inscribed_radius_m: float
    reach_m: float
    nearest_zone: int | None
    nearest_distance_m: float | None
    nearest_tolerance_m: float | None
    warning: RuleWarning

    def to_provenance(self) -> dict[str, Any]:
        """JSON-serializable record of the unmatched hot spot."""
        return {
            "grid": self.grid,
            "zone": self.zone,
            "position_m": list(self.position_m),
            "inscribed_radius_m": self.inscribed_radius_m,
            "reach_m": self.reach_m,
            "nearest_zone": self.nearest_zone,
            "nearest_distance_m": self.nearest_distance_m,
            "nearest_tolerance_m": self.nearest_tolerance_m,
        }


def _warning_to_dict(warning: RuleWarning) -> dict[str, Any]:
    return {
        "code": warning.code.value,
        "quantity": warning.quantity,
        "value": warning.value,
        "message": warning.message,
    }


@dataclass(frozen=True, eq=False)
class HotSpotComparison:
    """Result of :func:`compare_hot_spots`.

    Attributes:
        coarse: Hot spots on the coarse grid (spacing h).
        fine: Hot spots on the fine grid (spacing h/2).
        coarse_reach_m: Reach of every coarse hot spot, in the order of the zone labels.
        fine_reach_m: Reach of every fine hot spot.
        matches: Matched pairs, in the order of the coarse zone labels.
        unmatched_coarse: Coarse hot spots without a match, in the order of the zone labels.
        unmatched_fine: Fine hot spots without a match, in the order of the zone labels.
        warnings: Warnings of the comparison (rule 11): the count change first, then the
            unmatched hot spots, coarse first. The warnings of the two analyses are not
            repeated here.
    """

    coarse: HotSpotAnalysis
    fine: HotSpotAnalysis
    coarse_reach_m: tuple[float, ...]
    fine_reach_m: tuple[float, ...]
    matches: tuple[HotSpotMatch, ...]
    unmatched_coarse: tuple[UnmatchedHotSpot, ...]
    unmatched_fine: tuple[UnmatchedHotSpot, ...]
    warnings: tuple[RuleWarning, ...]

    @property
    def coarse_count(self) -> int:
        """Number of hot spots on the coarse grid."""
        return len(self.coarse.hot_spots)

    @property
    def fine_count(self) -> int:
        """Number of hot spots on the fine grid."""
        return len(self.fine.hot_spots)

    @property
    def count_change(self) -> int:
        """Fine count minus coarse count."""
        return self.fine_count - self.coarse_count

    @property
    def agrees(self) -> bool:
        """Whether every hot spot of each grid is matched to one of the other."""
        return not self.unmatched_coarse and not self.unmatched_fine

    @property
    def has_warnings(self) -> bool:
        """Whether the comparison carries at least one warning."""
        return bool(self.warnings)

    @property
    def max_shift_m(self) -> float | None:
        """Largest position shift of a matched pair, ``None`` without a match."""
        return max((m.shift_m for m in self.matches), default=None)

    def to_provenance(self) -> dict[str, Any]:
        """JSON-serializable record of the comparison (without the two analyses)."""
        return {
            "name": HOT_SPOT_CONVERGENCE_NAME,
            "version": HOT_SPOT_CONVERGENCE_VERSION,
            "position_region_depth_diagonals": POSITION_REGION_DEPTH_DIAGONALS,
            "cell_reach_diagonals": CELL_REACH_DIAGONALS,
            "counts": {"coarse": self.coarse_count, "fine": self.fine_count},
            "reach_m": {"coarse": list(self.coarse_reach_m), "fine": list(self.fine_reach_m)},
            "matches": [m.to_provenance() for m in self.matches],
            "unmatched": {
                "coarse": [u.to_provenance() for u in self.unmatched_coarse],
                "fine": [u.to_provenance() for u in self.unmatched_fine],
            },
            "agrees": self.agrees,
            "warnings": [_warning_to_dict(w) for w in self.warnings],
        }


def _positions(spots: tuple[HotSpot, ...]) -> np.ndarray[Any, np.dtype[np.float64]]:
    return np.array([spot.position_m for spot in spots], dtype=np.float64).reshape(-1, 3)


def _position_text(position_m: tuple[float, float, float]) -> str:
    return "(" + ", ".join(f"{v:.6g}" for v in position_m) + ") m"


def _unmatched(
    grid: GridName,
    spot: HotSpot,
    reach_m: float,
    distances: np.ndarray[Any, np.dtype[np.float64]],
    other_reach_m: tuple[float, ...],
) -> UnmatchedHotSpot:
    other: GridName = "fine" if grid == "coarse" else "coarse"
    nearest_zone: int | None = None
    nearest_distance: float | None = None
    nearest_tolerance: float | None = None
    if distances.size:
        j = int(np.argmin(distances))
        nearest_zone = j + 1
        nearest_distance = float(distances[j])
        nearest_tolerance = reach_m + other_reach_m[j]
    where = (
        f"hot spot {spot.zone} on the {grid} grid at {_position_text(spot.position_m)} "
        f"(inscribed radius {spot.inscribed_radius_m:.6g} m)"
    )
    if nearest_distance is None or nearest_tolerance is None:
        why = f"the {other} grid has no hot spot"
    elif nearest_distance > nearest_tolerance:
        why = (
            f"the nearest hot spot on the {other} grid ({nearest_zone}) is "
            f"{nearest_distance:.6g} m away, beyond the match tolerance of "
            f"{nearest_tolerance:.6g} m"
        )
    else:
        why = (
            f"the nearest hot spot on the {other} grid ({nearest_zone}) is matched to a closer one"
        )
    warning = RuleWarning(
        code=WarningCode.OUT_OF_RANGE,
        quantity=HOT_SPOT_UNMATCHED_QUANTITY,
        message=f"{where} has no match: {why}; the hot-spot set depends on the grid",
    )
    return UnmatchedHotSpot(
        grid=grid,
        zone=spot.zone,
        position_m=spot.position_m,
        inscribed_radius_m=spot.inscribed_radius_m,
        reach_m=reach_m,
        nearest_zone=nearest_zone,
        nearest_distance_m=nearest_distance,
        nearest_tolerance_m=nearest_tolerance,
        warning=warning,
    )


def compare_hot_spots(coarse: HotSpotAnalysis, fine: HotSpotAnalysis) -> HotSpotComparison:
    """Match the hot spots of two grids of the same casting (module docstring, "Matching").

    Args:
        coarse: Hot spots on the grid with spacing h.
        fine: Hot spots on the grid with spacing h/2.

    Returns:
        The matched pairs, the unmatched hot spots of both grids and the warnings.

    Raises:
        TypeError: If an argument is not a
            :class:`~mrfoundry.analysis.hot_spots.HotSpotAnalysis`.
    """
    for name, analysis in (("coarse", coarse), ("fine", fine)):
        if not isinstance(analysis, HotSpotAnalysis):
            raise TypeError(
                f"compare_hot_spots takes a HotSpotAnalysis as {name}, "
                f"got {type(analysis).__name__}"
            )
    coarse_reach = position_reach_m(coarse)
    fine_reach = position_reach_m(fine)
    coarse_positions = _positions(coarse.hot_spots)
    fine_positions = _positions(fine.hot_spots)
    distance = np.linalg.norm(coarse_positions[:, None, :] - fine_positions[None, :, :], axis=-1)

    # Each coarse hot spot claims its nearest fine hot spot (ties: lower zone) when the pair
    # is within its tolerance; the closest claim wins (ties: lower coarse zone).
    claims: list[tuple[float, int, int]] = []
    if fine_positions.shape[0]:
        for i in range(coarse_positions.shape[0]):
            j = int(np.argmin(distance[i]))
            if distance[i, j] <= coarse_reach[i] + fine_reach[j]:
                claims.append((float(distance[i, j]), i, j))
    matched_coarse: dict[int, int] = {}
    taken: set[int] = set()
    for _, i, j in sorted(claims):
        if j not in taken:
            matched_coarse[i] = j
            taken.add(j)

    matches = tuple(
        HotSpotMatch(
            coarse_zone=i + 1,
            fine_zone=j + 1,
            coarse_position_m=coarse.hot_spots[i].position_m,
            fine_position_m=fine.hot_spots[j].position_m,
            shift_m=float(distance[i, j]),
            coarse_reach_m=coarse_reach[i],
            fine_reach_m=fine_reach[j],
            coarse_inscribed_radius_m=coarse.hot_spots[i].inscribed_radius_m,
            fine_inscribed_radius_m=fine.hot_spots[j].inscribed_radius_m,
        )
        for i, j in sorted(matched_coarse.items())
    )
    unmatched_coarse = tuple(
        _unmatched("coarse", spot, coarse_reach[i], distance[i], fine_reach)
        for i, spot in enumerate(coarse.hot_spots)
        if i not in matched_coarse
    )
    unmatched_fine = tuple(
        _unmatched("fine", spot, fine_reach[j], distance[:, j], coarse_reach)
        for j, spot in enumerate(fine.hot_spots)
        if j not in taken
    )

    warnings: list[RuleWarning] = []
    coarse_count = len(coarse.hot_spots)
    fine_count = len(fine.hot_spots)
    if coarse_count != fine_count:
        warnings.append(
            RuleWarning(
                code=WarningCode.OUT_OF_RANGE,
                quantity=HOT_SPOT_COUNT_CHANGE_QUANTITY,
                value=float(fine_count - coarse_count),
                valid_range=ValidityRange(min=0.0, max=0.0, unit="1"),
                message=(
                    f"the number of hot spots changes from {coarse_count} on the coarse grid "
                    f"(voxel diagonal {_voxel_diagonal_m(coarse):.6g} m) to {fine_count} on "
                    f"the fine grid (voxel diagonal {_voxel_diagonal_m(fine):.6g} m); the "
                    "hot-spot set depends on the grid"
                ),
            )
        )
    warnings.extend(u.warning for u in unmatched_coarse)
    warnings.extend(u.warning for u in unmatched_fine)
    return HotSpotComparison(
        coarse=coarse,
        fine=fine,
        coarse_reach_m=coarse_reach,
        fine_reach_m=fine_reach,
        matches=matches,
        unmatched_coarse=unmatched_coarse,
        unmatched_fine=unmatched_fine,
        warnings=tuple(warnings),
    )


@dataclass(frozen=True, eq=False)
class HotSpotConvergence:
    """Result of :func:`hot_spot_convergence`.

    Attributes:
        study: The distance-field study at h and h/2 (grids, fields, maximum and volume).
        comparison: The hot spots on both grids and their comparison.
        min_prominence_m: The prominence threshold given for both grids, or ``None`` when
            each grid used its default (:mod:`.hot_spots`, "Threshold").
    """

    study: ConvergenceStudy
    comparison: HotSpotComparison
    min_prominence_m: float | None = None

    @property
    def coarse(self) -> HotSpotAnalysis:
        """Hot spots on the grid with spacing h."""
        return self.comparison.coarse

    @property
    def fine(self) -> HotSpotAnalysis:
        """Hot spots on the grid with spacing h/2."""
        return self.comparison.fine

    @property
    def warnings(self) -> tuple[RuleWarning, ...]:
        """All warnings (rule 11): the study's, the hot spots' (coarse first), then the
        comparison's."""
        return (
            self.study.warnings
            + self.coarse.warnings
            + self.fine.warnings
            + self.comparison.warnings
        )

    @property
    def has_warnings(self) -> bool:
        """Whether any part of the study carries a warning."""
        return bool(self.warnings)

    def to_provenance(self) -> dict[str, Any]:
        """JSON-serializable record of both grids, both hot-spot sets and the comparison."""
        return {
            "requested_spacing_m": list(self.study.requested_spacing_m),
            "refinement_factor": REFINEMENT_FACTOR,
            "hot_spot_method": {"name": HOT_SPOT_METHOD, "version": HOT_SPOT_METHOD_VERSION},
            "min_prominence_m": self.min_prominence_m,
            "study": self.study.to_provenance(),
            "hot_spots": {
                "coarse": self.coarse.to_provenance(),
                "fine": self.fine.to_provenance(),
            },
            "comparison": self.comparison.to_provenance(),
        }


def hot_spot_convergence(
    surface_mesh: SurfaceMesh,
    spacing_m: float | tuple[float, float, float],
    *,
    alignment: Alignment = DEFAULT_ALIGNMENT,
    min_prominence_m: float | None = None,
    min_voxels_across_wall: float | None = None,
    parallel: int = 1,
) -> HotSpotConvergence:
    """Find the hot spots at spacing h and h/2 and compare the two sets (module docstring).

    Args:
        surface_mesh: Watertight surface mesh in meters.
        spacing_m: Coarse voxel spacing h, one value or one per axis.
        alignment: Grid placement used for both grids.
        min_prominence_m: Prominence threshold for both grids; ``None`` uses the default of
            each grid (one voxel diagonal of that grid), so a hot spot whose prominence lies
            between the two defaults is found only on the fine grid.
        min_voxels_across_wall: Required voxels across the thinnest wall (see
            :func:`~mrfoundry.analysis.convergence.convergence_study`).
        parallel: Number of threads of the distance transform.

    Returns:
        The study with the comparison of the hot spots.

    Raises:
        ValueError: For an invalid spacing or threshold, or for any error of the grid
            generator.
    """
    if min_prominence_m is not None and not (
        math.isfinite(min_prominence_m) and min_prominence_m >= 0.0
    ):
        raise ValueError(f"min_prominence_m must be finite and >= 0, got {min_prominence_m}")
    study = convergence_study(
        surface_mesh,
        spacing_m,
        alignment=alignment,
        min_voxels_across_wall=min_voxels_across_wall,
        parallel=parallel,
    )
    coarse = find_hot_spots(study.coarse.field, min_prominence_m=min_prominence_m)
    fine = find_hot_spots(study.fine.field, min_prominence_m=min_prominence_m)
    return HotSpotConvergence(
        study=study,
        comparison=compare_hot_spots(coarse, fine),
        min_prominence_m=min_prominence_m,
    )
