"""The child of ``solver_process`` frees the arrays of its result while it sends them (#2891)."""

import multiprocessing
import threading
import weakref
from typing import Any

import numpy as np
import pytest

from mrfoundry.app import solver_process
from mrfoundry.app.solver_process import ProgressReport


def test_an_array_of_a_result_is_freed_as_soon_as_it_is_sent() -> None:
    arrays = [np.full(1000, number, dtype=np.float64) for number in range(3)]
    alive = [weakref.ref(array) for array in arrays]
    parts = solver_process._result_parts(arrays)
    del arrays
    alive_at_part: list[int] = []

    class Messages:
        """Notes how many arrays are left when each part is sent."""

        def send(self, message: Any) -> None:
            assert message == ("result", [part.nbytes for part in parts])

        def send_bytes(self, data: memoryview) -> None:
            alive_at_part.append(sum(ref() is not None for ref in alive))

    messages: Any = Messages()
    solver_process._send_result(messages, parts)

    # The first part holds no array; then one array after the other is sent.
    assert alive_at_part == [3, 3, 2, 1]
    assert [ref() for ref in alive] == [None, None, None]


def test_the_child_keeps_no_result_while_it_sends_it(monkeypatch: pytest.MonkeyPatch) -> None:
    alive: list[weakref.ref[Any]] = []

    def job(report: ProgressReport) -> Any:
        array = np.zeros(1000)
        alive.append(weakref.ref(array))
        return {"array": array}

    left: list[bool] = []

    def send(messages: Any, parts: Any) -> None:
        parts.clear()
        left.append(alive[0]() is not None)

    monkeypatch.setattr(solver_process, "_send_result", send)
    here, there = multiprocessing.Pipe(duplex=False)
    child_end: Any = there  # ``Any``: on Windows it is a ``PipeConnection``, which mypy refuses
    # In a thread: the job runner ignores SIGINT only in a main thread.
    runner = threading.Thread(
        target=solver_process._run_job, args=(child_end, job, (), False, child_end)
    )
    runner.start()
    runner.join()
    here.close()

    assert left == [False]
