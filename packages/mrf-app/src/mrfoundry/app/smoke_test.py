"""Start-up smoke test of the app: ``mrf-app --smoke-test``.

Builds the main window, renders one frame of the 3D view, then runs the M0 analysis path
headless and exits. Used by the Windows installer build in CI to check that the bundled app
starts (all modules, Qt plugins, translations and VTK libraries are in the bundle), that
its computation stack works there, and how long that takes.

* Analysis: the voxel grid of the demo solid is generated (``mrfoundry.mesh``) and its
  distance field computed (``mrfoundry.analysis``), as the window's analysis does, but
  without rendering. The log gives the grid shape, the largest distance and the time.
* Hot spots: the feeding zone step (``mrfoundry.workflow.analyze_hot_spots``) and the
  feeding routes with one riser zone run on that analysis, so that a SciPy module the step
  needs but the bundle lacks fails the build. The log line starts with ``hot spots:``.
* STEP: a small solid is written to a STEP file in a temporary directory with
  ``mrfoundry.cad`` (OCP) and read back twice: once directly, and once through the app's
  one model import path (ADR 0008), ``mrfoundry.workflow.import_casting_model`` with the
  reader registry of :mod:`mrfoundry.app.model_readers`. ``mrfoundry.cad`` is imported
  statically inside the check; the contract "Only mrfoundry.cad imports OCP" names this
  module as an allowed exception (``ignore_imports`` in ``pyproject.toml``, ADR 0008).
  The STEP reader is required: the run fails when ``mrfoundry.cad`` cannot be loaded.
* Native module: ``mrfoundry.native`` (mrf-native, C++) is imported and called. Nothing in the
  app uses it yet, so without this check a bundle that lacks the compiled module would go
  unnoticed. The log line starts with ``native module:``. Only a run from source without
  mrf-native installed skips it (``uv sync`` without ``--all-packages``), and the log says so.
* Solidification: a small cube of a FICTITIOUS alloy freezes in fictitious sand
  (``mrfoundry.workflow.run_solidification``, as ``mrf solidify`` runs it). The run is saved to a
  results file and read back, which needs h5py. The bundle holds a second HDF5 library, that of
  VTK, so two child processes use both, one with h5py loaded first and one with VTK first. The
  log lines start with ``solidification:`` and ``HDF5 load order:``.
* User guide: ``docs/user/README.md`` must be in the bundle, load as Markdown, and every
  link of it to another page of the guide must lead to a bundled page
  (:mod:`mrfoundry.app.help_viewer`). A missing guide fails the run. The log line starts
  with ``user guide:``.
* Report: a project is created from the same kind of STEP solid and its HTML report and PDF
  report are rendered with ``mrfoundry.app.report_export``, the way ``mrf report`` does. The
  PDF goes through ``QTextDocument``, ``QPdfWriter`` and Qt's fonts, so a bundle without them
  fails here: ``PdfFontsMissingError`` makes the run fail with exit code 1. The one exception
  is a Qt platform without native windows (``offscreen``, ``minimal``), which may have no
  fonts at all: there the PDF is skipped, the log says so in one line and the HTML report is
  still checked. The log has the sizes of both files and the PDF header.

* Versions: the project of the report step goes through the distance analysis (the app's own
  analysis path, which also records its tools), then ``provenance.tool_versions`` must hold
  every distribution the workflow tracks for that import. A missing one (a bundle without its
  ``*.dist-info``) fails the run. The log line starts with ``versions:``. The recorded build
  identity (commit and app version) must be there too; its log line starts with ``build:``.

* Child process: the analysis of a small STEP project runs as the window runs it, as a job of
  ``mrfoundry.app.child_jobs`` in a child process, and must be stored in the project file. In
  the bundle that child is the same executable, started again, and it starts the STEP reader
  process in turn. A second analysis is canceled as soon as the child has its temporary copy of
  the model, which can be before that reader starts: the project file must keep its bytes. Neither
  analysis may leave a temporary file. A child that does not start or hangs fails the run soon
  after :data:`CHILD_PROCESS_LIMIT_S`. The log line starts with ``child process:``.

* When VTK cannot get an OpenGL 3.2 context (a computer or CI runner without a GPU driver),
  the main window is built without the 3D view, the log says why, and the test still
  passes: that is the app's normal behavior on such a computer.
* With a Qt platform without native windows (``QT_QPA_PLATFORM=offscreen``) the 3D view is
  built but not rendered, and the log says so.
* A watchdog ends the process when the test takes longer than :data:`SMOKE_TEST_TIMEOUT_S`;
  it runs outside the Python interpreter (``faulthandler``), so it also fires when the
  process is stuck in a graphics driver. The process then exits with code 1 and the log
  holds the Python stack.
* The log goes to the file given with ``--smoke-test-log`` (needed for the Windows GUI
  executable, which has no console), otherwise to stderr. When that file cannot be written,
  the run fails with one ``error:`` line on stderr (if there is one) instead of a traceback.

Exit codes: 0 success, 1 failure.
"""

import faulthandler
import importlib
import importlib.util
import os
import platform
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple, TextIO

if TYPE_CHECKING:
    from mrfoundry.app.child_jobs import ChildJob
    from mrfoundry.app.solver_process import JobReport
    from mrfoundry.core.materials import ResolvedMaterial
    from mrfoundry.geometry import SurfaceMesh
    from mrfoundry.workflow import CastingModelAnalysis

SMOKE_TEST_TIMEOUT_S = 120.0
"""Watchdog limit for the whole smoke test (software limit, not a physical value)."""

CHILD_PROCESS_LIMIT_S = 60.0
"""How long both analyses in a child process may take together (software limit).

Below :data:`SMOKE_TEST_TIMEOUT_S`, so that the log names a child that hangs. The process can
live up to about 30 s longer than that log line, when the child hangs in the save.
"""

_CHILD_END_WAIT_S = 10.0
"""How long the smoke test waits for a job it ended at that limit (software limit)."""

_CHILD_POLL_S = 0.01
"""The pause between two looks at a job; reading a STEP file in the child takes much longer."""

_LOG_START_S = time.perf_counter()
"""Reference time of the log: when this module was imported.

That is after Python and Qt are loaded and before the main window module, which loads VTK; the CI
job times the whole process from outside.
"""

_SMOKE_TEST_LANGUAGE = "pl"
"""A translated language: switching to it checks that the bundle holds the ``.qm`` files."""

_QT_BUTTON_SOURCE = "Cancel"
"""Source text of a Qt standard button, translated by Qt's own catalog, not by ours."""

_WINDOWLESS_QT_PLATFORMS = ("offscreen", "minimal")
"""Qt platforms without native windows: VTK cannot render into the 3D view there."""

_RENDER_WAIT_MS = 50
"""Event processing time after showing the window, before rendering (software value)."""

_PDF_MAGIC = b"%PDF-"
"""First bytes of every PDF file (ISO 32000-1, 7.5.2 File Header)."""

_STEP_VOLUME_REL_TOL = 1e-6
"""Accepted relative volume change of the STEP round trip (numerical tolerance)."""

_STEP_READER_NAME = "step"
"""Name of the STEP reader in ``ImportResult.reader``."""

_STEP_ONLY_DISTRIBUTIONS: tuple[str, ...] = ("mrf-cad", "cadquery-ocp-novtk")
"""Distributions recorded only when the model was imported from a STEP file.

:func:`_expected_distributions` adds them when the reader was :data:`_STEP_READER_NAME`. They
are ``_STEP_DISTRIBUTIONS`` of :mod:`mrfoundry.workflow.model_import`, which records them in
``tool_versions`` for a STEP import (a test checks the two tuples are equal).
"""

_SOLIDIFICATION_UNITS = {
    "density_solid_kg_per_m3": "kg/m3",
    "latent_heat_j_per_kg": "J/kg",
    "melting_temperature_k": "K",
    "heat_transfer_coefficient_w_per_m2_k": "W/(m2*K)",
    "specific_heat_j_per_kg_k": "J/(kg*K)",
    "thermal_conductivity_w_per_m_k": "W/(m*K)",
}
"""Units of the properties in :func:`_fictitious_materials`."""

_RESULTS_NAME = "smoke-test.h5"
"""Name of the results file of the small solidification run."""

_VTK_POINTS_M = ((0.0, 0.0, 0.0), (0.1, 0.0, 0.0), (0.0, 1.0 / 3.0, 0.0))
"""Corners of the triangle that VTK writes to its own HDF5 file and reads back."""


class _DemoAnalysis(NamedTuple):
    """The analysis of the demo solid and the surface mesh it was computed from."""

    result: "CastingModelAnalysis"
    mesh: "SurfaceMesh"


class _Log:
    """Timestamped lines written (and flushed) to a text stream."""

    def __init__(self, stream: TextIO) -> None:
        self.stream = stream

    def __call__(self, message: str) -> None:
        elapsed_s = time.perf_counter() - _LOG_START_S
        self.stream.write(f"[smoke-test {elapsed_s:8.3f} s] {message}\n")
        self.stream.flush()


def run_smoke_test(qt_argv: list[str], log_path: Path | None = None) -> int:
    """Run the smoke test and return the process exit code (0 success, 1 failure)."""
    if log_path is not None:
        try:
            log_path.parent.mkdir(parents=True, exist_ok=True)
            stream = log_path.open("w", encoding="utf-8")
        except OSError as error:
            if sys.stderr is not None:  # the GUI executable has no stderr
                print(
                    f"error: cannot write the smoke test log to {log_path}: {error}",
                    file=sys.stderr,
                )
            return 1
        with stream:
            return _run_logged(qt_argv, _Log(stream))
    if sys.stderr is None:  # GUI executable without a console and without a log file
        return 1
    return _run_logged(qt_argv, _Log(sys.stderr))


def _run_logged(qt_argv: list[str], log: _Log) -> int:
    faulthandler.enable(file=log.stream)
    faulthandler.dump_traceback_later(SMOKE_TEST_TIMEOUT_S, exit=True, file=log.stream)
    try:
        log(f"start: Python {platform.python_version()}, {platform.platform()}")
        log(f"frozen bundle: {bool(getattr(sys, 'frozen', False))}")
        _check_app(qt_argv, log)
        demo = _check_analysis(log)
        _check_hot_spots(demo, log)
        _check_step(log)
        _check_native(log)
        _check_solidification(log)
        _check_refs_bib(log)
        _check_user_guide(log)
        _check_report(log)
        _check_child_process(log)
    except Exception as error:
        log(f"FAILED: {type(error).__name__}: {error}")
        return 1
    finally:
        faulthandler.cancel_dump_traceback_later()
        faulthandler.disable()
    log("PASSED")
    return 0


def _check_app(qt_argv: list[str], log: _Log) -> None:
    """Build the window, render one frame, switch the language; raise on any failure."""
    from PySide6.QtCore import QEventLoop, QSettings, QTimer
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main import configure_application, create_main_window
    from mrfoundry.app.opengl import probe_opengl

    log("modules imported")
    configure_application()
    app = QApplication(qt_argv)
    log(f"Qt platform: {app.platformName()}")

    status = probe_opengl()
    log(f"OpenGL: {status.reason}")
    if not status.available:
        log("3D view SKIPPED: the window is built without it, as on such a computer")

    with tempfile.TemporaryDirectory() as settings_dir:
        # A throwaway settings store: the smoke test never changes the user's settings.
        settings = QSettings(str(Path(settings_dir) / "settings.ini"), QSettings.Format.IniFormat)
        window = create_main_window(app, settings, language="en", view_3d=status.available)
        window.show()
        # A local event loop: quitting the application's loop would close the 3D view.
        loop = QEventLoop()
        QTimer.singleShot(_RENDER_WAIT_MS, loop.quit)
        loop.exec()
        log("main window shown")

        # Checks that the icon images are bundled (create_main_window sets the icon).
        icon_sizes = sorted(size.width() for size in app.windowIcon().availableSizes())
        if not icon_sizes:
            raise RuntimeError("application icon missing")
        log(f"application icon: {', '.join(str(size) for size in icon_sizes)} px")

        # Builds the STL and STEP readers. This does not load mrfoundry.cad or OCP:
        # _check_step checks that they are bundled.
        suffixes = window.reader_registry.suffixes
        if not {".stl", ".step", ".stp"} <= suffixes:
            raise RuntimeError(f"model readers missing; found only {sorted(suffixes)}")
        log(f"model readers: {', '.join(sorted(suffixes))}")

        if window.plotter is not None and app.platformName() in _WINDOWLESS_QT_PLATFORMS:
            log(f"render SKIPPED: the Qt platform {app.platformName()!r} has no native windows")
        elif window.plotter is not None:
            window.plotter.render()
            frame = window.plotter.screenshot(return_img=True)
            if frame is None or frame.size == 0 or int(frame.max()) == int(frame.min()):
                raise RuntimeError("the rendered frame is empty (a single color)")
            height, width = frame.shape[:2]
            log(f"first frame rendered: {width} x {height} px")
            render_window = window.plotter.render_window
            if render_window is not None:
                for line in _opengl_details(render_window.ReportCapabilities()):
                    log(f"  {line}")

        source = "&File"
        window.set_language(_SMOKE_TEST_LANGUAGE)
        translated = window.file_menu.title()
        if translated == source:
            raise RuntimeError(f"no translation loaded for language {_SMOKE_TEST_LANGUAGE!r}")
        log(f"language {_SMOKE_TEST_LANGUAGE!r} loaded: {source!r} -> {translated!r}")
        _check_qt_catalog(log)
        window.close()
    log("main window closed")


def _check_qt_catalog(log: _Log) -> None:
    """Check that Qt's own catalog (``qtbase_<language>.qm``) loaded; raise when it did not.

    ``LanguageSwitcher`` treats that catalog as optional and a missing file is silent, so a
    bundle without it would show English standard buttons in the Polish interface. Call this
    after switching to :data:`_SMOKE_TEST_LANGUAGE`.
    """
    from PySide6.QtWidgets import QDialogButtonBox

    standard_button = QDialogButtonBox.StandardButton.Cancel
    box = QDialogButtonBox(standard_button)  # keeps the button alive
    button = box.button(standard_button)
    translated = button.text() if button is not None else ""
    box.deleteLater()
    if not translated or translated == _QT_BUTTON_SOURCE:
        raise RuntimeError(
            f"Qt's own catalog for {_SMOKE_TEST_LANGUAGE!r} did not load: the standard button "
            f"{_QT_BUTTON_SOURCE!r} reads {translated!r} (is qtbase_{_SMOKE_TEST_LANGUAGE}.qm "
            "missing from the bundle?)"
        )
    log(f"Qt catalog for {_SMOKE_TEST_LANGUAGE!r} loaded: {_QT_BUTTON_SOURCE!r} -> {translated!r}")


def _opengl_details(capabilities: str) -> list[str]:
    """Return the vendor, renderer and version lines of a VTK capabilities report."""
    keys = ("OpenGL vendor", "OpenGL renderer", "OpenGL version")
    return [line.strip() for line in capabilities.splitlines() if line.strip().startswith(keys)]


def _check_analysis(log: _Log) -> "_DemoAnalysis":
    """Generate the voxel grid of the demo solid and its distance field; raise on failure.

    Returns the analysis and the mesh it was computed from, for :func:`_check_hot_spots`.
    """
    from mrfoundry.app.field_analysis import surface_mesh_from_polydata
    from mrfoundry.app.main_window import demo_solid
    from mrfoundry.core.units import m_to_mm
    from mrfoundry.workflow import analyze_casting_model

    mesh = surface_mesh_from_polydata(demo_solid())
    result = analyze_casting_model(mesh)
    grid = result.analysis.grid
    max_distance_m = result.analysis.max_distance_m
    if grid.inside_count == 0 or not max_distance_m > 0.0:
        raise RuntimeError("the analysis of the demo solid produced an empty distance field")
    shape = " x ".join(str(n) for n in grid.shape)
    spacing = " x ".join(f"{m_to_mm(s_m):.3f}" for s_m in grid.spacing_m)
    log(
        f"analysis: grid {shape} cells ({grid.inside_count} inside), spacing {spacing} mm, "
        f"max distance {m_to_mm(max_distance_m):.3f} mm, {result.total_time_s:.3f} s, "
        f"{len(result.warnings)} warning(s)"
    )
    return _DemoAnalysis(result, mesh)


def _check_hot_spots(demo: "_DemoAnalysis", log: _Log) -> None:
    """Run the hot spot step, the feeding routes and the hot spot convergence study.

    All run on the demo solid. The convergence study analyses the hot spots at h and h/2 and
    matches them with ``scipy.optimize.linear_sum_assignment``. ``scipy.optimize`` is already
    imported by ``_check_app`` (through the main window); this step actually calls it and runs
    the h/2 analysis, so a failure there is caught here, not by the user. Raise on failure.
    """
    from mrfoundry.analysis.feeding import feeding_routes
    from mrfoundry.analysis.hot_spot_convergence import hot_spot_convergence
    from mrfoundry.workflow import analyze_hot_spots

    zones = analyze_hot_spots(demo.result, demo.mesh)
    if not zones.zones:
        raise RuntimeError("the hot spot analysis of the demo solid found no zone")
    routes = feeding_routes(zones.hot_spots, riser_zones=[zones.zones[0].zone])
    log(
        f"hot spots: {len(zones.zones)} zone(s), {len(zones.necks)} neck(s), "
        f"{zones.total_time_s:.3f} s, {len(zones.warnings)} warning(s); "
        f"feeding routes: {len(routes.routes)} route(s) to {len(routes.riser_zones)} riser "
        f"zone(s), {len(routes.warnings)} warning(s)"
    )
    start_s = time.perf_counter()
    study = hot_spot_convergence(demo.mesh, demo.result.analysis.grid.spacing_m)
    elapsed_s = time.perf_counter() - start_s
    coarse_count, fine_count = study.comparison.coarse_count, study.comparison.fine_count
    if coarse_count == 0 or fine_count == 0:
        raise RuntimeError("the hot spot convergence study of the demo solid found no hot spot")
    log(
        f"hot spot convergence: {coarse_count} hot spot(s) at h, {fine_count} hot spot(s) at h/2, "
        f"{len(study.comparison.matches)} match(es), {elapsed_s:.3f} s, "
        f"{len(study.warnings)} warning(s)"
    )


def _check_refs_bib(log: _Log) -> None:
    """Check that ``refs.bib`` is in the bundle and parses; raise on failure.

    The file may have no entries yet: 0 keys is a valid result, a missing file is not.
    """
    from mrfoundry.app.source_keys import load_known_keys, refs_bib_path

    path = refs_bib_path()
    if not path.is_file():
        raise RuntimeError(f"refs.bib missing from the bundle: {path}")
    keys = load_known_keys(path)
    log(f"refs.bib: {len(keys)} keys")


def _check_user_guide(log: _Log) -> None:
    """Check that the user guide is in the bundle and its index loads; raise on failure.

    Every link of the index to another page of the guide must lead to a bundled page that
    can be read.
    """
    from PySide6.QtCore import QUrl

    from mrfoundry.app.help_viewer import (
        LinkKind,
        classify_link,
        markdown_links,
        user_guide_dir,
        user_guide_index,
    )

    index = user_guide_index()
    if not index.is_file():
        raise RuntimeError(f"user guide missing from the bundle: {index}")
    links = markdown_links(index.read_text(encoding="utf-8"))
    if not links:
        raise RuntimeError(f"the user guide index has no links: {index}")
    guide_dir = user_guide_dir()
    index_url = QUrl.fromLocalFile(str(index))
    pages: set[Path] = set()
    for link in links:
        kind, resolved = classify_link(index_url, QUrl(link), guide_dir)
        if kind is LinkKind.MISSING:
            raise RuntimeError(f"user guide page missing from the bundle: {link}")
        if kind is LinkKind.UNREADABLE:
            raise RuntimeError(f"user guide page in the bundle cannot be read: {link}")
        if kind is LinkKind.PAGE:
            pages.add(Path(resolved.toLocalFile()))
    if not pages:
        raise RuntimeError(f"the user guide index links to no page of the guide: {index}")
    log(f"user guide: index loaded, {len(pages)} linked page(s), {len(links)} link(s)")


def _check_step(log: _Log) -> None:
    """Write a STEP solid with ``mrfoundry.cad`` and import it back; raise on failure."""
    from mrfoundry.app.model_readers import build_reader_registry
    from mrfoundry.workflow import import_casting_model

    start_s = time.perf_counter()  # includes loading OCP
    # Allowed edge to mrfoundry.cad (ignore_imports in pyproject.toml, ADR 0008).
    from mrfoundry.cad import is_valid, make_box_with_cylinder, read_step, volume_m3, write_step

    solid = make_box_with_cylinder()
    with tempfile.TemporaryDirectory() as step_dir:
        path = Path(step_dir) / "smoke-test.step"
        write_step(solid, path)
        size_bytes = path.stat().st_size
        shape = read_step(path)
        if not is_valid(shape):
            raise RuntimeError("the STEP solid read back is not valid")
        written_m3, read_m3 = volume_m3(solid), volume_m3(shape)
        volume_change = abs(read_m3 - written_m3) / written_m3
        if volume_change > _STEP_VOLUME_REL_TOL:
            raise RuntimeError(f"the STEP round trip changed the volume by {volume_change:.2e}")
        imported = import_casting_model(path, registry=build_reader_registry())
    triangles = len(imported.mesh.faces)
    if triangles == 0:
        raise RuntimeError("the model import returned an empty surface mesh")
    log(
        f"STEP round trip: {size_bytes} bytes, relative volume change {volume_change:.1e}, "
        f"import with reader {imported.reader!r} ({imported.source_unit}): "
        f"{triangles} triangles, {len(imported.warnings)} warning(s), "
        f"{time.perf_counter() - start_s:.3f} s"
    )


def _check_native(log: _Log) -> None:
    """Import the compiled module of mrf-native and call it; raise on failure.

    Imported by name, not with an ``import`` statement: mrf-app does not depend on mrf-native
    (no app code uses it), and a declared dependency would make every install of the app
    compile C++. The bundle must have it; ``installer/mrfoundry.spec`` adds it.
    """
    frozen = bool(getattr(sys, "frozen", False))
    if not frozen and importlib.util.find_spec("mrfoundry.native") is None:
        log("native module SKIPPED: mrf-native is not installed (run from source)")
        return
    native = importlib.import_module("mrfoundry.native")
    compiled = importlib.import_module("mrfoundry.native._native")
    total = native.add(2, 3)
    if total != 5:
        raise RuntimeError(f"mrfoundry.native.add(2, 3) returned {total}")
    log(f"native module: {Path(str(compiled.__file__)).name}, C++ {native.cpp_standard}")


def _fictitious_materials() -> "dict[str, ResolvedMaterial]":
    """An alloy, a sand and the contact between them for :func:`_check_solidification`.

    FICTITIOUS: every value is a round number chosen for a short run. None of them is material data,
    none may be copied into ``data/`` or a profile, and the source key names no real source.
    """
    from mrfoundry.core.materials import Layer, Material, ResolvedEntry, ResolvedMaterial

    def material(name: str, values: dict[str, float], **fields: Any) -> ResolvedMaterial:
        properties: list[dict[str, Any]] = []
        tables: list[dict[str, Any]] = []
        for prop, value in values.items():
            entry: dict[str, Any] = {
                "property": prop,
                "unit": _SOLIDIFICATION_UNITS[prop],
                "description": "FICTITIOUS value of the smoke test.",
                "confidence": "low",
                "origin": "literature",
                "source": {"bibtex_key": "Fictitious2000", "page": "1"},
            }
            if prop in ("specific_heat_j_per_kg_k", "thermal_conductivity_w_per_m_k"):
                tables.append({**entry, "temperature_k": [200.0, 2500.0], "values": [value] * 2})
                continue
            entry["valid_range"] = {"min": 0.0, "max": 1.0e9, "unit": entry["unit"]}
            if prop == "density_solid_kg_per_m3":
                entry["at_temperature_k"] = 300.0
            properties.append({**entry, "value": value})
        model = Material.model_validate(
            {
                "id": name,
                "description": "FICTITIOUS material of the smoke test, not a real one.",
                "properties": properties,
                "tables": tables,
                **fields,
            }
        )
        entries = {
            e.key: ResolvedEntry(e, Layer.PUBLIC, Path(f"{name}.toml")) for e in model.entries
        }
        return ResolvedMaterial(model, entries)

    bulk = {
        "density_solid_kg_per_m3": 1000.0,
        "specific_heat_j_per_kg_k": 100.0,
        "thermal_conductivity_w_per_m_k": 10.0,
    }
    materials = (
        material(
            "fictitious_alloy",
            {**bulk, "latent_heat_j_per_kg": 5.0e4, "melting_temperature_k": 800.0},
            kind="alloy",
            family="cast_steel",
            thermal_model="cp_latent",
        ),
        material("fictitious_sand", bulk, kind="mold"),
        material(
            "fictitious_contact",
            {"heat_transfer_coefficient_w_per_m2_k": 1000.0},
            kind="interface",
            alloy_id="fictitious_alloy",
            mold_id="fictitious_sand",
        ),
    )
    return {item.id: item for item in materials}


def _check_solidification(log: _Log) -> None:
    """Simulate a small casting, write its results file and read it back; raise on failure.

    Then both HDF5 libraries of the bundle, those of h5py and VTK, are used in one process, in a
    child process for each load order: the order in this process depends on what ran before.
    """
    import numpy as np
    import trimesh

    from mrfoundry.app.solver_process import run_in_child_process
    from mrfoundry.geometry import SurfaceMesh
    from mrfoundry.solid import RunSettings, load_solidification_result
    from mrfoundry.workflow import (
        SolidificationInputs,
        SourcedValue,
        run_solidification,
        save_solidification_run,
    )

    start_s = time.perf_counter()
    cube = trimesh.creation.box(extents=(0.02, 0.02, 0.02))
    run = run_solidification(
        SurfaceMesh.from_arrays(cube.vertices, cube.faces, merge_vertices=False),
        # FICTITIOUS values, like the materials.
        SolidificationInputs(
            settings=RunSettings(end_time_s=1000.0, stop_when_solid=True),
            alloy_id="fictitious_alloy",
            sand_material="fictitious_sand",
            pour_temperature_k=SourcedValue(1000.0, ("Fictitious2000",)),
            mold_temperature_k=SourcedValue(300.0, ("Fictitious2000",)),
            sand_thickness_m=0.02,
            materials=_fictitious_materials(),
            spacing_m=0.005,
        ),
    )
    solid_s = run.result.solidification_time_s
    if not np.isfinite(solid_s).any():
        raise RuntimeError("no cell of the small casting became solid")
    with tempfile.TemporaryDirectory() as results_dir:
        folder = Path(results_dir)
        results = folder / _RESULTS_NAME
        save_solidification_run(run, results)
        size_bytes = results.stat().st_size
        loaded = load_solidification_result(results)
        if not np.array_equal(loaded.solidification_time_s, solid_s, equal_nan=True):
            raise RuntimeError("the results file gives other solidification times than the run")
        log(
            f"solidification: {solid_s.size} cells, {run.result.time_step.step_count} steps, "
            f"results file {size_bytes} bytes read back, {len(loaded.warnings)} warning(s), "
            f"{time.perf_counter() - start_s:.3f} s"
        )
        start_s = time.perf_counter()
        for vtk_first in (False, True):
            run_in_child_process(_use_both_hdf5, (str(folder), vtk_first))
    log(
        "HDF5 load order: h5py before VTK and VTK before h5py both work, "
        f"{time.perf_counter() - start_s:.3f} s"
    )


def _check_vtk_hdf5(path: Path) -> None:
    """Write a triangle to ``path`` with the HDF5 library of VTK and read it back."""
    from vtkmodules.vtkCommonCore import vtkPoints
    from vtkmodules.vtkCommonDataModel import vtkCellArray, vtkPolyData
    from vtkmodules.vtkIOHDF import vtkHDFReader, vtkHDFWriter

    points = vtkPoints()
    points.SetDataTypeToDouble()
    corners = [points.InsertNextPoint(*point) for point in _VTK_POINTS_M]
    triangles = vtkCellArray()
    triangles.InsertNextCell(len(corners), corners)
    surface = vtkPolyData()
    surface.SetPoints(points)
    surface.SetPolys(triangles)
    writer = vtkHDFWriter()
    writer.SetFileName(str(path))
    writer.SetInputData(surface)
    if not writer.Write():
        raise RuntimeError("VTK could not write its HDF5 file")
    reader = vtkHDFReader()
    reader.SetFileName(str(path))
    reader.Update()
    output = reader.GetOutput()
    read = tuple(output.GetPoint(index) for index in range(output.GetNumberOfPoints()))
    if read != _VTK_POINTS_M:
        raise RuntimeError(f"VTK read other points from its HDF5 file: {read}")


def _check_results_copy(results: Path, copy: Path) -> None:
    """Load ``results`` and save it as ``copy`` with h5py: equal results give equal bytes."""
    from mrfoundry.solid import load_solidification_result, save_solidification_result

    save_solidification_result(load_solidification_result(results), copy)
    if copy.read_bytes() != results.read_bytes():
        raise RuntimeError("a results file that was loaded and saved again has other bytes")


def _use_both_hdf5(report: "JobReport", folder: str, vtk_first: bool) -> None:
    """A child process of :func:`_check_solidification`: load the two HDF5 libraries in one order.

    Each is used before the other is loaded, and the first one again after that. At module level,
    because the child imports it by name. ``report`` is not used.
    """
    del report
    place = Path(folder)
    name = "vtk-first" if vtk_first else "h5py-first"

    def use_vtk(number: int) -> None:
        _check_vtk_hdf5(place / f"{name}-{number}.vtkhdf")

    def use_h5py(number: int) -> None:
        _check_results_copy(place / _RESULTS_NAME, place / f"{name}-{number}.h5")

    first, second = (use_vtk, use_h5py) if vtk_first else (use_h5py, use_vtk)
    later = "h5py" if vtk_first else "vtkmodules"  # several VTK modules load its HDF5
    first(1)
    if later in sys.modules:
        raise RuntimeError(f"{later} was loaded too early, so the load order is not tested")
    second(1)
    first(2)


def _qt_platform_name() -> str:
    """Return the running Qt platform's name (the ``QT_QPA_PLATFORM`` value without an app)."""
    from PySide6.QtGui import QGuiApplication

    if QGuiApplication.instance() is not None:
        return QGuiApplication.platformName()
    return os.environ.get("QT_QPA_PLATFORM", "")


def _expected_distributions(reader: str) -> tuple[str, ...]:
    """Return the distributions a project made by ``reader`` and then analyzed must record.

    The names come from the workflow modules that record them, so the list cannot drift from
    the code (the frozen bundle has no ``tools/`` folder, but it has these modules); the
    STEP-only names count only when the model was read by the STEP reader.
    """
    from mrfoundry.workflow import distance_analysis, model_import

    names = [*model_import._TRACKED_DISTRIBUTIONS, *distance_analysis._TRACKED_DISTRIBUTIONS]
    if reader == _STEP_READER_NAME:
        names.extend(_STEP_ONLY_DISTRIBUTIONS)
    return tuple(dict.fromkeys(names))


def _check_tool_versions(project: Path, reader: str, log: _Log) -> None:
    """Check the project's recorded tool versions have every expected name; log them."""
    from mrfoundry.project import load_project

    recorded = load_project(project).provenance.tool_versions
    expected = _expected_distributions(reader)
    missing = [name for name in expected if name not in recorded]
    if missing:
        raise RuntimeError(
            f"provenance.tool_versions lacks {', '.join(missing)} "
            "(no *.dist-info for them in the bundle?)"
        )
    log("versions: " + ", ".join(f"{name}={recorded[name]}" for name in expected))
    _check_build_identity(recorded, log)


def _check_build_identity(recorded: dict[str, str], log: _Log) -> None:
    """Check the recorded build identity is there and log it.

    The Windows CI compares the logged commit with the commit it built: the bundle has no
    ``.git``, so the commit must come from the build stamp.
    """
    from mrfoundry.project.build_identity import APP_VERSION_KEY, BUILD_COMMIT_KEY

    missing = [key for key in (BUILD_COMMIT_KEY, APP_VERSION_KEY) if key not in recorded]
    if missing:
        raise RuntimeError(f"provenance.tool_versions lacks {', '.join(missing)}")
    log(f"build: commit {recorded[BUILD_COMMIT_KEY]}, app version {recorded[APP_VERSION_KEY]}")


def _check_report(log: _Log) -> None:
    """Create a project from a STEP solid and render its HTML and PDF report; raise on failure.

    The PDF needs Qt's text and PDF writing and the fonts of the platform. When there are no
    fonts, ``PdfFontsMissingError`` propagates (the run exits with code 1) instead of an empty
    PDF being accepted, except on a window-less Qt platform (:data:`_WINDOWLESS_QT_PLATFORMS`),
    where the PDF is skipped and the log says so.
    """
    from mrfoundry.app.model_readers import build_reader_registry
    from mrfoundry.app.report_export import PdfFontsMissingError, write_project_report

    # Allowed edge to mrfoundry.cad (ignore_imports in pyproject.toml, ADR 0008).
    from mrfoundry.cad import make_box_with_cylinder, write_step
    from mrfoundry.workflow import (
        create_project_from_import,
        import_casting_model,
        run_distance_analysis,
    )

    start_s = time.perf_counter()
    with tempfile.TemporaryDirectory() as report_dir:
        folder = Path(report_dir)
        model = folder / "smoke-test.step"
        write_step(make_box_with_cylinder(), model)
        imported = import_casting_model(model, registry=build_reader_registry())
        project = folder / "smoke-test.mrcast"
        create_project_from_import(imported, project)
        run_distance_analysis(project, store_field=False, registry=build_reader_registry())
        _check_tool_versions(project, imported.reader, log)
        html_path, pdf_path = folder / "report.html", folder / "report.pdf"
        write_project_report(project, html_path, overwrite=False)
        html_bytes = html_path.read_bytes()
        if not html_bytes.lstrip().lower().startswith(b"<!doctype html"):
            raise RuntimeError("the HTML report does not start with a doctype")
        try:
            write_project_report(project, pdf_path, overwrite=False)
        except PdfFontsMissingError:
            platform_name = _qt_platform_name()
            if platform_name not in _WINDOWLESS_QT_PLATFORMS:
                raise
            log(
                f"report: HTML {len(html_bytes)} bytes, "
                f"PDF skipped (no fonts on the {platform_name} platform)"
            )
            return
        pdf_bytes = pdf_path.read_bytes()
    if not pdf_bytes.startswith(_PDF_MAGIC):
        raise RuntimeError(f"the PDF report does not start with {_PDF_MAGIC!r}")
    log(
        f"report: HTML {len(html_bytes)} bytes, PDF {len(pdf_bytes)} bytes "
        f"(starts with {_PDF_MAGIC.decode('ascii')}), {time.perf_counter() - start_s:.3f} s"
    )


def _check_child_process(log: _Log) -> None:
    """Analyze a project in the child process of the window, then cancel it; raise on failure.

    The first analysis must be stored in the project file. The second one is canceled while the
    child holds a temporary copy of the model, and must leave no trace.
    """
    from mrfoundry.app.analysis_resolution import AUTOMATIC
    from mrfoundry.app.analysis_worker import project_analysis_job
    from mrfoundry.app.model_readers import build_reader_registry
    from mrfoundry.app.solver_process import JobCancelledError

    # Allowed edge to mrfoundry.cad (ignore_imports in pyproject.toml, ADR 0008).
    from mrfoundry.cad import make_box_with_cylinder, write_step
    from mrfoundry.project import load_project
    from mrfoundry.workflow import (
        create_project_from_import,
        import_casting_model,
    )

    deadline_s = time.perf_counter() + CHILD_PROCESS_LIMIT_S
    previous_tempdir = tempfile.tempdir
    # Errors of the removal are ignored: a child that hangs can hold a file open on Windows, and
    # the log must name the hang.
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
        folder, temporary = Path(directory) / "project", Path(directory) / "temporary"
        folder.mkdir()
        temporary.mkdir()
        model = folder / "smoke-test.step"
        write_step(make_box_with_cylinder(), model)
        project = folder / "smoke-test.mrcast"
        imported = import_casting_model(model, registry=build_reader_registry())
        create_project_from_import(imported, project)

        before = _folder_content(folder)

        def has_model_file() -> bool:
            return any(path.is_file() for path in temporary.rglob("*"))

        try:
            # The job hands this folder to its child, so nothing of another program is in it.
            tempfile.tempdir = str(temporary)
            start_s = time.perf_counter()
            stored_job = project_analysis_job(project, load_project(project), AUTOMATIC)
            _run_child_job(stored_job, "first", deadline_s)
            stored_s = time.perf_counter() - start_s
            held = load_project(project)
            results = [analysis.results_file for analysis in held.project.analyses]
            if len(results) != 1 or results[0] not in held.files:
                raise RuntimeError("the analysis of the child process is not in the project file")

            stored_bytes = project.read_bytes()
            start_s = time.perf_counter()
            canceled_job = project_analysis_job(project, held, AUTOMATIC)
            try:
                _run_child_job(canceled_job, "second", deadline_s, cancel_when=has_model_file)
            except JobCancelledError:
                canceled_s = time.perf_counter() - start_s
            else:
                raise RuntimeError("the second analysis in the child process was not canceled")
        finally:
            tempfile.tempdir = previous_tempdir
        after = _folder_content(folder)
        if after.get(project.name) != stored_bytes:
            raise RuntimeError("the canceled analysis changed the project file")
        left = sorted({*(after.keys() - before.keys()), *(p.name for p in temporary.iterdir())})
        if left:
            raise RuntimeError(f"temporary files are left in the folders: {', '.join(left)}")
    log(
        f"child process: analysis stored in {stored_s:.3f} s, second analysis canceled in "
        f"{canceled_s:.3f} s, project file unchanged, no temporary file left"
    )


def _folder_content(folder: Path) -> dict[str, bytes]:
    return {path.name: path.read_bytes() for path in folder.iterdir()}


def _run_child_job(
    job: "ChildJob[object]",
    name: str,
    deadline_s: float,
    cancel_when: Callable[[], bool] | None = None,
) -> None:
    """Run ``job`` in a worker thread, as the window does, and cancel it from this thread.

    The cancel comes when ``cancel_when`` is true. Raises ``JobCancelledError`` when the job was
    canceled and ``RuntimeError`` for any other error; ``name`` says which analysis it is. A job
    that still runs at ``deadline_s`` (of ``time.perf_counter``) is canceled and is such an error
    too. That does not end a child that is storing its result, which ends at the exit of this
    process, or one that is still being started. The thread is a daemon: one that is stuck in the
    start of the child must not keep this process alive.
    """
    from mrfoundry.app.solver_process import JobCancelledError

    errors: list[Exception] = []
    stages: list[str] = []

    def run() -> None:
        try:
            job(stages.append)
        except Exception as error:
            errors.append(error)

    worker = threading.Thread(target=run, name="smoke-test-child-job", daemon=True)
    worker.start()
    # Not ``worker.join(timeout)``: in Python 3.13 it can rarely block until the thread ends, and
    # then the limit has no effect (python/cpython#161712; seen on Windows with 3.13.17, #2790).
    while worker.is_alive() and time.perf_counter() < deadline_s:
        if cancel_when is not None and cancel_when():
            job.cancel()  # a refused cancel shows as a job that was not canceled
            cancel_when = None
        time.sleep(_CHILD_POLL_S)
    if worker.is_alive():
        job.cancel()
        end_s = time.perf_counter() + _CHILD_END_WAIT_S
        while worker.is_alive() and time.perf_counter() < end_s:
            time.sleep(_CHILD_POLL_S)
        reached = f"the last stage was {stages[-1]!r}" if stages else "it reported no stage"
        raise RuntimeError(f"the {name} child process did not finish in time; {reached}")
    if errors:
        error = errors[0]
        if isinstance(error, JobCancelledError):
            raise error
        raise RuntimeError(
            f"the {name} analysis in the child process failed: {type(error).__name__}: {error}"
        ) from error
