"""The advice of the Distance field panel about thin walls and sections (issues #3061 and #2953).

A section that the grid resolves needs nothing: its thickness, given as the thinnest wall, makes
the grid coarser. Too few voxels across the thinnest wall need a finer voxel spacing.
"""

import dataclasses
from collections.abc import Iterator
from typing import TYPE_CHECKING

import numpy as np
import pytest
import trimesh

from mrfoundry.app.field_analysis import ShownAnalysis
from mrfoundry.geometry import SurfaceMesh, t0
from mrfoundry.mesh.generate import CELL_LIMIT_QUANTITY
from mrfoundry.mesh.resolution import (
    HIDDEN_SECTION_QUANTITY,
    VOXELS_ACROSS_WALL_QUANTITY,
    WallEstimate,
    thinner_section_warning,
)
from mrfoundry.project import AnalysisWarning
from mrfoundry.workflow import analyze_casting_model

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

pytestmark = pytest.mark.gui

_SECTION = {
    "en": "A section of about {t} mm next to a thicker one is not counted as a wall, so the "
    "thinnest-wall estimate may be too large. ",
    "pl": "Przekrój o grubości około {t} mm przy grubszym nie jest liczony jako ścianka, więc "
    "szacunek najcieńszej ścianki może być za duży. ",
}
_NOTHING_TO_DO = {
    "en": "The voxels are small enough for that section, so the grid needs no change for it.",
    "pl": "Woksele są wystarczająco małe dla tego przekroju, więc z jego powodu siatka nie wymaga "
    "zmian.",
}
_GIVE_THE_WALL = {
    "en": "If that section matters, give the thinnest wall thickness explicitly.",
    "pl": "Jeśli ten przekrój jest istotny, podaj jawnie grubość najcieńszej ścianki.",
}
_SHARE = {
    "en": " 13.9 % of the surface lies on sections thinner than 74.67 mm; at most 1 % is "
    "tolerated.",
    "pl": " 13.9 % powierzchni leży na przekrojach cieńszych niż 74.67 mm; dopuszcza się najwyżej "
    "1 %.",
}
"""The end of the text for the block with the sunk riser."""
_FEW_VOXELS = {
    "en": "Only {n} voxels across the thinnest wall (at least 4 are needed); the distance field "
    "may be inaccurate. ",
    "pl": "Tylko {n} woksela na grubości najcieńszej ścianki (potrzeba co najmniej 4); pole "
    "odległości może być niedokładne. ",
}
_FINER = {"en": "Give a finer voxel spacing.", "pl": "Podaj mniejszy rozmiar woksela."}
_NO_FINER = {
    "en": "The cell limit does not allow a finer voxel spacing.",
    "pl": "Limit liczby komórek nie pozwala na mniejszy rozmiar woksela.",
}


@pytest.fixture(params=["en", "pl"])
def language(request: pytest.FixtureRequest, qapp: "QApplication") -> Iterator[str]:
    """The language of the panel, with its translation installed."""
    from PySide6.QtCore import QTranslator

    from mrfoundry.app.languages import translation_binary

    name = str(request.param)
    if name == "en":
        yield name
        return
    translator = QTranslator()
    assert translator.load(str(translation_binary(name)))
    qapp.installTranslator(translator)
    yield name
    qapp.removeTranslator(translator)


def _message(warning: AnalysisWarning, shown: ShownAnalysis | None = None) -> str:
    from mrfoundry.app.field_panel import FieldPanel

    panel = FieldPanel()
    panel.set_result(shown)
    return panel.warning_message(warning)


def _analysis(
    mesh: SurfaceMesh, spacing_m: float | None = None, wall_m: float | None = None
) -> ShownAnalysis:
    return ShownAnalysis.from_model_analysis(
        analyze_casting_model(mesh, spacing_m, thinnest_wall_m=wall_m)
    )


def _block_with_a_sunk_riser() -> SurfaceMesh:
    """120 x 100 x 40 mm with a round riser of 90 mm, a body of its own, 10 mm deep in the block."""
    block = trimesh.creation.box(bounds=[(0.0, 0.0, 0.0), (0.12, 0.1, 0.04)])
    riser = trimesh.creation.cylinder(radius=0.045, height=0.25, sections=64)
    riser.apply_translation((0.06, 0.05, 0.155))
    vertices = np.vstack([block.vertices, riser.vertices])
    faces = np.vstack([block.faces, riser.faces + len(block.vertices)])
    return SurfaceMesh.from_arrays(vertices, faces, merge_vertices=False)


def _plate_with_a_block() -> SurfaceMesh:
    """The casting of #2953: a plate 12 mm thick with a block on it, and a cube beside it."""
    mesh = t0.boxes_union_mesh(
        [
            ((0.0, 0.0, 0.0), (0.12, 0.08, 0.012)),
            ((0.04, 0.02, 0.012), (0.08, 0.06, 0.045)),
            ((0.14, 0.0, 0.0), (0.19, 0.05, 0.05)),
        ]
    )
    return SurfaceMesh.from_arrays(mesh.vertices, mesh.faces, merge_vertices=False)


def _voxels(shown: ShownAnalysis) -> int:
    return int(shown.field.grid.mask.size)


def test_a_section_that_the_grid_resolves_needs_nothing(language: str) -> None:
    mesh = _block_with_a_sunk_riser()
    shown = _analysis(mesh)
    (warning,) = shown.warnings
    assert warning.quantity == HIDDEN_SECTION_QUANTITY
    assert warning.value == pytest.approx(0.04, rel=1e-3)
    section = _SECTION[language].format(t="40")
    assert _message(warning, shown) == section + _NOTHING_TO_DO[language] + _SHARE[language]
    # What the panel advised before, the thickness as the thinnest wall, gives no finer grid.
    assert _voxels(_analysis(mesh, wall_m=0.04)) <= _voxels(shown)


@pytest.mark.parametrize(("section_m", "resolved"), [(0.04, True), (0.005, False)])
def test_a_message_of_an_earlier_version_is_judged_by_the_shown_grid(
    language: str, section_m: float, resolved: bool
) -> None:
    # Before #3050 the message asked for the thickness on every grid. 5 mm have 3 voxels here.
    shown = _analysis(_block_with_a_sunk_riser())
    (warning,) = shown.warnings
    finding, _, _ = warning.message.rpartition("; ")
    old = warning.model_copy(
        update={
            "value": section_m,
            "message": f"{finding}; if that section is relevant, give the thinnest wall "
            "thickness or the voxel spacing explicitly",
        }
    )
    end = _NOTHING_TO_DO if resolved else _GIVE_THE_WALL
    assert _message(old, shown).endswith(end[language] + _SHARE[language])


@pytest.mark.parametrize(("spacing_m", "resolved"), [(0.0025, True), (0.0026, False)])
def test_the_advice_stays_where_the_grid_does_not_resolve_the_section(
    language: str, spacing_m: float, resolved: bool
) -> None:
    # 10 mm have exactly 4 voxels of 2.5 mm across them, and fewer of 2.6 mm.
    share = " (12.1% of the surface lies on sections thinner than 36 mm, at most 1% is tolerated)"
    estimate = WallEstimate(max_distance_m=0.02, spacing_m=spacing_m, thickness_m=0.04)
    from mrfoundry.app.feeding_zone_panel import analysis_warning

    warning = analysis_warning(thinner_section_warning(0.01, estimate, share_text=share))
    message = _message(warning)
    end = _NOTHING_TO_DO if resolved else _GIVE_THE_WALL
    assert message.startswith(_SECTION[language].format(t="10") + end[language] + " ")
    other = _GIVE_THE_WALL if resolved else _NOTHING_TO_DO
    assert other[language] not in message
    # How much of the surface is concerned still follows.
    assert "12.1 %" in message


@pytest.mark.parametrize(("wall_m", "count"), [(None, "1.87"), (0.012, "2.02")])
def test_too_few_voxels_across_the_wall_ask_for_a_finer_spacing(
    language: str, wall_m: float | None, count: str
) -> None:
    mesh = _plate_with_a_block()
    shown = _analysis(mesh, 0.006, wall_m)
    (warning,) = shown.warnings
    assert warning.quantity == VOXELS_ACROSS_WALL_QUANTITY
    expected = _FEW_VOXELS[language].format(n=count)
    assert _message(warning, shown) == expected + _FINER[language]
    # The advice helps, also with a wall that the user gave.
    assert not _analysis(mesh, 0.002, wall_m).warnings


def test_at_the_cell_limit_the_few_voxels_do_not_ask_for_a_finer_spacing(language: str) -> None:
    shown = _analysis(_plate_with_a_block(), 0.006)
    (warning,) = shown.warnings
    limit = AnalysisWarning(code="out_of_range", message="x", quantity=CELL_LIMIT_QUANTITY)
    limited = dataclasses.replace(shown, warnings=(*shown.warnings, limit))
    expected = _FEW_VOXELS[language].format(n="1.87") + _NO_FINER[language]
    assert _message(warning, limited) == expected
