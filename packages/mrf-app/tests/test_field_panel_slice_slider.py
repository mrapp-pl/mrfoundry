"""The slice slider gives screen readers the layer number the panel shows (issue #1178).

The line under the slider counts layers from 1 ("Layer 2 of 3"). A screen reader reads the
slider's value, so the slider counts from 1 as well, while :attr:`FieldPanel.index` and the
``slice_changed`` signal stay 0-based for the window and the slice drawing.
"""

import re
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import numpy as np
import pytest

from mrfoundry.analysis.edt_field import distance_field_m
from mrfoundry.app.field_analysis import ShownAnalysis
from mrfoundry.mesh import VoxelGrid
from mrfoundry.project import AnalysisInputRef, AnalysisRecord

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.field_panel import FieldPanel

_SHAPE = (3, 4, 5)
"""A grid with a different layer count on every axis."""

_SPACING_M = (0.0029, 0.0029, 0.0029)

_LAYER = re.compile(r"^Layer (\d+) of (\d+), ")


def _shown() -> ShownAnalysis:
    record = AnalysisRecord(
        name="mrfoundry.analysis.distance_field",
        version="3",
        created_at=datetime(2026, 12, 16, 9, 0, tzinfo=UTC),
        input_model=AnalysisInputRef(
            path="input/housing.stl", sha256="0" * 64, source_unit="mm", scale_to_m=1e-3
        ),
        grid={"shape": list(_SHAPE)},
        spacing_m=_SPACING_M,
        max_distance_m=0.02,
        thinnest_wall_m=0.0383326,
        thinnest_wall_source="estimated",
        voxels_across_thinnest_wall=13.2,
        min_voxels_across_wall=4.0,
    )
    mask = np.zeros(_SHAPE, dtype=bool)
    mask[1, 1, 1] = True
    grid = VoxelGrid(mask=mask, origin_m=(0.0, 0.0, 0.0), spacing_m=_SPACING_M)
    return ShownAnalysis.from_record(record, distance_field_m(grid))


def _shown_layer(panel: "FieldPanel") -> tuple[int, int]:
    """The layer number and the layer count of the line under the slider."""
    match = _LAYER.match(panel.position_text())
    assert match is not None, panel.position_text()
    return int(match.group(1)), int(match.group(2))


def _announced(panel: "FieldPanel") -> tuple[str, float, float]:
    """The value, minimum and maximum a screen reader gets for the slice slider."""
    from PySide6.QtGui import QAccessible

    interface = QAccessible.queryAccessibleInterface(panel.slider)
    assert interface is not None
    value_interface = interface.valueInterface()
    assert value_interface is not None
    return (
        interface.text(QAccessible.Text.Value),
        value_interface.minimumValue(),
        value_interface.maximumValue(),
    )


@pytest.fixture
def panel(qapp: "QApplication") -> Iterator["FieldPanel"]:
    """A panel with a result, with accessibility on as for a screen reader (restored after)."""
    from PySide6.QtGui import QAccessible

    from mrfoundry.app.field_panel import FieldPanel

    was_active = QAccessible.isActive()
    QAccessible.setActive(True)
    panel = FieldPanel()
    panel.set_result(_shown())
    yield panel
    QAccessible.setActive(was_active)


def _assert_announces_the_shown_layer(panel: "FieldPanel") -> None:
    number, count = _shown_layer(panel)
    value, minimum, maximum = _announced(panel)
    assert value == str(number)
    assert (minimum, maximum) == (1, count)
    assert count == _SHAPE[panel.axis]


@pytest.mark.gui
def test_the_screen_reader_gets_the_shown_layer_on_every_axis(panel: "FieldPanel") -> None:
    _assert_announces_the_shown_layer(panel)
    for axis in (0, 1, 2, 1, 0):
        panel.axis_combo.setCurrentIndex(axis)
        _assert_announces_the_shown_layer(panel)
        for value in range(panel.slider.minimum(), panel.slider.maximum() + 1):
            panel.slider.setValue(value)
            _assert_announces_the_shown_layer(panel)


@pytest.mark.gui
def test_the_last_layer_is_announced_as_the_layer_count(panel: "FieldPanel") -> None:
    for axis in (0, 1, 2):
        panel.axis_combo.setCurrentIndex(axis)
        panel.slider.setValue(panel.slider.maximum())
        assert _announced(panel)[0] == str(_SHAPE[axis])
        assert _shown_layer(panel) == (_SHAPE[axis], _SHAPE[axis])


@pytest.mark.gui
def test_the_index_and_the_signal_stay_zero_based(panel: "FieldPanel") -> None:
    emitted: list[tuple[int, int]] = []
    panel.slice_changed.connect(lambda axis, index: emitted.append((axis, index)))

    panel.axis_combo.setCurrentIndex(2)
    assert panel.index == _SHAPE[2] // 2
    assert emitted[-1] == (2, _SHAPE[2] // 2)

    panel.slider.setValue(panel.slider.minimum())
    assert panel.index == 0
    assert emitted[-1] == (2, 0)

    panel.slider.setValue(panel.slider.maximum())
    assert panel.index == _SHAPE[2] - 1
    assert emitted[-1] == (2, _SHAPE[2] - 1)
