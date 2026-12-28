"""The modulus of a casting with bodies that may touch in a narrow gap (issue #2673)."""

import math

import numpy as np
import pytest
import trimesh

from mrfoundry.analysis.closed_gaps import MODULUS_CLOSED_GAPS_QUANTITY, closed_gap_warning
from mrfoundry.analysis.modulus import RegionModulus
from mrfoundry.geometry import SurfaceMesh
from mrfoundry.mesh.fill_check import UNRESOLVED_SURFACE_TOLERANCE
from mrfoundry.mesh.near_bodies import NEAR_BODIES_QUANTITY
from mrfoundry.project import AnalysisWarning
from mrfoundry.workflow import distance_analysis
from mrfoundry.workflow.distance_analysis import CastingModelAnalysis, analyze_casting_model

PLATE_M = 0.1
THICKNESS_M = 0.05
NECK_M = 0.05

MODULUS_RTOL = 0.01
"""Error of the modulus without the closed gaps: the volume counted in voxels and the sampled
area. A numerical tolerance, not a physical constant."""


def _joined(*parts: trimesh.Trimesh) -> SurfaceMesh:
    offsets = np.cumsum([0] + [len(part.vertices) for part in parts[:-1]])
    return SurfaceMesh.from_arrays(
        np.concatenate([part.vertices for part in parts]),
        np.concatenate([part.faces + n for part, n in zip(parts, offsets, strict=True)]),
        merge_vertices=False,
    )


def _plate_with_hole(radius_m: float, sides: int) -> trimesh.Trimesh:
    """A square plate with a through hole of ``sides`` facets, a multiple of 8."""
    k = np.arange(sides)
    after = (k + 1) % sides
    angle = 2.0 * math.pi * k / sides
    ray = np.column_stack([np.cos(angle), np.sin(angle)])
    outer = ray * (0.5 * PLATE_M / np.abs(ray).max(axis=1))[:, None]
    rings = [
        np.column_stack([ring, np.full(sides, z)])
        for z in (0.0, THICKNESS_M)
        for ring in (outer, radius_m * ray)
    ]
    low_out, low_in, high_out, high_in = (n * sides for n in range(4))
    quads = np.concatenate(
        [
            np.column_stack([a + first, a + second, b + second, b + first])
            for a, b, first, second in (
                (low_out, high_out, k, after),
                (low_in, high_in, after, k),
                (high_out, high_in, k, after),
                (low_out, low_in, after, k),
            )
        ]
    )
    faces = np.concatenate([quads[:, [0, 1, 2]], quads[:, [0, 2, 3]]])
    plate = trimesh.Trimesh(np.concatenate(rings), faces, process=False)
    assert plate.is_watertight
    assert plate.volume > 0.0
    return plate


def _neck(radius_m: float, sides: int, turn: float, from_m: float = 0.0) -> trimesh.Trimesh:
    """A neck that stands out of the plate, turned by a part of a facet."""
    neck: trimesh.Trimesh = trimesh.creation.cylinder(
        radius_m, segment=[(0, 0, from_m), (0, 0, THICKNESS_M + NECK_M)], sections=sides
    )
    matrix = trimesh.transformations.rotation_matrix(  # type: ignore[no-untyped-call]
        turn * 2.0 * math.pi / sides, (0, 0, 1)
    )
    neck.apply_transform(matrix)
    return neck


def _exact_modulus_m(radius_m: float, sides: int) -> float:
    """``V/A`` of the plate with the neck as one body."""
    section = 0.5 * sides * radius_m**2 * math.sin(2.0 * math.pi / sides)
    around = 2.0 * sides * radius_m * math.sin(math.pi / sides)
    volume = PLATE_M**2 * THICKNESS_M + section * NECK_M
    return volume / (2.0 * PLATE_M**2 + 4.0 * PLATE_M * THICKNESS_M + around * NECK_M)


def _warning(result: CastingModelAnalysis) -> AnalysisWarning | None:
    found = [w for w in result.warnings if w.quantity == MODULUS_CLOSED_GAPS_QUANTITY]
    assert len(found) <= 1
    return found[0] if found else None


@pytest.mark.parametrize("spacing_m", [0.005, 0.0025, 0.00125])
@pytest.mark.parametrize(("radius_m", "sides"), [(0.01, 16), (0.02, 24), (0.035, 32)])
def test_a_turned_neck_in_its_hole(radius_m: float, sides: int, spacing_m: float) -> None:
    mesh = _joined(_plate_with_hole(radius_m, sides), _neck(radius_m, sides, 0.5))
    result = analyze_casting_model(mesh, spacing_m)
    exact_m = _exact_modulus_m(radius_m, sides)
    modulus_m = result.modulus.modulus_m
    assert modulus_m is not None
    # The result keeps the area on both sides of the slits.
    assert modulus_m < 0.95 * exact_m
    assert modulus_m == result.modulus.volume_m3 / result.modulus.cooling_area_m2
    warning = _warning(result)
    assert warning is not None
    assert warning.valid_max == modulus_m
    assert warning.value == pytest.approx(exact_m, rel=MODULUS_RTOL)
    assert warning in result.warnings


def test_the_second_modulus_is_no_upper_end_where_a_slit_is_wider_than_a_voxel() -> None:
    radius_m, sides = 0.045, 16
    mesh = _joined(_plate_with_hole(radius_m, sides), _neck(radius_m, sides, 0.5))
    result = analyze_casting_model(mesh, 0.0007)  # the slits are up to 0.86 mm deep
    warning = _warning(result)
    assert warning is not None
    assert warning.value is not None
    assert result.modulus.modulus_m is not None
    exact_m = _exact_modulus_m(radius_m, sides)
    assert result.modulus.modulus_m < warning.value < 0.96 * exact_m
    assert "where wider parts of the gaps still count" in warning.message
    assert "up to" not in warning.message


@pytest.mark.parametrize("spacing_m", [0.005, 0.0025])
def test_a_neck_whose_facets_match_has_no_warning(spacing_m: float) -> None:
    mesh = _joined(_plate_with_hole(0.02, 24), _neck(0.02, 24, 0.0))
    result = analyze_casting_model(mesh, spacing_m)
    assert _warning(result) is None
    assert result.modulus.modulus_m == pytest.approx(_exact_modulus_m(0.02, 24), rel=1e-6)


@pytest.mark.parametrize("spacing_m", [0.005, 0.0025])
def test_the_advice_to_let_the_neck_reach_into_the_casting(spacing_m: float) -> None:
    plate = trimesh.creation.box(
        bounds=[(-PLATE_M / 2, -PLATE_M / 2, 0.0), (PLATE_M / 2, PLATE_M / 2, THICKNESS_M)]
    )
    mesh = _joined(plate, _neck(0.02, 24, 0.5, from_m=0.02))
    result = analyze_casting_model(mesh, spacing_m)
    assert _warning(result) is None
    assert result.modulus.modulus_m == pytest.approx(_exact_modulus_m(0.02, 24), rel=MODULUS_RTOL)


SIDE_M, GAP_M = 0.05, 0.001


def _cubes_with_a_gap() -> list[trimesh.Trimesh]:
    """Two cubes with a gap, and one clear of them that moves the grid so that it closes the gap."""
    return [
        trimesh.creation.box(bounds=[(low, 0, 0), (low + SIDE_M, SIDE_M, SIDE_M)])
        for low in (0.0, SIDE_M + GAP_M, 2.0 * (SIDE_M + GAP_M) + 0.02)
    ]


@pytest.mark.parametrize("spacing_m", [0.005, 0.0025])
def test_a_real_gap_keeps_its_modulus_and_gets_the_other_one(spacing_m: float) -> None:
    """The two cubes stand on a plate, so they are one body with it."""
    length_m, foot_m = 2.0 * SIDE_M + GAP_M, 0.01
    foot = trimesh.creation.box(bounds=[(0, 0, -foot_m), (length_m, SIDE_M, 0)])
    result = analyze_casting_model(_joined(*_cubes_with_a_gap(), foot), spacing_m)
    volume_m3 = 3.0 * SIDE_M**3 + length_m * SIDE_M * foot_m
    area_m2 = (
        (5.0 + 5.0 + 6.0) * SIDE_M**2
        + 2.0 * (length_m + SIDE_M) * foot_m
        + (length_m + GAP_M) * SIDE_M
    )
    assert result.modulus.modulus_m == pytest.approx(volume_m3 / area_m2, rel=MODULUS_RTOL)
    warning = _warning(result)
    assert warning is not None
    assert warning.valid_max == result.modulus.modulus_m
    joined_m = volume_m3 / (area_m2 - 2.0 * SIDE_M**2)
    assert warning.value == pytest.approx(joined_m, rel=MODULUS_RTOL)
    assert "if the gaps are real, the modulus of" in warning.message


@pytest.mark.parametrize("spacing_m", [0.005, 0.0025])
def test_bodies_that_touch_nowhere_have_only_the_warning_about_near_bodies(
    spacing_m: float,
) -> None:
    result = analyze_casting_model(_joined(*_cubes_with_a_gap()), spacing_m)
    assert result.modulus.modulus_m == pytest.approx(SIDE_M / 6.0, rel=1e-6)
    assert _warning(result) is None
    assert NEAR_BODIES_QUANTITY in {w.quantity for w in result.warnings}


def test_one_body_does_not_look_for_gaps(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*_: object, **__: object) -> float:
        raise AssertionError("one body has no gap to another")

    monkeypatch.setattr(distance_analysis, "closed_gap_area_m2", fail)
    block = trimesh.creation.box(extents=(0.05, 0.05, 0.05))
    assert _warning(analyze_casting_model(_joined(block), 0.005)) is None


def _modulus(area_m2: float) -> RegionModulus:
    return RegionModulus(
        region=1,
        modulus_m=0.001 / area_m2,
        volume_m3=0.001,
        cooling_area_m2=area_m2,
        contact_area_m2=0.0,
        voxel_count=1,
        reference_volume_m3=None,
        unattributed_area_m2=0.0,
        surface_area_m2=area_m2,
    )


def test_the_warning_starts_above_the_tolerance_of_the_missing_area() -> None:
    modulus = _modulus(0.1)
    limit_m2 = 0.1 * UNRESOLVED_SURFACE_TOLERANCE
    assert closed_gap_warning(modulus, 0.0) is None
    assert closed_gap_warning(modulus, 0.999 * limit_m2) is None
    warning = closed_gap_warning(modulus, 1.001 * limit_m2)
    assert warning is not None
    assert "10 cm2 of the cooling area" in warning.message


def test_no_surface_outside_the_gaps_gives_no_second_modulus() -> None:
    assert closed_gap_warning(_modulus(0.1), 0.1) is None
