"""The smoke test's own logic, run in the pytest process (the subprocess run does not count).

``_check_app`` needs its own ``QApplication`` and is covered by the subprocess test in
``test_smoke_test.py``; here the log, the exit codes, the watchdog calls and the Qt-free
checks (such as the analysis of the demo solid, the STEP round trip and the results file of a
solidification) are tested.
"""

import faulthandler
import importlib
import io
import re
import sys
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

import pytest
from PySide6.QtCore import QLibraryInfo

from mrfoundry.app import smoke_test, solver_process
from mrfoundry.app.languages import LanguageSwitcher
from mrfoundry.app.smoke_test import _Log, _opengl_details, run_smoke_test
from mrfoundry.app.solver_process import JobReport

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication


class _Watchdog:
    """Records the faulthandler calls instead of arming a real watchdog in pytest."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.calls: list[str] = []
        fh = faulthandler
        monkeypatch.setattr(fh, "enable", lambda **_kw: self.calls.append("enable"))
        monkeypatch.setattr(
            fh,
            "dump_traceback_later",
            lambda timeout, **kw: self.calls.append(f"later {timeout} exit={kw['exit']}"),
        )
        monkeypatch.setattr(fh, "cancel_dump_traceback_later", lambda: self.calls.append("cancel"))
        monkeypatch.setattr(fh, "disable", lambda: self.calls.append("disable"))


def _stub_checks(monkeypatch: pytest.MonkeyPatch, *, fail_in: str | None = None) -> list[str]:
    ran: list[str] = []

    def make(name: str):  # type: ignore[no-untyped-def]
        def check(*_args: object) -> None:
            ran.append(name)
            if name == fail_in:
                raise RuntimeError(f"{name} broke")

        return check

    for name in (
        "_check_app",
        "_check_analysis",
        "_check_hot_spots",
        "_check_step",
        "_check_native",
        "_check_solidification",
        "_check_report",
        "_check_child_process",
    ):
        monkeypatch.setattr(smoke_test, name, make(name))
    return ran


def test_log_lines_are_timestamped_and_flushed() -> None:
    stream = io.StringIO()
    _Log(stream)("hello")
    assert re.fullmatch(r"\[smoke-test +\d+\.\d{3} s\] hello\n", stream.getvalue())


def test_success_exits_zero_and_writes_the_log_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    watchdog = _Watchdog(monkeypatch)
    ran = _stub_checks(monkeypatch)
    log_path = tmp_path / "nested" / "smoke.log"
    assert run_smoke_test(["mrf-app"], log_path) == 0
    assert ran == [
        "_check_app",
        "_check_analysis",
        "_check_hot_spots",
        "_check_step",
        "_check_native",
        "_check_solidification",
        "_check_report",
        "_check_child_process",
    ]
    text = log_path.read_text(encoding="utf-8")
    assert "frozen bundle: False" in text
    assert text.rstrip().endswith("PASSED")
    assert watchdog.calls == [
        "enable",
        f"later {smoke_test.SMOKE_TEST_TIMEOUT_S} exit=True",
        "cancel",
        "disable",
    ]


def test_a_failing_check_exits_one_names_the_error_and_stops(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    watchdog = _Watchdog(monkeypatch)
    ran = _stub_checks(monkeypatch, fail_in="_check_analysis")
    log_path = tmp_path / "smoke.log"
    assert run_smoke_test(["mrf-app"], log_path) == 1
    assert ran == ["_check_app", "_check_analysis"]
    text = log_path.read_text(encoding="utf-8")
    assert "FAILED: RuntimeError: _check_analysis broke" in text
    assert "PASSED" not in text
    assert watchdog.calls[-2:] == ["cancel", "disable"]  # the watchdog is always disarmed


def test_without_console_and_log_file_the_result_is_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sys, "stderr", None)
    assert run_smoke_test(["mrf-app"]) == 1


def test_without_log_file_the_log_goes_to_stderr(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _Watchdog(monkeypatch)
    _stub_checks(monkeypatch)
    monkeypatch.setattr(sys, "stderr", io.StringIO())
    assert run_smoke_test(["mrf-app"]) == 0
    assert isinstance(sys.stderr, io.StringIO)
    assert sys.stderr.getvalue().rstrip().endswith("PASSED")


def test_opengl_details_of_an_empty_report_are_empty() -> None:
    assert _opengl_details("") == []
    assert _opengl_details("OpenGL extensions:\n  GL_ARB_foo\n") == []


def test_demo_solid_analysis_check_logs_a_populated_grid() -> None:
    stream = io.StringIO()
    smoke_test._check_analysis(_Log(stream))
    text = stream.getvalue()
    assert re.search(r"analysis: grid \d+ x \d+ x \d+ cells \(\d+ inside\)", text)
    assert "e+" not in text


def test_hot_spot_check_logs_the_zones_and_routes() -> None:
    stream = io.StringIO()
    log = _Log(stream)
    smoke_test._check_hot_spots(smoke_test._check_analysis(log), log)
    match = re.search(
        r"hot spots: (\d+) zone\(s\), .*feeding routes: \d+ route\(s\)", stream.getvalue()
    )
    assert match is not None
    assert int(match.group(1)) >= 1
    assert "e+" not in stream.getvalue()
    assert re.search(
        r"hot spot convergence: 1 hot spot\(s\) at h, 1 hot spot\(s\) at h/2, \d+ match\(es\)",
        stream.getvalue(),
    )


def test_a_convergence_study_without_hot_spots_fails_the_smoke_test(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The counts are hot spots, not the grid's first axis (the label array's length)."""
    import mrfoundry.analysis.hot_spot_convergence as convergence

    real = convergence.hot_spot_convergence

    def without_hot_spots(*args: Any, **kwargs: Any) -> Any:
        study = real(*args, **kwargs)
        monkeypatch.setattr(type(study.comparison), "fine_count", property(lambda _s: 0))
        return study

    log = _Log(io.StringIO())
    demo = smoke_test._check_analysis(log)
    monkeypatch.setattr(convergence, "hot_spot_convergence", without_hot_spots)
    with pytest.raises(RuntimeError, match="no hot spot"):
        smoke_test._check_hot_spots(demo, log)


def test_a_failing_convergence_step_fails_the_smoke_test(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """An error of the convergence study, such as ``scipy.optimize`` missing from the bundle."""
    import mrfoundry.analysis.hot_spot_convergence as convergence

    def broken(*_args: object, **_kwargs: object) -> None:
        raise ImportError("No module named 'scipy.optimize'")

    _Watchdog(monkeypatch)
    monkeypatch.setattr(smoke_test, "_check_app", lambda *_a: None)
    monkeypatch.setattr(smoke_test, "_check_step", lambda *_a: None)
    monkeypatch.setattr(convergence, "hot_spot_convergence", broken)
    log_path = tmp_path / "smoke.log"
    assert run_smoke_test(["mrf-app"], log_path) == 1
    assert "FAILED: ImportError" in log_path.read_text(encoding="utf-8")


def test_a_failing_hot_spot_step_fails_the_smoke_test(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """An error of the real step, such as a SciPy module missing from the bundle."""
    import mrfoundry.workflow

    def broken(*_args: object, **_kwargs: object) -> None:
        raise ImportError("No module named 'scipy.optimize'")

    _Watchdog(monkeypatch)
    monkeypatch.setattr(smoke_test, "_check_app", lambda *_a: None)
    monkeypatch.setattr(smoke_test, "_check_step", lambda *_a: None)
    monkeypatch.setattr(mrfoundry.workflow, "analyze_hot_spots", broken)
    log_path = tmp_path / "smoke.log"
    assert run_smoke_test(["mrf-app"], log_path) == 1
    assert "FAILED: ImportError" in log_path.read_text(encoding="utf-8")


def test_step_round_trip_check_logs_the_import() -> None:
    stream = io.StringIO()
    smoke_test._check_step(_Log(stream))
    text = stream.getvalue()
    assert "STEP round trip:" in text
    assert re.search(r"\d+ triangles", text)


def test_solidification_check_reads_a_run_back_and_tries_both_load_orders(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    orders: list[bool] = []
    real = solver_process.run_in_child_process

    def recorded(job: Any, args: tuple[str, bool]) -> Any:
        assert job is smoke_test._use_both_hdf5
        orders.append(args[1])
        return real(job, args)

    monkeypatch.setattr(solver_process, "run_in_child_process", recorded)
    stream = io.StringIO()
    smoke_test._check_solidification(_Log(stream))
    text = stream.getvalue()
    match = re.search(
        r"solidification: \d+ cells, (\d+) steps, results file (\d+) bytes read back, "
        r"\d+ warning\(s\), \d+\.\d{3} s\n",
        text,
    )
    assert match is not None, text
    assert int(match.group(1)) > 0
    assert int(match.group(2)) > 0
    assert orders == [False, True]
    assert re.search(
        r"HDF5 load order: h5py before VTK and VTK before h5py both work, \d+\.\d{3} s\n", text
    )


def test_a_bundle_without_h5py_fails_the_smoke_test(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _Watchdog(monkeypatch)
    for name in ("_check_app", "_check_analysis", "_check_hot_spots", "_check_step"):
        monkeypatch.setattr(smoke_test, name, lambda *_a: None)
    monkeypatch.setattr("mrfoundry.solid.results_file.h5py", None)  # as after a failed import
    log_path = tmp_path / "smoke.log"
    assert run_smoke_test(["mrf-app"], log_path) == 1
    log = log_path.read_text(encoding="utf-8")
    assert "FAILED: ImportError" in log
    assert "h5py" in log


def test_a_results_file_with_other_times_fails_the_smoke_test(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import mrfoundry.solid as solid

    real = solid.load_solidification_result

    def changed(path: Path) -> Any:
        result = real(path)
        return replace(result, solidification_time_s=result.solidification_time_s + 1.0)

    monkeypatch.setattr(solid, "load_solidification_result", changed)
    with pytest.raises(RuntimeError, match="other solidification times"):
        smoke_test._check_solidification(_Log(io.StringIO()))


def test_a_casting_that_stays_liquid_fails_the_smoke_test(monkeypatch: pytest.MonkeyPatch) -> None:
    import mrfoundry.workflow as workflow

    real = workflow.run_solidification

    def liquid(*args: Any) -> Any:
        run = real(*args)
        times_s = run.result.solidification_time_s * float("nan")
        return replace(run, result=replace(run.result, solidification_time_s=times_s))

    monkeypatch.setattr(workflow, "run_solidification", liquid)
    with pytest.raises(RuntimeError, match="became solid"):
        smoke_test._check_solidification(_Log(io.StringIO()))


def test_a_results_copy_with_other_bytes_fails(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import mrfoundry.solid as solid

    results = tmp_path / "results.h5"
    results.write_bytes(b"one")
    monkeypatch.setattr(solid, "load_solidification_result", lambda _path: None)
    monkeypatch.setattr(
        solid, "save_solidification_result", lambda _result, path: path.write_bytes(b"other")
    )
    with pytest.raises(RuntimeError, match="other bytes"):
        smoke_test._check_results_copy(results, tmp_path / "copy.h5")


def test_other_points_in_the_file_of_vtk_fail(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import vtkmodules.vtkIOHDF as vtk_hdf
    from vtkmodules.vtkCommonDataModel import vtkPolyData

    class EmptyReader:
        def SetFileName(self, _name: str) -> None: ...

        def Update(self) -> None: ...

        def GetOutput(self) -> vtkPolyData:
            return vtkPolyData()

    monkeypatch.setattr(vtk_hdf, "vtkHDFReader", EmptyReader)
    with pytest.raises(RuntimeError, match="VTK read other points"):
        smoke_test._check_vtk_hdf5(tmp_path / "triangle.vtkhdf")


def test_a_crash_with_both_hdf5_libraries_fails_the_smoke_test(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The child process ends without an answer, as after a clash of the two libraries."""
    # The child imports its job by name (solver_process_jobs.py says why it is not one from here).
    monkeypatch.syspath_prepend(str(Path(__file__).parent))
    jobs = importlib.import_module("solver_process_jobs")
    real = solver_process.run_in_child_process
    monkeypatch.setattr(
        solver_process, "run_in_child_process", lambda _job, _args: real(jobs.exit_with, (3,))
    )
    with pytest.raises(solver_process.JobCrashedError) as caught:
        smoke_test._check_solidification(_Log(io.StringIO()))
    assert caught.value.exit_code == 3


@pytest.mark.parametrize("vtk_first", [False, True])
def test_a_library_that_is_loaded_already_does_not_count_as_a_load_order(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, vtk_first: bool
) -> None:
    """In this process both libraries are loaded, so neither order can be tested."""
    import vtkmodules.vtkIOHDF  # noqa: F401

    import mrfoundry.solid  # noqa: F401 - loads h5py

    monkeypatch.setattr(smoke_test, "_check_vtk_hdf5", lambda *_a: None)
    monkeypatch.setattr(smoke_test, "_check_results_copy", lambda *_a: None)
    with pytest.raises(RuntimeError, match="loaded too early"):
        smoke_test._use_both_hdf5(cast("JobReport", None), str(tmp_path), vtk_first)


@pytest.fixture
def polish_switcher(qapp: "QApplication") -> Iterator[LanguageSwitcher]:
    instance = LanguageSwitcher(qapp)
    yield instance
    instance.set_language("en")


@pytest.mark.gui
def test_qt_catalog_check_logs_the_translated_standard_button(
    polish_switcher: LanguageSwitcher,
) -> None:
    polish_switcher.set_language("pl")
    stream = io.StringIO()
    smoke_test._check_qt_catalog(_Log(stream))
    assert re.search(r"Qt catalog for 'pl' loaded: 'Cancel' -> 'Anuluj'", stream.getvalue())


@pytest.mark.gui
def test_qt_catalog_check_fails_when_the_qt_catalog_is_missing(
    polish_switcher: LanguageSwitcher, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The app's own catalog loads, Qt's does not (no ``qtbase_pl.qm`` in the directory)."""
    monkeypatch.setattr(QLibraryInfo, "path", lambda _which: str(tmp_path))
    polish_switcher.set_language("pl")
    stream = io.StringIO()
    with pytest.raises(RuntimeError, match=r"Qt's own catalog for 'pl' did not load.*'Cancel'"):
        smoke_test._check_qt_catalog(_Log(stream))
    assert stream.getvalue() == ""


@pytest.mark.gui
def test_qt_catalog_check_fails_in_the_source_language(qapp: "QApplication") -> None:
    with pytest.raises(RuntimeError, match="did not load"):
        smoke_test._check_qt_catalog(_Log(io.StringIO()))


@pytest.mark.gui
@pytest.mark.usefixtures("pdf_fonts")
def test_report_check_logs_the_html_and_pdf_sizes() -> None:
    stream = io.StringIO()
    smoke_test._check_report(_Log(stream))
    assert re.search(
        r"report: HTML \d+ bytes, PDF \d+ bytes \(starts with %PDF-\), \d+\.\d{3} s",
        stream.getvalue(),
    )


def _run_report_check_without_fonts(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, platform_name: str
) -> tuple[int, str]:
    from PySide6.QtGui import QFontDatabase, QGuiApplication

    _Watchdog(monkeypatch)
    for name in (
        "_check_app",
        "_check_analysis",
        "_check_hot_spots",
        "_check_step",
        "_check_solidification",
        "_check_child_process",
    ):
        monkeypatch.setattr(smoke_test, name, lambda *_a: None)
    monkeypatch.setattr(QFontDatabase, "families", staticmethod(lambda *_a: []))
    monkeypatch.setattr(QGuiApplication, "platformName", staticmethod(lambda: platform_name))
    log_path = tmp_path / "smoke.log"
    code = run_smoke_test(["mrf-app"], log_path)
    return code, log_path.read_text(encoding="utf-8")


def test_report_check_fails_the_run_without_fonts_on_a_native_platform(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """``PdfFontsMissingError`` is not swallowed: exit code 1 and the error in the log."""
    code, log = _run_report_check_without_fonts(monkeypatch, tmp_path, "windows")
    assert code == 1
    assert "FAILED: PdfFontsMissingError" in log


@pytest.mark.parametrize("platform_name", ["offscreen", "minimal"])
def test_report_check_skips_the_pdf_without_fonts_on_a_windowless_platform(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, platform_name: str
) -> None:
    code, log = _run_report_check_without_fonts(monkeypatch, tmp_path, platform_name)
    assert code == 0
    assert re.search(
        rf"report: HTML \d+ bytes, PDF skipped \(no fonts on the {platform_name} platform\)\n",
        log,
    )
    assert "FAILED" not in log


def test_report_check_rejects_a_file_that_is_not_a_pdf(monkeypatch: pytest.MonkeyPatch) -> None:
    import mrfoundry.app.report_pdf as report_pdf

    monkeypatch.setattr(report_pdf, "html_to_pdf_bytes", lambda *_a, **_k: b"not a pdf")
    with pytest.raises(RuntimeError, match="does not start with"):
        smoke_test._check_report(_Log(io.StringIO()))


def _tools_distributions() -> set[str]:
    """The tracked list of the bundle check, without the names that only a solidification run
    records: the project of the report step is imported and analyzed, without such a run."""
    import importlib.util

    from mrfoundry.workflow import distance_analysis, model_import, solidification

    tool = Path(__file__).resolve().parents[3] / "tools" / "check_bundle_tool_versions.py"
    spec = importlib.util.spec_from_file_location("l14_check_bundle_tool_versions", tool)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    names: tuple[str, ...] = module.TRACKED_DISTRIBUTIONS
    only_solidification = (
        set(solidification._TRACKED_DISTRIBUTIONS)
        - set(model_import._TRACKED_DISTRIBUTIONS)
        - set(distance_analysis._TRACKED_DISTRIBUTIONS)
    )
    assert only_solidification == {"mrf-solid"}
    return set(names) - only_solidification


@pytest.mark.gui  # renders the PDF, which needs a QApplication
def test_report_check_logs_the_recorded_tool_versions() -> None:
    stream = io.StringIO()
    smoke_test._check_report(_Log(stream))
    line = next(x for x in stream.getvalue().splitlines() if "] versions: " in x)
    recorded = dict(item.split("=", 1) for item in line.split("versions: ", 1)[1].split(", "))
    assert set(recorded) == _tools_distributions()
    assert all(recorded.values())


def test_expected_distributions_equal_the_tracked_list_of_the_bundle_check() -> None:
    """The bundle has no tools/ folder, so the smoke test reads the names from the code."""
    assert set(smoke_test._expected_distributions("step")) == _tools_distributions()


def test_step_only_names_are_the_step_names_of_the_model_import() -> None:
    from mrfoundry.workflow import model_import

    assert smoke_test._STEP_ONLY_DISTRIBUTIONS == ("mrf-cad", "cadquery-ocp-novtk")
    assert smoke_test._STEP_ONLY_DISTRIBUTIONS == model_import._STEP_DISTRIBUTIONS


def test_step_only_names_count_only_for_a_step_import() -> None:
    step = smoke_test._expected_distributions("step")
    stl = smoke_test._expected_distributions("stl")
    for name in ("mrf-cad", "cadquery-ocp-novtk"):
        assert name in step
        assert name not in stl
    assert set(step) - set(stl) == {"mrf-cad", "cadquery-ocp-novtk"}


def test_report_check_fails_when_a_tool_version_is_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import mrfoundry.workflow.model_import as model_import

    real = model_import.tool_versions
    monkeypatch.setattr(
        model_import,
        "tool_versions",
        lambda names: {k: v for k, v in real(names).items() if k != "trimesh"},
    )
    with pytest.raises(RuntimeError, match=r"tool_versions lacks .*trimesh"):
        smoke_test._check_report(_Log(io.StringIO()))


@pytest.mark.gui  # renders the PDF, which needs a QApplication
def test_report_check_logs_the_recorded_build_identity() -> None:
    from mrfoundry.project.build_identity import build_versions

    stream = io.StringIO()
    smoke_test._check_report(_Log(stream))
    line = next(x for x in stream.getvalue().splitlines() if "] build: " in x)
    expected = build_versions()
    assert line.endswith(
        f"build: commit {expected['build commit']}, app version {expected['app version']}"
    )


def test_report_check_fails_when_the_build_identity_is_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import mrfoundry.workflow.model_import as model_import

    real = model_import.tool_versions
    monkeypatch.setattr(
        model_import,
        "tool_versions",
        lambda names: {k: v for k, v in real(names).items() if k != "build commit"},
    )
    # The distance analysis records the tools again, so it must lose the key too.
    import mrfoundry.workflow.distance_analysis as distance_analysis

    monkeypatch.setattr(distance_analysis, "tool_versions", model_import.tool_versions)
    with pytest.raises(RuntimeError, match=r"tool_versions lacks build commit"):
        smoke_test._check_report(_Log(io.StringIO()))
