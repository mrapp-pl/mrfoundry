"""Display of the model in the 3D view (View menu): wireframe, outline and stereo.

A block of :mod:`mrfoundry.app.main_window` in its own module, following the pattern set by
:mod:`mrfoundry.app.main_window_camera`: module-level functions that take the window as their
first argument, ``MainWindow`` imported only for type checking, and translated texts in the
``MainWindow`` context as literal ``QCoreApplication.translate("MainWindow", "...")`` calls.

The three actions are checkable. The view itself holds the state (the representation of the model
actor, the outline actor and the stereo mode of the render window); a check mark is always read
back from it (:func:`update_display_actions`), so the two cannot differ. Another model gets the
display of the one before it (:func:`model_display`, :func:`apply_model_display`); stereo belongs
to the render window, so it stays as it is.

The keys come from :data:`~mrfoundry.app.shortcuts.WINDOW_SHORTCUTS`.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

import pyvista as pv
from PySide6.QtCore import QCoreApplication
from PySide6.QtGui import QAction

if TYPE_CHECKING:
    from mrfoundry.app.main_window import MainWindow

_OUTLINE_COLOR: Final = "red"
"""The color of the outline that the pick key of VTK draws."""


@dataclass(frozen=True)
class ModelDisplay:
    """How the model is drawn: as a wireframe or a surface, with or without its outline."""

    wireframe: bool = False
    outline: bool = False


def model_display(window: "MainWindow") -> ModelDisplay:
    """Return how the 3D view draws the model now; the default without a shown model."""
    actor = window._model_actor
    if actor is None:
        return ModelDisplay()
    return ModelDisplay(
        wireframe=actor.GetProperty().GetRepresentationAsString() == "Wireframe",
        outline=window._outline_actor is not None,
    )


def apply_model_display(window: "MainWindow", display: ModelDisplay) -> None:
    """Draw the shown model as ``display`` says, without rendering; nothing without a model."""
    if window.plotter is None or window._model_actor is None:
        return
    model_property = window._model_actor.GetProperty()
    if display.wireframe:
        model_property.SetRepresentationToWireframe()
    else:
        model_property.SetRepresentationToSurface()
    if window._outline_actor is not None:
        window.plotter.remove_actor(window._outline_actor, render=False)
        window._outline_actor = None
    if display.outline:
        window._outline_actor = window.plotter.add_mesh(
            pv.Box(window._model_actor.GetBounds()).outline(),
            color=_OUTLINE_COLOR,
            lighting=False,
            pickable=False,
            render=False,
            reset_camera=False,
        )


def is_stereo(window: "MainWindow") -> bool:
    """Whether the 3D view is drawn in stereo."""
    render_window = window.plotter.render_window if window.plotter is not None else None
    return render_window is not None and bool(render_window.GetStereoRender())


def set_wireframe(window: "MainWindow", wireframe: bool) -> None:
    """Draw the model as a wireframe, or as a surface again."""
    _set_model_display(window, ModelDisplay(wireframe, model_display(window).outline))


def set_outline(window: "MainWindow", outline: bool) -> None:
    """Draw the box around the model, or remove it."""
    _set_model_display(window, ModelDisplay(model_display(window).wireframe, outline))


def _set_model_display(window: "MainWindow", display: ModelDisplay) -> None:
    apply_model_display(window, display)
    if window.plotter is not None:
        window.plotter.render()
    update_display_actions(window)


def set_stereo(window: "MainWindow", stereo: bool) -> None:
    """Draw the 3D view in red/blue stereo, or normally again; nothing without a shown model."""
    if window.plotter is not None and window.has_shown_model:
        render_window = window.plotter.render_window
        if render_window is not None:
            render_window.SetStereoTypeToRedBlue()
            render_window.SetStereoRender(stereo)
            window.plotter.render()
    update_display_actions(window)


# -- the View menu -----------------------------------------------------------------------


def add_display_actions(window: "MainWindow") -> dict[str, QAction]:
    """Add the display actions to the View menu and return them by name.

    Each action is also set as the window attribute of that name, where the shortcut table
    (:data:`~mrfoundry.app.shortcuts.WINDOW_SHORTCUTS`) looks it up.
    """
    setters: dict[str, Callable[[MainWindow, bool], None]] = {
        "wireframe_action": set_wireframe,
        "outline_action": set_outline,
        "stereo_action": set_stereo,
    }
    actions: dict[str, QAction] = {}
    for name, setter in setters.items():
        action = QAction(window)
        action.setCheckable(True)
        action.setAutoRepeat(False)  # a held key switches once and does not flicker
        # Not a partial: PySide would call it without the checked state.
        action.triggered.connect(lambda checked, setter=setter: setter(window, checked))
        setattr(window, name, action)
        window.view_menu.addAction(action)
        actions[name] = action
    return actions


def update_display_actions(window: "MainWindow") -> None:
    """Enable the display actions with a shown model and check them as the view is drawn."""
    display = model_display(window)
    for name, checked in (
        ("wireframe_action", display.wireframe),
        ("outline_action", display.outline),
        ("stereo_action", is_stereo(window)),
    ):
        window.display_actions[name].setEnabled(window.has_shown_model)
        window.display_actions[name].setChecked(checked)


def retranslate_display_actions(window: "MainWindow") -> None:
    """Set the texts of the display actions in the current language."""
    texts = {
        "wireframe_action": (
            QCoreApplication.translate("MainWindow", "&Transparent model (wireframe)"),
            QCoreApplication.translate(
                "MainWindow", "Draw the model as a wireframe that you can see through"
            ),
        ),
        "outline_action": (
            QCoreApplication.translate("MainWindow", "Show &outline"),
            QCoreApplication.translate("MainWindow", "Draw the edges of the box around the model"),
        ),
        "stereo_action": (
            QCoreApplication.translate("MainWindow", "Stereo re&d/blue"),
            QCoreApplication.translate(
                "MainWindow", "Draw the 3D view in stereo for red and blue glasses"
            ),
        ),
    }
    for name, (text, status_tip) in texts.items():
        window.display_actions[name].setText(text)
        window.display_actions[name].setStatusTip(status_tip)
