"""The estimate and the run of a solidification simulation as jobs in a child process.

The window for them is :class:`~mrfoundry.app.solidification_dialog.SolidificationDialog`. It gives
the paths that ``mrf solidify`` takes too, as a :class:`SolidificationRequest`, and gets two jobs:

* :func:`solidification_estimate_job` gives a :class:`SolidificationEstimate`: what the run will
  take, its warnings and every missing input at once. It starts no run and writes nothing.
* :func:`solidification_run_job` takes that estimate, simulates, writes the results file and gives a
  :class:`SolidificationOutcome` with the display texts and the page of the run, not the fields,
  which are in the file.

Both are a :class:`~mrfoundry.app.child_jobs.ChildJob`, so
:class:`~mrfoundry.app.background_jobs.JobWorker` runs and cancels them. The child reads all files
itself. The run prepares everything again, which takes seconds where a run takes minutes or hours,
so that no process has to keep the grid while the user decides.

**The stages** are those of the workflow. Before them comes :data:`STAGE_BODY_IMPORT` when the input
file names bodies: a detailed model can take longer to read than the rest of the preparation.

**Canceled and ended early are two things.** :meth:`~mrfoundry.app.child_jobs.ChildJob.cancel` ends
the child at any time before the save: there is no result, no results file and no temporary file,
and a file that was there is unchanged. :meth:`SolidificationRunJob.end_early` ends the simulation
after the current time step, and the result up to that time is written and returned like a complete
one, with its warning.

**The results file.** The child asks for the go-ahead before the stage ``STAGE_RESULTS_FILE``; from
then on a cancel is refused. Without ``overwrite`` no file is ever replaced: one that is there
before the run is an error, and next to one that another program made meanwhile the result gets a
number in its name. A place that cannot be written is refused before the run, with
:class:`ResultsFolderNotWritableError` when the folder takes no new file. When the save fails all
the same, :class:`ResultsNotSavedError` still has the texts and warnings of the run. After any
other error with ``job.save_allowed``, such as a child that was killed during the save, the file can
be there although ``job.stored`` is ``False``.

The outcome has the :class:`FileMark` of the written file, by which
:func:`file_mark` tells later whether another program has changed or replaced it.

**The page.** The child makes the sheet of the run (:mod:`mrfoundry.app.solidification_sheet`)
before the go-ahead, because only the child has the run and its inputs, so
:class:`ResultsNotSavedError` has it too. An exception there loses neither the run nor its results
file: the outcome then says why there is no page, and this process logs the traceback of the child,
which has no log of its own.

**The same inputs.** The run compares the project, the input file, the models that it names and the
content of the profile with those of the estimate, and raises :class:`InputsChangedError` when one
is another: the user agreed to the estimate of the old ones. The public materials are not compared.

**The open project.** With :attr:`SolidificationRequest.held`, both jobs compare the casting model
in the file with that of the project the window shows, on the content that they then use, and raise
:class:`~mrfoundry.app.report_export.ProjectReplacedError` when another program has put another one
there. Other analyses and settings in the file are no reason to refuse it.

No physical value has a default here. The errors are those of the workflow and the readers, with
their own texts. This module loads neither Qt nor PyVista, which the child does not need.
"""

from __future__ import annotations

import contextlib
import errno
import hashlib
import logging
import os
import secrets
import shutil
import tempfile
from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from functools import partial
from multiprocessing import get_context
from multiprocessing.connection import Connection
from pathlib import Path
from typing import Any

from mrfoundry.app.child_jobs import (
    ChildJob,
    _name_temporary_paths,
    _temporary_folder,
    require_same_model,
)
from mrfoundry.app.cli_gating import _same_file
from mrfoundry.app.cli_profile import public_layer
from mrfoundry.app.cli_solidify import (
    _BYTES_PER_CELL,
    _BYTES_PER_CELL_AND_STATE,
    _BYTES_PER_CURVE_VALUE,
    _LONGEST_WORK_FILE,
    _STATES_WITHOUT_OUTPUT_TIMES,
    _WORK_FILE,
    _numbered,
    _put,
)
from mrfoundry.app.model_readers import build_reader_registry, close_idle_step_readers
from mrfoundry.app.number_text import C_DECIMAL_POINT
from mrfoundry.app.path_checks import path_exists, path_is_dir, path_is_file
from mrfoundry.app.project_file_name import writes_to_project_name
from mrfoundry.app.report_export import ProjectReplacedError, read_project_once
from mrfoundry.app.solidification_input_file import (
    LoadedBodies,
    SolidificationInputFile,
    missing_inputs,
    read_solidification_input_file,
)
from mrfoundry.app.solidification_rows import SolidificationRows, solidification_rows
from mrfoundry.app.solidification_sheet import (
    SheetFailure,
    SolidificationSheet,
    make_solidification_sheet,
)
from mrfoundry.app.solver_process import JobReport, _picklable, _rebuild_error
from mrfoundry.core.materials import load_materials
from mrfoundry.core.profile import ProfileResolver, load_profile
from mrfoundry.geometry.model_readers import ReaderRegistry
from mrfoundry.project import AnalysisWarning, LoadedProject, ProjectFileError
from mrfoundry.solid import DEFAULT_MAX_RESULTS_BYTES, NativeUpdateStep, results_file
from mrfoundry.solid.results_file import ResultsFileTooLargeError
from mrfoundry.workflow import (
    STAGE_MODEL_IMPORT,
    STAGE_RESULTS_FILE,
    MissingInputsError,
    PreparedSolidification,
    RunEstimate,
    RunProgress,
    RunProgressReporter,
    SolidificationRun,
    StageReporter,
    prepare_solidification,
    save_solidification_run,
)

__all__ = [
    "STAGE_BODY_IMPORT",
    "FileMark",
    "InputsChangedError",
    "ProjectMissingError",
    "ResultsFolderMissingError",
    "ResultsFolderNotWritableError",
    "ResultsNotSavedError",
    "SolidificationEstimate",
    "SolidificationOutcome",
    "SolidificationRequest",
    "SolidificationRunJob",
    "file_mark",
    "is_about_project",
    "sheet_is_all_that_is_left",
    "solidification_estimate_job",
    "solidification_run_job",
]

_log = logging.getLogger(__name__)

_NOT_WRITABLE_ERRNOS = frozenset({errno.EACCES, errno.EPERM, errno.EROFS})
"""Errors of a folder without write permission and of a disk that is mounted read-only."""

STAGE_BODY_IMPORT = "body_import"
"""Stage key: read the models of the bodies besides the casting, such as risers and cores."""


class InputsChangedError(RuntimeError):
    """A file is not the one of the estimate any more; make a new estimate.

    Attributes:
        path: the file, or the folder of the foundry profile.
    """

    def __init__(self, path: Path) -> None:
        super().__init__(f"{path} was changed after the solidification run was estimated")
        self.path = path


class ProjectMissingError(FileNotFoundError):
    """The project file does not exist any more; ``filename`` is its path."""


class ResultsFolderMissingError(FileNotFoundError):
    """The folder for the results file does not exist; ``filename`` is that folder."""


class ResultsFolderNotWritableError(OSError):
    """The folder for the results file takes no new file; ``filename`` is that folder."""


@dataclass(frozen=True)
class SolidificationRequest:
    """What to simulate. Relative paths are taken from the current folder of this moment.

    Attributes:
        project: the ``.mrcast`` file; it is only read.
        inputs: the TOML file of :mod:`mrfoundry.app.solidification_input_file`.
        profile: folder of the foundry profile; ``None`` for the public materials alone.
        public_materials: folder of the public materials; ``None`` for that of the source checkout,
            which an installed program does not have.
        threads: processor threads of the run. They do not change the result.
        held: the project that the window shows; the file must hold its casting model. Of its files
            only the model is kept. ``None`` takes whatever model the file holds.
    """

    project: Path
    inputs: Path
    profile: Path | None = None
    public_materials: Path | None = None
    threads: int = 1
    held: LoadedProject | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        for name in ("project", "inputs", "profile", "public_materials"):
            path = getattr(self, name)
            if path is not None:
                object.__setattr__(self, name, Path(path).absolute())
        if self.held is not None:  # it goes to the child and back, without its stored fields
            model = self.held.project.casting_model
            files = {
                name: content
                for name, content in self.held.files.items()
                if model is not None and name == model.path
            }
            object.__setattr__(self, "held", replace(self.held, files=files))


@dataclass(frozen=True)
class SolidificationEstimate:
    """What is known before a run.

    Attributes:
        request: what was estimated.
        estimate: what the run will take; ``None`` when inputs are missing.
        warnings: the warnings of the inputs, the models and the grid. The run has them too.
        missing: one line for each missing input. A run can start only when there is none.
        stop_when_solid: whether the run ends when all metal is solid, so that the time steps and
            the duration of ``estimate`` are upper bounds.
        hashes: the files that were read, each with the hash of its content.
    """

    request: SolidificationRequest
    estimate: RunEstimate | None
    warnings: tuple[AnalysisWarning, ...]
    missing: tuple[str, ...]
    stop_when_solid: bool
    hashes: tuple[tuple[Path, str | None], ...]


@dataclass(frozen=True)
class FileMark:
    """What a file is known again by, without reading it.

    Another mark proves neither who changed the file nor that its content is another one.
    """

    size_bytes: int
    modified_ns: int


def file_mark(path: Path) -> FileMark | None:
    """The mark of the file ``path``, also through a link; ``None`` when it cannot be read."""
    try:
        status = path.stat()
    except (OSError, ValueError):  # ValueError: a NUL character in the path
        return None
    return FileMark(status.st_size, status.st_mtime_ns)


def _was_changed(path: Path, mark: FileMark | None) -> bool:
    """Whether ``path`` has another mark than ``mark``; ``False`` when one cannot be read."""
    now = file_mark(path)
    return mark is not None and now is not None and now != mark


def _is_lost(results: Path, mark: FileMark | None) -> bool:
    """Whether the file that a run wrote is gone or has another mark than ``mark``.

    ``False`` when that is not known, as without access to the file. Windows also says "not found"
    for a network share that does not answer; then the root of the path is not found either. A
    volume that was mounted in a folder and is no longer there cannot be told from a deleted file.
    """
    try:
        if path_exists(results):
            return _was_changed(results, mark)
        root = Path(os.path.realpath(results)).anchor  # of the target, when ``results`` is a link
        return path_exists(Path(root))
    except OSError:
        return False


@dataclass(frozen=True)
class SolidificationOutcome:
    """The result of a run, without its fields.

    Attributes:
        rows: the display texts; ``rows.stopped`` tells whether the run was ended early.
        warnings: every warning of the run, also those of the estimate.
        results: the file that was written, which can have a number in its name (module
            docstring); ``None`` only in a :class:`ResultsNotSavedError`.
        requested_results: the results file that was asked for. After a failed save, the file of an
            earlier run can still be there.
        sheet: the finished page of the run, or why there is none.
            :func:`~mrfoundry.app.solidification_sheet.write_solidification_sheet` writes it.
        mark: the mark of ``results`` as this run wrote it; ``None`` when it could not be read.
    """

    rows: SolidificationRows
    warnings: tuple[AnalysisWarning, ...]
    sheet: SolidificationSheet | SheetFailure
    results: Path | None
    requested_results: Path
    mark: FileMark | None = None


def sheet_is_all_that_is_left(outcome: SolidificationOutcome, sheet_file: Path | None) -> bool:
    """Whether a run has an unsaved sheet and no results file, or not its own any more.

    ``sheet_file`` is where its sheet was saved. Looks at the results file, so it is only for a
    moment when the sheet would go.
    """
    return (
        not isinstance(outcome.sheet, SheetFailure)
        and sheet_file is None
        and (outcome.results is None or _is_lost(outcome.results, outcome.mark))
    )


def is_about_project(error: object, project: Path | None) -> bool:
    """Whether ``error`` tells that the file ``project`` is not the open project any more."""
    return isinstance(error, (ProjectMissingError, ProjectReplacedError, ProjectFileError)) or (
        # The error of a folder in place of the file; an input file can be a folder, too.
        isinstance(error, IsADirectoryError) and error.filename == str(project)
    )


class ResultsNotSavedError(RuntimeError):
    """The simulation is done, but its results file could not be written.

    Attributes:
        outcome: the display texts, warnings and page of the run; the fields are lost.
        error: why the file was not written.
    """

    def __init__(self, results: Path, outcome: SolidificationOutcome, error: Exception) -> None:
        # Without the name in an OSError, which can be that of a temporary file.
        text = error.strerror if isinstance(error, OSError) and error.strerror else str(error)
        super().__init__(
            f"the results file {results} was not written: {text or type(error).__name__}"
        )
        self.outcome = outcome
        self.error = error

    def __reduce__(self) -> tuple[Any, ...]:
        # An error that does not pickle by itself must not take the outcome with it.
        state = {**vars(self), "error": _picklable(self.error)}
        return _rebuild_error, (type(self), self.args, state)


class SolidificationRunJob(ChildJob[SolidificationOutcome]):
    """The run as a job that can also be ended early; :func:`solidification_run_job` makes it."""

    def __init__(
        self,
        estimate: SolidificationEstimate,
        results: Path,
        *,
        overwrite: bool,
        decimal_point: str,
        on_progress: RunProgressReporter | None,
    ) -> None:
        # A pipe and not an event: a child that is killed while it looks at an event keeps the
        # lock of the event, and end_early() would wait for that forever.
        end_there, self._end_here = get_context("spawn").Pipe(duplex=False)
        self._on_progress = on_progress
        self._end_sent = False
        args = (estimate, results.absolute(), overwrite, decimal_point, end_there)
        super().__init__(_run_job, (*args, _temporary_folder()), _unchanged)

    def __call__(self, report_stage: StageReporter) -> SolidificationOutcome:
        """Run the job; see :class:`~mrfoundry.app.child_jobs.ChildJob` for the other errors.

        Raises:
            InputsChangedError: a file is not that of the estimate any more.
            FileExistsError: the results file exists already.
            ProjectMissingError: the project file is gone.
            ProjectReplacedError: it holds another casting model than ``held`` of the request.
            ResultsFolderMissingError: the folder for the results file is gone.
            ResultsFolderNotWritableError: that folder has no write permission, or its disk is
                read-only.
            ResultsNotSavedError: the simulation is done, but the file could not be written.
        """

        def report(message: str | RunProgress) -> None:
            if not isinstance(message, RunProgress):
                report_stage(message)
            elif self._on_progress is not None:
                self._on_progress(message)

        try:
            outcome = super().__call__(report)
        except ResultsNotSavedError as error:
            _log_sheet_failure(error.outcome)
            raise
        _log_sheet_failure(outcome)
        return outcome

    def end_early(self) -> bool:
        """End the simulation after its current time step and keep the result, from any thread.

        Returns ``False`` when the job was canceled or has ended. ``True`` does not promise a
        shorter run: the simulation can be complete already. ``rows.stopped`` of the outcome
        tells. Before the simulation has begun, the run ends after its first time step.
        """
        with self._lock:
            if self._canceled or self._ended:
                return False
            if not self._end_sent:
                self._end_here.send(None)
                self._end_sent = True
            return True


def solidification_estimate_job(
    request: SolidificationRequest,
) -> ChildJob[SolidificationEstimate]:
    """The estimate of the run of ``request`` as a job in a child process.

    An input that is missing is in the ``missing`` of the result; one that cannot be used is an
    error.
    """
    return ChildJob(_estimate_job, (request, _temporary_folder()), _unchanged)


def solidification_run_job(
    estimate: SolidificationEstimate,
    results: Path,
    *,
    overwrite: bool = False,
    decimal_point: str = C_DECIMAL_POINT,
    on_progress: RunProgressReporter | None = None,
) -> SolidificationRunJob:
    """The run of ``estimate.request`` as a job in a child process.

    Args:
        estimate: the estimate that the user agreed to.
        results: the results file to write.
        overwrite: whether a file at ``results`` may be replaced.
        decimal_point: decimal separator of the display texts.
        on_progress: gets the progress, in the thread that runs the job.

    Raises:
        ValueError: inputs are missing in ``estimate``.
    """
    if estimate.missing:
        raise MissingInputsError(estimate.missing)
    return SolidificationRunJob(
        estimate,
        results,
        overwrite=overwrite,
        decimal_point=decimal_point,
        on_progress=on_progress,
    )


def _log_sheet_failure(outcome: SolidificationOutcome) -> None:
    sheet = outcome.sheet
    if isinstance(sheet, SheetFailure):
        _log.error(
            "no page of the solidification run was made: %s\n%s", sheet.reason, sheet.traceback
        )


def _unchanged[R](received: R) -> R:
    return received


# --- in the child ---------------------------------------------------------------------------


def _estimate_job(
    report: JobReport, request: SolidificationRequest, temporary_folder: str | None
) -> SolidificationEstimate:
    # As in the analysis of a project: a cancel must not leave the unpacked casting model behind.
    tempfile.tempdir = temporary_folder
    _name_temporary_paths(report, request.project)

    read = _read(request, report)
    estimate, warnings = None, read.bodies.warnings
    missing = missing_inputs(
        read.project,
        read.given,
        read.bodies.bodies,
        registry=read.registry,
        resolver=read.resolver,
    )
    if not missing:
        try:
            prepared = _prepare(request, read, report)
        except MissingInputsError as error:  # a contact, which only the grid shows
            missing = error.missing
        else:
            estimate, warnings = prepared.estimate, (*warnings, *prepared.warnings)
    return SolidificationEstimate(
        request=request,
        estimate=estimate,
        warnings=warnings,
        missing=missing,
        stop_when_solid=read.given.stop_when_solid,
        hashes=read.hashes,
    )


def _run_job(
    report: JobReport,
    estimate: SolidificationEstimate,
    results: Path,
    overwrite: bool,
    decimal_point: str,
    end: Connection,
    temporary_folder: str | None,
) -> SolidificationOutcome:
    tempfile.tempdir = temporary_folder
    _name_temporary_paths(report, results)

    request = estimate.request
    # What is left of the files of the estimate are the models of the bodies.
    models = tuple(path for path, _ in estimate.hashes)
    _require_results_place(report, request, results, models, overwrite=overwrite)
    read = _read(request, report)
    _require_same_inputs(estimate.hashes, read.hashes)
    for body in read.given.bodies:
        if _same_file(results, body.path):
            raise ValueError(
                f"the results file must differ from the model of {body.name!r}: {results}"
            )
    prepared = _prepare(request, read, report)
    _require_room(results, prepared, read.given)
    # Those of ``prepared``. Made before the run, so that an error here cannot lose it.
    inputs = read.given.to_inputs(read.bodies.bodies)
    run = prepared.run(report_stage=report, report_progress=report, stop_requested=end.poll)
    # This job has read the models of the bodies, so the run does not know their warnings.
    run = replace(run, warnings=(*read.bodies.warnings, *run.warnings))
    sheet = make_solidification_sheet(
        read.project, inputs, run, model_volume_m3=prepared.model_volume_m3
    )
    outcome = SolidificationOutcome(
        solidification_rows(run, decimal_point),
        run.warnings,
        sheet,
        results=None,
        requested_results=results,
    )

    report.wait_for_go_ahead()
    report(STAGE_RESULTS_FILE)
    try:
        written, mark = _save(report, run, results, overwrite=overwrite)
    except Exception as error:  # whatever it is, the run can have taken hours
        reason = _folder_error(report, results) if isinstance(error, OSError) else None
        raise ResultsNotSavedError(results, outcome, reason or error) from error
    return replace(outcome, results=written, mark=mark)


@dataclass(frozen=True, eq=False)
class _Read:
    """The files of a request, read."""

    project: LoadedProject
    given: SolidificationInputFile
    bodies: LoadedBodies
    registry: ReaderRegistry
    resolver: ProfileResolver | None
    hashes: tuple[tuple[Path, str | None], ...]


def _read(request: SolidificationRequest, report_stage: StageReporter) -> _Read:
    """Read all files of ``request``; the hashes are those of the content that was read.

    The project must hold the casting model of ``request.held``.
    """
    registry = build_reader_registry()
    if not path_exists(request.project):
        raise ProjectMissingError(errno.ENOENT, "project file not found", str(request.project))
    if not (
        path_is_file(request.project) or path_is_dir(request.project)
    ):  # opening a named pipe would wait forever; the reader names a folder itself
        raise OSError(errno.EINVAL, "not a regular file", str(request.project))
    project, project_hash = read_project_once(request.project)
    if request.held is not None:
        require_same_model(project, request.held)
    hashes: list[tuple[Path, str | None]] = [(request.project, project_hash)]
    # The readers take a path, so the content is hashed before and after they read it.
    before = [(request.inputs, _file_hash(request.inputs))]
    given = read_solidification_input_file(request.inputs)
    if given.bodies:
        report_stage(STAGE_BODY_IMPORT)
    before += [(path, _file_hash(path)) for path in dict.fromkeys(b.path for b in given.bodies)]
    bodies = given.load_bodies(registry)
    _require_same_inputs(tuple(before), tuple((path, _file_hash(path)) for path, _ in before))
    hashes += before
    resolver = _resolver(request)
    if resolver is not None and resolver.profile is not None:
        hashes.append((resolver.profile.directory, resolver.profile.content_hash))
    return _Read(project, given, bodies, registry, resolver, tuple(hashes))


def _file_hash(path: Path) -> str | None:
    """The SHA-256 of a file, ``None`` when it cannot be read: its reader then says why."""
    try:
        if not path_is_file(path):  # opening a named pipe would wait forever
            return None
        with path.open("rb") as file:
            return hashlib.file_digest(file, "sha256").hexdigest()
    except OSError:
        return None


def _require_same_inputs(
    before: tuple[tuple[Path, str | None], ...], now: tuple[tuple[Path, str | None], ...]
) -> None:
    for old, new in zip(before, now, strict=False):  # another input file can name more models
        if old != new:
            raise InputsChangedError(old[0])


def _resolver(request: SolidificationRequest) -> ProfileResolver | None:
    """The materials and values of the profile, or of the public materials alone without one."""
    public = request.public_materials
    if public is None:
        layer = public_layer()
        if layer is not None:
            public = layer.materials_dir
        elif request.profile is None:
            return None  # the materials are then named as missing
        else:
            raise ValueError(
                "this installation has no public materials, on which the foundry profile builds"
            )
    if request.profile is None:
        return ProfileResolver(None, public_materials=load_materials(public))
    return ProfileResolver(load_profile(request.profile, public_materials_dir=public))


def _prepare(
    request: SolidificationRequest, read: _Read, report: JobReport
) -> PreparedSolidification:
    def report_stage(stage: str) -> None:
        if stage != STAGE_MODEL_IMPORT:
            # The bodies and the casting are read, and this process reads no other model: free the
            # memory of the reader, which would stay until the end of the simulation.
            close_idle_step_readers()
        report(stage)

    return prepare_solidification(
        read.project,
        read.given.to_inputs(read.bodies.bodies),
        registry=read.registry,
        resolver=read.resolver,
        update_step=partial(NativeUpdateStep, threads=request.threads),
        report_stage=report_stage,
    )


# --- the results file -----------------------------------------------------------------------


def _require_results_place(
    report: JobReport,
    request: SolidificationRequest,
    results: Path,
    models: tuple[Path, ...],
    *,
    overwrite: bool,
) -> None:
    """Refuse, before the run, a place where the file could not or must not be written.

    ``models`` are the files of the bodies that the estimate read. A question about replacing one
    would be wrong, so without ``overwrite`` the error says what the file is.
    """
    results_file._require_h5py()
    try:
        is_folder = path_is_dir(results)
    except OSError as error:  # a folder that must not even be searched
        refused = _not_writable(results, error)
        if refused is None:
            raise
        raise refused from error
    if is_folder:
        raise ValueError(f"the results file cannot be a folder: {results}")
    for name, path in (("project", request.project), ("input", request.inputs)):
        if _same_file(results, path):
            raise ValueError(f"the results file must differ from the {name} file: {results}")
    if writes_to_project_name(results):
        raise ValueError(f"the results file cannot have the suffix of a project: {results}")
    target = Path(os.path.realpath(results))
    if target.is_symlink():  # ``realpath`` stops at a loop of links
        raise OSError(errno.ELOOP, os.strerror(errno.ELOOP), str(results))
    missing = _missing_folder(results)
    if missing is not None:
        raise missing
    if not path_is_dir(target.parent):
        raise ValueError(f"the results file cannot be in what is not a folder: {results}")
    if path_exists(target):
        if not path_is_file(target):  # a device: writing would replace it by a file
            raise ValueError(f"the results file cannot replace what is not a file: {results}")
        if not overwrite:
            if any(_same_file(results, model) for model in models):
                raise ValueError(
                    f"the results file must differ from the model of a body: {results}"
                )
            raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), str(results))
        if os.name == "nt" and not os.access(target, os.W_OK):  # Windows replaces no such file
            raise PermissionError(errno.EACCES, os.strerror(errno.EACCES), str(results))
    for folder in (request.profile, request.public_materials):
        if folder is not None and target.is_relative_to(os.path.realpath(folder)):
            raise ValueError(f"the results file cannot be in a folder with materials: {results}")
    _require_writable_folder(report, results)


def _require_writable_folder(report: JobReport, results: Path) -> None:
    """Write an empty file as the save does, whose paths are longer than that of the results."""
    try:
        with _work_folder(report, Path(os.path.realpath(results)).parent) as work:
            (work / _LONGEST_WORK_FILE).touch()
    except OSError as error:
        refused = _not_writable(results, error)
        if refused is None:
            raise
        raise refused from error


def _not_writable(results: Path, error: OSError) -> ResultsFolderNotWritableError | None:
    """``error`` as one that names the folder, or ``None`` when it has another reason.

    The folder is that of :func:`_missing_folder`.
    """
    if error.errno not in _NOT_WRITABLE_ERRNOS:
        return None
    folder = results.parent
    if os.path.islink(results):
        with contextlib.suppress(OSError):  # some network errors
            folder = Path(os.path.realpath(results)).parent
    reason = error.strerror or os.strerror(error.errno)
    return ResultsFolderNotWritableError(error.errno, reason, str(folder))


def _folder_error(report: JobReport, results: Path) -> OSError | None:
    """What is wrong with the folder after a failed save; ``None`` when it is not the reason.

    The error of the save does not tell: a file that another program has open is refused as a
    folder without permission is.
    """
    missing = _missing_folder(results)
    if missing is not None:
        return missing
    try:
        _require_writable_folder(report, results)
    except ResultsFolderNotWritableError as error:
        return error
    except OSError:  # the error of the save says more
        pass
    return None


def _missing_folder(results: Path) -> ResultsFolderMissingError | None:
    """The error for a results file whose folder, or that of the file it links to, is gone.

    It names the folder that the user chose, and another one only when the file is a link to it.
    """
    folder = results.parent
    try:
        if path_exists(folder):
            folder = Path(os.path.realpath(results)).parent  # raises for some network errors
            if path_exists(folder):
                return None
    except OSError:  # not known; the other error says why
        return None
    return ResultsFolderMissingError(errno.ENOENT, "output folder not found", str(folder))


def _require_room(
    results: Path, prepared: PreparedSolidification, given: SolidificationInputFile
) -> None:
    """Refuse, before the run, a result that is too large for the file or for the disk."""
    states = len(given.output_times_s) + _STATES_WITHOUT_OUTPUT_TIMES
    needed = (_BYTES_PER_CELL_AND_STATE * states + _BYTES_PER_CELL) * prepared.estimate.cells
    if given.thermocouples:  # one value of each, and the time, for every step
        steps = prepared.estimate.time_steps or 0
        needed += _BYTES_PER_CURVE_VALUE * (len(given.thermocouples) + 1) * steps
    if needed > DEFAULT_MAX_RESULTS_BYTES:
        raise ResultsFileTooLargeError(
            f"the results file would need up to {needed} bytes, over the limit of "
            f"{DEFAULT_MAX_RESULTS_BYTES} bytes",
            size_bytes=needed,
            limit_bytes=DEFAULT_MAX_RESULTS_BYTES,
        )
    folder = Path(os.path.realpath(results)).parent
    try:
        free = shutil.disk_usage(folder).free
    except OSError:
        return  # not known
    if needed > free:
        raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC), str(folder))


def _save(
    report: JobReport, run: SolidificationRun, results: Path, *, overwrite: bool
) -> tuple[Path, FileMark | None]:
    """Write the results file; return its path (module docstring) and its mark."""
    if overwrite:
        save_solidification_run(run, results)
        return results, file_mark(results)
    place = Path(os.path.realpath(results))
    with _work_folder(report, place.parent) as work:
        written = work / _WORK_FILE
        save_solidification_run(run, written)
        mark = file_mark(written)  # it keeps this with its final name, which others can reach
        if _put(written, place):
            return results, mark
        # Beside the file that a link leads to: the link can be on another disk.
        beside = place if results.is_symlink() else results
        number = 2
        while not _put(written, target := _numbered(beside, number)):
            number += 1
        return target, mark


@contextlib.contextmanager
def _work_folder(report: JobReport, parent: Path) -> Iterator[Path]:
    """A new folder in ``parent``, which the parent process removes when this one is killed.

    Not with ``tempfile``: on Windows its folders are for one user only, and a file keeps those
    permissions when it leaves the folder.

    An ``OSError``, also one raised while the folder is in use, names ``parent`` and not the
    folder, whose name means nothing to the user.
    """
    folder = parent / f".mrf-{secrets.token_hex(8)}"
    report.temporary_path(str(folder))
    try:
        folder.mkdir()
        try:
            yield folder
        finally:
            # That this fails (a virus scanner reads the file) loses no result.
            shutil.rmtree(folder, ignore_errors=True)
    except OSError as error:
        reason = error.strerror or str(error)  # some errors have only a text
        for name in (repr(str(folder))[1:-1], str(folder)):  # a quoted path doubles backslashes
            reason = reason.replace(name, "the temporary folder")
        if error.errno is None:
            raise OSError(f"{reason}: {parent}") from error
        raise OSError(error.errno, reason, str(parent)) from error
