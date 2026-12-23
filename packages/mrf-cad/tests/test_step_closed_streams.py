"""``read_step`` works in a program started with closed standard streams (#1873)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox

from mrfoundry.cad import write_step

pytestmark = pytest.mark.skipif(
    sys.platform == "win32", reason="needs a POSIX shell to close the streams"
)

# Writes its result to a file, because the streams are closed: which of the descriptors 0 to 2
# are open before and after the reads, and the number of faces or the error. The first two reads
# start a reader process each at the same time; the third uses the one that stays idle.
_SCRIPT = """
import os, sys
from concurrent.futures import ThreadPoolExecutor
def open_descriptors():
    found = []
    for descriptor in range(3):
        try:
            os.fstat(descriptor)
        except OSError:
            continue
        found.append(descriptor)
    return found
before = open_descriptors()
from mrfoundry.cad import read_step, shape_signature
def faces_read(path):
    return shape_signature(read_step(path)).faces
try:
    with ThreadPoolExecutor(2) as pool:
        faces = list(pool.map(faces_read, [sys.argv[1]] * 2))
    faces.append(faces_read(sys.argv[1]))
except Exception as error:
    faces = repr(error)
after = open_descriptors()
with open(sys.argv[2], "w", encoding="utf-8") as file:
    file.write(f"{before} {after} {faces}")
"""


@pytest.mark.parametrize(
    ("closed", "still_open"),
    [
        ("", [0, 1, 2]),
        (">&-", [0, 2]),
        (">&- 2>&-", [0]),
        ("<&- >&-", [2]),
        ("<&- 2>&-", [1]),
        ("<&- >&- 2>&-", []),
    ],
)
def test_a_step_file_is_read(tmp_path: Path, closed: str, still_open: list[int]) -> None:
    path, result = tmp_path / "box.step", tmp_path / "result.txt"
    write_step(BRepPrimAPI_MakeBox(0.1, 0.1, 0.1).Shape(), path)
    subprocess.run(
        ["sh", "-c", f'exec "$@" {closed}', "sh", sys.executable, "-c", _SCRIPT, path, result],
        check=True,
        stdin=subprocess.DEVNULL,
    )
    # The standard descriptors are left as they were: closed ones stay closed.
    assert result.read_text(encoding="utf-8") == f"{still_open} {still_open} [6, 6, 6]"
