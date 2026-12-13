"""Merge the analyses a program holds in memory into the ``.mrcast`` file on disk.

More than one program can add analyses to the same project file: the desktop app stores
each analysis when it finishes, and ``mrf analyze`` may run on the same file while the app
keeps it open. Before a program writes a project it held in memory, it reads the file again
and merges with :func:`merge_stored_analyses`, so an analysis stored by someone else is
never removed. Every analysis in the file is kept, and an analysis held in memory but missing
from the file is added back with its results file and its provenance step. Everything else
the user can change in the program (for example settings stored with the casting model) is
taken from the project held in memory, because that is what the user asked to save.

The casting model is identified by :data:`MODEL_IDENTITY_FIELDS` and the bytes of the model
file, not by the whole :class:`~mrfoundry.project.CastingModelRef`, so that fields the user
edits in the program do not make the same model look like another one.
"""

from __future__ import annotations

from datetime import datetime

from mrfoundry.project import AnalysisRecord, CastingModelRef, LoadedProject, ProvenanceStep
from mrfoundry.workflow.distance_analysis import next_results_file

__all__ = [
    "MODEL_IDENTITY_FIELDS",
    "ProjectMismatchError",
    "check_same_model",
    "merge_stored_analyses",
]

MODEL_IDENTITY_FIELDS: frozenset[str] = frozenset({"path", "original_units", "scale_to_m"})
"""Fields of the casting model reference that, with the model file bytes, identify the model."""


class ProjectMismatchError(ValueError):
    """The file on disk holds another casting model than the project held in memory."""


def merge_stored_analyses(on_disk: LoadedProject, held: LoadedProject) -> LoadedProject:
    """Return ``held`` with every analysis of ``on_disk`` kept.

    Args:
        on_disk: The project as just read from its file.
        held: The same project as a program held it in memory (read earlier).

    Every analysis of ``on_disk`` is kept. An analysis of ``held`` that ``on_disk`` lacks is
    added with its results file (renamed when ``on_disk`` already uses the name for other
    content) and with the provenance steps that only ``held`` has. An analysis of ``held``
    that ``on_disk`` already stores under another results file name with the same bytes
    (because an earlier merge renamed it) is not added again, so merging the same ``held``
    twice gives the same project as merging it once. Analyses and steps stay
    ordered by time, oldest first. All other project fields, including the casting model
    reference with any settings the user changed, come from ``held``; files only ``held``
    has are added, except a results file the merge stores under another name, and files of
    ``on_disk`` are kept.
    The provenance ``tool_versions`` of both are kept; for a tool that both record, the
    version of ``held`` wins, as when a step is recorded: the program that holds ``held``
    computed its results and asks to save it.

    Raises:
        ProjectMismatchError: The casting model of the two differs (another project was
            written to the file), so their analyses cannot be merged.
    """
    _check_same_model(on_disk, held)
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
    project = held.project.model_copy(
        update={
            "analyses": analyses,
            "modified_at": max(on_disk.project.modified_at, held.project.modified_at),
        }
    )
    # The held side wins for a tool both record, as when a step is recorded.
    versions = {**on_disk.provenance.tool_versions, **held.provenance.tool_versions}
    provenance = on_disk.provenance.model_copy(update={"steps": steps, "tool_versions": versions})
    return LoadedProject(project=project, provenance=provenance, files=files)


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
