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

# The scripts write their result to a file, because the streams are closed.
#
# Imports can leave files open for good: with Python 3.14, ``random`` can keep ``/dev/urandom``
# open and ``ctypes`` the interpreter (#2076). They would take the closed standard descriptors
# before the first read, so the null device holds these descriptors during the imports.
_COMMON = """
import os, sys
from types import SimpleNamespace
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
filled = []
while (descriptor := os.open(os.devnull, os.O_RDWR)) < 3:
    filled.append(descriptor)
os.close(descriptor)
from mrfoundry.cad import read_step, shape_signature, step_read_process
for descriptor in filled:
    os.close(descriptor)
def faces_read():
    try:
        return shape_signature(read_step(sys.argv[1])).faces
    except Exception as error:
        return repr(error)
def write_result(result):
    with open(sys.argv[2], "w", encoding="utf-8") as file:
        file.write(str(result))
"""

# The standard descriptors that are open before and after the reads, and the number of faces.
# The second read uses the idle reader process.
_READ_TWICE = """
faces = [faces_read(), faces_read()]
write_result((before, open_descriptors(), faces))
"""

# Another thread can have a file open on the free standard descriptors while they are filled,
# and close it just before the pipe is made. Forced here in one thread; the pipe to the reader
# process and the pipes of multiprocessing then find the descriptors free.
_READ_WHILE_FILES_CLOSE = """
held = []
while (descriptor := os.open(sys.argv[1], os.O_RDONLY)) < 3:
    held.append(descriptor)
os.close(descriptor)
context = step_read_process._STEP_READ_CONTEXT
def pipe():
    for descriptor in held:
        os.close(descriptor)
    return context.Pipe()
step_read_process._STEP_READ_CONTEXT = SimpleNamespace(Pipe=pipe, Process=context.Process)
faces = faces_read()
on_standard = [r._connection.fileno() < 3 for r in step_read_process._idle_step_readers]
write_result((held, faces, on_standard))
"""

# What the shell closes, and which of the descriptors 0 to 2 are open then.
CLOSED = [
    ("", [0, 1, 2]),
    (">&-", [0, 2]),
    (">&- 2>&-", [0]),
    ("<&- >&-", [2]),
    ("<&- 2>&-", [1]),
    ("<&- >&- 2>&-", []),
]


def _result(tmp_path: Path, script: str, closed: str) -> str:
    path, result = tmp_path / "box.step", tmp_path / "result.txt"
    write_step(BRepPrimAPI_MakeBox(0.1, 0.1, 0.1).Shape(), path)
    command = [sys.executable, "-c", _COMMON + script, str(path), str(result)]
    subprocess.run(
        ["sh", "-c", f'exec "$@" {closed}', "sh", *command],
        check=True,
        stdin=subprocess.DEVNULL,
        timeout=120,  # a lost pipe can leave the program waiting without end
    )
    return result.read_text(encoding="utf-8")


@pytest.mark.parametrize(("closed", "still_open"), CLOSED)
def test_a_step_file_is_read(tmp_path: Path, closed: str, still_open: list[int]) -> None:
    # The standard descriptors are left as they were: closed ones stay closed.
    expected = (still_open, still_open, [6, 6])
    assert _result(tmp_path, _READ_TWICE, closed) == str(expected)


@pytest.mark.parametrize(("closed", "still_open"), CLOSED)
def test_a_file_closed_while_the_reader_starts_does_no_harm(
    tmp_path: Path, closed: str, still_open: list[int]
) -> None:
    held = [descriptor for descriptor in range(3) if descriptor not in still_open]
    assert _result(tmp_path, _READ_WHILE_FILES_CLOSE, closed) == str((held, 6, [False]))
