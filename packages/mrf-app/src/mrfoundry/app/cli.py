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

``mrf set-mold`` does what the desktop app does when the user chooses the mold top
(Orientation menu) and places the flat parting plane (parting plane panel): it replaces the
``mold_orientation`` and ``parting_plane`` of the project's casting model, validated by the
same :class:`~mrfoundry.project.CastingModelRef`, updates ``modified_at`` and saves the
project with its files and provenance unchanged (the app records no provenance step for
these choices either). ``--top`` takes the axis names of the app; another mold top removes
the parting plane, whose offset is measured along it, unless ``--parting-height`` places it
again in the same call. ``--parting-height`` is the signed offset in millimeters from the
model origin along the mold top, as the panel shows it, within the range of the model
along the mold top (the range of the panel's controls); ``--no-parting-plane`` removes the
plane.

``mrf set-alloy`` stores the alloy of the project (workflow step 4) in ``alloy_id``. The
alloys come from the public material layer with the ``materials/`` of a foundry profile
(``--profile``) or a materials directory (``--materials``) on top, as
:mod:`mrfoundry.app.alloy_choice` lists them; an id that is not an alloy there is an error.
It updates ``modified_at`` and nothing else, as ``mrf set-mold`` does. The public layer is the
one of the source checkout, or the one given with ``--public-materials``.

``mrf profile show`` and ``mrf profile check`` show or check a foundry profile directory
(ADR 0017); :mod:`mrfoundry.app.cli_profile` implements them and documents their options.
``mrf set-alloy`` is the only other command that takes a profile; it loads the whole profile
but uses only its materials.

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
import math
import os
import signal
import sys
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, TextIO, cast

from mrfoundry.app.alloy_choice import (
    AlloyChoice,
    UnknownAlloyError,
    load_alloy_registry,
    require_alloy,
)
from mrfoundry.app.cli_encoding import use_utf8_when_redirected
from mrfoundry.app.cli_hot_spots import add_hot_spots_parser
from mrfoundry.app.cli_profile import manifest_warnings, public_layer
from mrfoundry.app.cli_profile import register as add_profile_parser
from mrfoundry.app.logging_setup import configure_cli_logging
from mrfoundry.app.model_readers import build_reader_registry, model_format_for
from mrfoundry.app.modulus_text import (
    DEVIATION_LIMIT_PERCENT,
    comparison_mm,
    current_modulus_version,
    modulus_texts,
    outdated_modulus_version,
)
from mrfoundry.app.parting_range import model_range_along_m, parting_height_in_range
from mrfoundry.app.project_file_name import project_output_path
from mrfoundry.app.report_export import (
    REPORT_FORMATS,
    PdfFontsMissingError,
    write_project_report,
)
from mrfoundry.app.version import app_version
from mrfoundry.app.wall_text import (
    PLUS_MINUS,
    UNRESOLVED_SOLID_QUANTITIES,
    format_length_mm,
    format_with_uncertainty_mm,
    voxel_count_below,
    wall_not_determined,
)
from mrfoundry.core.constants import TODO_SOURCE
from mrfoundry.core.materials import MaterialLoadError
from mrfoundry.core.profile import ProfileLoadError, load_profile
from mrfoundry.core.units import (
    LENGTH_UNITS,
    LENGTH_ZERO_BELOW_M,
    VECTOR_COMPONENT_ZERO_BELOW,
    display_zero,
    format_significant,
    m_to_mm,
    mm_to_m,
)
from mrfoundry.geometry import VOLUME_UNRELIABLE_CODES
from mrfoundry.geometry.model_readers import ModelImportError, ReaderRegistry
from mrfoundry.mesh.errors import CellLimitError
from mrfoundry.mesh.fill_check import UNRESOLVED_GAP_QUANTITY
from mrfoundry.mesh.generate import WALL_ESTIMATE_QUANTITY
from mrfoundry.mesh.resolution import HIDDEN_SECTION_QUANTITY, VOXELS_ACROSS_WALL_QUANTITY
from mrfoundry.project import (
    AXIS_DIRECTIONS,
    AnalysisRecord,
    CastingModelRef,
    LoadedProject,
    MoldOrientation,
    MoldUpAxis,
    PartingPlane,
    ProjectFileError,
    load_project,
    save_project,
)
from mrfoundry.workflow import (
    ANALYSIS_STEP_NAME,
    ImportResult,
    create_project_from_import,
    import_casting_model,
    import_casting_model_from_project,
    merge_stored_analyses,
    run_distance_analysis,
)

__all__ = ["DEFAULT_MESH_UNIT", "build_registry", "main"]

DEFAULT_MESH_UNIT: Final = "mm"
"""Length unit assumed for files without units (STL) when ``--unit`` is not given."""

_ESTIMATE_WARNING_QUANTITIES: Final = frozenset(
    {WALL_ESTIMATE_QUANTITY, HIDDEN_SECTION_QUANTITY, VOXELS_ACROSS_WALL_QUANTITY}
)
"""Warnings about an unreliable thinnest-wall estimate, answered by the hint."""

_log = logging.getLogger(__name__)

EXIT_OK: Final = 0
EXIT_ERROR: Final = 1
EXIT_USAGE: Final = 2
EXIT_INTERRUPTED: Final = 130
"""Exit code after Ctrl-C: 128 plus the number of SIGINT, the convention of POSIX shells."""

type CommandHandler = Callable[[argparse.Namespace, TextIO, TextIO], int]
"""A command function: takes the parsed arguments, stdout and stderr; returns the exit code."""


def build_registry() -> ReaderRegistry:
    """Return the reader registry of the CLI: STL, and STEP from mrf-cad."""
    return build_reader_registry()


def main(argv: Sequence[str] | None = None) -> int:
    """Run the CLI and return its exit code."""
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
            return EXIT_ERROR
        # Caught before OSError: the reader of stdout has gone, so there is no one to tell.
        # The command's own exit code stands when only the final flush failed.
        _discard_stdout()
        return code
    except (OSError, ValueError, MemoryError, ModelImportError, ProjectFileError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_ERROR
    except KeyboardInterrupt:  # Ctrl-C: not an Exception, so it is caught on its own
        print("error: interrupted", file=sys.stderr)
        if argv is None:  # started as the program, not called from Python with arguments
            _exit_by_sigint()
        return EXIT_INTERRUPTED
    except Exception as exc:
        _log.exception("unexpected error in 'mrf %s'", args.command)
        print(f"error: unexpected {type(exc).__name__}: {exc}", file=sys.stderr)
        return EXIT_ERROR
    return code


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

    analyze = commands.add_parser(
        "analyze",
        help="run the distance-field analysis and store it in the project",
        description=(
            "Generate the voxel grid of the project's casting model, compute the distance "
            "field and the thinnest-wall check, and store the analysis provenance (and the "
            "distance field) in the project."
        ),
    )
    _add_analysis_options(analyze)
    analyze.set_defaults(handler=_analyze)

    run = commands.add_parser(
        "run",
        help="run the project's whole pipeline and store the results in the project",
        description=(
            "Run the pipeline of the project: every step available today (the "
            "distance-field analysis, the one 'mrf analyze' runs), store the results in the "
            "project and print a short summary. Exit code 0: every step finished (warnings "
            "allowed); 1: an error; 2: invalid command line."
        ),
    )
    _add_analysis_options(run)
    run.set_defaults(handler=_run)

    info = commands.add_parser("info", help="show the content of a .mrcast project")
    info.add_argument("project", help="the .mrcast project file")
    info.set_defaults(handler=_info)

    set_mold = commands.add_parser(
        "set-mold",
        help="set the mold top and the flat parting plane of a .mrcast project",
        description=(
            "Set the mold top (the model axis that points against gravity while pouring) "
            "and place the flat parting plane, as the desktop app does. Another mold top "
            "removes the parting plane, because its offset is measured along the mold top; "
            "give --parting-height in the same call to place it again. Nothing else in the "
            "project changes."
        ),
    )
    set_mold.add_argument("project", help="the .mrcast project file")
    set_mold.add_argument(
        "--top",
        choices=tuple(AXIS_DIRECTIONS),
        help="model axis that points to the mold top (default: keep the stored mold top)",
    )
    plane = set_mold.add_mutually_exclusive_group()
    plane.add_argument(
        "--parting-height",
        type=finite_length,
        metavar="MM",
        help=(
            "place the flat parting plane at this signed offset in mm from the model origin "
            "along the mold top, within the range of the model along it"
        ),
    )
    plane.add_argument("--no-parting-plane", action="store_true", help="remove the parting plane")
    set_mold.set_defaults(handler=_set_mold)

    set_alloy = commands.add_parser(
        "set-alloy",
        help="set the alloy of a .mrcast project from the alloys of a profile or materials",
        description=(
            "Set the alloy of the project to an alloy of the public material layer with a "
            "foundry profile's materials/ (--profile) or a materials directory (--materials) "
            "on top. An id that is not an alloy there is an error. Nothing else in the "
            "project changes."
        ),
    )
    set_alloy.add_argument("project", help="the .mrcast project file")
    set_alloy.add_argument("--alloy", required=True, metavar="ID", help="the alloy id")
    layer = set_alloy.add_mutually_exclusive_group(required=True)
    layer.add_argument(
        "--profile", type=Path, metavar="DIR", help="a foundry profile directory (ADR 0017)"
    )
    layer.add_argument(
        "--materials",
        type=Path,
        metavar="DIR",
        help="a materials directory loaded on top of the public layer (ADR 0010)",
    )
    set_alloy.add_argument(
        "--public-materials",
        type=Path,
        metavar="DIR",
        help="the public data/materials (default: the one of the source checkout)",
    )
    set_alloy.set_defaults(handler=_set_alloy)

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
        choices=REPORT_FORMATS,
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
    return parser


def _add_analysis_options(parser: argparse.ArgumentParser) -> None:
    """Add the project argument and the options shared by ``analyze`` and ``run``."""
    parser.add_argument("project", help="the .mrcast project file (updated in place)")
    parser.add_argument(
        "--spacing-mm",
        type=positive_length,
        metavar="X",
        help="voxel edge length in mm (default: chosen from the thinnest wall)",
    )
    parser.add_argument(
        "--thinnest-wall-mm",
        type=positive_length,
        metavar="T",
        help=(
            "thickness of the thinnest relevant wall in mm, used as given instead of the "
            "estimate (for the spacing, unless --spacing-mm is given, and for the check)"
        ),
    )
    parser.add_argument(
        "--no-field",
        action="store_true",
        help="store only the provenance, not the distance field",
    )


def _import(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    model, given = Path(args.model), Path(args.output)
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


def positive_length(text: str) -> float:
    """Parse a length in mm for ``--spacing-mm`` and ``--thinnest-wall-mm`` (also used by the app).

    Raises:
        argparse.ArgumentTypeError: ``text`` is not a positive, finite number.
    """
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a number: {text!r}") from None
    if not (math.isfinite(value) and value > 0.0):
        raise argparse.ArgumentTypeError(f"must be positive and finite, got {text!r}")
    if value < sys.float_info.min:
        # A subnormal number has lost precision, and its conversion to metres can underflow
        # to zero (5e-324 mm) or overflow the cell count (1e-320 mm).
        raise argparse.ArgumentTypeError(
            f"too small, must be at least {sys.float_info.min:.3g}, got {text!r}"
        )
    return value


def project_name(text: str) -> str:
    """Parse ``--name``: a non-blank, single-line project name.

    Raises:
        argparse.ArgumentTypeError: ``text`` is empty, blank or has a line break.
    """
    if not text.strip():
        raise argparse.ArgumentTypeError("must not be empty")
    if text.splitlines() != [text]:
        raise argparse.ArgumentTypeError("must be a single line")
    return text


def finite_length(text: str) -> float:
    """Parse a signed length in mm for ``--parting-height`` (zero and negative allowed).

    Raises:
        argparse.ArgumentTypeError: ``text`` is not a finite number.
    """
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a number: {text!r}") from None
    if not math.isfinite(value):
        raise argparse.ArgumentTypeError(f"must be finite, got {text!r}")
    return value


def _run_analysis_step(args: argparse.Namespace) -> tuple[Path, AnalysisRecord]:
    """Run the distance-field analysis on ``args.project`` and store it in the project."""
    project = _require_project_file(args.project)
    spacing_mm: float | None = args.spacing_mm
    wall_mm: float | None = args.thinnest_wall_mm
    try:
        run = run_distance_analysis(
            project,
            None if spacing_mm is None else mm_to_m(spacing_mm),
            store_field=not args.no_field,
            registry=build_registry(),
            thinnest_wall_m=None if wall_mm is None else mm_to_m(wall_mm),
            parallel=os.cpu_count() or 1,
        )
    except CellLimitError as exc:
        raise ValueError(_cell_limit_text(exc, spacing_given=spacing_mm is not None)) from exc
    return project, run.record


def _require_project_file(project: str | Path) -> Path:
    """Return ``project`` as a path, or raise the CLI's error for a missing or non-file path.

    The text is the one ``report``, ``hot-spots`` and ``export-step`` use too, so every
    command reports a missing path and a folder with the same line; main() prints it as
    ``error:`` with exit code 1.
    """
    path = Path(project)
    if not path.is_file():
        raise FileNotFoundError(f"project file not found: {path}")
    return path


def _cell_limit_text(error: CellLimitError, *, spacing_given: bool) -> str:
    """The cell-limit error with a hint for the command line.

    The grid generator's text ends in a hint about its ``max_cells`` argument, which
    ``mrf analyze`` and ``mrf run`` do not have; only the part before it is kept.
    """
    reason = str(error).split(";", 1)[0]
    if spacing_given:
        return f"{reason}; use a coarser --spacing-mm"
    return f"{reason}; try giving the voxel spacing with --spacing-mm"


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


def _run(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    project, record = _run_analysis_step(args)
    print(f"pipeline: {ANALYSIS_STEP_NAME}", file=out)
    print(f"ran {project}", file=out)
    _print_analysis(record, out, "")
    print(f"total time: {math.fsum(record.timings_s.values()):.3f} s", file=out)
    _print_analysis_notes(record, err)
    return EXIT_OK


def _analyze(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    project, record = _run_analysis_step(args)
    print(f"analyzed {project}", file=out)
    _print_analysis(record, out, "")
    timings = ", ".join(f"{stage} {seconds:.3f} s" for stage, seconds in record.timings_s.items())
    print(f"timings: {timings}", file=out)
    print(f"total time: {math.fsum(record.timings_s.values()):.3f} s", file=out)
    _print_analysis_notes(record, err)
    return EXIT_OK


def _print_analysis_notes(record: AnalysisRecord, err: TextIO) -> None:
    """Print the warnings of an analysis and, for an unreliable estimate, the hint."""
    for warning in record.warnings:
        print(f"warning: {warning.message}", file=err)
    quantities = {w.quantity for w in record.warnings}
    if UNRESOLVED_GAP_QUANTITY in quantities:
        print(
            "hint: a gap narrower than a voxel is closed on the voxel grid; give a finer voxel "
            "spacing with --spacing-mm (the thinnest wall does not change this)",
            file=err,
        )
    elif quantities & UNRESOLVED_SOLID_QUANTITIES:
        print(
            "hint: part of the solid is missing from the voxel grid; give a finer voxel "
            "spacing with --spacing-mm or the thinnest wall with --thinnest-wall-mm",
            file=err,
        )
    elif record.thinnest_wall_source == "estimated" and quantities & _ESTIMATE_WARNING_QUANTITIES:
        print(
            "hint: give the thinnest wall with --thinnest-wall-mm or the voxel spacing with "
            "--spacing-mm",
            file=err,
        )


def _voxels_across_text(voxels: float, minimum: float) -> str:
    """Return the voxels across the thinnest wall: 3 significant digits, more below ``minimum``.

    A count just below the minimum would round to the minimum itself (3.996 against 4 is "4"),
    so the line would read "4 voxels across; at least 4 needed"; such a count gets the decimals
    of the app (:func:`~mrfoundry.app.wall_text.voxel_count_below`). A count whose three
    significant digits already read below the minimum keeps them (3.5, 0.0034).
    """
    text = format_significant(voxels, 3)
    if voxels < minimum and not float(text) < minimum:
        return voxel_count_below(voxels, minimum)
    return text


def _print_analysis(record: AnalysisRecord, out: TextIO, indent: str) -> None:
    print(f"{indent}analysis: {record.name} v{record.version}", file=out)
    print(f"{indent}created: {record.created_at.isoformat()}", file=out)
    print(f"{indent}grid: {_grid_shape(record)} voxels", file=out)
    spacing = " x ".join(format_significant(m_to_mm(h)) for h in record.spacing_m)
    print(f"{indent}spacing: {spacing} mm", file=out)
    if wall_not_determined(record.thinnest_wall_m, record.thinnest_wall_source, record.warnings):
        print(
            f"{indent}thinnest wall: not determined (part of the solid is not resolved)",
            file=out,
        )
    elif record.thinnest_wall_m is None:
        print(f"{indent}thinnest wall: not found", file=out)
    else:
        voxels = record.voxels_across_thinnest_wall
        across = (
            ""
            if voxels is None
            else f", {_voxels_across_text(voxels, record.min_voxels_across_wall)} voxels across"
        )
        print(
            f"{indent}thinnest wall: {_wall_text(record)} "
            f"({record.thinnest_wall_source}{_settled_text(record)}{across}; "
            f"at least {format_significant(record.min_voxels_across_wall)} needed)",
            file=out,
        )
    print(f"{indent}max distance: {format_length_mm(record.max_distance_m)} mm", file=out)
    print(f"{indent}modulus: {_modulus_text(record)}", file=out)
    stored_version = outdated_modulus_version(record.modulus)
    if stored_version is not None:
        print(
            f"{indent}modulus note: computed with an older modulus method (v{stored_version}, "
            f"current v{current_modulus_version()}); run the analysis again (mrf analyze)",
            file=out,
        )
    deviation = _deviation_text(record)
    if deviation is not None:
        print(f"{indent}modulus voxel volume deviation: {deviation}", file=out)
    comparison = ", ".join(
        f"r/{k} = {value} mm ({shape})" for shape, k, value in comparison_mm(record.max_distance_m)
    )
    print(
        f"{indent}shape-factor comparison, r = max distance (not the modulus): {comparison}",
        file=out,
    )
    print(f"{indent}warnings: {len(record.warnings)}", file=out)
    print(f"{indent}results file: {record.results_file or 'none'}", file=out)


def _modulus_text(record: AnalysisRecord) -> str:
    """``"7.143 mm (V = 200 cm3, A = 280 cm2)"``, or why there is no modulus."""
    if record.modulus is None:
        return "not computed (analysis stored before the modulus was added)"
    texts = modulus_texts(record.modulus)
    parts = f"(V = {texts.volume_cm3} cm3, A = {texts.area_cm2} cm2)"
    if texts.modulus_mm is None:
        return f"undefined {parts}"
    return f"{texts.modulus_mm} mm {parts}"


def _deviation_text(record: AnalysisRecord) -> str | None:
    """``"+20.5 % from the model volume (the modulus carries this error; tolerance 8 %)"``."""
    if record.modulus is None:
        return None
    deviation = modulus_texts(record.modulus).volume_deviation_percent
    if deviation is None:
        return None
    return (
        f"{deviation} % from the model volume (the modulus carries this error; "
        f"tolerance {DEVIATION_LIMIT_PERCENT} %)"
    )


def _wall_text(record: AnalysisRecord) -> str:
    """``"38 mm ± 6 mm"`` for an estimate, ``"40 mm"`` without a stated uncertainty."""
    assert record.thinnest_wall_m is not None
    uncertainty = record.thinnest_wall_uncertainty_m
    if record.thinnest_wall_source == "estimated" and uncertainty is not None and uncertainty > 0:
        value, plus_minus = format_with_uncertainty_mm(record.thinnest_wall_m, uncertainty)
        return f"{value} mm {PLUS_MINUS} {plus_minus} mm"
    return f"{format_length_mm(record.thinnest_wall_m)} mm"


def _settled_text(record: AnalysisRecord) -> str:
    """``", settled after N passes"`` or ``", not settled ..."`` for an automatic estimate."""
    generation = record.grid.get("generation")
    if not isinstance(generation, dict):
        return ""
    stable, passes = generation.get("estimate_stable"), generation.get("estimate_passes")
    count = len(passes) if isinstance(passes, list) else 0
    if stable is True:
        return f", settled after {count} grid passes"
    if stable is False:
        return f", NOT settled after {count} grid passes"
    return ""


def _grid_shape(record: AnalysisRecord) -> str:
    shape = record.grid.get("shape")
    if isinstance(shape, list) and all(isinstance(n, int) for n in shape):
        return " x ".join(str(n) for n in shape)
    return "unknown"


def _info(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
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


def _set_mold(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    path = _require_project_file(args.project)
    axis: MoldUpAxis | None = args.top
    height_mm: float | None = args.parting_height
    if axis is None and height_mm is None and not args.no_parting_plane:
        raise ValueError("nothing to set: give --top, --parting-height or --no-parting-plane")
    loaded = load_project(path)
    reference = loaded.project.casting_model
    if reference is None:
        raise ValueError(f"the project has no casting model: {path}")
    orientation = reference.mold_orientation
    plane = reference.parting_plane
    removed_by_top = False
    if axis is not None:
        new_orientation = MoldOrientation.from_axis(axis)
        if new_orientation != orientation:
            removed_by_top = plane is not None
            orientation, plane = new_orientation, None
    if args.no_parting_plane:
        plane = None
    if height_mm is not None:
        if orientation is None:
            raise ValueError("a parting plane needs a mold top: give --top")
        offset_m = mm_to_m(height_mm)
        offset_m = _check_parting_range(loaded, orientation, offset_m, err)
        plane = PartingPlane(offset_m=offset_m)
    if removed_by_top and plane is None:
        print(
            "note: the parting plane was removed: place it again for the new mold top",
            file=err,
        )
    updated = CastingModelRef.model_validate(
        {**reference.model_dump(), "mold_orientation": orientation, "parting_plane": plane}
    )
    changed = updated != reference
    if changed:
        project = loaded.project.model_copy(
            update={"casting_model": updated, "modified_at": datetime.now(UTC)}
        )
        held = LoadedProject(project=project, provenance=loaded.provenance, files=loaded.files)
        # Read the file again right before writing: an analysis that `mrf analyze` or the
        # desktop app stored while this command ran is kept. Another casting model in the
        # file raises ProjectMismatchError (a ValueError), reported by main() as `error:`.
        merged = merge_stored_analyses(load_project(path), held)
        save_project(merged.project, path, merged.files, provenance=merged.provenance)
    print(f"{'updated' if changed else 'unchanged'} {path}", file=out)
    print(f"mold top: {_mold_top_text(updated.mold_orientation)}", file=out)
    print(f"parting plane: {_parting_plane_text(updated.parting_plane)}", file=out)
    return EXIT_OK


def _set_alloy(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    path = _require_project_file(args.project)  # before the materials, which take longer
    public_dir: Path | None = args.public_materials
    if public_dir is None:
        layer = public_layer()
        if layer is None:
            raise ValueError(
                "public material layer not bundled: this installation has no data/materials; "
                "give it with --public-materials"
            )
        public_dir = layer.materials_dir
    warnings: list[str] = []
    try:
        if args.profile is not None:
            # Loaded here, not in load_alloy_registry, for the manifest: a draft profile warns.
            profile = load_profile(args.profile, public_materials_dir=public_dir)
            registry = profile.materials
            warnings = manifest_warnings(profile.manifest, profile.content_hash)
        else:
            registry = load_alloy_registry(public_dir, materials_dir=args.materials)
    except (MaterialLoadError, ProfileLoadError) as exc:
        raise ValueError(str(exc)) from exc  # reported like any other error, see main()
    for warning in warnings:  # before any error below, so a draft never goes unnoticed
        print(f"warning: {warning}", file=err)
    try:
        choice = require_alloy(registry, args.alloy)
    except UnknownAlloyError as exc:
        raise ValueError(f"unknown alloy: {exc}") from exc
    loaded = load_project(path)
    changed = loaded.project.alloy_id != choice.alloy_id
    if changed:
        project = loaded.project.model_copy(
            update={"alloy_id": choice.alloy_id, "modified_at": datetime.now(UTC)}
        )
        held = LoadedProject(project=project, provenance=loaded.provenance, files=loaded.files)
        # As in _set_mold: an analysis stored while this command ran is kept.
        merged = merge_stored_analyses(load_project(path), held)
        save_project(merged.project, path, merged.files, provenance=merged.provenance)
    print(f"{'updated' if changed else 'unchanged'} {path}", file=out)
    print(f"alloy: {choice.alloy_id}", file=out)
    for line in _alloy_lines(choice):
        print(f"  {line}", file=out)
    return EXIT_OK


def _alloy_lines(choice: AlloyChoice) -> list[str]:
    """The alloy's family, confidence and sources, as the material registry gives them."""
    sources = ", ".join(choice.source_keys) or "none cited"
    if choice.needs_source:
        sources += f" ({TODO_SOURCE} in an entry)"
    return [
        f"family: {choice.family if choice.family is not None else 'not given'}",
        f"confidence: {choice.confidence if choice.confidence is not None else 'no entries'}",
        f"layers: {', '.join(choice.layers) or 'none'}",
        f"origins: {', '.join(choice.origins) or 'none'}",
        f"sources: {sources}",
    ]


def _check_parting_range(
    loaded: LoadedProject, orientation: MoldOrientation, offset_m: float, err: TextIO
) -> float:
    """Return the offset clamped to the model's range along the mold top, or refuse it.

    The range is the panel's: ends rounded as its spin box rounds them, so the exact edge of
    a model with float32 vertices is accepted and then stored as the true edge. A note on
    ``err`` says so when the stored height differs from the given one as displayed.
    """
    surface = import_casting_model_from_project(loaded, build_registry()).mesh
    low_m, high_m = model_range_along_m(surface.vertices_m, orientation.up)
    if not parting_height_in_range(offset_m, low_m, high_m):
        low = format_significant(m_to_mm(display_zero(low_m, LENGTH_ZERO_BELOW_M)))
        high = format_significant(m_to_mm(display_zero(high_m, LENGTH_ZERO_BELOW_M)))
        raise ValueError(
            f"the parting height {format_significant(m_to_mm(offset_m))} mm is outside the "
            f"model along the mold top: {low} to {high} mm"
        )
    stored_m = min(max(offset_m, low_m), high_m)
    given = format_significant(m_to_mm(offset_m))
    stored = format_significant(m_to_mm(display_zero(stored_m, LENGTH_ZERO_BELOW_M)))
    if given != stored:
        print(
            f"note: the parting height {given} mm was adjusted to the model edge, {stored} mm",
            file=err,
        )
    return stored_m


def _report(args: argparse.Namespace, out: TextIO) -> int:
    project, output = Path(args.project), Path(args.output)
    _require_output_folder(output)
    try:
        write_project_report(project, output, overwrite=args.force, fmt=args.format)
    except PdfFontsMissingError as exc:
        raise ValueError(str(exc)) from exc  # reported like any other error, see main()
    print(f"wrote {output}", file=out)
    return EXIT_OK


def _mold_top_text(orientation: MoldOrientation | None) -> str:
    """Return the mold-top direction: the axis (e.g. ``+z``), the vector, or ``not set``."""
    if orientation is None:
        return "not set"
    if orientation.axis is not None:
        return orientation.axis
    components = (display_zero(value, VECTOR_COMPONENT_ZERO_BELOW) for value in orientation.up)
    return "({}, {}, {})".format(*(format_significant(value, 6) for value in components))


def _parting_plane_text(plane: PartingPlane | None) -> str:
    """Return the offset of the flat parting plane along the mold top, or ``not set``."""
    if plane is None:
        return "not set"
    offset_mm = format_significant(m_to_mm(display_zero(plane.offset_m, LENGTH_ZERO_BELOW_M)))
    return f"{offset_mm} mm along the mold top (flat)"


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
