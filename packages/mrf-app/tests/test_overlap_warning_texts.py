"""What the app says about turned triangles and overlapping bodies (issues #2562, #2643)."""

from typing import TYPE_CHECKING

import numpy as np
import pytest
import trimesh

from mrfoundry.analysis.fill_profile import FILL_VOLUME_QUANTITY
from mrfoundry.analysis.modulus import MODULUS_REFERENCE_VOLUME_QUANTITY
from mrfoundry.geometry import SurfaceMesh
from mrfoundry.project import AnalysisWarning
from mrfoundry.workflow import analyze_casting_model

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

pytestmark = pytest.mark.gui

_ORIENTATION = (
    "The solidification modulus cannot be checked: the triangles of the surface mesh are not "
    "consistently oriented, so the volume of the model is not known and the voxel volume has no "
    "reference volume. Repair the model."
)
_OVERLAP = (
    "The solidification modulus cannot be checked: the bodies of the model overlap, and the voxel "
    "grid counts more overlap than the bodies have volume, so the voxel volume has no reference "
    "volume. Repair the model or give a finer voxel spacing."
)
_FILL_VOLUME = (
    "Bodies or voids of the model overlap, so the volumes of the fill profile, and an effective "
    "head computed from them, are not those of the casting. If a body inside another one is meant "
    "as a void, its normals must point into the void; do not merge it. Merge the other bodies in "
    "CAD if they form one casting."
)


Box = tuple[tuple[float, float, float], tuple[float, float, float]]


def _shown(warning: AnalysisWarning) -> str:
    from mrfoundry.app.field_panel import FieldPanel

    return FieldPanel().warning_message(warning)


def _reference_warning(vertices: np.ndarray, faces: np.ndarray, spacing_m: float) -> str:
    """The text for the one warning that an analysis stores about the missing reference volume."""
    mesh = SurfaceMesh.from_arrays(vertices, faces, merge_vertices=False)
    warnings = analyze_casting_model(mesh, spacing_m).warnings
    (warning,) = (w for w in warnings if w.quantity == MODULUS_REFERENCE_VOLUME_QUANTITY)
    return _shown(warning)


@pytest.mark.parametrize("spacing_m", [0.01, 0.005])
def test_a_turned_triangle_is_named_and_no_overlap(qapp: "QApplication", spacing_m: float) -> None:
    cube = trimesh.creation.box((0.06, 0.06, 0.06))
    faces = np.array(cube.faces)
    faces[0] = faces[0][::-1]
    text = _reference_warning(np.asarray(cube.vertices), faces, spacing_m)
    assert text == _ORIENTATION
    assert "overlap" not in text
    assert "spacing" not in text


def test_more_overlap_than_volume_is_named_and_no_orientation(qapp: "QApplication") -> None:
    # The same bar twice, between two small cubes that set the bounding box: at 50 mm the grid
    # makes the 60 mm wide bar 100 mm wide.
    bar: Box = ((0.02, 0.02, 0.0), (0.08, 0.08, 0.1))
    corners: tuple[Box, Box] = (
        ((0.0, 0.0, 0.0), (0.001, 0.001, 0.001)),
        ((0.099, 0.099, 0.099), (0.1, 0.1, 0.1)),
    )
    boxes = [trimesh.creation.box(bounds=box) for box in (bar, bar, *corners)]
    vertices = np.vstack([box.vertices for box in boxes])
    faces = np.vstack([box.faces + 8 * number for number, box in enumerate(boxes)])
    text = _reference_warning(vertices, faces, 0.05)
    assert text == _OVERLAP
    assert "oriented" not in text


def test_a_reference_volume_of_zero_is_an_overlap(qapp: "QApplication") -> None:
    warning = AnalysisWarning(
        code="out_of_range", message="x", quantity=MODULUS_REFERENCE_VOLUME_QUANTITY, value=0.0
    )
    assert _shown(warning) == _OVERLAP


_CASES = [
    pytest.param(MODULUS_REFERENCE_VOLUME_QUANTITY, None, _ORIENTATION, id="orientation"),
    pytest.param(MODULUS_REFERENCE_VOLUME_QUANTITY, -1e-4, _OVERLAP, id="overlap"),
    pytest.param(FILL_VOLUME_QUANTITY, None, _FILL_VOLUME, id="fill volume"),
]


@pytest.mark.parametrize(("quantity", "value", "source"), _CASES)
def test_the_sentences_in_both_languages(
    qapp: "QApplication", quantity: str, value: float | None, source: str
) -> None:
    from PySide6.QtCore import QTranslator

    from mrfoundry.app.languages import translation_binary

    warning = AnalysisWarning(code="out_of_range", message="x", quantity=quantity, value=value)
    assert _shown(warning) == source
    translator = QTranslator()
    assert translator.load(str(translation_binary("pl")))
    # Looked up in the catalog, so that this file holds no Polish text (AGENTS.md rule 0).
    polish = translator.translate("FieldPanel", source)
    assert polish
    assert polish != source
    qapp.installTranslator(translator)
    try:
        assert _shown(warning) == polish
    finally:
        qapp.removeTranslator(translator)
