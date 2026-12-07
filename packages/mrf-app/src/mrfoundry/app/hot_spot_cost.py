"""Indicative cost of the hot spot step, estimated before the step starts.

A pure function of the number of inside voxels of the shown analysis
(``ShownAnalysis.inside_count``, known from the grid before the step runs). No Qt, no
user-visible text: the window decides how to word a warning (rule 1: units are SI here,
bytes and seconds; conversion to GiB is for the text only).

Every number comes from the measurement table in ``docs/measurements/hot-spots.md``
(section "Result") and from its section "For a GUI warning threshold". They are
**indicative**, as that page says: measured on one loaded machine, plain and tilted test
shapes, not real castings. The memory figures are peaks polled every 5 ms, so they are
lower bounds of the true peak; nothing here is a prediction or a limit.

* :data:`DEFAULT_TIME_WARNING_VOXELS` = 5e6: the size from which the page suggests
  warning ("a warning at 5e6 inside voxels would not be early on this machine").
* :data:`TIME_RANGE_AT_WARNING_S` = (5.66, 12.50) s: the measured step times of the three
  table rows at or above 5e6 inside voxels (block 1.0e7: 5.66 s; tilted cylinder 5.0e6:
  9.65 s; tilted plate 5.0e6: 12.50 s). The page gives no time model between sizes ("the
  time grows faster than the voxel count when the field has many maxima"), so below the
  threshold no time is given.
* :data:`DEFAULT_MEMORY_BYTES_PER_VOXEL` = 592: the highest measured value (tilted
  cylinder, 1.0e6 inside voxels, 570 MiB). The B/voxel figure differs between shapes by
  about 4x at 1.0e6 and about 2.3x at 3.0e6 and falls with size, so one figure is not a
  prediction: it is the largest seen, and it over-estimates large models (828 MiB were
  measured at 5.0e6, where this gives about 2.8 GiB). The earlier 240 B/voxel holds only
  for 3e6 to 5e6 inside voxels (it would give 231 MiB at 1.0e6, where 570 MiB were
  measured), so it is not the default.
* :data:`MEASURED_VOXELS_RANGE` = (1 009 714, 5 023 517): the inside voxel counts covered
  by every shape of the table: from the smallest count of the table to the smallest of the
  three shapes' largest counts (tilted plate 5 023 517; tilted cylinder 5 037 498; block
  10 091 250). ``outside_measured_range`` is True outside it, where the numbers are an
  extrapolation. Above it only the block was measured, up to
  :data:`BLOCK_ONLY_MAX_VOXELS` = 10 091 250 (the tilted shapes did not fit the 2.0 GB cap at
  1e7, "Not run" in the page), so there the time range is not an upper bound for tilted
  shapes (the plate went from 5.75 s at 3.0e6 to 12.50 s at 5.0e6):
  ``only_block_measured`` is True between the two.

The thresholds are parameters of the call; the constants are only defaults.
"""

from __future__ import annotations

from dataclasses import dataclass

__all__ = [
    "BLOCK_ONLY_MAX_VOXELS",
    "DEFAULT_MEMORY_BYTES_PER_VOXEL",
    "DEFAULT_TIME_WARNING_VOXELS",
    "MEASURED_VOXELS_RANGE",
    "TIME_RANGE_AT_WARNING_S",
    "HotSpotCost",
    "hot_spot_step_cost",
]

# docs/measurements/hot-spots.md, "For a GUI warning threshold": warning at 5e6.
DEFAULT_TIME_WARNING_VOXELS: int = 5_000_000
# Highest B/voxel of the "Result" table (tilted_cylinder, 1 010 137 inside voxels).
DEFAULT_MEMORY_BYTES_PER_VOXEL: int = 592
# "Result" table, rows with 5e6 inside voxels or more: block 1e7 (5.66 s), tilted_cylinder
# 5e6 (9.65 s), tilted_plate 5e6 (12.50 s). (min, max) of the medians.
TIME_RANGE_AT_WARNING_S: tuple[float, float] = (5.66, 12.50)
# "Result" table: smallest inside voxel count (tilted_plate 1 009 714) to the smallest of the
# three shapes' largest counts (tilted_plate 5 023 517), i.e. the range every shape covers.
MEASURED_VOXELS_RANGE: tuple[int, int] = (1_009_714, 5_023_517)
# "Result" table: largest inside voxel count (block 10 091 250); above MEASURED_VOXELS_RANGE
# only the block was measured.
BLOCK_ONLY_MAX_VOXELS: int = 10_091_250


@dataclass(frozen=True)
class HotSpotCost:
    """Indicative cost of the step for one inside voxel count (SI units)."""

    inside_voxels: int
    # (min, max) of the measured step times in seconds at or above the warning threshold;
    # None below it, where the measurement page gives no time.
    time_range_s: tuple[float, float] | None
    # Inside voxels times the highest measured B/voxel (an order of magnitude, see the
    # module docstring), not a prediction and not a limit.
    memory_estimate_bytes: int
    # True when the inside voxel count reaches the time warning threshold.
    warn: bool
    # True when the inside voxel count is outside the range every shape was measured in.
    outside_measured_range: bool
    # True between the end of MEASURED_VOXELS_RANGE and BLOCK_ONLY_MAX_VOXELS: only the
    # axis-aligned block was measured there; tilted shapes did not fit the 2.0 GB cap.
    only_block_measured: bool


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
    low, high = MEASURED_VOXELS_RANGE
    return HotSpotCost(
        inside_voxels=inside_voxels,
        time_range_s=TIME_RANGE_AT_WARNING_S if warn else None,
        memory_estimate_bytes=inside_voxels * memory_bytes_per_voxel,
        warn=warn,
        outside_measured_range=not low <= inside_voxels <= high,
        only_block_measured=high < inside_voxels <= BLOCK_ONLY_MAX_VOXELS,
    )
