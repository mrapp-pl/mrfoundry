"""The voxel count of the info line never looks like the minimum when it is flagged as below it.

A count that passed the voxel-count check is rounded as usual: a given wall gets exactly the
minimum across it, the layout rounding may leave a hair less (3.9999999), and the analysis has
no warning, so the line reads "4.0", not "3.9999999" (issue #962).

A count far below the minimum never reads as zero either, in the info line and in the warnings
(issue #1996).
"""

import dataclasses
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import numpy as np
import pytest

from mrfoundry.analysis.edt_field import distance_field_m
from mrfoundry.analysis.hot_spots import HOT_SPOT_VOXELS_ACROSS_QUANTITY
from mrfoundry.app.field_analysis import ShownAnalysis
from mrfoundry.app.wall_text import voxel_count_below
from mrfoundry.mesh import VoxelGrid
from mrfoundry.mesh.resolution import (
    VOXELS_ACROSS_SMALLEST_EXTENT_QUANTITY,
    VOXELS_ACROSS_WALL_QUANTITY,
)
from mrfoundry.project import AnalysisInputRef, AnalysisRecord, AnalysisWarning

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

_LINE = "Voxels across the thinnest wall"
_TEMPLATE = "Voxels across the thinnest wall: {count} (at least {minimum})"


_MINIMUM = 4.0


def _too_few(voxels: float) -> AnalysisWarning:
    """The warning of an analysis whose count failed the voxel-count check."""
    return AnalysisWarning(
        code="out_of_range",
        message=f"only {voxels:.2f} voxels across the thinnest wall",
        quantity=VOXELS_ACROSS_WALL_QUANTITY,
        value=voxels,
        valid_min=_MINIMUM,
        unit="1",
    )


def _shown(voxels: float, *, flagged: bool) -> ShownAnalysis:
    record = AnalysisRecord(
        name="mrfoundry.analysis.distance_field",
        version="3",
        created_at=datetime(2026, 11, 2, 9, 0, tzinfo=UTC),
        input_model=AnalysisInputRef(
            path="input/housing.stl", sha256="0" * 64, source_unit="mm", scale_to_m=1e-3
        ),
        grid={"shape": [3, 3, 3]},
        spacing_m=(0.0029, 0.0029, 0.0029),
        max_distance_m=0.02,
        thinnest_wall_m=0.0383326,
        thinnest_wall_source="estimated",
        voxels_across_thinnest_wall=voxels,
        min_voxels_across_wall=_MINIMUM,
        warnings=[_too_few(voxels)] if flagged else [],
    )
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


def _voxel_line(
    voxels: float, *, flagged: bool, template: str = _TEMPLATE, decimal_point: str = "."
) -> str:
    from mrfoundry.app.field_panel import FieldPanel

    panel = FieldPanel()
    panel.decimal_point = lambda: decimal_point
    panel.set_result(_shown(voxels, flagged=flagged))
    lines = [
        x for x in panel.info_text().splitlines() if x.startswith(template.split("{count}")[0])
    ]
    assert len(lines) == 1, lines
    return lines[0]


@pytest.mark.gui
@pytest.mark.parametrize(
    ("voxels", "shown"),
    [(3.996, "3.996"), (3.5, "3.50"), (3.9999999996, "3.9999999996"), (0.0002, "0.0002")],
)
def test_a_flagged_voxel_count_does_not_look_like_the_minimum(
    qapp: "QApplication", voxels: float, shown: str
) -> None:
    assert _voxel_line(voxels, flagged=True) == _TEMPLATE.format(count=shown, minimum="4")


@pytest.mark.gui
@pytest.mark.parametrize(
    ("voxels", "shown"),
    [
        # The given walls of issue #962: the check passed them, so they read as the minimum.
        (3.9999999, "4.0"),
        (3.9999999996, "4.0"),
        (3.9999999999999996, "4.0"),
        (4.0, "4.0"),
        (6.25, "6.2"),
        (13.2, "13.2"),
    ],
)
def test_a_voxel_count_that_passed_the_check_is_rounded_as_usual(
    qapp: "QApplication", voxels: float, shown: str
) -> None:
    assert _voxel_line(voxels, flagged=False) == _TEMPLATE.format(count=shown, minimum="4")


@pytest.mark.gui
def test_the_polish_voxel_count_below_the_minimum_has_a_comma(
    qapp: "QApplication", polish: None
) -> None:
    from PySide6.QtCore import QCoreApplication

    template = QCoreApplication.translate("FieldPanel", _TEMPLATE)
    assert template != _TEMPLATE, "no Polish translation"
    for voxels, shown in ((3.996, "3,996"), (0.0002, "0,0002")):
        line = _voxel_line(voxels, flagged=True, template=template, decimal_point=",")
        assert line == template.format(count=shown, minimum="4")


def _warning_message(quantity: str, decimal_point: str) -> str:
    """The panel's message for a count of 0.0002 voxels, far below the minimum."""
    from mrfoundry.app.field_panel import FieldPanel

    panel = FieldPanel()
    panel.decimal_point = lambda: decimal_point
    return panel.warning_message(_too_few(0.0002).model_copy(update={"quantity": quantity}))


_COUNT_WARNINGS = [
    VOXELS_ACROSS_WALL_QUANTITY,
    VOXELS_ACROSS_SMALLEST_EXTENT_QUANTITY,
    HOT_SPOT_VOXELS_ACROSS_QUANTITY,
]


@pytest.mark.gui
@pytest.mark.parametrize("quantity", _COUNT_WARNINGS)
def test_a_warning_never_shows_a_small_voxel_count_as_zero(
    qapp: "QApplication", quantity: str
) -> None:
    assert "only 0.0002 voxels" in _warning_message(quantity, ".").lower()


@pytest.mark.gui
@pytest.mark.parametrize("quantity", _COUNT_WARNINGS)
def test_a_polish_warning_never_shows_a_small_voxel_count_as_zero(
    qapp: "QApplication", polish: None, quantity: str
) -> None:
    message = _warning_message(quantity, ",")
    assert "voxels" not in message, "no Polish translation"
    assert " 0,0002 " in message


@pytest.mark.parametrize(
    ("value", "shown"),
    [
        (3.996, "3.996"),
        (3.9999999996, "3.9999999996"),
        (3.9999999999999996, "3.9999999999999996"),
        (3.5, "3.50"),
    ],
)
def test_voxel_count_below_never_reads_as_the_minimum(value: float, shown: str) -> None:
    text = voxel_count_below(value, _MINIMUM)
    assert text == shown
    assert float(text) < _MINIMUM


@pytest.mark.parametrize(
    ("value", "shown"),
    [
        (0.0002, "0.0002"),
        (0.00346, "0.00346"),
        (0.0049999, "0.005"),
        (0.0000234, "0.0000234"),
        (0.009999, "0.01"),
        # From 0.01 up two decimals, as before; no voxels at all is a true zero.
        (0.01, "0.01"),
        (0.0149, "0.01"),
        (0.09, "0.09"),
        (0.0, "0.00"),
    ],
)
@pytest.mark.parametrize("minimum", [_MINIMUM, None])
def test_a_voxel_count_above_zero_never_reads_as_zero(
    value: float, shown: str, minimum: float | None
) -> None:
    text = voxel_count_below(value, minimum)
    assert text == shown
    assert (float(text) > 0.0) == (value > 0.0)


@pytest.mark.parametrize(
    ("value", "minimum", "shown"),
    # Two or three decimals of the second count are below its minimum too, but read as zero.
    [(0.009999, 0.01, "0.009999"), (0.00039999, 0.0004, "0.00039999")],
)
def test_a_small_voxel_count_never_reads_as_a_small_minimum(
    value: float, minimum: float, shown: str
) -> None:
    assert voxel_count_below(value, minimum) == shown


@pytest.mark.gui
def test_the_info_names_a_second_grid_and_the_first_one(qapp: "QApplication") -> None:
    from mrfoundry.app.field_panel import FieldPanel

    panel = FieldPanel()
    panel.set_result(_shown(8.0, flagged=False))
    assert "Second, finer grid" not in panel.info_text()
    panel.set_result(dataclasses.replace(_shown(8.0, flagged=False), first_spacing_m=0.0058))
    line = "Second, finer grid: hot spots were unclear on the first one, with voxels of "
    assert line in panel.info_text()
