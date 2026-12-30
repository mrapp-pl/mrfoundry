"""Numbers in the field and project panels: no float residue, no misleading rounding (K7)."""

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast

import numpy as np
import pytest
from PySide6.QtCore import QCoreApplication, QTranslator

from mrfoundry.app import field_panel as field_panel_module
from mrfoundry.app.cli_project_edit import _parting_plane_text
from mrfoundry.app.field_panel import FieldPanel, format_mm
from mrfoundry.app.languages import translation_binary
from mrfoundry.app.parting_plane_panel import PartingPlanePanel
from mrfoundry.app.project_panel import ProjectPanel
from mrfoundry.geometry import SurfaceMesh
from mrfoundry.geometry.t0 import boxes_union_mesh
from mrfoundry.mesh import generate_voxel_grid
from mrfoundry.mesh.fill_check import sections_thinner_than
from mrfoundry.mesh.narrow_places import NARROW_PLACE_QUANTITY
from mrfoundry.mesh.resolution import (
    GIVEN_WALL_ABOVE_EXTENT_QUANTITY,
    VOXELS_ACROSS_WALL_QUANTITY,
    WallEstimate,
    thinner_section_warning,
)
from mrfoundry.project import (
    AnalysisWarning,
    CastingModelRef,
    MoldOrientation,
    PartingPlane,
    Project,
)

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.field_analysis import ShownAnalysis

pytestmark = pytest.mark.gui


@pytest.mark.parametrize(
    ("length_m", "text"),
    [(-6.939e-18, "0"), (-0.0, "0"), (-2.8e-17, "0"), (1e-13, "0"), (0.0125, "12.5")],
)
def test_format_mm_shows_a_float_residue_as_zero(length_m: float, text: str) -> None:
    assert format_mm(length_m) == text
    assert format_mm(length_m, decimal_point=",") == text.replace(".", ",")


@pytest.mark.parametrize(("point", "text"), [(".", "0"), (",", "0")])
def test_layer_position_at_a_float_residue_is_zero(
    qapp: "QApplication", monkeypatch: pytest.MonkeyPatch, point: str, text: str
) -> None:
    panel = FieldPanel()
    panel.decimal_point = lambda: point
    monkeypatch.setattr(field_panel_module, "slice_position_m", lambda *_: -6.939e-18)
    grid = SimpleNamespace(shape=(3, 3, 3), spacing_m=(0.001, 0.001, 0.001))
    panel._result = cast("ShownAnalysis", SimpleNamespace(field=SimpleNamespace(grid=grid)))
    assert panel.position_text() == f"Layer 1 of 3, Y = {text} mm"


def _project(offset_m: float) -> Project:
    now = datetime(2026, 11, 2, 9, 0, tzinfo=UTC)
    model = CastingModelRef(
        path="input/part.stl",
        original_units="mm",
        scale_to_m=1e-3,
        mold_orientation=MoldOrientation.from_axis("+z"),
        parting_plane=PartingPlane(offset_m=offset_m),
    )
    return Project(name="p", created_at=now, modified_at=now, casting_model=model)


@pytest.mark.parametrize("offset_m", [-0.0, -2.8e-17])
@pytest.mark.parametrize("point", [".", ","])
def test_parting_plane_line_shows_zero(qapp: "QApplication", offset_m: float, point: str) -> None:
    panel = ProjectPanel()
    panel.decimal_point = lambda: point
    panel.set_project(_project(offset_m), None)
    assert "Parting plane: 0 mm along the mold top" in panel.info_text()


@pytest.mark.parametrize(
    ("offset_m", "text"),
    [
        (2.5123456, "2512.35"),  # four significant digits would read 2512
        (0.1234, "123.4"),
        (0.12, "120"),
        (12.0, "12000"),
        (12.34567, "12345.67"),
        # Exact ties: Qt rounds them away from zero, Python's format to even.
        (2.512125, "2512.13"),
        (-2.512125, "-2512.13"),
        (-0.000001, "0"),  # rounds to zero: no minus sign
    ],
)
@pytest.mark.parametrize(("language", "point"), [("en", "."), ("pl", ",")])
def test_parting_plane_line_agrees_with_the_parting_plane_panel(
    qapp: "QApplication", offset_m: float, text: str, language: str, point: str
) -> None:
    # `mrf info` and `mrf set-mold` print the same digits, always with a decimal point.
    assert _parting_plane_text(PartingPlane(offset_m=offset_m)) == (
        f"{text} mm along the mold top (flat)"
    )
    text = text.replace(".", point)
    panel = ProjectPanel()
    panel.decimal_point = lambda: point
    panel.set_project(_project(offset_m), None)
    assert f"Parting plane: {text} mm along the mold top" in panel.info_text()

    parting_panel = PartingPlanePanel()
    parting_panel.set_ui_language(language)
    parting_panel.set_state((-20.0, 20.0), offset_m, has_orientation=True, editable=True)
    shown = parting_panel.offset_spin.cleanText()
    assert shown.rstrip("0").rstrip(point) == text


@pytest.mark.parametrize(("point", "count"), [(".", "3.996"), (",", "3,996")])
def test_voxel_warnings_do_not_round_up_to_the_minimum(
    qapp: "QApplication", point: str, count: str
) -> None:
    from mrfoundry.analysis.hot_spots import HOT_SPOT_VOXELS_ACROSS_QUANTITY

    panel = FieldPanel()
    panel.decimal_point = lambda: point
    wall = AnalysisWarning(
        code="out_of_range",
        message="x",
        quantity=VOXELS_ACROSS_WALL_QUANTITY,
        value=3.996,
        valid_min=4.0,
    )
    hot = AnalysisWarning(
        code="out_of_range",
        message="x",
        quantity=HOT_SPOT_VOXELS_ACROSS_QUANTITY,
        value=3.996,
        valid_min=4.0,
    )
    assert f"Only {count} voxels" in panel.warning_message(wall)
    assert f"diameter of only {count} voxels" in panel.warning_message(hot)
    # Ordinary values keep two decimals.
    plain = wall.model_copy(update={"value": 2.5})
    assert "Only 2.50 voxels" in panel.warning_message(plain).replace(",", ".")


@pytest.mark.parametrize(
    ("point", "wall_m", "extent_m", "wall", "extent"),
    [
        # Just above the extent: 4 significant digits would show both as 100 mm.
        (".", 0.10001, 0.1, "100.01", "100"),
        (",", 0.10001, 0.1, "100,01", "100"),
        # Just above an extent with decimals: 12.34 mm against 12.34 mm otherwise.
        (".", 0.0123401, 0.01234, "12.3401", "12.34"),
        # At the tolerance of the check (COUNT_RTOL = 1e-9): ten significant digits.
        (".", 0.1000000002, 0.1, "100.0000002", "100"),
        # The extent rounds up to the shown 100 mm: it gets digits too.
        (".", 0.099997, 0.099996, "99.997", "99.996"),
        (",", 0.0999962, 0.0999961, "99,9962", "99,996"),
        (".", 0.0099999, 0.0099996, "9.9999", "9.9996"),
        # Above 10000 mm both read 12346 without decimals.
        (".", 12.3457, 12.3456, "12345.7", "12345.6"),
        # Ordinary cases keep their usual text.
        (".", 0.12, 0.04, "120", "40"),
        (",", 0.0125, 0.01, "12,5", "10"),
        (".", 0.0999, 0.1, "99.9", "100"),
    ],
)
def test_given_wall_above_extent_reads_larger_than_the_extent(
    qapp: "QApplication", point: str, wall_m: float, extent_m: float, wall: str, extent: str
) -> None:
    panel = FieldPanel()
    panel.decimal_point = lambda: point
    warning = AnalysisWarning(
        code="out_of_range",
        message="x",
        quantity=GIVEN_WALL_ABOVE_EXTENT_QUANTITY,
        value=wall_m,
        valid_min=0.0,
        valid_max=extent_m,
    )
    assert panel.warning_message(warning).startswith(
        f"The given thinnest wall of {wall} mm is thicker than the model ({extent} mm "
        "at its smallest dimension)"
    )


@pytest.mark.parametrize(
    ("language", "sentence"),
    [
        (
            "en",
            " 2.2 % of the surface lies on sections thinner than 25.93 mm; at most 1 % is "
            "tolerated.",
        ),
        (
            "pl",
            " 2,2 % powierzchni leży na przekrojach cieńszych niż 25,93 mm; dopuszcza się "
            "najwyżej 1 %.",
        ),
    ],
)
def test_the_share_of_the_surface_is_read_from_the_real_warning(
    qapp: "QApplication", language: str, sentence: str
) -> None:
    """A fictitious web, 12 mm thick and 6 mm tall, between two flanges (issue #2618)."""
    flange, web = 0.03, ((0.034, 0.0, 0.03), (0.046, 0.08, 0.036))
    mesh = boxes_union_mesh(
        [((0.0, 0.0, 0.0), (0.08, 0.08, flange)), web, ((0.0, 0.0, 0.036), (0.08, 0.08, 0.066))]
    )
    corners = mesh.triangles
    normals = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
    inward = -normals / np.linalg.norm(normals, axis=1)[:, None]
    # What the grid of the program asks here: it warns about the narrow place instead, with its
    # position, but a section that is found only by its share still gets this message.
    share = sections_thinner_than(corners, inward, 0.02593, (0.0065,) * 3, for_warning=True)
    assert share.section_m is not None
    estimate = WallEstimate(
        max_distance_m=0.015,
        spacing_m=0.0023,
        thickness_m=0.0306,
        hidden_max_distance_m=None,
        hidden_thickness_m=None,
    )
    found = thinner_section_warning(share.section_m, estimate, share_text=share.limit_text)
    assert found.valid_range is not None
    warning = AnalysisWarning(
        code=found.code.value,
        message=found.message,
        quantity=found.quantity,
        value=found.value,
        valid_min=found.valid_range.min,
    )
    translator = QTranslator()
    if language == "pl":
        assert translator.load(str(translation_binary("pl")))
        assert QCoreApplication.installTranslator(translator)
    try:
        panel = FieldPanel()
        panel.decimal_point = lambda: "," if language == "pl" else "."
        assert panel.warning_message(warning).endswith(sentence)
        # A project stored by an older version: its message does not say the share.
        old = warning.model_copy(update={"message": "x"})
        assert "%" not in panel.warning_message(old)
    finally:
        QCoreApplication.removeTranslator(translator)


@pytest.mark.parametrize(
    ("language", "texts"),
    [
        ("en", ("about 10 mm thick at (85; 85; ", "about 6 mm thick at (3")),
        ("pl", ("około 10 mm grubości w punkcie (85; 85; ", "około 6 mm grubości w punkcie (3")),
    ],
)
def test_two_narrow_places_of_one_casting_have_a_text_each(
    qapp: "QApplication", language: str, texts: tuple[str, str]
) -> None:
    """A fictitious block with a tall pin of 10 mm and a low one of 6 mm (issue #3143)."""
    block = ((0.0, 0.0, 0.0), (0.12, 0.12, 0.05))
    tall, low = (
        ((0.08, 0.08, 0.05), (0.09, 0.09, 0.062)),
        ((0.03, 0.03, 0.05), (0.036, 0.036, 0.0545)),
    )
    mesh = boxes_union_mesh([block, tall, low])
    model = SurfaceMesh.from_arrays(mesh.vertices, mesh.faces, merge_vertices=False)
    places = [
        AnalysisWarning(code=w.code.value, message=w.message, quantity=w.quantity, value=w.value)
        for w in generate_voxel_grid(model, 0.008).warnings
        if w.quantity == NARROW_PLACE_QUANTITY
    ]
    translator = QTranslator()
    if language == "pl":
        assert translator.load(str(translation_binary("pl")))
        assert QCoreApplication.installTranslator(translator)
    try:
        messages = [FieldPanel().warning_message(place) for place in places]
    finally:
        QCoreApplication.removeTranslator(translator)
    assert len(messages) == len(texts)
    for message, text in zip(messages, texts, strict=True):
        assert text in message
