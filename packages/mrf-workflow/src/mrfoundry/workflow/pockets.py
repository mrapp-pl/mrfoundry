"""Pockets of metal that were cut off from every riser while they were not solid (ADR 0014).

:class:`~mrfoundry.solid.LiquidRegions` follows the regions of metal that is not solid during a run.
:func:`cut_off_pockets` takes from its result what an engineer looks for, in one plain list::

    regions = LiquidRegions()
    run = run_solidification(..., observers=[regions])
    found = cut_off_pockets(regions.result, run.result.domain)
    for pocket in found.pockets:
        print(pocket.time_s, pocket.center_m, pocket.volume_m3, pocket.casting_share)

What is a pocket
----------------

A region of metal that is not fully solid and came to hold no riser cell that is not solid. From
then on no riser can give it metal. Its volume is that of the metal in its casting cells at that
time, also where they are nearly solid; it is not the volume of a cavity. Cells of the gating are
not counted, and a region of gating alone is left out.

A pocket that falls apart later is listed once, with its volume when it was cut off. One that was
connected with a riser again, itself or a part of it, because metal melted, keeps its place in the
list with that time. It can be cut off once more and is then in the list again, so the volumes must
not be added up.

A pocket is a place to look at. It is no verdict on porosity: how much metal it lacks depends on the
shrinkage of the alloy, which is not used here.

An empty list does not mean that the casting is fed. A riser that is too small, or not higher than
the casting, can run empty while it is still connected, because the run does not know how much metal
it holds. One riser cell that is not fully solid is enough for a region not to be a pocket. The
feeding distance and centerline porosity are not covered.

Pockets that the grid does not resolve
--------------------------------------

A pocket of a few cells can be an effect of the grid. Those with fewer than :data:`MIN_POCKET_CELLS`
casting cells are only counted. A larger one still changes with the voxel size, above all where a
neck is a few voxels thick: repeat the run with a smaller voxel.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

import numpy as np

from mrfoundry.mesh import MaterialCategory, MaterialDomain
from mrfoundry.solid import Isolation, IsolationCause, LiquidRegion, LiquidRegionsResult

__all__ = ["MIN_POCKET_CELLS", "CutOffPocket", "CutOffPockets", "cut_off_pockets"]

MIN_POCKET_CELLS: Final = 27
"""Fewest casting cells of a pocket that is listed. A numerical parameter: a cube of three voxels,
the smallest one with a voxel that does not touch its surface. The shape is not looked at: a longer
bar or sheet of one voxel is listed, though the grid does not resolve it either."""


@dataclass(frozen=True)
class CutOffPocket:
    """Metal of the casting that no riser could reach while it was not solid.

    Attributes:
        cause: why; never ``inherited``.
        time_s: when it was cut off; 0 for metal that had no riser from the start.
        center_m: center of a casting cell in the middle of the pocket, in the coordinates of the
            model.
        cell_count: number of its casting cells that were not solid then.
        volume_m3: volume of the metal in these cells, as the run counts it.
        casting_share: number of these cells over that of all casting cells, from 0 to 1. With cells
            that are not full it differs a little from the share of the volume.
        connected_again_s: when it, or the first part of it, was connected with a riser again, or
            ``None``.
    """

    cause: IsolationCause
    time_s: float
    center_m: tuple[float, float, float]
    cell_count: int
    volume_m3: float
    casting_share: float
    connected_again_s: float | None


@dataclass(frozen=True)
class CutOffPockets:
    """The pockets of a run.

    Attributes:
        has_riser: whether the domain has a riser cell. Without one all metal has no riser from the
            start, and ``pockets`` holds each separate part of the casting.
        pockets: those the grid resolves, the largest first.
        small_count: number of pockets with fewer than :data:`MIN_POCKET_CELLS` casting cells.
        end_time_s: the end of the run; later pockets are not known.
    """

    has_riser: bool
    pockets: tuple[CutOffPocket, ...]
    small_count: int
    end_time_s: float


def cut_off_pockets(regions: LiquidRegionsResult, domain: MaterialDomain) -> CutOffPockets:
    """The pockets among the ``regions`` of a run on ``domain`` (module docstring)."""
    casting_cells = int(np.count_nonzero(domain.mask_of(MaterialCategory.CASTING)))
    children: dict[int, list[LiquidRegion]] = {}
    for region in regions.regions:
        for parent in region.parents:
            children.setdefault(parent, []).append(region)
    pockets = []
    small_count = 0
    for region in regions.regions:
        for event in region.isolations:
            if event.cause is IsolationCause.INHERITED or event.casting_center_m is None:
                continue
            if event.casting_cell_count < MIN_POCKET_CELLS:
                small_count += 1
                continue
            pockets.append(
                CutOffPocket(
                    cause=event.cause,
                    time_s=event.time_s,
                    center_m=event.casting_center_m,
                    cell_count=event.casting_cell_count,
                    volume_m3=event.volume_m3 * event.casting_cell_count / event.cell_count,
                    casting_share=event.casting_cell_count / casting_cells,
                    connected_again_s=_connected_again_s(region, event, children),
                )
            )
    pockets.sort(key=lambda pocket: (-pocket.cell_count, pocket.time_s))
    return CutOffPockets(
        has_riser=bool(domain.mask_of(MaterialCategory.RISER).any()),
        pockets=tuple(pockets),
        small_count=small_count,
        end_time_s=regions.end_time_s,
    )


def _connected_again_s(
    region: LiquidRegion, event: Isolation, children: dict[int, list[LiquidRegion]]
) -> float | None:
    """The earliest time at which a riser cell melted again in ``region`` or in one that came from
    it, or one of these joined a region with a riser."""
    if event.fed_again_s is not None:
        return event.fed_again_s
    if event is not region.isolations[-1]:
        return None
    times_s = []
    seen = {region.number}
    left = list(children.get(region.number, ()))
    while left:
        later = left.pop()
        if later.number in seen:
            continue
        seen.add(later.number)
        if later.start_riser_cell_count:
            times_s.append(later.start_s)
        elif later.isolations and later.isolations[0].fed_again_s is not None:
            times_s.append(later.isolations[0].fed_again_s)
        else:
            left.extend(children.get(later.number, ()))
    return min(times_s, default=None)
