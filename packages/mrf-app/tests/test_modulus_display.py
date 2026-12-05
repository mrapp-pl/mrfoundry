"""How the solidification modulus is shown: computed, undefined, or stored before it existed.

The ``mrf`` command and the desktop app format the figures with the same functions
(:mod:`mrfoundry.app.modulus_text`), so they show the same digits.
"""

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import numpy as np
import pytest

from mrfoundry.analysis.edt_field import distance_field_m
from mrfoundry.analysis.modulus import (
    MODULUS_METHOD,
    MODULUS_METHOD_VERSION,
    MODULUS_UNATTRIBUTED_SURFACE_QUANTITY,
    MODULUS_VOLUME_DEVIATION_QUANTITY,
)
from mrfoundry.app.field_analysis import ShownAnalysis
from mrfoundry.app.modulus_text import COMPARISON_SHAPES, comparison_mm, modulus_texts
from mrfoundry.mesh import VoxelGrid
from mrfoundry.project import AnalysisInputRef, AnalysisRecord, AnalysisWarning, ModulusRecord

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

# A 100 mm cube: V = 1000 cm3, A = 600 cm2, M = a/6 = 16.67 mm.
CUBE_MODULUS = ModulusRecord(
    method=MODULUS_METHOD,
    version=MODULUS_METHOD_VERSION,
    modulus_m=0.1 / 6,
    volume_m3=1e-3,
    cooling_area_m2=0.06,
    reference_volume_m3=1e-3,
)


def test_modulus_texts_use_mm_cm3_and_cm2() -> None:
    texts = modulus_texts(CUBE_MODULUS)
    assert (texts.modulus_mm, texts.volume_cm3, texts.area_cm2) == ("16.67", "1000", "600")
    undefined = modulus_texts(CUBE_MODULUS.model_copy(update={"modulus_m": None}))
    assert undefined.modulus_mm is None


def test_the_comparison_divides_r_by_the_shape_factor() -> None:
    assert COMPARISON_SHAPES == ("plate", "cylinder", "sphere")
    assert comparison_mm(0.05) == [
        ("plate", 1, "50"),
        ("cylinder", 2, "25"),
        ("sphere", 3, "16.67"),
    ]


def _record(**overrides: Any) -> AnalysisRecord:
    values: dict[str, Any] = {
        "name": "mrfoundry.analysis.distance_field",
        "version": "4",
        "created_at": datetime(2026, 12, 5, 9, 0, tzinfo=UTC),
        "input_model": AnalysisInputRef(
            path="input/cube.stl", sha256="0" * 64, source_unit="mm", scale_to_m=1e-3
        ),
        "grid": {"shape": [3, 3, 3]},
        "spacing_m": (0.01, 0.01, 0.01),
        "max_distance_m": 0.05,
        "thinnest_wall_m": 0.1,
        "thinnest_wall_source": "given",
        "voxels_across_thinnest_wall": 10.0,
        "min_voxels_across_wall": 4.0,
        "modulus": CUBE_MODULUS,
    }
    values.update(overrides)
    return AnalysisRecord(**values)


def _shown(record: AnalysisRecord) -> ShownAnalysis:
    mask = np.zeros((3, 3, 3), dtype=bool)
    mask[1, 1, 1] = True
    grid = VoxelGrid(mask=mask, origin_m=(0.0, 0.0, 0.0), spacing_m=record.spacing_m)
    return ShownAnalysis.from_record(record, distance_field_m(grid))


@pytest.fixture
def qapp() -> "QApplication":
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    assert isinstance(app, QApplication)
    return app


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


@pytest.mark.gui
def test_the_field_panel_shows_the_modulus_and_the_comparison(qapp: "QApplication") -> None:
    from mrfoundry.app.field_panel import FieldPanel

    panel = FieldPanel()
    panel.set_result(_shown(_record()))
    info = panel.info_text()
    assert "Solidification modulus: 16.67 mm (V = 1000 cm³, A = 600 cm²)\n" in info
    assert "plate 50 mm, cylinder 25 mm, sphere 16.67 mm" in info
    assert info.index("Solidification modulus") < info.index("For comparison only")

    panel.set_result(_shown(_record(modulus=None)))
    assert "Solidification modulus: not computed (stored before it was added)" in (
        panel.info_text()
    )
    undefined = CUBE_MODULUS.model_copy(update={"modulus_m": None})
    panel.set_result(_shown(_record(modulus=undefined)))
    assert "Solidification modulus: undefined (V = 1000 cm³, A = 600 cm²)" in panel.info_text()


@pytest.mark.gui
def test_the_modulus_warnings_are_translated(qapp: "QApplication", polish: None) -> None:
    from mrfoundry.app.field_panel import FieldPanel

    panel = FieldPanel()
    warnings = [
        AnalysisWarning(
            code="out_of_range", message="x", quantity=MODULUS_VOLUME_DEVIATION_QUANTITY, value=0.35
        ),
        AnalysisWarning(
            code="out_of_range",
            message="x",
            quantity=MODULUS_UNATTRIBUTED_SURFACE_QUANTITY,
            value=0.2,
        ),
    ]
    panel.set_result(_shown(_record(warnings=warnings)))
    text = panel.warnings_text()
    assert "Moduł krzepnięcia jest niepewny" in text
    assert "+35.0 %" in text
    assert "Moduł krzepnięcia może być za duży: 20.0 %" in text
    assert "Moduł krzepnięcia: 16.67 mm" in panel.info_text()


@pytest.mark.gui
def test_the_project_table_shows_the_modulus(qapp: "QApplication") -> None:
    from mrfoundry.app.project_panel import ProjectPanel
    from mrfoundry.project import CastingModelRef, Project

    when = datetime(2026, 12, 5, 9, 0, tzinfo=UTC)
    project = Project(
        name="Cube",
        casting_model=CastingModelRef(path="input/cube.stl", original_units="mm", scale_to_m=1e-3),
        created_at=when,
        modified_at=when,
        analyses=[_record(), _record(modulus=None)],
    )
    panel = ProjectPanel()
    panel.set_project(project, None)
    assert panel.row_texts(0)[3] == "16.67"
    # Stored before the modulus was computed: an en dash, explained in the tool tip.
    assert panel.row_texts(1)[3] == "\u2013"
    first = panel.analyses_list.topLevelItem(0)
    second = panel.analyses_list.topLevelItem(1)
    assert first is not None
    assert second is not None
    assert first.toolTip(3).endswith("V = 1000 cm³, A = 600 cm²")
    assert second.toolTip(3).startswith("Not computed")
