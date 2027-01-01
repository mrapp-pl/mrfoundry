"""What the app says about turned triangles and overlapping bodies (issues #2562, #2643)."""

import importlib
import sys
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np
import pytest
import trimesh

from mrfoundry.analysis.fill_profile import FILL_VOLUME_QUANTITY, fill_volume_profile
from mrfoundry.analysis.modulus import MODULUS_REFERENCE_VOLUME_QUANTITY
from mrfoundry.geometry import ImportWarningCode, SurfaceMesh, check_surface_mesh
from mrfoundry.mesh import VolumeFallback
from mrfoundry.project import AnalysisWarning
from mrfoundry.workflow import analyze_casting_model

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

pytestmark = pytest.mark.gui

_TESTS_DIRECTORY = str(Path(__file__).resolve().parent)
if _TESTS_DIRECTORY not in sys.path:
    sys.path.append(_TESTS_DIRECTORY)
models = importlib.import_module("self_crossing_models")

_ORIENTATION = (
    "The solidification modulus cannot be checked: the triangles of the surface mesh are not "
    "consistently oriented, so the volume of the model is not known and the voxel volume has no "
    "reference volume. Repair the model."
)
_OVERLAP = (
    "The solidification modulus cannot be checked: parts of the model overlap, and the voxel "
    "grid counts more overlap than the parts have volume, so the voxel volume has no reference "
    "volume. Repair the model or give a finer voxel spacing."
)
_OVERLAP_ADVICE = "Repair the model or give a finer voxel spacing."
_FILL_VOLUME = (
    "Parts or voids of the model overlap or are turned inside out, so the volumes of the fill "
    "profile, and an effective head computed from them, are not those of the casting. If a part "
    "inside the metal is meant as a void, its normals must point into the void; do not merge it. "
    "Join the other parts that overlap into one solid in CAD if they form one casting, or repair a "
    "part that is turned inside out."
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


def test_more_overlap_than_volume_is_named_and_no_orientation(
    qapp: "QApplication", monkeypatch: pytest.MonkeyPatch
) -> None:
    # Counted in voxels, as a model without usable volume fractions. The same bar twice, between
    # two small cubes that set the bounding box: at 50 mm the grid makes the 60 mm wide bar
    # 100 mm wide.
    bar: Box = ((0.02, 0.02, 0.0), (0.08, 0.08, 0.1))
    corners: tuple[Box, Box] = (
        ((0.0, 0.0, 0.0), (0.001, 0.001, 0.001)),
        ((0.099, 0.099, 0.099), (0.1, 0.1, 0.1)),
    )
    boxes = [trimesh.creation.box(bounds=box) for box in (bar, bar, *corners)]
    vertices = np.vstack([box.vertices for box in boxes])
    faces = np.vstack([box.faces + 8 * number for number, box in enumerate(boxes)])
    monkeypatch.setattr(
        "mrfoundry.mesh.volume_attribution._fraction_source",
        lambda grid, surface: VolumeFallback.UNDETERMINED_CELLS,
    )
    text = _reference_warning(vertices, faces, 0.05)
    assert text == _OVERLAP
    assert "oriented" not in text


def test_a_reference_volume_of_zero_is_an_overlap(qapp: "QApplication") -> None:
    warning = AnalysisWarning(
        code="out_of_range", message="x", quantity=MODULUS_REFERENCE_VOLUME_QUANTITY, value=0.0
    )
    assert _shown(warning) == _OVERLAP


def test_one_body_that_runs_through_itself_is_not_called_several_bodies(
    qapp: "QApplication",
) -> None:
    """Issue #2563: one closed body gives both warnings, so the texts speak of its parts."""
    from mrfoundry.app.feeding_zone_panel import analysis_warning

    ring = models.square_bar(models.wound_ring_path_mm(turns=4))
    mesh = SurfaceMesh.from_arrays(ring.vertices * 1e-3, ring.faces)
    codes = [w.code for w in check_surface_mesh(mesh, source_unit="mm")]
    assert codes == [ImportWarningCode.SELF_CROSSING]
    modulus = _reference_warning(mesh.vertices_m, mesh.faces, 0.04)
    profile = fill_volume_profile(mesh, (0.0, 0.0, 1.0), gate_level_m=0.0)
    (warning,) = (w for w in profile.warnings if w.quantity == FILL_VOLUME_QUANTITY)
    fill = _shown(analysis_warning(warning))
    assert (modulus, fill) == (_OVERLAP, _FILL_VOLUME)
    for text in (modulus, fill):
        assert "bodies" not in text.lower()
        assert "body" not in text.lower()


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
    if not polish and source.endswith(_OVERLAP_ADVICE):  # two entries
        parts = (source.removesuffix(f" {_OVERLAP_ADVICE}"), _OVERLAP_ADVICE)
        found = [translator.translate("FieldPanel", part) or "" for part in parts]
        assert all(found)
        polish = " ".join(found)
    assert polish
    assert polish != source
    qapp.installTranslator(translator)
    try:
        assert _shown(warning) == polish
    finally:
        qapp.removeTranslator(translator)
