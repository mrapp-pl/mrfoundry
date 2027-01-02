"""Several solidification simulations of one project that run one after the other.

:class:`SolidificationList` keeps the rows of
:class:`~mrfoundry.app.solidification_list_window.SolidificationListWindow` and runs their jobs. It
has no widget and no text. Each :class:`ListRow` has an input file and a results file; the project,
the foundry profile, the public materials and the number of threads are the same for all rows.

**First the estimates, then the runs.** :meth:`SolidificationList.estimate_all` estimates every row
that is not finished, also after one that fails. :meth:`SolidificationList.start` needs a valid
estimate of all of them, because nobody is there to answer when a later one begins. So it also takes
the files that may be replaced. A file that was changed since that consent is not replaced: its run
fails, as for every file that is there without consent.

**One job at a time.** One simulation can need most of the memory. The jobs are those of the window
for a single simulation, :mod:`mrfoundry.app.solidification_preview` and
:mod:`mrfoundry.app.solidification_job`, with their rules: a run refuses inputs that are not those
of its estimate, and the project when it holds another casting model. An error stays with its row,
and the next one begins.

**Three ways to stop.** :meth:`SolidificationList.stop_after_this` lets the present run end and
starts no other one. :meth:`SolidificationList.end_early` ends the present simulation and keeps its
result; the list goes on. :meth:`SolidificationList.cancel` ends the present one without a result,
and starts no other one.

**Finished rows** keep their result. An estimate and a start leave them alone, so that the rows
after a stop can run later. Another profile or other public materials drop the estimates and keep
the results, which :meth:`SolidificationList.has_old_profile` then tells: the profile can change
while nobody is there. Another project removes all rows.

**The owner** calls :meth:`SolidificationList.set_state` as for the window of a single simulation,
and must not delete the list while :attr:`SolidificationList.is_busy`.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from enum import Enum, auto
from pathlib import Path

from PySide6.QtCore import QObject, Signal

from mrfoundry.app.background_jobs import JobWorker
from mrfoundry.app.child_jobs import ChildJob
from mrfoundry.app.compute_settings import ThreadChoice
from mrfoundry.app.error_texts import log_error
from mrfoundry.app.input_file_replacement import is_same_file
from mrfoundry.app.number_text import C_DECIMAL_POINT
from mrfoundry.app.path_checks import path_is_file
from mrfoundry.app.solidification_job import (
    FileMark,
    InputsChangedError,
    ResultsNotSavedError,
    SolidificationEstimate,
    SolidificationOutcome,
    SolidificationRequest,
    SolidificationRunJob,
    _file_hash,
    file_mark,
    is_about_project,
    sheet_is_all_that_is_left,
    solidification_run_job,
)
from mrfoundry.app.solidification_preview import (
    SimulatedCasting,
    SolidificationPreview,
    simulated_casting,
    solidification_preview_job,
)
from mrfoundry.project import LoadedProject
from mrfoundry.workflow import RunProgress

__all__ = [
    "ListRow",
    "ResultsFileReadError",
    "ResultsFileTakenError",
    "RowState",
    "SolidificationList",
    "TotalDuration",
]

_log = logging.getLogger(__name__)


class RowState(Enum):
    """What is known of a row, or what happens to it."""

    NEW = auto()
    """Not estimated, or not any more."""
    ESTIMATING = auto()
    REFUSED = auto()
    """The estimate failed; the error says why."""
    MISSING = auto()
    """Inputs are missing."""
    READY = auto()
    WAITING = auto()
    """The list runs, and this row comes later."""
    RUNNING = auto()
    COMPLETE = auto()
    ENDED_EARLY = auto()
    """The user ended the simulation and kept its result."""
    FAILED = auto()
    CANCELED = auto()
    NOT_STARTED = auto()
    """The list was stopped before this row."""


class ResultsFileTakenError(ValueError):
    """Another row has the results file; ``path`` is that file."""

    def __init__(self, path: Path) -> None:
        super().__init__(f"another simulation of the list has the results file {path}")
        self.path = path


class ResultsFileReadError(ValueError):
    """The results file of a row is a file that a simulation of the list reads."""

    def __init__(self, path: Path) -> None:
        super().__init__(f"a simulation of the list reads the file {path}")
        self.path = path


@dataclass(eq=False)
class ListRow:
    """One simulation of the list.

    Attributes:
        inputs: the input file.
        results: the results file that was asked for.
        state: see :class:`RowState`.
        preview: the estimate; ``None`` when there is none that still holds.
        error: why the last estimate or run failed.
        outcome: what the last run gave, also when its results file was not written.
        estimate: the estimate of that run.
        written: the file with the result; after a failure during the save, one that may be it.
        unsure_file: that file after such a failure: it is not known what became of it.
        sheet_file: the file that the sheet of the run was saved to.
        has_old_project: the project was changed after the run.
        has_old_inputs: the input file or a model that it names was changed after the run.
    """

    inputs: Path
    results: Path
    state: RowState = RowState.NEW
    preview: SolidificationPreview | None = None
    error: BaseException | None = None
    outcome: SolidificationOutcome | None = None
    estimate: SolidificationEstimate | None = None
    written: Path | None = None
    unsure_file: Path | None = None
    sheet_file: Path | None = None
    has_old_project: bool = False
    has_old_inputs: bool = False
    _casting: SimulatedCasting | None = None
    _may_replace: FileMark | None = None

    @property
    def is_finished(self) -> bool:
        """Whether the row has its result, so that an estimate and a start leave it alone."""
        return self.state in (RowState.COMPLETE, RowState.ENDED_EARLY)

    @property
    def can_run(self) -> bool:
        """Whether the row has a valid estimate and no result yet."""
        preview = self.preview
        return (
            not self.is_finished and preview is not None and preview.estimate.estimate is not None
        )

    def _drop_estimate(self) -> None:
        if self.preview is not None and not self.is_finished:
            self.preview = None
            if self.state in (RowState.READY, RowState.MISSING):  # what the last run came to stays
                self.state = RowState.NEW

    def _reset(self) -> None:
        """Forget everything but the two files."""
        self.state = RowState.NEW
        self.preview = None
        self._clear_result()

    def _clear_result(self) -> None:
        self.error = None
        self.outcome = None
        self.estimate = None
        self.written = None
        self.unsure_file = None
        self.sheet_file = None
        self.has_old_project = self.has_old_inputs = False
        self._casting = None
        self._may_replace = None


@dataclass(frozen=True)
class TotalDuration:
    """The sum of the estimates of the rows that can run.

    Attributes:
        count: how many rows.
        duration_s: the sum of their durations, each with the preparation of its model; ``None``
            when one of them is not known.
        is_upper_bound: whether a run can end earlier because all metal is solid.
    """

    count: int
    duration_s: float | None
    is_upper_bound: bool


class _Phase(Enum):
    ESTIMATES = auto()
    RUNS = auto()


class SolidificationList(QObject):
    """The rows and their jobs; see the module docstring.

    ``threads`` gives the threads of the jobs of an estimate that starts now.
    """

    changed = Signal()
    """Something that a window shows is another one."""
    progressed = Signal()
    """:attr:`stage` or :attr:`progress` of the present job is another one."""
    busy_changed = Signal()
    """:attr:`is_busy` is another one. Between two rows the list stays busy."""
    ended = Signal(bool)
    """All estimates, or with ``True`` all runs, have ended; after :attr:`busy_changed`."""
    project_read = Signal(object)
    """As the signal of this name of ``SolidificationDialog``, once after all rows."""
    project_refused = Signal(object)
    """As the signal of this name of ``SolidificationDialog``, once after all rows."""
    profile_used = Signal(object, object)
    """As the signal of this name of ``SolidificationDialog``, once after all rows."""
    _progress_reported = Signal(object)
    """The progress of the run, sent from the thread of the worker."""

    def __init__(
        self,
        parent: QObject | None = None,
        *,
        decimal_point: Callable[[], str] = lambda: C_DECIMAL_POINT,
        threads: Callable[[], ThreadChoice] = lambda: ThreadChoice(1),
    ) -> None:
        super().__init__(parent)
        self._decimal_point = decimal_point
        self._threads = threads
        self._rows: list[ListRow] = []
        self._opened: tuple[Path, object] | None = None
        self.saved: LoadedProject | None = None
        """The content of its file as last read or written."""
        self.project: Path | None = None
        """The file of the open project."""
        self.profile: Path | None = None
        """The foundry profile."""
        self.public_materials: Path | None = None
        """The folder that was chosen for the public materials."""
        self.threads_changed = False
        """Estimates were dropped because their durations were measured with other threads."""

        self._phase: _Phase | None = None
        self._todo: list[ListRow] = []
        self._count = 0
        self._thread_count = 1
        self.row: ListRow | None = None
        """The row whose job runs."""
        self.stage: str | None = None
        """The stage of the present job."""
        self.progress: RunProgress | None = None
        """The progress of the present simulation; ``None`` before its first time step."""
        self.is_canceling = False
        self.is_ending = False
        """The present simulation ends after its current time step."""
        self.stops_after_this = False
        """No other row starts after the present one."""
        self.was_too_late = False
        """A cancel came when the result was being saved already."""
        self._worker: JobWorker | None = None
        self._job: ChildJob[SolidificationPreview] | SolidificationRunJob | None = None
        self._request: SolidificationRequest | None = None
        self._received: object = None
        self._project_answer: object = None
        self._profile_answer: tuple[Path, str | None] | None = None
        self._progress_reported.connect(self._on_progress)

    # -- rows --------------------------------------------------------------------------

    @property
    def rows(self) -> tuple[ListRow, ...]:
        """The rows in the order in which they run."""
        return tuple(self._rows)

    @property
    def unfinished(self) -> tuple[ListRow, ...]:
        """The rows that an estimate and a start take."""
        return tuple(row for row in self._rows if not row.is_finished)

    def add(self, inputs: Path, results: Path) -> ListRow:
        """Add a row at the end.

        Raises:
            ResultsFileTakenError: another row has this results file.
        """
        self._require_idle()
        self._require_free(results, None)
        self.threads_changed = False
        row = ListRow(inputs.absolute(), results.absolute())
        self._rows.append(row)
        self.changed.emit()
        return row

    def set_results(self, row: ListRow, results: Path) -> None:
        """Give an unfinished row another results file, which needs a new estimate.

        What is left of a run whose results file was not written stays until then.

        Raises:
            ResultsFileTakenError: another row has this results file.
        """
        self._require_idle()
        self._require_free(results, row)
        row.results = results.absolute()
        row.preview = None
        row.error = None
        row.written = row.unsure_file = None  # they were about the other file
        row.state = RowState.NEW
        self.changed.emit()

    def remove(self, rows: Iterable[ListRow]) -> None:
        """Remove rows; no file is deleted."""
        self._require_idle()
        for row in rows:
            self._rows.remove(row)
        self.changed.emit()

    def move(self, row: ListRow, places: int) -> None:
        """Move a row down by ``places``, or up by a negative number, as far as there are rows."""
        self._require_idle()
        place = self._rows.index(row)
        self._rows.remove(row)
        self._rows.insert(max(place + places, 0), row)
        self.changed.emit()

    def _require_idle(self) -> None:
        if self.is_busy:
            raise RuntimeError("the list does not change while it works")

    def _require_free(self, results: Path, row: ListRow | None) -> None:
        results = results.absolute()
        for other in self._rows:
            if other is row:
                continue
            files = (other.results, other.written)  # the run can have put a number into the name
            if any(file is not None and _is_same_place(results, file) for file in files):
                raise ResultsFileTakenError(results)

    # -- state of the owner ------------------------------------------------------------

    def set_state(
        self, project: Path | None, *, saved: LoadedProject | None, profile: Path | None
    ) -> None:
        """Take over the project and the profile; ignored while the list works.

        Another project removes the rows, also a new one that was written over the same file. A
        saved change of the project drops the estimates that read the old file; results stay.

        Args:
            project: the file of the open project.
            saved: its content as last read or written.
            profile: the foundry profile.
        """
        if self.is_busy:
            return
        if project is not None:  # without a project nothing starts, and the same can return
            opened = (project, None if saved is None else saved.project.created_at)
            if self._opened is not None and opened != self._opened:
                self._rows.clear()
            self._opened = opened
        self.project = project
        if saved is not self.saved:
            self._take_saved_project(saved)
        if profile != self.profile:
            self.profile = profile
            self._drop_answers()
        self._drop_estimates_of_other_threads()
        self.changed.emit()

    def set_profile(self, profile: Path | None) -> None:
        """Take another foundry profile; every row needs a new estimate."""
        self._require_idle()
        self.profile = profile
        self._drop_answers()
        self.changed.emit()

    def set_public_materials(self, folder: Path) -> None:
        """Take another folder of the public materials; every row needs a new estimate."""
        self._require_idle()
        self.public_materials = folder
        self._drop_answers()
        self.changed.emit()

    def project_saved_as(self, project: Path, saved: LoadedProject) -> None:
        """Keep the rows and results when File > Save as has written the project to ``project``.

        The casting model is the same. The estimates go, because they read the old file.
        """
        if self.is_busy:
            return
        self._opened = (project, saved.project.created_at)
        self.project = project
        self._drop_estimates()
        self._take_saved_project(saved)
        self.changed.emit()

    def _take_saved_project(self, saved: LoadedProject | None) -> None:
        self.saved = saved
        if saved is None or not self._rows:
            return
        casting = simulated_casting(saved)
        hashes: dict[Path, str | None] = {}
        for row in self._rows:
            if row.outcome is not None or row.written is not None:
                row.has_old_project = casting != row._casting
            if row.preview is not None and not row.is_finished:
                # The whole file, as in the check of the run: a stored analysis changes it too.
                _refuse_changed(row, row.preview.estimate.hashes[:1], hashes, also_gone=True)

    def _drop_estimates(self) -> None:
        for row in self._rows:
            row._drop_estimate()

    def _drop_answers(self) -> None:
        """Drop the estimates, and the errors of estimates, which can be about the old profile."""
        self._drop_estimates()
        for row in self._rows:
            if row.state is RowState.REFUSED:
                row.error = None
                row.state = RowState.NEW

    def has_old_profile(self, row: ListRow) -> bool:
        """Whether the last run of ``row`` used another profile or other public materials."""
        if row.estimate is None:
            return False
        request = row.estimate.request
        now = (self.profile, self.public_materials)
        return (request.profile, request.public_materials) != tuple(
            None if folder is None else folder.absolute() for folder in now
        )

    def _drop_estimates_of_other_threads(self) -> None:
        threads = self._threads().threads
        for row in self._rows:
            if (
                row.can_run
                and row.preview is not None
                and row.preview.estimate.request.threads != threads
            ):
                row._drop_estimate()
                self.threads_changed = True

    def look_for_changes(self, *, for_run: bool = False) -> None:
        """Find out which files of the rows another program, or the form, has changed.

        An estimate of other files goes, and a result gets a note. A file that cannot be read now
        counts only with ``for_run``, when a run would start and refuse it; else it can come back.
        """
        if self.is_busy:
            return
        hashes: dict[Path, str | None] = {}
        for row in self._rows:
            if row.can_run and row.preview is not None:
                estimate = row.preview.estimate
                files = [file for file in estimate.hashes if file[0] != estimate.request.profile]
                _refuse_changed(row, files, hashes, also_gone=for_run)
            if row.estimate is not None:
                request = row.estimate.request
                others = (request.project, request.profile)
                files = [file for file in row.estimate.hashes if file[0] not in others]
                now = [_hash_of(path, hashes) for path, _content in files]
                if None not in now:
                    row.has_old_inputs = now != [content for _path, content in files]
        self.changed.emit()

    def rows_with_only_a_sheet(self, rows: Iterable[ListRow]) -> tuple[ListRow, ...]:
        """Those of ``rows`` whose run leaves nothing else than a sheet that is not saved."""
        return tuple(
            row
            for row in rows
            if row.outcome is not None and sheet_is_all_that_is_left(row.outcome, row.sheet_file)
        )

    # -- what can start ----------------------------------------------------------------

    @property
    def is_busy(self) -> bool:
        """Whether the list estimates or runs."""
        return self._phase is not None

    @property
    def is_running(self) -> bool:
        """Whether the list runs, and does not only estimate."""
        return self._phase is _Phase.RUNS

    @property
    def can_start(self) -> bool:
        """Whether every row without a result has a valid estimate, and there is one."""
        rows = self.unfinished
        return bool(rows) and not self.is_busy and all(row.can_run for row in rows)

    @property
    def can_end_early(self) -> bool:
        """Whether a simulation runs that :meth:`end_early` can end."""
        return (
            self.is_running
            and self.progress is not None
            and not self.is_ending
            and not self.is_canceling
        )

    @property
    def has_later_rows(self) -> bool:
        """Whether rows wait for the present one."""
        return bool(self._todo)

    @property
    def place(self) -> tuple[int, int]:
        """The number of the present job and how many there are in this estimate or run."""
        return self._count - len(self._todo), self._count

    def total_duration(self) -> TotalDuration | None:
        """The sum of the estimates of the rows that can run; ``None`` without one."""
        previews = [row.preview for row in self._rows if row.can_run and row.preview is not None]
        if not previews:
            return None
        durations: list[float] = []
        for preview in previews:
            estimate = preview.estimate.estimate
            if estimate is not None and estimate.duration_s is not None:
                durations.append(estimate.duration_s + (preview.preparation_s or 0.0))
        return TotalDuration(
            count=len(previews),
            duration_s=sum(durations) if len(durations) == len(previews) else None,
            is_upper_bound=any(preview.estimate.stop_when_solid for preview in previews),
        )

    def files_to_replace(self) -> dict[Path, FileMark | None]:
        """The results files of the rows without a result that are there already.

        Each has its mark of this moment: what the user agrees to replace is this file.
        """
        return {
            row.results: file_mark(row.results) for row in self.unfinished if _is_file(row.results)
        }

    # -- jobs --------------------------------------------------------------------------

    def estimate_all(self) -> bool:
        """Start the estimates of all rows without a result; return whether they have begun.

        What a row has left of a failed run goes: the caller asks about a sheet before.
        """
        rows = self.unfinished
        if self.is_busy or self.project is None or not rows:
            return False
        self.look_for_changes()  # for the notes on the results of the finished rows
        for row in rows:
            row._reset()
        self.threads_changed = False
        choice = self._threads()
        if choice.warning is not None:
            _log.warning("solidification simulation: %s", choice.warning)
        self._thread_count = choice.threads
        self._begin_phase(_Phase.ESTIMATES, rows)
        return True

    def start(self, replaced: Mapping[Path, FileMark | None] | None = None) -> bool:
        """Start the runs of all rows without a result; return whether they have begun.

        ``replaced`` are the existing files that the user lets the runs replace, from
        :meth:`files_to_replace`. Looks again whether the estimates still hold.
        """
        self.look_for_changes(for_run=True)
        self._drop_estimates_of_other_threads()
        if not self.can_start:
            self.changed.emit()
            return False
        rows = self.unfinished
        for row in rows:
            row._clear_result()
            row.state = RowState.WAITING
            row._may_replace = (replaced or {}).get(row.results)
        self._begin_phase(_Phase.RUNS, rows)
        return True

    def stop_after_this(self) -> None:
        """Let the present run end as usual and start no other one."""
        if self.is_running:
            self.stops_after_this = True
            self.changed.emit()

    def end_early(self) -> None:
        """End the present simulation after its current time step, keep its result and go on."""
        if (
            self.can_end_early
            and isinstance(self._job, SolidificationRunJob)
            and self._job.end_early()
        ):
            self.is_ending = True
            self.changed.emit()

    def cancel(self) -> None:
        """End the present job without a result and start no other one.

        When the result is being saved already, the present row still gets it
        (:attr:`was_too_late`).
        """
        if self._worker is None or self.is_canceling:
            return
        self.stops_after_this = True
        if self._worker.cancel():
            self.is_canceling = True
        else:
            self.was_too_late = True
        self.changed.emit()

    def _begin_phase(self, phase: _Phase, rows: tuple[ListRow, ...]) -> None:
        self._phase = phase
        self._todo = list(rows)
        self._count = len(rows)
        self.stops_after_this = self.was_too_late = False
        self._project_answer = self._profile_answer = None
        self.busy_changed.emit()
        self._go_on()

    def _go_on(self) -> None:
        """Begin the job of the next row, or end."""
        while self._todo and not self.stops_after_this:
            row = self._todo.pop(0)
            try:
                job = self._make_job(row)
            except Exception as error:  # nobody is there, so the next row must still begin
                self._keep_error(row, error, save_allowed=False)
                continue
            self._begin(row, job)
            return
        self._end_phase()

    def _make_job(self, row: ListRow) -> ChildJob[SolidificationPreview] | SolidificationRunJob:
        if not self.is_running:
            assert self.project is not None  # estimate_all
            request = SolidificationRequest(
                self.project,
                row.inputs,
                self.profile,
                self.public_materials,
                threads=self._thread_count,
                held=self.saved,
            )
            self._request = request
            return solidification_preview_job(request, row.results)
        assert row.preview is not None  # can_start
        row.estimate = row.preview.estimate
        row._casting = row.preview.casting  # the run refuses a file with another one
        # The user agreed to replace the file that was there then, and no later one.
        consent = row._may_replace
        return solidification_run_job(
            row.estimate,
            row.results,
            overwrite=consent is not None and file_mark(row.results) == consent,
            decimal_point=self._decimal_point(),
            on_progress=self._progress_reported.emit,
        )

    def _begin(
        self, row: ListRow, job: ChildJob[SolidificationPreview] | SolidificationRunJob
    ) -> None:
        worker = JobWorker(job)
        # Bound methods of this object: the signals come from the worker thread and are queued.
        worker.stage_changed.connect(self._on_stage)
        worker.succeeded.connect(self._keep_received)
        worker.failed.connect(self._keep_received)
        worker.finished.connect(self._on_finished)
        self._worker, self._job, self.row = worker, job, row
        row.state = RowState.RUNNING if self.is_running else RowState.ESTIMATING
        self._received = None
        self.stage = self.progress = None
        self.is_canceling = self.is_ending = False
        self.changed.emit()
        worker.start()

    def _on_stage(self, stage: str) -> None:
        self.stage = stage
        self.progressed.emit()

    def _on_progress(self, progress: object) -> None:
        if self.is_running and isinstance(progress, RunProgress):
            self.progress = progress
            self.progressed.emit()

    def _keep_received(self, received: object) -> None:
        """Keep what the job returned or raised until its thread has ended."""
        self._received = received

    def _on_finished(self) -> None:
        worker, job, row = self._worker, self._job, self.row
        received, self._received = self._received, None
        if worker is None or job is None or row is None:
            return
        self._worker = self._job = self.row = None
        worker.deleteLater()
        estimate = None
        if isinstance(received, SolidificationPreview):
            self._keep_preview(row, received)
            self._project_answer = received.project
            estimate = received.estimate
        elif isinstance(received, SolidificationOutcome):
            row.outcome = received
            row.written = received.results
            row.state = RowState.ENDED_EARLY if received.rows.stopped else RowState.COMPLETE
            estimate = row.estimate  # the run refuses another content than that of it
        elif isinstance(received, BaseException):
            self._keep_error(row, received, save_allowed=job.save_allowed)
        else:
            row.state = RowState.CANCELED if self.is_running else RowState.NEW
        if received is not None and self.profile is not None:
            self._profile_answer = (self.profile, _profile_hash(estimate))
        self._go_on()

    def _keep_preview(self, row: ListRow, preview: SolidificationPreview) -> None:
        # The request comes back with a copy of the casting model; one is enough for all rows.
        assert self._request is not None  # _make_job
        estimate = replace(preview.estimate, request=self._request)
        row.preview = replace(preview, estimate=estimate)
        row.state = RowState.READY if estimate.estimate is not None else RowState.MISSING

    def _keep_error(self, row: ListRow, error: BaseException, *, save_allowed: bool) -> None:
        log_error(_log, f"solidification simulation of {row.inputs.name} failed", error)
        row.error = error
        row.preview = None
        row.state = RowState.FAILED if self.is_running else RowState.REFUSED
        if isinstance(error, ResultsNotSavedError):
            row.outcome = error.outcome
        elif save_allowed:  # the child ended during the save; the file can be there
            row.unsure_file = row.results
            if _is_file(row.results):
                row.written = row.results  # so that the user can look at it
        if is_about_project(error, self.project):
            self._project_answer = error

    def _end_phase(self) -> None:
        was_running = self.is_running
        for row in self._todo:
            row.state = RowState.NOT_STARTED if was_running else RowState.NEW
        self._todo.clear()
        self._phase = None
        self.stage = self.progress = None
        self.is_canceling = self.is_ending = False
        if was_running:
            self.look_for_changes()  # a run can have taken hours
        else:
            self._refuse_results_that_are_read()
        if isinstance(self._project_answer, LoadedProject):
            self.project_read.emit(self._project_answer)
        elif self._project_answer is not None:
            self.project_refused.emit(self._project_answer)
        if self._profile_answer is not None:
            self.profile_used.emit(*self._profile_answer)
        self._project_answer = self._profile_answer = None
        self.changed.emit()
        self.busy_changed.emit()
        self.ended.emit(was_running)

    def _refuse_results_that_are_read(self) -> None:
        """Refuse a results file that would replace a file of another row, or of its own.

        A run only knows the files that it reads itself.
        """
        read: set[Path] = {row.inputs for row in self._rows}
        for row in self._rows:
            for estimate in (row.estimate, None if row.preview is None else row.preview.estimate):
                if estimate is not None:
                    read.update(path for path, _content in estimate.hashes)
        for row in self._rows:
            if row.can_run and any(_is_same_place(row.results, path) for path in read):
                row.preview = None
                row.error = ResultsFileReadError(row.results)
                row.state = RowState.REFUSED


def _hash_of(path: Path, hashes: dict[Path, str | None]) -> str | None:
    """The hash of a file, which several rows can name, from ``hashes`` if it is there."""
    if path not in hashes:
        hashes[path] = _file_hash(path)
    return hashes[path]


def _refuse_changed(
    row: ListRow,
    files: Iterable[tuple[Path, str | None]],
    hashes: dict[Path, str | None],
    *,
    also_gone: bool,
) -> None:
    """Drop the estimate of ``row`` when one of ``files`` has another content, and say which."""
    for path, content in files:
        now = _hash_of(path, hashes)
        if now != content and (now is not None or also_gone):
            row.preview = None
            row.error = InputsChangedError(path)
            row.state = RowState.REFUSED
            return


def _profile_hash(estimate: SolidificationEstimate | None) -> str | None:
    """The hash of the profile that a job read, ``None`` when it failed."""
    if estimate is None:
        return None
    folder = estimate.request.profile
    return next((content for path, content in estimate.hashes if path == folder), None)


def _is_same_place(first: Path, second: Path) -> bool:
    """Whether two paths lead to the same file, which need not be there yet."""
    # normcase: on Windows two names that differ only in case are one file.
    real = [os.path.normcase(os.path.realpath(path)) for path in (first, second)]
    return real[0] == real[1] or is_same_file(first, second)


def _is_file(path: Path) -> bool:
    """Whether something is there that a run would have to replace.

    When that is not known, the job finds out and says why.
    """
    try:
        return path_is_file(path)
    except OSError:
        return False
