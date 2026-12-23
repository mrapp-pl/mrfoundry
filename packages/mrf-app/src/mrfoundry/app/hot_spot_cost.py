"""Indicative cost of the hot spot step, estimated before the step starts.

A pure function of the number of inside voxels of the shown analysis
(``ShownAnalysis.inside_count``, known from the grid before the step runs). No Qt, no
user-visible text: the window decides how to word a warning (rule 1: units are SI here,
bytes and seconds; conversion to GiB is for the text only). The two factors the texts
share are defined here once: :data:`BYTES_PER_GIB` for that conversion and
:data:`REFINEMENT_VOXEL_FACTOR` (the cube of
:data:`mrfoundry.analysis.convergence.REFINEMENT_FACTOR`) for the voxel count at h/2.

Every number comes from ``docs/measurements/hot-spots.md``. For the hot spot step, the
time and memory figures come from the table "Windows, step (find_hot_spots + zone_moduli)"
of the section "Re-measured after #377 and #378 (2026-12-08)" (the second measurement on
the machine of the first one; raw data in
``docs/measurements/data/after-377-378-2026-12-08/bench_hs_measure_b377_*.json``), the
voxel ranges from the table "Result" and the threshold from the section "For a GUI warning
threshold". They are **indicative**, as that page says: measured on one loaded machine,
plain and tilted test shapes, not real castings. The memory figures are peaks polled every
5 ms, so they are lower bounds of the true peak; nothing here is a prediction or a limit.

* :data:`DEFAULT_TIME_WARNING_VOXELS` = 5e6: the size from which the page suggests
  warning ("a warning at 5e6 inside voxels would not be early on this machine").
* :data:`TIME_RANGE_AT_WARNING_S` = (4.62, 10.37) s: the measured step times of the three
  rows of the second measurement at or above 5e6 inside voxels (block 1.0e7: 4.62 s;
  tilted cylinder 5.0e6: 8.19 s; tilted plate 5.0e6: 10.37 s; the page: "the time range of
  the rows at or above 5e6 inside voxels is 4.62 to 10.37 s"). The page gives no time
  model between sizes ("the time grows faster than the voxel count when the field has many
  maxima"), so below the threshold no time is given.
* :data:`DEFAULT_MEMORY_BYTES_PER_VOXEL` = 88.2: the highest measured value of the second
  measurement (tilted cylinder, 1.0e6 inside voxels, 85 MiB; the page: "The highest
  B/voxel of the table is now 88.2"). The B/voxel figure differs between shapes by about
  2.3x at 1.0e6 (37.8 to 88.2) and about 1.9x at 3.0e6 (36.7 to 69.9), so one figure is not
  a prediction: it is the largest seen (rounded as on the page; the raw median is 88.21, so
  the estimate is 0.02 % below the peak of that one row), and it over-estimates large
  models (334 MiB were measured for the tilted cylinder at 5.0e6, where this gives about
  424 MiB). The first
  measurement's 592 B/voxel (2026-12-07, before #377 and #378) no longer holds.
* :data:`MEASURED_VOXELS_RANGE` = (1 009 714, 5 023 517): the inside voxel counts covered
  by every shape of the table: from the smallest count of the table to the smallest of the
  three shapes' largest counts (tilted plate 5 023 517; tilted cylinder 5 037 498; block
  10 091 250). ``outside_measured_range`` is True outside it, where the numbers are an
  extrapolation. Above it only the block was measured, up to
  :data:`BLOCK_ONLY_MAX_VOXELS` = 10 091 250 (the tilted shapes did not fit the 2.0 GB cap at
  1e7, "Not run" in the page), so there the time range is not an upper bound for tilted
  shapes (in the second measurement the plate went from 8.47 s at 3.0e6 to 10.37 s at 5.0e6):
  ``only_block_measured`` is True between the two.

The thresholds are parameters of the call; the constants are only defaults.

The convergence check (``hot_spot_convergence``: grids and distance fields at h and h/2,
the hot spots on both, the comparison) has its own figures, from the table "Result:
``--step convergence``" of the section "Convergence step h vs h/2 and feeding routes (G2)"
of the same page (see :func:`convergence_check_cost`). There the inside voxel count is the
one at h, and the time and the memory are those of the whole check. That table gives the
voxel ranges and the threshold. The time range (:data:`CONVERGENCE_TIME_RANGE_S`) and the
memory per voxel (:data:`CONVERGENCE_MEMORY_BYTES_PER_VOXEL`) both come from the table of the
section "Convergence step on one Windows PC (2026-12-23)" of the same page: one machine and
one checkout. The load of the machine during that run was not recorded. The older run on a
loaded Windows machine ("Windows, ``--step convergence``", 2026-12-08) had medians up to
22.59 s (slowest single run 31.18 s), and the Linux run of the same date read up to 977 B per
voxel, so another PC, or a busy one, can need more than the figures given here. As above, they
are indicative: test shapes, not real castings, and polled memory peaks, which are lower
bounds of the true peak. The memory figure holds
from 1.0e6 inside voxels at h: below that the tilted shapes used more per voxel (up to
1182.7 B at 1.0e5, where the peak itself is 115.5 MiB).
"""

from __future__ import annotations

from dataclasses import dataclass

from mrfoundry.analysis.convergence import REFINEMENT_FACTOR

__all__ = [
    "BLOCK_ONLY_MAX_VOXELS",
    "BYTES_PER_GIB",
    "CONVERGENCE_BLOCK_ONLY_MAX_VOXELS",
    "CONVERGENCE_MEASURED_VOXELS_RANGE",
    "CONVERGENCE_MEMORY_BYTES_PER_VOXEL",
    "CONVERGENCE_TIME_RANGE_S",
    "CONVERGENCE_WARNING_VOXELS",
    "DEFAULT_MEMORY_BYTES_PER_VOXEL",
    "DEFAULT_TIME_WARNING_VOXELS",
    "MEASURED_VOXELS_RANGE",
    "REFINEMENT_VOXEL_FACTOR",
    "TIME_RANGE_AT_WARNING_S",
    "HotSpotCost",
    "convergence_check_cost",
    "hot_spot_step_cost",
]

# Bytes in one GiB: the divisor that turns ``HotSpotCost.memory_estimate_bytes`` into the
# GiB of the CLI note and of the window's question (a unit conversion for the text only).
BYTES_PER_GIB: int = 1024**3
# Cells of the grid at h/2 per cell at h: the cube of the refinement factor of the
# convergence check. Turns the inside voxel count at h into the indicative count at h/2.
REFINEMENT_VOXEL_FACTOR: float = REFINEMENT_FACTOR**3

# docs/measurements/hot-spots.md, "For a GUI warning threshold": warning at 5e6.
DEFAULT_TIME_WARNING_VOXELS: int = 5_000_000
# Highest B/voxel of the second measurement: docs/measurements/hot-spots.md, section
# "Re-measured after #377 and #378 (2026-12-08)", table "Windows, step (find_hot_spots +
# zone_moduli)", row tilted_cylinder 1 010 137 (85 MiB median peak); the page: "The highest
# B/voxel of the table is now 88.2". Raw: bench_hs_measure_b377_zones1e6.json (88.21).
DEFAULT_MEMORY_BYTES_PER_VOXEL: float = 88.2
# Same table, rows with 5e6 inside voxels or more: block 1e7 (4.62 s), tilted_cylinder 5e6
# (8.19 s), tilted_plate 5e6 (10.37 s). (min, max) of the medians; the page: "the time range
# of the rows at or above 5e6 inside voxels is 4.62 to 10.37 s".
TIME_RANGE_AT_WARNING_S: tuple[float, float] = (4.62, 10.37)
# "Result" table: smallest inside voxel count (tilted_plate 1 009 714) to the smallest of the
# three shapes' largest counts (tilted_plate 5 023 517), i.e. the range every shape covers.
MEASURED_VOXELS_RANGE: tuple[int, int] = (1_009_714, 5_023_517)
# "Result" table: largest inside voxel count (block 10 091 250); above MEASURED_VOXELS_RANGE
# only the block was measured.
BLOCK_ONLY_MAX_VOXELS: int = 10_091_250

# Convergence table of "Convergence step h vs h/2 ..." (inside voxels at h, 3 runs each).
# The question was asked from 5e6 inside voxels at h/2 on, i.e. from 5e6 / 8 at h (the hot
# spot threshold divided by the cube of the refinement factor 2).
CONVERGENCE_WARNING_VOXELS: int = 625_000
# docs/measurements/hot-spots.md, section "Convergence step on one Windows PC (2026-12-23)".
# Medians of the whole check at 1.0e6 inside voxels at h and above: block 1 021 650 4.50 s,
# tilted_plate 1 009 714 14.98 s, tilted_cylinder 1 010 137 16.35 s, block 3 000 000 12.73 s.
# (min, max) of those medians. The load of the machine was not recorded.
CONVERGENCE_TIME_RANGE_S: tuple[float, float] = (4.50, 16.35)
# Highest "B/voxel at h" from 1.0e6 inside voxels at h in the same table: row tilted_cylinder
# 1 010 137 (899.3 MiB median peak, 933.6 B/voxel), rounded up to a whole byte. The other rows
# from 1.0e6: tilted_plate 1 009 714: 927.1; block 1 021 650: 487.8; block 3 000 000: 501.5.
# Below 1.0e6 three rows read more than this: tilted_cylinder 943.1 at 3e5 and 1067.0 at 1e5,
# tilted_plate 1182.7 at 1e5.
CONVERGENCE_MEMORY_BYTES_PER_VOXEL: int = 934
# Inside voxels at h covered by all three shapes: from the largest of their smallest rows
# (block 105 105; tilted_plate 102 383; tilted_cylinder 101 913) to the smallest of their
# largest rows (tilted_plate 1 009 714; tilted_cylinder 1 010 137; block 3 000 000).
CONVERGENCE_MEASURED_VOXELS_RANGE: tuple[int, int] = (105_105, 1_009_714)
# Largest inside voxel count at h of the table (block 3 000 000); above the range above only
# the block was measured.
CONVERGENCE_BLOCK_ONLY_MAX_VOXELS: int = 3_000_000


@dataclass(frozen=True)
class HotSpotCost:
    """Indicative cost of the step for one inside voxel count (SI units)."""

    inside_voxels: int
    # (min, max) of the measured step times in seconds at or above the warning threshold;
    # None below it, where the measurement page gives no time.
    time_range_s: tuple[float, float] | None
    # Inside voxels times the highest measured B/voxel, rounded to whole bytes (an order of
    # magnitude, see the module docstring), not a prediction and not a limit.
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
    memory_bytes_per_voxel: float = DEFAULT_MEMORY_BYTES_PER_VOXEL,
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
        memory_estimate_bytes=round(inside_voxels * memory_bytes_per_voxel),
        warn=warn,
        outside_measured_range=not low <= inside_voxels <= high,
        only_block_measured=high < inside_voxels <= BLOCK_ONLY_MAX_VOXELS,
    )


def convergence_check_cost(
    inside_voxels_at_h: int,
    *,
    warning_voxels: int = CONVERGENCE_WARNING_VOXELS,
    memory_bytes_per_voxel: int = CONVERGENCE_MEMORY_BYTES_PER_VOXEL,
) -> HotSpotCost:
    """Estimate the cost of the whole convergence check from the inside voxel count at h.

    Same logic as :func:`hot_spot_step_cost` with the figures measured for the check
    itself (module docstring). ``HotSpotCost.inside_voxels`` is the count at h. The time
    range is given from ``warning_voxels`` on; the ranges are those of the convergence table.
    """
    if inside_voxels_at_h < 0:
        raise ValueError(f"inside_voxels_at_h must be >= 0, got {inside_voxels_at_h!r}")
    if warning_voxels <= 0:
        raise ValueError(f"warning_voxels must be > 0, got {warning_voxels!r}")
    if memory_bytes_per_voxel <= 0:
        raise ValueError(f"memory_bytes_per_voxel must be > 0, got {memory_bytes_per_voxel!r}")
    warn = inside_voxels_at_h >= warning_voxels
    low, high = CONVERGENCE_MEASURED_VOXELS_RANGE
    return HotSpotCost(
        inside_voxels=inside_voxels_at_h,
        time_range_s=CONVERGENCE_TIME_RANGE_S if warn else None,
        memory_estimate_bytes=inside_voxels_at_h * memory_bytes_per_voxel,
        warn=warn,
        outside_measured_range=not low <= inside_voxels_at_h <= high,
        only_block_measured=high < inside_voxels_at_h <= CONVERGENCE_BLOCK_ONLY_MAX_VOXELS,
    )
