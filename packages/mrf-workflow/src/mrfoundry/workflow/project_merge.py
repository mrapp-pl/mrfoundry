"""Merge the analyses a program holds in memory into the ``.mrcast`` file on disk.

More than one program can add analyses to the same project file: the desktop app stores
each analysis when it finishes, and ``mrf analyze`` may run on the same file while the app
keeps it open. Before a program writes a project it held in memory, it reads the file again
and merges with :func:`merge_stored_analyses`, so an analysis stored by someone else is
never removed. The file on disk is the base; an analysis held in memory but missing from
the file is added back with its results file and its provenance step.
"""

from __future__ import annotations

from datetime import datetime

from mrfoundry.project import AnalysisRecord, CastingModelRef, LoadedProject, ProvenanceStep
from mrfoundry.workflow.distance_analysis import next_results_file

__all__ = ["ProjectMismatchError", "merge_stored_analyses"]


class ProjectMismatchError(ValueError):
    """The file on disk holds another casting model than the project held in memory."""


def merge_stored_analyses(on_disk: LoadedProject, held: LoadedProject) -> LoadedProject:
    """Return ``on_disk`` with the analyses that only ``held`` has added back.

    Args:
        on_disk: The project as just read from its file.
        held: The same project as a program held it in memory (read earlier).

    Every analysis of ``on_disk`` is kept. An analysis of ``held`` that ``on_disk`` lacks is
    added with its results file (renamed when ``on_disk`` already uses the name for other
    content) and with the provenance steps that only ``held`` has. Analyses and steps stay
    ordered by time, oldest first. When nothing is missing, ``on_disk`` is returned as is.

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
            if name in files and files[name] != content:
                renamed[name] = next_results_file(files)
                record = record.model_copy(update={"results_file": renamed[name]})
            files[record.results_file or name] = content
        added.append(record)
    if not added:
        return on_disk

    analyses = sorted([*disk_analyses, *added], key=lambda record: record.created_at)
    steps = list(on_disk.provenance.steps)
    for step in held.provenance.steps:
        if step not in steps:
            outputs = [renamed.get(output, output) for output in step.outputs]
            steps.append(step.model_copy(update={"outputs": outputs}))
    steps.sort(key=_step_time)
    project = on_disk.project.model_copy(
        update={
            "analyses": analyses,
            "modified_at": max(on_disk.project.modified_at, held.project.modified_at),
        }
    )
    versions = {**held.provenance.tool_versions, **on_disk.provenance.tool_versions}
    provenance = on_disk.provenance.model_copy(update={"steps": steps, "tool_versions": versions})
    return LoadedProject(project=project, provenance=provenance, files=files)


def _step_time(step: ProvenanceStep) -> datetime:
    return step.timestamp


def _check_same_model(on_disk: LoadedProject, held: LoadedProject) -> None:
    disk_model, held_model = on_disk.project.casting_model, held.project.casting_model
    if disk_model != held_model or _model_bytes(on_disk, disk_model) != _model_bytes(
        held, held_model
    ):
        msg = (
            f"the file holds another casting model than the open project "
            f"{held.project.name!r}; its analyses cannot be merged"
        )
        raise ProjectMismatchError(msg)


def _model_bytes(loaded: LoadedProject, model: CastingModelRef | None) -> bytes | None:
    return loaded.files.get(model.path) if model is not None else None
