"""Tests of the hot spot and feeding zone workflow step (ADR 0011, proposed)."""

from __future__ import annotations

import json
import math
from fractions import Fraction
from typing import Any

import numpy as np
import pytest
import trimesh
from scipy.spatial.transform import Rotation

from mrfoundry.analysis.edt_field import DistanceField, distance_field_m
from mrfoundry.analysis.hot_spots import (
    HOT_SPOT_METHOD,
    HOT_SPOT_METHOD_VERSION,
    HOT_SPOT_UNRESOLVED_PROMINENCE_QUANTITY,
    HOT_SPOT_VOXELS_ACROSS_QUANTITY,
)
from mrfoundry.analysis.modulus import (
    MODULUS_FOR_RISER_UNKNOWN_QUANTITY,
    MODULUS_METHOD,
    MODULUS_METHOD_VERSION,
    MODULUS_REFERENCE_VOLUME_QUANTITY,
    MODULUS_UNRESOLVED_WALLS_QUANTITY,
    MODULUS_UNRESOLVED_WALLS_ZONES_QUANTITY,
    MODULUS_VOLUME_COUNTED_QUANTITIES,
    MODULUS_VOLUME_DEVIATION_QUANTITY,
    MODULUS_VOLUME_DEVIATION_RTOL,
    SHAPE_FACTORS,
    Shape,
)
from mrfoundry.analysis.zone_block import (
    ZONE_BLOCK_MODULUS_QUANTITY,
    ZONE_BLOCK_ZONES_QUANTITY,
    block_moduli,
)
from mrfoundry.analysis.zone_radius import (
    ZONE_ABOVE_RADIUS_QUANTITY,
    ZONES_ABOVE_RADIUS_QUANTITY,
)
from mrfoundry.core.units import format_significant
from mrfoundry.geometry import t0
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.mesh import VolumeFallback, VoxelGrid, generate_voxel_grid
from mrfoundry.mesh.fill_check import VOLUME_DEVIATION_RTOL
from mrfoundry.mesh.resolution import VOXELS_ACROSS_WALL_QUANTITY
from mrfoundry.project import AnalysisWarning
from mrfoundry.workflow import (
    STAGE_HOT_SPOTS,
    STAGE_ZONE_MODULI,
    CastingModelAnalysis,
    FeedingZoneAnalysis,
    analyze_casting_model,
    analyze_hot_spots,
)
from mrfoundry.workflow.hot_spots import ZONE_REFERENCE_VOLUME_QUANTITY

FLOAT32_RTOL = 2.0**-24
"""Relative rounding of a distance stored in float32."""

H = 0.0025
"""Grid spacing of the dumbbell tests, in meters."""

COUNTED_QUANTITY = MODULUS_VOLUME_COUNTED_QUANTITIES[VolumeFallback.UNDETERMINED_CELLS]
"""Quantity of the warning of a volume counted because two surfaces cross in a voxel."""

VOXELS_PER_INSCRIBED_RADIUS = 10
"""Grid spacing of the shape-factor tests: the inscribed radius over this many voxels."""


@pytest.fixture
def counted_volume(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every volume counted in voxels, as for a model without usable volume fractions."""
    monkeypatch.setattr(
        "mrfoundry.mesh.volume_attribution._fraction_source",
        lambda grid, surface: VolumeFallback.UNDETERMINED_CELLS,
    )


def _boxes(*boxes: tuple[tuple[float, float, float], tuple[float, float, float]]) -> SurfaceMesh:
    mesh = t0.boxes_union_mesh(boxes)
    return SurfaceMesh.from_arrays(mesh.vertices, mesh.faces, merge_vertices=False)


_DUMBBELL_BOXES = (
    ((0.0, 0.0, 0.0), (0.1, 0.1, 0.1)),
    ((0.1, 0.04, 0.04), (0.2, 0.06, 0.06)),
    ((0.2, 0.02, 0.02), (0.26, 0.08, 0.08)),
)
# Two cubes (100 mm and 60 mm) joined by a 20 mm x 20 mm bar: two zones, one neck.
DUMBBELL = _boxes(*_DUMBBELL_BOXES)
NECK_SECTION_M2 = 0.02 * 0.02
# The dumbbell with a 1 mm fin on the large cube. No voxel center of the 2.5 mm grid lies
# in the fin (y from 20 to 21 mm, centers at 18.75 and 21.25 mm), so its surface is
# attributed to no zone.
DUMBBELL_WITH_FIN = _boxes(*_DUMBBELL_BOXES, ((0.02, 0.02, 0.1), (0.08, 0.021, 0.16)))

# Elongated solids, so that their exact k = r / (V/A) is close to the factor of the ideal
# solid: a cylinder has k = 2 (1 + r/h) = 2.1, a square plate of thickness t and side L
# has k = 1 + 2 t / L = 1.2 (the end faces add cooling area).
SHAPE_SOLIDS: dict[Shape, t0.T0Solid] = {
    "sphere": t0.sphere(0.05),
    "cylinder": t0.cylinder(0.02, 0.4),
    "plate": t0.plate(0.02, 0.2, 0.2),
}


def _half_diagonal_m(analysis: FeedingZoneAnalysis) -> float:
    return 0.5 * math.sqrt(sum(step * step for step in analysis.hot_spots.field.grid.spacing_m))


@pytest.mark.parametrize("shape", sorted(SHAPE_SOLIDS))
def test_t0_solid_is_one_zone_with_the_shape_factor_of_its_ideal_solid(shape: Shape) -> None:
    solid = SHAPE_SOLIDS[shape]
    assert solid.inscribed_radius_m is not None
    casting = analyze_casting_model(
        solid.mesh, solid.inscribed_radius_m / VOXELS_PER_INSCRIBED_RADIUS
    )
    result = analyze_hot_spots(casting, solid.mesh)

    (zone,) = result.zones
    assert result.necks == ()
    assert not casting.warnings
    assert not result.warnings
    # One zone is the whole casting: its modulus is the modulus of the whole casting.
    assert zone.modulus_m == pytest.approx(casting.modulus.modulus_m, rel=1e-12)
    assert zone.contact_area_m2 == 0.0
    assert zone.volume_m3 == pytest.approx(casting.modulus.volume_m3)
    assert zone.shape_factor is not None
    assert zone.modulus_m is not None
    assert zone.shape_factor == zone.inscribed_radius_m / zone.modulus_m

    # Tolerance. The exact k of the solid lies between the ideal factor (no end faces) and
    # the larger of r / (V/A) of the finite solid and of its surface mesh (the facets of
    # the sphere put the mesh 0.1 % above 3). On the grid:
    # * the inscribed radius is within half a voxel diagonal e of the true one: the field
    #   overestimates the distance by at most e, and the nearest voxel center misses the
    #   center by at most e (mrfoundry.analysis.hot_spots, "Threshold"; the module
    #   docstring of mrfoundry.workflow.hot_spots, "Accuracy of k");
    # * with the whole surface attributed, the relative error of the zone modulus is the
    #   voxel-volume deviation, at most MODULUS_VOLUME_DEVIATION_RTOL without a warning
    #   (mrfoundry.analysis.modulus, "Accuracy"; no warning is asserted above).
    # So k lies in [k_low (1 - e/r) / (1 + RTOL), k_high (1 + e/r) / (1 - RTOL)].
    r = solid.inscribed_radius_m
    relative_radius_error = _half_diagonal_m(result) / r
    k_ideal = SHAPE_FACTORS[shape]
    k_high = max(r / solid.modulus_m, r / (solid.mesh.volume_m3 / solid.mesh.area_m2))
    lower = k_ideal * (1.0 - relative_radius_error) / (1.0 + MODULUS_VOLUME_DEVIATION_RTOL)
    upper = k_high * (1.0 + relative_radius_error) / (1.0 - MODULUS_VOLUME_DEVIATION_RTOL)
    assert lower <= zone.shape_factor <= upper


def test_dumbbell_has_two_zones_joined_by_the_bar_section() -> None:
    casting = analyze_casting_model(DUMBBELL, H)
    result = analyze_hot_spots(casting, DUMBBELL)

    big, small = result.zones
    assert (big.zone, small.zone) == (1, 2)
    assert big.prominence_m is None
    assert small.prominence_m is not None
    assert 0.0 <= big.position_m[0] <= 0.1
    assert 0.2 <= small.position_m[0] <= 0.26
    # The exact distance at a voxel center: at most half a voxel diagonal below the radius.
    reach_m = _half_diagonal_m(result)
    assert 0.05 - reach_m <= big.inscribed_radius_m <= 0.05 * (1.0 + FLOAT32_RTOL)
    assert 0.03 - reach_m <= small.inscribed_radius_m <= 0.03 * (1.0 + FLOAT32_RTOL)

    (neck,) = result.necks
    assert (neck.zone_a, neck.zone_b) == (1, 2)
    assert 0.01 - reach_m <= neck.neck_radius_m <= 0.01 * (1.0 + FLOAT32_RTOL)
    # The bar's 20 mm x 20 mm section, counted from voxel faces, is the contact of both.
    assert big.contact_area_m2 == pytest.approx(NECK_SECTION_M2)
    assert small.contact_area_m2 == pytest.approx(NECK_SECTION_M2)
    # The zones share the casting surface and the voxel volume.
    assert big.cooling_area_m2 + small.cooling_area_m2 == pytest.approx(DUMBBELL.area_m2)
    assert big.volume_m3 + small.volume_m3 == pytest.approx(casting.modulus.volume_m3)
    for zone, modulus in zip(result.zones, result.moduli, strict=True):
        assert zone.zone == modulus.region
        assert zone.modulus_m == modulus.modulus_m
        assert zone.volume_m3 == pytest.approx(modulus.volume_m3)
        assert zone.modulus_m is not None
        assert zone.shape_factor == zone.inscribed_radius_m / zone.modulus_m
    assert big.modulus_m is not None
    assert small.modulus_m is not None
    assert big.modulus_m > small.modulus_m
    assert not result.warnings


def test_a_distance_field_gives_the_same_zones() -> None:
    casting = analyze_casting_model(DUMBBELL, H)
    from_analysis = analyze_hot_spots(casting, DUMBBELL)
    from_field = analyze_hot_spots(casting.analysis.field, DUMBBELL)

    assert from_field.zones == from_analysis.zones
    assert from_field.necks == from_analysis.necks


def test_provenance_is_json_with_the_methods_and_versions() -> None:
    casting = analyze_casting_model(DUMBBELL, H)
    result = analyze_hot_spots(casting, DUMBBELL)
    record = json.loads(json.dumps(result.to_provenance(), allow_nan=False))

    assert record["hot_spot_method"] == HOT_SPOT_METHOD
    assert record["hot_spot_method_version"] == HOT_SPOT_METHOD_VERSION
    assert record["modulus_method"] == MODULUS_METHOD
    assert record["modulus_method_version"] == MODULUS_METHOD_VERSION
    assert record["spacing_m"] == [H, H, H]
    assert record["requested_min_prominence_m"] is None
    assert record["min_prominence_m"] == result.min_prominence_m
    assert record["regional_maxima"] == result.hot_spots.regional_maxima
    assert [zone["zone"] for zone in record["zones"]] == [1, 2]
    first = record["zones"][0]
    assert first["position_m"] == list(result.zones[0].position_m)
    assert first["shape_factor"] == result.zones[0].shape_factor
    assert first["contact_area_m2"] == result.zones[0].contact_area_m2
    assert first["prominence_m"] is None
    (neck,) = result.necks
    assert neck.neck_radius_uncertainty_m is not None
    assert record["necks"] == [
        {
            "zones": [1, 2],
            "neck_radius_m": neck.neck_radius_m,
            "neck_radius_uncertainty_m": neck.neck_radius_uncertainty_m,
            "neck_radius_uncertainty_above_m": neck.neck_radius_uncertainty_above_m,
            "connection_shown": True,
        }
    ]
    assert record["warnings"] == []
    assert set(record["timings_s"]) == {STAGE_HOT_SPOTS, STAGE_ZONE_MODULI}


def test_a_given_prominence_threshold_is_used_and_recorded() -> None:
    casting = analyze_casting_model(DUMBBELL, H)
    default = analyze_hot_spots(casting, DUMBBELL)
    prominence = default.zones[1].prominence_m
    assert prominence is not None

    merged = analyze_hot_spots(casting, DUMBBELL, min_prominence_m=prominence)

    # A maximum needs a prominence strictly larger than the threshold.
    (zone,) = merged.zones
    assert merged.necks == ()
    assert merged.min_prominence_m == prominence
    assert merged.to_provenance()["requested_min_prominence_m"] == prominence
    assert zone.volume_m3 == pytest.approx(casting.modulus.volume_m3)


@pytest.mark.parametrize(
    "threshold_m",
    [np.float32(0.004), Fraction(1, 250), 1],
    ids=["float32", "Fraction", "int"],
)
def test_the_requested_threshold_is_recorded_as_a_float(threshold_m: Any) -> None:
    # Issue #1663: every real threshold is recorded as the float it converts to, so the
    # record is JSON-serializable and agrees with the threshold the hot spots were
    # selected with.
    casting = analyze_casting_model(DUMBBELL, H)
    result = analyze_hot_spots(casting, DUMBBELL, min_prominence_m=threshold_m)

    assert type(result.requested_min_prominence_m) is float
    assert result.requested_min_prominence_m == float(threshold_m)
    record = json.loads(json.dumps(result.to_provenance(), allow_nan=False))
    # An int would survive JSON as an int.
    assert type(record["requested_min_prominence_m"]) is float
    assert record["requested_min_prominence_m"] == record["min_prominence_m"]


def test_hot_spot_warnings_are_propagated() -> None:
    # A 20 mm plate with 8 mm voxels: an inscribed diameter of 2.5 voxels.
    plate = t0.plate(0.02, 0.2, 0.2)
    result = analyze_hot_spots(analyze_casting_model(plate.mesh, 0.008), plate.mesh)

    # The plate is also the thinnest wall of the casting: the analysis warns about it too,
    # once on the result and not on the zone (issue #983).
    warning, wall_warning = result.warnings
    assert warning.quantity == HOT_SPOT_VOXELS_ACROSS_QUANTITY
    assert wall_warning.quantity == VOXELS_ACROSS_WALL_QUANTITY
    assert result.zones[0].warnings == (warning,)
    assert result.to_provenance()["warnings"] == [
        warning.model_dump(mode="json"),
        wall_warning.model_dump(mode="json"),
    ]


def test_modulus_warnings_are_propagated() -> None:
    result = analyze_hot_spots(analyze_casting_model(DUMBBELL_WITH_FIN, H), DUMBBELL_WITH_FIN)

    assert len(result.zones) == 2
    # The fin has no voxel, and its surface is in the modulus of the zones that have its metal: each
    # of them warns, with the modulus without that surface for a riser.
    walls = [w for w in result.warnings if w.quantity == MODULUS_UNRESOLVED_WALLS_QUANTITY]
    assert walls
    assert sum(m.unattributed_area_m2 for m in result.moduli) == pytest.approx(0.0, abs=1e-12)
    for warning in walls:
        (zone,) = (zone for zone in result.zones if warning in zone.warnings)
        assert warning.valid_max == zone.modulus_m
        assert warning.value is not None
        assert zone.modulus_m is not None
        assert warning.value > zone.modulus_m
        assert warning.message.startswith(f"size a riser for zone {zone.zone} from ")
    record = json.loads(json.dumps(result.to_provenance(), allow_nan=False))
    for zone, stored in zip(result.zones, record["zones"], strict=True):
        assert stored["warnings"] == [w.model_dump(mode="json") for w in zone.warnings]


def test_the_first_number_for_a_riser_is_not_below_the_thick_part() -> None:
    # Issue #2528: two blocks joined by a bar, and two webs of 4 mm between them that have no voxel.
    # The near surface of the webs still counts, so the modulus without the far surface is below
    # that of the thick part alone.
    mesh = _boxes(
        ((0.0, 0.0, 0.0), (0.08, 0.08, 0.08)),
        ((0.08, 0.02, 0.02), (0.18, 0.06, 0.06)),
        ((0.18, 0.0, 0.0), (0.27, 0.09, 0.09)),
        ((0.08, 0.038, 0.0), (0.18, 0.042, 0.02)),
        ((0.08, 0.038, 0.06), (0.18, 0.042, 0.08)),
    )
    result = analyze_hot_spots(analyze_casting_model(mesh, 0.01), mesh)
    raised = 0
    for zone, block in zip(result.zones, block_moduli(result.hot_spots, mesh), strict=True):
        warnings = {w.quantity: w for w in zone.warnings}
        walls = warnings.get(MODULUS_UNRESOLVED_WALLS_QUANTITY)
        # One advice for the riser: the warning about the thick part would call the same value
        # usually safe, and this one says that it can be less than half of the right one.
        assert ZONE_BLOCK_MODULUS_QUANTITY not in warnings
        assert walls is not None
        assert walls.value is not None
        assert zone.modulus_m is not None
        assert walls.value > zone.modulus_m
        assert block.modulus_m is not None
        if block.modulus_m > 1.1 * zone.modulus_m:
            raised += 1
            assert walls.value >= block.modulus_m
            assert f" from {format_significant(1e3 * walls.value, 4)} mm or more" in walls.message
    assert raised == 2
    assert ZONE_BLOCK_MODULUS_QUANTITY not in {w.quantity for w in result.warnings}


@pytest.mark.parametrize("count", [4, 5])
def test_more_than_four_zones_with_unresolved_walls_give_the_casting_one_warning(
    count: int,
) -> None:
    # Cubes joined by bars, each with a fin of 2 mm on top that has no voxel.
    parts = []
    for n in range(count):
        bar, left, fin, end, right = (round(0.1 * n + x, 6) for x in (-0.04, 0.0, 0.01, 0.05, 0.06))
        parts.append(((left, 0.0, 0.0), (right, 0.06, 0.06)))
        parts.append(((fin, 0.029, 0.06), (end, 0.031, 0.1)))
        if n:
            parts.append(((bar, 0.02, 0.02), (left, 0.04, 0.04)))
    mesh = _boxes(*parts)
    result = analyze_hot_spots(analyze_casting_model(mesh, 0.01), mesh)
    assert len(result.zones) == count
    excess = []
    for zone in result.zones:
        (own,) = [w for w in zone.warnings if w.quantity == MODULUS_UNRESOLVED_WALLS_QUANTITY]
        assert own.value is not None
        assert zone.modulus_m is not None
        excess.append(own.value / zone.modulus_m - 1.0)
    kinds = [w.quantity for w in result.warnings]
    if count == 4:
        assert kinds.count(MODULUS_UNRESOLVED_WALLS_QUANTITY) == 4
        assert MODULUS_UNRESOLVED_WALLS_ZONES_QUANTITY not in kinds
        return
    assert MODULUS_UNRESOLVED_WALLS_QUANTITY not in kinds
    (warning,) = [
        w for w in result.warnings if w.quantity == MODULUS_UNRESOLVED_WALLS_ZONES_QUANTITY
    ]
    assert warning.value == pytest.approx(max(excess))
    assert warning.message.startswith(
        "the moduli V/A of 5 zones (1, 2, 3, 4, 5) are too small for a riser: "
    )
    assert f"that modulus is up to {max(excess):.0%} above V/A (zone " in warning.message


def _cube_with_ribs(thick: float) -> SurfaceMesh:
    """A cube of 60 mm with four faces full of ribs, each midway between two voxel centers."""
    side, long = 0.06, 0.03
    ribs = []
    for y in (0.01 * n - thick / 2 for n in range(1, 6)):
        ribs += [
            ((side, y, 0.0), (side + long, y + thick, side)),
            ((-long, y, 0.0), (0.0, y + thick, side)),
            ((0.0, y, side), (side, y + thick, side + long)),
            ((0.0, y, -long), (side, y + thick, 0.0)),
        ]
    return _boxes(((0.0, 0.0, 0.0), (side, side, side)), *ribs)


def test_the_first_number_for_a_riser_is_at_least_a_third_of_the_radius() -> None:
    # Issue #2528: the roots of the ribs lie near the voxels and make the modulus of the block too
    # small. A convex body that holds a ball of radius r has V/A >= r/3; the cube alone has 10 mm.
    mesh = _cube_with_ribs(0.0015)
    casting = analyze_casting_model(mesh, 0.01)
    result = analyze_hot_spots(casting, mesh)
    (zone,) = result.zones
    (block,) = block_moduli(result.hot_spots, mesh)
    assert block.modulus_m is not None
    assert zone.inscribed_radius_m / 3 > block.modulus_m
    warnings = {w.quantity: w for w in zone.warnings}
    walls = warnings[MODULUS_UNRESOLVED_WALLS_QUANTITY]
    assert walls.value == pytest.approx(zone.inscribed_radius_m / 3)
    assert walls.message.startswith("size a riser for the casting from 8.333 mm or more, ")
    # Neither the thick part nor the whole casting names another number for a riser.
    assert ZONE_BLOCK_MODULUS_QUANTITY not in warnings
    (stored,) = (w for w in casting.warnings if w.quantity == MODULUS_UNRESOLVED_WALLS_QUANTITY)
    assert stored.value is None


def test_a_zone_with_too_much_lost_metal_has_no_number_for_a_riser() -> None:
    # Issue #2528: ribs of 3 mm without a voxel hold 130 of the 346 cm3. The values of such a grid
    # say nothing: here they are too small, and for a housing they were three times too large.
    mesh = _cube_with_ribs(0.003)
    result = analyze_hot_spots(analyze_casting_model(mesh, 0.01), mesh)
    (zone,) = result.zones
    warnings = {w.quantity: w for w in zone.warnings}
    unknown = warnings[MODULUS_FOR_RISER_UNKNOWN_QUANTITY]
    assert unknown.value == pytest.approx(1.0 - 0.06**3 / mesh.volume_m3, rel=1e-3)
    assert unknown.valid_max == VOLUME_DEVIATION_RTOL
    assert unknown.message.startswith("size no riser for the casting on this voxel grid, ")
    assert {MODULUS_UNRESOLVED_WALLS_QUANTITY, ZONE_BLOCK_MODULUS_QUANTITY}.isdisjoint(warnings)
    # A finer grid gives the modulus of the thick part.
    fine = analyze_hot_spots(analyze_casting_model(mesh, 0.0015), mesh)
    quantities = {w.quantity for w in fine.zones[0].warnings}
    assert MODULUS_FOR_RISER_UNKNOWN_QUANTITY not in quantities
    assert ZONE_BLOCK_MODULUS_QUANTITY in quantities


def test_a_lost_fin_on_a_small_zone_is_in_its_modulus_and_warns() -> None:
    # A 60 mm boss with a 4 mm fin, joined to a large plate. On the 10 mm grid no voxel center
    # lies in the fin. Its surface is less than 1 % of that of the casting, but without it the
    # modulus of the boss was more than 10 % too large.
    neck_m = 0.02
    fin = (0.004, 0.04, 0.055)
    mesh = _boxes(
        ((0.0, 0.0, 0.0), (0.4, 0.4, 0.06)),
        ((0.4, 0.18, 0.02), (0.44, 0.2, 0.04)),
        ((0.44, 0.16, 0.0), (0.5, 0.22, 0.06)),
        ((0.466, 0.17, 0.06), (0.466 + fin[0], 0.17 + fin[1], 0.06 + fin[2])),
    )
    casting = analyze_casting_model(mesh, 0.01)
    result = analyze_hot_spots(casting, mesh)
    assert result.volumes.fallback is None
    assert MODULUS_UNRESOLVED_WALLS_QUANTITY not in {w.quantity for w in casting.warnings}

    boss = max(result.zones, key=lambda zone: zone.position_m[0])
    assert boss.modulus_m is not None
    (warning,) = (w for w in boss.warnings if w.quantity == MODULUS_UNRESOLVED_WALLS_QUANTITY)
    # The boss with half of the neck.
    volume_m3 = 0.06**3 + neck_m**2 * 0.02 + fin[0] * fin[1] * fin[2]
    area_m2 = 6 * 0.06**2 - neck_m**2 + 4 * neck_m * 0.02 + 2 * (fin[0] + fin[1]) * fin[2]
    exact_m = volume_m3 / area_m2
    # The border between the zones lies on a voxel face, not in the middle of the neck.
    assert boss.modulus_m == pytest.approx(exact_m, rel=2 * CUBE_PAIR_RTOL)
    # The modulus for a riser is on the safe side: at least that of the boss without the fin.
    fin_m2 = 2 * (fin[0] + fin[1]) * fin[2]
    without_fin_m = (volume_m3 - fin[0] * fin[1] * fin[2]) / (area_m2 - fin_m2)
    assert warning.value is not None
    assert warning.value > 1.1 * boss.modulus_m
    assert warning.value > without_fin_m * (1.0 - CUBE_PAIR_RTOL)


@pytest.mark.parametrize("spacing_m", [None, 0.004, 0.0025])
def test_a_casting_drawn_as_several_bodies_has_the_volume_of_their_union(
    spacing_m: float | None,
) -> None:
    # The cubes of issue #2481 with the bar 3 mm into each of them (issue #1070).
    mesh = _separate_bodies(
        ((0.0, 0.0, 0.0), (0.06, 0.06, 0.06)),
        ((0.057, 0.018, 0.018), (0.143, 0.042, 0.042)),
        ((0.14, 0.0, 0.0), (0.201, 0.061, 0.061)),
    )
    casting = analyze_casting_model(mesh, spacing_m)
    result = analyze_hot_spots(casting, mesh)
    union_m3 = 0.06**3 + 0.061**3 + 0.08 * 0.024**2
    assert casting.modulus.volume_fallback is None
    assert casting.modulus.volume_m3 == pytest.approx(union_m3, rel=1e-3)
    assert COUNTED_QUANTITY not in {w.quantity for w in casting.warnings}
    assert len(result.zones) == 2
    assert result.voxel_volume_m3 == pytest.approx(casting.modulus.volume_m3, rel=1e-12)


def test_voids_that_overlap_warn_on_every_zone() -> None:
    # The two cubes with the bar as one body, and two overlapping voids in one of them.
    mesh = _separate_bodies(
        ((0.0, 0.0, 0.0), (0.06, 0.06, 0.06)),
        ((0.06, 0.018, 0.018), (0.14, 0.042, 0.042)),
        ((0.14, 0.0, 0.0), (0.201, 0.061, 0.061)),
        ((0.021, 0.021, 0.021), (0.032, 0.032, 0.032)),
        ((0.029, 0.023, 0.023), (0.041, 0.036, 0.036)),
        inward=(3, 4),
    )
    casting = analyze_casting_model(mesh, 0.004)
    result = analyze_hot_spots(casting, mesh)
    assert casting.modulus.volume_fallback is VolumeFallback.UNDETERMINED_CELLS
    (stored,) = (w for w in casting.warnings if w.quantity == COUNTED_QUANTITY)
    assert stored.code == "low_confidence"
    assert "bodies or voids of the model" in stored.message
    assert "join them into one in the CAD program" in stored.message
    assert result.warnings.count(stored) == 1
    assert len(result.zones) >= 2
    for zone in result.zones:
        assert stored in zone.warnings


@pytest.mark.parametrize("from_field", [False, True])
def test_the_volume_fractions_need_no_warning_about_the_voxel_volume(from_field: bool) -> None:
    # The sphere at 6 voxels across, whose voxel count is 20.5 % too large (next test).
    solid = SHAPE_SOLIDS["sphere"]
    casting = analyze_casting_model(solid.mesh, 0.1 / 6)
    result = analyze_hot_spots(casting.analysis.field if from_field else casting, solid.mesh)
    assert result.volumes.fallback is None
    assert result.warnings == ()
    assert result.voxel_volume_m3 == pytest.approx(solid.mesh.volume_m3, rel=1e-9)
    assert result.volume_deviation == pytest.approx(0.0, abs=1e-9)
    (zone,) = result.zones
    assert zone.modulus_m == pytest.approx(solid.mesh.volume_m3 / solid.mesh.area_m2, rel=1e-9)


@pytest.mark.usefixtures("counted_volume")
@pytest.mark.parametrize("from_field", [False, True])
def test_zone_moduli_warn_about_the_voxel_volume(from_field: bool) -> None:
    # The sphere at 6 voxels across, counted in voxels: the voxel volume is 20.5 % too large,
    # and the zone modulus carries the error (regression: the step gave no warning).
    solid = SHAPE_SOLIDS["sphere"]
    casting = analyze_casting_model(solid.mesh, 0.1 / 6)
    source = casting.analysis.field if from_field else casting
    result = analyze_hot_spots(source, solid.mesh)

    expected = casting.modulus.volume_deviation
    assert expected is not None
    assert expected > MODULUS_VOLUME_DEVIATION_RTOL
    counted, warning = result.warnings
    assert counted.quantity == COUNTED_QUANTITY
    assert warning.quantity == MODULUS_VOLUME_DEVIATION_QUANTITY
    assert warning.value == pytest.approx(expected, rel=1e-9)
    # One check, made by zone_moduli and carried by every zone modulus (review #241
    # finding 4): the step does not add a second warning for the same cause.
    assert "zone moduli are unreliable" in warning.message
    (modulus,) = result.moduli
    assert [w.quantity for w in modulus.warnings] == [
        COUNTED_QUANTITY,
        MODULUS_VOLUME_DEVIATION_QUANTITY,
    ]
    assert (warning.valid_min, warning.valid_max) == (
        -MODULUS_VOLUME_DEVIATION_RTOL,
        MODULUS_VOLUME_DEVIATION_RTOL,
    )
    assert result.volume_deviation == pytest.approx(expected, rel=1e-9)
    assert result.voxel_volume_m3 == pytest.approx(casting.modulus.volume_m3)
    assert result.reference_volume_m3 == solid.mesh.volume_m3
    (zone,) = result.zones
    assert zone.warnings == (counted, warning)
    record = json.loads(json.dumps(result.to_provenance(), allow_nan=False))
    both = [counted.model_dump(mode="json"), warning.model_dump(mode="json")]
    assert record["warnings"] == both
    assert record["zones"][0]["warnings"] == both
    assert record["voxel_volume_m3"] == result.voxel_volume_m3
    assert record["reference_volume_m3"] == result.reference_volume_m3


@pytest.mark.usefixtures("counted_volume")
def test_each_zone_gets_the_voxel_volume_warning_once() -> None:
    # The dumbbell at 12 mm voxels, counted: the voxel volume is 9.2 % too small. The small
    # block has a prominence of 19.5 mm, just below the default threshold of one voxel
    # diagonal (19.7 mm), so by default it is only named in a warning (next test).
    casting = analyze_casting_model(DUMBBELL, 0.012)
    result = analyze_hot_spots(casting, DUMBBELL, min_prominence_m=0.015)

    deviation = result.volume_deviation
    assert deviation is not None
    assert abs(deviation) > MODULUS_VOLUME_DEVIATION_RTOL
    volume_warnings = [
        w for w in result.warnings if w.quantity == MODULUS_VOLUME_DEVIATION_QUANTITY
    ]
    assert len(volume_warnings) == 1
    assert len(result.zones) == 2
    for zone in result.zones:
        assert volume_warnings[0] in zone.warnings


def test_a_hot_spot_just_below_the_threshold_is_named_in_a_warning() -> None:
    result = analyze_hot_spots(analyze_casting_model(DUMBBELL, 0.012), DUMBBELL)
    assert len(result.zones) == 1
    (warning,) = (
        w for w in result.warnings if w.quantity == HOT_SPOT_UNRESOLVED_PROMINENCE_QUANTITY
    )
    assert warning.value is not None
    assert warning.value == pytest.approx(0.0195, abs=1e-4)
    assert warning.value < result.hot_spots.min_prominence_m


def test_a_mesh_inside_the_solid_voxels_is_rejected() -> None:
    # The field of a 50 mm sphere with the mesh of a 30 mm sphere at the same center:
    # without the check the zone modulus was 2.8 times too large, without a warning.
    casting = analyze_casting_model(SHAPE_SOLIDS["sphere"].mesh, 0.005)
    small = t0.sphere(0.03).mesh
    with pytest.raises(ValueError, match="not the one the distance field was computed from"):
        analyze_hot_spots(casting, small)
    with pytest.raises(ValueError, match="not the one the distance field was computed from"):
        analyze_hot_spots(casting.analysis.field, small)


def test_a_voxel_just_outside_the_mesh_reads_farther_out_than_allowed() -> None:
    # Issue #1765: "0.001 m outside ... (at most 0.001 m ... allowed)" contradicts itself.
    grid = VoxelGrid(
        mask=np.ones((10, 10, 10), dtype=bool), origin_m=(0.0,) * 3, spacing_m=(0.002,) * 3
    )
    field = distance_field_m(grid)
    # The last voxel center is at x = 0.019 m.
    for x_max_m, outside in ((0.0179999997, "0.0010000003"), (0.015, "0.004")):
        mesh = _boxes(((0.0, 0.0, 0.0), (x_max_m, 0.02, 0.02)))
        with pytest.raises(ValueError, match="not the one the distance field") as error:
            analyze_hot_spots(field, mesh)
        assert f"center {outside} m outside the bounding box" in str(error.value)
        assert "along x (at most 0.001 m, half a voxel edge, allowed)" in str(error.value)


def test_a_larger_mesh_warns_about_the_voxel_volume() -> None:
    casting = analyze_casting_model(SHAPE_SOLIDS["sphere"].mesh, 0.005)
    large = t0.sphere(0.08).mesh
    result = analyze_hot_spots(casting, large)

    quantities = {w.quantity for w in result.warnings}
    assert MODULUS_VOLUME_DEVIATION_QUANTITY in quantities
    # The fractions of another solid are not those of the zones, so the voxels are counted.
    assert result.volumes.fallback is VolumeFallback.OTHER_SOLID
    assert result.volume_deviation == pytest.approx(
        casting.analysis.grid.volume_m3 / large.volume_m3 - 1.0
    )


def test_an_inverted_mesh_cannot_be_checked_and_warns() -> None:
    solid = SHAPE_SOLIDS["sphere"]
    casting = analyze_casting_model(solid.mesh, 0.01)
    inverted = SurfaceMesh.from_arrays(
        solid.mesh.vertices_m, solid.mesh.faces[:, ::-1], merge_vertices=False
    )
    assert inverted.volume_m3 < 0.0

    result = analyze_hot_spots(casting, inverted)

    (warning,) = result.warnings
    assert warning.quantity == ZONE_REFERENCE_VOLUME_QUANTITY
    assert warning.value == inverted.volume_m3
    assert result.reference_volume_m3 is None
    assert result.volume_deviation is None
    assert result.zones[0].warnings == (warning,)


def test_an_open_mesh_cannot_be_checked_and_warns() -> None:
    # An open mesh still has a positive signed volume, but it is not the volume of the
    # solid: the zone moduli must not be checked against it without a warning.
    solid = SHAPE_SOLIDS["sphere"]
    casting = analyze_casting_model(solid.mesh, 0.01)
    faces = solid.mesh.faces[1:]
    opened = SurfaceMesh.from_arrays(solid.mesh.vertices_m, faces, merge_vertices=False)
    assert not opened.is_watertight
    assert opened.volume_m3 > 0.0

    result = analyze_hot_spots(casting, opened)

    counted, warning = result.warnings
    assert counted.quantity == MODULUS_VOLUME_COUNTED_QUANTITIES[VolumeFallback.OPEN_SURFACE]
    assert warning.quantity == ZONE_REFERENCE_VOLUME_QUANTITY
    assert "not watertight" in warning.message
    assert result.reference_volume_m3 is None
    assert result.volume_deviation is None
    assert result.zones[0].warnings == (counted, warning)


@pytest.mark.parametrize("shape", ["sphere", "cylinder"])
def test_inscribed_radius_between_voxel_centers_is_biased_low(shape: Shape) -> None:
    # The documented bias of k (module docstring, "Accuracy of k"): with an even number of
    # voxels across, the true center lies between voxel centers, so the radius at the
    # nearest center is too small, by at most half a voxel diagonal.
    solid = SHAPE_SOLIDS[shape]
    r = solid.inscribed_radius_m
    assert r is not None
    # The radius inside the triangles, a little below that of the round solid (both solids are
    # convex and centered at the origin).
    corners = solid.mesh.triangles_m
    normals = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
    normals /= np.linalg.norm(normals, axis=1, keepdims=True)
    r_mesh = float(np.abs(np.einsum("ij,ij->i", normals, corners[:, 0])).min())
    assert 0.998 * r < r_mesh < r
    result = analyze_hot_spots(
        analyze_casting_model(solid.mesh, r / VOXELS_PER_INSCRIBED_RADIUS), solid.mesh
    )
    (zone,) = result.zones
    assert r_mesh * (1.0 - FLOAT32_RTOL) - _half_diagonal_m(result) <= zone.inscribed_radius_m
    assert zone.inscribed_radius_m < r_mesh
    assert zone.shape_factor is not None
    assert zone.shape_factor < r / solid.modulus_m
    assert not result.warnings


def test_stages_are_reported_and_timed() -> None:
    solid = SHAPE_SOLIDS["sphere"]
    casting = analyze_casting_model(solid.mesh, 0.01)
    stages: list[str] = []

    result = analyze_hot_spots(casting, solid.mesh, report_stage=stages.append)

    assert stages == [STAGE_HOT_SPOTS, STAGE_ZONE_MODULI]
    assert list(result.timings_s) == stages
    assert all(value >= 0.0 for value in result.timings_s.values())
    assert result.total_time_s == pytest.approx(sum(result.timings_s.values()))


@pytest.mark.filterwarnings("error")
def test_a_voxel_volume_that_overflows_raises() -> None:
    """A zone volume that overflows to inf raises instead of reaching the result (#1600).

    A block of 8 x 8 x 8 cells of 1e102 m has a finite cell volume of 1e306 m^3, but the
    512 cells overflow float64. Without the check, the voxel volume of the zones and the
    volume of every zone were inf, with only a warning that the mesh gives no reference
    volume. The edt package computes in float32, which cannot hold distances of that size,
    so the field is that of 1 m cells, scaled. The mesh is the block itself, built from
    integer corners and scaled, so that only its bounds are computed before the error.
    """
    spacing_m = 1e102
    mask = np.zeros((10, 10, 10), dtype=bool)
    mask[1:9, 1:9, 1:9] = True
    unit = VoxelGrid(mask=mask, origin_m=(0.0, 0.0, 0.0), spacing_m=(1.0,) * 3)
    grid = VoxelGrid(mask=mask, origin_m=(0.0, 0.0, 0.0), spacing_m=(spacing_m,) * 3)
    field = DistanceField(grid=grid, values_m=distance_field_m(unit).values_m * spacing_m)
    block = t0.boxes_union_mesh([((1.0, 1.0, 1.0), (9.0, 9.0, 9.0))])
    mesh = SurfaceMesh.from_arrays(
        np.asarray(block.vertices) * spacing_m, block.faces, merge_vertices=False
    )
    with pytest.raises(ValueError, match=r"^zone_volume_m3 must be finite"):
        analyze_hot_spots(field, mesh)


@pytest.mark.filterwarnings("ignore::RuntimeWarning")
def test_a_voxel_volume_of_all_zones_that_overflows_raises(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A sum of finite zone volumes that overflows to inf raises (#1600).

    Two separate blocks of 5 x 5 x 5 cells of 1e102 m give two zones of 125 cells, each of a
    finite 1.25e308 m^3, so the zones themselves pass. Their sum overflows float64: without
    the check, the voxel volume of all zones together was inf, with only a warning that the
    mesh gives no reference volume. The field and the mesh are built as in the test above.
    Here the hot spots are found, so the volume of the mesh is computed too: trimesh
    overflows on the powers of its coordinates, with NumPy warnings that are not checked.
    The modulus merges the vertices of the mesh, which is refused this far from the origin, so
    that check is switched off here.
    """
    monkeypatch.setattr(
        "mrfoundry.geometry.surface_mesh._require_mergeable", lambda corners_m: None
    )
    spacing_m = 1e102
    mask = np.zeros((13, 7, 7), dtype=bool)
    mask[1:6, 1:6, 1:6] = True
    mask[7:12, 1:6, 1:6] = True
    unit = VoxelGrid(mask=mask, origin_m=(0.0, 0.0, 0.0), spacing_m=(1.0,) * 3)
    grid = VoxelGrid(mask=mask, origin_m=(0.0, 0.0, 0.0), spacing_m=(spacing_m,) * 3)
    field = DistanceField(grid=grid, values_m=distance_field_m(unit).values_m * spacing_m)
    blocks = t0.boxes_union_mesh(
        [((1.0, 1.0, 1.0), (6.0, 6.0, 6.0)), ((7.0, 1.0, 1.0), (12.0, 6.0, 6.0))]
    )
    mesh = SurfaceMesh.from_arrays(
        np.asarray(blocks.vertices) * spacing_m, blocks.faces, merge_vertices=False
    )
    with pytest.raises(ValueError, match=r"^voxel_volume_m3 must be finite"):
        analyze_hot_spots(field, mesh)


def test_invalid_input() -> None:
    solid = SHAPE_SOLIDS["sphere"]
    casting = analyze_casting_model(solid.mesh, 0.01)
    with pytest.raises(TypeError, match="CastingModelAnalysis or a DistanceField"):
        analyze_hot_spots(casting.analysis, solid.mesh)  # type: ignore[arg-type]
    for bad in (-1e-3, math.nan, math.inf):
        with pytest.raises(ValueError, match="min_prominence_m"):
            analyze_hot_spots(casting, solid.mesh, min_prominence_m=bad)


# Issue #1941: overlapping bodies, each a separate closed shell. The volume enclosed by the
# surface counts an overlap once per body, the voxels count it once.
type _Box = tuple[tuple[float, float, float], tuple[float, float, float]]


def _separate_bodies(*boxes: _Box, inward: tuple[int, ...] = ()) -> SurfaceMesh:
    """One closed shell per box; the boxes listed in ``inward`` face into the box."""
    vertices, faces, offset = [], [], 0
    for number, box in enumerate(boxes):
        part = _boxes(box)
        vertices.append(part.vertices_m)
        part_faces = part.faces[:, ::-1] if number in inward else part.faces
        faces.append(part_faces + offset)
        offset += len(part.vertices_m)
    return SurfaceMesh.from_arrays(np.vstack(vertices), np.vstack(faces), merge_vertices=False)


OVERLAP = _separate_bodies(
    ((0.0, 0.0, 0.0), (0.05, 0.05, 0.05)), ((0.03, 0.01, 0.01), (0.09, 0.04, 0.04))
)
OVERLAP_BODIES_M3 = 1.79e-4
OVERLAP_UNION_M3 = 1.61e-4


def _checked_the_same(mesh: SurfaceMesh, spacing_m: float | None) -> FeedingZoneAnalysis:
    """The hot spot step after an analysis of ``mesh``, checked to use the reference of the
    whole-casting modulus, from the analysis and from its distance field alone."""
    casting = analyze_casting_model(mesh, spacing_m)
    result = analyze_hot_spots(casting, mesh)
    from_field = analyze_hot_spots(casting.analysis.field, mesh)
    for other in (result, from_field):
        assert other.reference_volume_m3 == pytest.approx(casting.modulus.reference_volume_m3)
        assert other.volume_deviation == pytest.approx(casting.modulus.volume_deviation, abs=1e-12)
        for quantity in (MODULUS_VOLUME_DEVIATION_QUANTITY, MODULUS_REFERENCE_VOLUME_QUANTITY):
            assert [w.quantity for w in other.warnings].count(quantity) == [
                w.quantity for w in casting.warnings
            ].count(quantity)
    return result


def _volume_quantities(result: FeedingZoneAnalysis) -> list[str | None]:
    checks = {
        MODULUS_VOLUME_DEVIATION_QUANTITY,
        MODULUS_REFERENCE_VOLUME_QUANTITY,
        ZONE_REFERENCE_VOLUME_QUANTITY,
    }
    return [w.quantity for w in result.warnings if w.quantity in checks]


def test_an_exact_grid_of_overlapping_bodies_has_no_volume_deviation() -> None:
    # Was -10.1 % on every spacing, with a warning that the moduli are unreliable.
    assert OVERLAP.volume_m3 == pytest.approx(OVERLAP_BODIES_M3)
    result = _checked_the_same(OVERLAP, 0.001)
    assert result.voxel_volume_m3 == pytest.approx(OVERLAP_UNION_M3)
    assert result.reference_volume_m3 == pytest.approx(OVERLAP_UNION_M3)
    assert result.volume_deviation == pytest.approx(0.0, abs=1e-9)
    assert _volume_quantities(result) == []


def test_overlapping_bodies_on_the_default_grid_are_exact() -> None:
    result = _checked_the_same(OVERLAP, None)
    assert result.volumes.fallback is None
    assert result.volume_deviation == pytest.approx(0.0, abs=1e-9)
    assert _volume_quantities(result) == []


def test_overlapping_bodies_on_a_given_grid_give_no_false_warning(
    request: pytest.FixtureRequest,
) -> None:
    # The surfaces of the bodies cross inside voxels, which are sampled (issue #1070).
    sampled = _checked_the_same(OVERLAP, 0.00375)
    assert sampled.volumes.fallback is None
    assert sampled.voxel_volume_m3 == pytest.approx(OVERLAP_UNION_M3, rel=1e-3)
    assert sampled.volume_deviation == pytest.approx(0.0, abs=1e-3)
    assert _volume_quantities(sampled) == []

    # Counted, the voxel volume is 3.4 % below the union (was reported as -13.1 %, with a warning).
    request.getfixturevalue("counted_volume")
    result = _checked_the_same(OVERLAP, 0.00375)
    assert result.volumes.fallback is VolumeFallback.UNDETERMINED_CELLS
    record = json.loads(json.dumps(result.to_provenance(), allow_nan=False))
    assert record["volume_method"] == "voxel_count"
    assert record["volume_fallback"] == "undetermined_cells"
    assert result.voxel_volume_m3 / OVERLAP_UNION_M3 - 1.0 == pytest.approx(-0.034, abs=0.001)
    assert result.volume_deviation is not None
    assert -MODULUS_VOLUME_DEVIATION_RTOL < result.volume_deviation < 0.0
    assert _volume_quantities(result) == []


def test_an_overlap_does_not_hide_a_real_volume_error(request: pytest.FixtureRequest) -> None:
    # At 25 mm the 80 mm riser is 4 voxels wide, 100 mm: counted, the voxel volume is 13.6 %
    # above the union. The overlap counted twice brought the deviation down to +1.4 %, without a
    # warning.
    riser = _separate_bodies(
        ((0.0, 0.0, 0.0), (0.1, 0.1, 0.1)), ((0.01, 0.01, 0.075), (0.09, 0.09, 0.15))
    )
    union_m3 = 0.1**3 + 0.08**2 * 0.05
    exact = _checked_the_same(riser, 0.025)
    assert exact.voxel_volume_m3 == pytest.approx(union_m3, rel=1e-9)
    assert exact.volume_deviation == pytest.approx(0.0, abs=1e-9)
    assert _volume_quantities(exact) == []

    request.getfixturevalue("counted_volume")
    result = _checked_the_same(riser, 0.025)
    assert result.voxel_volume_m3 / union_m3 - 1.0 == pytest.approx(0.136, abs=0.001)
    assert abs(result.voxel_volume_m3 / riser.volume_m3 - 1.0) < MODULUS_VOLUME_DEVIATION_RTOL
    assert result.volume_deviation is not None
    assert result.volume_deviation > MODULUS_VOLUME_DEVIATION_RTOL
    assert _volume_quantities(result) == [MODULUS_VOLUME_DEVIATION_QUANTITY]


def test_voids_and_bodies_apart_keep_the_enclosed_volume_as_reference() -> None:
    hollow = _separate_bodies(
        ((0.0, 0.0, 0.0), (0.1, 0.1, 0.1)), ((0.03, 0.03, 0.03), (0.07, 0.07, 0.07)), inward=(1,)
    )
    apart = _separate_bodies(
        ((0.0, 0.0, 0.0), (0.04, 0.04, 0.04)), ((0.06, 0.0, 0.0), (0.1, 0.04, 0.04))
    )
    for mesh in (hollow, apart):
        result = _checked_the_same(mesh, 0.01)
        assert result.reference_volume_m3 == pytest.approx(mesh.volume_m3, rel=1e-12)
        assert _volume_quantities(result) == []


def test_a_body_inside_another_can_still_warn_on_a_coarse_grid(
    request: pytest.FixtureRequest,
) -> None:
    # The known limit of the reference of a voxel count: it takes the overlap as the grid
    # counts it. The outer cube is exact on both grids, so the true deviation is 0. The body
    # inside it is filled with 0.64 dm3 instead of 0.48 dm3 at 10 mm, and that error counts. A
    # finer grid clears it.
    inside = _separate_bodies(
        ((0.0, 0.0, 0.0), (0.1, 0.1, 0.1)), ((0.014, 0.014, 0.004), (0.086, 0.086, 0.096))
    )
    body_m3 = 0.072 * 0.072 * 0.092
    # The volume fractions know the overlap exactly.
    exact = _checked_the_same(inside, 0.01)
    assert exact.voxel_volume_m3 == pytest.approx(1e-3, rel=1e-9)
    assert exact.reference_volume_m3 == pytest.approx(1e-3, rel=1e-9)
    assert _volume_quantities(exact) == []

    request.getfixturevalue("counted_volume")
    coarse = _checked_the_same(inside, 0.01)
    assert coarse.voxel_volume_m3 == pytest.approx(1e-3)
    assert coarse.reference_volume_m3 == pytest.approx(1e-3 + body_m3 - 6.4e-4)
    assert coarse.volume_deviation == pytest.approx(0.195, abs=0.001)
    assert _volume_quantities(coarse) == [MODULUS_VOLUME_DEVIATION_QUANTITY]

    fine = _checked_the_same(inside, 0.005)
    assert fine.voxel_volume_m3 == pytest.approx(1e-3)
    assert fine.volume_deviation is not None
    assert abs(fine.volume_deviation) < 0.04
    assert _volume_quantities(fine) == []


@pytest.mark.parametrize("inward", [(0,), (1,), (0, 1)])
def test_inverted_bodies_that_overlap_have_the_reference_of_the_correct_ones(
    inward: tuple[int, ...],
) -> None:
    # The voxel fill takes an inverted body as a body, whichever sign the whole surface has:
    # with the larger box inverted (or both) the signed volume of the mesh is negative.
    inverted = _separate_bodies(
        ((0.0, 0.0, 0.0), (0.05, 0.05, 0.05)),
        ((0.03, 0.01, 0.01), (0.09, 0.04, 0.04)),
        inward=inward,
    )
    assert (inverted.volume_m3 < 0.0) == (0 in inward)
    result = _checked_the_same(inverted, 0.0025)
    expected = _checked_the_same(OVERLAP, 0.0025)
    assert result.reference_volume_m3 == pytest.approx(expected.reference_volume_m3)
    assert _volume_quantities(result) == []


def test_an_unknown_overlap_warns_that_the_volume_was_not_checked() -> None:
    # One triangle turned over: the surface is closed, but which side of it is material, and
    # so the overlap of the two bodies, is not known.
    faces = OVERLAP.faces.copy()
    faces[0] = faces[0, ::-1]
    turned = SurfaceMesh.from_arrays(OVERLAP.vertices_m, faces, merge_vertices=False)
    assert turned.is_watertight
    casting = analyze_casting_model(turned, 0.0025)
    assert casting.modulus.reference_volume_m3 is None
    assert casting.modulus.volume_deviation is None
    result = _checked_the_unavailable(casting, turned)
    (warning,) = (w for w in result.warnings if w.quantity == MODULUS_REFERENCE_VOLUME_QUANTITY)
    assert "not consistently oriented" in warning.message


def _with_turned_triangles(solid: trimesh.Trimesh, turned: int) -> SurfaceMesh:
    faces = np.asarray(solid.faces).copy()
    faces[:turned] = faces[:turned, ::-1]
    return SurfaceMesh.from_arrays(np.asarray(solid.vertices), faces)


def _block(turn_rad: float) -> trimesh.Trimesh:
    # The turned triangles reach from the middle of the block, so each changes the volume.
    block: trimesh.Trimesh = trimesh.creation.box(extents=(0.1, 0.06, 0.03)).subdivide()
    axis = np.array([1.0, 2.0, 3.0]) / math.sqrt(14.0)
    block.vertices = Rotation.from_rotvec(turn_rad * axis).apply(block.vertices)
    return block


@pytest.mark.parametrize("turned", [1, 3])
@pytest.mark.parametrize(
    ("solid", "spacing_m", "volume_rtol"),
    [
        pytest.param(_block(0.0), 0.002, 1e-9, id="block on the grid"),
        pytest.param(_block(0.6), 0.004, 0.02, id="block across the grid"),
        # Coarse: in whole voxels the volume is 6 % too large.
        pytest.param(
            trimesh.creation.icosphere(subdivisions=3, radius=0.03), 0.006, 0.07, id="sphere"
        ),
    ],
)
def test_a_single_body_with_turned_triangles_warns_that_it_was_not_checked(
    solid: trimesh.Trimesh, spacing_m: float, volume_rtol: float, turned: int
) -> None:
    # Issue #2521: the grid holds the body whichever way its triangles face, but the volume
    # enclosed by the surface is not its volume. A correct modulus was compared with it and
    # called unreliable.
    mesh = _with_turned_triangles(solid, turned)
    assert mesh.volume_m3 != pytest.approx(solid.volume, rel=1e-6)
    casting = analyze_casting_model(mesh, spacing_m)
    assert casting.modulus.volume_m3 == pytest.approx(solid.volume, rel=volume_rtol)
    assert casting.modulus.reference_volume_m3 is None
    result = _checked_the_unavailable(casting, mesh)
    for warnings in (casting.modulus.warnings, result.warnings):
        # The volume is counted in whole voxels, and nothing calls the modulus unreliable.
        assert {w.quantity for w in warnings} == {
            "modulus_volume_counted_unknown_orientation",
            MODULUS_REFERENCE_VOLUME_QUANTITY,
        }
        (warning,) = (w for w in warnings if w.quantity == MODULUS_REFERENCE_VOLUME_QUANTITY)
        assert "not consistently oriented" in warning.message
        assert "overlap" not in warning.message


@pytest.mark.usefixtures("counted_volume")
def test_more_overlap_on_the_grid_than_body_volume_warns() -> None:
    # The same 60 mm x 60 mm x 100 mm bar twice, between two small cubes that set the
    # bounding box: at 50 mm the grid makes the bar 100 mm x 100 mm wide.
    bar = ((0.02, 0.02, 0.0), (0.08, 0.08, 0.1))
    twice = _separate_bodies(
        bar, bar, ((0.0, 0.0, 0.0), (0.001, 0.001, 0.001)), ((0.099, 0.099, 0.099), (0.1, 0.1, 0.1))
    )
    casting = analyze_casting_model(twice, 0.05)
    assert casting.modulus.reference_volume_m3 is None
    result = _checked_the_unavailable(casting, twice)
    (warning,) = (w for w in result.warnings if w.quantity == MODULUS_REFERENCE_VOLUME_QUANTITY)
    assert "more overlap" in warning.message
    assert warning.value is not None
    assert warning.value <= 0.0


def _checked_the_unavailable(
    casting: CastingModelAnalysis, mesh: SurfaceMesh
) -> FeedingZoneAnalysis:
    """The hot spot step without a reference volume: both steps say so (rule 11)."""
    assert [w.quantity for w in casting.warnings].count(MODULUS_REFERENCE_VOLUME_QUANTITY) == 1
    assert [w.quantity for w in casting.modulus.warnings].count(
        MODULUS_REFERENCE_VOLUME_QUANTITY
    ) == 1
    result = analyze_hot_spots(casting, mesh)
    assert result.reference_volume_m3 is None
    assert result.volume_deviation is None
    assert _volume_quantities(result) == [MODULUS_REFERENCE_VOLUME_QUANTITY]
    for zone in result.zones:
        assert MODULUS_REFERENCE_VOLUME_QUANTITY in {w.quantity for w in zone.warnings}
    json.dumps(result.to_provenance(), allow_nan=False)
    return result


def test_overlapping_bodies_that_share_an_edge_are_kept_apart() -> None:
    # An L of two boxes, 60 mm legs with 20 mm walls, 40 mm high (issue #2192).
    parts = [
        _boxes(((0.0, 0.0, 0.0), (0.06, 0.02, 0.04))),
        _boxes(((0.0, 0.0, 0.0), (0.02, 0.06, 0.04))),
    ]
    mesh = SurfaceMesh.from_arrays(
        np.concatenate([part.vertices_m for part in parts]),
        np.concatenate([parts[0].faces, parts[1].faces + len(parts[0].vertices_m)]),
        merge_vertices=False,
    )
    exact_m2 = 0.24 * 0.04 + 2 * 0.002
    casting = analyze_casting_model(mesh, thinnest_wall_m=0.02)
    assert casting.modulus.cooling_area_m2 == pytest.approx(exact_m2, rel=0.02)
    zones = analyze_hot_spots(casting, mesh).zones
    assert sum(zone.cooling_area_m2 for zone in zones) == pytest.approx(exact_m2, rel=0.02)


def test_a_boss_on_a_thin_plate_warns_on_its_zone_and_once_on_the_analysis() -> None:
    mesh = _boxes(((0.0, 0.0, 0.0), (0.1, 0.1, 0.008)), ((0.03, 0.03, 0.0), (0.07, 0.07, 0.04)))
    result = analyze_hot_spots(distance_field_m(generate_voxel_grid(mesh, 0.002)), mesh)
    (zone,) = result.zones
    for warnings in (zone.warnings, result.warnings):
        (warning,) = [w for w in warnings if w.quantity == ZONE_BLOCK_MODULUS_QUANTITY]
        assert warning.value is not None
        assert zone.modulus_m is not None
        assert warning.value > 1.3 * zone.modulus_m
    # The modulus of the zone stays that of the whole zone.
    assert zone.modulus_m == result.moduli[0].modulus_m


def _bosses(count: int) -> SurfaceMesh:
    """``count`` bosses of 24 mm in a row on a plate of 6 mm."""
    lefts = (0.01 + 0.05 * n for n in range(count))
    bosses = (((x, 0.013, 0.0), (x + 0.024, 0.037, 0.024)) for x in lefts)
    return _boxes(((0.0, 0.0, 0.0), (0.05 * count, 0.05, 0.006)), *bosses)


@pytest.mark.parametrize("count", [4, 5])
def test_more_than_four_zones_with_a_thick_part_give_the_casting_one_warning(count: int) -> None:
    mesh = _bosses(count)
    result = analyze_hot_spots(distance_field_m(generate_voxel_grid(mesh, 0.002)), mesh)
    assert len(result.zones) == count
    thick_m = []
    for zone in result.zones:
        (own,) = [w.value for w in zone.warnings if w.quantity == ZONE_BLOCK_MODULUS_QUANTITY]
        assert own is not None
        thick_m.append(own)
    kinds = [w.quantity for w in result.warnings]
    if count == 4:
        assert kinds.count(ZONE_BLOCK_MODULUS_QUANTITY) == 4
        assert ZONE_BLOCK_ZONES_QUANTITY not in kinds
        return
    assert ZONE_BLOCK_MODULUS_QUANTITY not in kinds
    (warning,) = [w for w in result.warnings if w.quantity == ZONE_BLOCK_ZONES_QUANTITY]
    pairs = zip(thick_m, result.zones, strict=True)
    assert warning.value == pytest.approx(max(m / (z.modulus_m or 0.0) for m, z in pairs) - 1.0)
    assert "the moduli of 5 zones (1, 2, 3, 4, 5)" in warning.message


# Issue #2481: two cubes joined by a bar of 24 mm x 24 mm, all flush at y = 0 except the bar.
# Counted in voxels, the smaller cube had the larger modulus on most of these grids, without a
# warning, and the riser of a feeding path is chosen by that order.
CUBE_PAIRS = [
    (0.060, 0.062, 0.0825, None),
    (0.060, 0.062, 0.0791, None),
    *((0.060, 0.061, 0.080, mm / 1e3 if mm else None) for mm in (None, 4, 3.5, 3, 2.5, 2, 1.5)),
]
"""Edges of the cubes, length of the bar and spacing, in meters (``None``: automatic)."""

CUBE_PAIR_RTOL = 0.01
"""Largest relative error of a zone modulus of :data:`CUBE_PAIRS` against ``V/A`` of a cube with
half the bar. Measured: 0.53 %, from the place of the zone border in the bar. A numerical
acceptance criterion, not a physical constant; the two cubes differ by 1.7 % to 3.3 %."""


def _cube_with_half_the_bar_m(edge_m: float, bar_m: float) -> float:
    bar_edge_m = 0.024
    volume_m3 = edge_m**3 + bar_edge_m**2 * bar_m / 2
    area_m2 = 6 * edge_m**2 - bar_edge_m**2 + 4 * bar_edge_m * bar_m / 2
    return volume_m3 / area_m2


@pytest.mark.parametrize(("small_m", "large_m", "bar_m", "spacing_m"), CUBE_PAIRS)
def test_the_larger_of_two_cubes_has_the_larger_modulus(
    small_m: float, large_m: float, bar_m: float, spacing_m: float | None
) -> None:
    mesh = _boxes(
        ((0.0, 0.0, 0.0), (small_m, small_m, small_m)),
        ((small_m, 0.018, 0.018), (small_m + bar_m, 0.042, 0.042)),
        ((small_m + bar_m, 0.0, 0.0), (small_m + bar_m + large_m, large_m, large_m)),
    )
    casting = analyze_casting_model(mesh, spacing_m)
    result = analyze_hot_spots(casting, mesh)

    # The casting as a whole is exact, and the zones add up to it.
    volume_m3 = small_m**3 + large_m**3 + 0.024**2 * bar_m
    assert casting.modulus.volume_fallback is None
    assert casting.modulus.volume_m3 == pytest.approx(volume_m3, rel=1e-9)
    assert math.fsum(zone.volume_m3 for zone in result.zones) == pytest.approx(volume_m3, rel=1e-9)
    assert result.voxel_volume_m3 == pytest.approx(volume_m3, rel=1e-9)

    small, large = sorted(result.zones, key=lambda zone: zone.position_m[0])
    assert small.modulus_m is not None
    assert large.modulus_m is not None
    assert small.modulus_m < large.modulus_m
    for zone, edge_m in ((small, small_m), (large, large_m)):
        exact_m = _cube_with_half_the_bar_m(edge_m, bar_m)
        assert zone.modulus_m == pytest.approx(exact_m, rel=CUBE_PAIR_RTOL)
    assert result.warnings == ()
    record = json.loads(json.dumps(result.to_provenance(), allow_nan=False))
    assert record["volume_method"] == "cut_cell_fractions"
    assert record["volume_fallback"] is None


def test_the_zones_of_a_turned_casting_add_up_to_its_volume() -> None:
    # No face lies on voxel faces, and a void shell adds a second body that is no metal.
    void = _separate_bodies(*_DUMBBELL_BOXES[:1], ((0.03, 0.03, 0.03), (0.07, 0.07, 0.07)))
    faces = np.vstack([DUMBBELL.faces, void.faces[12:, ::-1] - 8 + len(DUMBBELL.vertices_m)])
    vertices = np.vstack([DUMBBELL.vertices_m, void.vertices_m[8:]])
    c, s = math.cos(0.4), math.sin(0.4)
    turn = np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]]) @ np.array(
        [[1, 0, 0], [0, c, -s], [0, s, c]]
    )
    mesh = SurfaceMesh.from_arrays(vertices @ turn.T, faces, merge_vertices=False)
    volume_m3 = 0.1**3 + 0.06**3 + 0.02**2 * 0.1 - 0.04**3
    casting = analyze_casting_model(mesh, 0.004)
    result = analyze_hot_spots(casting, mesh)
    assert len(result.zones) > 1
    assert result.volumes.fallback is None
    assert casting.modulus.volume_m3 == pytest.approx(volume_m3, rel=1e-9)
    assert math.fsum(zone.volume_m3 for zone in result.zones) == pytest.approx(volume_m3, rel=1e-9)
    assert abs(casting.analysis.grid.volume_m3 / volume_m3 - 1.0) > 1e-4


_BoxM = tuple[tuple[float, float, float], tuple[float, float, float]]


def _crosses(count: int) -> list[_BoxM]:
    """``count`` crosses of issue #3186 above each other, 30 mm apart: a middle of 20 x 20 mm with
    four arms of 20 x 7 mm that end in blocks of 32 x 32 mm, 120 mm high."""
    boxes: list[_BoxM] = []
    for n in range(count):
        low, high = 0.15 * n, 0.15 * n + 0.12
        boxes += [
            ((-0.010, -0.049, low), (0.010, 0.049, high)),
            ((-0.049, -0.010, low), (0.049, 0.010, high)),
            ((-0.016, 0.017, low), (0.016, 0.049, high)),
            ((-0.016, -0.049, low), (0.016, -0.017, high)),
            ((0.017, -0.016, low), (0.049, 0.016, high)),
            ((-0.049, -0.016, low), (-0.017, 0.016, high)),
        ]
    return boxes


def _above_radius(warnings: tuple[AnalysisWarning, ...]) -> list[AnalysisWarning]:
    names = {ZONE_ABOVE_RADIUS_QUANTITY, ZONES_ABOVE_RADIUS_QUANTITY}
    return [w for w in warnings if w.quantity in names]


def test_a_zone_with_a_modulus_above_its_radius_warns_and_keeps_its_modulus() -> None:
    mesh = _boxes(*_crosses(1))
    spacing_m = (0.001, 0.001, 0.0015)
    result = analyze_hot_spots(distance_field_m(generate_voxel_grid(mesh, spacing_m)), mesh)
    *blocks, middle = result.zones
    assert len(blocks) == 4
    # The blocks are in contact too, but their modulus is below the radius.
    assert all(
        block.contact_area_m2 > 0.0 and not _above_radius(block.warnings) for block in blocks
    )
    # By hand: 81.6 cm3 over 47.2 cm2, with the arms cut in half.
    assert middle.modulus_m == pytest.approx(81.6e-6 / 47.2e-4, rel=0.002)
    assert middle.modulus_m == result.moduli[-1].modulus_m
    (warning,) = _above_radius(middle.warnings)
    assert warning.quantity == ZONE_ABOVE_RADIUS_QUANTITY
    assert warning.value == middle.modulus_m
    assert warning.valid_max == pytest.approx(
        middle.inscribed_radius_m + math.hypot(*spacing_m) / 2.0
    )
    assert _above_radius(result.warnings) == [warning]


@pytest.mark.parametrize("count", [4, 5])
def test_more_than_four_zones_above_their_radius_give_the_casting_one_warning(count: int) -> None:
    mesh = _boxes(*_crosses(count))
    result = analyze_hot_spots(distance_field_m(generate_voxel_grid(mesh, 0.002)), mesh)
    own = {zone.zone: _above_radius(zone.warnings) for zone in result.zones}
    warned = [zone for zone, warnings in own.items() if warnings]
    assert len(warned) == count
    assert all(w.quantity == ZONE_ABOVE_RADIUS_QUANTITY for ws in own.values() for w in ws)
    listed = _above_radius(result.warnings)
    if count == 4:
        assert listed == [own[zone][0] for zone in warned]
        return
    (warning,) = listed
    assert warning.quantity == ZONES_ABOVE_RADIUS_QUANTITY
    largest = max((own[zone][0] for zone in warned), key=lambda one: one.value or 0.0)
    assert (warning.value, warning.valid_max) == (largest.value, largest.valid_max)
    assert f"the moduli of 5 zones ({', '.join(map(str, warned))})" in warning.message
