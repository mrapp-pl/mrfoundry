"""``mrf --version`` prints the app version without a command and without Qt or VTK."""

from __future__ import annotations

import subprocess
import sys

import pytest

from mrfoundry.app import cli
from mrfoundry.app.version import app_version

_PROBE = (
    "import sys\n"
    "import mrfoundry.app.cli\n"
    "try:\n"
    "    mrfoundry.app.cli.main(['--version'])\n"
    "except SystemExit as exc:\n"
    "    code = exc.code\n"
    "else:\n"
    "    code = 'no exit'\n"
    "names = ('PySide6', 'shiboken6', 'pyvista', 'vtk', 'vtkmodules')\n"
    "loaded = sorted({m.split('.')[0] for m in sys.modules if m.split('.')[0] in names})\n"
    "print(f'exit={code}', file=sys.stderr)\n"
    "print('loaded=' + ','.join(loaded), file=sys.stderr)\n"
)


def test_version_prints_the_app_version_and_exits_0(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exit_info:
        cli.main(["--version"])
    assert exit_info.value.code == 0
    captured = capsys.readouterr()
    assert captured.out == f"mrf {app_version()}\n"
    assert captured.err == ""


def test_version_wins_over_a_command(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exit_info:
        cli.main(["--version", "info", "missing.mrcast"])
    assert exit_info.value.code == 0
    assert capsys.readouterr().out == f"mrf {app_version()}\n"


def test_version_loads_neither_qt_nor_vtk() -> None:
    run = subprocess.run(
        [sys.executable, "-c", _PROBE], capture_output=True, text=True, check=True, timeout=120
    )
    assert run.stdout == f"mrf {app_version()}\n"
    assert run.stderr.splitlines() == ["exit=0", "loaded="]


def test_the_gui_modules_use_the_same_version_function() -> None:
    probe = (
        "import mrfoundry.app.main as m, mrfoundry.app.main_window as w,"
        " mrfoundry.app.version as v\n"
        "print(m.app_version is v.app_version, w.app_version is v.app_version)\n"
    )
    run = subprocess.run(
        [sys.executable, "-c", probe], capture_output=True, text=True, check=True, timeout=120
    )
    assert run.stdout.strip() == "True True"
