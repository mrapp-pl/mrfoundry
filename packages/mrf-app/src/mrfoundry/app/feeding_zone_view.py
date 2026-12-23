"""Hot spot markers in the 3D view (actors of the window's plotter).

The window shows the casting in meters (``polydata_from_surface_mesh``), and the markers of
:mod:`mrfoundry.app.hot_spot_markers` are in meters too, so no scaling happens here.
:class:`ZoneMarkerView` adds one sphere per zone and a point label with the zone number,
switches them on and off, highlights the chosen zone and removes everything again.

A sphere has the inscribed radius of its hot spot, which is a result, so on a long or thin
part it can be a few pixels wide and hidden by its own number. The number of the chosen zone
is therefore also drawn on a filled frame, whose size does not depend on the part.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

import pyvista as pv

from mrfoundry.app.hot_spot_markers import HotSpotMarker, HotSpotMarkers

if TYPE_CHECKING:
    from pyvistaqt import QtInteractor

__all__ = ["ZoneMarkerView"]

_OPACITY: Final = 0.45
"""Opacity of a marker sphere, so the casting stays visible through it."""
_OPACITY_CHOSEN: Final = 1.0
"""Opacity of the sphere of the chosen zone."""
_LABEL_FONT_SIZE: Final = 16
_CHOSEN_LABEL_NAME: Final = "mrfoundry-chosen-zone"
"""Name of the chosen label in the plotter. PyVista's default name is made from the memory
address of a temporary object, so it could repeat that of the other labels and replace them."""
_CHOSEN_TEXT_COLOR: Final = "white"
_CHOSEN_FRAME_COLOR: Final = "black"
"""The reverse of the other numbers (black on the white view); not a color of any zone."""


class ZoneMarkerView:
    """The marker actors of one feeding zone analysis in one plotter."""

    def __init__(self, plotter: QtInteractor) -> None:
        self._plotter = plotter
        self._spheres: dict[int, pv.Actor] = {}
        self._labels: list[pv.Actor] = []
        self._markers: dict[int, HotSpotMarker] = {}
        self._chosen_label: pv.Actor | None = None
        self._chosen_zone: int | None = None
        self._visible = True

    @property
    def zones(self) -> tuple[int, ...]:
        """Labels of the zones that have a marker."""
        return tuple(self._spheres)

    @property
    def actor_count(self) -> int:
        """Number of actors in the plotter (spheres, labels and the chosen label)."""
        return len(self._actors())

    @property
    def chosen_zone(self) -> int | None:
        """The zone whose number is framed, or ``None``."""
        return self._chosen_zone

    def _actors(self) -> tuple[pv.Actor, ...]:
        chosen = () if self._chosen_label is None else (self._chosen_label,)
        return (*self._spheres.values(), *self._labels, *chosen)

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
            self._markers[marker.zone] = marker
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
        for actor in self._actors():
            actor.SetVisibility(visible)
        self._plotter.render()

    def highlight(self, zone: int | None) -> None:
        """Make the sphere of ``zone`` opaque and frame its number; reset the others.

        ``None`` or a zone without a marker leaves no zone highlighted.
        """
        for label, actor in self._spheres.items():
            actor.prop.opacity = _OPACITY_CHOSEN if label == zone else _OPACITY
        self._remove_chosen_label()
        marker = None if zone is None else self._markers.get(zone)
        if marker is not None:
            self._add_chosen_label(marker)
        self._plotter.render()

    def _add_chosen_label(self, marker: HotSpotMarker) -> None:
        actor = self._plotter.add_point_labels(
            [marker.center_m],
            [marker.label],
            name=_CHOSEN_LABEL_NAME,
            font_size=_LABEL_FONT_SIZE,
            text_color=_CHOSEN_TEXT_COLOR,
            show_points=False,
            shape="rect",
            shape_color=_CHOSEN_FRAME_COLOR,
            always_visible=True,
            render=False,
            reset_camera=False,
        )
        actor.SetVisibility(self._visible)
        self._chosen_label = actor
        self._chosen_zone = marker.zone

    def _remove_chosen_label(self) -> None:
        if self._chosen_label is not None:
            self._plotter.remove_actor(self._chosen_label, render=False)
        self._chosen_label = None
        self._chosen_zone = None

    def opacity(self, zone: int) -> float:
        """Opacity of the sphere of ``zone``."""
        return float(self._spheres[zone].prop.opacity)

    def clear(self) -> None:
        """Remove every marker from the plotter."""
        self._remove_chosen_label()
        for actor in self._actors():
            self._plotter.remove_actor(actor, render=False)
        self._spheres = {}
        self._markers = {}
        self._labels = []
