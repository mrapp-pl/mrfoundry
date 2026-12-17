"""The slice slider gives screen readers the layer number the panel shows (issue #1178).

The line under the slider counts layers from 1 ("Layer 2 of 3"). A screen reader reads the
slider's value, so the slider counts from 1 as well, while :attr:`FieldPanel.index` and the
``slice_changed`` signal stay 0-based for the window and the slice drawing.
"""

import re
from collections.abc import Iterator
from datetime import UTC, datetime
from itertools import pairwise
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


# -- the position of the layer (issue #1511) -------------------------------------------------

_OFFSET_SHAPE = (82, 42, 22)

_OFFSET_SPACING_M = (0.0004999995231628418, 0.001, 0.0002)
"""Spacings below 1 mm: 0.5 mm with float32 residue (as a real analysis gives), exactly
1 mm (centers fall on half millimeters, a rounding tie) and 0.2 mm."""

_OFFSET_ORIGIN_M = (0.9995, -2.0, 12.0)
"""A model placed away from the origin, where four significant digits are whole millimeters:
X from 999.7 mm (the case of the issue), Y below -1000 mm, Z beyond 10000 mm."""

_POSITION = re.compile(r", ([XYZ]) = (\S+) mm$")


def _offset_shown() -> ShownAnalysis:
    record = AnalysisRecord(
        name="mrfoundry.analysis.distance_field",
        version="3",
        created_at=datetime(2026, 12, 17, 9, 0, tzinfo=UTC),
        input_model=AnalysisInputRef(
            path="input/box.stl", sha256="0" * 64, source_unit="mm", scale_to_m=1e-3
        ),
        grid={"shape": list(_OFFSET_SHAPE)},
        spacing_m=_OFFSET_SPACING_M,
        max_distance_m=0.01,
        thinnest_wall_m=0.01,
        thinnest_wall_source="estimated",
        voxels_across_thinnest_wall=20.0,
        min_voxels_across_wall=4.0,
    )
    mask = np.zeros(_OFFSET_SHAPE, dtype=bool)
    mask[1:-1, 1:-1, 1:-1] = True
    grid = VoxelGrid(mask=mask, origin_m=_OFFSET_ORIGIN_M, spacing_m=_OFFSET_SPACING_M)
    return ShownAnalysis.from_record(record, distance_field_m(grid))


def _shown_position(panel: "FieldPanel") -> str:
    match = _POSITION.search(panel.position_text())
    assert match is not None, panel.position_text()
    assert match.group(1) == "XYZ"[panel.axis]
    return match.group(2)


@pytest.mark.gui
@pytest.mark.parametrize("point", [".", ","])
def test_neighboring_layers_of_an_offset_model_never_read_the_same(
    qapp: "QApplication", point: str
) -> None:
    from mrfoundry.app.field_panel import FieldPanel

    panel = FieldPanel()
    panel.decimal_point = lambda: point
    panel.set_result(_offset_shown())
    wrong_point = "," if point == "." else "."
    for axis in (0, 1, 2):
        panel.axis_combo.setCurrentIndex(axis)
        texts = []
        for value in range(panel.slider.minimum(), panel.slider.maximum() + 1):
            panel.slider.setValue(value)
            texts.append(_shown_position(panel))
        assert len(texts) == _OFFSET_SHAPE[axis]
        for text in texts:
            assert "e" not in text.lower(), text
            assert wrong_point not in text, text
        same = [(a, b) for a, b in pairwise(texts) if a == b]
        assert not same, f"axis {axis}: neighboring layers read the same: {same}"
        # Every shown position is within half a spacing of the true center.
        centers_mm = [float(t.replace(",", ".")) for t in texts]
        start_mm = _OFFSET_ORIGIN_M[axis] * 1000
        spacing_mm = _OFFSET_SPACING_M[axis] * 1000
        for index, shown_mm in enumerate(centers_mm):
            assert abs(shown_mm - (start_mm + (index + 0.5) * spacing_mm)) < spacing_mm / 2


@pytest.mark.gui
def test_the_layer_position_of_the_issue_case(qapp: "QApplication") -> None:
    from mrfoundry.app.field_panel import FieldPanel

    panel = FieldPanel()
    panel.set_result(_offset_shown())
    panel.axis_combo.setCurrentIndex(0)
    shown = []
    for value in range(1, 6):
        panel.slider.setValue(value)
        shown.append(panel.position_text())
    assert shown == [
        "Layer 1 of 82, X = 999.7 mm",
        "Layer 2 of 82, X = 1000.2 mm",
        "Layer 3 of 82, X = 1000.7 mm",
        "Layer 4 of 82, X = 1001.2 mm",
        "Layer 5 of 82, X = 1001.7 mm",
    ]


@pytest.mark.gui
def test_positions_near_the_origin_keep_the_text_of_format_mm(panel: "FieldPanel") -> None:
    from mrfoundry.app.field_analysis import slice_position_m
    from mrfoundry.app.field_panel import format_mm

    field = panel.result.field if panel.result is not None else None
    assert field is not None
    for axis in (0, 1, 2):
        panel.axis_combo.setCurrentIndex(axis)
        for value in range(panel.slider.minimum(), panel.slider.maximum() + 1):
            panel.slider.setValue(value)
            expected = format_mm(slice_position_m(field, axis, panel.index))
            assert _shown_position(panel) == expected


@pytest.mark.parametrize(
    ("position_m", "spacing_m", "text"),
    [
        (0.00145, 0.0029, "1.45"),  # near the origin: the text of format_mm
        (-0.0123456, 0.0005, "-12.35"),
        (-6.939e-18, 0.0005, "0"),  # a float residue stays 0
        (1.00026, 0.0005, "1000.3"),  # four significant digits would give 1000
        (1.0005, 0.001, "1000.5"),  # a half-millimeter center with a 1 mm spacing
        (1.0015, 0.003, "1002"),  # a coarse spacing keeps whole millimeters
        (12.00034, 0.0002, "12000.3"),
        (1.00026, 0.0, "1000"),  # no usable spacing: the text of format_mm
    ],
)
@pytest.mark.parametrize("point", [".", ","])
def test_format_position_mm(position_m: float, spacing_m: float, text: str, point: str) -> None:
    from mrfoundry.app.field_panel import format_position_mm

    expected = text.replace(".", point)
    assert format_position_mm(position_m, spacing_m, decimal_point=point) == expected
