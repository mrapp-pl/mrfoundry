"""Background thread that runs one job of the main window off the GUI thread.

The window runs its long operations through :class:`JobWorker`, one job at a time, so its
event loop keeps running: the distance-field analysis
(:mod:`mrfoundry.app.analysis_worker`), the model import, project create, open, save and
save as, report export and STEP export jobs below, and the Find hot spots
(:mod:`mrfoundry.app.feeding_zone_job`), Check convergence (h/2) and Feeding routes
(:mod:`mrfoundry.app.feeding_zone_extras_job`) jobs, which
:mod:`mrfoundry.app.main_window_zones` starts. A job is a plain function
without Qt: it gets its inputs as arguments (bound with :func:`functools.partial`) plus a
stage reporter, and returns its result. The worker's signals are delivered to the GUI thread
through queued connections, so a job must not touch widgets; the window updates itself when
the result or the error arrives.

The jobs that read a casting model get a :data:`RegistrySource` instead of the reader registry
and call it in the background thread: building the registry loads OCP, which takes about a
second (see :mod:`mrfoundry.app.model_readers`).

Cancelling a running job is not supported. The window does not wait for a running job when
it closes: it refuses to close while any job runs (see ``MainWindow.closeEvent``).
"""

from __future__ import annotations

import errno
import logging
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from PySide6.QtCore import QThread, Signal

from mrfoundry.app.path_checks import path_exists
from mrfoundry.app.report_export import (
    ProjectReplacedError,
    check_report_arguments,
    read_project_once,
    render_loaded_report_html,
    write_report_bytes,
)
from mrfoundry.geometry.model_readers import ModelImportError, ReaderRegistry
from mrfoundry.project import LoadedProject, ProjectFileError, load_project
from mrfoundry.project import save_project as write_project
from mrfoundry.workflow import (
    STAGE_MODEL_IMPORT,
    ImportResult,
    ProjectMismatchError,
    StageReporter,
    check_same_model,
    create_project_from_import,
    import_casting_model,
    import_casting_model_from_project,
    merge_stored_analyses,
)

__all__ = [
    "PROGRESS_BAR_STEPS",
    "STAGE_PROJECT_FILE",
    "Job",
    "JobWorker",
    "OpenedProject",
    "ProgressJob",
    "ProgressReporter",
    "RegistrySource",
    "SavedAs",
    "SolidNotStored",
    "StepSchema",
    "create_project",
    "export_report",
    "export_step",
    "import_model",
    "is_progress_fraction",
    "open_project",
    "path_exists",
    "render_report_pdf_source",
    "save_project",
    "save_project_as",
    "save_shown_model_as_project",
]

_log = logging.getLogger(__name__)

Job = Callable[[StageReporter], object]
"""A job of :class:`JobWorker`: takes the stage reporter, returns the result."""

ProgressReporter = Callable[[int, int], None]
"""Called by a :class:`ProgressJob` with ``done`` and ``total`` (counts of the job's units)."""

_MISSING_ERRNOS = frozenset({errno.ENOENT, errno.ENOTDIR, errno.EBADF, errno.ELOOP})
"""Errors of ``stat`` that :func:`path_exists` reads as "does not exist"."""

_MISSING_WINDOWS_ERRORS = frozenset({21, 123, 1921})
"""The same for ``OSError.winerror``, which can come with an ``errno`` not in the set above.

ERROR_NOT_READY (a drive without a disk), ERROR_INVALID_NAME and ERROR_CANT_RESOLVE_FILENAME
(a link that loops). Both sets are the errors ``Path.exists`` ignores on Python 3.13.
"""

_QT_INT_MAX = 2**31 - 1
"""The largest ``int`` a Qt signal and ``QProgressBar`` carry (a C++ ``int``, 32 bits)."""

PROGRESS_BAR_STEPS = 1000
"""How many steps of a fraction the progress bar tells apart (a UI resolution, not physics).

:class:`JobWorker` forwards a report only when ``done * PROGRESS_BAR_STEPS // total`` changes
(and always the final one and a change of ``total``), so a job may report every unit of its
work without queuing one signal per unit to the GUI thread. The window sets the bar's range
to ``total`` (``MainWindow._on_job_progress``); a step of 0.1 % is finer than the narrow
status bar widget shows.
"""


@dataclass(frozen=True)
class ProgressJob:
    """A job of :class:`JobWorker` that also reports how far it is.

    ``run`` takes the stage reporter and the :data:`ProgressReporter` and returns the result,
    like a :data:`Job`. For a plain :data:`Job` the window shows a busy indicator.
    """

    run: Callable[[StageReporter, ProgressReporter], object]


def is_progress_fraction(done: int, total: int) -> bool:
    """Whether ``done`` of ``total`` can be shown as a fraction in the progress bar.

    ``total`` must be positive and ``done`` within ``0..total``; both must fit in the 32-bit
    ``int`` of Qt. Anything else is not a fraction and is not shown.
    """
    return 0 < total <= _QT_INT_MAX and 0 <= done <= total


RegistrySource = Callable[[], ReaderRegistry]
"""Returns the reader registry; called by a job, so in the background thread.

The window passes its ``mrfoundry.app.model_readers.ReaderRegistryProvider``.
"""

StepSchema = Literal["AP214", "AP242"]
"""STEP protocol of an export (the same values as ``mrfoundry.cad.StepSchema``, declared here
so that the window does not import ``mrfoundry.cad``, which loads OCP)."""

STAGE_PROJECT_FILE = "project_file"
"""Stage of :func:`create_project`: the model is imported, the project file is written."""


@dataclass(frozen=True, eq=False)
class SolidNotStored:
    """Why the solid of a STEP import was not stored in the ``cad/`` folder of the project.

    This is not an import failure: the project was created and is usable (``mrf import``
    prints it as a warning). The window tells the user.
    """

    error: BaseException
    """The exception of ``mrfoundry.app.step_export.store_casting_solid`` (message in English)."""


@dataclass(frozen=True, eq=False)
class OpenedProject:
    """A project read from its file, and its casting model imported again.

    Attributes:
        path: The ``.mrcast`` file.
        loaded: The project as read (or as just written).
        result: The import of the project's casting model.
        solid_not_stored: Set when a STEP model was imported into a new project but its
            solid could not be stored in ``cad/``; ``None`` otherwise.
    """

    path: Path
    loaded: LoadedProject
    result: ImportResult
    solid_not_stored: SolidNotStored | None = None


def _with_mesh_properties(result: ImportResult) -> ImportResult:
    """Compute the mesh properties the model panel shows, here on the worker thread.

    Watertightness, area and volume cost seconds for hundreds of thousands of triangles;
    the surface keeps them, so the GUI thread that shows the result only reads numbers.
    """
    result.mesh.precompute_properties()
    return result


def import_model(
    path: Path, source_unit: str | None, registry: RegistrySource, report_stage: StageReporter
) -> ImportResult:
    """Import a casting model through ``mrfoundry.workflow.import_casting_model``."""
    report_stage(STAGE_MODEL_IMPORT)
    return _with_mesh_properties(import_casting_model(path, source_unit, registry=registry()))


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

    A STEP model also gets its solid stored in the ``cad/`` folder, as ``mrf import`` does (the
    same ``mrfoundry.app.step_export.store_casting_solid``), so that the project can be written
    to a STEP file again. When that fails (the model is not a closed solid, ...) the project
    is still created and the reason is returned in :attr:`OpenedProject.solid_not_stored`.
    """
    report_stage(STAGE_MODEL_IMPORT)
    result = _with_mesh_properties(import_casting_model(model, source_unit, registry=registry()))
    report_stage(STAGE_PROJECT_FILE)
    create_project_from_import(result, project, overwrite=overwrite)
    not_stored = _store_solid(project) if result.reader == "step" else None
    return OpenedProject(
        path=project, loaded=load_project(project), result=result, solid_not_stored=not_stored
    )


def _store_solid(project: Path) -> SolidNotStored | None:
    """Store the solid of the STEP model of ``project``; return why that failed, if it did."""
    # Imported here: step_export loads OCP (about a second), which is why this runs in the job.
    from mrfoundry.app.step_export import store_casting_solid

    try:
        store_casting_solid(project)
    except Exception as error:  # the solid is optional: whatever fails, the project stays
        # A warning without a traceback, like the one ``mrf import`` prints: the reason goes
        # to the window's message, and the project is usable.
        _log.warning("Solid of %s not stored: %s: %s", project.name, type(error).__name__, error)
        return SolidNotStored(error)
    return None


def open_project(
    path: Path, registry: RegistrySource, report_stage: StageReporter
) -> OpenedProject:
    """Read the project ``path`` and import its stored casting model again (as ``mrf info``)."""
    report_stage(STAGE_PROJECT_FILE)
    loaded = load_project(path)
    return OpenedProject(
        path=path,
        loaded=loaded,
        result=_with_mesh_properties(import_casting_model_from_project(loaded, registry())),
    )


def save_project(path: Path, held: LoadedProject, report_stage: StageReporter) -> LoadedProject:
    """Write the project the window holds to ``path``; return the project as written.

    An existing file is read again first and merged with
    ``mrfoundry.workflow.merge_stored_analyses``, so analyses another program stored in it
    are kept.
    """
    report_stage(STAGE_PROJECT_FILE)
    loaded = merge_stored_analyses(load_project(path), held) if path_exists(path) else held
    write_project(loaded.project, path, loaded.files, provenance=loaded.provenance)
    return loaded


def path_exists(path: Path) -> bool:
    """Whether ``path`` exists; raise ``OSError`` when that cannot be checked.

    ``Path.exists`` does the same on Python 3.13, but from Python 3.14 on it returns ``False``
    for every error, so a file in a folder without access looks like a missing one. This
    function behaves as Python 3.13 does on every version. A path below a file, a symbolic
    link that loops or has no target, and a path no file can have (such as one with a NUL
    character) do not exist. Everything else, for example no access to the folder, a name
    that is too long or a network share that does not answer, raises.
    """
    try:
        path.stat()
    except OSError as error:
        if (
            error.errno in _MISSING_ERRNOS
            or getattr(error, "winerror", None) in _MISSING_WINDOWS_ERRORS
        ):
            return False
        raise
    except ValueError:  # the path cannot be passed to the system
        return False
    return True


@dataclass(frozen=True)
class SavedAs:
    """The result of :func:`save_project_as`."""

    loaded: LoadedProject
    """The project as written to the new file."""
    not_merged: BaseException | None = None
    """Why the open file could not be read or merged, so only the held project was written."""


def save_project_as(
    source: Path, target: Path, held: LoadedProject, report_stage: StageReporter
) -> SavedAs:
    """Write the project the window holds, opened from ``source``, to the new file ``target``.

    As :func:`save_project` does for ``source``, the analyses stored in ``source`` (when it
    still exists) are merged with ``held`` by ``mrfoundry.workflow.merge_stored_analyses``,
    so analyses another program added to the open file are kept. ``source`` is only read,
    never written. ``target`` is replaced if it exists: the save dialog asked first.

    Save as is also the way to rescue unsaved changes when the open file is damaged, gone
    unreadable or replaced by a project of another model, so then ``held`` alone is written
    and the reason is returned in :attr:`SavedAs.not_merged`.
    """
    report_stage(STAGE_PROJECT_FILE)
    loaded, not_merged = held, None
    try:
        # Inside the try: path_exists() raises OSError when the file cannot be checked (for
        # example, no access to its folder).
        if path_exists(source):
            loaded = merge_stored_analyses(load_project(source), held)
    except (ProjectFileError, ProjectMismatchError, OSError) as error:
        _log.warning("Analyses of %s not merged: %s: %s", source.name, type(error).__name__, error)
        not_merged = error
    write_project(loaded.project, target, loaded.files, provenance=loaded.provenance)
    return SavedAs(loaded=loaded, not_merged=not_merged)


def save_shown_model_as_project(
    result: ImportResult, project: Path, report_stage: StageReporter
) -> OpenedProject:
    """Create the project ``project`` from the model the window shows without a project.

    This is :func:`create_project` without importing the model again: the import ``result``
    the window holds is stored by ``mrfoundry.workflow.create_project_from_import``, which
    refuses a model file that changed since it was imported. An existing ``project`` is
    replaced: the save dialog asked first. A STEP model gets its solid stored as in
    :func:`create_project`.
    """
    report_stage(STAGE_PROJECT_FILE)
    create_project_from_import(result, project, overwrite=True)
    not_stored = _store_solid(project) if result.reader == "step" else None
    return OpenedProject(
        path=project, loaded=load_project(project), result=result, solid_not_stored=not_stored
    )


def _render_report_of_open_project(
    project: Path, held: LoadedProject, output: Path, fmt: str
) -> str:
    """Return the report HTML of ``project``, which must hold the model of ``held``.

    The arguments are checked first (as ``write_project_report`` does), then the file is
    read once: the same loaded project is compared with ``held`` and rendered, so a file
    replaced meanwhile cannot yield the report of another model. Raises
    :class:`ProjectReplacedError` when the file holds another model than ``held``; analyses
    another program added to the same model are not a mismatch, the report shows them, as
    the project file is the source of the report.
    """
    check_report_arguments(project, output, overwrite=True, fmt=fmt)
    loaded, project_sha256 = read_project_once(project)
    try:
        check_same_model(loaded, held)
    except ProjectMismatchError as error:
        raise ProjectReplacedError(str(error)) from error
    return render_loaded_report_html(loaded, project_sha256, fmt)


def export_report(
    project: Path, held: LoadedProject, output: Path, report_stage: StageReporter
) -> Path:
    """Write the HTML report of the project file ``project`` to ``output`` (replacing it).

    ``held`` is the project the window shows; the file must hold the same casting model
    (:class:`ProjectReplacedError` otherwise, nothing is written).
    """
    report_stage(STAGE_PROJECT_FILE)
    html = _render_report_of_open_project(project, held, output, "html")
    write_report_bytes(output, html.encode("utf-8"))
    return output


def render_report_pdf_source(
    project: Path, held: LoadedProject, output: Path, report_stage: StageReporter
) -> tuple[Path, str]:
    """Render the print HTML of the report for a PDF at ``output`` (no Qt, no file written).

    The checks are those of ``write_project_report``. The window converts the returned HTML
    to PDF on the GUI thread, because ``QPdfWriter`` is not documented as usable outside it
    (see ``main_window_report._write_report_pdf``).
    """
    report_stage(STAGE_PROJECT_FILE)
    return output, _render_report_of_open_project(project, held, output, "pdf")


def export_step(
    project: Path,
    held: LoadedProject,
    output: Path,
    schema: StepSchema,
    report_stage: StageReporter,
) -> Path:
    """Write the solid in the ``cad/`` folder of the project file ``project`` to ``output``.

    This is ``mrf export-step`` (``mrfoundry.app.step_export.export_loaded_solid``, schema
    ``schema``, ``AP214`` or ``AP242``); an existing ``output`` is replaced. ``held`` is the
    project the window shows; the file must hold the same casting model
    (:class:`ProjectReplacedError` otherwise, nothing is written).
    """
    # Imported here: step_export loads OCP (about a second), which is why this runs in the job.
    from mrfoundry.app.step_export import check_step_arguments, export_loaded_solid

    report_stage(STAGE_PROJECT_FILE)
    check_step_arguments(project, output, overwrite=True)
    # The file is read once: the loaded project is compared with ``held`` and exported, so a
    # file replaced meanwhile cannot yield the solid of another model.
    loaded, _ = read_project_once(project)
    try:
        check_same_model(loaded, held)
    except ProjectMismatchError as error:
        raise ProjectReplacedError(str(error)) from error
    export_loaded_solid(loaded, output, schema)
    return output


class JobWorker(QThread):
    """Run one job in a background thread."""

    stage_changed = Signal(str)
    """The job entered a new stage (a ``STAGE_*`` key)."""
    progress_changed = Signal(int, int)
    """A :class:`ProgressJob` finished ``done`` of ``total`` units (arguments ``done``, ``total``).

    Emitted only for a fraction (:func:`is_progress_fraction`); other reports are dropped.
    Reports are coalesced: one is emitted only when its step of :data:`PROGRESS_BAR_STEPS`
    or its ``total`` differs from the last emitted one, or when it is the final one
    (``done == total``). A new stage resets this, so the first report after it is emitted.
    """
    succeeded = Signal(object)
    """The job finished; the argument is its result."""
    failed = Signal(object)
    """The job failed; the argument is the exception (its message is English).

    The window shows ``mrfoundry.app.error_texts.describe_error`` of it and logs the detail.
    """

    def __init__(self, job: Job | ProgressJob) -> None:
        super().__init__()
        self._job = job
        self._last_progress: tuple[int, int] | None = None
        """``(step, total)`` of the last emitted report; ``None`` before one and after a stage."""

    def _report_stage(self, stage: str) -> None:
        # The window shows the busy indicator again on a new stage, so the next fraction must
        # reach it even if its step equals the last emitted one.
        self._last_progress = None
        self.stage_changed.emit(stage)

    def _report_progress(self, done: int, total: int) -> None:
        if not is_progress_fraction(done, total):
            return
        shown = (done * PROGRESS_BAR_STEPS // total, total)
        if shown == self._last_progress and done != total:
            return
        self._last_progress = shown
        self.progress_changed.emit(done, total)

    def run(self) -> None:
        job = self._job
        try:
            if isinstance(job, ProgressJob):
                result = job.run(self._report_stage, self._report_progress)
            else:
                result = job(self._report_stage)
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
