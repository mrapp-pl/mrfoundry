"""Tick labels of the color legend: VTK's values, the UI language's decimal separator."""

import pytest
from vtkmodules.vtkRenderingAnnotation import vtkScalarBarActor
from vtkmodules.vtkRenderingCore import vtkTextActor

from mrfoundry.app.legend_labels import legend_tick_actors, legend_tick_texts

_FORMAT = "%.1f"
_POSITION = (0.25, 0.04)
_SIZE = (0.5, 0.07)
_LABEL_FONT_SIZE = 18


def test_tick_texts_in_english_and_polish() -> None:
    assert legend_tick_texts(0.0, 50.0, 5, _FORMAT) == ["0.0", "12.5", "25.0", "37.5", "50.0"]
    assert legend_tick_texts(0.0, 50.0, 5, _FORMAT, ".") == ["0.0", "12.5", "25.0", "37.5", "50.0"]
    assert legend_tick_texts(0.0, 50.0, 5, _FORMAT, ",") == ["0,0", "12,5", "25,0", "37,5", "50,0"]


def test_tick_texts_round_as_vtk_printed_them() -> None:
    # The labels VTK 9.7 drew with LabelFormat "%.1f" and 5 labels over 0 to 23.45 mm.
    assert legend_tick_texts(0.0, 23.45, 5, _FORMAT) == ["0.0", "5.9", "11.7", "17.6", "23.4"]
    assert legend_tick_texts(0.0, 23.45, 5, _FORMAT, ",") == [
        "0,0",
        "5,9",
        "11,7",
        "17,6",
        "23,4",
    ]


def test_tick_texts_need_two_labels() -> None:
    with pytest.raises(ValueError, match="at least 2"):
        legend_tick_texts(0.0, 1.0, 1, _FORMAT)


def _bar() -> vtkScalarBarActor:
    bar = vtkScalarBarActor()
    bar.SetOrientationToHorizontal()
    bar.GetLabelTextProperty().SetFontSize(_LABEL_FONT_SIZE)
    return bar


def _anchor(actor: vtkTextActor) -> tuple[float, float]:
    x, y, _z = actor.GetPositionCoordinate().GetValue()
    return x, y


def test_tick_actors_replace_the_bar_labels() -> None:
    bar = _bar()
    assert bar.GetDrawTickLabels()
    texts = ["0,0", "12,5", "25,0", "37,5", "50,0"]

    actors = legend_tick_actors(bar, texts, _POSITION, _SIZE)

    assert not bar.GetDrawTickLabels()
    assert [actor.GetInput() for actor in actors] == texts
    strip_top = _POSITION[1] + bar.GetBarRatio() * _SIZE[1]
    for index, actor in enumerate(actors):
        x, y = _anchor(actor)
        assert x == pytest.approx(_POSITION[0] + _SIZE[0] * index / 4)
        assert y == pytest.approx(strip_top)
        assert actor.GetPositionCoordinate().GetCoordinateSystemAsString() == "Normalized Viewport"
        prop = actor.GetTextProperty()
        assert prop.GetFontSize() == _LABEL_FONT_SIZE
        assert prop.GetVerticalJustificationAsString() == "Bottom"
        assert actor.GetTextScaleMode() == vtkTextActor.TEXT_SCALE_MODE_NONE
    justifications = [actor.GetTextProperty().GetJustificationAsString() for actor in actors]
    assert justifications == ["Left", "Centered", "Centered", "Centered", "Right"]


def test_tick_actors_need_two_labels() -> None:
    with pytest.raises(ValueError, match="at least 2"):
        legend_tick_actors(_bar(), ["1,0"], _POSITION, _SIZE)
