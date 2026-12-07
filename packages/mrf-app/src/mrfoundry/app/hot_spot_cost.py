"""Indicative cost of the hot spot step, estimated before the step starts.

A pure function of the number of inside voxels of the shown analysis
(``ShownAnalysis.inside_count``, known from the grid before the step runs). No Qt, no
user-visible text: the window decides how to word a warning (rule 1: units are SI here,
bytes and seconds; conversion to GiB is for the text only).

The default thresholds come only from ``docs/measurements/hot-spots.md``, section "For a
GUI warning threshold" (lines 102-110), and are **indicative**, as that page says: a
suggestion for the humans, not a decision, measured on one loaded machine, plain and
tilted test shapes, not real castings.

* :data:`DEFAULT_TIME_WARNING_VOXELS` = 5e6: "10 s or more from about 5e6 inside voxels"
  (lines 106-107).
* :data:`DEFAULT_MEMORY_BYTES_PER_VOXEL` = 240: "the upper measured value (about 240 B per
  inside voxel at 3e6 to 5e6) if memory is the criterion" (lines 109-110). The page says
  one B/voxel figure is not reliable (it varies by a factor of three between shapes), so
  the result is an upper estimate of the measured range, not a prediction.
* :data:`TIME_AT_WARNING_VOXELS_S` = 10 s: the time quoted for that size. The page gives
  no time model between sizes ("the time grows faster than the voxel count when the field
  has many maxima"), so below the threshold no time is estimated, and at or above it the
  value is only a lower bound.

The thresholds are parameters of the call; the constants are only defaults.
"""

from __future__ import annotations

from dataclasses import dataclass

__all__ = [
    "DEFAULT_MEMORY_BYTES_PER_VOXEL",
    "DEFAULT_TIME_WARNING_VOXELS",
    "TIME_AT_WARNING_VOXELS_S",
    "HotSpotCost",
    "hot_spot_step_cost",
]

# docs/measurements/hot-spots.md:106-107 ("10 s or more from about 5e6 inside voxels").
DEFAULT_TIME_WARNING_VOXELS: int = 5_000_000
# docs/measurements/hot-spots.md:109-110 ("about 240 B per inside voxel").
DEFAULT_MEMORY_BYTES_PER_VOXEL: int = 240
# docs/measurements/hot-spots.md:106 ("10 s or more").
TIME_AT_WARNING_VOXELS_S: float = 10.0


@dataclass(frozen=True)
class HotSpotCost:
    """Indicative cost of the step for one inside voxel count (SI units)."""

    inside_voxels: int
    # Lower bound of the step time in seconds; None below the warning threshold, where
    # the measurement page gives no time.
    time_lower_bound_s: float | None
    # Upper estimate of the step memory in bytes (measured upper B/voxel times voxels).
    memory_upper_bytes: int
    # True when the inside voxel count reaches the time warning threshold.
    warn: bool


def hot_spot_step_cost(
    inside_voxels: int,
    *,
    time_warning_voxels: int = DEFAULT_TIME_WARNING_VOXELS,
    memory_bytes_per_voxel: int = DEFAULT_MEMORY_BYTES_PER_VOXEL,
) -> HotSpotCost:
    """Estimate the hot spot step cost from the inside voxel count.

    ``inside_voxels`` must be a non-negative integer; ``time_warning_voxels`` and
    ``memory_bytes_per_voxel`` must be positive. Otherwise ``ValueError``.
    """
    if inside_voxels < 0:
        raise ValueError(f"inside_voxels must be >= 0, got {inside_voxels!r}")
    if time_warning_voxels <= 0:
        raise ValueError(f"time_warning_voxels must be > 0, got {time_warning_voxels!r}")
    if memory_bytes_per_voxel <= 0:
        raise ValueError(f"memory_bytes_per_voxel must be > 0, got {memory_bytes_per_voxel!r}")
    warn = inside_voxels >= time_warning_voxels
    return HotSpotCost(
        inside_voxels=inside_voxels,
        time_lower_bound_s=TIME_AT_WARNING_VOXELS_S if warn else None,
        memory_upper_bytes=inside_voxels * memory_bytes_per_voxel,
        warn=warn,
    )
