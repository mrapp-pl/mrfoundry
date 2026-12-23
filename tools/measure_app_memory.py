"""Measure the memory the desktop app and the operating system need while a computation runs.

Usage::

    uv run python tools/measure_app_memory.py [--job-mib 256] [--out memory.md]
    uv run python tools/measure_app_memory.py --model part.step [--out memory.json]
    uv run python tools/measure_app_memory.py --model part.stl --unit mm

A future memory budget for heavy computations is "physical memory minus a reserve" for the
app and the operating system. This tool measures what that reserve has to cover; it does not
compute a reserve and holds no reserve value (``docs/measurements/memory-reserve.md``).

The tool runs three processes besides itself, so each number belongs to one of them:

1. A preparation child writes the demo model and creates a ``.mrcast`` project from it with
   ``mrf import``. By default the model is the T4 placeholder of
   ``tools/make_placeholder_models.py`` (the ribbed plate): it has the largest bounding box
   and volume of the demo models the repository can generate (the T1 placeholder and the T0
   solids of ``tools/make_t0_models.py`` are smaller), and the size of the part is what sets
   the analysis grid at a given voxel size. ``--model PATH`` uses an STL or STEP file of
   your own instead.
2. The app child starts the desktop app's main window the way ``tools/bench_gui.py`` does
   (``mrfoundry.app.main.create_main_window``, in English, with its own settings file; the
   app's start-up logging is not set up), shows it, opens the project and shows the model in
   the 3D view. On Linux without ``DISPLAY`` and ``WAYLAND_DISPLAY`` it uses Qt's ``offscreen``
   platform unless ``QT_QPA_PLATFORM`` is set. The 3D view is built only where OpenGL works
   (``mrfoundry.app.opengl.probe_opengl``), as in ``tools/bench_gui.py``; the table states
   whether it was (``view_3d``). Run the tool under ``xvfb-run -a`` on a Linux machine
   without a screen to include the view. The child keeps processing Qt events until the end.
3. The job child is a dummy background job: it allocates ``--job-mib`` MiB, writes one byte
   to every page so the memory is really used, and holds it until the tool has sampled.
   It is a separate process so that its memory does not count in the app's peak.

The tool reads, from the operating system:

* ``physical_memory_bytes``: the physical memory the OS can use (``MemTotal`` of
  ``/proc/meminfo`` on Linux, ``PhysicalTotal`` of ``GetPerformanceInfo`` on Windows);
* ``committed_before_open_bytes``, ``committed_project_open_bytes`` and
  ``committed_during_job_bytes``: the system's committed memory (``Committed_AS`` on Linux,
  the commit charge ``CommitTotal`` on Windows) with the app started and no project open,
  with the project open and shown, and while the dummy job holds its memory;
* ``app_peak_working_set_bytes``: the peak working set of the app child at the end of the
  run (``VmHWM`` of ``/proc/self/status`` on Linux, ``PeakWorkingSetSize`` on Windows);
* ``job_peak_working_set_bytes``: the same peak of the job child, after it touched its
  memory (a check that the job really used ``job_requested_bytes``).

``job_requested_bytes`` is the size asked with ``--job-mib``, the only number that does not
come from the operating system. Committed memory is system-wide, so other programs change
it too: run the tool on an otherwise idle machine. In a container, ``/proc/meminfo`` shows
the machine's values, not the container's memory limit.

The tool prints one Markdown table. ``--out PATH`` also writes it, as Markdown for ``.md``
and as JSON for ``.json``. Exit codes: 0 when the table was written, 1 when the measurement
failed (one ``error:`` line, also when ``--out`` cannot be written at the end; when the
stderr of a failed child does not end with an ``error:`` line, its last lines follow,
indented), 2 for a bad argument (checked before anything runs). The app child turns any
message box into an error instead of waiting for a click.
Linux and Windows only.
"""

from __future__ import annotations

import argparse
import contextlib
import importlib.util
import json
import math
import mmap
import os
import queue
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Sequence
from pathlib import Path
from types import ModuleType
from typing import IO, Any

from mrfoundry.core.units import LENGTH_UNITS

_TOOLS_DIR = Path(__file__).resolve().parent

DEFAULT_JOB_MIB = 256
"""Size of the dummy background job, MiB. A tool parameter, not a physical constant."""
DEFAULT_TIMEOUT_S = 300.0
"""How long the tool waits for each step of a child process, s."""
_OPEN_WAIT_FACTOR = 2
"""The tool waits this many time limits for the app to open the project."""
_POLL_MAX_MS = 2**31 - 1
"""The longest wait of ``poll()``, ms: a C ``int``. ``subprocess`` waits with it on Linux; the
other wait calls the tool uses take longer waits on Linux and Windows."""
MAX_TIMEOUT_S = _POLL_MAX_MS // 1000 // _OPEN_WAIT_FACTOR
"""The largest ``--timeout-s``, s: the longest wait of the tool still fits every wait call."""
DEFAULT_PART = "t4"
"""The placeholder part of ``tools/make_placeholder_models.py`` measured by default."""
STDERR_TAIL_LINES = 8
"""How many of the last non-empty stderr lines of a failed child its error shows at most."""
MIB_BYTES = 1024 * 1024
OUT_SUFFIXES = (".md", ".json")
_STEP_SUFFIXES = (".step", ".stp")
MODEL_SUFFIXES = (".stl", *_STEP_SUFFIXES)

_POLL_INTERVAL_S = 0.01
_CHILD_DECODE_ERRORS = "backslashreplace"
"""A byte of a child's output that is not UTF-8 is shown as ``\\xb3``: native libraries can
write text in another encoding, and it must not hide the cause of a failure."""

ROWS = (
    "physical_memory_bytes",
    "app_peak_working_set_bytes",
    "committed_before_open_bytes",
    "committed_project_open_bytes",
    "committed_during_job_bytes",
    "job_requested_bytes",
    "job_peak_working_set_bytes",
)
"""The rows of the table, in order. Every value is in bytes."""

ROW_MEANINGS = {
    "physical_memory_bytes": "physical memory the OS can use",
    "app_peak_working_set_bytes": "peak working set of the app process",
    "committed_before_open_bytes": "system committed memory, app started, no project",
    "committed_project_open_bytes": "system committed memory, project open and shown",
    "committed_during_job_bytes": "system committed memory while the dummy job holds its memory",
    "job_requested_bytes": "memory the dummy job allocates and touches (--job-mib)",
    "job_peak_working_set_bytes": "peak working set of the dummy job process",
}

# Lines the children print on stdout to tell the parent where they are.
_READY = "ready"
_OPENED = "opened"
_TOUCHED = "touched"
_RESULT = "result "
# Lines the parent sends to the app child.
_OPEN = "open"
_QUIT = "quit"


class MeasurementError(RuntimeError):
    """The measurement could not be made; the message follows ``error:``."""


# ---------------------------------------------------------------------------
# Reading memory from the operating system
# ---------------------------------------------------------------------------


def _load_tool(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, _TOOLS_DIR / f"{name}.py")
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load tools/{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault(spec.name, module)
    spec.loader.exec_module(module)
    return sys.modules[spec.name]


def peak_working_set_bytes() -> int | None:
    """Peak working set of this process in bytes, or ``None`` when it cannot be read.

    Linux: ``VmHWM`` (``bench_project_io.linux_peak_rss_bytes``), which a child does not
    inherit from its parent, unlike ``getrusage``. Windows: ``PeakWorkingSetSize``
    (``bench_edt.native_peak_memory``).
    """
    if sys.platform.startswith("linux"):
        peak: int | None = _load_tool("bench_project_io").linux_peak_rss_bytes()
        return peak
    if sys.platform == "win32":
        value, _source = _load_tool("bench_edt").native_peak_memory()
        return None if value is None else int(value)
    return None


def parse_meminfo(text: str) -> dict[str, int]:
    """The ``kB`` fields of a Linux ``/proc/meminfo`` text, in bytes, by name."""
    fields: dict[str, int] = {}
    for line in text.splitlines():
        name, _, rest = line.partition(":")
        parts = rest.split()
        if len(parts) == 2 and parts[1] == "kB" and parts[0].isdigit():
            fields[name.strip()] = int(parts[0]) * 1024
    return fields


def _windows_performance_info() -> tuple[int, int]:
    """``(CommitTotal, PhysicalTotal)`` in bytes from ``GetPerformanceInfo`` (Windows)."""
    if sys.platform != "win32":
        raise OSError(f"GetPerformanceInfo is Windows only, not {sys.platform!r}")
    import ctypes
    from ctypes import wintypes

    class PerformanceInformation(ctypes.Structure):
        _fields_ = (
            ("cb", wintypes.DWORD),
            ("CommitTotal", ctypes.c_size_t),
            ("CommitLimit", ctypes.c_size_t),
            ("CommitPeak", ctypes.c_size_t),
            ("PhysicalTotal", ctypes.c_size_t),
            ("PhysicalAvailable", ctypes.c_size_t),
            ("SystemCache", ctypes.c_size_t),
            ("KernelTotal", ctypes.c_size_t),
            ("KernelPaged", ctypes.c_size_t),
            ("KernelNonpaged", ctypes.c_size_t),
            ("PageSize", ctypes.c_size_t),
            ("HandleCount", wintypes.DWORD),
            ("ProcessCount", wintypes.DWORD),
            ("ThreadCount", wintypes.DWORD),
        )

    info = PerformanceInformation()
    info.cb = ctypes.sizeof(PerformanceInformation)
    psapi = ctypes.WinDLL("psapi", use_last_error=True)
    psapi.GetPerformanceInfo.argtypes = (
        ctypes.POINTER(PerformanceInformation),
        wintypes.DWORD,
    )
    psapi.GetPerformanceInfo.restype = wintypes.BOOL
    if not psapi.GetPerformanceInfo(ctypes.byref(info), info.cb):
        raise OSError(ctypes.get_last_error(), "GetPerformanceInfo failed")
    # CommitTotal and PhysicalTotal are counted in pages.
    return int(info.CommitTotal) * int(info.PageSize), int(info.PhysicalTotal) * int(info.PageSize)


def system_memory_bytes() -> tuple[int, int]:
    """``(committed, physical)`` memory of the system in bytes, read from the OS.

    Linux: ``Committed_AS`` and ``MemTotal`` of ``/proc/meminfo``. Windows: ``CommitTotal``
    (the commit charge) and ``PhysicalTotal`` of ``GetPerformanceInfo``.

    Raises:
        MeasurementError: on another platform, or when the values cannot be read.
    """
    if sys.platform.startswith("linux"):
        try:
            text = Path("/proc/meminfo").read_text(encoding="ascii", errors="replace")
        except OSError as error:
            raise MeasurementError(f"cannot read /proc/meminfo: {error}") from error
        fields = parse_meminfo(text)
        if "Committed_AS" not in fields or "MemTotal" not in fields:
            raise MeasurementError("/proc/meminfo has no Committed_AS or MemTotal line")
        return fields["Committed_AS"], fields["MemTotal"]
    if sys.platform == "win32":
        try:
            return _windows_performance_info()
        except OSError as error:
            raise MeasurementError(f"cannot read the commit charge: {error}") from error
    raise MeasurementError(f"unsupported platform {sys.platform!r}: Linux and Windows only")


# ---------------------------------------------------------------------------
# Child processes
# ---------------------------------------------------------------------------


def _prepare(model: Path | None, unit: str, directory: Path) -> int:
    """Preparation child: write the demo model (if none is given) and create the project."""
    from mrfoundry.app.cli import main as mrf

    if model is None:
        model = _load_tool("make_placeholder_models").write_placeholder_models(
            directory, [DEFAULT_PART]
        )[0]
    assert model is not None
    argv = ["import", str(model), "-o", str(directory / "project.mrcast"), "--force"]
    if model.suffix.lower() not in _STEP_SUFFIXES:
        argv += ["--unit", unit]
    return mrf(argv)


def _stdin_lines() -> queue.Queue[str]:
    """Read stdin lines in a thread, so the Qt event loop keeps running while waiting.

    The thread reads a private duplicate of stdin, and descriptor 0 becomes the null device.
    A process started later (the STEP reader of ``mrfoundry.cad``) gets the standard input of
    this one. On Windows such a process would hang in its start-up if that were the pipe the
    thread is waiting on (#2072). Call this before anything can start a process.
    """
    lines: queue.Queue[str] = queue.Queue()
    commands = os.dup(0)  # not inheritable
    null = os.open(os.devnull, os.O_RDONLY)
    os.dup2(null, 0)  # on Windows this also sets the standard input handle of the process
    os.close(null)

    def read() -> None:
        with open(commands, encoding="utf-8") as stream:
            for line in stream:
                lines.put(line.strip())
        lines.put(_QUIT)

    threading.Thread(target=read, daemon=True).start()
    return lines


def _suppress_dialogs(shown: list[str]) -> None:
    """Make every message box return at once and record its text in ``shown``.

    A modal dialog would block the event loop, and so the tool, until someone clicks it.
    The app reports a failed open in such a dialog; the worker turns it into an error.
    """
    from PySide6.QtWidgets import QMessageBox

    ok = QMessageBox.StandardButton.Ok

    def exec_box(box: QMessageBox) -> int:
        shown.append(box.text())
        return int(ok.value)

    def static_box(*args: Any, **kwargs: Any) -> QMessageBox.StandardButton:
        texts = [arg for arg in args if isinstance(arg, str)]
        shown.append(texts[-1] if texts else "")
        return ok

    QMessageBox.exec = exec_box  # type: ignore[method-assign, assignment]
    for name in ("warning", "critical", "information", "question"):
        setattr(QMessageBox, name, staticmethod(static_box))


def _app_worker(project: Path, settings_dir: Path, timeout_s: float) -> int:
    """App child: start the app, open ``project`` when told, report the peak at the end.

    It waits for commands without a time limit: when the parent goes away, stdin closes and
    the worker ends. Only opening the project has the limit ``timeout_s``.
    """
    commands = _stdin_lines()  # first: nothing has started a process yet
    if (
        sys.platform.startswith("linux")
        and not os.environ.get("QT_QPA_PLATFORM")
        and not os.environ.get("DISPLAY")
        and not os.environ.get("WAYLAND_DISPLAY")
    ):
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main import create_main_window
    from mrfoundry.app.opengl import probe_opengl

    app = QApplication([sys.argv[0]])
    dialogs: list[str] = []
    _suppress_dialogs(dialogs)
    view_3d = probe_opengl().available
    settings = QSettings(str(settings_dir / "settings.ini"), QSettings.Format.IniFormat)
    window = create_main_window(app, settings, language="en", view_3d=view_3d)
    window.show()
    app.processEvents()

    def next_command() -> str:
        while True:
            try:
                return commands.get_nowait()
            except queue.Empty:
                app.processEvents()
                time.sleep(_POLL_INTERVAL_S)

    print(_READY, flush=True)
    if next_command() != _OPEN:
        return 1
    if not window.open_project(project):
        print("error: the app did not start opening the project", file=sys.stderr)
        return 1
    deadline = time.monotonic() + timeout_s
    while window.is_busy:
        if time.monotonic() > deadline:
            print(f"error: the app did not open the project within {timeout_s} s", file=sys.stderr)
            return 1
        app.processEvents()
        time.sleep(_POLL_INTERVAL_S)
    app.processEvents()
    surface = window.surface_mesh
    opened = window.project_path
    if dialogs or surface is None or opened is None or opened.resolve() != project.resolve():
        reason = dialogs[-1].replace("\n", " ") if dialogs else "it is not open after the job"
        print(f"error: the app did not open the project: {reason}", file=sys.stderr)
        return 1
    print(_OPENED, flush=True)
    next_command()  # quit, sent after the dummy job was sampled
    result = {
        "app_peak_working_set_bytes": peak_working_set_bytes(),
        "view_3d": view_3d,
        "qt_platform": QApplication.platformName(),
        "model_triangle_count": len(surface.faces),
    }
    window.close()
    app.processEvents()
    print(_RESULT + json.dumps(result), flush=True)
    return 0


def touch_memory(size_bytes: int) -> bytearray:
    """Allocate ``size_bytes`` and write one byte to every page, so each page is used."""
    block = bytearray(size_bytes)
    page = mmap.PAGESIZE
    block[::page] = b"\x01" * len(range(0, size_bytes, page))
    return block


def _job_worker(size_bytes: int) -> int:
    """Job child: hold ``size_bytes`` of touched memory until stdin closes."""
    block = touch_memory(size_bytes)
    print(_TOUCHED + " " + json.dumps({"job_peak_working_set_bytes": peak_working_set_bytes()}))
    sys.stdout.flush()
    sys.stdin.read()
    del block
    return 0


def _stderr_cause(stderr: str) -> str:
    """What a failed child's ``stderr`` says, to append to the error message, or ``""``.

    A last line that starts with ``error:`` is the child's own message and is shown alone.
    Otherwise (a Qt or interpreter failure) the cause can be above the last line, so up to
    ``STDERR_TAIL_LINES`` non-empty lines are shown, each indented on its own line (a
    single line stays on the line of the message). The child's ``error:`` is left out: the tool
    prints its own.
    """
    lines = [line.rstrip() for line in stderr.splitlines() if line.strip()]
    if not lines:
        return ""
    count = 1 if lines[-1].lstrip().startswith("error:") else STDERR_TAIL_LINES
    tail = [
        line.strip().removeprefix("error:").strip() if line.lstrip().startswith("error:") else line
        for line in lines[-count:]
    ]
    if len(tail) == 1:
        return ": " + tail[0].strip()
    return ":" + "".join(f"\n  {line}" for line in tail)


class _Child:
    """A child process of this tool that talks over stdin and stdout lines."""

    def __init__(self, args: list[str], name: str, timeout_s: float, env: dict[str, str]):
        self.name = name
        self.timeout_s = timeout_s
        # Closed in close(); the child writes to it for its whole life.
        self._stderr: IO[str] = tempfile.TemporaryFile(  # noqa: SIM115
            mode="w+", encoding="utf-8", errors=_CHILD_DECODE_ERRORS
        )
        self.process = subprocess.Popen(
            [sys.executable, str(Path(__file__).resolve()), *args],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=self._stderr,
            text=True,
            encoding="utf-8",
            errors=_CHILD_DECODE_ERRORS,
            env=env,
        )
        self._lines: queue.Queue[str | None] = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        assert self.process.stdout is not None
        for line in self.process.stdout:
            self._lines.put(line.rstrip("\n"))
        self._lines.put(None)

    def _failure(self, what: str) -> MeasurementError:
        self.process.kill()
        self.process.wait()
        self._stderr.seek(0)
        return MeasurementError(f"the {self.name} {what}{_stderr_cause(self._stderr.read())}")

    def expect(self, prefix: str, timeout_s: float | None = None) -> str:
        """Wait for the next stdout line that starts with ``prefix``; return the rest.

        ``timeout_s`` replaces the child's own time limit for this one wait.
        """
        limit_s = self.timeout_s if timeout_s is None else timeout_s
        deadline = time.monotonic() + limit_s
        while True:
            remaining = deadline - time.monotonic()
            try:
                line = self._lines.get(timeout=max(remaining, 0.0))
            except queue.Empty:
                raise self._failure(f"did not answer within {limit_s} s") from None
            if line is None:
                raise self._failure("stopped early")
            if line.startswith(prefix):
                return line[len(prefix) :].strip()

    def send(self, line: str) -> None:
        """Send ``line`` to the child; a child that no longer reads is an error."""
        assert self.process.stdin is not None
        try:
            self.process.stdin.write(line + "\n")
            self.process.stdin.flush()
        except OSError:  # a closed pipe: BrokenPipeError on Linux, EINVAL on Windows
            raise self._failure("stopped early") from None

    def finish(self) -> None:
        """Close stdin and wait for the exit; a non-zero exit is an error."""
        assert self.process.stdin is not None
        with contextlib.suppress(OSError):
            self.process.stdin.close()
        try:
            code = self.process.wait(timeout=self.timeout_s)
        except subprocess.TimeoutExpired:
            raise self._failure(f"did not exit within {self.timeout_s} s") from None
        if code != 0:
            raise self._failure(f"exited with code {code}")

    def close(self) -> None:
        if self.process.poll() is None:
            self.process.kill()
            self.process.wait()
        # A line the dead child did not take is still buffered, so closing can fail too.
        assert self.process.stdin is not None
        with contextlib.suppress(OSError):
            self.process.stdin.close()
        self._stderr.close()


def _run_prepare(
    model: Path | None, unit: str, directory: Path, timeout_s: float, env: dict[str, str]
) -> Path:
    args = ["--prepare-worker", str(directory), "--unit", unit]
    if model is not None:
        args += ["--model", str(model)]
    try:
        completed = subprocess.run(
            [sys.executable, str(Path(__file__).resolve()), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors=_CHILD_DECODE_ERRORS,
            check=False,
            timeout=timeout_s,
            env=env,
        )
    except subprocess.TimeoutExpired:
        raise MeasurementError(f"creating the project took over {timeout_s} s") from None
    project = directory / "project.mrcast"
    if completed.returncode != 0 or not project.is_file():
        raise MeasurementError(f"creating the project failed{_stderr_cause(completed.stderr)}")
    return project


def measure(
    model: Path | None = None,
    *,
    unit: str = "mm",
    job_mib: int = DEFAULT_JOB_MIB,
    timeout_s: float = DEFAULT_TIMEOUT_S,
) -> dict[str, Any]:
    """Run the measurement and return the table as a JSON-ready dict.

    Raises:
        MeasurementError: when a child process fails or a value cannot be read.
    """
    system_memory_bytes()  # fail early on an unsupported platform
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    job_bytes = job_mib * MIB_BYTES
    with tempfile.TemporaryDirectory(prefix="mrf-app-memory-") as tmp:
        directory = Path(tmp)
        project = _run_prepare(model, unit, directory, timeout_s, env)
        settings_dir = directory / "settings"
        settings_dir.mkdir()
        app = _Child(
            [
                "--app-worker",
                str(project),
                "--settings-dir",
                str(settings_dir),
                "--timeout-s",
                str(timeout_s),
            ],
            "app",
            timeout_s,
            env,
        )
        job: _Child | None = None
        try:
            app.expect(_READY)
            committed_before, physical = system_memory_bytes()
            app.send(_OPEN)
            # The app gives up opening after timeout_s and says why; wait a little longer.
            app.expect(_OPENED, _OPEN_WAIT_FACTOR * timeout_s)
            committed_open, _ = system_memory_bytes()
            job = _Child(["--job-worker", str(job_bytes)], "dummy job", timeout_s, env)
            job_result = json.loads(job.expect(_TOUCHED))
            committed_job, _ = system_memory_bytes()
            job.finish()
            app.send(_QUIT)
            app_result = json.loads(app.expect(_RESULT))
            app.finish()
        finally:
            app.close()
            if job is not None:
                job.close()
    rows = {
        "physical_memory_bytes": physical,
        "app_peak_working_set_bytes": app_result["app_peak_working_set_bytes"],
        "committed_before_open_bytes": committed_before,
        "committed_project_open_bytes": committed_open,
        "committed_during_job_bytes": committed_job,
        "job_requested_bytes": job_bytes,
        "job_peak_working_set_bytes": job_result["job_peak_working_set_bytes"],
    }
    missing = [name for name, value in rows.items() if value is None]
    if missing:
        raise MeasurementError(f"the OS gave no value for {', '.join(missing)}")
    return {
        "platform": sys.platform,
        "qt_platform": app_result["qt_platform"],
        "view_3d": app_result["view_3d"],
        "model": DEFAULT_PART + "_placeholder.step" if model is None else model.name,
        "model_triangle_count": app_result["model_triangle_count"],
        "rows": rows,
    }


# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------


def format_markdown(result: dict[str, Any]) -> str:
    """The result as one Markdown table, with the run's context above it."""
    rows = result["rows"]
    lines = [
        f"- platform: {result['platform']}",
        f"- qt_platform: {result['qt_platform']}",
        f"- view_3d: {'yes' if result['view_3d'] else 'no'}",
        f"- model: {result['model']}",
        f"- model_triangle_count: {result['model_triangle_count']}",
        "",
        "| quantity | bytes | MiB | meaning |",
        "|---|---:|---:|---|",
    ]
    for name in ROWS:
        value = int(rows[name])
        lines.append(f"| {name} | {value} | {value / MIB_BYTES:.1f} | {ROW_MEANINGS[name]} |")
    return "\n".join(lines) + "\n"


def format_result(result: dict[str, Any], suffix: str) -> str:
    """The result as JSON for ``.json`` and as Markdown otherwise."""
    if suffix.lower() == ".json":
        return json.dumps(result, indent=2) + "\n"
    return format_markdown(result)


# ---------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------


def _positive_int(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not an integer: {text!r}") from None
    if value < 1:
        raise argparse.ArgumentTypeError(f"must be at least 1, got {value}")
    return value


def _timeout_s(text: str) -> float:
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a number: {text!r}") from None
    if not math.isfinite(value) or value <= 0:
        raise argparse.ArgumentTypeError(f"must be positive and finite, got {text}")
    if value > MAX_TIMEOUT_S:
        raise argparse.ArgumentTypeError(f"must be at most {MAX_TIMEOUT_S} s, got {text}")
    return value


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument(
        "--model",
        type=Path,
        help="measure this STL or STEP file (default: the generated T4 placeholder)",
    )
    parser.add_argument(
        "--unit", default="mm", choices=LENGTH_UNITS, help="unit of an STL model (default mm)"
    )
    parser.add_argument(
        "--job-mib",
        type=_positive_int,
        default=DEFAULT_JOB_MIB,
        help=f"memory of the dummy background job, MiB (default {DEFAULT_JOB_MIB})",
    )
    parser.add_argument(
        "--timeout-s",
        type=_timeout_s,
        default=DEFAULT_TIMEOUT_S,
        help=f"time limit of each step, s (default {DEFAULT_TIMEOUT_S:g}, at most {MAX_TIMEOUT_S})",
    )
    parser.add_argument("--out", type=Path, help="also write the table (.md or .json)")
    parser.add_argument("--prepare-worker", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--app-worker", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--settings-dir", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--job-worker", type=int, help=argparse.SUPPRESS)
    return parser


def _check_out(parser: argparse.ArgumentParser, out: Path | None) -> None:
    """Reject a bad ``--out`` before anything runs."""
    if out is None:
        return
    if out.suffix.lower() not in OUT_SUFFIXES:
        parser.error(f"argument --out: '{out}' must end in .md or .json")
    folder = out.parent
    if not folder.exists():
        parser.error(f"argument --out: folder '{folder}' does not exist")
    if not folder.is_dir():
        parser.error(f"argument --out: '{folder}' is not a directory")
    if out.is_dir():
        parser.error(f"argument --out: '{out}' is a directory, not a file")


def main(argv: Sequence[str] | None = None) -> int:
    """Run the tool and return its exit code."""
    parser = _parser()
    args = parser.parse_args(argv)
    if args.prepare_worker is not None:
        return _prepare(args.model, args.unit, args.prepare_worker)
    if args.app_worker is not None:
        return _app_worker(args.app_worker, args.settings_dir, args.timeout_s)
    if args.job_worker is not None:
        return _job_worker(args.job_worker)
    _check_out(parser, args.out)
    if args.model is not None:
        if args.model.suffix.lower() not in MODEL_SUFFIXES:
            parser.error(f"argument --model: '{args.model}' is not an STL or STEP file")
        if not args.model.is_file():
            parser.error(f"argument --model: file not found: '{args.model}'")
    try:
        result = measure(args.model, unit=args.unit, job_mib=args.job_mib, timeout_s=args.timeout_s)
    except MeasurementError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print(format_markdown(result), end="")
    if args.out is not None:
        try:
            args.out.write_text(format_result(result, args.out.suffix), encoding="utf-8")
        except OSError as error:
            print(f"error: cannot write {args.out}: {error.strerror or error}", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
