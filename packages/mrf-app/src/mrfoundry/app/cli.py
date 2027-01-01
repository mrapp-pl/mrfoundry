"""Command-line interface ``mrf``.

Commands::

    mrf --version
    mrf import <model.stl|model.step> [--unit mm|cm|m|in] -o <project.mrcast>
    mrf analyze <project.mrcast> [--spacing-mm X] [--thinnest-wall-mm T] [--no-field]
    mrf run <project.mrcast> [--spacing-mm X] [--thinnest-wall-mm T] [--no-field]
    mrf mesh <project.mrcast> [--spacing-mm X] [--thinnest-wall-mm T]
             [--surface-out <surface.stl|surface.vtk>] [--force]
    mrf info <project.mrcast>
    mrf set-mold <project.mrcast> [--top AXIS] [--parting-height MM | --no-parting-plane]
    mrf set-alloy <project.mrcast> --alloy ID (--profile DIR | --materials DIR)
                  [--public-materials DIR]
    mrf hot-spots <project.mrcast> [--analysis N] [--min-prominence-mm X]
                  [--convergence] [--riser-zone N ...]
    mrf size-riser --zone-modulus-mm M --margin X --margin-basis modulus|time
                   --height-to-diameter R --cooling-faces none|top|bottom|both [...]
    mrf gating <project.mrcast> --inputs <inputs.toml> [--json <result.json>]
               [--html <result.html>] [--pdf <result.pdf>] [--force]
    mrf solidify <project.mrcast> --inputs <inputs.toml> [--profile DIR]
                 (-o <results.h5> | --no-file | --estimate-only) [--yes] [...]
    mrf fill <project.mrcast> --flow-cm3-per-s Q --ingate-mm X Y Z [...] [-o <field.vti>]
    mrf report <project.mrcast> -o <report.html|report.pdf> [--format html|pdf]
               [--gating FILE] [--force]
    mrf export-step <project.mrcast> -o <out.step> [--schema AP214|AP242] [--solid NAME] [--force]
    mrf propose-risers <project.mrcast> [--analysis N] [--riser-zone N ...] --margin X
                   --margin-basis modulus|time --height-to-diameter R
                   --cooling-faces none|top|bottom|both --feed-efficiency E --shrinkage B [...]
    mrf risers <project.mrcast> <risers.json> [-o <out.step>] [--risers-only] [--solid NAME]
               [--schema AP214|AP242] [--force]
    mrf profile show|check <profile-dir> [...]
    mrf hardware [--json]

The CLI lives in ``mrf-app``, the top layer. Like the desktop app, it reads models through
``mrfoundry.workflow.import_casting_model`` with the reader registry built by
:mod:`mrfoundry.app.model_readers` (STL, and STEP from ``mrf-cad``; ADR 0008). This module
does not import Qt, so it runs without a display.

``mrf analyze`` runs :func:`mrfoundry.workflow.run_distance_analysis`, which stores the
analysis provenance (and, unless ``--no-field``, the distance field) in the project; the
desktop app calls the same function when a project is open. The thinnest wall it prints is
the one value decided by the grid generator (``--thinnest-wall-mm`` as given, or the
estimate refined until it settles, with its stated uncertainty when it has at least four
voxels across it, or "not determined" when the grid does not resolve the whole solid or
separate bodies nearly touch); the desktop app shows the same value from the same stored
record, formatted by :mod:`mrfoundry.app.wall_text`. Warnings do not change the exit code.

``mrf import`` of a STEP file also stores the solid in the ``cad/`` folder of the project
(:func:`mrfoundry.app.step_export.store_casting_solid`); an STL import has no solid.

``mrf export-step`` writes a STEP solid stored in the ``cad/`` folder of the project to a
STEP file; :mod:`mrfoundry.app.cli_step` implements it and documents its options.

``mrf risers`` builds cylindrical risers from a JSON file of ``RiserSpec`` records and writes them
as STEP; :mod:`mrfoundry.app.cli_risers` implements it and documents its options.

``mrf run`` is the entry point of the project's whole pipeline (PLAN layer L4). The only
pipeline step that exists today is the distance-field analysis, so it calls the same
:func:`~mrfoundry.workflow.run_distance_analysis` as ``mrf analyze``, with the same options,
and differs only in its output: it names the steps that ran and prints a short summary. It
adds no step and no number of its own; steps that come later are added to the pipeline.
:mod:`mrfoundry.app.cli_analysis` implements ``mrf analyze`` and ``mrf run`` and prints a stored
analysis record, also for ``mrf info``.

``mrf set-mold`` and ``mrf set-alloy`` set the mold top and parting plane, or the alloy, of a
project; :mod:`mrfoundry.app.cli_project_edit` implements them and documents their options.

``mrf size-riser`` sizes a cylindrical riser for an entered zone modulus with the rules of
:mod:`mrfoundry.rules.riser`; :mod:`mrfoundry.app.cli_size_riser` implements it and documents
its options. ``mrf propose-risers`` proposes such risers for the feeding zones of a project;
:mod:`mrfoundry.app.cli_propose_risers` implements it.

``mrf gating`` calculates the gating system of a project with the inputs of a TOML file (ADR 0016);
:mod:`mrfoundry.app.cli_gating` implements it and documents its options.

``mrf solidify`` simulates how the casting of a project freezes, with the inputs of a TOML file and
the materials of a foundry profile (ADR 0014); :mod:`mrfoundry.app.cli_solidify` implements it and
documents its options.

``mrf fill`` shows the order in which the casting fills, an approximate preview (ADR 0023);
:mod:`mrfoundry.app.cli_fill` implements it and documents its options.

``mrf profile show`` and ``mrf profile check`` show or check a foundry profile directory
(ADR 0017); :mod:`mrfoundry.app.cli_profile` implements them and documents their options.

``mrf hardware`` prints the processor, memory and OpenCL devices this computer reports
(:func:`mrfoundry.app.hardware.detect_hardware`), as text or with ``--json`` as JSON;
:mod:`mrfoundry.app.cli_hardware` implements it.

``mrf --version`` prints ``mrf <version>``, the version of the installed ``mrf-app``
(:func:`mrfoundry.app.version.app_version`, also shown in the About box of the desktop app),
and exits with code 0 without a command.

Exit codes: 0 success (warnings allowed), 1 error, 2 invalid command line. When the reader of
stdout has gone (``mrf info x.mrcast | head -1``), ``mrf`` exits quietly with code 0, or with
the command's own code when only the final flush failed. A stdout that cannot be written for
another reason (a full disk) is an error, for ``--help`` and ``--version`` too.

An error is one line on stderr. The traceback of an unexpected error is logged, and shown on
stderr only with the global ``--verbose`` flag (``mrf --verbose analyze ...``).

The model size is printed in millimeters, its surface area in cm2 and its volume in cm3, with the
digits of the Casting model panel of the desktop app; the project stores them in SI units. The area
is withheld, with the reason, when the panel withholds it (:mod:`mrfoundry.app.mesh_numbers`).
Voxel spacing, wall thickness and distances of an analysis are printed in millimeters, the
unit a foundry engineer reads them in; the project stores them in meters. The
solidification modulus of the whole casting (ADR 0005) is printed in millimeters with its
volume in cm3 and cooling area in cm2 (:mod:`mrfoundry.app.modulus_text`, shared with the
desktop app) and how the volume was taken: exactly, with the interval of the modulus where
cooling surface is missing, estimated in part, or counted in whole voxels, with the reason and
with the deviation from the model volume in percent, which the modulus then carries (rule 11 warns
beyond the modulus tolerance). A note says when no riser may be sized from it, because it counts
walls that the voxel grid does not resolve. The shape-factor values ``r/k`` follow as a comparison
only.
"""

from __future__ import annotations

import argparse
import contextlib
import errno
import hashlib
import io
import logging
import os
import signal
import sys
from collections.abc import Callable, Iterable, Sequence
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Final, TextIO, cast

from mrfoundry.app.cli_analysis import _print_analysis, add_analysis_parsers
from mrfoundry.app.cli_args import (
    EXIT_ERROR,
    EXIT_INTERRUPTED,
    EXIT_OK,
    EXIT_USAGE,
    finite_length,
    positive_length,
    project_name,
    require_output_folder,
)
from mrfoundry.app.cli_encoding import use_utf8_when_redirected
from mrfoundry.app.cli_entry import SigintNote, run_noting_sigint
from mrfoundry.app.cli_fill import add_fill_parser
from mrfoundry.app.cli_gating import (
    add_gating_parser,
    gating_for_report,
    require_other_than_inputs,
)
from mrfoundry.app.cli_hardware import add_hardware_parser
from mrfoundry.app.cli_hot_spots import add_hot_spots_parser
from mrfoundry.app.cli_mesh import add_mesh_parser
from mrfoundry.app.cli_profile import register as add_profile_parser
from mrfoundry.app.cli_project_edit import (
    _mold_top_text,
    _parting_plane_text,
    add_project_edit_parsers,
)
from mrfoundry.app.cli_propose_risers import add_propose_risers_parser
from mrfoundry.app.cli_risers import add_risers_parser
from mrfoundry.app.cli_size_riser import add_size_riser_parser
from mrfoundry.app.cli_solidify import add_solidify_parser
from mrfoundry.app.cli_step import add_step_parser
from mrfoundry.app.logging_setup import configure_cli_logging
from mrfoundry.app.model_unit import unit_was_assumed
from mrfoundry.app.path_checks import path_exists, path_is_dir, path_is_file
from mrfoundry.app.project_file_name import project_output_path
from mrfoundry.app.separate_bodies_text import separate_bodies_line
from mrfoundry.app.version import app_version
from mrfoundry.core.units import (
    LENGTH_UNITS,
    LENGTH_ZERO_BELOW_M,
    display_zero,
    format_significant,
    m2_to_cm2,
    m3_to_cm3,
)
from mrfoundry.project import ProjectFileError, load_project

if TYPE_CHECKING:
    # The model readers, the report and the workflow are imported in the commands that use
    # them: they load trimesh and SciPy, which ``mrf --help`` and the commands without a
    # model (``mrf profile``, ``mrf hardware``) do not need.
    from mrfoundry.app.mesh_numbers import MeshNumbers
    from mrfoundry.geometry import ImportWarning
    from mrfoundry.geometry.model_readers import ReaderRegistry
    from mrfoundry.project import AnalysisRecord, LoadedProject
    from mrfoundry.workflow import ImportResult

__all__ = [
    "DEFAULT_MESH_UNIT",
    "EXIT_ERROR",
    "EXIT_INTERRUPTED",
    "EXIT_OK",
    "EXIT_USAGE",
    "build_registry",
    "finite_length",
    "main",
    "positive_length",
    "project_name",
]
"""Public names; the exit codes and the value parsers are re-exported from ``cli_args``."""

DEFAULT_MESH_UNIT: Final = "mm"
"""Length unit assumed for files without units (STL) when ``--unit`` is not given."""

_REPORT_FORMATS: Final = ("html", "pdf")
"""The choices of ``mrf report --format``: ``report_export.REPORT_FORMATS``, which a test checks.

Not imported from there: ``report_export`` loads the analysis modules, which ``mrf --help``
does not need.
"""

_INFO_INDENT: Final = "  "
_NOTE_STARTS: Final = (f"{_INFO_INDENT}analysis note: ", f"{_INFO_INDENT}modulus note: ")
_NEW_ANALYSIS_ADVICE: Final = "; run the analysis again (mrf analyze)\n"
"""The end of the notes of ``_print_analysis`` about an older version."""

_log = logging.getLogger(__name__)

type CommandHandler = Callable[[argparse.Namespace, TextIO, TextIO], int]
"""A command function: takes the parsed arguments, stdout and stderr; returns the exit code."""


def build_registry() -> ReaderRegistry:
    """Return the reader registry of the CLI: STL, and STEP from mrf-cad."""
    from mrfoundry.app.model_readers import build_reader_registry

    return build_reader_registry()


def main(argv: Sequence[str] | None = None) -> int:
    """Run the CLI and return its exit code."""
    # Started with stderr closed (``2>&-``): ``print(file=None)`` would write to stdout. Without
    # a stdout either (no console at all) nothing can reach stdout, and the commands run as before.
    if sys.stderr is None and sys.stdout is not None:
        sys.stderr = _ClosedStderr()
        try:
            return _main(argv)
        finally:
            sys.stderr = None
    return _main(argv)


def _main(argv: Sequence[str] | None) -> int:
    """Run the CLI with the standard streams :func:`main` has set up."""
    use_utf8_when_redirected()
    if sys.stdout is None:  # started without a console (pythonw)
        return _parse_and_run(argv, None)
    out = _StdoutGuard(sys.stdout)
    with contextlib.redirect_stdout(cast(TextIO, _GuardedSysStdout(sys.stdout, out))):
        try:
            return _parse_and_run(argv, out)
        finally:
            _flush_or_discard(out)  # what is left in the buffer must not fail at shutdown


def _parse_and_run(argv: Sequence[str] | None, out: _StdoutGuard | None) -> int:
    """Parse the command line and run its command, with stdout guarded by ``out``."""
    parser = _parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:  # --help, --version or a usage error, already printed
        if out is None or exc.code:
            raise
        try:
            out.flush()  # argparse ignores a failed write; the guard has noted it
        except BrokenPipeError:  # only stdout is flushed here: its reader has gone
            pass
        except (OSError, ValueError) as failure:
            _print_error(f"error: {failure}")
            return EXIT_ERROR
        raise
    configure_cli_logging(verbose=args.verbose)
    # The command imports trimesh, which catches the KeyboardInterrupt of a Ctrl-C while it
    # loads its optional dependencies: noted, so that the command ends there all the same.
    return run_noting_sigint(
        lambda sigint: _run_command(args, out, sigint, started_as_program=argv is None)
    )


def _run_command(
    args: argparse.Namespace,
    out: _StdoutGuard | None,
    sigint: SigintNote,
    *,
    started_as_program: bool,
) -> int:
    """Run the chosen command, report its error or Ctrl-C, and return the exit code.

    A command that returned its code has finished its work: its code stands, also when a
    library swallowed a SIGINT while it ran.
    """
    code = EXIT_OK
    try:
        code = _dispatch(args, cast(TextIO, out))
        if out is not None and out.write_failed and code != EXIT_OK:
            return code  # the command caught the failed write and has reported it itself
        if out is not None:  # None when started without a console (pythonw)
            out.flush()  # a closed stdout fails here, not at interpreter shutdown
    except BrokenPipeError as exc:
        if out is None or exc is not out.failure:  # another pipe (stderr) broke: a real error
            return EXIT_ERROR
        # Caught before OSError: the reader of stdout has gone, so there is no one to tell.
        # The command's own exit code stands when only the final flush failed.
        return code
    # ModelImportError is a ValueError: caught here without importing the model readers.
    except (OSError, ValueError, MemoryError, ProjectFileError) as exc:
        if sigint.came or _caused_by_interrupt(exc):
            return _interrupted(started_as_program=started_as_program)
        _print_error(f"error: {exc}")
        return EXIT_ERROR
    except KeyboardInterrupt:  # Ctrl-C: not an Exception, so it is caught on its own
        return _interrupted(started_as_program=started_as_program)
    except Exception as exc:
        if sigint.came or _caused_by_interrupt(exc):  # e.g. OCP's ImportError raised from a Ctrl-C
            return _interrupted(started_as_program=started_as_program)
        _log.exception("unexpected error in 'mrf %s'", args.command)
        _print_error(f"error: unexpected {type(exc).__name__}: {exc}")
        return EXIT_ERROR
    return code


def _flush_or_discard(out: _StdoutGuard) -> None:
    """Flush stdout at the end of ``mrf``; if that fails, discard what is still buffered.

    Otherwise Python's last flush at shutdown fails again: it prints "Exception ignored ..."
    and the process exits with code 120. The exit code already tells what went wrong.
    """
    try:
        out.flush()
    except OSError:
        _discard_stdout()
    except ValueError:  # stdout is closed: nothing is buffered
        return


def _print_error(message: str) -> None:
    """Print ``message`` on stderr; a closed or broken stderr loses it, never sends it to stdout."""
    if sys.stderr is None:  # ``print(file=None)`` would write to stdout
        return
    with contextlib.suppress(OSError, ValueError):  # the exit code still says it failed
        print(message, file=sys.stderr)


def _caused_by_interrupt(exc: BaseException) -> bool:
    """Return whether a ``KeyboardInterrupt`` is in the cause or context chain of ``exc``.

    Some extension modules turn a Ctrl-C during their initialization into another exception:
    OCP raises ``ImportError: initialization failed`` from the ``KeyboardInterrupt``. Such an
    error is an interrupt, not an unexpected error.
    """
    pending: list[BaseException] = [exc]
    seen: set[int] = set()
    while pending:
        current = pending.pop()
        if id(current) in seen:  # a chain can loop back on itself
            continue
        seen.add(id(current))
        if isinstance(current, KeyboardInterrupt):
            return True
        pending.extend(
            link for link in (current.__cause__, current.__context__) if link is not None
        )
    return False


def _interrupted(*, started_as_program: bool) -> int:
    """Report a Ctrl-C and return ``EXIT_INTERRUPTED``; as the program, end by SIGINT on POSIX."""
    _print_error("error: interrupted")
    if started_as_program:  # not called from Python with arguments
        _exit_by_sigint()
    return EXIT_INTERRUPTED


def _exit_by_sigint() -> None:
    """End the process by SIGINT on POSIX, so that its parent sees a Ctrl-C, not an exit code.

    A shell stops a loop or script on Ctrl-C only when the command it waited for died of SIGINT;
    a command that exits normally, even with code 130, is taken as having handled the signal,
    and the loop goes on. The shell itself still reports the exit status as 130. Python does
    the same for an uncaught ``KeyboardInterrupt``. On Windows this returns, and ``main``
    returns ``EXIT_INTERRUPTED``.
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


class _ClosedStderr(io.TextIOBase):
    """Stand in for ``sys.stderr`` when ``mrf`` was started with stderr closed (``2>&-``).

    Python then sets ``sys.stderr`` to ``None``, and ``print(..., file=None)`` writes to
    stdout, which would mix warnings and errors into the result. Every write here raises
    ``BrokenPipeError`` instead, as a stderr whose reader has gone does: the command stops at
    its first warning, hint or note, and ``main`` returns ``EXIT_ERROR`` without an
    ``error:`` line, which has nowhere to go.
    """

    def writable(self) -> bool:
        return True

    def write(self, s: str) -> int:
        if not s:
            return 0
        raise BrokenPipeError(errno.EPIPE, "stderr is closed")


class _StdoutGuard(io.TextIOBase):
    """Pass writes through to stdout and remember the error of one that failed.

    A ``BrokenPipeError`` can also come from stderr; only one raised by stdout means that the
    output has no reader and ``mrf`` may exit quietly. On Windows a write to a pipe whose
    reader has gone raises ``OSError`` with ``EINVAL`` instead; the guard raises it as a
    ``BrokenPipeError``, so the commands and ``main`` see one kind of error on every platform.
    """

    def __init__(self, stream: TextIO) -> None:
        super().__init__()
        self._stream = stream
        self.failure: OSError | None = None
        """The first error of stdout; every later failure and ``flush`` raise this one again."""
        self.write_failed = False
        """Whether a ``write`` has raised ``failure`` to its caller."""

    def writable(self) -> bool:
        return True

    def write(self, s: str) -> int:
        try:
            return self._stream.write(s)
        except OSError as exc:
            self.failure = self.failure or self._closed_reader_error(exc)
            self.write_failed = True
            raise self.failure from None

    def flush(self) -> None:
        try:
            self._stream.flush()
        except OSError as exc:
            self.failure = self.failure or self._closed_reader_error(exc)
        if self.failure is not None:  # also from before: output has been lost
            raise self.failure from None

    @staticmethod
    def _closed_reader_error(exc: OSError) -> OSError:
        """Return the error to raise for ``exc``: one kind for a reader that has gone."""
        if sys.platform == "win32" and exc.errno == errno.EINVAL:
            return BrokenPipeError(errno.EPIPE, os.strerror(errno.EPIPE))
        return exc

    def close(self) -> None:
        """Leave the real stdout open; Python closes it at shutdown."""


class _GuardedSysStdout:
    """Stand in for ``sys.stdout`` while ``mrf`` runs, for library code that uses it directly.

    ``argparse`` prints the help and the version there, and ``multiprocessing`` flushes it
    before it starts a process, such as the one that reads a STEP file. A flush that fails is
    noted in the guard but not raised: in the library it would look like an error of the model
    being read. The command goes on, and the flush at its end reports the failure. Everything
    but ``write`` and ``flush`` is that of the real stdout.
    """

    def __init__(self, stream: TextIO, guard: _StdoutGuard) -> None:
        self._stream = stream
        self._guard = guard

    def write(self, s: str) -> int:
        return self._guard.write(s)

    def flush(self) -> None:
        with contextlib.suppress(OSError):
            self._guard.flush()

    def __getattr__(self, name: str) -> object:
        return getattr(self._stream, name)


def _discard_stdout() -> None:
    """Point stdout at the null device after a write to it failed.

    Python flushes ``sys.stdout`` again at shutdown; output still in its buffer would raise
    the error once more and print "Exception ignored ..." on stderr. Redirecting the
    file descriptor to :data:`os.devnull` makes that last flush succeed, as the Python
    documentation recommends for SIGPIPE. A stdout without a file descriptor (a test double)
    is left alone. The descriptor stays on the null device: a Python caller of :func:`main`
    whose stdout failed gets no more output there either.
    """
    try:
        fd = sys.stdout.fileno()
    except (AttributeError, OSError, ValueError):
        return
    devnull = os.open(os.devnull, os.O_WRONLY)
    try:
        os.dup2(devnull, fd)
    finally:
        os.close(devnull)


def _dispatch(args: argparse.Namespace, out: TextIO) -> int:
    """Run the chosen command, writing its output to ``out``, and return its exit code.

    Every subparser of :func:`_parser` names its command function with
    ``set_defaults(handler=...)``; a subparser without one is a programming error, which
    ``test_cli_dispatch`` catches.
    """
    handler = cast(CommandHandler, args.handler)
    return handler(args, out, sys.stderr)


def _report_command(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    """Run ``mrf report`` as a :data:`CommandHandler`."""
    return _report(args, out, err)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="mrf", description="mrFOUNDRY Cast Design")
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="show the traceback of an unexpected error on stderr (give it before the command)",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {app_version()}")
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    importer = commands.add_parser(
        "import",
        help="import a casting model (STL or STEP) into a new .mrcast project",
        description=(
            "Import a casting model into a new .mrcast project. STEP files declare their "
            f"length unit; STL files do not, so --unit is assumed '{DEFAULT_MESH_UNIT}' "
            "when not given. --unit also applies to a STEP file that declares no unit."
        ),
    )
    importer.add_argument("model", help="the STL or STEP file")
    importer.add_argument(
        "--unit",
        choices=LENGTH_UNITS,
        help=(
            "length unit of an STL file, or of a STEP file that declares none "
            f"(default: {DEFAULT_MESH_UNIT})"
        ),
    )
    importer.add_argument(
        "-o",
        "--output",
        required=True,
        help="the .mrcast project file to create (.mrcast is added when missing)",
    )
    importer.add_argument(
        "--name", type=project_name, help="project name (default: the model file name)"
    )
    importer.add_argument(
        "--force", action="store_true", help="overwrite the project file if it exists"
    )
    importer.set_defaults(handler=_import)

    add_analysis_parsers(commands)
    add_mesh_parser(commands)

    info = commands.add_parser("info", help="show the content of a .mrcast project")
    info.add_argument("project", help="the .mrcast project file")
    info.set_defaults(handler=_info)

    add_project_edit_parsers(commands)

    add_hot_spots_parser(commands)
    add_size_riser_parser(commands)
    add_gating_parser(commands)
    add_solidify_parser(commands)
    add_fill_parser(commands)

    report = commands.add_parser(
        "report",
        help="write a report of a .mrcast project (HTML; PDF is a draft)",
        description=(
            "Write a report of the project and its stored analyses, as an HTML file (the "
            "default) or a draft PDF. The report only shows values stored in the project; "
            "nothing is recomputed. With --gating it also shows a gating calculation, made now "
            "and not stored in the project. The format follows the suffix of the output file "
            "(.pdf writes a draft PDF, anything else HTML) unless --format is given."
        ),
    )
    report.add_argument("project", help="the .mrcast project file")
    report.add_argument("-o", "--output", required=True, help="the report file to create")
    report.add_argument(
        "--format",
        choices=_REPORT_FORMATS,
        help="html (the default) or pdf (draft); by default taken from the suffix of the output",
    )
    report.add_argument(
        "--gating",
        metavar="FILE",
        help=(
            "also show the gating calculation with its yield, calculated as mrf gating does with "
            "the inputs of this TOML file"
        ),
    )
    report.add_argument(
        "--force", action="store_true", help="overwrite the report file if it exists"
    )
    report.set_defaults(handler=_report_command)

    add_step_parser(commands)
    add_propose_risers_parser(commands)
    add_risers_parser(commands)
    add_profile_parser(commands)
    add_hardware_parser(commands)
    return parser


def _import(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    from mrfoundry.app.model_readers import model_format_for
    from mrfoundry.workflow import (
        create_project_from_import,
        import_casting_model,
        require_casting_model_file,
    )

    model, given = Path(args.model), Path(args.output)
    # A folder gets its own error, as import_casting_model gives it one (worded "folder" like
    # the other CLI errors); the project commands keep "not found" for a folder, see
    # _require_project_file.
    if path_is_dir(model):
        raise IsADirectoryError(f"casting model path is a folder, not a file: {model}")
    require_casting_model_file(model)  # not found, or not a regular file (a named pipe, ...)
    # The given name is checked before ``.mrcast`` is added (as the desktop app's Save as
    # adds it), so that naming the model file as the output stays an error.
    require_output_folder(given)
    output = project_output_path(given)
    for path in (given, output):
        if path.resolve() == model.resolve() or (
            path_exists(path) and os.path.samefile(path, model)
        ):
            raise ValueError(f"the project file must differ from the casting model file: {path}")
    require_output_folder(output)
    if path_exists(output) and not args.force:
        raise FileExistsError(f"project file already exists: {output} (use --force)")
    registry = build_registry()
    unit: str | None = args.unit
    unit_assumed = unit is None and not registry.reader_for(model).declares_units
    if unit_assumed:
        unit = DEFAULT_MESH_UNIT
        print(
            f"note: {model.name} carries no length unit; assuming '{unit}' (use --unit)",
            file=err,
        )
    result = import_casting_model(model, unit, registry=registry, unit_assumed=unit_assumed)
    _print_warnings(result.warnings, err)
    project = create_project_from_import(result, output, name=args.name, overwrite=args.force)
    print(f"created {output}", file=out)
    print(f"project: {project.name}", file=out)
    _print_model(result, out)
    if model_format_for(model).name == "step":  # an STL import has no solid (and needs no OCP)
        _store_solid(output, out, err)
    return EXIT_OK


def _store_solid(project: Path, out: TextIO, err: TextIO) -> None:
    """Store the solid of a STEP import in ``cad/``; a failure is a warning, not an error."""
    # Imported here: step_export loads OCP (about a second), see cli_step._export_step.
    from mrfoundry.app.step_export import StepError, store_casting_solid

    try:
        solid = store_casting_solid(project)
    except (StepError, ValueError, ProjectFileError, OSError) as exc:
        print(
            f"warning: the project was created, but its solid could not be stored in 'cad/': {exc}",
            file=err,
        )
        return
    if solid is not None:
        print(f"solid: {solid}", file=out)


def _require_project_file(project: str | Path) -> Path:
    """Return ``project`` as a path, or raise the CLI's error for a missing or non-file path.

    The text is the one ``report``, ``hot-spots`` and ``export-step`` use too (and the check
    that ``analyze`` and ``run`` repeat in :mod:`mrfoundry.app.cli_analysis`, and ``set-mold``
    and ``set-alloy`` in :mod:`mrfoundry.app.cli_project_edit`), so every command reports a
    missing path and a folder with the same line; main() prints it as ``error:`` with exit
    code 1.
    """
    path = Path(project)
    if not path_is_file(path):
        raise FileNotFoundError(f"project file not found: {path}")
    return path


def _info(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    from mrfoundry.app.analysis_version_text import predates_grid_checks
    from mrfoundry.workflow import import_casting_model_from_project

    loaded = load_project(_require_project_file(args.project))
    project = loaded.project
    print(f"project: {project.name}", file=out)
    print(f"schema version: {loaded.stored_schema_version}", file=out)
    print(f"units: {project.units}", file=out)
    print(f"created: {project.created_at.isoformat()}", file=out)
    print(f"modified: {project.modified_at.isoformat()}", file=out)
    print(f"alloy: {project.alloy_id if project.alloy_id is not None else 'not set'}", file=out)
    reference = project.casting_model
    result: ImportResult | None = None
    if reference is None:
        print("casting model: none", file=out)
    else:
        print(f"casting model: {reference.path}", file=out)
        print(f"original unit: {reference.original_units}", file=out)
        print(f"scale to m: {format_significant(reference.scale_to_m, 12)}", file=out)
        print(f"mold top: {_mold_top_text(reference.mold_orientation)}", file=out)
        print(f"parting plane: {_parting_plane_text(reference.parting_plane)}", file=out)
        result = import_casting_model_from_project(loaded, build_registry())
        _print_warnings(result.warnings, err)
        _print_model(result, out, unit_assumed=unit_was_assumed(loaded, result))
    for name, content in loaded.cad_files.items():
        digest = hashlib.sha256(content).hexdigest()
        print(f"cad file: {name} ({len(content)} bytes, SHA-256 {digest})", file=out)
    for step in loaded.provenance.steps:
        print(f"provenance: {step.name} at {step.timestamp.isoformat()}", file=out)
    print(f"analyses: {len(project.analyses)}", file=out)
    current_number = _current_analysis_number(loaded, result)
    checked = current_number is not None and not predates_grid_checks(
        project.analyses[current_number - 1]
    )
    for number, record in enumerate(project.analyses, start=1):
        print(f"analysis {number}:", file=out)
        _print_stored_analysis(
            record, out, current_number, _size_note(record, result), checked=checked
        )
        zones = record.feeding_zones
        if zones is not None:
            necks, warnings = len(zones.connections), len(zones.warnings)
            print(
                f"  feeding zones: {len(zones.hot_spots)} "
                f"({zones.method} v{zones.version}, "
                f"{necks} {'neck' if necks == 1 else 'necks'}, "
                f"{warnings} {'warning' if warnings == 1 else 'warnings'})",
                file=out,
            )
    if project.remarks:
        print(f"remarks: {len(project.remarks)}", file=out)
        for number, remark in enumerate(project.remarks, start=1):
            first, *rest = remark.text.splitlines() or [""]
            print(f"  remark {number} ({remark.created_at.isoformat()}): {first}", file=out)
            for line in rest:
                print(f"    {line}", file=out)
    _print_workflow_steps(loaded, out)
    return EXIT_OK


def _size_note(record: AnalysisRecord, imported: ImportResult | None) -> str:
    """The line of ``mrf info`` for an analysis of the model in another size, or ``""``."""
    from mrfoundry.app.analysis_version_text import (
        analyzed_in_another_size,
        newer_analysis_version,
        other_size_text,
    )

    size = analyzed_in_another_size(record, imported)
    if size is None:
        return ""
    # The note about a newer version asks to update the program instead.
    advice = _NEW_ANALYSIS_ADVICE if newer_analysis_version(record) is None else "\n"
    return f"{_INFO_INDENT}analysis note: {other_size_text(size)}{advice}"


def _current_analysis_number(loaded: LoadedProject, imported: ImportResult | None) -> int | None:
    """The number of the analysis to name instead of asking for a new one, or ``None``."""
    if len(loaded.project.analyses) < 2:
        return None  # there is no other analysis to name, so the model need not be hashed
    from mrfoundry.app.workflow_status import current_field_analysis

    index = current_field_analysis(loaded, imported)
    return None if index is None else index + 1


def _print_stored_analysis(
    record: AnalysisRecord,
    out: TextIO,
    current_number: int | None,
    size_note: str,
    *,
    checked: bool,
) -> None:
    """Print ``record`` for ``mrf info``; its notes name analysis ``current_number`` if given.

    ``size_note`` (:func:`_size_note`) comes before the other notes, after the first line.

    ``_print_analysis`` knows one analysis only, so its notes about an older version ask for a new
    one. The current analysis itself has no such note, except the one about a check of the voxel
    grid: that one names the current analysis only when it is ``checked``, so has all checks, and is
    left out next to the ``size_note``, which asks for a new analysis already. TODO: let
    ``_print_analysis`` take the number once issue #2914, which changes its module, is done.
    """
    from mrfoundry.app.analysis_version_text import GRID_CHECKS_NOTE

    if current_number is None and not size_note:
        _print_analysis(record, out, _INFO_INDENT)
        return
    printed = io.StringIO()
    _print_analysis(record, printed, _INFO_INDENT)
    first, *others = printed.getvalue().splitlines(keepends=True)
    for line in (first, *([size_note] if size_note else []), *others):
        about_checks = line.startswith(f"{_INFO_INDENT}analysis note: {GRID_CHECKS_NOTE}")
        if about_checks and size_note:
            continue
        if (
            current_number is not None
            and (checked or not about_checks)
            and line.startswith(_NOTE_STARTS)
            and line.endswith(_NEW_ANALYSIS_ADVICE)
        ):
            note = line.removesuffix(_NEW_ANALYSIS_ADVICE)
            line = f"{note}; analysis {current_number} is current\n"
        out.write(line)


def _print_workflow_steps(loaded: LoadedProject, out: TextIO) -> None:
    """Print one line per workflow step, in step order, as ``workflow_status`` gives them.

    The line is ``workflow step <number> <step>: <state>``, followed by `` (<reason>)``
    when the status has a reason. Step, state and reason are the identifiers of
    :mod:`mrfoundry.app.workflow_status` (the step name in lower case), not translated
    words: the CLI is English and its output is meant to be read by scripts too.
    """
    from mrfoundry.app.workflow_status import workflow_status

    for status in workflow_status(loaded):
        reason = f" ({status.reason.value})" if status.reason is not None else ""
        print(
            f"workflow step {status.step.value} {status.step.name.lower()}: "
            f"{status.state.value}{reason}",
            file=out,
        )


def _report(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    from mrfoundry.app.report_export import (
        PdfFontsMissingError,
        PdfQtMissingError,
        write_project_report,
    )

    project, output = Path(args.project), Path(args.output)
    require_output_folder(output)
    gating, warning_lines = None, list[str]()
    if args.gating is not None:
        inputs_path = Path(args.gating)
        require_other_than_inputs(output, inputs_path)
        gating = partial(
            gating_for_report,
            project=project,
            inputs_path=inputs_path,
            warning_lines=warning_lines,
            err=err,
        )
    try:
        write_project_report(project, output, overwrite=args.force, fmt=args.format, gating=gating)
    except (PdfFontsMissingError, PdfQtMissingError) as exc:
        raise ValueError(str(exc)) from exc  # reported like any other error, see main()
    print(f"wrote {output}", file=out)
    for line in warning_lines:
        print(line, file=err)
    return EXIT_OK


def _print_model(result: ImportResult, out: TextIO, *, unit_assumed: bool = False) -> None:
    from mrfoundry.app.mesh_numbers import MeshNumbers, format_quantity
    from mrfoundry.app.wall_text import format_length_mm

    mesh = result.mesh
    numbers = MeshNumbers.of(result)
    print(f"reader: {result.reader}", file=out)
    print(f"source unit: {result.source_unit}{', assumed' if unit_assumed else ''}", file=out)
    sides_m = (display_zero(side_m, LENGTH_ZERO_BELOW_M) for side_m in numbers.extent_m)
    print(f"size: {' x '.join(format_length_mm(side_m) for side_m in sides_m)} mm", file=out)
    print(f"triangles: {len(mesh.faces)}", file=out)
    print(f"watertight: {'yes' if numbers.is_watertight else 'no'}", file=out)
    print(f"surface area: {_area_text(numbers)}", file=out)
    if not numbers.is_watertight:
        return
    volume_m3 = numbers.volume_m3
    if volume_m3 is None or volume_m3 <= 0.0:
        # The signed volume of the surface would be wrong (inverted bodies subtract, overlaps
        # count twice); the warnings say why. The model panel of the GUI withholds it too.
        print("volume: not available (see the warnings)", file=out)
    else:
        print(f"volume: {format_quantity(m3_to_cm3(volume_m3))} cm3", file=out)
    bodies = separate_bodies_line(mesh, {warning.code for warning in result.warnings})
    if bodies is not None:
        print(bodies, file=out)


def _area_text(numbers: MeshNumbers) -> str:
    """The surface area, or why it is withheld, in the words of the model panel of the GUI."""
    from mrfoundry.app.mesh_numbers import format_quantity

    if numbers.touching_check_stopped:
        return "not available (could not check whether separate bodies touch)"
    if numbers.runs_through_itself:
        return "not available (the surface runs through itself)"
    if numbers.area_m2 is None:
        return "not available (separate bodies touch or overlap)"
    return f"{format_quantity(m2_to_cm2(numbers.area_m2))} cm2"


def _print_warnings(warnings: Iterable[ImportWarning], err: TextIO) -> None:
    for warning in warnings:
        print(f"warning: {warning.message}", file=err)


if __name__ == "__main__":
    raise SystemExit(main())
