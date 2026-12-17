"""Numbers in the field and project panels: no float residue, no misleading rounding (K7)."""

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast

import pytest

from mrfoundry.app import field_panel as field_panel_module
from mrfoundry.app.field_panel import FieldPanel, format_mm
from mrfoundry.app.project_panel import ProjectPanel
from mrfoundry.mesh.resolution import VOXELS_ACROSS_WALL_QUANTITY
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
