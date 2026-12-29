"""Indicative cost of the hot spot step and of the convergence check, before they start.

Pure functions of two numbers known from the grid of the shown analysis: the voxels in the
metal (``ShownAnalysis.inside_count``) and the cells of the whole box
(``VoxelGrid.cell_count``). Both count: the steps keep arrays for the whole box, so a thin or
turned casting that fills 4 % of its box needs far more memory than its metal alone
(issue #2619). No Qt, no user-visible text: the window decides how to word a warning (rule 1:
units are SI here, bytes and seconds; conversion to GiB is for the text only). The two factors
the texts share are defined here once: :data:`BYTES_PER_GIB` for that conversion and
:data:`REFINEMENT_VOXEL_FACTOR` (the cube of
:data:`mrfoundry.analysis.convergence.REFINEMENT_FACTOR`) for the counts at h/2.

Every figure comes from ``docs/measurements/hot-spots.md``, section "Box and metal (2026-12-25)",
except the memory and the times of the window and the time of the step (below): software
measurements on a Linux computer with fictitious shapes, 3 runs each, no castings. They are
**indicative**: another PC, or a busy one, can need more. The memory figures are peaks polled every
5 ms (window: 10 ms), so they are lower bounds of the true peak; nothing here is a prediction or a
limit.

* **Memory:** cells of the box times one figure plus voxels in the metal times another
  (:data:`MEMORY_BYTES_PER_CELL`, :data:`MEMORY_BYTES_PER_INSIDE_VOXEL`; for the check
  :data:`CONVERGENCE_MEMORY_BYTES_PER_CELL` and
  :data:`CONVERGENCE_MEMORY_BYTES_PER_INSIDE_VOXEL`, both per count at h). The two figures are
  the ones with the smallest excess for which no run of the tables is above the estimate, plus
  10 % and rounded up to whole bytes. The 10 % are a choice: without them 4 of 21 repeated runs
  went above the estimate, by at most 3 %, and a separate repeat by up to 9 %. Shapes that use
  less per cell or voxel get up to 2.5 times what they used. Another repeat can still go higher.
* **Memory of the window:** the window runs both jobs in a child process
  (:mod:`mrfoundry.app.child_jobs`), which has its own Python and libraries and its own copy of
  the mesh and the field. With ``in_child_process`` the estimate is for the window and its child
  together: a fixed part, bytes per cell and bytes per voxel in the metal (``WINDOW_MEMORY_...``
  and ``CONVERGENCE_WINDOW_MEMORY_...``), measured as that sum and fitted in the same way, with
  the same 10 % (section "The window and its child process (2026-12-28)" of the page). ``mrf
  hot-spots --convergence`` runs the check in its own process and needs the figures above.
* **Limits of the warning:** :data:`WARNING_VOXELS` = 5e6 voxels in the metal (section "For a
  GUI warning threshold" of the page) or :data:`WARNING_CELLS` = 2e7 cells of the box, whichever
  comes first. The tilted shapes have 2.2e7 cells at 5e6 voxels in the metal, so a thin casting
  is asked about from nearly the same size of the box. For the check both are divided by
  :data:`REFINEMENT_VOXEL_FACTOR`, so that they hold at h/2.
* **Time:** :data:`TIME_RANGE_AT_WARNING_S` is the range of the medians of all rows of the step
  at or above a limit, from a block (12 triangles) to a plate with 1 290 432 triangles; the
  same plate with 8 332 triangles took 19 s. The rows are those of the table "Step in one
  process"; with the project file of the window the plate took 34 s (section "Times of the
  step after #2977 and #2982
  (2026-12-29)" of the page). :data:`CONVERGENCE_TIME_RANGE_S` is the range of the
  rows from 1.0e6 voxels at h, on four threads and on one, because the user can choose the
  number of threads; they have at most 8 332 triangles, and the plate with 1 290 432 took
  longer, 46.5 s at 6.4e5 voxels at h, and 30.4 s later on a faster computer. No time is given
  below the limits.
* **Time of the window:** with ``in_child_process`` the range is that of the window, from the click
  to the shown result: :data:`WINDOW_TIME_RANGE_AT_WARNING_S` and
  :data:`CONVERGENCE_WINDOW_TIME_RANGE_S`, by the same two rules. The start of the child and the way
  of the data to it and back are in them, the drawing of the 3D view is not. The range of the step
  is from 2026-12-29, after the step became faster, that of the check from a slower computer
  (section "Times of the window (2026-12-28)" of the page); each comes from one session.
* **Measured sizes:** :data:`MEASURED_VOXELS_RANGE` goes from the smallest row to the smallest of
  the largest rows of block, tilted plate and tilted cylinder; :data:`MEASURED_MAX_CELLS` is the
  largest box of all rows. Outside them ``outside_measured_range`` is True and the figures are
  an extrapolation. Above the range only the block was measured, up to
  :data:`BLOCK_ONLY_MAX_VOXELS`: ``only_block_measured``. The names of the check start with
  ``CONVERGENCE_`` and count at h.

The limits are parameters of the call; the constants are only defaults.
"""

from __future__ import annotations

from dataclasses import dataclass

from mrfoundry.analysis.convergence import REFINEMENT_FACTOR

__all__ = [
    "BLOCK_ONLY_MAX_CELLS",
    "BLOCK_ONLY_MAX_VOXELS",
    "BYTES_PER_GIB",
    "CONVERGENCE_BLOCK_ONLY_MAX_CELLS",
    "CONVERGENCE_BLOCK_ONLY_MAX_VOXELS",
    "CONVERGENCE_MEASURED_MAX_CELLS",
    "CONVERGENCE_MEASURED_VOXELS_RANGE",
    "CONVERGENCE_MEMORY_BYTES_PER_CELL",
    "CONVERGENCE_MEMORY_BYTES_PER_INSIDE_VOXEL",
    "CONVERGENCE_TIME_RANGE_S",
    "CONVERGENCE_WARNING_CELLS",
    "CONVERGENCE_WARNING_VOXELS",
    "CONVERGENCE_WINDOW_MEMORY_BYTES",
    "CONVERGENCE_WINDOW_MEMORY_BYTES_PER_CELL",
    "CONVERGENCE_WINDOW_MEMORY_BYTES_PER_INSIDE_VOXEL",
    "CONVERGENCE_WINDOW_TIME_RANGE_S",
    "MEASURED_MAX_CELLS",
    "MEASURED_VOXELS_RANGE",
    "MEMORY_BYTES_PER_CELL",
    "MEMORY_BYTES_PER_INSIDE_VOXEL",
    "REFINEMENT_VOXEL_FACTOR",
    "TIME_RANGE_AT_WARNING_S",
    "WARNING_CELLS",
    "WARNING_VOXELS",
    "WINDOW_MEMORY_BYTES",
    "WINDOW_MEMORY_BYTES_PER_CELL",
    "WINDOW_MEMORY_BYTES_PER_INSIDE_VOXEL",
    "WINDOW_TIME_RANGE_AT_WARNING_S",
    "HotSpotCost",
    "convergence_check_cost",
    "hot_spot_step_cost",
]

# Bytes in one GiB: the divisor that turns ``HotSpotCost.memory_estimate_bytes`` into the
# GiB of the CLI note and of the window's question (a unit conversion for the text only).
BYTES_PER_GIB: int = 1024**3
# Cells of the grid at h/2 per cell at h: the cube of the refinement factor of the
# convergence check. Turns a count at h (voxels in the metal, cells of the box) into
# the indicative count at h/2.
REFINEMENT_VOXEL_FACTOR: float = REFINEMENT_FACTOR**3

# All figures below, except WINDOW_... and CONVERGENCE_WINDOW_...:
# docs/measurements/hot-spots.md, section "Box and metal (2026-12-25)".

# Hot spot step. The fit gave 16.19 B per cell and 37.43 B per voxel in the metal; plus 10 %.
MEMORY_BYTES_PER_CELL: int = 18
MEMORY_BYTES_PER_INSIDE_VOXEL: int = 42
WARNING_VOXELS: int = 5_000_000
WARNING_CELLS: int = 20_000_000
# (min, max) of the medians at or above a limit: block 5 041 316 voxels, plate_80_bosses_fine. The
# same page, section "Times of the step after #2977 and #2982 (2026-12-29)".
TIME_RANGE_AT_WARNING_S: tuple[float, float] = (1.99, 27.26)
# Smallest row (housing_turned) and largest row of the tilted plate.
MEASURED_VOXELS_RANGE: tuple[int, int] = (1_004_897, 10_022_951)
MEASURED_MAX_CELLS: int = 80_760_966  # housing_turned
BLOCK_ONLY_MAX_VOXELS: int = 30_163_104
BLOCK_ONLY_MAX_CELLS: int = 30_772_444

# Convergence check, all counts at h. The fit gave 226.61 B per cell and 493.21 B per voxel;
# plus 10 %.
CONVERGENCE_MEMORY_BYTES_PER_CELL: int = 250
CONVERGENCE_MEMORY_BYTES_PER_INSIDE_VOXEL: int = 543
# The limits of the step divided by the cube of the refinement factor 2.
CONVERGENCE_WARNING_VOXELS: int = 625_000
CONVERGENCE_WARNING_CELLS: int = 2_500_000
# (min, max) of the medians from 1.0e6 voxels at h: block 1 021 650 on four threads,
# plate_80_bosses 1 009 206 on one.
CONVERGENCE_TIME_RANGE_S: tuple[float, float] = (4.97, 41.38)
# Smallest row (housing_turned) and largest row of the tilted plate.
CONVERGENCE_MEASURED_VOXELS_RANGE: tuple[int, int] = (126_440, 1_009_714)
CONVERGENCE_MEASURED_MAX_CELLS: int = 9_650_330  # plate_80_bosses
CONVERGENCE_BLOCK_ONLY_MAX_VOXELS: int = 3_000_000
CONVERGENCE_BLOCK_ONLY_MAX_CELLS: int = 3_131_808

# The window and its child process together: docs/measurements/hot-spots.md, section "The window
# and its child process (2026-12-28)". The step: the fit gave 148.3 MiB, 32.43 B
# per cell and 17.27 B per voxel in the metal; plus 10 %.
WINDOW_MEMORY_BYTES: int = 164 * 1024**2
WINDOW_MEMORY_BYTES_PER_CELL: int = 36
WINDOW_MEMORY_BYTES_PER_INSIDE_VOXEL: int = 19
# The check, counts at h: the fit gave 135.4 MiB, 306.68 B per cell and 418.94 B per
# voxel; plus 10 %.
CONVERGENCE_WINDOW_MEMORY_BYTES: int = 149 * 1024**2
CONVERGENCE_WINDOW_MEMORY_BYTES_PER_CELL: int = 338
CONVERGENCE_WINDOW_MEMORY_BYTES_PER_INSIDE_VOXEL: int = 461
# From the click to the shown result: the same page, section "Times of the step after #2977 and
# #2982 (2026-12-29)". (min, max) of the medians at or above a limit: block 5 069 638 voxels, plate
# with 1 290 432 triangles.
WINDOW_TIME_RANGE_AT_WARNING_S: tuple[float, float] = (2.92, 35.86)
# Section "Times of the window (2026-12-28)", on a slower computer. (min, max) of the medians from
# 1.0e6 voxels at h: block 1 029 000 on four threads, plate with
# 80 bosses 1 017 165 on one.
CONVERGENCE_WINDOW_TIME_RANGE_S: tuple[float, float] = (6.31, 52.32)


@dataclass(frozen=True)
class HotSpotCost:
    """Indicative cost of the step for one grid (SI units)."""

    inside_voxels: int
    # Cells of the whole box of the grid, the voxels in the metal included.
    cells: int
    # (min, max) of the measured times in seconds at or above the warning limits; None below
    # both limits, where no time is given.
    time_range_s: tuple[float, float] | None
    # Cells of the box and voxels in the metal, each times its bytes, and for the window the
    # fixed part of its child process (an order of magnitude, see the module docstring), not a
    # prediction and not a limit.
    memory_estimate_bytes: int
    # True when the voxels in the metal reach their limit, and when the cells of the box reach
    # theirs: the texts name the size that caused the question.
    many_inside_voxels: bool
    many_cells: bool
    # True when the grid is outside the sizes that were measured on every shape.
    outside_measured_range: bool
    # True above the largest size of the tilted shapes where the axis-aligned block was
    # still measured. Such a grid is outside the measured range too.
    only_block_measured: bool

    @property
    def warn(self) -> bool:
        """True when the voxels in the metal or the cells of the box reach their limit."""
        return self.many_inside_voxels or self.many_cells


@dataclass(frozen=True)
class _Memory:
    """The memory a job adds, from the two counts of the grid."""

    fixed_bytes: int
    bytes_per_cell: int
    bytes_per_inside_voxel: int


@dataclass(frozen=True)
class _Figures:
    """The measured figures of one step (hot spot step or convergence check)."""

    # The job in the process that asks, and in a child of the window (memory: the sum of both).
    one_process_time_range_s: tuple[float, float]
    window_time_range_s: tuple[float, float]
    one_process: _Memory
    window_and_child: _Memory
    measured_voxels_range: tuple[int, int]
    measured_max_cells: int
    block_only_max_voxels: int
    block_only_max_cells: int


_STEP = _Figures(
    one_process_time_range_s=TIME_RANGE_AT_WARNING_S,
    window_time_range_s=WINDOW_TIME_RANGE_AT_WARNING_S,
    one_process=_Memory(
        fixed_bytes=0,
        bytes_per_cell=MEMORY_BYTES_PER_CELL,
        bytes_per_inside_voxel=MEMORY_BYTES_PER_INSIDE_VOXEL,
    ),
    window_and_child=_Memory(
        fixed_bytes=WINDOW_MEMORY_BYTES,
        bytes_per_cell=WINDOW_MEMORY_BYTES_PER_CELL,
        bytes_per_inside_voxel=WINDOW_MEMORY_BYTES_PER_INSIDE_VOXEL,
    ),
    measured_voxels_range=MEASURED_VOXELS_RANGE,
    measured_max_cells=MEASURED_MAX_CELLS,
    block_only_max_voxels=BLOCK_ONLY_MAX_VOXELS,
    block_only_max_cells=BLOCK_ONLY_MAX_CELLS,
)
_CONVERGENCE = _Figures(
    one_process_time_range_s=CONVERGENCE_TIME_RANGE_S,
    window_time_range_s=CONVERGENCE_WINDOW_TIME_RANGE_S,
    one_process=_Memory(
        fixed_bytes=0,
        bytes_per_cell=CONVERGENCE_MEMORY_BYTES_PER_CELL,
        bytes_per_inside_voxel=CONVERGENCE_MEMORY_BYTES_PER_INSIDE_VOXEL,
    ),
    window_and_child=_Memory(
        fixed_bytes=CONVERGENCE_WINDOW_MEMORY_BYTES,
        bytes_per_cell=CONVERGENCE_WINDOW_MEMORY_BYTES_PER_CELL,
        bytes_per_inside_voxel=CONVERGENCE_WINDOW_MEMORY_BYTES_PER_INSIDE_VOXEL,
    ),
    measured_voxels_range=CONVERGENCE_MEASURED_VOXELS_RANGE,
    measured_max_cells=CONVERGENCE_MEASURED_MAX_CELLS,
    block_only_max_voxels=CONVERGENCE_BLOCK_ONLY_MAX_VOXELS,
    block_only_max_cells=CONVERGENCE_BLOCK_ONLY_MAX_CELLS,
)


def _cost(
    figures: _Figures,
    inside_voxels: int,
    cells: int,
    warning_voxels: int,
    warning_cells: int,
    in_child_process: bool,
) -> HotSpotCost:
    if inside_voxels < 0:
        raise ValueError(f"inside_voxels must be >= 0, got {inside_voxels!r}")
    if cells < inside_voxels:
        raise ValueError(
            f"cells must be >= inside_voxels ({inside_voxels!r}), got {cells!r}: the box holds "
            "the metal"
        )
    if warning_voxels <= 0:
        raise ValueError(f"warning_voxels must be > 0, got {warning_voxels!r}")
    if warning_cells <= 0:
        raise ValueError(f"warning_cells must be > 0, got {warning_cells!r}")
    many_inside_voxels = inside_voxels >= warning_voxels
    many_cells = cells >= warning_cells
    low, high = figures.measured_voxels_range
    memory = figures.window_and_child if in_child_process else figures.one_process
    time_range_s = (
        figures.window_time_range_s if in_child_process else figures.one_process_time_range_s
    )
    return HotSpotCost(
        inside_voxels=inside_voxels,
        cells=cells,
        time_range_s=time_range_s if many_inside_voxels or many_cells else None,
        memory_estimate_bytes=(
            memory.fixed_bytes
            + cells * memory.bytes_per_cell
            + inside_voxels * memory.bytes_per_inside_voxel
        ),
        many_inside_voxels=many_inside_voxels,
        many_cells=many_cells,
        outside_measured_range=(
            not low <= inside_voxels <= high or cells > figures.measured_max_cells
        ),
        only_block_measured=(
            high < inside_voxels <= figures.block_only_max_voxels
            and cells <= figures.block_only_max_cells
        ),
    )


def hot_spot_step_cost(
    inside_voxels: int,
    *,
    cells: int,
    warning_voxels: int = WARNING_VOXELS,
    warning_cells: int = WARNING_CELLS,
    in_child_process: bool = False,
) -> HotSpotCost:
    """Estimate the cost of the hot spot step from the size of the grid.

    ``inside_voxels`` is the number of voxels in the metal and ``cells`` the number of cells of
    the whole box (``VoxelGrid.cell_count``), which holds them; the step needs memory for both.
    ``cells`` has no default: without it a thin or turned casting gets far too low an estimate.
    ``in_child_process`` gives the time in the window and the memory of the window and its child
    process together, which is how the window runs the step; without it both are those of one
    process.
    Raises ``ValueError`` for a negative count, fewer cells than voxels in the metal, or a
    limit that is not positive.
    """
    return _cost(_STEP, inside_voxels, cells, warning_voxels, warning_cells, in_child_process)


def convergence_check_cost(
    inside_voxels_at_h: int,
    *,
    cells_at_h: int,
    warning_voxels: int = CONVERGENCE_WARNING_VOXELS,
    warning_cells: int = CONVERGENCE_WARNING_CELLS,
    in_child_process: bool = False,
) -> HotSpotCost:
    """Estimate the cost of the whole convergence check from the size of the grid at h.

    Same logic as :func:`hot_spot_step_cost` with the figures measured for the check itself
    (module docstring). Both counts, also those of the result, are the ones at h. The command
    runs the check in its own process, the window with ``in_child_process``.
    """
    return _cost(
        _CONVERGENCE,
        inside_voxels_at_h,
        cells_at_h,
        warning_voxels,
        warning_cells,
        in_child_process,
    )
