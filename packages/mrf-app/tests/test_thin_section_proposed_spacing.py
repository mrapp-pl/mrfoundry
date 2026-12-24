"""The thin-section warning of the desktop app names the denser voxel spacing (issue #1700).

The spacing comes as a number from the voxel grid generator, or from the grid record of a
stored analysis; the English message of the warning is not parsed.
"""

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import numpy as np
import pytest

from mrfoundry.analysis.edt_field import distance_field_m
from mrfoundry.app.analysis_resolution import parse_length_mm
from mrfoundry.app.field_analysis import ShownAnalysis
from mrfoundry.core.units import mm_to_m
from mrfoundry.geometry import SurfaceMesh, t0
from mrfoundry.mesh import VoxelGrid
from mrfoundry.mesh.fill_check import THIN_SECTION_QUANTITY
from mrfoundry.project import AnalysisInputRef, AnalysisRecord, AnalysisWarning
from mrfoundry.workflow import CastingModelAnalysis, analyze_casting_model

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

pytestmark = pytest.mark.gui

_PROBLEM = (
    "{share} % of the surface lies on sections with fewer voxels across them than required, so "
    "the distance field there and the thinnest-wall estimate are unreliable."
)
_GENERAL = "Give a finer voxel spacing or the thinnest wall thickness."
_CONFIRMED = "Give a voxel spacing of at most {spacing} mm or the thinnest wall thickness."
_UNCONFIRMED = (
    "Give a voxel spacing of at most {spacing} mm (it may need a further refinement) or the "
    "thinnest wall thickness."
)
_WARNING = AnalysisWarning(
    code="out_of_range", message="x", quantity=THIN_SECTION_QUANTITY, value=0.125
)
# The spacing of the issue: four significant digits would round it up, above the limit.
_SPACING_M = 0.000413473


def _shown(grid: dict[str, Any]) -> ShownAnalysis:
    record = AnalysisRecord(
        name="mrfoundry.analysis.distance_field",
        version="4",
        created_at=datetime(2026, 12, 1, 9, 0, tzinfo=UTC),
        input_model=AnalysisInputRef(
            path="input/bracket.stl", sha256="0" * 64, source_unit="mm", scale_to_m=1e-3
        ),
        grid=grid,
        spacing_m=(0.0015, 0.0015, 0.0015),
        max_distance_m=0.02,
        min_voxels_across_wall=4.0,
        warnings=[_WARNING],
    )
    mask = np.zeros((3, 3, 3), dtype=bool)
    mask[1, 1, 1] = True
    voxels = VoxelGrid(mask=mask, origin_m=(0.0, 0.0, 0.0), spacing_m=record.spacing_m)
    return ShownAnalysis.from_record(record, distance_field_m(voxels))


def _stored(spacing_m: object, confirmed: object) -> ShownAnalysis:
    generation = {"denser_spacing_m": spacing_m, "denser_spacing_confirmed": confirmed}
    return _shown({"generation": generation})


def _message(shown: ShownAnalysis | None) -> str:
    from mrfoundry.app.field_panel import FieldPanel

    panel = FieldPanel()
    panel.set_result(shown)
    return panel.warning_message(_WARNING)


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


@pytest.mark.parametrize(("confirmed", "source"), [(True, _CONFIRMED), (False, _UNCONFIRMED)])
def test_the_warning_of_a_stored_analysis_names_the_proposed_spacing(
    qapp: "QApplication", confirmed: bool, source: str
) -> None:
    expected = f"{_PROBLEM.format(share='12.5')} {source.format(spacing='0.413473')}"
    assert _message(_stored(_SPACING_M, confirmed)) == expected


@pytest.mark.parametrize(("confirmed", "source"), [(True, _CONFIRMED), (False, _UNCONFIRMED)])
def test_the_proposed_spacing_is_translated(
    qapp: "QApplication", polish: None, confirmed: bool, source: str
) -> None:
    from PySide6.QtCore import QCoreApplication

    from mrfoundry.app.field_panel import FieldPanel

    translated = QCoreApplication.translate("FieldPanel", source)
    assert translated != source
    panel = FieldPanel()
    panel.decimal_point = lambda: ","
    panel.set_result(_stored(_SPACING_M, confirmed))
    message = panel.warning_message(_WARNING)
    assert message.endswith(f" {translated.format(spacing='0,413473')}")
    assert "12,5 %" in message


@pytest.mark.parametrize(
    ("spacing_m", "shown"),
    [(0.002, "2"), (0.00666666, "6.66666"), (0.0123456, "12.3456"), (1.23456e-6, "0.00123456")],
)
def test_the_proposed_spacing_is_not_rounded_up(
    qapp: "QApplication", spacing_m: float, shown: str
) -> None:
    message = _message(_stored(spacing_m, True))
    assert _CONFIRMED.format(spacing=shown) in message
    # Entered in the dialog "Analysis resolution", it is the spacing the check proposed.
    assert mm_to_m(parse_length_mm(shown)) == pytest.approx(spacing_m, rel=1e-12)


@pytest.mark.parametrize(
    "grid",
    [
        {"shape": [3, 3, 3]},
        {"generation": None},
        {"generation": {"warnings": []}},  # stored before the proposal was recorded
        *(
            {"generation": {"denser_spacing_m": bad, "denser_spacing_confirmed": True}}
            for bad in (None, True, "0.001", 0.0, -0.001, 1e306, 10**400)
        ),
    ],
)
def test_without_a_usable_proposal_the_general_advice_stays(
    qapp: "QApplication", grid: dict[str, Any]
) -> None:
    assert _message(_shown(grid)) == f"{_PROBLEM.format(share='12.5')} {_GENERAL}"


def test_without_a_shown_analysis_the_general_advice_stays(qapp: "QApplication") -> None:
    assert _message(None) == f"{_PROBLEM.format(share='12.5')} {_GENERAL}"


def _short_web() -> SurfaceMesh:
    """An 8 mm web, 12 mm tall, between two 80 x 80 x 30 mm flanges."""
    mesh = t0.boxes_union_mesh(
        [
            ((0.0, 0.0, 0.0), (0.08, 0.08, 0.03)),
            ((0.036, 0.0, 0.03), (0.044, 0.08, 0.042)),
            ((0.0, 0.0, 0.042), (0.08, 0.08, 0.072)),
        ]
    )
    return SurfaceMesh.from_arrays(mesh.vertices, mesh.faces, merge_vertices=False)


def test_an_analysis_without_a_project_names_the_spacing_of_the_generator(
    qapp: "QApplication",
) -> None:
    result: CastingModelAnalysis = analyze_casting_model(_short_web(), 0.004)
    generated = result.analysis.generated
    assert generated is not None
    assert generated.denser_spacing_m == pytest.approx(0.002)
    shown = ShownAnalysis.from_model_analysis(result)
    assert shown.denser_spacing_m == generated.denser_spacing_m
    assert shown.denser_spacing_confirmed is True
    assert _message(shown).endswith(_CONFIRMED.format(spacing="2"))
