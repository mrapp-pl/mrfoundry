"""Small gaps: side panel size hint of a plain body, derived values of ShownAnalysis."""

from datetime import UTC, datetime
from typing import TYPE_CHECKING

import numpy as np
import pytest
from PySide6.QtWidgets import QDockWidget, QLabel

from mrfoundry.analysis.edt_field import distance_field_m
from mrfoundry.app.field_analysis import ShownAnalysis
from mrfoundry.app.side_panel import set_scrollable_body
from mrfoundry.mesh import VoxelGrid
from mrfoundry.project import AnalysisInputRef, AnalysisRecord

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication


@pytest.mark.gui
def test_size_hint_of_a_body_without_height_for_width_uses_its_size_hint(
    qapp: "QApplication",
) -> None:
    dock = QDockWidget()
    body = QLabel("one line")  # no word wrap: no height-for-width
    assert not body.hasHeightForWidth()
    area = set_scrollable_body(dock, body)
    assert area.sizeHint().height() == body.sizeHint().height() + 2 * area.frameWidth()


def test_max_spacing_elapsed_time_and_date_of_a_stored_analysis() -> None:
    spacing = (0.0125, 0.0135, 0.0125)
    mask = np.zeros((3, 3, 3), dtype=bool)
    mask[1, 1, 1] = True
    grid = VoxelGrid(mask=mask, origin_m=(0.0, 0.0, 0.0), spacing_m=spacing)
    record = AnalysisRecord(
        name="mrfoundry.analysis.distance_field",
        version="3",
        created_at=datetime(2026, 11, 2, 9, 0, tzinfo=UTC),
        input_model=AnalysisInputRef(
            path="input/a.stl", sha256="0" * 64, source_unit="mm", scale_to_m=1e-3
        ),
        grid={"shape": [3, 3, 3]},
        spacing_m=spacing,
        max_distance_m=0.0125,
        thinnest_wall_m=None,
        thinnest_wall_source=None,
        voxels_across_thinnest_wall=None,
        min_voxels_across_wall=4.0,
        timings_s={"a": 1.0, "b": 0.5},
    )
    shown = ShownAnalysis.from_record(record, distance_field_m(grid))
    assert shown.max_spacing_m == 0.0135
    assert shown.elapsed_s == 1.5
    assert shown.created_at == record.created_at
    assert shown.shape == (3, 3, 3)
    assert shown.inside_count == 1
