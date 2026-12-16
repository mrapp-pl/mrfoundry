"""Command-line interface ``mrf``.

Commands::

    mrf --version
    mrf import <model.stl|model.step> [--unit mm|cm|m|in] -o <project.mrcast>
    mrf analyze <project.mrcast> [--spacing-mm X] [--thinnest-wall-mm T] [--no-field]
    mrf run <project.mrcast> [--spacing-mm X] [--thinnest-wall-mm T] [--no-field]
    mrf info <project.mrcast>
    mrf set-mold <project.mrcast> [--top AXIS] [--parting-height MM | --no-parting-plane]
    mrf set-alloy <project.mrcast> --alloy ID (--profile DIR | --materials DIR)
                  [--public-materials DIR]
    mrf hot-spots <project.mrcast> [--analysis N] [--min-prominence-mm X]
                  [--convergence] [--riser-zone N ...]
    mrf report <project.mrcast> -o <report.html|report.pdf> [--format html|pdf] [--force]
    mrf export-step <project.mrcast> -o <out.step> [--schema AP214|AP242] [--solid NAME] [--force]
    mrf profile show|check <profile-dir> [...]

The CLI lives in ``mrf-app``, the top layer. Like the desktop app, it reads models through
``mrfoundry.workflow.import_casting_model`` with the reader registry built by
:mod:`mrfoundry.app.model_readers` (STL, and STEP from ``mrf-cad``; ADR 0008). This module
does not import Qt, so it runs without a display.

``mrf analyze`` runs :func:`mrfoundry.workflow.run_distance_analysis`, which stores the
analysis provenance (and, unless ``--no-field``, the distance field) in the project; the
desktop app calls the same function when a project is open. The thinnest wall it prints is
the one value decided by the grid generator (``--thinnest-wall-mm`` as given, or the
estimate refined until it settles, with its stated uncertainty when it has at least four
voxels across it, or "not determined" when the grid does not resolve the whole solid); the
desktop app shows the same value from the same stored record, formatted by
:mod:`mrfoundry.app.wall_text`. Warnings do not change the exit code.

``mrf import`` of a STEP file also stores the solid in the ``cad/`` folder of the project
(:func:`mrfoundry.app.step_export.store_casting_solid`); an STL import has no solid.

``mrf export-step`` writes a STEP solid stored in the ``cad/`` folder of the project to a
STEP file after the OCCT validity check (:mod:`mrfoundry.app.step_export`); a project that
has no such solid (an STL import, or a STEP import whose solid could not be stored) is an
error. It takes the STEP file with ``-o/--output``, like ``mrf import`` and ``mrf report``;
the older second positional argument still works, and giving both or neither is a usage
error (exit code 2).

``mrf run`` is the entry point of the project's whole pipeline (PLAN layer L4). The only
pipeline step that exists today is the distance-field analysis, so it calls the same
:func:`~mrfoundry.workflow.run_distance_analysis` as ``mrf analyze``, with the same options,
and differs only in its output: it names the steps that ran and prints a short summary. It
adds no step and no number of its own; steps that come later are added to the pipeline.
:mod:`mrfoundry.app.cli_analysis` implements ``mrf analyze`` and ``mrf run`` and prints a stored
analysis record, also for ``mrf info``.

``mrf set-mold`` and ``mrf set-alloy`` set the mold top and parting plane, or the alloy, of a
project; :mod:`mrfoundry.app.cli_project_edit` implements them and documents their options.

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
the command's own code when only the final flush failed.

An error is one line on stderr. The traceback of an unexpected error is logged, and shown on
stderr only with the global ``--verbose`` flag (``mrf --verbose analyze ...``).

The model size and volume are printed in SI units (meters), the units the project stores.
Voxel spacing, wall thickness and distances of an analysis are printed in millimeters, the
unit a foundry engineer reads them in; the project stores them in meters. The
solidification modulus of the whole casting (ADR 0005) is printed in millimeters with its
volume in cm3 and cooling area in cm2 (:mod:`mrfoundry.app.modulus_text`, shared with the
desktop app) and the deviation of its voxel volume from the model volume in percent, which
the modulus carries (rule 11 warns beyond the modulus tolerance), followed by the
shape-factor values ``r/k`` as a comparison only.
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
from collections.abc import Callable, Sequence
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
)
from mrfoundry.app.cli_encoding import use_utf8_when_redirected
from mrfoundry.app.cli_hardware import add_hardware_parser
from mrfoundry.app.cli_hot_spots import add_hot_spots_parser
from mrfoundry.app.cli_profile import register as add_profile_parser
from mrfoundry.app.cli_project_edit import (
    _mold_top_text,
    _parting_plane_text,
    add_project_edit_parsers,
)
from mrfoundry.app.logging_setup import configure_cli_logging
from mrfoundry.app.project_file_name import project_output_path
from mrfoundry.app.version import app_version
from mrfoundry.core.units import LENGTH_UNITS, format_significant
from mrfoundry.project import ProjectFileError, load_project

if TYPE_CHECKING:
    # The model readers, the report and the workflow are imported in the commands that use
    # them: they load trimesh and SciPy, which ``mrf --help`` and the commands without a
    # model (``mrf profile``, ``mrf hardware``) do not need.
    from mrfoundry.geometry.model_readers import ReaderRegistry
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
    parser = _parser()
    args = parser.parse_args(argv)
    configure_cli_logging(verbose=args.verbose)
    out = _StdoutGuard(sys.stdout) if sys.stdout is not None else None
    code = EXIT_OK
    try:
        code = _dispatch(args, cast(TextIO, out))
        if out is not None:  # None when started without a console (pythonw)
            out.flush()  # a closed stdout fails here, not at interpreter shutdown
    except BrokenPipeError:
        if out is None or not out.reader_gone:  # another pipe (stderr) broke: a real error
            _flush_or_discard(out)
            return EXIT_ERROR
        # Caught before OSError: the reader of stdout has gone, so there is no one to tell.
        # The command's own exit code stands when only the final flush failed.
        _discard_stdout()
        return code
    # ModelImportError is a ValueError: caught here without importing the model readers.
    except (OSError, ValueError, MemoryError, ProjectFileError) as exc:
        if _caused_by_interrupt(exc):
            return _interrupted(started_as_program=argv is None)
        _print_error(f"error: {exc}")
        return EXIT_ERROR
    except KeyboardInterrupt:  # Ctrl-C: not an Exception, so it is caught on its own
        return _interrupted(started_as_program=argv is None)
    except Exception as exc:
        if _caused_by_interrupt(exc):  # e.g. OCP's ImportError raised from a Ctrl-C
            return _interrupted(started_as_program=argv is None)
        _log.exception("unexpected error in 'mrf %s'", args.command)
        _print_error(f"error: unexpected {type(exc).__name__}: {exc}")
        return EXIT_ERROR
    return code


def _flush_or_discard(out: _StdoutGuard | None) -> None:
    """Flush stdout after stderr broke; if its reader has gone too, discard what is buffered.

    Otherwise Python's last flush at shutdown fails and the process exits with code 120.
    """
    if out is None:
        return
    try:
        out.flush()
    except BrokenPipeError:
        _discard_stdout()
    except (OSError, ValueError):  # stdout fails in another way: nothing more to do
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
    """Pass writes through to stdout and remember whether its reader has gone.

    A ``BrokenPipeError`` can also come from stderr; only one raised by stdout means that the
    output has no reader and ``mrf`` may exit quietly. On Windows a write to a pipe whose
    reader has gone raises ``OSError`` with ``EINVAL`` instead; the guard raises it as a
    ``BrokenPipeError``, so the commands and ``main`` see one kind of error on every platform.
    """

    def __init__(self, stream: TextIO) -> None:
        super().__init__()
        self._stream = stream
        self.reader_gone = False

    def writable(self) -> bool:
        return True

    def write(self, s: str) -> int:
        try:
            return self._stream.write(s)
        except OSError as exc:
            raise self._closed_reader_error(exc) from None

    def flush(self) -> None:
        try:
            self._stream.flush()
        except OSError as exc:
            raise self._closed_reader_error(exc) from None

    def _closed_reader_error(self, exc: OSError) -> OSError:
        """Return the error to raise for ``exc``, noting a reader that has gone."""
        if isinstance(exc, BrokenPipeError):
            self.reader_gone = True
            return exc
        if sys.platform == "win32" and exc.errno == errno.EINVAL:
            self.reader_gone = True
            return BrokenPipeError(errno.EPIPE, os.strerror(errno.EPIPE))
        return exc

    def close(self) -> None:
        """Leave the real stdout open; Python closes it at shutdown."""


def _discard_stdout() -> None:
    """Point stdout at the null device after its reader closed the pipe.

    Python flushes ``sys.stdout`` again at shutdown; output still in its buffer would raise
    ``BrokenPipeError`` once more and print "Exception ignored ..." on stderr. Redirecting the
    file descriptor to :data:`os.devnull` makes that last flush succeed, as the Python
    documentation recommends for SIGPIPE. A stdout without a file descriptor (a test double)
    is left alone.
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


def _report_command(args: argparse.Namespace, out: TextIO, _err: TextIO) -> int:
    """Run ``mrf report`` as a :data:`CommandHandler` (it writes nothing to stderr)."""
    return _report(args, out)


def _export_step_command(args: argparse.Namespace, out: TextIO, _err: TextIO) -> int:
    """Run ``mrf export-step`` as a :data:`CommandHandler` (it writes nothing to stderr)."""
    return _export_step(args, out)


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

    info = commands.add_parser("info", help="show the content of a .mrcast project")
    info.add_argument("project", help="the .mrcast project file")
    info.set_defaults(handler=_info)

    add_project_edit_parsers(commands)

    add_hot_spots_parser(commands)

    report = commands.add_parser(
        "report",
        help="write a report of a .mrcast project (HTML; PDF is a draft)",
        description=(
            "Write a report of the project and its stored analyses, as an HTML file (the "
            "default) or a draft PDF. The report only shows values stored in the project; "
            "nothing is recomputed. The format follows the suffix of the output file (.pdf "
            "writes a draft PDF, anything else HTML) unless --format is given."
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
        "--force", action="store_true", help="overwrite the report file if it exists"
    )
    report.set_defaults(handler=_report_command)

    export_step = commands.add_parser(
        "export-step",
        help="write a solid stored in a .mrcast project to a STEP file",
        description=(
            "Write a solid from the cad/ folder of the project to a STEP file, after the "
            "OCCT validity check (BRepCheck). The new file is read back and compared with "
            "the solid (validity, numbers of solids, shells and faces, volume, area, center "
            "of mass, inertia); on a mismatch nothing is written. A project imported from an STL "
            "file has no solid, nor has a STEP import whose solid could not be stored "
            "(mrf import warns then). AP242 is written as AP242DIS, the Draft International "
            "Standard version of AP242."
        ),
    )
    export_step.add_argument("project", help="the .mrcast project file")
    export_step.add_argument(
        "-o",
        "--output",
        dest="output_option",
        metavar="OUTPUT",
        help="the STEP file to create",
    )
    export_step.add_argument(
        "output",
        nargs="?",
        help="the STEP file to create (the older form of -o/--output; give only one of them)",
    )
    export_step.add_argument(
        "--schema",
        choices=("AP214", "AP242"),
        default="AP214",
        help="STEP application protocol (default: AP214)",
    )
    export_step.add_argument(
        "--solid",
        metavar="NAME",
        help="the solid in cad/, e.g. casting.step (default: the only solid of the project)",
    )
    export_step.add_argument(
        "--force", action="store_true", help="overwrite the STEP file if it exists"
    )
    # Bound here so _export_step reports a usage error as this subcommand, with its usage line.
    export_step.set_defaults(usage_error=export_step.error, handler=_export_step_command)

    add_profile_parser(commands)
    add_hardware_parser(commands)
    return parser


def _import(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    from mrfoundry.app.model_readers import model_format_for
    from mrfoundry.workflow import create_project_from_import, import_casting_model

    model, given = Path(args.model), Path(args.output)
    # A folder gets its own error, as import_casting_model gives it one (worded "folder" like
    # the other CLI errors); the project commands keep "not found" for a folder, see
    # _require_project_file.
    if model.is_dir():
        raise IsADirectoryError(f"casting model path is a folder, not a file: {model}")
    if not model.is_file():
        raise FileNotFoundError(f"casting model file not found: {model}")
    # The given name is checked before ``.mrcast`` is added (as the desktop app's Save as
    # adds it), so that naming the model file as the output stays an error.
    _require_output_folder(given)
    output = project_output_path(given)
    for path in (given, output):
        if path.resolve() == model.resolve() or (path.exists() and os.path.samefile(path, model)):
            raise ValueError(f"the project file must differ from the casting model file: {path}")
    _require_output_folder(output)
    if output.exists() and not args.force:
        raise FileExistsError(f"project file already exists: {output} (use --force)")
    registry = build_registry()
    unit: str | None = args.unit
    if unit is None and not registry.reader_for(model).declares_units:
        unit = DEFAULT_MESH_UNIT
        print(
            f"note: {model.name} carries no length unit; assuming '{unit}' (use --unit)",
            file=err,
        )
    result = import_casting_model(model, unit, registry=registry)
    _print_warnings(result, err)
    project = create_project_from_import(result, output, name=args.name, overwrite=args.force)
    print(f"created {output}", file=out)
    print(f"project: {project.name}", file=out)
    _print_model(result, out)
    if model_format_for(model).name == "step":  # an STL import has no solid (and needs no OCP)
        _store_solid(output, out, err)
    return EXIT_OK


def _store_solid(project: Path, out: TextIO, err: TextIO) -> None:
    """Store the solid of a STEP import in ``cad/``; a failure is a warning, not an error."""
    # Imported here: step_export loads OCP (about a second), see _export_step.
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
    if not path.is_file():
        raise FileNotFoundError(f"project file not found: {path}")
    return path


def _require_output_folder(output: Path) -> None:
    """Raise a clear error for an empty output path, a folder, or a missing folder.

    ``Path("")`` is ``Path(".")``, so an empty ``-o ""`` shows up here as the current folder.
    """
    if output == Path("."):
        raise ValueError("no output file given")
    if output.is_dir():
        raise ValueError(f"output path is a folder: {output}")
    folder = output.parent
    if not folder.is_dir():
        raise FileNotFoundError(f"output folder not found: {folder}")


def _info(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    from mrfoundry.workflow import import_casting_model_from_project

    loaded = load_project(_require_project_file(args.project))
    project = loaded.project
    print(f"project: {project.name}", file=out)
    print(f"schema version: {project.schema_version}", file=out)
    print(f"units: {project.units}", file=out)
    print(f"created: {project.created_at.isoformat()}", file=out)
    print(f"modified: {project.modified_at.isoformat()}", file=out)
    print(f"alloy: {project.alloy_id if project.alloy_id is not None else 'not set'}", file=out)
    reference = project.casting_model
    if reference is None:
        print("casting model: none", file=out)
    else:
        print(f"casting model: {reference.path}", file=out)
        print(f"original unit: {reference.original_units}", file=out)
        print(f"scale to m: {format_significant(reference.scale_to_m, 12)}", file=out)
        print(f"mold top: {_mold_top_text(reference.mold_orientation)}", file=out)
        print(f"parting plane: {_parting_plane_text(reference.parting_plane)}", file=out)
        result = import_casting_model_from_project(loaded, build_registry())
        _print_warnings(result, err)
        _print_model(result, out)
    for name, content in loaded.cad_files.items():
        digest = hashlib.sha256(content).hexdigest()
        print(f"cad file: {name} ({len(content)} bytes, SHA-256 {digest})", file=out)
    for step in loaded.provenance.steps:
        print(f"provenance: {step.name} at {step.timestamp.isoformat()}", file=out)
    print(f"analyses: {len(project.analyses)}", file=out)
    for number, record in enumerate(project.analyses, start=1):
        print(f"analysis {number}:", file=out)
        _print_analysis(record, out, "  ")
    return EXIT_OK


def _report(args: argparse.Namespace, out: TextIO) -> int:
    from mrfoundry.app.report_export import (
        PdfFontsMissingError,
        PdfQtMissingError,
        write_project_report,
    )

    project, output = Path(args.project), Path(args.output)
    _require_output_folder(output)
    try:
        write_project_report(project, output, overwrite=args.force, fmt=args.format)
    except (PdfFontsMissingError, PdfQtMissingError) as exc:
        raise ValueError(str(exc)) from exc  # reported like any other error, see main()
    print(f"wrote {output}", file=out)
    return EXIT_OK


def _export_step(args: argparse.Namespace, out: TextIO) -> int:
    output = _export_step_output(args)
    # Imported here: step_export loads OCP (about a second), which the other commands do not need.
    from mrfoundry.app.step_export import StepError, export_project_solid

    _require_output_folder(output)
    try:
        exported = export_project_solid(
            Path(args.project), output, args.schema, args.solid, overwrite=args.force
        )
    except StepError as exc:
        raise ValueError(str(exc)) from exc  # reported like any other error, see main()
    print(f"wrote {output}", file=out)
    print(f"solid: {exported.solid}", file=out)
    print(f"schema: {exported.schema}", file=out)
    print("validity check: passed", file=out)
    print("read-back check: passed", file=out)
    print(f"volume: {format_significant(exported.volume_m3)} m3", file=out)
    return EXIT_OK


def _export_step_output(args: argparse.Namespace) -> Path:
    """Return the STEP file of ``mrf export-step``, given with -o/--output or positionally.

    Both forms, or neither, are a usage error: argparse prints the usage and one error line
    and exits with code 2, as for any other invalid command line.
    """
    if args.output is not None and args.output_option is not None:
        args.usage_error(
            "give the STEP file either with -o/--output or as the second argument, not both"
        )
    output: str | None = args.output_option if args.output_option is not None else args.output
    if output is None:
        args.usage_error("the following arguments are required: -o/--output")
        raise AssertionError("unreachable: ArgumentParser.error exits")  # for mypy
    return Path(output)


def _print_model(result: ImportResult, out: TextIO) -> None:
    from mrfoundry.geometry import VOLUME_UNRELIABLE_CODES

    mesh = result.mesh
    extent_m = mesh.extent_m
    print(f"reader: {result.reader}", file=out)
    print(f"source unit: {result.source_unit}", file=out)
    size = " x ".join(format_significant(side) for side in extent_m[:3])
    print(f"size: {size} m", file=out)
    print(f"triangles: {len(mesh.faces)}", file=out)
    watertight = mesh.is_watertight
    print(f"watertight: {'yes' if watertight else 'no'}", file=out)
    if not watertight:
        return
    if any(warning.code in VOLUME_UNRELIABLE_CODES for warning in result.warnings):
        # The signed volume of the surface would be wrong (inverted bodies subtract, overlaps
        # count twice); the warnings say why. The model panel of the GUI withholds it too.
        print("volume: not available (see the warnings)", file=out)
    else:
        print(f"volume: {format_significant(mesh.volume_m3)} m3", file=out)


def _print_warnings(result: ImportResult, err: TextIO) -> None:
    for warning in result.warnings:
        print(f"warning: {warning.message}", file=err)


if __name__ == "__main__":
    raise SystemExit(main())
