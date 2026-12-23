"""``mrf analyze``, ``mrf run`` and ``mrf mesh`` say on stderr what they are doing.

The lines appear only when stderr is a terminal, each before its stage starts, and stdout does
not change. ``_Terminal`` stands in for the terminal; one test uses a real pseudo-terminal.
"""

import errno
import io
import os
import select
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import trimesh

import mrfoundry.mesh
from mrfoundry.app import cli, cli_analysis
from mrfoundry.workflow import distance_analysis

BLOCK_M = np.array([0.12, 0.08, 0.04])
CLI_TIMEOUT_S = 120

READING = "reading the casting model of the project..."
GRID = "generating the voxel grid..."
FIELD = "computing the distance field..."
MODULUS = "computing the solidification modulus..."
SAVING = "saving the results in the project..."
SURFACE = "writing the voxel boundary surface..."
ANALYSIS_LINES = [READING, GRID, FIELD, MODULUS, SAVING]

# Lines of mrf analyze and mrf run that differ between two runs of the same analysis.
_TIME_LINES = ("created:", "timings:", "total time:")


class _Terminal(io.StringIO):
    """A stderr that is a terminal; ``shown`` is the text that has been flushed."""

    def __init__(self) -> None:
        super().__init__()
        self.shown = ""

    def isatty(self) -> bool:
        return True

    def flush(self) -> None:
        super().flush()
        self.shown = self.getvalue()


class _BrokenTerminal(_Terminal):
    """A terminal that has gone: every write fails."""

    def write(self, s: str) -> int:
        raise OSError(errno.EIO, "Input/output error")


@pytest.fixture
def project(tmp_path: Path) -> Path:
    stl = tmp_path / "block.stl"
    trimesh.creation.box(extents=BLOCK_M).export(stl, file_type="stl")
    path = tmp_path / "block.mrcast"
    assert cli.main(["import", str(stl), "--unit", "m", "-o", str(path)]) == cli.EXIT_OK
    return path


def _stdout_lines(text: str) -> list[str]:
    """The lines of ``text``, with only the label of a line that holds a time."""
    return [
        next((label for label in _TIME_LINES if line.startswith(label)), line)
        for line in text.splitlines(keepends=True)
    ]


def _note_shown(
    monkeypatch: pytest.MonkeyPatch, module: Any, name: str, terminal: _Terminal, seen: list[str]
) -> None:
    """Make ``module.name`` add the last line the terminal shows to ``seen`` when it starts."""
    original: Callable[..., Any] = getattr(module, name)

    def noting(*args: Any, **kwargs: Any) -> Any:
        seen.append(terminal.shown.splitlines()[-1] if terminal.shown else "")
        return original(*args, **kwargs)

    monkeypatch.setattr(module, name, noting)


@pytest.mark.parametrize("command", ["analyze", "run"])
def test_each_stage_is_named_on_a_terminal_before_it_starts(
    command: str, project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    terminal = _Terminal()
    seen: list[str] = []
    for name in (
        "import_casting_model_from_project",
        "generate_voxel_grid",
        "analyze_distance_field",
        "casting_modulus",
        "save_project",
    ):
        _note_shown(monkeypatch, distance_analysis, name, terminal, seen)
    monkeypatch.setattr(sys, "stderr", terminal)
    assert cli.main([command, str(project)]) == cli.EXIT_OK
    assert seen == ANALYSIS_LINES
    assert terminal.getvalue().splitlines() == ANALYSIS_LINES


def test_mesh_says_that_it_generates_the_grid_before_it_starts(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    terminal = _Terminal()
    seen: list[str] = []
    for name in ("generate_voxel_grid", "voxel_boundary_surface"):
        _note_shown(monkeypatch, mrfoundry.mesh, name, terminal, seen)
    monkeypatch.setattr(sys, "stderr", terminal)
    surface = tmp_path / "surface.stl"
    assert cli.main(["mesh", str(project), "--surface-out", str(surface)]) == cli.EXIT_OK
    assert seen == [GRID, SURFACE]
    assert terminal.getvalue().splitlines() == [READING, GRID, SURFACE]


@pytest.mark.parametrize("command", ["analyze", "run", "mesh"])
def test_stdout_is_the_same_with_and_without_a_terminal(
    command: str,
    project: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    argv = [command, str(project), "--no-field"][: 2 if command == "mesh" else 3]
    capsys.readouterr()
    assert cli.main(argv) == cli.EXIT_OK
    captured = capsys.readouterr()
    assert captured.err == ""  # captured, so not a terminal: no progress lines
    monkeypatch.setattr(sys, "stderr", _Terminal())
    assert cli.main(argv) == cli.EXIT_OK
    assert _stdout_lines(capsys.readouterr().out) == _stdout_lines(captured.out)


@pytest.mark.parametrize("command", ["analyze", "run", "mesh"])
@pytest.mark.parametrize("stderr", [None, _BrokenTerminal()], ids=["closed", "broken-terminal"])
def test_a_closed_or_broken_stderr_does_not_stop_the_command(
    command: str,
    stderr: io.StringIO | None,
    project: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    capsys.readouterr()
    monkeypatch.setattr(sys, "stderr", stderr)
    assert cli.main([command, str(project)]) == cli.EXIT_OK
    out = capsys.readouterr().out
    assert "\nwarnings: 0\n" in out
    assert "..." not in out


def test_progress_without_a_console_or_on_a_closed_stream_is_dropped(
    capsys: pytest.CaptureFixture[str],
) -> None:
    closed = _Terminal()
    closed.close()
    cli_analysis.print_progress(GRID, None)
    cli_analysis.print_progress(GRID, closed)
    assert capsys.readouterr() == ("", "")


def test_a_stage_without_a_text_is_named_by_its_key() -> None:
    assert cli_analysis._stage_text("some_new_stage") == "some new stage..."


_RUN_MRF_WITH_A_FULL_TERMINAL = """
import io, sys
from mrfoundry.app import cli

class Terminal(io.TextIOWrapper):
    def isatty(self):
        return True

sys.stderr = Terminal(open("/dev/full", "wb"), line_buffering=True)
sys.exit(cli.main(sys.argv[1:]))
"""


@pytest.mark.skipif(not os.path.exists("/dev/full"), reason="needs /dev/full")
@pytest.mark.parametrize("command", ["analyze", "run", "mesh"])
def test_a_line_that_cannot_be_written_does_not_change_the_exit_code(
    command: str, project: Path
) -> None:
    """The line must not stay in the buffer of stderr: the flush at shutdown would exit with 120."""
    result = subprocess.run(
        [sys.executable, "-c", _RUN_MRF_WITH_A_FULL_TERMINAL, command, str(project)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        env={**os.environ, "PYTHONUNBUFFERED": ""},
        timeout=CLI_TIMEOUT_S,
        check=False,
    )
    assert result.returncode == cli.EXIT_OK
    assert b"warnings: 0" in result.stdout


def test_the_lines_reach_a_real_terminal(project: Path) -> None:
    """End to end: stderr is a pseudo-terminal and stdout a pipe."""
    if sys.platform == "win32":  # not a skipif mark: mypy reads this form
        pytest.skip("uses a pseudo-terminal")
    controller, terminal = os.openpty()
    try:
        try:
            result = subprocess.run(
                [sys.executable, "-m", "mrfoundry.app.cli", "mesh", str(project)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=terminal,
                timeout=CLI_TIMEOUT_S,
                check=False,
            )
            # Without a line to read, ``os.read`` would wait forever.
            ready, _, _ = select.select([controller], [], [], 0)
            shown = os.read(controller, 4096).decode() if ready else ""
        finally:
            os.close(terminal)
    finally:
        os.close(controller)
    assert result.returncode == cli.EXIT_OK
    assert shown.splitlines() == [READING, GRID]
    assert result.stdout.startswith(b"spacing (x, y, z): ")
