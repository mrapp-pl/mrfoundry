"""Display rows of the feeding-zone table (mrfoundry.app.feeding_zone_rows)."""

from dataclasses import replace
from types import SimpleNamespace
from typing import cast

import pytest

from mrfoundry.analysis.hot_spot_convergence import HotSpotConvergence, NeckComparison
from mrfoundry.analysis.hot_spots import ZoneConnection
from mrfoundry.analysis.modulus import MODULUS_CONTACT_GAPS_QUANTITY
from mrfoundry.app.cli_hot_spots import _zone_line
from mrfoundry.app.feeding_zone_rows import (
    MISSING,
    MISSING_ASCII,
    POSITION_SEPARATOR,
    ZoneRow,
    convergence_warnings,
    length_mm_text,
    neck_comparison_rows,
    neck_rows,
    position_mm_texts,
    warning_count_at_h,
    without_repeated_wall,
    zone_row,
    zone_rows,
)
from mrfoundry.core.validity import RuleWarning, WarningCode
from mrfoundry.mesh.narrow_places import NARROW_PLACE_QUANTITY, PLACE_RESOLVED
from mrfoundry.mesh.resolution import (
    HIDDEN_SECTION_QUANTITY,
    SECTION_RESOLVED,
    VOXELS_ACROSS_WALL_QUANTITY,
)
from mrfoundry.project import AnalysisWarning
from mrfoundry.workflow import FeedingZone

_SPACING_M = (0.001, 0.001, 0.001)


def _zone(**changes: object) -> FeedingZone:
    values: dict[str, object] = {
        "zone": 1,
        "position_m": (0.0125, -0.05, 0.1),
        "index": (1, 2, 3),
        "inscribed_radius_m": 0.025,
        "prominence_m": None,
        "volume_m3": 1.0e-3,
        "modulus_m": 0.0125,
        "cooling_area_m2": 0.06,
        "contact_area_m2": 0.0004,
        "shape_factor": 2.0,
        "warnings": (),
    }
    values.update(changes)
    return FeedingZone(**values)  # type: ignore[arg-type]


def _row(zone: FeedingZone, **options: str) -> ZoneRow:
    return zone_row(zone, _SPACING_M, **options)


def test_units_and_rounding() -> None:
    row = _row(_zone(prominence_m=0.0123456))
    assert row.zone == "1"
    assert row.position_mm == ("12.5", "-50", "100")
    assert row.inscribed_radius_mm == "25"
    assert row.prominence_mm == "12.35"  # 12.3456 mm, four significant digits
    assert row.volume_cm3 == "1000"  # 1e-3 m3
    assert row.modulus_mm == "12.5"
    assert row.cooling_area_cm2 == "600"  # 0.06 m2
    assert row.contact_area_cm2 == "4"  # 4e-4 m2
    assert row.shape_factor == "2"
    assert row.warning_count == "0"


def test_no_exponent_for_large_and_small_values() -> None:
    row = _row(_zone(volume_m3=0.123456, cooling_area_m2=1.0e-7, contact_area_m2=1.0e-9))
    assert row.volume_cm3 == "123500"  # 123456 cm3 to four significant digits
    assert row.cooling_area_cm2 == "0.001"
    assert row.contact_area_cm2 == "0.00001"
    assert all("e" not in cell for cell in row.cells())


def test_highest_hot_spot_has_no_prominence() -> None:
    assert _row(_zone(prominence_m=None)).prominence_mm == MISSING
    assert _row(_zone(prominence_m=0.002)).prominence_mm == "2"


def test_zero_prominence_is_a_number_not_missing() -> None:
    assert _row(_zone(prominence_m=0.0)).prominence_mm == "0"


def test_undefined_modulus_and_shape_factor_show_the_missing_mark() -> None:
    row = _row(_zone(modulus_m=None, shape_factor=None))
    assert row.modulus_mm == MISSING
    assert row.shape_factor == MISSING
    text = " ".join(row.cells()).lower()
    assert "nan" not in text
    assert "none" not in text


def test_non_finite_values_never_print_as_nan_or_inf() -> None:
    row = _row(_zone(modulus_m=float("nan"), shape_factor=float("inf")))
    assert row.modulus_mm == MISSING
    assert row.shape_factor == MISSING


def test_negative_zero_is_shown_as_zero() -> None:
    row = _row(_zone(position_m=(-0.0, 0.0, 1e-9)))
    assert row.position_mm[0] == "0"
    assert row.position_mm[1] == "0"
    assert row.position_mm[2] == "0.000001"


def test_decimal_point_of_the_ui_language() -> None:
    row = _row(_zone(prominence_m=0.0125), decimal_point=",")
    assert row.position_mm == ("12,5", "-50", "100")
    assert row.prominence_mm == "12,5"
    assert row.modulus_mm == "12,5"
    assert _row(_zone(shape_factor=2.76), decimal_point=",").shape_factor == "2,76"


def test_warning_count() -> None:
    warning = AnalysisWarning(code="out_of_range", message="x")
    assert _row(_zone(warnings=(warning, warning, warning))).warning_count == "3"


def test_cells_in_column_order_with_one_position_cell() -> None:
    cells = _row(_zone(prominence_m=0.005, warnings=())).cells()
    assert cells == (
        "1",
        POSITION_SEPARATOR.join(("12.5", "-50", "100")),
        "25",
        "5",
        "1000",
        "12.5",
        "600",
        "4",
        "2",
        "0",
    )


def test_rows_keep_the_order_of_the_zones() -> None:
    zones = (_zone(zone=1), _zone(zone=2, prominence_m=0.01), _zone(zone=3, modulus_m=None))
    rows = zone_rows(zones, _SPACING_M)
    assert [row.zone for row in rows] == ["1", "2", "3"]
    assert rows[2].modulus_mm == MISSING
    assert zone_rows((), _SPACING_M) == ()


def test_modulus_order_can_differ_from_radius_order() -> None:
    # ADR 0011: zone 2 has the smaller radius but the larger modulus; both are shown.
    rows = zone_rows(
        (
            _zone(zone=1, inscribed_radius_m=0.03, modulus_m=0.01, shape_factor=3.0),
            _zone(zone=2, inscribed_radius_m=0.02, modulus_m=0.012, shape_factor=1.667),
        ),
        _SPACING_M,
    )
    assert (rows[0].inscribed_radius_mm, rows[0].modulus_mm) == ("30", "10")
    assert (rows[1].inscribed_radius_mm, rows[1].modulus_mm) == ("20", "12")


def test_neck_rows() -> None:
    rows = neck_rows(
        (
            ZoneConnection(zone_a=1, zone_b=2, neck_radius_m=0.0125),
            ZoneConnection(zone_a=2, zone_b=3, neck_radius_m=0.004),
        )
    )
    assert [row.cells() for row in rows] == [("1", "2", "12.5"), ("2", "3", "4")]
    assert neck_rows(()) == ()
    assert neck_rows((ZoneConnection(1, 2, 0.0125),), decimal_point=",")[0].neck_radius_mm == "12,5"


def _compared(
    radii_m: tuple[float | None, float | None],
    ways_m: tuple[float, float],
    limit_m: float | None = 0.0025,
) -> NeckComparison:
    return NeckComparison(
        coarse_zones=(1, 2),
        fine_zones=(3, 1),
        coarse_radius_m=radii_m[0],
        fine_radius_m=radii_m[1],
        coarse_way_m=ways_m[0],
        fine_way_m=ways_m[1],
        coarse_range_m=None,
        fine_range_m=None,
        limit_m=limit_m,
    )


def test_neck_comparison_rows() -> None:
    both, through, one, unlimited = neck_comparison_rows(
        (
            _compared((0.0125, 0.012), (0.0125, 0.012)),
            _compared((0.0125, None), (0.0125, 0.013)),
            _compared((None, 0.004), (0.0, 0.004)),
            _compared((0.0125, 0.012), (0.0125, 0.012), limit_m=None),
        )
    )
    assert both.cells() == ("1-2", "3-1", "12.5", "12", "-0.5", "2.5")
    assert both.way_mm is None
    assert through.cells() == ("1-2", "3-1", "12.5", MISSING, "0.5", "2.5")
    assert through.way_mm == ("12.5", "13")
    assert one.cells() == ("1-2", "3-1", MISSING, "4", "4", MISSING)
    assert one.way_mm is None
    assert unlimited.limit_mm == MISSING
    assert neck_comparison_rows(()) == ()
    (row,) = neck_comparison_rows((_compared((0.0125, None), (0.0125, 0.013)),), ",", MISSING_ASCII)
    assert row.cells() == ("1-2", "3-1", "12,5", "-", "0,5", "2,5")


@pytest.mark.parametrize("value_m", [float("nan"), float("inf")])
def test_non_finite_neck_radius_is_missing(value_m: float) -> None:
    assert neck_rows((ZoneConnection(1, 2, value_m),))[0].neck_radius_mm == MISSING


def test_ascii_missing_marker_for_the_console() -> None:
    row = _row(_zone(prominence_m=None, modulus_m=None, shape_factor=None), missing=MISSING_ASCII)
    assert (row.prominence_mm, row.modulus_mm, row.shape_factor) == ("-", "-", "-")
    neck = neck_rows((ZoneConnection(1, 2, float("nan")),), missing=MISSING_ASCII)[0]
    assert neck.neck_radius_mm == "-"
    assert all(cell.isascii() for cell in row.cells())


def test_length_mm_text_and_picometer_residue() -> None:
    assert length_mm_text(0.0069282) == "6.928"
    assert length_mm_text(None) == MISSING
    assert length_mm_text(1e-19) == "0"
    assert _row(_zone(position_m=(4.3e-19, -1e-19, 0.1))).position_mm == ("0", "0", "100")


def test_value_not_finite_after_the_conversion_is_missing() -> None:
    # 1e306 m is finite, 1e309 mm is not: the conversion overflows to inf.
    assert length_mm_text(1e306) == MISSING
    assert length_mm_text(-1e306) == MISSING
    assert length_mm_text(1e306, missing=MISSING_ASCII) == MISSING_ASCII
    row = _row(_zone(volume_m3=1e306, cooling_area_m2=1e306, contact_area_m2=-1e306))
    assert (row.volume_cm3, row.cooling_area_cm2, row.contact_area_cm2) == (
        MISSING,
        MISSING,
        MISSING,
    )
    assert "inf" not in " ".join(row.cells()).lower()


def test_exponent_boundary_of_the_shown_unit() -> None:
    # Plain decimals reach up to below 1e15 in the shown unit (format_significant);
    # from there the exponent is kept instead of a string of zeros.
    assert length_mm_text(9.999e11) == "999900000000000"
    assert length_mm_text(1e12) == "1e+15"
    assert length_mm_text(2e12) == "2e+15"


def test_position_far_from_the_origin_is_fine_enough_for_the_spacing() -> None:
    # the examples of issue #1942: four significant digits gave 12020 for all three x
    dumbbell = _zone(position_m=(12.02125, -2.97915, 2.519))
    assert zone_row(dumbbell, (0.0025,) * 3).position_mm == ("12021", "-2979", "2519")
    first = _zone(position_m=(12.01575, 0.00375, 0.00375))
    second = _zone(position_m=(12.02375, 0.00275, 0.00275))
    rows = zone_rows((first, second), (0.0005,) * 3)
    assert [row.position_mm for row in rows] == [
        ("12015.8", "3.75", "3.75"),
        ("12023.8", "2.75", "2.75"),
    ]
    # a size keeps its four significant digits
    assert zone_row(_zone(inscribed_radius_m=12.02125), (0.0005,) * 3).inscribed_radius_mm == (
        "12020"
    )


def test_each_coordinate_uses_the_spacing_of_its_axis() -> None:
    position_m = (1.00026, 1.00026, 1.00026)
    assert position_mm_texts(position_m, (0.0005, 0.003, 0.00005)) == (
        "1000.3",
        "1000",
        "1000.26",
    )
    assert position_mm_texts(position_m, (0.0005,) * 3, ",") == ("1000,3",) * 3


def test_position_that_is_not_finite_is_missing() -> None:
    # 1e306 m is finite, 1e309 mm is not
    position_m = (float("nan"), float("-inf"), 1e306)
    assert position_mm_texts(position_m, _SPACING_M) == (MISSING,) * 3
    assert position_mm_texts(position_m, _SPACING_M, missing=MISSING_ASCII) == ("-",) * 3


def _wall_warning(value: float | None, valid_min: float | None = 4.0) -> AnalysisWarning:
    return AnalysisWarning(
        code="out_of_range",
        message="thin wall",
        quantity=VOXELS_ACROSS_WALL_QUANTITY,
        value=value,
        valid_min=valid_min,
    )


def test_stored_wall_warning_is_left_out_only_for_the_same_count_and_requirement() -> None:
    wall = _wall_warning

    other = AnalysisWarning(code="out_of_range", message="other", quantity="other", value=2.0)
    stored = [wall(2.0, 4.0), wall(3.0, 4.0), wall(2.0, 6.0), other]
    assert without_repeated_wall(stored, [wall(2.0, 4.0), other]) == stored[1:]
    assert without_repeated_wall(stored, []) == stored


@pytest.mark.parametrize(
    ("stored", "hot_spot", "repeated"),
    [
        (2.0, 2.0000000949949026, True),  # a given wall and its estimate (issue #2317)
        (2.0, 2.004, True),  # both read 2.00
        (2.0, 2.01, False),  # 2.00 and 2.01
        (3.996, 3.997, False),  # just below the minimum more decimals are shown
        (None, None, True),
        (None, 2.0, False),
    ],
)
def test_wall_counts_are_compared_as_they_read(
    stored: float | None, hot_spot: float | None, repeated: bool
) -> None:
    warning = _wall_warning(stored)
    kept = without_repeated_wall([warning], [_wall_warning(hot_spot)])
    assert kept == ([] if repeated else [warning])


def test_wall_counts_without_a_requirement_are_compared_as_they_read() -> None:
    stored = [_wall_warning(2.0, None), _wall_warning(2.0)]
    assert without_repeated_wall(stored, [_wall_warning(2.0000000949949026, None)]) == stored[1:]


_RESOLVED = {HIDDEN_SECTION_QUANTITY: SECTION_RESOLVED, NARROW_PLACE_QUANTITY: PLACE_RESOLVED}


def _estimate_warning(quantity: str, resolved: bool, thickness_m: float = 0.01) -> RuleWarning:
    end = f"so {_RESOLVED[quantity]}" if resolved else "if it is relevant, give its thickness"
    return RuleWarning(
        code=WarningCode.OUT_OF_RANGE, quantity=quantity, value=thickness_m, message=f"thin; {end}"
    )


def _check(
    coarse: list[RuleWarning], fine: list[RuleWarning], spacing_m: float = 0.002
) -> HotSpotConvergence:
    """A check with the spacing h = ``spacing_m``: 4 voxels are 8 mm at 2 mm."""
    grid = SimpleNamespace(max_spacing_m=spacing_m)
    result = SimpleNamespace(
        warnings=(*coarse, *fine),
        grid_warnings=(tuple(coarse), tuple(fine)),
        study=SimpleNamespace(coarse=SimpleNamespace(field=SimpleNamespace(grid=grid))),
    )
    return cast(HotSpotConvergence, result)


@pytest.mark.parametrize("quantity", [HIDDEN_SECTION_QUANTITY, NARROW_PLACE_QUANTITY])
def test_a_warning_about_the_estimate_alone_is_listed_for_one_grid(quantity: str) -> None:
    # Issue #3248. The two warnings of a pair are equal, so only their identity tells them apart.
    resolved, unresolved = (_estimate_warning(quantity, enough) for enough in (True, False))
    again, still_unresolved = resolved.model_copy(), unresolved.model_copy()

    both = _check([resolved], [again])
    (listed,) = convergence_warnings(both)
    assert listed is resolved
    assert warning_count_at_h(both) == 0

    only_fine = _check([unresolved], [again], 0.004)
    assert convergence_warnings(only_fine) == (unresolved, again)
    assert warning_count_at_h(only_fine) == 1

    neither = _check([unresolved], [still_unresolved], 0.006)
    assert convergence_warnings(neither) == (unresolved, still_unresolved)
    assert warning_count_at_h(neither) == 1

    # Without one at h, nothing else tells it.
    assert convergence_warnings(_check([], [again])) == (again,)


@pytest.mark.parametrize("quantity", [HIDDEN_SECTION_QUANTITY, NARROW_PLACE_QUANTITY])
def test_a_place_that_only_the_finer_grid_resolves_stays_next_to_a_repeated_one(
    quantity: str,
) -> None:
    # 10 mm have 5 voxels at h and 6 mm only 3; at h/2 both have enough.
    wide, thin = (_estimate_warning(quantity, *of) for of in ((True, 0.01), (False, 0.006)))
    wide_again, thin_resolved = (_estimate_warning(quantity, True, m) for m in (0.01, 0.006))
    check = _check([wide, thin], [wide_again, thin_resolved])
    assert convergence_warnings(check) == (wide, thin, thin_resolved)
    assert warning_count_at_h(check) == 1


def test_warnings_about_something_else_stay_for_both_grids() -> None:
    section = _estimate_warning(HIDDEN_SECTION_QUANTITY, True)
    place = _estimate_warning(NARROW_PLACE_QUANTITY, True)
    # A section at h does not tell about a place at h/2.
    assert convergence_warnings(_check([section], [place])) == (section, place)
    # Another quantity stays on both grids and counts at h, also with the same end of its text.
    other = section.model_copy(update={"quantity": VOXELS_ACROSS_WALL_QUANTITY})
    check = _check([section, other], [section.model_copy(), other.model_copy()])
    assert convergence_warnings(check) == (section, other, other)
    assert warning_count_at_h(check) == 1


def test_the_line_of_a_zone_has_its_modulus_with_the_surface_in_contact_gaps() -> None:
    # The list of warnings can have one text for many zones, without the value of each.
    warning = AnalysisWarning(
        code="low_confidence", quantity=MODULUS_CONTACT_GAPS_QUANTITY, value=0.008163, message="raw"
    )
    row = _row(_zone(warnings=(warning,)))
    assert row.modulus_with_gaps_mm == "8.163"
    assert "M = 12.5 mm, M with the gaps = 8.163 mm, A cooling" in _zone_line(row)
    # Beside the modulus of the same metal, not after that of the thick part.
    both = replace(row, thick_part_modulus_mm="15.2")
    assert "M with the gaps = 8.163 mm, M thick part = 15.2 mm, A cooling" in _zone_line(both)
    plain = _row(_zone())
    assert plain.modulus_with_gaps_mm is None
    assert "with the gaps" not in _zone_line(plain)
