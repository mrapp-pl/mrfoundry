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
swallow it (trimesh imports its optional dependencies in ``try: ... except BaseException``),
and a ``KeyboardInterrupt`` in a callback or finalizer is printed by Python as "Exception
ignored in" with a traceback. :func:`run_noting_sigint` handles all three: ``main`` runs the
import of the CLI in it, and ``cli.main`` the command, which imports trimesh and SciPy itself.

This module imports only the standard library at module level, and few modules, so that the
window in which Ctrl-C still prints a traceback is little longer than Python's own startup.
"""

import _thread
import builtins
import contextlib
import os
import signal
import sys
from collections.abc import Callable, Mapping, Sequence
from types import FrameType, ModuleType

EXIT_INTERRUPTED = 130
"""Exit code after Ctrl-C, the same as ``mrfoundry.app.cli_args.EXIT_INTERRUPTED``."""


class SigintNote:
    """What :func:`run_noting_sigint` knows about SIGINT while it runs a function."""

    def __init__(self) -> None:
        self.came = False
        """Whether a SIGINT came, also when a library caught its ``KeyboardInterrupt``."""


def run_noting_sigint[T](function: Callable[[SigintNote], T]) -> T:
    """Return ``function(note)``; a SIGINT that an import loses is raised again after it.

    SIGINT raises ``KeyboardInterrupt`` at once, as with Python's default handler, and is
    noted in ``note``. When code that runs during an import swallows that exception or raises
    another one in its place, the outermost ``import`` statement raises ``KeyboardInterrupt``
    once it ends, so the code after it does not run. A SIGINT lost elsewhere, also in
    ``importlib.import_module()``, is raised by the next ``import`` statement, but not by one
    that runs while an exception is handled: clean-up code must run to its end. A
    ``KeyboardInterrupt`` that Python cannot raise during an import (in a callback or
    finalizer) is not printed.

    Only Python's default handler is replaced: a SIGINT that the parent made ignored stays so,
    and so does a handler of the caller. Outside the main thread no handler can be set, and
    ``function`` just runs. The handler, the import function and the hook for ignored
    exceptions are put back at the end.
    """
    note = SigintNote()
    active = True
    importing = False  # inside an import statement of this thread
    this_thread = _thread.get_ident()  # not ``threading``, to keep the startup imports few
    handled_by_caller = sys.exception()  # not None when called from an ``except`` block
    previous_import = builtins.__import__
    previous_hook = sys.unraisablehook

    def note_sigint(signum: int, frame: FrameType | None) -> None:
        note.came = True
        if active:  # else the function has ended, and the previous handler is being put back
            raise KeyboardInterrupt

    # The parameters are those of ``builtins.__import__``, which callers may pass by name.
    def import_and_check(
        name: str,
        globals: Mapping[str, object] | None = None,
        locals: Mapping[str, object] | None = None,
        fromlist: Sequence[str] | None = (),
        level: int = 0,
    ) -> ModuleType:
        nonlocal importing
        # ``active``: a library may have kept this function to call it from its own.
        if not active or importing or _thread.get_ident() != this_thread:
            return previous_import(name, globals, locals, fromlist, level)
        if note.came and sys.exception() is not handled_by_caller:
            # Clean-up (``finally``, ``except``, ``__exit__``) after the interrupt.
            return previous_import(name, globals, locals, fromlist, level)
        importing = True
        try:
            module = previous_import(name, globals, locals, fromlist, level)
        except KeyboardInterrupt:
            raise
        except BaseException as exc:
            if note.came:  # raised in place of the KeyboardInterrupt, or because it was lost
                raise KeyboardInterrupt from exc
            raise
        finally:
            importing = False
        if note.came:  # a library caught the KeyboardInterrupt and went on
            raise KeyboardInterrupt
        return module

    def quiet_about_the_interrupt(unraisable: "sys.UnraisableHookArgs") -> None:
        if not (active and importing and unraisable.exc_type is KeyboardInterrupt):
            previous_hook(unraisable)

    if signal.getsignal(signal.SIGINT) is not signal.default_int_handler:
        return function(note)
    try:
        # A ValueError means that this is not the main thread: nothing to replace.
        with contextlib.suppress(ValueError):
            signal.signal(signal.SIGINT, note_sigint)
        if signal.getsignal(signal.SIGINT) is not note_sigint:
            return function(note)
        builtins.__import__ = import_and_check
        sys.unraisablehook = quiet_about_the_interrupt
        return function(note)
    finally:
        active = False  # first: from here on a SIGINT cannot break off the clean-up
        if signal.getsignal(signal.SIGINT) is note_sigint:
            signal.signal(signal.SIGINT, signal.default_int_handler)
        if builtins.__import__ is import_and_check:  # not when a library has wrapped it
            builtins.__import__ = previous_import
        if sys.unraisablehook is quiet_about_the_interrupt:
            sys.unraisablehook = previous_hook


def _import_cli(note: SigintNote) -> tuple[ModuleType, SigintNote]:
    """Import the CLI, inside the ``try`` of :func:`main` to catch Ctrl-C."""
    from mrfoundry.app import cli

    return cli, note


def main() -> int:
    """Import the CLI and run it as the program ``mrf``; return its exit code."""
    try:
        cli, sigint = run_noting_sigint(_import_cli)
        if sigint.came:  # just after the import: the command has not started
            return _interrupted()
        code: int = cli.main()
        return code
    except KeyboardInterrupt:  # during the import, or before the ``try`` in cli.main()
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
