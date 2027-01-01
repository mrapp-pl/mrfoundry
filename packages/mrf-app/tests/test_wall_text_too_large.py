"""An estimated wall too large for millimeters is shown as the value alone, never an exception.

The project accepts any finite positive length, but ``format_with_uncertainty_mm`` raises when
the value or its uncertainty is finite in meters and not in millimeters (above about 1.8e305 m).
The project table and the field panel then show the same text as for an estimate without a
stated uncertainty (issue #1371).
"""

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import numpy as np
import pytest

from mrfoundry.analysis.edt_field import distance_field_m
from mrfoundry.app.field_analysis import ShownAnalysis
from mrfoundry.app.wall_text import format_with_uncertainty_mm
from mrfoundry.mesh import VoxelGrid
from mrfoundry.project import AnalysisInputRef, AnalysisRecord

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

_WALL_M = 0.0384655
_UNCERTAINTY_M = 0.0032
_TOO_LARGE_M = 1e306

# (thinnest wall, its uncertainty): the value, or the uncertainty, is too large.
_TOO_LARGE = [(_TOO_LARGE_M, _UNCERTAINTY_M), (_WALL_M, _TOO_LARGE_M)]
_IDS = ["huge value", "huge uncertainty"]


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
        "thinnest_wall_m": _WALL_M,
        "thinnest_wall_uncertainty_m": _UNCERTAINTY_M,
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


@pytest.mark.parametrize(("wall_m", "uncertainty_m"), _TOO_LARGE, ids=_IDS)
def test_the_lengths_are_too_large_for_millimeters(wall_m: float, uncertainty_m: float) -> None:
    """The precondition of this file: the formatter rejects these lengths."""
    with pytest.raises(ValueError, match="too large"):
        format_with_uncertainty_mm(wall_m, uncertainty_m)


@pytest.mark.gui
@pytest.mark.parametrize(("wall_m", "uncertainty_m"), _TOO_LARGE, ids=_IDS)
def test_the_project_table_shows_the_value_alone(
    qapp: "QApplication", wall_m: float, uncertainty_m: float
) -> None:
    from mrfoundry.app.project_panel import ProjectPanel

    panel = ProjectPanel()
    record = _record(thinnest_wall_m=wall_m, thinnest_wall_uncertainty_m=uncertainty_m)
    without = _record(thinnest_wall_m=wall_m, thinnest_wall_uncertainty_m=None)
    text = panel.wall_cell_text(record)
    assert text == panel.wall_cell_text(without)
    assert "\N{PLUS-MINUS SIGN}" not in text


@pytest.mark.gui
@pytest.mark.parametrize(("wall_m", "uncertainty_m"), _TOO_LARGE, ids=_IDS)
def test_the_field_panel_shows_the_value_alone(
    qapp: "QApplication", wall_m: float, uncertainty_m: float
) -> None:
    from mrfoundry.app.field_panel import FieldPanel

    panel = FieldPanel()
    record = _record(thinnest_wall_m=wall_m, thinnest_wall_uncertainty_m=uncertainty_m)
    without = _record(thinnest_wall_m=wall_m, thinnest_wall_uncertainty_m=None)
    text = panel.wall_text(_shown(record))
    assert text == panel.wall_text(_shown(without))
    assert text.startswith("Thinnest wall (estimate): ")
    assert "\N{PLUS-MINUS SIGN}" not in text
    panel.set_result(_shown(record))
    assert text in panel.info_text()


@pytest.mark.gui
def test_a_huge_uncertainty_shows_the_rounded_value(qapp: "QApplication") -> None:
    from mrfoundry.app.field_panel import FieldPanel
    from mrfoundry.app.project_panel import ProjectPanel

    record = _record(thinnest_wall_uncertainty_m=_TOO_LARGE_M)
    assert ProjectPanel().wall_cell_text(record) == "38.47"
    assert FieldPanel().wall_text(_shown(record)) == "Thinnest wall (estimate): 38.47 mm"


@pytest.mark.gui
def test_a_normal_estimate_keeps_its_uncertainty(qapp: "QApplication") -> None:
    from mrfoundry.app.field_panel import FieldPanel
    from mrfoundry.app.project_panel import ProjectPanel

    record = _record()
    assert ProjectPanel().wall_cell_text(record) == "38.5 \N{PLUS-MINUS SIGN} 3.2"
    assert (
        FieldPanel().wall_text(_shown(record))
        == "Thinnest wall (estimate): 38.5 mm \N{PLUS-MINUS SIGN} 3.2 mm"
    )
