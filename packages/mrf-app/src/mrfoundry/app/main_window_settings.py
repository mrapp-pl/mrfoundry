"""Texts about project settings that another program changed in the open project file.

The settings are those of :class:`mrfoundry.workflow.ProjectSetting`: the mold top with the
parting plane, the alloy and the project name. A block of :mod:`mrfoundry.app.main_window` in its
own module, following the pattern set by :mod:`mrfoundry.app.main_window_report`. It imports no
other module of the window, so :mod:`mrfoundry.app.main_window_analysis`,
:mod:`mrfoundry.app.main_window_project` and :mod:`mrfoundry.app.main_window_save_as` can all use
it.
"""

import logging
from collections.abc import Collection
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Final

from PySide6.QtCore import QCoreApplication, Qt
from PySide6.QtWidgets import QMessageBox

from mrfoundry.app.number_text import localize_number
from mrfoundry.app.parting_range import parting_height_text
from mrfoundry.app.project_panel import mold_top_label
from mrfoundry.core.units import format_significant, m_to_mm
from mrfoundry.project import LoadedProject, Project
from mrfoundry.workflow import MoldSetting, ProjectSetting, SettingConflict, SettingValue

if TYPE_CHECKING:
    from mrfoundry.app.main_window import MainWindow

_log = logging.getLogger(__name__)


@dataclass(frozen=True)
class SettingChange:
    """A setting whose value in the window was replaced by the one of the file."""

    setting: ProjectSetting
    before: SettingValue
    """The value the window held."""
    now: SettingValue
    """The value of the file, which the window holds now."""


def changed_settings(
    held: LoadedProject | None, loaded: LoadedProject
) -> tuple[SettingChange, ...]:
    """Return the settings in which ``loaded`` differs from ``held``, the project before it."""
    if held is None:
        return ()
    changes = (
        SettingChange(
            setting, _setting_value(held.project, setting), _setting_value(loaded.project, setting)
        )
        for setting in ProjectSetting
    )
    return tuple(change for change in changes if change.before != change.now)


def _setting_value(project: Project, setting: ProjectSetting) -> SettingValue:
    match setting:
        case ProjectSetting.MOLD:
            model = project.casting_model
            if model is None:
                return MoldSetting()
            return MoldSetting(model.mold_orientation, model.parting_plane)
        case ProjectSetting.ALLOY:
            return project.alloy_id
        case ProjectSetting.NAME:
            return project.name


def tell_settings_changed(
    window: "MainWindow", path: Path, changes: Collection[SettingChange]
) -> None:
    """Say that the window took over ``changes`` from the project file ``path``."""
    box = QMessageBox(
        QMessageBox.Icon.Warning,
        QCoreApplication.translate("MainWindow", "Project settings changed"),
        settings_changed_text(window, path, changes),
        QMessageBox.StandardButton.Ok,
        window,
    )
    # A project name, alloy id or file name may contain "<": never read it as rich text.
    box.setTextFormat(Qt.TextFormat.PlainText)
    box.exec()
    box.deleteLater()


def settings_changed_text(
    window: "MainWindow", path: Path, changes: Collection[SettingChange]
) -> str:
    """Name ``changes`` with their old and new values, and write the settings to the log."""
    _log.warning(
        "another program changed settings in %s, the window took them over: %s",
        path.name,
        ", ".join(change.setting.value for change in changes),
    )
    parts = [
        QCoreApplication.translate(
            "MainWindow",
            "Another program changed the project file {name} while it was open here. The window "
            "now uses the settings of the file:",
        ).format(name=path.name)
    ]
    for change in changes:
        before, now = _value_texts(window, change.before, change.now)
        parts.append(
            QCoreApplication.translate(
                "MainWindow", "{setting}\n- before: {before}\n- now: {now}"
            ).format(setting=_setting_name(change.setting), before=before, now=now)
        )
    if any(_can_be_set_again(change) for change in changes):
        parts.append(
            QCoreApplication.translate(
                "MainWindow",
                "To go back to the earlier mold top, parting plane or alloy, set it again in this "
                "window and save the project.",
            )
        )
    return "\n\n".join(parts)


def _can_be_set_again(change: SettingChange) -> bool:
    """Whether the window has a command that brings back the earlier value of ``change``.

    It has none that changes the project name, or that clears a mold top or an alloy.
    """
    return change.setting is not ProjectSetting.NAME and change.before not in (None, MoldSetting())


def conflict_text(window: "MainWindow", conflict: SettingConflict) -> str:
    """Name the setting of ``conflict`` and give its value in the window and in the file."""
    held, on_disk = _value_texts(window, conflict.held, conflict.on_disk)
    return QCoreApplication.translate(
        "MainWindow", "{setting}\n- in this window: {window}\n- in the file: {file}"
    ).format(setting=_setting_name(conflict.setting), window=held, file=on_disk)


def _setting_name(setting: ProjectSetting) -> str:
    match setting:
        case ProjectSetting.MOLD:
            return QCoreApplication.translate("MainWindow", "Mold top and parting plane")
        case ProjectSetting.ALLOY:
            return QCoreApplication.translate("MainWindow", "Alloy")
        case ProjectSetting.NAME:
            return QCoreApplication.translate("MainWindow", "Project name")


def _value_texts(
    window: "MainWindow", first: SettingValue, second: SettingValue
) -> tuple[str, str]:
    """Return the texts of two values of a setting; equal ones are told apart by all digits."""
    texts = _setting_text(window, first), _setting_text(window, second)
    if texts[0] != texts[1]:
        return texts
    # Heights that differ by less than the panels show.
    return (
        _setting_text(window, first, all_digits=True),
        _setting_text(window, second, all_digits=True),
    )


_ALL_DIGITS: Final = 15
"""Significant digits of a height that every float keeps (``sys.float_info.dig``)."""


def _setting_text(window: "MainWindow", value: SettingValue, *, all_digits: bool = False) -> str:
    """Return ``value`` as the panels show it, or its height with ``all_digits``."""
    if isinstance(value, MoldSetting) and value.orientation is not None:
        direction = mold_top_label(value.orientation, window.decimal_point())
        if value.parting_plane is None:
            return QCoreApplication.translate(
                "MainWindow", "mold top {direction}, no parting plane"
            ).format(direction=direction)
        offset_m, decimal_point = value.parting_plane.offset_m, window.decimal_point()
        height = (
            format_significant(m_to_mm(offset_m), _ALL_DIGITS)
            if all_digits
            else parting_height_text(offset_m)
        )
        return QCoreApplication.translate(
            "MainWindow", "mold top {direction}, parting plane at {offset} mm"
        ).format(direction=direction, offset=localize_number(height, decimal_point))
    if isinstance(value, str) and value.strip():
        return value
    return QCoreApplication.translate("MainWindow", "not set")
