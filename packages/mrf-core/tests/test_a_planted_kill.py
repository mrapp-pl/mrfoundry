"""Temporary: a planted kill of the pytest process for #2819, reverted in the next commit."""

import os
import signal


def test_planted_kill() -> None:
    os.kill(os.getpid(), signal.SIGKILL)
