"""Program entry of ``mrf``: Ctrl-C during the startup imports without a Python traceback.

The console script ``mrf`` and the bundle's entry script ``installer/mrf_cli.py`` call
:func:`main` of this module, not :func:`mrfoundry.app.cli.main` directly. Importing
:mod:`mrfoundry.app.cli` loads pydantic, NumPy and the workflow modules, which takes a
noticeable fraction of a second; a ``KeyboardInterrupt`` raised by Ctrl-C in that time comes
before the ``try`` in ``cli.main`` and would end the program with a traceback. Here the import
runs inside a ``try`` that handles it as ``cli.main`` does: one ``error: interrupted`` line on
stderr, and the end by SIGINT on POSIX (exit code 130 elsewhere).

This module imports only the standard library at module level, so that the window in which
Ctrl-C still prints a traceback is as short as Python's own startup.
"""

import contextlib
import os
import signal
import sys
from typing import Final

EXIT_INTERRUPTED: Final = 130
"""Exit code after Ctrl-C, the same as ``mrfoundry.app.cli.EXIT_INTERRUPTED``."""


def main() -> int:
    """Import the CLI and run it as the program ``mrf``; return its exit code."""
    try:
        from mrfoundry.app import cli  # imported here, inside the try, to catch Ctrl-C

        return cli.main()
    except KeyboardInterrupt:  # Ctrl-C before the ``try`` in cli.main(), mostly in the import
        print("error: interrupted", file=sys.stderr)
        _exit_by_sigint()
        return EXIT_INTERRUPTED


def _exit_by_sigint() -> None:
    """End the process by SIGINT on POSIX, so that its parent sees a Ctrl-C, not an exit code.

    The same as ``mrfoundry.app.cli._exit_by_sigint``, which cannot be imported here because
    the import of that module is what was interrupted. A shell stops a loop or script on
    Ctrl-C only when the command it waited for died of SIGINT. On Windows this returns, and
    :func:`main` returns ``EXIT_INTERRUPTED``.
    """
    if os.name != "posix":
        return
    for stream in (sys.stdout, sys.stderr):
        if stream is None:
            continue
        with contextlib.suppress(OSError, ValueError):  # a closed or broken stream: nothing lost
            stream.flush()  # the default action of SIGINT does not flush Python's buffers
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    os.kill(os.getpid(), signal.SIGINT)
