"""Measure how long the main interactions of the desktop app block the GUI thread.

Usage::

    uv run python tools/bench_gui.py [--repeat 3] [--no-3d] [--out results.json]
    uv run python tools/bench_gui.py --generate 6 --spacing-mm 0.8   # larger generated model
    uv run python tools/bench_gui.py --model block.stl --unit mm --spacing-mm 0.8
    uv run python tools/bench_gui.py --generate 4 --profile gui.prof --profile-top 30

PLAN section 4 and ADR 0001 ("Language and architecture") bring in native code when "a GUI
interaction takes longer than 1 s". Nothing measured that; this tool does. For each
interaction (import STL, import STEP, open project, start analysis, show the stored field,
save, export report) it drives a real ``MainWindow`` the way the GUI tests do and records the
longest time the GUI thread was held:

* ``call_s``: the synchronous start of the interaction (``window.load_model(...)`` and the
  like), which runs on the GUI thread;
* ``max_event_s``: the longest single ``QApplication.processEvents()`` call while the
  background job runs. Everything the GUI thread does for the job (the stage updates and the
  success handler that fills the panels and the 3D view) runs inside these calls, as does any
  stall caused by the worker thread holding the GIL;
* ``blocked_s``: the larger of the two, the longest stretch with no event processing. It is
  compared with ``--threshold-s`` (1 s, PLAN section 4). ``total_s`` is the wall time of the
  whole interaction, for context only: the plan limits the blocking, and the work itself
  runs in the background thread.

By default the models are the T0 reference solids the tests use, generated in a temporary
directory: a box with a cylinder (STEP, through ``mrfoundry.cad``) and a box (STL). No CAD
file is committed. They are small, so those numbers are a floor: the GUI part grows with the
mesh. ``--model PATH`` measures the interactions on a model file of your own (STL, or STEP
with ``.step`` / ``.stp``), and ``--generate K`` on a generated, finely tessellated block of
``12 * 4**K`` triangles (:func:`make_tessellated_block`; still no real casting in the
repository). ``--spacing-mm`` sets the voxel size of the analysis, which together with the
size of the model sets the number of field cells. The output states the triangle count, the
field's grid shape and cell count, and the peak working set of the process
(``peak_working_set_bytes``; it covers the whole process, so measure each size in its own
process). ``show_stored_field`` is the synchronous display of a stored distance field (the
project panel's analysis list).

The 3D view is part of the measurement only where OpenGL works (``probe_opengl``); the
window is then shown, so the view renders. Offscreen Qt platforms and machines without
OpenGL build the window without the view (``view_3d`` is ``false`` in the output) and the
render time is not measured. The spread between runs is large on a loaded machine; there is
no alarm beyond the threshold check.

``--profile PATH`` writes a ``cProfile`` dump (readable with ``pstats``) of the import and
open-project interactions and prints the top ``--profile-top`` functions to stderr, so the
JSON on stdout does not change. On Python 3.13 ``cProfile`` is built on ``sys.monitoring``,
which is process-wide, so it also sees the background worker thread (checked with a plain
thread): the listing mixes both threads. The GUI-thread part, which is what ``blocked_s``
measures, is the subtree of ``MainWindow._on_job_succeeded`` and of the synchronous start. It
slows the run, so do not read the timings of a profiled run as measurements.

Exit codes: 0 when every interaction stayed within ``--threshold-s``, 1 when one did not or
when an interaction failed (one ``error:`` line on stderr and no result), 2 for a bad argument
(checked before anything runs). The app reports a failed interaction in a modal message box,
which would hold the event loop, and so the tool, until someone closes it. During the
measurement such a box returns at once, and its text and technical detail become the
``error:`` line. A job that exceeds the time limit (600 s) still ends in a ``TimeoutError``;
on Windows a temporary folder with the files that this job still has open can then stay behind.
"""

from __future__ import annotations

import argparse
import cProfile
import io
import json
import logging
import math
import pstats
import sys
import tempfile
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any
from unittest import mock

if TYPE_CHECKING:
    import trimesh
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.analysis_resolution import AnalysisResolution
    from mrfoundry.app.main_window import MainWindow

THRESHOLD_S = 1.0
INTERACTIONS = (
    "import_stl",
    "import_step",
    "open_project",
    "start_analysis",
    "show_stored_field",
    "save",
    "export_report",
)
_IMPORTS = ("import_stl", "import_step")
_PROFILED = ("import_stl", "import_step", "open_project")
DEFAULT_PROFILE_TOP = 20
_STEP_SUFFIXES = (".step", ".stp")
BLOCK_EXTENTS_MM = (200.0, 150.0, 100.0)
"""Edge lengths of the generated block. A bench value, not a casting dimension."""
MAX_SUBDIVISIONS = 9
"""Largest ``--generate`` level (12 * 4**9 = 3 145 728 triangles)."""
_WAIT_TIMEOUT_S = 600.0
_POLL_INTERVAL_S = 0.001


class InteractionError(RuntimeError):
    """An interaction could not be measured; the message is the ``error:`` line."""


@dataclass(frozen=True)
class Measurement:
    """Blocking of the GUI thread during one interaction, in seconds."""

    name: str
    call_s: float
    max_event_s: float
    total_s: float

    @property
    def blocked_s(self) -> float:
        """The longest stretch the GUI thread processed no events."""
        return max(self.call_s, self.max_event_s)


@dataclass(frozen=True)
class Run:
    """One pass over the interactions, and what the model and the field were like."""

    measurements: list[Measurement]
    triangles: int
    grid_shape: tuple[int, int, int]

    @property
    def cells(self) -> int:
        """Cells of the field's grid."""
        return math.prod(self.grid_shape)


def triangle_count(subdivisions: int) -> int:
    """Triangles of the generated block after ``subdivisions`` midpoint subdivisions."""
    return int(12 * 4**subdivisions)


def make_tessellated_block(subdivisions: int) -> trimesh.Trimesh:
    """A watertight box of :data:`BLOCK_EXTENTS_MM` (mm) with ``12 * 4**subdivisions`` triangles.

    Generated, so no casting model is needed in the repository. Each subdivision splits every
    triangle in four: the mesh grows while the solid, and so the field, stays the same.
    """
    import trimesh

    if not 0 <= subdivisions <= MAX_SUBDIVISIONS:
        raise ValueError(f"subdivisions must be 0..{MAX_SUBDIVISIONS}, got {subdivisions}")
    mesh = trimesh.creation.box(extents=list(BLOCK_EXTENTS_MM))
    for _ in range(subdivisions):
        mesh = mesh.subdivide()
    assert isinstance(mesh, trimesh.Trimesh)
    return mesh


def write_tessellated_block(path: Path, subdivisions: int) -> int:
    """Write the generated block as binary STL in mm; return its triangle count."""
    mesh = make_tessellated_block(subdivisions)
    mesh.export(path, file_type="stl")
    return len(mesh.faces)


def peak_working_set_bytes() -> int | None:
    """Peak working set of this process in bytes, or ``None`` where it cannot be read."""
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        class Counters(ctypes.Structure):
            _fields_ = (
                ("cb", wintypes.DWORD),
                ("PageFaultCount", wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            )

        counters = Counters()
        counters.cb = ctypes.sizeof(Counters)
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        psapi = ctypes.WinDLL("psapi", use_last_error=True)
        kernel.GetCurrentProcess.restype = wintypes.HANDLE
        psapi.GetProcessMemoryInfo.argtypes = (
            wintypes.HANDLE,
            ctypes.POINTER(Counters),
            wintypes.DWORD,
        )
        ok = psapi.GetProcessMemoryInfo(
            kernel.GetCurrentProcess(), ctypes.byref(counters), counters.cb
        )
        return int(counters.PeakWorkingSetSize) if ok else None
    try:
        import resource
    except ImportError:
        return None
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return int(peak) * (1 if sys.platform == "darwin" else 1024)


def interactions_for(model: Path | None) -> tuple[str, ...]:
    """The interactions measured for ``model`` (``None``: the T0 solids, STL and STEP)."""
    if model is None:
        return INTERACTIONS
    kind = "import_step" if model.suffix.lower() in _STEP_SUFFIXES else "import_stl"
    return tuple(name for name in INTERACTIONS if name not in _IMPORTS or name == kind)


def run_interaction(
    app: QApplication,
    window: MainWindow,
    name: str,
    start: Callable[[], bool],
    profiler: cProfile.Profile | None = None,
) -> Measurement:
    """Start ``start`` (it returns whether a job started) and pump events until it ends.

    ``profiler`` (if given) is enabled for the profiled interactions only, on this thread.
    """
    if profiler is None or name not in _PROFILED:
        return _run_interaction(app, window, name, start)
    profiler.enable()
    try:
        return _run_interaction(app, window, name, start)
    finally:
        profiler.disable()


def _run_interaction(
    app: QApplication, window: MainWindow, name: str, start: Callable[[], bool]
) -> Measurement:
    began = time.perf_counter()
    started = start()
    call_s = time.perf_counter() - began
    if not started:
        raise InteractionError(f"{name}: the interaction did not start")
    max_event_s = 0.0
    deadline = began + _WAIT_TIMEOUT_S
    while window.is_busy:
        if time.perf_counter() > deadline:
            raise TimeoutError(f"{name}: the background job did not finish")
        before = time.perf_counter()
        app.processEvents()
        max_event_s = max(max_event_s, time.perf_counter() - before)
        time.sleep(_POLL_INTERVAL_S)
    before = time.perf_counter()
    app.processEvents()  # queued clean-up after the job
    max_event_s = max(max_event_s, time.perf_counter() - before)
    return Measurement(name, call_s, max_event_s, time.perf_counter() - began)


def run_sync(app: QApplication, name: str, action: Callable[[], bool]) -> Measurement:
    """Run an interaction that happens entirely on the GUI thread (no background job)."""
    began = time.perf_counter()
    done = action()
    call_s = time.perf_counter() - began
    if not done:
        raise InteractionError(f"{name}: the interaction did not run")
    before = time.perf_counter()
    app.processEvents()
    max_event_s = time.perf_counter() - before
    return Measurement(name, call_s, max_event_s, time.perf_counter() - began)


def _wait(app: QApplication, window: MainWindow) -> None:
    deadline = time.perf_counter() + _WAIT_TIMEOUT_S
    while window.is_busy:
        if time.perf_counter() > deadline:
            raise TimeoutError("the background job did not finish")
        app.processEvents()
        time.sleep(_POLL_INTERVAL_S)


def _delete_window(app: QApplication, window: MainWindow) -> None:
    """Close ``window`` and delete it with its widgets; ``close()`` alone only hides it.

    A window left alive still follows the application's language and holds its model. When its
    job still runs (after a ``TimeoutError``), the window refuses to close and is left alive:
    Qt aborts the process when a running thread is destroyed.
    """
    from PySide6.QtCore import QCoreApplication, QEvent

    window.close()
    app.processEvents()
    if window.is_busy:
        return
    window.deleteLater()
    # ``processEvents`` does not deliver this event outside an event loop.
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


@contextmanager
def _recorded_dialogs() -> Iterator[list[str]]:
    """Make every message box return at once and record its text, until the block ends.

    ``QMessageBox.exec`` runs its own event loop inside the ``processEvents()`` call that
    delivered the job's failure, so the time limit of the waiting loop is never checked.
    """
    from PySide6.QtWidgets import QMessageBox

    shown: list[str] = []
    ok = QMessageBox.StandardButton.Ok

    def exec_box(box: QMessageBox) -> int:
        shown.append(f"{box.text()} {box.detailedText()}")
        return int(ok.value)

    def static_box(*args: Any, **kwargs: Any) -> QMessageBox.StandardButton:
        texts = [arg for arg in args if isinstance(arg, str)]
        shown.append(texts[-1] if texts else "")
        return ok

    def question_box(*args: Any, **kwargs: Any) -> QMessageBox.StandardButton:
        static_box(*args, **kwargs)
        return QMessageBox.StandardButton.Discard  # lets a window with changes close

    replacements: dict[str, Any] = {"exec": exec_box, "question": staticmethod(question_box)}
    for name in ("warning", "critical", "information"):
        replacements[name] = staticmethod(static_box)
    with mock.patch.multiple(QMessageBox, **replacements):
        yield shown


@contextmanager
def _dialog_is_failure(name: str, dialogs: list[str]) -> Iterator[None]:
    """Raise :class:`InteractionError` with the dialog's text when ``name`` showed one."""
    try:
        yield
    except InteractionError:
        if not dialogs:
            raise
    if dialogs:
        raise InteractionError(f"{name}: {' '.join(dialogs[0].split())}")


@contextmanager
def _logged_failures_hidden() -> Iterator[None]:
    """Keep the app's logged tracebacks off stderr; its other log lines still go there.

    The app logs a failure with its traceback and shows it in a dialog. The ``error:`` line
    has the dialog's text and the error's type and message.
    """
    handler = logging.StreamHandler()
    handler.setLevel(logging.WARNING)
    handler.addFilter(lambda record: record.exc_info is None)
    logger = logging.getLogger("mrfoundry")
    logger.addHandler(handler)
    try:
        yield
    finally:
        logger.removeHandler(handler)


def view_3d_available() -> bool:
    """Whether the 3D view can render here (a QApplication must exist)."""
    from mrfoundry.app.opengl import probe_opengl

    return probe_opengl().available


def measure_once(
    app: QApplication,
    directory: Path,
    *,
    view_3d: bool,
    model: Path | None = None,
    unit: str | None = "mm",
    resolution: AnalysisResolution | None = None,
    profiler: cProfile.Profile | None = None,
) -> Run:
    """Run every interaction once in a fresh window; model files go to ``directory``.

    ``model`` is a model file to measure instead of the T0 solids; ``unit`` is the STL unit.
    The window is deleted at the end, after the last measurement, also when one raises.
    """
    import trimesh
    from PySide6.QtCore import QSettings

    from mrfoundry.app.analysis_resolution import AUTOMATIC
    from mrfoundry.app.main import create_main_window
    from mrfoundry.cad import make_box_with_cylinder, write_step

    resolution = resolution or AUTOMATIC
    if model is None:
        step = directory / "t0_housing.step"
        write_step(make_box_with_cylinder(), step)
        stl = directory / "t0_block.stl"
        trimesh.creation.box(extents=[100.0, 80.0, 50.0]).export(stl, file_type="stl")
        setup_model, setup_unit = step, None
    else:
        step = stl = setup_model = model
        setup_unit = None if model.suffix.lower() in _STEP_SUFFIXES else unit
    project = directory / "bench.mrcast"
    report = directory / "bench.html"

    settings = QSettings(str(directory / "settings.ini"), QSettings.Format.IniFormat)
    with _recorded_dialogs() as dialogs:
        window = create_main_window(app, settings, language="en", view_3d=view_3d)
        try:
            if view_3d:
                window.show()
            app.processEvents()
            # Set-up, not measured: the project file the later interactions need.
            with _dialog_is_failure("set-up project", dialogs):
                if not window.create_project(setup_model, setup_unit, project):
                    raise InteractionError("cannot create the set-up project")
                _wait(app, window)
            measurements: list[Measurement] = []
            for name in interactions_for(model):
                with _dialog_is_failure(name, dialogs):
                    if name == "import_stl":
                        measurements.append(
                            run_interaction(
                                app, window, name, lambda: window.load_model(stl, unit), profiler
                            )
                        )
                    elif name == "import_step":
                        measurements.append(
                            run_interaction(
                                app, window, name, lambda: window.load_model(step), profiler
                            )
                        )
                    elif name == "open_project":
                        measurements.append(
                            run_interaction(
                                app, window, name, lambda: window.open_project(project), profiler
                            )
                        )
                    elif name == "start_analysis":
                        measurements.append(
                            run_interaction(
                                app, window, name, lambda: window.start_analysis(resolution)
                            )
                        )
                    elif name == "show_stored_field":
                        measurements.append(
                            run_sync(app, name, lambda: window.show_stored_analysis(0))
                        )
                    elif name == "save":
                        measurements.append(
                            run_interaction(app, window, name, window.save_current_project)
                        )
                    else:
                        measurements.append(
                            run_interaction(app, window, name, lambda: window.export_report(report))
                        )
            surface = window.surface_mesh
            shown = window.shown_analysis
            if surface is None or shown is None:
                raise InteractionError("no model or field is shown at the end of the run")
            shape = shown.field.grid.shape
            return Run(
                measurements, len(surface.faces), (int(shape[0]), int(shape[1]), int(shape[2]))
            )
        finally:
            _delete_window(app, window)


def measure(
    repeat: int = 1,
    *,
    view_3d: bool | None = None,
    model: Path | None = None,
    unit: str | None = "mm",
    spacing_mm: float | None = None,
    threshold_s: float = THRESHOLD_S,
    profiler: cProfile.Profile | None = None,
) -> dict[str, object]:
    """Run the interactions ``repeat`` times; return the result as a JSON-ready dict.

    ``threshold_s`` is only recorded in the result; pass the same value to :func:`violations`.
    """
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.analysis_resolution import AnalysisResolution

    app = QApplication.instance() or QApplication([])
    assert isinstance(app, QApplication)
    if view_3d is None:
        view_3d = view_3d_available()
    resolution = AnalysisResolution(spacing_mm=spacing_mm)
    runs: list[Run] = []
    # After a TimeoutError the job still runs. Windows then does not delete a file that the job has
    # open, and that error would hide the TimeoutError.
    with tempfile.TemporaryDirectory(prefix="mrf-bench-gui-", ignore_cleanup_errors=True) as tmp:
        for index in range(repeat):
            directory = Path(tmp) / str(index)
            directory.mkdir()
            runs.append(
                measure_once(
                    app,
                    directory,
                    view_3d=view_3d,
                    model=model,
                    unit=unit,
                    resolution=resolution,
                    profiler=profiler,
                )
            )
    interactions = {}
    for position, name in enumerate(interactions_for(model)):
        samples = [run.measurements[position] for run in runs]
        interactions[name] = {
            "max_blocked_s": max(s.blocked_s for s in samples),
            "blocked_s": [s.blocked_s for s in samples],
            "runs": [asdict(s) for s in samples],
        }
    return {
        "threshold_s": threshold_s,
        "view_3d": view_3d,
        "render_measured": view_3d,
        "platform": QApplication.platformName(),
        "repeat": repeat,
        "model": None if model is None else model.name,
        "spacing_mm": spacing_mm,
        "triangles": runs[-1].triangles,
        "grid_shape": list(runs[-1].grid_shape),
        "cells": runs[-1].cells,
        "peak_working_set_bytes": peak_working_set_bytes(),
        "interactions": interactions,
    }


def violations(result: dict[str, object], threshold_s: float = THRESHOLD_S) -> list[str]:
    """Names of the interactions whose longest blocking exceeds ``threshold_s``."""
    interactions = result["interactions"]
    assert isinstance(interactions, dict)
    return [name for name, data in interactions.items() if data["max_blocked_s"] > threshold_s]


def profile_report(profiler: cProfile.Profile, top: int) -> str:
    """The ``top`` functions of ``profiler`` by cumulative time, as text."""
    stream = io.StringIO()
    pstats.Stats(profiler, stream=stream).sort_stats("cumulative").print_stats(top)
    return stream.getvalue()


def _whole_number(text: str) -> int:
    try:
        return int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a whole number: {text!r}") from None


def _positive_int(text: str) -> int:
    """``argparse`` type: a whole number of at least 1."""
    value = _whole_number(text)
    if value < 1:
        raise argparse.ArgumentTypeError(f"must be at least 1, got {text!r}")
    return value


def _subdivisions(text: str) -> int:
    """``argparse`` type: a whole number from 0 to :data:`MAX_SUBDIVISIONS`."""
    value = _whole_number(text)
    if not 0 <= value <= MAX_SUBDIVISIONS:
        raise argparse.ArgumentTypeError(f"must be 0..{MAX_SUBDIVISIONS}, got {text!r}")
    return value


def _positive_float(text: str) -> float:
    """``argparse`` type: a finite number above zero."""
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a number: {text!r}") from None
    if not math.isfinite(value) or value <= 0:
        raise argparse.ArgumentTypeError(f"must be positive and finite, got {text!r}")
    return value


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument(
        "--repeat", type=_positive_int, default=3, help="number of runs (default 3)"
    )
    parser.add_argument("--no-3d", action="store_true", help="build the window without the 3D view")
    parser.add_argument(
        "--threshold-s",
        type=_positive_float,
        default=THRESHOLD_S,
        help=f"longest allowed blocking of the GUI thread, s (default {THRESHOLD_S})",
    )
    parser.add_argument("--out", type=Path, help="write the JSON result to this file")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--model", type=Path, help="measure this STL or STEP file")
    source.add_argument(
        "--generate",
        type=_subdivisions,
        metavar="K",
        help=f"measure a generated block of 12*4**K triangles (K 0..{MAX_SUBDIVISIONS})",
    )
    parser.add_argument(
        "--profile",
        type=Path,
        metavar="PATH",
        help="write a cProfile dump of import and open project to PATH; print the top to stderr",
    )
    parser.add_argument(
        "--profile-top",
        type=_positive_int,
        default=DEFAULT_PROFILE_TOP,
        metavar="N",
        help=f"functions to print with --profile (default {DEFAULT_PROFILE_TOP})",
    )
    parser.add_argument("--unit", default="mm", help="unit of an STL model (default mm)")
    parser.add_argument("--spacing-mm", type=_positive_float, help="voxel size of the analysis, mm")
    args = parser.parse_args(argv)
    view_3d = False if args.no_3d else None
    # As in measure(): a job that still runs can have the model open.
    with tempfile.TemporaryDirectory(
        prefix="mrf-bench-gui-model-", ignore_cleanup_errors=True
    ) as tmp:
        model = args.model
        if args.generate is not None:
            model = Path(tmp) / f"block_{triangle_count(args.generate)}.stl"
            write_tessellated_block(model, args.generate)
        profiler = None if args.profile is None else cProfile.Profile()
        try:
            with _logged_failures_hidden():
                result = measure(
                    args.repeat,
                    view_3d=view_3d,
                    model=model,
                    unit=args.unit,
                    spacing_mm=args.spacing_mm,
                    threshold_s=args.threshold_s,
                    profiler=profiler,
                )
        except InteractionError as error:
            print(f"error: {error}", file=sys.stderr)
            return 1
    if profiler is not None:
        profiler.dump_stats(str(args.profile))
        print(profile_report(profiler, args.profile_top), file=sys.stderr)
    text = json.dumps(result, indent=2)
    print(text)
    if args.out is not None:
        args.out.write_text(text + "\n", encoding="utf-8")
    bad = violations(result, args.threshold_s)
    if bad:
        print(f"over {args.threshold_s} s: {', '.join(bad)}", file=sys.stderr)
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
