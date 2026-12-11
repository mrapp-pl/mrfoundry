"""ZoneMarkerView driven by a stub plotter: no OpenGL, no QtInteractor."""

from __future__ import annotations

from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast

import pytest

from mrfoundry.app import feeding_zone_view
from mrfoundry.app.feeding_zone_view import ZoneMarkerView
from mrfoundry.app.hot_spot_markers import HotSpotMarkers, hot_spot_markers, markers_from_zones
from mrfoundry.geometry import t0
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.workflow import analyze_casting_model, analyze_hot_spots

if TYPE_CHECKING:
    from pyvistaqt import QtInteractor

# The dumbbell of test_hot_spot_markers.py: three boxes that give at least two zones.
_H = 0.0025
_BOXES = (
    ((0.0, 0.0, 0.0), (0.1, 0.1, 0.1)),
    ((0.1, 0.04, 0.04), (0.2, 0.06, 0.06)),
    ((0.2, 0.02, 0.02), (0.26, 0.08, 0.08)),
)


class _StubActor:
    """Records the visibility and opacity that ZoneMarkerView sets on an actor."""

    def __init__(self, kind: str, opacity: float | None = None) -> None:
        self.kind = kind
        self.visible = True
        self.prop = SimpleNamespace(opacity=opacity)

    def SetVisibility(self, visible: bool) -> None:  # VTK name
        self.visible = bool(visible)


class _StubPlotter:
    """The plotter calls ZoneMarkerView makes, recorded instead of rendered."""

    def __init__(self) -> None:
        self.meshes: list[tuple[Any, dict[str, Any], _StubActor]] = []
        self.labels: list[tuple[Any, list[str], dict[str, Any], _StubActor]] = []
        self.removed: list[_StubActor] = []
        self.remove_kwargs: list[dict[str, Any]] = []
        self.render_count = 0

    def add_mesh(self, mesh: Any, **kwargs: Any) -> _StubActor:
        actor = _StubActor("sphere", kwargs.get("opacity"))
        self.meshes.append((mesh, kwargs, actor))
        return actor

    def add_point_labels(self, points: Any, labels: list[str], **kwargs: Any) -> _StubActor:
        actor = _StubActor("labels")
        self.labels.append((points, list(labels), kwargs, actor))
        return actor

    def remove_actor(self, actor: _StubActor, **kwargs: Any) -> bool:
        self.removed.append(actor)
        self.remove_kwargs.append(kwargs)
        return True

    def render(self) -> None:
        self.render_count += 1

    @property
    def added(self) -> list[_StubActor]:
        return [m[2] for m in self.meshes] + [label[3] for label in self.labels]

    @property
    def live(self) -> list[_StubActor]:
        return [actor for actor in self.added if actor not in self.removed]


@pytest.fixture(scope="module")
def markers() -> HotSpotMarkers:
    mesh = t0.boxes_union_mesh(_BOXES)
    surface = SurfaceMesh.from_arrays(mesh.vertices, mesh.faces, merge_vertices=False)
    result = hot_spot_markers(analyze_hot_spots(analyze_casting_model(surface, _H), surface))
    assert len(result) >= 2
    return result


def _view() -> tuple[ZoneMarkerView, _StubPlotter]:
    plotter = _StubPlotter()
    return ZoneMarkerView(cast("QtInteractor", plotter)), plotter


def _spheres(plotter: _StubPlotter) -> list[_StubActor]:
    return [actor for actor in plotter.live if actor.kind == "sphere"]


def test_a_new_view_is_empty() -> None:
    view, plotter = _view()

    assert view.zones == ()
    assert view.actor_count == 0
    assert plotter.added == []


def test_show_adds_one_sphere_per_marker_and_one_label_actor(markers: HotSpotMarkers) -> None:
    view, plotter = _view()

    view.show(markers)

    assert view.zones == tuple(marker.zone for marker in markers.markers)
    assert len(plotter.meshes) == len(markers)
    for (mesh, kwargs, actor), marker in zip(plotter.meshes, markers.markers, strict=True):
        assert mesh is marker.sphere
        assert kwargs["color"] == marker.color_rgb
        assert kwargs["render"] is False
        assert kwargs["reset_camera"] is False
        assert actor.visible
    assert len(plotter.labels) == 1
    points, texts, kwargs, label_actor = plotter.labels[0]
    assert points.tolist() == markers.label_points_m.tolist()
    assert texts == markers.label_texts
    assert kwargs["render"] is False
    assert label_actor.visible
    assert view.actor_count == len(markers) + 1
    assert plotter.removed == []
    assert plotter.render_count == 1


def test_show_replaces_the_earlier_markers(markers: HotSpotMarkers) -> None:
    view, plotter = _view()
    view.show(markers)
    first = plotter.added

    view.show(markers)

    assert plotter.removed == first
    assert len(plotter.live) == len(markers) + 1
    assert all(actor not in first for actor in plotter.live)
    assert view.zones == tuple(marker.zone for marker in markers.markers)
    assert view.actor_count == len(markers) + 1


def test_show_of_no_markers_adds_no_label_actor(markers: HotSpotMarkers) -> None:
    view, plotter = _view()
    view.show(markers)

    view.show(markers_from_zones([]))

    assert plotter.live == []
    assert len(plotter.labels) == 1  # only the one of the first show
    assert view.zones == ()
    assert view.actor_count == 0


@pytest.mark.parametrize("visible", [False, True])
def test_set_visible_switches_every_actor(markers: HotSpotMarkers, visible: bool) -> None:
    view, plotter = _view()
    view.show(markers, visible=not visible)
    renders = plotter.render_count

    view.set_visible(visible)

    assert len(plotter.live) == len(markers) + 1
    assert all(actor.visible is visible for actor in plotter.live)
    assert plotter.render_count == renders + 1


def test_show_hidden_adds_hidden_actors(markers: HotSpotMarkers) -> None:
    view, plotter = _view()

    view.show(markers, visible=False)

    assert len(plotter.live) == len(markers) + 1
    assert all(actor.visible is False for actor in plotter.live)


def test_highlight_makes_the_chosen_zone_opaque_and_the_others_default(
    markers: HotSpotMarkers,
) -> None:
    view, plotter = _view()
    view.show(markers)
    default = view.opacity(view.zones[0])
    chosen, *others = view.zones
    renders = plotter.render_count

    view.highlight(chosen)

    assert others
    assert plotter.render_count == renders + 1
    assert default == feeding_zone_view._OPACITY
    assert view.opacity(chosen) == feeding_zone_view._OPACITY_CHOSEN
    assert view.opacity(chosen) > default
    assert all(view.opacity(zone) == default for zone in others)

    view.highlight(others[0])

    assert view.opacity(others[0]) == feeding_zone_view._OPACITY_CHOSEN
    assert view.opacity(chosen) == default


def test_highlight_none_resets_every_zone(markers: HotSpotMarkers) -> None:
    view, plotter = _view()
    view.show(markers)
    default = view.opacity(view.zones[0])
    view.highlight(view.zones[-1])

    renders = plotter.render_count

    view.highlight(None)

    assert all(view.opacity(zone) == default for zone in view.zones)
    assert all(actor.prop.opacity == default for actor in _spheres(plotter))
    assert plotter.render_count == renders + 1


def test_highlight_of_an_unknown_zone_leaves_every_zone_at_the_default(
    markers: HotSpotMarkers,
) -> None:
    view, _ = _view()
    view.show(markers)
    default = view.opacity(view.zones[0])
    unknown = max(view.zones) + 1

    view.highlight(unknown)

    assert all(view.opacity(zone) == default for zone in view.zones)


def test_opacity_of_an_unknown_zone_raises_key_error(markers: HotSpotMarkers) -> None:
    view, _ = _view()
    with pytest.raises(KeyError):
        view.opacity(1)

    view.show(markers)

    with pytest.raises(KeyError):
        view.opacity(max(view.zones) + 1)


def test_clear_removes_every_actor(markers: HotSpotMarkers) -> None:
    view, plotter = _view()
    view.show(markers)
    added = plotter.added

    view.clear()

    assert plotter.removed == added
    assert all(kwargs.get("render") is False for kwargs in plotter.remove_kwargs)
    assert plotter.live == []
    assert view.zones == ()
    assert view.actor_count == 0

    view.clear()

    assert plotter.removed == added  # a second clear removes nothing more
