"""Program entry of ``mrf``: Ctrl-C during the startup imports without a Python traceback.

The console script ``mrf`` and the bundle's entry script ``installer/mrf_cli.py`` call
:func:`main` of this module, not :func:`mrfoundry.app.cli.main` directly. Importing
:mod:`mrfoundry.app.cli` loads pydantic, NumPy and the workflow modules, which takes a
noticeable fraction of a second; a ``KeyboardInterrupt`` raised by Ctrl-C in that time comes
before the ``try`` in ``cli.main`` and would end the program with a traceback. Here the import
runs inside a ``try`` that handles it as ``cli.main`` does: one ``error: interrupted`` line on
stderr, and the end by SIGINT on POSIX (exit code 130 elsewhere).

Code inside the imported libraries can catch the ``KeyboardInterrupt`` and raise another
error in its place (pydantic's schema builder raises a ``SchemaError`` without a cause) or
swallow it, and a ``KeyboardInterrupt`` in a callback or finalizer is printed by Python as
"Exception ignored in" with a traceback. So during the import a SIGINT handler also notes that
the signal came, the import counts as interrupted when it fails or succeeds after that, and
such an ignored ``KeyboardInterrupt`` is not printed.

This module imports only the standard library at module level, and few modules, so that the
window in which Ctrl-C still prints a traceback is little longer than Python's own startup.
"""

import contextlib
import os
import signal
import sys
from types import FrameType

EXIT_INTERRUPTED = 130
"""Exit code after Ctrl-C, the same as ``mrfoundry.app.cli_args.EXIT_INTERRUPTED``."""


def main() -> int:
    """Import the CLI and run it as the program ``mrf``; return its exit code."""
    sigint_came = False

    def note_sigint(signum: int, frame: FrameType | None) -> None:
        nonlocal sigint_came
        sigint_came = True
        raise KeyboardInterrupt

    def quiet_about_the_interrupt(unraisable: "sys.UnraisableHookArgs") -> None:
        if unraisable.exc_type is not KeyboardInterrupt:
            previous_hook(unraisable)

    try:
        previous = signal.getsignal(signal.SIGINT)
        # Only replace Python's default handler: a SIGINT that the parent made ignored stays so.
        replace = previous is signal.default_int_handler
        previous_hook = sys.unraisablehook
        if replace:
            signal.signal(signal.SIGINT, note_sigint)
            # A KeyboardInterrupt in a callback or finalizer cannot propagate; Python would
            # print it with a traceback as "Exception ignored in". The note is enough.
            sys.unraisablehook = quiet_about_the_interrupt
        try:
            from mrfoundry.app import cli  # imported here, inside the try, to catch Ctrl-C
        except BaseException:
            if sigint_came:  # the KeyboardInterrupt itself, or an error raised in its place
                return _interrupted()
            raise
        finally:
            if replace:
                signal.signal(signal.SIGINT, previous)
                sys.unraisablehook = previous_hook
        if sigint_came:  # a library caught the KeyboardInterrupt and went on
            return _interrupted()
        return cli.main()
    except KeyboardInterrupt:  # Ctrl-C outside the import, before the ``try`` in cli.main()
        return _interrupted()


def _interrupted() -> int:
    """Report Ctrl-C as ``cli.main`` does and end the process by SIGINT where possible."""
    if sys.stderr is not None:  # closed (``2>&-``): ``print(file=None)`` would write to stdout
        with contextlib.suppress(OSError, ValueError):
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
