"""Convergence test h vs h/2 (M0 acceptance criterion) on the T0 solids.

The grids are placed as ADR 0007 requires for a meaningful comparison: flat faces on voxel
faces (bounding-box alignment) and the symmetry planes through the center of the
inscribed sphere on voxel centers. With an uncontrolled placement the sampled maximum of
the distance field jumps between "exact" and "half a voxel too large" as the spacing
changes (see the module docstring of ``mrfoundry.analysis.convergence``), so the error of
one grid is not monotone in h.
"""

import json
import math

import pytest

from mrfoundry.analysis.convergence import (
    ConvergenceQuantity,
    convergence_study,
)
from mrfoundry.geometry import t0
from mrfoundry.mesh import Alignment, PlanePlacement, ReferencePlane
from mrfoundry.mesh.alignment import Axis
from mrfoundry.mesh.resolution import VOXELS_ACROSS_WALL_QUANTITY

SIZE_M = 0.1
WALL_M = 0.02


def _centered(**planes: float) -> Alignment:
    axes: dict[str, Axis] = {"x": "x", "y": "y", "z": "z"}
    return Alignment.with_bounding_box(
        *(
            ReferencePlane(f"symmetry_{axis}", axes[axis], value, PlanePlacement.VOXEL_CENTERS)
            for axis, value in planes.items()
        )
    )


CASES: list[tuple[t0.T0Solid, Alignment]] = [
    (t0.cube(SIZE_M), _centered(x=0.0, y=0.0, z=0.0)),
    (t0.cylinder(SIZE_M / 2, SIZE_M), _centered(x=0.0, y=0.0, z=0.0)),
    (t0.sphere(SIZE_M / 2), _centered(x=0.0, y=0.0, z=0.0)),
    (t0.plate(WALL_M, SIZE_M, SIZE_M), _centered(x=0.0, y=0.0, z=0.0)),
    (t0.l_junction(WALL_M, SIZE_M, SIZE_M), _centered(z=SIZE_M / 2)),
    (t0.t_junction(WALL_M, SIZE_M, SIZE_M - WALL_M, SIZE_M), _centered(x=0.0, z=SIZE_M / 2)),
    (t0.x_junction(WALL_M, SIZE_M, SIZE_M), _centered(x=0.0, y=0.0, z=SIZE_M / 2)),
]


@pytest.mark.parametrize("spacing_m", [0.008, 0.005], ids=lambda h: f"h={h * 1e3:g}mm")
@pytest.mark.parametrize("case", CASES, ids=lambda c: c[0].name)
def test_error_decreases_from_h_to_h_over_2_on_t0(
    case: tuple[t0.T0Solid, Alignment], spacing_m: float
) -> None:
    solid, alignment = case
    assert solid.inscribed_radius_m is not None
    study = convergence_study(
        solid.mesh,
        spacing_m,
        alignment=alignment,
        reference_max_distance_m=solid.inscribed_radius_m,
        reference_volume_m3=solid.volume_m3,
    )
    edt_max, volume = study.max_distance, study.volume
    assert edt_max.reference_kind == "given"
    assert edt_max.coarse_spacing_m > edt_max.fine_spacing_m
    # The distance field maximum: strictly smaller error at h/2 on every T0 solid.
    fine_error = edt_max.fine_error
    assert fine_error is not None
    assert fine_error < edt_max.coarse_error
    assert edt_max.error_decreased is True
    # The voxel volume: exact for boxes on voxel faces, otherwise strictly smaller.
    assert volume.error_decreased is True
    # The volume stays within one voxel layer over the surface at both spacings.
    for analysis in (study.coarse, study.fine):
        h = analysis.grid.max_spacing_m
        assert abs(analysis.grid.volume_m3 - solid.volume_m3) <= solid.area_m2 * h


def test_comparison_with_the_finer_grid() -> None:
    solid = t0.sphere(0.05)
    study = convergence_study(solid.mesh, 0.01)
    for quantity in study.quantities:
        assert quantity.reference_kind == "finer"
        assert quantity.reference == quantity.fine
        assert quantity.fine_error is None
        assert quantity.error_decreased is None
        assert quantity.observed_order is None
        assert quantity.coarse_error == pytest.approx(quantity.relative_change)
    assert study.volume.relative_change == pytest.approx(
        abs(study.coarse.grid.volume_m3 - study.fine.grid.volume_m3) / study.fine.grid.volume_m3
    )


def test_coarse_grid_warnings_and_timings_are_reported() -> None:
    # 0.02 m wall at h = 8 mm: 2.5 voxels at h (warning), 5 at h/2 (no warning).
    solid = t0.plate(WALL_M, SIZE_M, SIZE_M)
    study = convergence_study(solid.mesh, 0.008)
    assert [w.quantity for w in study.coarse.warnings] == [VOXELS_ACROSS_WALL_QUANTITY]
    assert not study.fine.warnings
    assert study.warnings == study.coarse.warnings
    for analysis in (study.coarse, study.fine):
        # The thinnest-wall estimate is part of the grid generation.
        assert set(analysis.timings_s) == {"grid_generation", "distance_field"}
    record = study.to_provenance()
    json.dumps(record)
    assert record["coarse"]["grid"]["generation"]["requested_spacing_m"] == [0.008] * 3
    assert record["fine"]["grid"]["generation"]["requested_spacing_m"] == [0.004] * 3
    assert [q["name"] for q in record["quantities"]] == ["max_distance_m", "volume_m3"]


def test_observed_order() -> None:
    quantity = ConvergenceQuantity(
        name="max_distance_m",
        unit="m",
        coarse=1.04,
        fine=1.01,
        reference=1.0,
        reference_kind="given",
        coarse_spacing_m=0.01,
        fine_spacing_m=0.005,
    )
    assert quantity.coarse_error == pytest.approx(0.04)
    assert quantity.fine_error == pytest.approx(0.01)
    assert quantity.observed_order == pytest.approx(2.0)
    assert quantity.error_decreased is True
    exact = ConvergenceQuantity("volume_m3", "m^3", 1.0, 1.0, 1.0, "given", 0.01, 0.005)
    assert exact.error_decreased is True
    assert exact.observed_order is None
    worse = ConvergenceQuantity("volume_m3", "m^3", 1.0, 1.1, 1.0, "given", 0.01, 0.005)
    assert worse.error_decreased is False
    assert worse.observed_order is None
    assert math.isinf(ConvergenceQuantity("q", "m", 1.0, 0.0, 0.0, "finer", 1.0, 0.5).coarse_error)


def test_rejects_invalid_input() -> None:
    mesh = t0.cube(0.05).mesh
    with pytest.raises(ValueError, match="spacing_m"):
        convergence_study(mesh, 0.0)
    with pytest.raises(ValueError, match="reference_volume_m3"):
        convergence_study(mesh, 0.01, reference_volume_m3=-1.0)
    with pytest.raises(ValueError, match="reference_max_distance_m"):
        convergence_study(mesh, 0.01, reference_max_distance_m=math.nan)
