"""Tests of the pockets of metal that were cut off from every riser.

Every material is FICTITIOUS, with round values that must not be copied into data/materials.
"""

from __future__ import annotations

import importlib
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from mrfoundry.mesh import MaterialCategory
from mrfoundry.solid import (
    Isolation,
    IsolationCause,
    LiquidRegion,
    LiquidRegions,
    LiquidRegionsResult,
    RegionEnd,
    RegionOrigin,
    RunSettings,
)
from mrfoundry.workflow import (
    MIN_POCKET_CELLS,
    BodyRole,
    CutOffPockets,
    MoldAssemblyBody,
    SolidificationRun,
    cut_off_pockets,
    prepare_solidification,
    run_solidification,
)

_TESTS_DIRECTORY = str(Path(__file__).resolve().parent)
if _TESTS_DIRECTORY not in sys.path:
    sys.path.append(_TESTS_DIRECTORY)
workflow_tests = importlib.import_module("test_solidification_workflow")
box, inputs, t0 = workflow_tests.box, workflow_tests.inputs, workflow_tests.t0
SurfaceMesh = workflow_tests.SurfaceMesh

UNTIL_SOLID = RunSettings(end_time_s=1000.0, stop_when_solid=True)
MM = 1e-3


def joined(*boxes_mm: tuple[tuple[float, ...], tuple[float, ...]]) -> Any:
    """One body of boxes that touch, in millimeters."""
    mesh = t0.boxes_union_mesh(
        [(tuple(a * MM for a in low), tuple(b * MM for b in high)) for low, high in boxes_mm]
    )
    return SurfaceMesh.from_arrays(mesh.vertices, mesh.faces, merge_vertices=False)


def body(name: str, role: BodyRole, low: Any, high: Any) -> MoldAssemblyBody:
    return MoldAssemblyBody(name, role, joined((low, high)))


# Two blocks of 40 mm on a bar of 20 x 20 x 40 mm; the riser stands on the first one.
TWO_BLOCKS = joined(
    ((0, 0, 0), (40, 40, 40)), ((40, 10, 10), (80, 30, 30)), ((80, 0, 0), (120, 40, 40))
)
RISER = body("riser", BodyRole.RISER, (0, 0, 40), (40, 40, 100))


def pockets_of(
    casting: Any, *bodies: MoldAssemblyBody, **changes: Any
) -> tuple[SolidificationRun, CutOffPockets]:
    regions = LiquidRegions()
    given = inputs(**{"settings": UNTIL_SOLID, "spacing_m": 0.005, "bodies": bodies, **changes})
    run = run_solidification(casting, given, observers=[regions])
    return run, cut_off_pockets(regions.result, run.result.domain)


def test_one_riser_for_two_blocks_leaves_a_pocket_in_the_other_one() -> None:
    run, found = pockets_of(TWO_BLOCKS, RISER)
    # The times alone look fine: the riser is solid last.
    casting, riser = run.bodies
    assert casting.last_solidification_time_s is not None
    assert riser.last_solidification_time_s is not None
    assert riser.last_solidification_time_s > casting.last_solidification_time_s
    assert found.has_riser
    [pocket] = found.pockets
    assert pocket.cause is IsolationCause.CUT_OFF
    x, y, z = pocket.center_m
    assert 0.08 < x < 0.12
    assert y == pytest.approx(0.02, abs=0.0051)
    assert z == pytest.approx(0.02, abs=0.0051)
    # The same cells, counted from the times that the solver stores.
    domain, times = run.result.domain, run.result.solidification_time_s
    late = domain.mask_of(MaterialCategory.CASTING) & (np.nan_to_num(times) > pocket.time_s)
    late[: late.shape[0] // 2] = False  # the half with the riser
    assert pocket.cell_count == np.count_nonzero(late)
    assert pocket.volume_m3 == pytest.approx(pocket.cell_count * 0.005**3)
    assert pocket.casting_share == pytest.approx(pocket.volume_m3 / casting.volume_m3)
    assert 0.0 < pocket.time_s < casting.last_solidification_time_s
    assert pocket.connected_again_s is None
    assert found.end_time_s == run.result.end_time_s


def test_a_riser_on_each_block_leaves_no_pocket() -> None:
    other = body("other", BodyRole.RISER, (80, 0, 40), (120, 40, 100))
    _, found = pockets_of(TWO_BLOCKS, RISER, other)
    assert found.pockets == ()


def test_a_riser_that_freezes_first_leaves_the_rest_of_the_casting() -> None:
    small = body("small", BodyRole.RISER, (10, 10, 40), (30, 30, 55))
    run, found = pockets_of(joined(((0, 0, 0), (40, 40, 40))), small)
    [pocket] = found.pockets
    assert pocket.cause is IsolationCause.RISER_FROZE
    [riser] = [b for b in run.bodies if b.name == "small"]
    assert pocket.time_s == pytest.approx(riser.last_solidification_time_s, abs=0.2)


def test_without_a_riser_the_whole_casting_has_none_from_the_start() -> None:
    _, found = pockets_of(joined(((0, 0, 0), (40, 40, 40))))
    assert not found.has_riser
    [pocket] = found.pockets
    assert (pocket.cause, pocket.time_s) == (IsolationCause.NO_RISER, 0.0)
    assert pocket.casting_share == 1.0
    assert pocket.volume_m3 == pytest.approx(64e-6)


def test_the_gating_is_not_part_of_a_pocket() -> None:
    # A block of gating far larger than the bar, on the second block, freezes with it.
    gating = body("gate", BodyRole.GATING, (80, 0, 40), (120, 40, 60))
    run, found = pockets_of(TWO_BLOCKS, RISER, gating)
    [pocket] = found.pockets
    casting = run.bodies[0]
    assert pocket.volume_m3 < 0.35 * casting.volume_m3
    assert pocket.center_m[2] < 0.04


def test_a_run_that_was_stopped_has_the_pockets_so_far() -> None:
    whole = pockets_of(TWO_BLOCKS, RISER)[1].pockets[0].time_s
    for factor, count in ((0.5, 0), (1.1, 1)):
        settings = RunSettings(end_time_s=factor * whole, stop_when_solid=True)
        _, found = pockets_of(TWO_BLOCKS, RISER, settings=settings)
        assert len(found.pockets) == count
        assert found.end_time_s == pytest.approx(factor * whole)


# --- made-up regions ----------------------------------------------------------------------


def event(cells: int, cause: IsolationCause = IsolationCause.CUT_OFF, **more: Any) -> Isolation:
    given: dict[str, Any] = {
        "cause": cause,
        "seen_s": 1.0,
        "time_s": 2.0,
        "cell_count": cells,
        "volume_m3": cells * 1e-6,
        "centroid_m": (0.0, 0.0, 0.0),
        "casting_cell_count": cells,
        "casting_center_m": (0.1, 0.2, 0.3) if cells else None,
    }
    return Isolation(**{**given, **more})


def region(number: int, *events: Isolation, **more: Any) -> LiquidRegion:
    given: dict[str, Any] = {
        "number": number,
        "origin": RegionOrigin.SPLIT,
        "parents": (),
        "start_s": 2.0,
        "start_cell_count": 100,
        "start_volume_m3": 1e-4,
        "start_centroid_m": (0.0, 0.0, 0.0),
        "start_riser_cell_count": 0,
        "isolations": events,
        "end": RegionEnd.SOLID,
        "end_s": 9.0,
        "last_to_freeze": None,
    }
    return LiquidRegion(**{**given, **more})


def listed(*regions: LiquidRegion) -> CutOffPockets:
    result = LiquidRegionsResult(regions, (), 10.0, 6, 1)
    given = inputs(spacing_m=0.01)
    domain = prepare_solidification(joined(((0, 0, 0), (40, 40, 40))), given).domain.domain
    return cut_off_pockets(result, domain)


def test_pockets_below_the_limit_of_the_grid_are_only_counted() -> None:
    few = region(1, event(MIN_POCKET_CELLS - 1))
    enough = region(0, event(MIN_POCKET_CELLS))
    gating = region(2, event(500, casting_cell_count=0, casting_center_m=None))
    found = listed(enough, few, gating)
    assert [pocket.cell_count for pocket in found.pockets] == [MIN_POCKET_CELLS]
    assert found.small_count == 1


def test_the_parts_of_a_pocket_are_not_listed_again_and_the_largest_is_first() -> None:
    small = region(0, event(30))
    large = region(1, event(60), end=RegionEnd.SPLIT)
    parts = [region(n, event(28, IsolationCause.INHERITED), parents=(1,)) for n in (2, 3)]
    assert [pocket.cell_count for pocket in listed(small, large, *parts).pockets] == [60, 30]


def test_a_pocket_that_got_a_riser_back_says_when() -> None:
    melted = region(0, event(40, fed_again_s=3.0))
    joined_fed = region(1, event(50), end=RegionEnd.MERGED)
    joined_unfed = region(2, event(60), end=RegionEnd.MERGED)
    fed = region(3, parents=(1,), start_s=4.0, start_riser_cell_count=5)
    unfed = region(4, event(70, IsolationCause.INHERITED), parents=(2,), start_s=5.0)
    found = listed(melted, joined_fed, joined_unfed, fed, unfed)
    again = {pocket.cell_count: pocket.connected_again_s for pocket in found.pockets}
    assert again == {40: 3.0, 50: 4.0, 60: None}


def test_a_part_of_a_pocket_that_got_a_riser_back_counts_for_it() -> None:
    inherited = IsolationCause.INHERITED
    # 0 split into 1 and 2; 1 merged with 3 into 4, which joined a riser in 5; 2 had one later.
    found = listed(
        region(0, event(60), end=RegionEnd.SPLIT),
        region(1, event(30, inherited), parents=(0,), end=RegionEnd.MERGED),
        region(2, event(30, inherited, fed_again_s=8.0), parents=(0,)),
        region(3, event(40), end=RegionEnd.MERGED),
        region(4, event(70, inherited), parents=(1, 3), start_s=4.0, end=RegionEnd.MERGED),
        region(5, parents=(4,), start_s=6.0, start_riser_cell_count=5),
        region(6, event(50), end=RegionEnd.SPLIT),
        region(7, event(25, inherited), parents=(6,)),
        region(8, event(25, inherited), parents=(6,)),
    )
    again = {pocket.cell_count: pocket.connected_again_s for pocket in found.pockets}
    assert again == {60: 6.0, 40: 6.0, 50: None}


# --- the estimate -------------------------------------------------------------------------


class Slow(LiquidRegions):
    """Says that it takes a fixed time for each step."""

    def __init__(self, answer: Any) -> None:
        super().__init__(name="slow")
        self.answer = answer

    def step_duration_s(self, domain: Any) -> Any:
        return self.answer


def test_the_estimated_duration_counts_the_time_of_an_observer() -> None:
    cube, given = joined(((0, 0, 0), (40, 40, 40))), inputs()
    estimate = prepare_solidification(cube, given, observers=[Slow(1000.0)]).estimate
    assert estimate.time_steps is not None
    assert estimate.duration_s is not None
    assert 0.0 < estimate.duration_s - 1000.0 * estimate.time_steps < 100.0
    without = prepare_solidification(cube, given).estimate
    assert replace(estimate, memory_bytes=0, duration_s=0.0) == replace(
        without, memory_bytes=0, duration_s=0.0
    )


@pytest.mark.parametrize("answer", [-1.0, float("nan"), float("inf"), "1", True, None])
def test_a_time_of_an_observer_that_cannot_be_used_is_an_error(answer: Any) -> None:
    with pytest.raises(ValueError, match="step_duration_s of the observer 'slow' must return"):
        prepare_solidification(
            joined(((0, 0, 0), (40, 40, 40))), inputs(), observers=[Slow(answer)]
        )
