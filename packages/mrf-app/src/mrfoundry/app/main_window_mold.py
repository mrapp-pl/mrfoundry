"""Mold top and parting plane of the main window.

The third block of :mod:`mrfoundry.app.main_window` moved to its own module, following the
pattern set by :mod:`mrfoundry.app.main_window_report` and :mod:`mrfoundry.app.main_window_step`:

- Module-level functions that take the window as their first argument (``window: MainWindow``),
  not mixin classes. ``MainWindow`` is imported only for type checking, so there is no import
  cycle at run time, and mypy still checks every window attribute the functions use.
- ``MainWindow`` keeps its public members (``mold_orientation``, ``set_mold_top``,
  ``parting_plane``, ``parting_plane_range_m``, ``set_parting_plane``) as one-line members that
  call the functions here. The helpers of the block (``show_mold_top``, ``show_parting_plane``,
  ``_store_casting_model``) live only here; ``MainWindow`` calls the two ``show_*`` functions
  directly when it shows a project.
- Inside the functions the window's own methods are still called through the window
  (``window._update_actions()``, ``window.statusBar()``).
- Translated texts keep the ``MainWindow`` translation context: every text is a literal
  ``QCoreApplication.translate("MainWindow", "...")`` call, which ``pyside6-lupdate`` reads, so
  the ``.ts`` files do not change.
- Constants of the block move with it and are re-exported from ``main_window``.
"""

from dataclasses import replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import numpy as np
import pyvista as pv
from numpy.typing import NDArray
from PySide6.QtCore import QCoreApplication

from mrfoundry.app.parting_range import model_range_along_m
from mrfoundry.project import CastingModelRef, MoldOrientation, MoldUpAxis, PartingPlane

if TYPE_CHECKING:
    from mrfoundry.app.main_window import MainWindow

# Mold-top arrow (pure display geometry): it starts on the bounding box of the model.
_MOLD_TOP_ARROW_COLOR = "orangered"
_MOLD_TOP_ARROW_LENGTH_PER_DIAGONAL = 0.3

# Parting plane (pure display geometry): a square centered over the model.
_PARTING_PLANE_COLOR = "royalblue"
_PARTING_PLANE_OPACITY = 0.35
_PARTING_PLANE_SIZE_PER_DIAGONAL = 1.2


def oblique_view_vector(up: NDArray[np.float64]) -> NDArray[np.float64]:
    """Return a camera direction (from the focal point) for an oblique view with ``up`` up.

    The direction is the isometric one, ``(1, 1, 1)``, of a right-handed frame whose third
    axis is ``up`` and whose first axis is the model axis least aligned with ``up``. For
    ``up = +z`` it is the usual isometric view.
    """
    first = np.zeros(3)
    first[int(np.argmin(np.abs(up)))] = 1.0
    first -= float(first @ up) * up
    first /= np.linalg.norm(first)
    view: NDArray[np.float64] = first + np.cross(up, first) + up
    return view


# -- mold orientation ------------------------------------------------------------------


def mold_orientation(window: "MainWindow") -> MoldOrientation | None:
    """The mold orientation of the open project's casting model, or ``None`` if not set."""
    loaded = window._loaded_project
    if loaded is None or loaded.project.casting_model is None:
        return None
    return loaded.project.casting_model.mold_orientation


def set_mold_top(window: "MainWindow", axis: MoldUpAxis) -> bool:
    """Set the mold top of the open project's casting model to the model axis ``axis``.

    The change is kept in the open project and marks it as modified until it is saved.
    The 3D view turns so that the mold top is up and shows an arrow pointing to it.
    Another mold top removes the parting plane, whose offset is measured along it.
    Returns ``False`` without a project or casting model and while a background job runs
    (a running save would otherwise mark the change as saved).
    """
    loaded = window._loaded_project
    if loaded is None or loaded.project.casting_model is None or window.is_busy:
        return False
    reference = loaded.project.casting_model
    orientation = MoldOrientation.from_axis(axis)
    if reference.mold_orientation != orientation:
        had_plane = reference.parting_plane is not None
        _store_casting_model(window, mold_orientation=orientation, parting_plane=None)
        window.statusBar().showMessage(
            QCoreApplication.translate(
                "MainWindow",
                "The parting plane was removed: place it again for the new mold top.",
            )
            if had_plane
            else window.status_text()
        )
    window._update_actions()
    # The plane first: turning the view fits it to everything drawn, a removed plane included.
    show_parting_plane(window)
    show_mold_top(window, turn_view=True)
    return True


def _store_casting_model(window: "MainWindow", **update: object) -> None:
    """Change fields of the open project's casting model and mark the project modified.

    The new casting model is validated, so its fields stay consistent (a parting plane
    needs a mold orientation).
    """
    loaded = window._loaded_project
    if loaded is None or loaded.project.casting_model is None:
        msg = "the open project has no casting model to change"
        raise RuntimeError(msg)
    reference = CastingModelRef.model_validate(
        {**loaded.project.casting_model.model_dump(), **update}
    )
    project = loaded.project.model_copy(
        update={"casting_model": reference, "modified_at": datetime.now(UTC)}
    )
    window._loaded_project = replace(loaded, project=project)
    selected = window.project_panel.selected_index
    window.project_panel.set_project(project, window._project_path)
    window.project_panel.select(selected, notify=False)
    window._set_modified(True)


# -- parting plane ---------------------------------------------------------------------


def parting_plane(window: "MainWindow") -> PartingPlane | None:
    """The parting plane of the open project's casting model, or ``None`` if not set."""
    loaded = window._loaded_project
    if loaded is None or loaded.project.casting_model is None:
        return None
    return loaded.project.casting_model.parting_plane


def parting_plane_range_m(window: "MainWindow") -> tuple[float, float] | None:
    """Return the lowest and highest offset of the model along the mold top, in meters.

    These are the offsets of the parting planes that touch the shown model from below
    and from above. ``None`` without a mold top or a shown model.
    """
    orientation, surface = window.mold_orientation, window._surface_mesh
    if orientation is None or surface is None:
        return None
    return model_range_along_m(surface.vertices_m, orientation.up)


def set_parting_plane(window: "MainWindow", offset_m: float | None) -> bool:
    """Place the flat parting plane at ``offset_m`` along the mold top, or remove it.

    The change is kept in the open project and marks it as modified until it is saved;
    the plane is drawn semi-transparent in the 3D view. Returns ``False`` without a
    project, casting model or mold top and while a background job runs.
    """
    # TODO(undercut-check, A): workflow step 3 has the program check the chosen parting
    # plane for undercuts. That geometry analysis belongs to partner A; run it here.
    loaded = window._loaded_project
    if loaded is None or window.mold_orientation is None or window.is_busy:
        return False
    plane = PartingPlane(offset_m=offset_m) if offset_m is not None else None
    if window.parting_plane != plane:
        _store_casting_model(window, parting_plane=plane)
        # An earlier message ("Project saved", "The parting plane was removed") is now untrue.
        window.statusBar().showMessage(window.status_text())
    window._update_actions()
    show_parting_plane(window)
    return True


def show_refreshed_mold(
    window: "MainWindow", shown: tuple[MoldOrientation | None, PartingPlane | None]
) -> None:
    """Draw the mold settings of the project the window holds now, instead of ``shown``.

    For a project read back or merged from its file, where another program (``mrf set-mold``)
    may have changed them. The view turns only for another mold top, and nothing is drawn
    again when both are the same as before.
    """
    if shown == (window.mold_orientation, window.parting_plane):
        return
    if window.parting_plane_actor is not None:
        # Drawn again below; hidden, the old plane does not count when the view is fitted.
        window.parting_plane_actor.SetVisibility(False)
    show_mold_top(window, turn_view=window.mold_orientation != shown[0])
    show_parting_plane(window)


def show_parting_plane(window: "MainWindow") -> None:
    """Draw the parting plane as a semi-transparent square over the model."""
    if window.plotter is None:
        return
    if window._parting_plane_actor is not None:
        window.plotter.remove_actor(window._parting_plane_actor, render=False)
        window._parting_plane_actor = None
    orientation, plane, surface = (
        window.mold_orientation,
        window.parting_plane,
        window._surface_mesh,
    )
    if orientation is not None and plane is not None and surface is not None:
        up = np.asarray(orientation.up, dtype=np.float64)
        center = surface.bounds_m.mean(axis=0)
        center += (plane.offset_m - float(center @ up)) * up  # onto the plane
        size_m = _PARTING_PLANE_SIZE_PER_DIAGONAL * surface.diagonal_m
        square = pv.Plane(center=center, direction=up, i_size=size_m, j_size=size_m)
        window._parting_plane_actor = window.plotter.add_mesh(
            square,
            color=_PARTING_PLANE_COLOR,
            opacity=_PARTING_PLANE_OPACITY,
            render=False,
            reset_camera=False,
        )
        # The square reaches beyond the model: without this, only the part of it within the
        # clipping range of the scene before is drawn (issue #1927). The camera does not move.
        window.plotter.renderer.ResetCameraClippingRange()
    window.plotter.render()


def show_mold_top(window: "MainWindow", *, turn_view: bool) -> None:
    """Draw the mold-top arrow above the model; with ``turn_view``, turn the camera."""
    if window.plotter is None:
        return
    if window._mold_top_actor is not None:
        window.plotter.remove_actor(window._mold_top_actor, render=False)
        window._mold_top_actor = None
    orientation, surface = window.mold_orientation, window._surface_mesh
    if orientation is None or surface is None:
        return
    up = np.asarray(orientation.up, dtype=np.float64)
    center = surface.bounds_m.mean(axis=0)
    # Distance from the center to the face of the bounding box that the arrow leaves.
    half_height_m = 0.5 * float(np.abs(up) @ surface.extent_m)
    arrow = pv.Arrow(
        start=center + half_height_m * up,
        direction=up,
        scale=_MOLD_TOP_ARROW_LENGTH_PER_DIAGONAL * surface.diagonal_m,
    )
    window._mold_top_actor = window.plotter.add_mesh(
        arrow, color=_MOLD_TOP_ARROW_COLOR, render=False, reset_camera=False
    )
    if turn_view:
        window.plotter.renderer.view_vector(oblique_view_vector(up), viewup=up, render=False)
    window.plotter.render()
