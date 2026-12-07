"""Background thread that runs one job of the main window off the GUI thread.

The window runs its long operations, the distance-field analysis
(:mod:`mrfoundry.app.analysis_worker`) and the model import, project open, project save
and report export jobs below, through :class:`JobWorker`, one job at a time, so its event
loop keeps running. A job is a plain function without Qt: it gets its inputs as arguments
(bound with :func:`functools.partial`) plus a stage reporter, and returns its result. The
worker's signals are delivered to the GUI thread through queued connections, so a job must
not touch widgets; the window updates itself when the result or the error arrives.

The jobs that read a casting model get a :data:`RegistrySource` instead of the reader registry
and call it in the background thread: building the registry loads OCP, which takes about a
second (see :mod:`mrfoundry.app.model_readers`).

Cancelling a running job is not supported: the window waits for it when it closes.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QThread, Signal

from mrfoundry.app.report_export import write_project_report
from mrfoundry.geometry.model_readers import ModelImportError, ReaderRegistry
from mrfoundry.project import LoadedProject, ProjectFileError, load_project
from mrfoundry.project import save_project as write_project
from mrfoundry.workflow import (
    STAGE_MODEL_IMPORT,
    ImportResult,
    StageReporter,
    create_project_from_import,
    import_casting_model,
    import_casting_model_from_project,
    merge_stored_analyses,
)

__all__ = [
    "STAGE_PROJECT_FILE",
    "Job",
    "JobWorker",
    "OpenedProject",
    "RegistrySource",
    "create_project",
    "export_report",
    "import_model",
    "open_project",
    "save_project",
]

_log = logging.getLogger(__name__)

Job = Callable[[StageReporter], object]
"""A job of :class:`JobWorker`: takes the stage reporter, returns the result."""

RegistrySource = Callable[[], ReaderRegistry]
"""Returns the reader registry; called by a job, so in the background thread.

The window passes its ``mrfoundry.app.model_readers.ReaderRegistryProvider``.
"""

STAGE_PROJECT_FILE = "project_file"
"""Stage of :func:`create_project`: the model is imported, the project file is written."""


@dataclass(frozen=True, eq=False)
class OpenedProject:
    """A project read from its file, and its casting model imported again.

    Attributes:
        path: The ``.mrcast`` file.
        loaded: The project as read (or as just written).
        result: The import of the project's casting model.
    """

    path: Path
    loaded: LoadedProject
    result: ImportResult


def import_model(
    path: Path, source_unit: str | None, registry: RegistrySource, report_stage: StageReporter
) -> ImportResult:
    """Import a casting model through ``mrfoundry.workflow.import_casting_model``."""
    report_stage(STAGE_MODEL_IMPORT)
    return import_casting_model(path, source_unit, registry=registry())


def create_project(
    model: Path,
    source_unit: str | None,
    project: Path,
    registry: RegistrySource,
    report_stage: StageReporter,
    *,
    overwrite: bool = False,
) -> OpenedProject:
    """Import ``model`` and create the project ``project`` from it.

    An existing file is replaced only when ``overwrite`` is true; otherwise writing raises
    ``FileExistsError``. The stage is :data:`STAGE_MODEL_IMPORT` while the model is imported and
    :data:`STAGE_PROJECT_FILE` while the project is written and read back, so an error can be
    told apart by the last stage reported.
    """
    report_stage(STAGE_MODEL_IMPORT)
    result = import_casting_model(model, source_unit, registry=registry())
    report_stage(STAGE_PROJECT_FILE)
    create_project_from_import(result, project, overwrite=overwrite)
    return OpenedProject(path=project, loaded=load_project(project), result=result)


def open_project(
    path: Path, registry: RegistrySource, report_stage: StageReporter
) -> OpenedProject:
    """Read the project ``path`` and import its stored casting model again (as ``mrf info``)."""
    report_stage(STAGE_PROJECT_FILE)
    loaded = load_project(path)
    return OpenedProject(
        path=path, loaded=loaded, result=import_casting_model_from_project(loaded, registry())
    )


def save_project(path: Path, held: LoadedProject, report_stage: StageReporter) -> LoadedProject:
    """Write the project the window holds to ``path``; return the project as written.

    An existing file is read again first and merged with
    ``mrfoundry.workflow.merge_stored_analyses``, so analyses another program stored in it
    are kept.
    """
    report_stage(STAGE_PROJECT_FILE)
    loaded = merge_stored_analyses(load_project(path), held) if path.exists() else held
    write_project(loaded.project, path, loaded.files, provenance=loaded.provenance)
    return loaded


def export_report(project: Path, output: Path, report_stage: StageReporter) -> Path:
    """Write the HTML report of the project file ``project`` to ``output`` (replacing it).

    Always HTML, whatever the suffix: a PDF must not be rendered in this background thread.
    """
    report_stage(STAGE_PROJECT_FILE)
    write_project_report(project, output, overwrite=True, fmt="html")
    return output


class JobWorker(QThread):
    """Run one job in a background thread."""

    stage_changed = Signal(str)
    """The job entered a new stage (a ``STAGE_*`` key)."""
    succeeded = Signal(object)
    """The job finished; the argument is its result."""
    failed = Signal(object)
    """The job failed; the argument is the exception (its message is English).

    The window shows ``mrfoundry.app.error_texts.describe_error`` of it and logs the detail.
    """

    def __init__(self, job: Job) -> None:
        super().__init__()
        self._job = job

    def run(self) -> None:
        try:
            result = self._job(self.stage_changed.emit)
        except (
            OSError,
            ValueError,
            RuntimeError,
            MemoryError,
            KeyError,
            ModelImportError,
            ProjectFileError,
        ) as error:
            self.failed.emit(error)
            return
        except Exception as error:
            # Anything else must not escape QThread.run: the window would never learn that
            # the job ended, and a windowed build would show no traceback.
            _log.exception("background job failed unexpectedly")
            self.failed.emit(error)
            return
        self.succeeded.emit(result)
