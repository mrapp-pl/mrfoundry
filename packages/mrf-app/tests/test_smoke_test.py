"""``mrf-app --smoke-test`` builds the window, renders (or skips with a reason) and exits."""

import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from mrfoundry.app.main import _parse_args
from mrfoundry.app.opengl import DISABLE_3D_VIEW_ENV
from mrfoundry.app.smoke_test import _opengl_details

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

_TIMEOUT_S = 300


def _run_smoke_test(
    tmp_path: Path, env: dict[str, str], prefix: list[str] | None = None
) -> tuple[int, str]:
    log_path = tmp_path / "smoke.log"
    command = [sys.executable, "-m", "mrfoundry.app", "--smoke-test", "--smoke-test-log"]
    result = subprocess.run(
        [*(prefix or []), *command, str(log_path)],
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=_TIMEOUT_S,
    )
    log = log_path.read_text(encoding="utf-8") if log_path.exists() else ""
    return result.returncode, log + result.stderr


def test_options_are_split_from_the_qt_arguments(tmp_path: Path) -> None:
    log_path = tmp_path / "log.txt"
    args, qt_argv = _parse_args(
        ["mrf-app", "--smoke-test", "-platform", "offscreen", "--smoke-test-log", str(log_path)]
    )
    assert args.smoke_test
    assert args.smoke_test_log == log_path
    assert qt_argv == ["mrf-app", "-platform", "offscreen"]


def test_plain_start_is_not_a_smoke_test() -> None:
    args, qt_argv = _parse_args(["mrf-app"])
    assert not args.smoke_test
    assert args.smoke_test_log is None
    assert qt_argv == ["mrf-app"]


def test_opengl_details_keep_vendor_renderer_and_version() -> None:
    report = (
        "OpenGL vendor string:  Mesa\nOpenGL renderer string:  llvmpipe\n"
        "OpenGL version string:  4.5\nOpenGL extensions:\n  GL_ARB_foo\n"
    )
    assert _opengl_details(report) == [
        "OpenGL vendor string:  Mesa",
        "OpenGL renderer string:  llvmpipe",
        "OpenGL version string:  4.5",
    ]


@pytest.mark.gui
@pytest.mark.usefixtures("pdf_fonts")
def test_smoke_test_passes(tmp_path: Path) -> None:
    code, log = _run_smoke_test(tmp_path, dict(os.environ))
    assert code == 0, log
    assert "PASSED" in log
    assert "language 'pl' loaded" in log
    assert "Qt catalog for 'pl' loaded: 'Cancel' ->" in log
    assert "analysis: grid" in log
    assert "STEP round trip" in log
    assert "native module: _native." in log
    assert "solidification: " in log
    assert "HDF5 load order: h5py before VTK and VTK before h5py both work" in log
    assert "child process: analysis stored in" in log


@pytest.mark.gui
@pytest.mark.usefixtures("pdf_fonts")
def test_smoke_test_without_opengl_skips_the_3d_view_and_passes(tmp_path: Path) -> None:
    code, log = _run_smoke_test(tmp_path, {**os.environ, DISABLE_3D_VIEW_ENV: "1"})
    assert code == 0, log
    assert "3D view SKIPPED" in log
    assert "PASSED" in log


@pytest.mark.skipif(
    not sys.platform.startswith("linux") or shutil.which("xvfb-run") is None,
    reason="needs Linux with xvfb-run",
)
def test_smoke_test_renders_a_frame_under_xvfb(tmp_path: Path) -> None:
    env = {key: value for key, value in os.environ.items() if key != "QT_QPA_PLATFORM"}
    xvfb = [str(shutil.which("xvfb-run")), "-a", "-s", "-screen 0 1280x1024x24"]
    code, log = _run_smoke_test(tmp_path, env, prefix=xvfb)
    assert code == 0, log
    assert "first frame rendered" in log


@pytest.mark.gui
def test_opengl_probe_reports_a_reason(
    monkeypatch: pytest.MonkeyPatch, qapp: "QApplication"
) -> None:
    from mrfoundry.app.opengl import probe_opengl

    assert qapp is not None
    status = probe_opengl()
    assert status.reason
    monkeypatch.setenv(DISABLE_3D_VIEW_ENV, "1")
    disabled = probe_opengl()
    assert not disabled.available
    assert DISABLE_3D_VIEW_ENV in disabled.reason
