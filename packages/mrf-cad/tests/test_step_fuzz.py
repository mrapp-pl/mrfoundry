"""Property-based fuzz of :func:`read_step` on damaged STEP files (#700).

:func:`read_step` documents that it raises only :class:`FileNotFoundError` or
:class:`StepError`. This checks that on damaged input: a small valid STEP file (a box written
by :func:`write_step`) is mutated with Hypothesis (byte flips, insertions, deletions and
truncation at any offset) and read back. Every read must return a shape or raise
:class:`StepError` or :class:`ValueError`; any other exception, a crash of the interpreter or
a hang fails the test.

OCCT is C++ and can crash the interpreter on damaged input, so the fuzz reads every file in a
separate worker process (see :class:`_ReadWorker`); a crash then fails one example with the
input named instead of taking pytest down. Starting Python with OCP takes about 2.5 s, so one
worker serves many examples and is started again only after it dies. The fuzz is marked
``slow``. The fast suite runs a few fixed mutations in-process, one of each kind, and the
known crash inputs below in a worker.

The fuzz found inputs on which ``read_step`` segfaulted in OCCT
(:data:`KNOWN_CRASHES`, fixed in #705 by checking the file before OCCT reads it). They
are checked in a worker process like the fuzz, so a regression fails one test instead of
taking pytest down.

Since #830 :func:`read_step` itself runs OCCT in a separate process with a time limit, so a
hang or a crash inside OCCT becomes a :class:`StepReadTimeoutError` or
:class:`StepReadCrashError` (both :class:`StepError`). The worker reports them as outcomes of
their own: the fuzz allows them, the known-crash tests do not (their inputs must still be
rejected by the checks of #705 before OCCT reads them).

Every STEP file is written to a temporary directory; no CAD files are committed.
"""

from __future__ import annotations

import contextlib
import functools
import os
import queue
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import IO

import pytest
from hypothesis import event, given, settings
from hypothesis import strategies as st
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder

from mrfoundry.cad import (
    StepError,
    read_step,
    write_step,
)

BOX_M = (0.1, 0.2, 0.3)

# The exception types read_step may raise on a damaged file (the issue's contract).
ALLOWED_ERRORS = (StepError, ValueError)
# Outcomes of the worker: the read stopped by read_step's time limit and a crash of
# read_step's own reader process are StepErrors too, reported separately.
STOPPED_OUTCOMES = frozenset({"StepReadTimeoutError", "StepReadCrashError"})
CHECKED_OUTCOMES = frozenset({"shape", "StepError", "ValueError"})
ALLOWED_OUTCOMES = CHECKED_OUTCOMES | STOPPED_OUTCOMES

# Number of fuzz examples. Each read of the mutated box takes milliseconds in a warm worker,
# but a crash costs a new worker (about 2.5 s to import OCP), so 300 keeps the slow run
# within a few minutes even if many inputs crash, while still covering all four mutation
# kinds at many offsets.
FUZZ_EXAMPLES = 300

# Time limit passed to read_step (``timeout_s``) for every read in these tests. A read of the
# mutated box takes about 10 ms in a warm reader process; the first read also starts that
# process (about 1.3 s measured in a cloud container). 10 s leaves room for a slow CI
# machine and still lets Hypothesis shrink an input that read_step stops (tens of reads)
# within the 30-minute limit of the geometry workflow.
STEP_TIMEOUT_S = 10.0

# Hypothesis's per-example deadline is off: the first example and every example after a
# crash include starting a new worker (seconds), which is not a property of the input.
# A worker that does not answer within this timeout counts as a hang: read_step did not keep
# its own time limit. It is STEP_TIMEOUT_S plus the start of a worker (about 2.5 s) plus a
# margin for a slow machine.
READ_TIMEOUT_S = 3 * STEP_TIMEOUT_S

# Outcome of a read whose worker died of a segmentation fault: killed by SIGSEGV on POSIX,
# exit status STATUS_ACCESS_VIOLATION (0xC0000005) on Windows.
SEGFAULT = "crash (segmentation fault)"
_SEGFAULT_STATUSES = frozenset({-signal.SIGSEGV, 0xC0000005})

# Bytes of the worker's stderr quoted in a crash outcome, so a failed start (for example an
# import error) explains itself.
_STDERR_TAIL_BYTES = 500

# Protocol marker of the worker: OCCT may write to the same stdout, so result lines carry a
# prefix that OCCT output does not.
_MARK = "@@mrf-step-fuzz@@ "

_WORKER_SCRIPT = f"""
import os
import sys
from mrfoundry.cad import StepError, StepReadCrashError, StepReadTimeoutError, read_step

for line in sys.stdin.buffer:
    path = os.fsdecode(line.rstrip(b"\\n"))
    try:
        read_step(path, timeout_s={STEP_TIMEOUT_S!r})
        outcome = "shape"
    except StepReadTimeoutError:
        outcome = "StepReadTimeoutError"
    except StepReadCrashError:
        outcome = "StepReadCrashError"
    except StepError:
        outcome = "StepError"
    except ValueError:
        outcome = "ValueError"
    except BaseException as error:
        outcome = "other " + type(error).__qualname__ + ": " + repr(str(error))[:200]
    sys.stdout.buffer.write(("\\n{_MARK}" + outcome + "\\n").encode("utf-8", "replace"))
    sys.stdout.buffer.flush()
"""


@functools.cache
def _box_step_bytes() -> bytes:
    """The bytes of a box written by :func:`write_step` with the default (fixed) time stamp."""
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "box.step"
        write_step(BRepPrimAPI_MakeBox(*BOX_M).Shape(), path)
        return path.read_bytes()


# --- Mutations -------------------------------------------------------------------------------


@dataclass(frozen=True)
class Flip:
    offset: int
    mask: int  # 1..255, XORed into the byte

    def apply(self, data: bytes) -> bytes:
        if not data:
            return data
        i = self.offset % len(data)
        return data[:i] + bytes([data[i] ^ self.mask]) + data[i + 1 :]


@dataclass(frozen=True)
class Insert:
    offset: int
    chunk: bytes

    def apply(self, data: bytes) -> bytes:
        i = self.offset % (len(data) + 1)
        return data[:i] + self.chunk + data[i:]


@dataclass(frozen=True)
class Delete:
    offset: int
    length: int

    def apply(self, data: bytes) -> bytes:
        if not data:
            return data
        i = self.offset % len(data)
        return data[:i] + data[i + self.length :]


@dataclass(frozen=True)
class Truncate:
    offset: int

    def apply(self, data: bytes) -> bytes:
        return data[: self.offset % (len(data) + 1)]


Mutation = Flip | Insert | Delete | Truncate


def _mutated(data: bytes, mutations: Sequence[Mutation]) -> bytes:
    for mutation in mutations:
        data = mutation.apply(data)
    return data


# Offsets are taken modulo the current length, so any offset of any mutated file is reachable
# and shrinking moves towards the start of the file.
_offsets = st.integers(min_value=0, max_value=1 << 20)
_mutation: st.SearchStrategy[Mutation] = st.one_of(
    st.builds(Flip, _offsets, st.integers(min_value=1, max_value=255)),
    st.builds(Insert, _offsets, st.binary(min_size=1, max_size=16)),
    st.builds(Delete, _offsets, st.integers(min_value=1, max_value=64)),
    st.builds(Truncate, _offsets),
)
_mutations = st.lists(_mutation, min_size=1, max_size=4)


# --- Worker process --------------------------------------------------------------------------


def _forward_lines(stream: IO[bytes], lines: queue.Queue[bytes | None]) -> None:
    """Put each line of ``stream`` into ``lines``, then ``None`` at the end of the stream."""
    for line in stream:
        lines.put(line)
    lines.put(None)


class _ReadWorker:
    """A Python process that reads STEP files with :func:`read_step`, one path per line.

    Reports the outcome of each read: ``shape``, ``StepError``, ``ValueError`` or ``other``
    with the exception; :data:`SEGFAULT` or ``crash`` with the exit status when the process
    died; ``hang`` when no answer came within :data:`READ_TIMEOUT_S`. A dead or hung worker
    is replaced at the next read. A thread reads the worker's stdout, so the timeout works
    on Windows too, where pipes cannot be polled.
    """

    def __init__(self) -> None:
        self._process: subprocess.Popen[bytes] | None = None
        self._lines: queue.Queue[bytes | None] = queue.Queue()
        self._stderr: IO[bytes] | None = None

    def _start(self) -> subprocess.Popen[bytes]:
        self._stderr = tempfile.TemporaryFile()  # noqa: SIM115 - lives as long as the worker; closed in close()
        process = subprocess.Popen(
            [sys.executable, "-c", _WORKER_SCRIPT],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=self._stderr,
        )
        lines: queue.Queue[bytes | None] = queue.Queue()
        assert process.stdout is not None
        threading.Thread(target=_forward_lines, args=(process.stdout, lines), daemon=True).start()
        self._process, self._lines = process, lines
        return process

    def read(self, path: Path) -> str:
        process = self._process
        if process is None or process.poll() is not None:
            process = self._start()
        assert process.stdin is not None
        try:
            process.stdin.write(os.fsencode(path) + b"\n")
            process.stdin.flush()
        except OSError:  # BrokenPipeError on POSIX, EINVAL on Windows
            return self._died(process)
        deadline = time.monotonic() + READ_TIMEOUT_S
        mark = _MARK.encode()
        while True:
            try:
                line = self._lines.get(timeout=max(deadline - time.monotonic(), 0.0))
            except queue.Empty:
                self.close()
                return "hang"
            if line is None:
                return self._died(process)
            if line.startswith(mark):
                return line[len(mark) :].rstrip(b"\r\n").decode("utf-8", "replace")

    def _died(self, process: subprocess.Popen[bytes]) -> str:
        status = process.wait(timeout=READ_TIMEOUT_S)
        stderr_tail = b""
        if self._stderr is not None:
            self._stderr.seek(0, os.SEEK_END)
            self._stderr.seek(max(self._stderr.tell() - _STDERR_TAIL_BYTES, 0))
            stderr_tail = self._stderr.read()
        self.close()
        if status in _SEGFAULT_STATUSES:
            return SEGFAULT
        stderr_text = stderr_tail.decode("utf-8", "replace").strip()
        return f"crash (exit status {status}, stderr: {stderr_text!r})"

    def close(self) -> None:
        """Stop the worker, if any, and close its pipes and stderr file."""
        process, self._process = self._process, None
        if process is not None:
            process.kill()
            process.wait()
            for stream in (process.stdin, process.stdout):
                if stream is not None:
                    with contextlib.suppress(OSError):
                        stream.close()
        if self._stderr is not None:
            self._stderr.close()
            self._stderr = None


@pytest.fixture(scope="module")
def worker() -> Iterator[_ReadWorker]:
    read_worker = _ReadWorker()
    yield read_worker
    read_worker.close()


# --- Tests -----------------------------------------------------------------------------------


def test_the_intact_box_reads() -> None:
    # Control: the unmutated source file is a valid STEP file.
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "box.step"
        path.write_bytes(_box_step_bytes())
        assert not read_step(path).IsNull()


# One of each mutation kind, fixed, in-process: the fast check of the contract.
FIXED_MUTATIONS: dict[str, Mutation] = {
    "flip-in-data": Flip(offset=2000, mask=0x20),
    "insert-junk": Insert(offset=1500, chunk=b"#1=(;'\x00\xff"),
    "delete-span": Delete(offset=1000, length=40),
    "truncate-in-data": Truncate(offset=5000),  # the file has about 15 kB
}


@pytest.mark.parametrize("mutation", FIXED_MUTATIONS.values(), ids=FIXED_MUTATIONS.keys())
def test_a_fixed_mutation_returns_a_shape_or_an_allowed_error(
    tmp_path: Path, mutation: Mutation
) -> None:
    path = tmp_path / "mutated.step"
    path.write_bytes(mutation.apply(_box_step_bytes()))
    try:
        shape = read_step(path)
    except ALLOWED_ERRORS:
        return
    assert not shape.IsNull()


@pytest.mark.slow
@settings(
    max_examples=FUZZ_EXAMPLES,
    deadline=None,
    database=None,  # no .hypothesis/ directory in the repo; Hypothesis prints a failing input
)
@given(mutations=_mutations)
def test_read_step_on_mutated_bytes_returns_a_shape_or_an_allowed_error(
    tmp_path_factory: pytest.TempPathFactory,
    worker: _ReadWorker,
    mutations: list[Mutation],
) -> None:
    data = _mutated(_box_step_bytes(), mutations)
    path = tmp_path_factory.mktemp("fuzz") / "mutated.step"
    path.write_bytes(data)
    outcome = worker.read(path)
    # The event shows the outcomes in Hypothesis's statistics
    # (pytest --hypothesis-show-statistics).
    event(f"outcome: {outcome}")
    assert outcome in ALLOWED_OUTCOMES, (
        f"read_step on the box mutated by {mutations!r} ({len(data)} bytes): {outcome}"
    )


def _flip_in(entity: bytes, at: int, mask: int) -> Callable[[bytes], bytes]:
    """A mutation that XORs ``mask`` into byte ``at`` of the first ``entity`` in the file.

    The offset is searched, not fixed, so the input stays the same if the writer's line
    endings or header length change.
    """

    def mutate(data: bytes) -> bytes:
        return Flip(offset=data.index(entity) + at, mask=mask).apply(data)

    return mutate


def _delete_in(entity: bytes, at: int, length: int) -> Callable[[bytes], bytes]:
    """A mutation that deletes ``length`` bytes from byte ``at`` of the first ``entity``."""

    def mutate(data: bytes) -> bytes:
        return Delete(offset=data.index(entity) + at, length=length).apply(data)

    return mutate


def _replace_in(old: bytes, new: bytes) -> Callable[[bytes], bytes]:
    """A mutation that replaces the first ``old`` in the file by ``new``."""

    def mutate(data: bytes) -> bytes:
        assert old in data
        return data.replace(old, new, 1)

    return mutate


def _with_mapped_item_cycle(data: bytes) -> bytes:
    """Add a MAPPED_ITEM to the box's shape representation #10 that maps #10 into itself."""
    representation = b"#10 = ADVANCED_BREP_SHAPE_REPRESENTATION('',(#11,#15)"
    data = _replace_in(representation, representation[:-1] + b",#9001)")(data)
    return _replace_in(
        b"ENDSEC;\nEND-ISO",
        b"#9001 = MAPPED_ITEM('',#9002,#11);\n#9002 = REPRESENTATION_MAP(#11,#10);\n"
        b"ENDSEC;\nEND-ISO",
    )(data)


# Inputs the fuzz found that crashed the interpreter in read_step (OCCT segfault in ReadFile
# or TransferRoots, exit status 139 on Linux) until #705. Kept as regression tests.
KNOWN_CRASHES: dict[str, Callable[[bytes], bytes]] = {
    # #23 = CARTESIAN_POINT(&',...: the string swallows the next entity (#24), so three
    # edges keep an unresolved reference; the parser reports it in the global check.
    "quote-flipped-in-vertex-point": _flip_in(b"#23 = CARTESIAN_POINT('", 22, 0x01),
    # #201 =!DIRECTION(...: an undefined entity; the VECTOR that references it as its
    # orientation has an entity-level fail only.
    "space-flipped-in-direction": _flip_in(b"#201 = DIRECTION(", 6, 0x01),
    # #292 = VECTOR('&,...: the parameter count of the VECTOR is wrong, an entity-level fail.
    "quote-flipped-in-vector": _flip_in(b"#292 = VECTOR('", 15, 0x01),
    # #196 = CARTESIAN_POINT('',(200.,300.)): a 2D point under a VERTEX_POINT; no parser
    # error at all, the transfer segfaulted in StepToTopoDS_TranslateVertex::Init.
    "coordinate-deleted-in-vertex-point": _delete_in(b"#196 = CARTESIAN_POINT('',(", 27, 5),
    # #57 = VERTEX('',#58): an edge ends in a VERTEX, not a VERTEX_POINT; ReadFile itself
    # segfaulted in its semantic check (StepShape_VertexPoint::VertexGeometry).
    "vertex-point-cut-to-vertex": _delete_in(b"#57 = VERTEX_POINT(", 12, 6),
    # #20 = ORIENTED_EDGE('',*,*,#20,.F.): the edge is its own edge element; OCCT recursed
    # until the stack overflowed (StepShape_OrientedEdge::EdgeStart).
    "oriented-edge-references-itself": _flip_in(b"#20 = ORIENTED_EDGE('',*,*,#21", 29, 0x01),
    # #264 = SURFACE_CURVE('',#264,...): the curve is its own 3D curve; OCCT recursed until
    # the stack overflowed (StepToGeom::MakeCurve).
    "surface-curve-references-itself": _flip_in(b"#264 = SURFACE_CURVE('',#265", 27, 0x01),
    # Found by the independent review of #705, not by this fuzz: a MAPPED_ITEM in the shape
    # representation #10 that maps #10 into itself, a cycle through no geometric entity.
    "mapped-item-maps-its-own-representation": _with_mapped_item_cycle,
}


def test_the_worker_reads_the_intact_box(tmp_path: Path, worker: _ReadWorker) -> None:
    # Control for the fuzz and the known-crash tests: the worker reads a valid file.
    path = tmp_path / "box.step"
    path.write_bytes(_box_step_bytes())
    assert worker.read(path) == "shape"


@pytest.mark.parametrize("mutate", KNOWN_CRASHES.values(), ids=KNOWN_CRASHES.keys())
def test_a_known_crash_input_returns_a_shape_or_an_allowed_error(
    tmp_path: Path, worker: _ReadWorker, mutate: Callable[[bytes], bytes]
) -> None:
    path = tmp_path / "mutated.step"
    path.write_bytes(mutate(_box_step_bytes()))
    outcome = worker.read(path)
    assert outcome in CHECKED_OUTCOMES, f"read_step on {path}: {outcome}"


@functools.cache
def _cylinder_step_bytes() -> bytes:
    """The bytes of a cylinder written by :func:`write_step`; its faces have pcurves."""
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "cylinder.step"
        write_step(BRepPrimAPI_MakeCylinder(0.02, 0.1).Shape(), path)
        return path.read_bytes()


def test_a_damaged_pcurve_returns_a_shape_or_an_allowed_error(
    tmp_path: Path, worker: _ReadWorker
) -> None:
    # Found by the independent review of #705 with a fuzz of curved shapes: the 2D LINE of
    # the first pcurve (inside its DEFINITIONAL_REPRESENTATION) renamed to an unknown type.
    # The only fail OCCT records is on the DEFINITIONAL_REPRESENTATION, and TransferRoots
    # segfaulted. The box has no such pcurve that crashes, so a cylinder is used.
    data = _cylinder_step_bytes()
    line = re.search(rb"DEFINITIONAL_REPRESENTATION\('',\(#(\d+)\)", data)
    assert line is not None
    entity = b"#" + line.group(1) + b" = LINE("
    assert entity in data
    path = tmp_path / "damaged_pcurve.step"
    path.write_bytes(data.replace(entity, b"#" + line.group(1) + b" = LE(", 1))
    outcome = worker.read(path)
    assert outcome in CHECKED_OUTCOMES, f"read_step on {path}: {outcome}"


# Found by the Nightly fuzz (#830): OCCT's parser hung on this input in some processes (no
# answer within READ_TIMEOUT_S) and read it with a StepError in others; in a cloud container
# it also segfaulted in the parse of _parsed_model. Insert offsets are modulo the length.
_HANG_CHUNK = b"\x00v\xb1\x10\xeaS\x9c\xa1"
KNOWN_HANG: tuple[Mutation, ...] = (
    Insert(offset=5461, chunk=_HANG_CHUNK),
    Insert(offset=5461, chunk=_HANG_CHUNK),
    Flip(offset=2141, mask=1),
    Insert(offset=5461, chunk=_HANG_CHUNK),
)

# Reads of the hang input per test run. Before #830 the hang came in 2 of 3 processes, after
# up to 12 good reads; 20 reads were enough to see it.
KNOWN_HANG_READS = 20

# Time read_step may take beyond its own limit: stopping the reader process and starting the
# next one (about 1.3 s measured in a cloud container).
STOP_MARGIN_S = 5.0


def test_the_known_hang_input_returns_a_shape_or_an_allowed_error_in_time(tmp_path: Path) -> None:
    # In this process, not in the worker: read_step must keep its own time limit.
    data = _mutated(_box_step_bytes(), KNOWN_HANG)
    assert len(data) == 15506  # the input the Nightly reported
    path = tmp_path / "known_hang.step"
    path.write_bytes(data)
    for attempt in range(KNOWN_HANG_READS):
        start = time.monotonic()
        try:
            shape = read_step(path, timeout_s=STEP_TIMEOUT_S)
        except ALLOWED_ERRORS:
            pass
        else:
            assert not shape.IsNull()
        elapsed = time.monotonic() - start
        assert elapsed < STEP_TIMEOUT_S + STOP_MARGIN_S, f"read {attempt} took {elapsed:.1f} s"
