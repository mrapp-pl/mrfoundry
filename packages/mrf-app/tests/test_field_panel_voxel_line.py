"""The voxel count of the info line never looks like the minimum when it is below it."""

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

_LINE = "Voxels across the thinnest wall"
_TEMPLATE = "Voxels across the thinnest wall: {count} (at least {minimum})"


def _shown(voxels: float) -> ShownAnalysis:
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
        min_voxels_across_wall=4.0,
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


def _voxel_line(voxels: float, template: str = _TEMPLATE, decimal_point: str = ".") -> str:
    from mrfoundry.app.field_panel import FieldPanel

    panel = FieldPanel()
    panel.decimal_point = lambda: decimal_point
    panel.set_result(_shown(voxels))
    lines = [
        x for x in panel.info_text().splitlines() if x.startswith(template.split("{count}")[0])
    ]
    assert len(lines) == 1, lines
    return lines[0]


@pytest.mark.gui
@pytest.mark.parametrize(
    ("voxels", "shown"),
    [(3.996, "3.996"), (3.5, "3.50"), (4.0, "4.0"), (6.25, "6.2"), (13.2, "13.2")],
)
def test_the_voxel_count_below_the_minimum_does_not_look_like_it(
    qapp: "QApplication", voxels: float, shown: str
) -> None:
    assert _voxel_line(voxels) == _TEMPLATE.format(count=shown, minimum="4")


@pytest.mark.gui
def test_the_polish_voxel_count_below_the_minimum_has_a_comma(
    qapp: "QApplication", polish: None
) -> None:
    from PySide6.QtCore import QCoreApplication

    template = QCoreApplication.translate("FieldPanel", _TEMPLATE)
    assert template != _TEMPLATE, "no Polish translation"
    assert _voxel_line(3.996, template, ",") == template.format(count="3,996", minimum="4")
