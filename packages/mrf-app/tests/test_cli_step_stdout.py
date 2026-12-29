"""The stdout of ``mrf import <STEP file>`` and ``mrf export-step`` holds only the CLI's own lines.

OCCT prints its transfer statistics (with ANSI colors and the path of the file) through the
C++ standard output. ``capsys`` and even ``capfd`` can miss that until the process exits, so
the commands run in a child process whose whole stdout is collected (see also
``mrf-cad/tests/test_step_occt_output.py``, which checks ``read_step`` and ``write_step``).
"""

import os
import re
import subprocess
import sys
from pathlib import Path

from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox

from mrfoundry.cad import write_step

# The lines ``cli.py`` prints to stdout: ``_import`` ("created", "project:", "solid:"),
# ``_print_model`` ("reader:", "source unit:", "size:", "triangles:", "watertight:",
# "surface area:", "volume:") and ``cli_step._export_step`` ("wrote", "solid:", "schema:",
# "validity check:", "read-back check:", "volume:").
STDOUT_PREFIXES = (
    "created ",
    "project: ",
    "reader: ",
    "source unit: ",
    "size: ",
    "triangles: ",
    "watertight: ",
    "surface area: ",
    "volume: ",
    "solid: ",
    "wrote ",
    "schema: ",
    "validity check: ",
    "read-back check: ",
)

_CHILD = "import sys; from mrfoundry.app.cli import main; raise SystemExit(main(sys.argv[1:]))"


def _mrf(args: list[str], scratch: Path) -> str:
    """Run the CLI in a child process and return its stdout (exit code 0, empty stderr)."""
    scratch.mkdir(exist_ok=True)
    env = {
        **os.environ,
        "PYTHONIOENCODING": "utf-8",
        "TMP": str(scratch),
        "TEMP": str(scratch),
        "TMPDIR": str(scratch),
    }
    result = subprocess.run(
        [sys.executable, "-c", _CHILD, *args],
        capture_output=True,
        env=env,
        check=False,
        # Generous: a hung OCCT call must fail this test, not block CI until the job limit.
        timeout=300,
    )
    stdout = result.stdout.decode("utf-8")
    stderr = result.stderr.decode("utf-8")
    assert result.returncode == 0, stderr
    assert stderr == ""
    return stdout


def _assert_cli_lines_only(stdout: str, scratch: Path) -> None:
    assert stdout.strip()
    assert "\x1b" not in stdout
    assert "Statistics on Transfer" not in stdout.replace(str(scratch.parent), "")
    assert str(scratch) not in stdout  # the temporary files of the STEP reader and writer
    for line in stdout.splitlines():
        assert line.startswith(STDOUT_PREFIXES), f"stray stdout line: {line!r}"


def test_step_import_and_export_step_print_only_cli_lines(tmp_path: Path) -> None:
    folder = tmp_path / "odlew żeliwny"
    folder.mkdir()
    model = folder / "korpus żeliwny.step"
    write_step(BRepPrimAPI_MakeBox(0.1, 0.05, 0.02).Shape(), model)
    project = folder / "korpus żeliwny.mrcast"
    scratch = tmp_path / "scratch"

    imported = _mrf(["import", str(model), "-o", str(project)], scratch)
    _assert_cli_lines_only(imported, scratch)
    assert re.search(r"^solid: cad/", imported, re.MULTILINE)

    exported = _mrf(["export-step", str(project), str(folder / "out żeliwo.step")], scratch)
    _assert_cli_lines_only(exported, scratch)
    assert "validity check: passed" in exported
