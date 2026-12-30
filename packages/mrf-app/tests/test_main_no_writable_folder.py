"""``mrf-app`` with no writable folder at all: one clear line instead of a traceback.

Matplotlib, which PyVista imports, raises an ``OSError`` when neither its own folder nor a
temporary folder is writable. That happens while the main window module is imported.
"""

import os
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from mrfoundry.app import main as main_module
from mrfoundry.app.main_window import APP_NAME

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

# Permissions do not stop root (a container), so the temporary folder fails by a patch.
_START_WITHOUT_TEMPORARY_FOLDER = """
import sys
import tempfile

def no_folder(*args, **kwargs):
    raise FileNotFoundError("No usable temporary directory found")

tempfile.mkdtemp = no_folder
from mrfoundry.app.main import main
sys.exit(main(["mrf-app", *sys.argv[1:]]))
"""

_ERROR = OSError("no folder /ro/matplotlib; set the MPLCONFIGDIR environment variable")


@pytest.mark.gui
@pytest.mark.parametrize("smoke_test", [False, True])
def test_start_without_a_writable_folder_ends_with_one_line(
    tmp_path: Path, smoke_test: bool
) -> None:
    log = tmp_path / "smoke.log"
    args = ["--smoke-test", "--smoke-test-log", str(log)] if smoke_test else []
    blocker = tmp_path / "file"
    blocker.touch()
    folder = blocker / "matplotlib"  # below a file: cannot be created, not even by root

    result = subprocess.run(
        [sys.executable, "-c", _START_WITHOUT_TEMPORARY_FOLDER, *args],
        env={**os.environ, "MPLCONFIGDIR": str(folder), "QT_QPA_PLATFORM": "offscreen"},
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
        check=False,
    )

    assert result.returncode == 1, result.stderr
    assert "Traceback" not in result.stderr
    last_line = result.stderr.splitlines()[-1]
    assert last_line.startswith(f"error: {APP_NAME} cannot start because it has no folder")
    assert str(folder) in last_line
    if smoke_test:
        assert log.read_text(encoding="utf-8").splitlines() == [last_line]


def test_the_smoke_test_log_says_it_when_there_is_no_stderr(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(sys, "stderr", None)
    log = tmp_path / "smoke.log"

    for path in (log, tmp_path / "missing" / "smoke.log"):  # the second cannot be written
        main_module._report_no_writable_folder(
            _ERROR, ["mrf-app"], message_box=False, log_path=path
        )

    assert str(_ERROR) in log.read_text(encoding="utf-8")


def _boxes(monkeypatch: pytest.MonkeyPatch, platform: str) -> list[tuple[str, str]]:
    """Record the message boxes shown while Qt reports ``platform`` as its platform."""
    from PySide6.QtWidgets import QApplication, QMessageBox

    boxes: list[tuple[str, str]] = []
    monkeypatch.setattr(
        QMessageBox, "critical", lambda _parent, title, text: boxes.append((title, text))
    )
    monkeypatch.setattr(QApplication, "platformName", lambda: platform)
    monkeypatch.setenv("DISPLAY", ":0")
    return boxes


@pytest.mark.gui
def test_message_box_says_it_when_there_is_no_stderr(
    monkeypatch: pytest.MonkeyPatch, qapp: "QApplication"
) -> None:
    boxes = _boxes(monkeypatch, "windows")
    monkeypatch.setattr(sys, "stderr", None)

    main_module._report_no_writable_folder(_ERROR, ["mrf-app"], message_box=True)

    [(title, text)] = boxes
    assert title == APP_NAME
    assert text.startswith(f"{APP_NAME} cannot start")
    assert str(_ERROR) in text


@pytest.mark.gui
@pytest.mark.parametrize(("platform", "message_box"), [("offscreen", True), ("windows", False)])
def test_no_message_box_where_nobody_can_close_it(
    monkeypatch: pytest.MonkeyPatch,
    qapp: "QApplication",
    capsys: pytest.CaptureFixture[str],
    platform: str,
    message_box: bool,
) -> None:
    boxes = _boxes(monkeypatch, platform)

    main_module._report_no_writable_folder(_ERROR, ["mrf-app"], message_box=message_box)

    assert boxes == []
    assert str(_ERROR) in capsys.readouterr().err


@pytest.mark.skipif(sys.platform in ("win32", "darwin"), reason="a display is always there")
def test_no_message_box_without_a_display(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    assert not main_module._can_show_message_box()


def test_other_import_errors_are_not_reported_as_a_missing_folder(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Broken:
        def find_spec(self, name: str, path: object, target: object = None) -> None:
            if name == "mrfoundry.app.main_window":
                raise OSError("disk read error")

    monkeypatch.delitem(sys.modules, "mrfoundry.app.main_window")
    monkeypatch.setattr(sys, "meta_path", [Broken(), *sys.meta_path])

    with pytest.raises(OSError, match="disk read error"):
        main_module.main(["mrf-app"])
