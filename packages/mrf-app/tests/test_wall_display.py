"""How the thinnest wall is shown: estimate with uncertainty, given, not determined, not found.

The ``mrf`` command and the desktop app format the figures with the same functions
(:mod:`mrfoundry.app.wall_text`), so they show the same digits.
"""

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import numpy as np
import pytest

from mrfoundry.analysis.edt_field import distance_field_m
from mrfoundry.app.field_analysis import ShownAnalysis
from mrfoundry.app.wall_text import (
    format_length_mm,
    format_with_uncertainty_mm,
    wall_hidden_by_near_bodies,
    wall_not_determined,
)
from mrfoundry.core.units import format_significant, m_to_mm
from mrfoundry.mesh import VoxelGrid
from mrfoundry.mesh.fill_check import (
    UNRESOLVED_GAP_QUANTITY,
    UNRESOLVED_SURFACE_QUANTITY,
    VOLUME_DEVIATION_QUANTITY,
)
from mrfoundry.mesh.generate import WALL_ESTIMATE_QUANTITY
from mrfoundry.mesh.near_bodies import NEAR_BODIES_QUANTITY
from mrfoundry.project import AnalysisInputRef, AnalysisRecord, AnalysisWarning

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

_NOT_DETERMINED = "Thinnest wall: not determined (part of the solid is not resolved)"
_NEARLY_TOUCH = "Thinnest wall: not determined (separate bodies nearly touch)"
_NOT_FOUND = "Thinnest wall: not found"
_ESTIMATE = "Thinnest wall (estimate): {thickness} mm ± {uncertainty} mm"
_VOXELS_ACROSS = "Voxels across the thinnest wall"


@pytest.mark.parametrize(
    ("value_m", "uncertainty_m", "expected"),
    [
        # The wave-5 cases: 60 mm cylinder on the finer grid, the 40 mm one, and the
        # 32.19 mm the coarse grid gave (two voxels of 6.875 mm).
        (0.0383326, 0.00579, ("38", "6")),
        (0.0384655, 0.0032, ("38.5", "3.2")),
        (0.0321895, 0.01375, ("32", "14")),
        # Two significant digits from 100 to 354, one from 355, 950 rounds up to 1000.
        (0.0058, 0.0023, ("5.8", "2.3")),
        (0.0058, 0.000355, ("5.8", "0.4")),
        (0.0058, 0.00098, ("5.8", "1.0")),
        (0.2, 0.0961, ("200", "100")),
        (0.1, 0.0333, ("100", "33")),
        # Halves round up, not to even.
        (0.0425, 0.004, ("43", "4")),
    ],
)
def test_an_estimate_is_rounded_to_its_uncertainty(
    value_m: float, uncertainty_m: float, expected: tuple[str, str]
) -> None:
    assert format_with_uncertainty_mm(value_m, uncertainty_m) == expected


@pytest.mark.parametrize("uncertainty_m", [0.0, -0.001, float("nan"), float("inf")])
def test_an_invalid_uncertainty_is_rejected(uncertainty_m: float) -> None:
    with pytest.raises(ValueError, match="uncertainty"):
        format_with_uncertainty_mm(0.04, uncertainty_m)


@pytest.mark.parametrize("value_m", [float("inf"), float("-inf"), float("nan")])
def test_a_non_finite_value_is_rejected(value_m: float) -> None:
    # NaN used to give ("NaN", "1.0") and infinity a decimal.InvalidOperation.
    with pytest.raises(ValueError, match="value must be finite"):
        format_with_uncertainty_mm(value_m, 0.001)


@pytest.mark.parametrize(("value_m", "uncertainty_m"), [(1e306, 0.001), (0.01, 1e306)])
def test_a_length_too_large_for_millimeters_is_rejected(
    value_m: float, uncertainty_m: float
) -> None:
    # Finite in meters, infinite in millimeters.
    with pytest.raises(ValueError, match="too large"):
        format_with_uncertainty_mm(value_m, uncertainty_m)


def test_a_very_large_value_keeps_all_its_digits() -> None:
    # More digits than the default decimal precision (28): was a decimal.InvalidOperation.
    value, plus_minus = format_with_uncertainty_mm(1e30, 0.001)
    # 1e30 m is 1.0000000000000001e+33 mm in floating point, written out in full.
    assert (value, plus_minus) == ("1000000000000000100000000000000000.0", "1.0")


@pytest.mark.parametrize("uncertainty_m", [1e-300, 5e-324])
def test_a_very_small_uncertainty_gives_all_its_decimals(uncertainty_m: float) -> None:
    # Hundreds of decimals: was a decimal.InvalidOperation; 5e-324 is the smallest float.
    value, plus_minus = format_with_uncertainty_mm(0.01, uncertainty_m)
    decimals = len(plus_minus.split(".")[1])
    assert decimals > 290
    assert value == "10." + "0" * decimals
    assert float(plus_minus) == pytest.approx(m_to_mm(uncertainty_m), rel=0.06)


@pytest.mark.parametrize(
    ("length_m", "expected"),
    [
        (0.01234, "12.34"),
        (0.001234, "1.234"),
        # 9999.5 mm rounds to 10000 with four digits: a whole number, not 1e+04.
        (9.9995, "10000"),
        (12.345, "12345"),
        (1000.0, "1000000"),
        (1.234e-8, "0.00001234"),
    ],
)
def test_a_length_is_never_shown_in_exponent_notation(length_m: float, expected: str) -> None:
    text = format_length_mm(length_m)
    assert "e" not in text
    assert text == expected


def test_a_length_keeps_all_integer_digits_unlike_the_report_helper() -> None:
    # By design (see the docstring): 12.3456 m is 12346 mm here, 12350 in the report.
    assert format_length_mm(12.3456) == "12346"
    assert format_significant(m_to_mm(12.3456), 4) == "12350"
    # Below 10000 mm the two helpers agree.
    assert format_length_mm(0.01234) == format_significant(m_to_mm(0.01234), 4) == "12.34"


def _warning(quantity: str) -> AnalysisWarning:
    return AnalysisWarning(code="out_of_range", message="x", quantity=quantity, value=-0.5)


def test_only_an_estimate_on_an_unresolved_grid_is_not_determined() -> None:
    lost = [_warning(VOLUME_DEVIATION_QUANTITY)]
    assert wall_not_determined(None, "estimated", lost)
    # Stored before the generator left such estimates out: the value is not shown either.
    assert wall_not_determined(0.09, "estimated", [_warning(UNRESOLVED_SURFACE_QUANTITY)])
    assert not wall_not_determined(0.006, "given", lost)
    # A closed gap: the distance field next to it is too large, so the wall is not determined.
    closed_gap = [_warning(UNRESOLVED_GAP_QUANTITY)]
    assert wall_not_determined(None, "estimated", closed_gap)
    assert wall_not_determined(0.09, "estimated", closed_gap)
    assert not wall_not_determined(0.006, "given", closed_gap)
    # The gap between two bodies: only an estimate that the generator left out is not determined.
    near = [_warning(NEAR_BODIES_QUANTITY)]
    assert wall_not_determined(None, "estimated", near)
    assert not wall_not_determined(0.09, "estimated", near)
    assert not wall_not_determined(None, None, near)
    assert not wall_not_determined(0.09, "estimated", [_warning("spacing_m")])
    assert not wall_not_determined(None, None, lost)


def _record(**overrides: Any) -> AnalysisRecord:
    values: dict[str, Any] = {
        "name": "mrfoundry.analysis.distance_field",
        "version": "3",
        "created_at": datetime(2026, 11, 2, 9, 0, tzinfo=UTC),
        "input_model": AnalysisInputRef(
            path="input/housing.stl", sha256="0" * 64, source_unit="mm", scale_to_m=1e-3
        ),
        "grid": {"shape": [3, 3, 3]},
        "spacing_m": (0.0029, 0.0029, 0.0029),
        "max_distance_m": 0.02,
        "thinnest_wall_m": 0.0383326,
        "thinnest_wall_source": "estimated",
        "voxels_across_thinnest_wall": 13.2,
        "min_voxels_across_wall": 4.0,
    }
    values.update(overrides)
    return AnalysisRecord(**values)


def _shown(record: AnalysisRecord) -> ShownAnalysis:
    mask = np.zeros((3, 3, 3), dtype=bool)
    mask[1, 1, 1] = True
    grid = VoxelGrid(mask=mask, origin_m=(0.0, 0.0, 0.0), spacing_m=record.spacing_m)
    return ShownAnalysis.from_record(record, distance_field_m(grid))


@pytest.fixture
def polish(qapp: "QApplication") -> Iterator[None]:
    """Install the Polish translation for the duration of a test."""
    from PySide6.QtCore import QTranslator

    from mrfoundry.app.languages import translation_binary

    translator = QTranslator()
    assert translator.load(str(translation_binary("pl")))
    qapp.installTranslator(translator)
    yield
    qapp.removeTranslator(translator)


def _translated(context: str, source: str) -> str:
    from PySide6.QtCore import QCoreApplication

    text = QCoreApplication.translate(context, source)
    assert text != source, f"no Polish translation for {source!r}"
    return text


@pytest.mark.gui
def test_the_field_panel_shows_an_estimate_with_its_uncertainty(qapp: "QApplication") -> None:
    from mrfoundry.app.field_panel import FieldPanel

    panel = FieldPanel()
    panel.set_result(_shown(_record(thinnest_wall_uncertainty_m=0.00579)))
    info = panel.info_text()
    assert _ESTIMATE.format(thickness="38", uncertainty="6") in info
    assert f"{_VOXELS_ACROSS}: 13.2" in info


@pytest.mark.gui
def test_older_and_given_walls_are_shown_without_an_uncertainty(qapp: "QApplication") -> None:
    from mrfoundry.app.field_panel import FieldPanel
    from mrfoundry.app.project_panel import ProjectPanel

    panel, table = FieldPanel(), ProjectPanel()
    older = _record()  # stored before the uncertainty was recorded
    panel.set_result(_shown(older))
    assert "Thinnest wall (estimate): 38.33 mm\n" in panel.info_text()
    assert table.wall_cell_text(older) == "38.33"
    given = _record(thinnest_wall_m=0.04, thinnest_wall_source="given")
    panel.set_result(_shown(given))
    assert "Thinnest wall (given): 40 mm\n" in panel.info_text()
    assert table.wall_cell_text(given) == "40"
    assert table.wall_cell_text(_record(thinnest_wall_uncertainty_m=0.00579)) == "38 ± 6"


@pytest.mark.gui
@pytest.mark.parametrize("stored_value", [None, 0.09], ids=["current", "older"])
def test_a_wall_on_an_unresolved_grid_is_not_determined(
    qapp: "QApplication", stored_value: float | None
) -> None:
    from mrfoundry.app.field_panel import FieldPanel
    from mrfoundry.app.project_panel import ProjectPanel

    record = _record(
        spacing_m=(0.015, 0.015, 0.015),
        thinnest_wall_m=stored_value,
        voxels_across_thinnest_wall=None if stored_value is None else 6.0,
        warnings=[_warning(VOLUME_DEVIATION_QUANTITY), _warning(UNRESOLVED_SURFACE_QUANTITY)],
    )
    panel, table = FieldPanel(), ProjectPanel()
    panel.set_result(_shown(record))
    info = panel.info_text()
    assert _NOT_DETERMINED in info
    assert _VOXELS_ACROSS not in info
    assert "90" not in info
    # The warnings are kept.
    assert panel.warnings_text().count("Part of the solid is not resolved") == 2
    assert table.wall_cell_text(record) == "not determined"


@pytest.mark.parametrize(
    ("quantities", "spacing_only"),
    [
        ([UNRESOLVED_GAP_QUANTITY], True),
        # A closed gap next to a lost wall: the thinnest wall settles only the wall.
        ([UNRESOLVED_SURFACE_QUANTITY, UNRESOLVED_GAP_QUANTITY], True),
        ([UNRESOLVED_SURFACE_QUANTITY], False),
        ([VOLUME_DEVIATION_QUANTITY], False),
        ([NEAR_BODIES_QUANTITY], True),
        # Issue #2681: with an unreliable estimate the hint named the thinnest wall.
        ([NEAR_BODIES_QUANTITY, WALL_ESTIMATE_QUANTITY], True),
    ],
)
def test_the_cli_hint_for_a_closed_gap_names_only_the_spacing(
    quantities: list[str], spacing_only: bool
) -> None:
    import io

    from mrfoundry.app.cli_analysis import _print_analysis_notes

    record = _record(thinnest_wall_m=None, warnings=[_warning(q) for q in quantities])
    err = io.StringIO()
    _print_analysis_notes(record, err)
    hints = [line for line in err.getvalue().splitlines() if line.startswith("hint:")]
    assert len(hints) == 1
    assert "--spacing-mm" in hints[0]
    assert ("--thinnest-wall-mm" not in hints[0]) is spacing_only


def test_the_reason_names_near_bodies_only_when_the_solid_is_resolved() -> None:
    near = _warning(NEAR_BODIES_QUANTITY)
    assert wall_hidden_by_near_bodies([near])
    assert wall_hidden_by_near_bodies([_warning("spacing_m"), near])
    assert not wall_hidden_by_near_bodies([])
    for quantity in (
        VOLUME_DEVIATION_QUANTITY,
        UNRESOLVED_SURFACE_QUANTITY,
        UNRESOLVED_GAP_QUANTITY,
    ):
        assert not wall_hidden_by_near_bodies([near, _warning(quantity)])
        assert not wall_hidden_by_near_bodies([_warning(quantity)])


@pytest.mark.gui
@pytest.mark.parametrize(
    ("quantities", "line"),
    [
        ([UNRESOLVED_GAP_QUANTITY], _NOT_DETERMINED),
        ([NEAR_BODIES_QUANTITY], _NEARLY_TOUCH),
        ([NEAR_BODIES_QUANTITY, UNRESOLVED_GAP_QUANTITY], _NOT_DETERMINED),
    ],
)
def test_a_closed_gap_makes_the_wall_not_determined(
    qapp: "QApplication", quantities: list[str], line: str
) -> None:
    from mrfoundry.app.field_panel import FieldPanel
    from mrfoundry.app.project_panel import ProjectPanel

    record = _record(
        thinnest_wall_m=None,
        voxels_across_thinnest_wall=None,
        warnings=[_warning(quantity) for quantity in quantities],
    )
    panel, table = FieldPanel(), ProjectPanel()
    panel.set_result(_shown(record))
    assert line in panel.info_text().splitlines()
    assert table.wall_cell_text(record) == "not determined"


def _l_of_two_plates_without_an_inside_voxel() -> ShownAnalysis:
    """Analyze an L of two 2 mm plates on 100 mm voxels: no voxel center lies inside it."""
    from mrfoundry.app.analysis_resolution import AnalysisResolution
    from mrfoundry.app.analysis_worker import analyze_model
    from mrfoundry.geometry import SurfaceMesh

    # The L in the xz plane, counterclockwise seen from -y, extruded along y.
    section_m = [(0.0, 0.0), (0.1, 0.0), (0.1, 0.002), (0.002, 0.002), (0.002, 0.1), (0.0, 0.1)]
    corners = len(section_m)
    vertices_m = [(x, y, z) for y in (0.0, 0.1) for x, z in section_m]
    front = [(3, 4, 5), (3, 5, 0), (3, 0, 1), (3, 1, 2)]
    back = [(a + corners, c + corners, b + corners) for a, b, c in front]
    sides = []
    for i in range(corners):
        j = (i + 1) % corners
        sides += [(i, i + corners, j), (j, i + corners, j + corners)]
    mesh = SurfaceMesh.from_arrays(np.array(vertices_m), np.array(front + back + sides))
    analysis = analyze_model(mesh, AnalysisResolution(spacing_mm=100.0), lambda _stage: None)
    return ShownAnalysis.from_model_analysis(analysis.result)


@pytest.mark.gui
def test_a_wall_that_was_not_found_is_said_so(qapp: "QApplication") -> None:
    from mrfoundry.app.field_panel import FieldPanel

    shown = _l_of_two_plates_without_an_inside_voxel()
    assert shown.thinnest_wall_m is None
    panel = FieldPanel()
    panel.set_result(shown)
    lines = panel.info_text().splitlines()
    # The wall line stands where it always does; there is no voxel count without a wall.
    start = lines.index("Voxels inside the solid: 0")
    assert lines[start + 1 : start + 3] == [_NOT_FOUND, "Maximum distance: 0 mm"]


@pytest.mark.gui
def test_the_not_found_wall_is_translated_as_in_the_project_panel(
    qapp: "QApplication", polish: None
) -> None:
    from mrfoundry.app.field_panel import FieldPanel
    from mrfoundry.app.project_panel import ProjectPanel

    record = _record(
        thinnest_wall_m=None, thinnest_wall_source=None, voxels_across_thinnest_wall=None
    )
    panel, table = FieldPanel(), ProjectPanel()
    panel.set_result(_shown(record))
    text = _translated("FieldPanel", _NOT_FOUND)
    assert text in panel.info_text().splitlines()
    assert text.endswith(f": {table.wall_cell_text(record)}")
    assert table.wall_cell_text(record) == _translated("ProjectPanel", "not found")


@pytest.mark.gui
def test_the_new_wall_texts_are_translated(qapp: "QApplication", polish: None) -> None:
    from mrfoundry.app.field_panel import FieldPanel
    from mrfoundry.app.project_panel import ProjectPanel

    panel, table = FieldPanel(), ProjectPanel()
    panel.set_result(_shown(_record(thinnest_wall_uncertainty_m=0.00579)))
    estimate = _translated("FieldPanel", _ESTIMATE)
    assert estimate.format(thickness="38", uncertainty="6") in panel.info_text()
    lost = _record(thinnest_wall_m=None, warnings=[_warning(VOLUME_DEVIATION_QUANTITY)])
    panel.set_result(_shown(lost))
    assert _translated("FieldPanel", _NOT_DETERMINED) in panel.info_text()
    assert table.wall_cell_text(lost) == _translated("ProjectPanel", "not determined")


@pytest.mark.parametrize(
    ("length_m", "expected"),
    [(1e305, "1e+308"), (1e-303, "1e-300"), (1.5e20, "1.5e+23")],
)
def test_an_absurd_length_keeps_the_exponent_instead_of_hundreds_of_digits(
    length_m: float, expected: str
) -> None:
    assert format_length_mm(length_m) == expected


def test_the_report_mirrors_the_unresolved_quantities() -> None:
    from mrfoundry.mesh.fill_check import UNRESOLVED_GAP_QUANTITY
    from mrfoundry.report.html import _NEAR_BODIES_QUANTITY, _UNRESOLVED_SOLID_QUANTITIES

    assert _NEAR_BODIES_QUANTITY == NEAR_BODIES_QUANTITY
    assert {
        VOLUME_DEVIATION_QUANTITY,
        UNRESOLVED_SURFACE_QUANTITY,
        UNRESOLVED_GAP_QUANTITY,
    } == _UNRESOLVED_SOLID_QUANTITIES
