"""Measure how long the main interactions of the desktop app block the GUI thread.

Usage::

    uv run python tools/bench_gui.py [--repeat 3] [--no-3d] [--out results.json]

PLAN section 4 and ADR 0001 ("Language and architecture") bring in native code when "a GUI
interaction takes longer than 1 s". Nothing measured that; this tool does. For each
interaction (import STL, import STEP, open project, start analysis, save, export report)
it drives a real ``MainWindow`` the way the GUI tests do and records the longest time the
GUI thread was held:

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

The models are the T0 reference solids the tests use, generated in a temporary directory:
a box with a cylinder (STEP, through ``mrfoundry.cad``) and a box (STL). No CAD file is
committed. They are small, so the numbers are a floor: the GUI part grows with the mesh.

The 3D view is part of the measurement only where OpenGL works (``probe_opengl``); the
window is then shown, so the view renders. Offscreen Qt platforms and machines without
OpenGL build the window without the view (``view_3d`` is ``false`` in the output) and the
render time is not measured. The spread between runs is large on a loaded machine; there is
no alarm beyond the threshold check.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow

THRESHOLD_S = 1.0
INTERACTIONS = (
    "import_stl",
    "import_step",
    "open_project",
    "start_analysis",
    "save",
    "export_report",
)
_WAIT_TIMEOUT_S = 300.0
_POLL_INTERVAL_S = 0.001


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


def run_interaction(
    app: QApplication, window: MainWindow, name: str, start: Callable[[], bool]
) -> Measurement:
    """Start ``start`` (it returns whether a job started) and pump events until it ends."""
    began = time.perf_counter()
    started = start()
    call_s = time.perf_counter() - began
    if not started:
        raise RuntimeError(f"{name}: the interaction did not start")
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


def _wait(app: QApplication, window: MainWindow) -> None:
    deadline = time.perf_counter() + _WAIT_TIMEOUT_S
    while window.is_busy:
        if time.perf_counter() > deadline:
            raise TimeoutError("the background job did not finish")
        app.processEvents()
        time.sleep(_POLL_INTERVAL_S)


def view_3d_available() -> bool:
    """Whether the 3D view can render here (a QApplication must exist)."""
    from mrfoundry.app.opengl import probe_opengl

    return probe_opengl().available


def measure_once(app: QApplication, directory: Path, *, view_3d: bool) -> list[Measurement]:
    """Run every interaction once in a fresh window; model files go to ``directory``."""
    import trimesh
    from PySide6.QtCore import QSettings

    from mrfoundry.app.main import create_main_window
    from mrfoundry.cad import make_box_with_cylinder, write_step

    step = directory / "t0_housing.step"
    write_step(make_box_with_cylinder(), step)
    stl = directory / "t0_block.stl"
    trimesh.creation.box(extents=[100.0, 80.0, 50.0]).export(stl, file_type="stl")
    project = directory / "t0_housing.mrcast"
    report = directory / "t0_housing.html"

    settings = QSettings(str(directory / "settings.ini"), QSettings.Format.IniFormat)
    window = create_main_window(app, settings, language="en", view_3d=view_3d)
    try:
        if view_3d:
            window.show()
        app.processEvents()
        # Set-up, not measured: the project file the later interactions need.
        if not window.create_project(step, None, project):
            raise RuntimeError("cannot create the set-up project")
        _wait(app, window)
        runs: tuple[tuple[str, Callable[[], bool]], ...] = (
            ("import_stl", lambda: window.load_model(stl, "mm")),
            ("import_step", lambda: window.load_model(step)),
            ("open_project", lambda: window.open_project(project)),
            ("start_analysis", window.start_analysis),
            ("save", window.save_current_project),
            ("export_report", lambda: window.export_report(report)),
        )
        return [run_interaction(app, window, name, start) for name, start in runs]
    finally:
        window.close()
        app.processEvents()


def measure(repeat: int = 1, *, view_3d: bool | None = None) -> dict[str, object]:
    """Run the interactions ``repeat`` times; return the result as a JSON-ready dict."""
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    assert isinstance(app, QApplication)
    if view_3d is None:
        view_3d = view_3d_available()
    runs: list[list[Measurement]] = []
    with tempfile.TemporaryDirectory(prefix="mrf-bench-gui-") as tmp:
        for index in range(repeat):
            directory = Path(tmp) / str(index)
            directory.mkdir()
            runs.append(measure_once(app, directory, view_3d=view_3d))
    interactions = {}
    for position, name in enumerate(INTERACTIONS):
        samples = [run[position] for run in runs]
        interactions[name] = {
            "max_blocked_s": max(s.blocked_s for s in samples),
            "blocked_s": [s.blocked_s for s in samples],
            "runs": [asdict(s) for s in samples],
        }
    return {
        "threshold_s": THRESHOLD_S,
        "view_3d": view_3d,
        "render_measured": view_3d,
        "platform": QApplication.platformName(),
        "repeat": repeat,
        "interactions": interactions,
    }


def violations(result: dict[str, object], threshold_s: float = THRESHOLD_S) -> list[str]:
    """Names of the interactions whose longest blocking exceeds ``threshold_s``."""
    interactions = result["interactions"]
    assert isinstance(interactions, dict)
    return [name for name, data in interactions.items() if data["max_blocked_s"] > threshold_s]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--repeat", type=int, default=3, help="number of runs (default 3)")
    parser.add_argument("--no-3d", action="store_true", help="build the window without the 3D view")
    parser.add_argument("--threshold-s", type=float, default=THRESHOLD_S)
    parser.add_argument("--out", type=Path, help="write the JSON result to this file")
    args = parser.parse_args(argv)
    result = measure(args.repeat, view_3d=False if args.no_3d else None)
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
