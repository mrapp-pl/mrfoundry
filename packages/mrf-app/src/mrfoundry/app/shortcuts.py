"""The keyboard shortcuts of the main window, in one table.

:data:`WINDOW_SHORTCUTS` maps the attribute name of each window action that has a shortcut
to the platform's standard key (a ``QKeySequence.StandardKey`` member, named as text) and,
where Qt defines no such key on some platform, a fallback. An action that has no standard
key at all, or whose standard key the app does not use (Zoom in and Zoom out: Ctrl++ and
Ctrl+-), gets a custom key: an entry with only a fallback, bound on every platform. The window
sets every shortcut from this table (:func:`key_sequences`), so the list of the
shortcuts and new shortcuts have one place to look at.

Help > Keyboard shortcuts lists the table (:mod:`mrfoundry.app.shortcuts_dialog`) with each
action's menu text without its keyboard mnemonic (:func:`without_mnemonic`).

The module does not import Qt at import time: :func:`key_sequences` imports it when called,
so the table, :func:`shared_keys` and :func:`without_mnemonic` can be used without a GUI.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from PySide6.QtGui import QKeySequence


@dataclass(frozen=True)
class Shortcut:
    """The keys of one window action.

    ``standard_key`` names a ``QKeySequence.StandardKey`` member. ``fallback`` is a key in
    Qt's portable text form, used where the platform has no binding for the standard key.
    ``all_bindings`` says whether the action gets every key the platform binds to the
    standard key (as ``QAction.setShortcuts``) or only the first one (as
    ``QAction.setShortcut`` with a standard key does).

    Without a standard key (``standard_key=None``) the action has a custom key: the
    ``fallback``, on every platform. An entry with neither, with an empty fallback, or with
    ``all_bindings`` but no standard key is rejected (``ValueError``).

    ``view_3d_only`` limits the keys to the 3D view: they act only while it has the focus, so
    they may be keys that Qt uses elsewhere, such as the arrow keys of a text field.
    """

    standard_key: str | None = None
    fallback: str | None = None
    all_bindings: bool = False
    view_3d_only: bool = False

    def __post_init__(self) -> None:
        if self.standard_key is None and self.fallback is None:
            raise ValueError("a shortcut needs a standard key, a fallback key or both")
        if self.fallback == "":
            raise ValueError("a fallback key must not be empty")
        if self.standard_key is None and self.all_bindings:
            raise ValueError("all_bindings needs a standard key")

    @property
    def custom_key(self) -> str | None:
        """Return the key that is bound on every platform: the fallback of an entry without
        a standard key, else ``None``."""
        return self.fallback if self.standard_key is None else None


WINDOW_SHORTCUTS: Final[Mapping[str, Shortcut]] = MappingProxyType(
    {
        "new_project_action": Shortcut("New"),
        "open_project_action": Shortcut("Open"),
        "save_project_action": Shortcut("Save"),
        # Qt defines no standard Save As key on Windows, so there the common Ctrl+Shift+S
        # is used.
        "save_project_as_action": Shortcut("SaveAs", fallback="Ctrl+Shift+S", all_bindings=True),
        # Custom keys (issue #1349): Qt has no standard key for these actions. Export report
        # has none: Ctrl+E, asked for in the issue, is the standard MoveToEndOfLine key of
        # Qt's X11 key scheme (Linux desktops).
        "export_step_action": Shortcut(fallback="Ctrl+Shift+E"),
        "open_model_action": Shortcut(fallback="Ctrl+Shift+O"),
        # Qt defines no standard Quit key on Windows, so there the common Ctrl+Q is used.
        "quit_action": Shortcut("Quit", fallback="Ctrl+Q", all_bindings=True),
        # Analyze has no key: F5, asked for in issue #1349, is Qt's standard Refresh key.
        "find_hot_spots_action": Shortcut(fallback="Shift+F5"),
        "reset_view_action": Shortcut(fallback="Ctrl+0"),
        # The standard views and the camera moves (issue #1773).
        "front_view_action": Shortcut(fallback="Ctrl+1"),
        "back_view_action": Shortcut(fallback="Ctrl+2"),
        "left_view_action": Shortcut(fallback="Ctrl+3"),
        "right_view_action": Shortcut(fallback="Ctrl+4"),
        "top_view_action": Shortcut(fallback="Ctrl+5"),
        "bottom_view_action": Shortcut(fallback="Ctrl+6"),
        "isometric_view_action": Shortcut(fallback="Ctrl+7"),
        # Keys of text fields and lists too, so they act only in the focused 3D view.
        "rotate_left_15_action": Shortcut(fallback="Left", view_3d_only=True),
        "rotate_right_15_action": Shortcut(fallback="Right", view_3d_only=True),
        "rotate_up_15_action": Shortcut(fallback="Up", view_3d_only=True),
        "rotate_down_15_action": Shortcut(fallback="Down", view_3d_only=True),
        "rotate_left_90_action": Shortcut(fallback="Shift+Left", view_3d_only=True),
        "rotate_right_90_action": Shortcut(fallback="Shift+Right", view_3d_only=True),
        "rotate_up_90_action": Shortcut(fallback="Shift+Up", view_3d_only=True),
        "rotate_down_90_action": Shortcut(fallback="Shift+Down", view_3d_only=True),
        "pan_left_action": Shortcut(fallback="Ctrl+Left", view_3d_only=True),
        "pan_right_action": Shortcut(fallback="Ctrl+Right", view_3d_only=True),
        "pan_up_action": Shortcut(fallback="Ctrl+Up", view_3d_only=True),
        "pan_down_action": Shortcut(fallback="Ctrl+Down", view_3d_only=True),
        "zoom_in_action": Shortcut(fallback="+", view_3d_only=True),
        "zoom_out_action": Shortcut(fallback="-", view_3d_only=True),
        # The effects of default keys of the 3D library that came back as actions (issue #1911).
        "wireframe_action": Shortcut(fallback="Ctrl+Shift+W"),
        "outline_action": Shortcut(fallback="Ctrl+Shift+B"),
        "stereo_action": Shortcut(fallback="Ctrl+Shift+3"),
        "zoom_to_point_action": Shortcut(fallback="F", view_3d_only=True),
        "user_guide_action": Shortcut("HelpContents"),
        "keyboard_shortcuts_action": Shortcut(fallback="Ctrl+F1"),
    }
)
"""Window action attribute name -> its keys, in the order of the window's menus."""


def key_sequences(shortcut: Shortcut) -> list[QKeySequence]:
    """Return the keys of ``shortcut`` on this platform; needs a ``QGuiApplication``.

    The standard key's bindings (all of them or the first, see :class:`Shortcut`), or the
    fallback where the platform has none, or no key at all. An entry without a standard key
    gets its custom key (the fallback) on every platform.
    """
    from PySide6.QtGui import QKeySequence

    if shortcut.standard_key is None:
        return [QKeySequence(shortcut.fallback)] if shortcut.fallback is not None else []
    standard = getattr(QKeySequence.StandardKey, shortcut.standard_key)
    if shortcut.all_bindings:
        keys = QKeySequence.keyBindings(standard)
    else:
        first = QKeySequence(standard)
        keys = [] if first.isEmpty() else [first]
    if keys:
        return keys
    return [QKeySequence(shortcut.fallback)] if shortcut.fallback is not None else []


def shared_keys(keys_by_action: Mapping[str, Sequence[str]]) -> dict[str, list[str]]:
    """Return each key that more than one action uses, with those actions in table order.

    ``keys_by_action`` maps an action name to its keys as text, e.g. from
    :func:`key_sequences` in ``QKeySequence.SequenceFormat.PortableText``.
    """
    actions_by_key: dict[str, list[str]] = {}
    for action, keys in keys_by_action.items():
        for key in dict.fromkeys(keys):
            actions_by_key.setdefault(key, []).append(action)
    return {key: actions for key, actions in actions_by_key.items() if len(actions) > 1}


def without_mnemonic(text: str) -> str:
    """Return the menu text ``text`` without its ``&`` keyboard mnemonic.

    As Qt draws it: ``&`` before a character marks the mnemonic and is dropped, and ``&&``
    is a literal ``&``; a trailing ``&`` is dropped.
    """
    parts: list[str] = []
    index = 0
    while index < len(text):
        char = text[index]
        if char == "&":
            index += 1
            if index < len(text) and text[index] == "&":
                parts.append("&")
                index += 1
            continue
        parts.append(char)
        index += 1
    return "".join(parts)
