"""Hot spot markers in the 3D view (actors of the window's plotter).

The window shows the casting in meters (``polydata_from_surface_mesh``), and the markers of
:mod:`mrfoundry.app.hot_spot_markers` are in meters too, so no scaling happens here.
:class:`ZoneMarkerView` adds one sphere per zone and a point label with the zone number,
switches them on and off, highlights the chosen zone and removes everything again.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

import pyvista as pv

from mrfoundry.app.hot_spot_markers import HotSpotMarkers

if TYPE_CHECKING:
    from pyvistaqt import QtInteractor

__all__ = ["ZoneMarkerView"]

_OPACITY: Final = 0.45
"""Opacity of a marker sphere, so the casting stays visible through it."""
_OPACITY_CHOSEN: Final = 1.0
"""Opacity of the sphere of the chosen zone."""
_LABEL_FONT_SIZE: Final = 16


class ZoneMarkerView:
    """The marker actors of one feeding zone analysis in one plotter."""

    def __init__(self, plotter: QtInteractor) -> None:
        self._plotter = plotter
        self._spheres: dict[int, pv.Actor] = {}
        self._labels: list[pv.Actor] = []
        self._visible = True

    @property
    def zones(self) -> tuple[int, ...]:
        """Labels of the zones that have a marker."""
        return tuple(self._spheres)

    @property
    def actor_count(self) -> int:
        """Number of actors added to the plotter (spheres and labels)."""
        return len(self._spheres) + len(self._labels)

    def show(self, markers: HotSpotMarkers, *, visible: bool = True) -> None:
        """Replace the markers by those of ``markers``."""
        self.clear()
        self._visible = visible
        for marker in markers.markers:
            actor = self._plotter.add_mesh(
                marker.sphere,
                color=marker.color_rgb,
                opacity=_OPACITY,
                lighting=True,
                render=False,
                reset_camera=False,
            )
            actor.SetVisibility(visible)
            self._spheres[marker.zone] = actor
        if len(markers):
            label_actor = self._plotter.add_point_labels(
                markers.label_points_m,
                markers.label_texts,
                font_size=_LABEL_FONT_SIZE,
                show_points=False,
                shape=None,
                always_visible=True,
                render=False,
                reset_camera=False,
            )
            label_actor.SetVisibility(visible)
            self._labels.append(label_actor)
        self._plotter.render()

    def set_visible(self, visible: bool) -> None:
        """Show or hide all markers."""
        self._visible = visible
        for actor in (*self._spheres.values(), *self._labels):
            actor.SetVisibility(visible)
        self._plotter.render()

    def highlight(self, zone: int | None) -> None:
        """Make the sphere of ``zone`` opaque and the others translucent."""
        for label, actor in self._spheres.items():
            actor.prop.opacity = _OPACITY_CHOSEN if label == zone else _OPACITY
        self._plotter.render()

    def opacity(self, zone: int) -> float:
        """Opacity of the sphere of ``zone``."""
        return float(self._spheres[zone].prop.opacity)

    def clear(self) -> None:
        """Remove every marker from the plotter."""
        for actor in (*self._spheres.values(), *self._labels):
            self._plotter.remove_actor(actor, render=False)
        self._spheres = {}
        self._labels = []
