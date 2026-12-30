"""The ``qapp`` fixture of the root ``conftest.py`` skips, instead of erroring, without a display.

The root ``conftest.py`` promises that the tests needing a ``QApplication`` are skipped when no
Qt platform is usable (a headless Linux machine without ``DISPLAY``, ``WAYLAND_DISPLAY`` or
``QT_QPA_PLATFORM``). A test that requests ``qapp`` without the ``gui`` marker used to error
at setup there, because the session then holds a plain ``QCoreApplication``. These tests run
a copy of that ``conftest.py`` in a separate pytest process with the platform variables
removed or set, so the promise is checked on every machine and on CI (which sets
``QT_QPA_PLATFORM=offscreen``).
"""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

_ROOT_CONFTEST = Path(__file__).resolve().parents[3] / "conftest.py"
_PLATFORM_VARIABLES = ("QT_QPA_PLATFORM", "DISPLAY", "WAYLAND_DISPLAY")
# A developer's -k, -m or --lf would deselect the child's tests and break the counts.
_REMOVED_VARIABLES = (*_PLATFORM_VARIABLES, "PYTEST_ADDOPTS")
_TESTS = """
from PySide6.QtWidgets import QApplication


def test_needs_the_application(qapp):
    assert isinstance(qapp, QApplication)


def test_needs_no_application():
    pass
"""
_TIMEOUT_S = 120.0


def _run_pytest(tmp_path: Path, platform: str | None) -> subprocess.CompletedProcess[str]:
    shutil.copyfile(_ROOT_CONFTEST, tmp_path / "conftest.py")
    (tmp_path / "test_qapp_user.py").write_text(_TESTS, encoding="utf-8")
    # An own ini file keeps the repo's pyproject.toml out when the base temp is inside it.
    (tmp_path / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if k not in _REMOVED_VARIABLES}
    if platform is not None:
        env["QT_QPA_PLATFORM"] = platform
    return subprocess.run(
        [
            sys.executable,
            *("-m", "pytest", "-p", "no:cacheprovider", "-rs", "-q"),
            *("-c", str(tmp_path / "pytest.ini"), "--rootdir", str(tmp_path)),
            str(tmp_path),
        ],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=_TIMEOUT_S,
        check=False,
    )


@pytest.mark.skipif(
    not sys.platform.startswith("linux"), reason="only Linux needs a display variable for Qt"
)
def test_qapp_skips_with_the_reason_when_no_qt_platform_is_usable(tmp_path: Path) -> None:
    result = _run_pytest(tmp_path, platform=None)
    output = result.stdout + result.stderr
    assert result.returncode == 0, output
    assert "1 passed, 1 skipped" in output, output
    assert "no display: set QT_QPA_PLATFORM=offscreen or DISPLAY to run GUI tests" in output


def test_qapp_is_a_qapplication_on_the_offscreen_platform(tmp_path: Path) -> None:
    result = _run_pytest(tmp_path, platform="offscreen")
    output = result.stdout + result.stderr
    assert result.returncode == 0, output
    assert "2 passed" in output, output
