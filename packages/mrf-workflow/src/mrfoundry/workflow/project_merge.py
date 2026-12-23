"""Merge the analyses a program holds in memory into the ``.mrcast`` file on disk.

More than one program can add analyses to the same project file: the desktop app stores
each analysis when it finishes, and ``mrf analyze`` may run on the same file while the app
keeps it open. Before a program writes a project it held in memory, it reads the file again
and merges with :func:`merge_stored_analyses`, so an analysis stored by someone else is
never removed. Every analysis in the file is kept, and an analysis held in memory but missing
from the file is added back with its results file and its provenance step.

The settings of the project (:class:`ProjectSetting`) can be changed in the file as well, for
example by ``mrf set-mold`` or ``mrf set-alloy``. A program that keeps the project as it last
read or wrote it passes it as ``base``. Then a setting that only the file changed since is kept,
one that only the program changed is saved, and one that both changed to different values raises
:class:`SettingConflictError` until the user has accepted to replace the values of the file.
Without ``base`` nothing tells an edited setting from an old one, so every setting is taken from
the project held in memory. All other fields always come from there.

The casting model is identified by :data:`MODEL_IDENTITY_FIELDS` and the bytes of the model
file, not by the whole :class:`~mrfoundry.project.CastingModelRef`, so that fields the user
edits in the program do not make the same model look like another one.
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from mrfoundry.project import (
    AnalysisRecord,
    CastingModelRef,
    LoadedProject,
    MoldOrientation,
    PartingPlane,
    Project,
    ProvenanceStep,
)
from mrfoundry.workflow.distance_analysis import next_results_file

__all__ = [
    "MODEL_IDENTITY_FIELDS",
    "MoldSetting",
    "ProjectMismatchError",
    "ProjectSetting",
    "SettingConflict",
    "SettingConflictError",
    "SettingValue",
    "check_same_model",
    "merge_stored_analyses",
]

MODEL_IDENTITY_FIELDS: frozenset[str] = frozenset({"path", "original_units", "scale_to_m"})
"""Fields of the casting model reference that, with the model file bytes, identify the model."""


class ProjectMismatchError(ValueError):
    """The file on disk holds another casting model than the project held in memory."""


class ProjectSetting(StrEnum):
    """A setting of a project that both a program and the file can change."""

    MOLD = "mold"
    """Mold top and parting plane: one setting, as the plane is measured along the mold top."""
    ALLOY = "alloy"
    NAME = "name"


@dataclass(frozen=True)
class MoldSetting:
    """The value of :attr:`ProjectSetting.MOLD`."""

    orientation: MoldOrientation | None = None
    parting_plane: PartingPlane | None = None


SettingValue = MoldSetting | str | None
"""The value of a :class:`ProjectSetting`: ``None`` for no alloy."""


@dataclass(frozen=True)
class SettingConflict:
    """A setting changed both in the program and in the file, to different values."""

    setting: ProjectSetting
    held: SettingValue
    """The value in the project held in memory."""
    on_disk: SettingValue
    """The value in the file."""


class SettingConflictError(ValueError):
    """Saving would replace settings that were changed in the file meanwhile."""

    def __init__(self, conflicts: tuple[SettingConflict, ...]) -> None:
        names = ", ".join(conflict.setting.value for conflict in conflicts)
        super().__init__(f"changed in the file and in the program, to different values: {names}")
        self.conflicts = conflicts


def merge_stored_analyses(
    on_disk: LoadedProject,
    held: LoadedProject,
    base: LoadedProject | None = None,
    *,
    accepted: Collection[SettingConflict] = (),
) -> LoadedProject:
    """Return ``held`` with every analysis of ``on_disk`` and the settings changed there kept.

    Args:
        on_disk: The project as just read from its file.
        held: The same project as a program held it in memory (read earlier).
        base: The project as the program last read it from the file or wrote it, before the
            changes in ``held``. ``None`` takes every setting from ``held``.
        accepted: Conflicts the user has seen and decided for ``held``. A conflict that is not
            among them (also the same setting with another value) still raises.

    Every analysis of ``on_disk`` is kept. An analysis of ``held`` that ``on_disk`` lacks is
    added with its results file (renamed when ``on_disk`` already uses the name for other
    content) and with the provenance steps that only ``held`` has. An analysis of ``held``
    that ``on_disk`` already stores under another results file name with the same bytes
    (because an earlier merge renamed it) is not added again, so merging the same ``held``
    twice gives the same project as merging it once. Analyses and steps stay
    ordered by time, oldest first. A setting (:class:`ProjectSetting`) that differs between
    ``base`` and ``on_disk`` but not between ``base`` and ``held`` comes from ``on_disk``. All
    other project fields come from ``held``; files only ``held`` has are added, except a results
    file the merge stores under another name, and files of ``on_disk`` are kept.
    The provenance ``tool_versions`` of both are kept; for a tool that both record, the
    version of ``held`` wins, as when a step is recorded: the program that holds ``held``
    computed its results and asks to save it.

    Raises:
        ProjectMismatchError: The casting model of the two differs (another project was
            written to the file), so their analyses cannot be merged.
        SettingConflictError: ``held`` and ``on_disk`` changed the same setting of ``base`` to
            different values, and the conflict is not in ``accepted``.
    """
    _check_same_model(on_disk, held)
    merged = held.project if base is None else _merge_settings(on_disk, held, base, accepted)
    disk_analyses = list(on_disk.project.analyses)
    files = dict(on_disk.files)
    renamed: dict[str, str] = {}
    added: list[AnalysisRecord] = []
    for record in held.project.analyses:
        if record in disk_analyses:
            continue
        name = record.results_file
        if name is not None:
            content = held.files[name]
            stored_name = _stored_results_file(record, content, on_disk)
            if stored_name is not None:
                renamed[name] = stored_name
                continue
            if name in files and files[name] != content:
                renamed[name] = next_results_file(files)
                record = record.model_copy(update={"results_file": renamed[name]})
            files[record.results_file or name] = content
        added.append(record)
    for name, content in held.files.items():
        if name in renamed:
            # ``files`` holds this content under ``renamed[name]``; keeping it under its old
            # name too would leave a results file no analysis refers to.
            continue
        files.setdefault(name, content)

    analyses = sorted([*disk_analyses, *added], key=lambda record: record.created_at)
    steps = list(on_disk.provenance.steps)
    for step in held.provenance.steps:
        outputs = [renamed.get(output, output) for output in step.outputs]
        step = step.model_copy(update={"outputs": outputs})
        if step not in steps:
            steps.append(step)
    steps.sort(key=_step_time)
    project = merged.model_copy(
        update={
            "analyses": analyses,
            "modified_at": max(on_disk.project.modified_at, held.project.modified_at),
        }
    )
    # The held side wins for a tool both record, as when a step is recorded.
    versions = {**on_disk.provenance.tool_versions, **held.provenance.tool_versions}
    provenance = on_disk.provenance.model_copy(update={"steps": steps, "tool_versions": versions})
    return LoadedProject(project=project, provenance=provenance, files=files)


def _merge_settings(
    on_disk: LoadedProject,
    held: LoadedProject,
    base: LoadedProject,
    accepted: Collection[SettingConflict],
) -> Project:
    """Return the project of ``held`` with the settings that only ``on_disk`` changed."""
    project = held.project
    conflicts: list[SettingConflict] = []
    for setting in ProjectSetting:
        before = _setting_value(base.project, setting)
        ours = _setting_value(held.project, setting)
        theirs = _setting_value(on_disk.project, setting)
        if theirs in (before, ours):
            continue
        if ours == before:
            project = _with_setting_of(project, on_disk.project, setting)
        else:
            conflicts.append(SettingConflict(setting, held=ours, on_disk=theirs))
    if any(conflict not in accepted for conflict in conflicts):
        raise SettingConflictError(tuple(conflicts))
    return project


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


def _with_setting_of(project: Project, source: Project, setting: ProjectSetting) -> Project:
    """Return ``project`` with the value ``setting`` has in ``source`` (the same model)."""
    match setting:
        case ProjectSetting.MOLD:
            ours, theirs = project.casting_model, source.casting_model
            if ours is None or theirs is None:  # both, as the models are the same
                return project
            model = ours.model_copy(
                update={
                    "mold_orientation": theirs.mold_orientation,
                    "parting_plane": theirs.parting_plane,
                }
            )
            return project.model_copy(update={"casting_model": model})
        case ProjectSetting.ALLOY:
            return project.model_copy(update={"alloy_id": source.alloy_id})
        case ProjectSetting.NAME:
            return project.model_copy(update={"name": source.name})


def _stored_results_file(
    record: AnalysisRecord, content: bytes, on_disk: LoadedProject
) -> str | None:
    """Return the results file under which ``on_disk`` already stores ``record``, if any.

    The stored analysis must equal ``record`` except for the results file name, and its
    results file must hold the same bytes as ``content``.
    """
    for stored in on_disk.project.analyses:
        stored_name = stored.results_file
        if (
            stored_name is not None
            and stored.model_copy(update={"results_file": record.results_file}) == record
            and on_disk.files.get(stored_name) == content
        ):
            return stored_name
    return None


def _step_time(step: ProvenanceStep) -> datetime:
    return step.timestamp


def check_same_model(on_disk: LoadedProject, held: LoadedProject) -> None:
    """Raise :class:`ProjectMismatchError` unless both projects hold the same casting model.

    The condition is the one :func:`merge_stored_analyses` applies before it merges.
    """
    _check_same_model(on_disk, held)


def _check_same_model(on_disk: LoadedProject, held: LoadedProject) -> None:
    disk_model, held_model = on_disk.project.casting_model, held.project.casting_model
    if _model_identity(disk_model) != _model_identity(held_model) or _model_bytes(
        on_disk, disk_model
    ) != _model_bytes(held, held_model):
        msg = (
            f"the file holds another casting model than the open project "
            f"{held.project.name!r}; its analyses cannot be merged"
        )
        raise ProjectMismatchError(msg)


def _model_identity(model: CastingModelRef | None) -> dict[str, object] | None:
    return model.model_dump(include=set(MODEL_IDENTITY_FIELDS)) if model is not None else None


def _model_bytes(loaded: LoadedProject, model: CastingModelRef | None) -> bytes | None:
    return loaded.files.get(model.path) if model is not None else None
