"""``mrf solidify``: simulate how the casting of a project freezes.

Usage::

    mrf solidify <project.mrcast> --inputs FILE [--profile DIR] [--public-materials DIR]
                 (-o RESULTS | --no-file | --estimate-only) [--yes]
                 [--max-minutes N] [--max-memory-mb N] [--threads N] [--pockets] [--force]

It runs :func:`mrfoundry.workflow.prepare_solidification` (ADR 0014) with the inputs of a TOML file,
whose format is in :mod:`mrfoundry.app.solidification_input_file`, and prints the rows of
:mod:`mrfoundry.app.solidification_rows`. The casting, its alloy and its mold top come from the
project, the materials and, when the file leaves them out, the two temperatures from the foundry
profile. This module has no formula and no default for a physical value. Nothing is stored in the
project; the file is only read.

Everything that is missing is named in one error before the grid is made. Then the command prints
the inputs of the file, the values of the materials and the estimate. On a terminal it asks whether
to start, unless ``--yes`` is given. Without a terminal there is nobody to ask, so ``--yes`` or
``--estimate-only`` is required, and the command says so before any work. ``--max-minutes`` and
``--max-memory-mb`` refuse a run whose estimate is larger, after the same lines as far as they are
known by then.

While it runs, a line on stderr that is written again and again shows the progress, only when
stderr is a terminal. Ctrl-C ends the run after the current step: the result up to that time is
printed and stored like a finished one, with its warning, and the command then ends as interrupted,
so that a script does not go on with it. One that comes while the result is stored or printed waits
for that. A second Ctrl-C, or one before the run has started, ends the command without a result.

A place where the results file could not be written is refused before the run. After it, nothing
that fails keeps the rest from being done: a stdout without a reader does not stop a run with
``-o``, and a result that cannot be stored is still printed.

``-o`` stores the whole result as an HDF5 file (``docs/solidification-results-format.md``). It
needs h5py; without it ``-o`` is refused before the run. The file holds every warning of the run.

``--pockets`` also prints the pockets of :mod:`mrfoundry.workflow.pockets`: metal that was cut off
from every riser while it was not solid. It is an option because the run takes longer with it; its
memory and time are in the estimate. The results file has no place for the pockets.

The results go to stdout and the warnings to stderr. Exit codes: 0 success (warnings allowed, also
when not all metal is solid at the end time), 1 error, a refused run or the answer no, 2 invalid
command line, 130 or the end by SIGINT after Ctrl-C. This module does not import Qt.
"""

from __future__ import annotations

import argparse
import contextlib
import logging
import os
import re
import secrets
import shutil
import signal
import sys
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import replace
from functools import partial
from pathlib import Path
from types import FrameType
from typing import TYPE_CHECKING, Final, TextIO

from mrfoundry.app.cli_analysis import print_progress
from mrfoundry.app.cli_args import EXIT_ERROR, EXIT_OK, EXIT_USAGE, positive_length
from mrfoundry.app.cli_gating import _require_replaceable, _same_file
from mrfoundry.app.cli_profile import public_layer
from mrfoundry.app.cli_sources import warning_texts_with_one_source_line
from mrfoundry.app.path_checks import path_exists, path_is_file
from mrfoundry.core.constants import is_placeholder_key
from mrfoundry.core.materials import (
    MaterialLoadError,
    ResolvedMaterial,
    ScalarProperty,
    TableProperty,
    load_materials,
)
from mrfoundry.core.profile import (
    ProfileLoadError,
    ProfileResolutionError,
    ProfileResolver,
    load_profile,
)
from mrfoundry.core.units import format_significant, k_to_degc, m3_to_cm3, m_to_mm, min_to_s
from mrfoundry.project import load_project

if TYPE_CHECKING:
    # Imported in the functions that use them: they load trimesh and SciPy, which
    # ``mrf --help`` and the commands without a model do not need.
    from mrfoundry.app.solidification_input_file import SolidificationInputFile
    from mrfoundry.app.solidification_rows import EstimateRows, SolidificationRows, TimeCell
    from mrfoundry.core.validity import RuleWarning
    from mrfoundry.geometry import ImportWarning
    from mrfoundry.geometry.model_readers import ReaderRegistry
    from mrfoundry.mesh import GeneratedMaterialDomain, MaterialDomain, OpenTop
    from mrfoundry.project import AnalysisWarning, LoadedProject
    from mrfoundry.solid import LiquidRegions, OuterCondition
    from mrfoundry.workflow import (
        CutOffPockets,
        MoldAssemblyBody,
        PreparedSolidification,
        RunProgress,
        RunRefusedError,
        SolidificationRun,
        SourcedValue,
    )
    from mrfoundry.workflow.solidification import SpacingSource

__all__ = [
    "add_solidify_parser",
    "estimate_lines",
    "material_lines",
    "pocket_lines",
    "run_solidify",
    "solidification_lines",
    "warning_texts",
]

_log = logging.getLogger(__name__)

NOT_VALIDATED: Final = "simulation of the heat flow, not compared with measured castings"
NOT_STORED: Final = "nothing is stored in the project"

_KINDS: Final[Mapping[str, str]] = {
    "casting": "casting",
    "riser": "riser",
    "gating": "gating system",
}
"""The kinds of metal by the value of ``MaterialCategory``."""

_PROPERTIES: Final[Mapping[str, str]] = {
    "density_solid_kg_per_m3": "solid density",
    "density_liquid_kg_per_m3": "liquid density",
    "liquidus_temperature_k": "liquidus",
    "solidus_temperature_k": "solidus",
    "melting_temperature_k": "melting temperature",
    "solid_fraction": "solid fraction",
    "latent_heat_j_per_kg": "latent heat",
    "enthalpy_j_per_kg": "enthalpy",
    "specific_heat_j_per_kg_k": "specific heat",
    "thermal_conductivity_w_per_m_k": "thermal conductivity",
    "heat_transfer_coefficient_w_per_m2_k": "heat transfer coefficient",
}
"""The properties of the materials that a run uses, in the order they are shown."""

_ONLY_CHECKED: Final = ("liquidus_temperature_k", "solidus_temperature_k")
"""Properties that a run only checks when the alloy has a ``solid_fraction`` table."""

_SPACING_SOURCE_TEXTS: Final[Mapping[SpacingSource, str]] = {
    "given": "",
    "thinnest_wall": " (from the thinnest wall)",
    "cell_budget": " (from the cell budget)",
    "cell_limit": " (from the cell limit)",
}
"""What set the voxel size, after it in its line."""

_LOST_FIELDS: Final = (
    "without a results file (-o) the curves of the thermocouples and the fields at output_times_s "
    "are lost"
)

_ORIGINS: Final[Mapping[str, str]] = {
    "caller": "from the input file",
    "profile": "from the foundry profile",
}
"""Where a temperature comes from, by its origin in the provenance."""

_CLASS_NAMES: Final[Mapping[str, str]] = {
    "SymmetryPlane": 'condition of kind "symmetry_plane"',
    "Convection": 'condition of kind "convection"',
}
"""Python classes that a text of the workflow can name, as the input file calls them."""

_REMEDIES: Final[Mapping[str, str]] = {
    "alloy_id:": "; mrf set-alloy stores it in the project",
    "up:": "; mrf set-mold --top stores the mold top in the project",
    "outer.open_metal:": (
        "; give the table [outer.open_metal] with kind, heat_transfer_coefficient_w_per_m2_k, "
        "environment_temperature_k and source"
    ),
}
"""What helps for a missing input, by the start of its line in ``MissingInputsError``."""

_POCKET_CAUSES: Final[Mapping[str, str]] = {
    "no_riser": "not connected to a riser from the start",
    "cut_off": "the metal between it and the riser was solid",
    "riser_froze": "the riser it was connected to was solid first",
    "remelted": "it was solid and melted again",
}
"""Why a pocket has no riser, by the value of ``IsolationCause``; ``inherited`` is never listed."""

_NO_RISER_FOR_POCKETS: Final = (
    "pockets: not listed, because there is no riser: all metal is without one from the start"
)

_MAX_POCKET_LINES: Final = 10
"""Pockets that are printed; the number of the others is said."""

_KELVIN: Final = re.compile(r"\d K\b")

_SOURCE_FIELDS: Final[Mapping[str, tuple[str, str]]] = {
    "pour_temperature_k": ("pour temperature", "pour_temperature_k"),
    "mold_temperature_k": ("mold temperature", "mold_temperature_k"),
}
"""For the quantity of a warning about a missing source: the name of the value on its ``input`` line
and its field in the input file."""

_SOURCE_REMEDY: Final = (
    "enter the BibTeX key of the source in the source_keys of the field in parentheses"
)

_RESULT_DIGITS: Final = 4
"""Digits of a calculated temperature, as of the times and volumes in the rows."""

_INPUT_DIGITS: Final = 12
"""Significant digits of an input: enough to show it as it was entered, few enough to hide the
rounding of a unit conversion."""

_BYTES_PER_MB: Final = 1_000_000

_BYTES_PER_CELL_AND_STATE: Final = 16
_BYTES_PER_CELL: Final = 17
"""Size of the fields of a results file (``docs/solidification-results-format.md``)."""

_BYTES_PER_CURVE_VALUE: Final = 8
"""Size of one time or temperature in the curve of a thermocouple."""

_MAX_NAME_BYTES: Final = 255
"""Longest name of a file on the usual file systems."""

_WORK_FILE: Final = "results.h5"
"""Name of the results file until it gets its place."""

_LONGEST_WORK_FILE: Final = f".{_WORK_FILE}.{'0' * 16}.tmp"
"""A name as long as that of the temporary file from which the save makes ``_WORK_FILE``."""

_STATES_WITHOUT_OUTPUT_TIMES: Final = 2
"""The states a run stores besides those asked for, at most: its start and its end."""

_DEFAULT_COLUMNS: Final = 80
"""Width of a terminal that does not tell its own."""

_NO_TERMINAL: Final = (
    "there is no terminal to ask whether to start the run: give --yes to start it without the "
    "question, or --estimate-only"
)


def add_solidify_parser(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Register ``solidify`` on the subparsers of the ``mrf`` parser."""
    parser = commands.add_parser(
        "solidify",
        help="simulate how the casting of a project freezes (nothing is stored in the project)",
        description=(
            "Simulate how the casting of the project freezes in its mold, with the inputs of a "
            "TOML file and the materials of a foundry profile. No physical value has a default: "
            "whatever is missing is named. The estimated memory and duration are shown before "
            "the run starts. The results have not been compared with measured castings. The "
            "project file is not changed."
        ),
    )
    parser.add_argument("project", help="the .mrcast project file (not changed)")
    parser.add_argument(
        "--inputs", required=True, metavar="FILE", help="the TOML file with the inputs, in SI units"
    )
    parser.add_argument(
        "--profile",
        type=Path,
        metavar="DIR",
        help="the foundry profile directory with the materials (ADR 0017)",
    )
    parser.add_argument(
        "--public-materials",
        type=Path,
        metavar="DIR",
        help="the public material directory (default: data/materials of the source checkout)",
    )
    output = parser.add_mutually_exclusive_group(required=True)
    output.add_argument(
        "-o", "--output", metavar="RESULTS", help="the results file to write (HDF5, usually .h5)"
    )
    output.add_argument(
        "--no-file", action="store_true", help="only print the summary; the fields are lost"
    )
    output.add_argument(
        "--estimate-only",
        action="store_true",
        help="check the inputs, print the estimate and stop",
    )
    parser.add_argument(
        "--yes", action="store_true", help="start the run without asking (needed in a script)"
    )
    parser.add_argument(
        "--max-minutes",
        type=positive_length,
        metavar="N",
        help="do not start a run that is estimated to take longer, in minutes",
    )
    parser.add_argument(
        "--max-memory-mb",
        type=positive_length,
        metavar="N",
        help=(
            "do not start a run that is estimated to need more memory, in MB (10^6 bytes); making "
            "the voxel grid of thin walls can take nearly twice as much before the run is refused"
        ),
    )
    parser.add_argument(
        "--threads",
        type=_thread_count,
        default=1,
        metavar="N",
        help=(
            "processor threads of the run (default: 1); more do not change the result and are "
            "faster only on an idle computer"
        ),
    )
    parser.add_argument(
        "--pockets",
        action="store_true",
        help=(
            "also list the pockets of metal that were cut off from every riser while they were "
            "not solid (the run takes longer)"
        ),
    )
    parser.add_argument(
        "--force", action="store_true", help="overwrite the results file if it exists"
    )
    parser.set_defaults(handler=run_solidify)


def _thread_count(text: str) -> int:
    try:
        count = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a whole number: {text!r}") from None
    if count < 1:
        raise argparse.ArgumentTypeError(f"must be at least 1, got {text!r}")
    return count


def run_solidify(args: argparse.Namespace, out: TextIO | None, err: TextIO) -> int:
    """Run ``mrf solidify``; errors are raised as the exceptions ``cli.main`` reports.

    ``out`` is ``None`` when ``mrf`` runs without a stdout.
    """
    if not args.yes and not args.estimate_only and not _can_ask(err):
        print(f"error: {_NO_TERMINAL}", file=err)
        return EXIT_USAGE
    try:
        from mrfoundry.app.solidification_input_file import (
            SolidificationInputFileError,
            read_solidification_input_file,
        )
    except ImportError as exc:
        raise ValueError(str(exc)) from exc  # reported like any other error, see cli.main()
    from mrfoundry.app.model_readers import build_reader_registry
    from mrfoundry.workflow import RunRefusedError

    # The check and its text are the ones of cli._require_project_file (``cli`` imports this
    # module, so it cannot be imported from there).
    project, inputs_path = Path(args.project), Path(args.inputs)
    if not path_is_file(project):
        raise FileNotFoundError(f"project file not found: {project}")
    output = None if args.output is None else Path(args.output)
    if output is not None:
        _require_h5py()
        _require_replaceable("results", output, project, inputs_path, overwrite=args.force)
        _require_results_place(output, args)

    registry = build_reader_registry()
    try:
        given = read_solidification_input_file(inputs_path)
        for body in given.bodies:
            if output is not None and _same_file(output, body.path):
                raise ValueError(
                    f"the results file must differ from the model of {body.name!r}: {output}"
                )
        loaded = load_project(project)
        resolver = _resolver(args)
        bodies = given.load_bodies(registry)
    except SolidificationInputFileError as exc:
        raise ValueError(str(exc)) from exc
    printer = _Printer(out)

    def show_before_run(ready: PreparedSolidification | RunRefusedError) -> tuple[str, ...]:
        """Print what is known before the run and return the warnings printed."""
        shown = _shown_texts([*bodies.warnings, *ready.warnings])
        _print_warnings(shown, err)
        assert resolver is not None  # without one, the materials are missing
        assert resolver.materials is not None  # the same
        printer.show(_lines_before_run(given, bodies.bodies, ready, resolver.materials))
        return shown

    regions = _regions_to_follow(bodies.bodies) if args.pockets else None
    try:
        prepared = _prepare(args, loaded, given, bodies.bodies, registry, resolver, regions, err)
    except RunRefusedError as exc:
        show_before_run(exc)  # a wrong input or material value can be the reason
        raise ValueError(_in_megabytes(str(exc))) from exc
    if output is not None:
        _require_room(output, prepared, given)
    shown = show_before_run(prepared)
    if args.estimate_only:
        printer.show([f"warnings: {len(shown)}"])
        printer.raise_failure()
        return EXIT_OK
    if output is None:
        printer.raise_failure()  # nobody would see the result
        if given.thermocouples or given.output_times_s:
            print(f"note: {_LOST_FIELDS}", file=err)
    if not args.yes and not _confirmed(err):
        printer.show(["not started"])
        printer.raise_failure()
        return EXIT_ERROR

    with _stop_on_ctrl_c() as interrupted:
        run, complete = _simulate(prepared, err, interrupted)
        # The command has read the models of the bodies, so the run does not know their warnings.
        run = replace(run, warnings=(*bodies.warnings, *run.warnings))
        pockets = (
            _pocket_lines_of(run, regions, complete=complete, cut=_is_cut_model(given))
            if args.pockets
            else []
        )
        try:
            _finish(run, shown, pockets, output, printer, err, overwrite=args.force)
        except BrokenPipeError:  # stderr has no reader
            if not interrupted():
                raise
        if interrupted():
            raise KeyboardInterrupt  # cli.main ends the program as for any other Ctrl-C
    printer.raise_failure()
    return EXIT_OK


def _prepare(
    args: argparse.Namespace,
    project: LoadedProject,
    given: SolidificationInputFile,
    bodies: Sequence[MoldAssemblyBody],
    registry: ReaderRegistry,
    resolver: ProfileResolver | None,
    regions: LiquidRegions | None,
    err: TextIO,
) -> PreparedSolidification:
    """Check the inputs and make the grid; every error is in the words of the input file.

    Only a ``RunRefusedError`` is raised as it is: the caller first shows what is known.
    """
    from mrfoundry.app.solidification_input_file import missing_inputs
    from mrfoundry.mesh.errors import CellLimitError
    from mrfoundry.solid import NativeUpdateStep
    from mrfoundry.workflow import (
        MissingInputsError,
        RunLimits,
        RunRefusedError,
        format_megabytes,
        prepare_solidification,
    )

    inputs_path = args.inputs
    limits = RunLimits(
        max_duration_s=None if args.max_minutes is None else min_to_s(args.max_minutes),
        max_memory_bytes=(
            None if args.max_memory_mb is None else max(1, int(args.max_memory_mb * _BYTES_PER_MB))
        ),
    )
    try:
        missing = missing_inputs(project, given, bodies, registry=registry, resolver=resolver)
        if missing:
            raise MissingInputsError(missing)
        return prepare_solidification(
            project,
            given.to_inputs(bodies),
            registry=registry,
            resolver=resolver,
            limits=limits,
            update_step=partial(NativeUpdateStep, threads=args.threads),
            observers=() if regions is None else (regions,),
            report_stage=lambda stage: print_progress(_stage_text(stage), err),
            report_trial=lambda estimate: print_progress(
                "trying a few steps, which takes up to "
                f"{format_megabytes(estimate.memory_bytes)[0]} MB of memory "
                "(--max-memory-mb sets a limit)...",
                err,
            ),
        )
    except MissingInputsError as exc:
        raise ValueError(_missing_text(exc.missing, inputs_path, args)) from exc
    except RunRefusedError:
        raise
    except CellLimitError as exc:
        # The rest of its text is about an argument that the command does not have.
        reason = str(exc).split(";", 1)[0]
        raise ValueError(
            f"{reason}; check the unit of every body and of the casting, and spacing_m and "
            f"sand_thickness_m (both in meters) in {inputs_path}"
        ) from exc
    except (ValueError, ProfileResolutionError) as exc:
        text = _in_file_words(str(exc))
        if _KELVIN.search(text):  # degrees Celsius in the file are the usual reason
            text += " (temperatures in the input file are in K, not in degC)"
        raise ValueError(f"solidification run with {inputs_path}: {text}") from exc


def _finish(
    run: SolidificationRun,
    shown: tuple[str, ...],
    pockets: Sequence[str],
    output: Path | None,
    printer: _Printer,
    err: TextIO,
    *,
    overwrite: bool,
) -> None:
    """Print the result and its warnings that were not ``shown`` before the run, and store it.

    Whatever fails, the rest is still done: the run can have taken hours. The summary comes first,
    so that a second Ctrl-C during a long save costs the file only.
    """
    from mrfoundry.app.solidification_rows import solidification_rows
    from mrfoundry.solid import ResultsFileError

    warnings = _unique([*shown, *warning_texts(run)])
    before = f", {len(shown)} of them printed before the run" if shown else ""
    no_stderr: OSError | ValueError | None = None
    try:
        printer.show_result(
            [
                *solidification_lines(run, solidification_rows(run)),
                *pockets,
                f"warnings: {len(warnings)}{before}",
            ],
            err,
        )
        _print_warnings(warnings[len(shown) :], err)
    except (OSError, ValueError) as exc:  # stderr has no reader; the file is still written
        no_stderr = exc
    if output is not None:
        try:
            target = _save(run, output, overwrite=overwrite)
        except (OSError, ValueError, MemoryError, ResultsFileError) as exc:
            # Without the name in an OSError, which is that of a temporary file.
            reason = exc.strerror if isinstance(exc, OSError) and exc.strerror else str(exc)
            reason = reason or type(exc).__name__  # a MemoryError has no text
            raise ValueError(f"the results file {output} was not written: {reason}") from exc
        if no_stderr is None:
            printer.show_result([f"wrote {target}"], err)
            if target != output:
                print(
                    f"note: {output} was made by another program during the run and is kept; "
                    f"the result is in {target}",
                    file=err,
                )
    if no_stderr is not None:
        raise no_stderr


def _save(run: SolidificationRun, output: Path, *, overwrite: bool) -> Path:
    """Write the results file and return its path.

    Without ``overwrite`` a file that another program made meanwhile, even during the save, is
    kept, and the result gets a number in its name.
    """
    from mrfoundry.workflow import save_solidification_run

    if overwrite:
        save_solidification_run(run, output)
        return output
    place = Path(os.path.realpath(output))
    folder = _work_folder(place.parent)
    try:
        written = folder / _WORK_FILE
        save_solidification_run(run, written)
        with _no_ctrl_c():  # it could leave the folder behind; the rest takes no time
            try:
                if _put(written, place):
                    return output
                # Beside the file that a link leads to: the link can be on another disk.
                beside = place if output.is_symlink() else output
                number = 2
                while not _put(written, target := _numbered(beside, number)):
                    number += 1
                return target
            finally:
                _remove_folder(folder)
    finally:
        _remove_folder(folder)  # after a failed or interrupted save


def _work_folder(parent: Path) -> Path:
    """Make a new folder in ``parent`` for a file that gets its final name later.

    Not with ``tempfile``: on Windows its folders are for one user only, and a file keeps those
    permissions when it leaves the folder.
    """
    folder = parent / f".mrf-{secrets.token_hex(8)}"
    folder.mkdir()
    return folder


def _remove_folder(folder: Path) -> None:
    """Remove ``folder``. That this fails (a virus scanner reads the file) loses no result."""
    shutil.rmtree(folder, ignore_errors=True)


def _numbered(path: Path, number: int) -> Path:
    """``path`` with ``number`` in its name, which is shortened when it gets too long."""
    stem, count, suffix = path.stem, f"-{number}", path.suffix
    while len(os.fsencode(stem + count + suffix)) > _MAX_NAME_BYTES:
        if len(stem) > 1:
            stem = stem[:-1]
        else:
            suffix = suffix[:-1]
    return path.with_name(stem + count + suffix)


def _put(written: Path, target: Path) -> bool:
    """Give the file ``written`` the name ``target``; ``False`` when that name is taken."""
    try:
        os.link(written, target)  # unlike a rename, it never replaces a file
    except FileExistsError:
        return False
    except OSError:  # a file system without hard links, such as a memory stick
        if os.path.lexists(target):
            return False
        try:
            os.rename(written, target)
        except FileExistsError:  # Windows, where a rename never replaces a file either
            return False
    return True


class _Printer:
    """Prints to stdout; a write that fails is kept, so that it does not stop what follows."""

    def __init__(self, out: TextIO | None) -> None:
        self._out = out
        self._failure: OSError | ValueError | None = None
        self._said = False

    def show(self, lines: Sequence[str]) -> None:
        if self._out is None or self._failure is not None:
            return
        try:
            for line in lines:
                print(line, file=self._out)
            self._out.flush()  # the question or a run of hours can follow
        except (OSError, ValueError) as exc:  # ValueError: a closed stream
            self._failure = exc

    def show_result(self, lines: Sequence[str], err: TextIO) -> None:
        """Print ``lines``, to stderr when stdout cannot take them.

        In ``mrf solidify ... | tee log`` a Ctrl-C ends ``tee`` as well.
        """
        self.show(lines)
        if self._out is not None and self._failure is None:
            return
        if not self._said:
            print("note: stdout cannot be written; the result follows here", file=err)
            self._said = True
        for line in lines:
            print(line, file=err)

    def raise_failure(self) -> None:
        """Raise the failure for ``cli.main``, which knows how to report it."""
        if self._failure is not None:
            raise self._failure


def _unique(texts: Iterable[str]) -> tuple[str, ...]:
    """``texts`` in the words of the input file, each once.

    Two inputs can have the same warning, such as two temperatures of one draft profile.
    """
    return tuple(dict.fromkeys(_in_file_words(text) for text in texts))


def _shown_texts(
    warnings: Iterable[AnalysisWarning | ImportWarning | RuleWarning],
) -> tuple[str, ...]:
    """The texts of ``warnings`` to print, with one line for the temperatures without a source."""
    lines = warning_texts_with_one_source_line(warnings, _SOURCE_FIELDS, remedy=_SOURCE_REMEDY)
    return _unique(text for _, text in lines)


def _print_warnings(texts: Sequence[str], err: TextIO) -> None:
    for text in texts:
        print(f"warning: {text}", file=err)


# --- before the run -------------------------------------------------------------------------


def _can_ask(err: TextIO | None) -> bool:
    """Whether there is somebody to ask: both the question and the answer need a terminal."""
    try:
        return err is not None and err.isatty() and sys.stdin is not None and sys.stdin.isatty()
    except (OSError, ValueError):  # a closed stream
        return False


def _confirmed(err: TextIO) -> bool:
    print("start the run? [y/N] ", end="", file=err, flush=True)
    return sys.stdin.readline().strip().lower() in ("y", "yes")


def _require_h5py() -> None:
    """Stop before the run when its result could not be written."""
    from mrfoundry.solid import results_file

    try:
        results_file._require_h5py()
    except ImportError as exc:
        raise ValueError(
            "this installation cannot write a results file, because it has no h5py; use "
            "--no-file to print the summary only"
        ) from exc


def _require_results_place(output: Path, args: argparse.Namespace) -> None:
    """Refuse, before the run, a place where the results file could not or must not be written."""
    target = Path(os.path.realpath(output))
    if os.path.islink(target):  # ``realpath`` stops at a loop of links
        raise ValueError(
            f"the results file cannot be written to {output}: its symbolic links form a loop"
        )
    if path_exists(target) and not path_is_file(target):
        # Checked for a device such as /dev/null, too: writing would replace it by a file.
        raise ValueError(
            f"the results file cannot replace {output}, which is not a regular file; use "
            "--no-file for no results file"
        )
    for name, folder in (
        ("--profile", args.profile),
        ("--public-materials", args.public_materials),
    ):
        if folder is not None and target.is_relative_to(os.path.realpath(folder)):
            raise ValueError(f"the results file cannot be in the folder of {name}: {output}")
    try:
        # As in the save, whose paths are longer than that of the results file.
        folder = _work_folder(target.parent)
        try:
            (folder / _LONGEST_WORK_FILE).touch()
        finally:
            _remove_folder(folder)
    except OSError as exc:
        raise ValueError(
            f"the results file cannot be written to {target.parent}: {exc.strerror or exc}"
        ) from exc


def _require_room(
    output: Path, prepared: PreparedSolidification, given: SolidificationInputFile
) -> None:
    """Refuse, before the run, a result that is too large for the file or for the disk."""
    from mrfoundry.solid import DEFAULT_MAX_RESULTS_BYTES

    states = len(given.output_times_s) + _STATES_WITHOUT_OUTPUT_TIMES
    needed = (_BYTES_PER_CELL_AND_STATE * states + _BYTES_PER_CELL) * prepared.estimate.cells
    if given.thermocouples:  # one value of each, and the time, for every step
        steps = prepared.estimate.time_steps or 0
        needed += _BYTES_PER_CURVE_VALUE * (len(given.thermocouples) + 1) * steps
    limits = [(DEFAULT_MAX_RESULTS_BYTES, "the largest results file")]
    with contextlib.suppress(OSError):
        limits.append(
            (shutil.disk_usage(Path(os.path.realpath(output)).parent).free, "the free disk space")
        )
    for limit, name in limits:
        if needed > limit:
            raise ValueError(
                f"the results file would need up to {_megabytes(needed)} MB, more than {name}, "
                f"{_megabytes(limit)} MB; give fewer output_times_s or thermocouples, "
                f"a shorter end_time_s or a larger spacing_m in the input file, or use --no-file"
            )


def _megabytes(size: float) -> str:
    return format_significant(size / _BYTES_PER_MB)


def _resolver(args: argparse.Namespace) -> ProfileResolver | None:
    """The materials and values of the profile, or of the public layer alone without one."""
    public_dir: Path | None = args.public_materials
    if public_dir is None:
        layer = public_layer()
        if layer is None and args.profile is None:
            return None  # what is missing is then named like everything else
        if layer is None:
            raise ValueError(
                "public material layer not bundled: this installation has no data/materials; "
                "give it with --public-materials"
            )
        public_dir = layer.materials_dir
    try:
        if args.profile is None:
            return ProfileResolver(None, public_materials=load_materials(public_dir))
        return ProfileResolver(load_profile(args.profile, public_materials_dir=public_dir))
    except (MaterialLoadError, ProfileLoadError, ProfileResolutionError) as exc:
        raise ValueError(str(exc)) from exc


def _missing_text(missing: tuple[str, ...], inputs_path: str, args: argparse.Namespace) -> str:
    materials = (
        "materials come from a foundry profile, given with --profile"
        if args.profile is None
        else f"material data belongs in the foundry profile '{args.profile}'"
    )
    head = f"inputs are missing in {inputs_path} (there are no defaults; {materials}):"
    return "\n".join([head, *(f"- {line}{_remedy(line)}" for line in missing)])


def _remedy(line: str) -> str:
    """How to give the missing input that ``line`` names, when its text does not say it."""
    return next((text for key, text in _REMEDIES.items() if line.startswith(key)), "")


def _in_megabytes(text: str) -> str:
    """The text of a refused run with its sizes in MB, as ``--max-memory-mb`` takes them."""
    return re.sub(
        r"(\d+) bytes",
        lambda found: f"{_megabytes(int(found[1]))} MB",
        text,
    )


def _in_file_words(text: str) -> str:
    """``text`` of the workflow with the kinds of the input file instead of its Python classes."""
    for name, kind in _CLASS_NAMES.items():
        text = re.sub(rf"\b{name}\b", kind, text)
    return text.replace("has no source yet (TODO(source))", "has no source").replace(
        " (TODO(source))", ""
    )


# --- the run --------------------------------------------------------------------------------


def _simulate(
    prepared: PreparedSolidification, err: TextIO, stop_requested: Callable[[], bool]
) -> tuple[SolidificationRun, bool]:
    """The run, and whether its observers have their results too."""
    from mrfoundry.workflow import ObserverFailedError

    line = _ProgressLine(err)
    try:
        run = prepared.run(
            report_stage=lambda stage: print_progress(_stage_text(stage), err),
            report_progress=line.show,
            stop_requested=stop_requested,
        )
    except ObserverFailedError as exc:  # only the pockets are lost; a warning of the run says so
        return exc.run, False
    finally:
        line.end()
    return run, True


def _regions_to_follow(bodies: Sequence[MoldAssemblyBody]) -> LiquidRegions | None:
    """What finds the pockets during the run; ``None`` without a riser, where it finds none."""
    from mrfoundry.solid import LiquidRegions
    from mrfoundry.workflow import BodyRole

    return LiquidRegions() if any(body.role is BodyRole.RISER for body in bodies) else None


def _is_cut_model(given: SolidificationInputFile) -> bool:
    """Whether a side of the model is a plane of symmetry."""
    from mrfoundry.solid import SymmetryPlane

    sides = {} if given.outer is None else given.outer.sides
    return any(isinstance(condition, SymmetryPlane) for condition in sides.values())


def _pocket_lines_of(
    run: SolidificationRun, regions: LiquidRegions | None, *, complete: bool, cut: bool
) -> list[str]:
    """The lines for ``--pockets``; ``cut`` says that the model ends at a plane of symmetry."""
    from mrfoundry.app.solidification_rows import time_cell
    from mrfoundry.mesh import MaterialCategory
    from mrfoundry.workflow import cut_off_pockets

    if regions is None:
        return [_NO_RISER_FOR_POCKETS]
    if not complete:
        return ["pockets: not known, see the warnings"]
    domain = run.result.domain
    try:
        found = cut_off_pockets(regions.result, domain)
        lines = pocket_lines(found, domain)
    except Exception as exc:  # whatever it is, it must not cost the result of the run
        _log.exception("unexpected error in the list of pockets")
        text = f": {exc}" if str(exc) else ""
        return [f"pockets: not known, because of an unexpected {type(exc).__name__}{text}"]
    if cut and found.pockets:
        lines.append(
            "pockets of a cut model: the volumes are those of the simulated part, up to the plane "
            "of symmetry; the shares are also those of the whole casting"
        )
    # Once the casting is solid, only metal that melts again could make another pocket.
    casting_is_open = any(
        body.category is MaterialCategory.CASTING and body.unfinished_volume_m3 > 0.0
        for body in run.bodies
    )
    if found.has_riser and casting_is_open:
        end = _time(time_cell(regions.result.end_time_s))
        lines.append(
            f"pockets after {end} are not known: the casting was not solid at the end of the run"
        )
    return lines


@contextlib.contextmanager
def _stop_on_ctrl_c() -> Iterator[Callable[[], bool]]:
    """Turn the first Ctrl-C into the answer of the yielded function; a second one interrupts.

    Outside the main thread, and when the parent made SIGINT ignored, nothing changes.
    """
    came = False

    def note(signum: int, frame: FrameType | None) -> None:
        nonlocal came
        if came:
            raise KeyboardInterrupt
        came = True

    previous = signal.getsignal(signal.SIGINT)
    replaced = False
    if previous not in (signal.SIG_IGN, None):
        with contextlib.suppress(ValueError):  # not the main thread
            signal.signal(signal.SIGINT, note)
            replaced = True
    try:
        yield lambda: came
    finally:
        if replaced:
            signal.signal(signal.SIGINT, previous)


@contextlib.contextmanager
def _no_ctrl_c() -> Iterator[None]:
    """Ignore Ctrl-C, where it can be handled at all: in the main thread."""
    previous = signal.getsignal(signal.SIGINT)
    replaced = False
    if previous is not None:
        with contextlib.suppress(ValueError):  # not the main thread
            signal.signal(signal.SIGINT, signal.SIG_IGN)
            replaced = True
    try:
        yield
    finally:
        if replaced:
            signal.signal(signal.SIGINT, previous)


class _ProgressLine:
    """One line on a terminal that every report writes again."""

    def __init__(self, err: TextIO) -> None:
        self._err = err
        self._width = 0

    def show(self, progress: RunProgress) -> None:
        from mrfoundry.app.solidification_rows import progress_row

        row = progress_row(progress)
        text = (
            f"{row.solid_percent} % solid at {row.time.seconds} s, "
            f"at most {_time(row.remaining)} left (Ctrl-C stops)"
        )[: self._columns() - 1]  # a line that wraps could not be written again
        # The spaces cover the rest of a longer line before.
        self._write("\r" + text.ljust(self._width))
        self._width = len(text)

    def _columns(self) -> int:
        with contextlib.suppress(OSError, ValueError):
            return os.get_terminal_size(self._err.fileno()).columns or _DEFAULT_COLUMNS
        return _DEFAULT_COLUMNS

    def end(self) -> None:
        if self._width:
            self._write("\n")

    def _write(self, text: str) -> None:
        # A line that cannot be written is dropped, as cli_analysis.print_progress does.
        print_progress(text, self._err, end="")


def warning_texts(run: SolidificationRun) -> tuple[str, ...]:
    """The warnings of ``run`` in the words of the input file, each once."""
    return _shown_texts(run.warnings)


# --- text -----------------------------------------------------------------------------------


def _stage_text(stage: str) -> str:
    """The progress line of a stage (a workflow ``STAGE_*`` key)."""
    from mrfoundry import workflow as stages

    texts = {
        stages.STAGE_MODEL_IMPORT: "reading the casting model of the project...",
        stages.STAGE_GRID_GENERATION: "generating the voxel grid...",
        stages.STAGE_MATERIAL_DOMAIN: "placing the bodies and the sand on the grid...",
        stages.STAGE_RUN_ESTIMATE: "estimating the run...",
        stages.STAGE_SOLIDIFICATION: "simulating the solidification...",
    }
    # A stage added to the workflow later is still named, by its key.
    return texts.get(stage, f"{stage.replace('_', ' ')}...")


def _time(cell: TimeCell) -> str:
    for number, unit in ((cell.minutes, "min"), (cell.hours, "h"), (cell.days, "days")):
        if number is not None:
            return f"{cell.seconds} s ({number} {unit})"
    return f"{cell.seconds} s"


def _shown(value: float) -> str:
    return format_significant(value, _INPUT_DIGITS)


def _source_keys(keys: tuple[str, ...]) -> str:
    # The text for no key is not a valid BibTeX key; "none" is one.
    return f"source keys: {', '.join(keys) or '(no key given)'}"


def _calculated_k(value_k: float) -> str:
    """A temperature of the result, with the digits of its times."""
    kelvin, celsius = (
        format_significant(value, _RESULT_DIGITS) for value in (value_k, k_to_degc(value_k))
    )
    return f"{kelvin} K ({celsius} degC)"


def _temperature(value_k: float) -> str:
    return f"{_shown(value_k)} K ({_shown(k_to_degc(value_k))} degC)"


def _given_temperature(value: SourcedValue | None) -> str:
    if value is None:
        return "not in the input file; the value of the foundry profile is used"
    return f"{_temperature(value.value)}, {_source_keys(tuple(value.source_keys))}"


def _size(size_m: Iterable[float]) -> str:
    return f"{' x '.join(format_significant(m_to_mm(length)) for length in size_m)} mm"


def _condition(condition: OuterCondition) -> str:
    from mrfoundry.solid import Convection, SymmetryPlane

    if isinstance(condition, Convection):
        return (
            f"{_shown(condition.heat_transfer_coefficient_w_per_m2_k)} W/(m2*K), environment "
            f"{_temperature(condition.environment_temperature_k)}, "
            + (
                "no source"
                if is_placeholder_key(condition.source)
                else f"source {condition.source}"
            )
        )
    return "plane of symmetry" if isinstance(condition, SymmetryPlane) else "adiabatic"


def input_lines(
    given: SolidificationInputFile,
    bodies: Sequence[MoldAssemblyBody],
    open_tops: Sequence[OpenTop] | None,
) -> list[str]:
    """The inputs of the file, before the run, so that a wrong unit shows there.

    ``bodies`` are the loaded models of ``given.bodies``. ``open_tops`` are those of the
    domain. They tell which direction is up; without one it changes nothing and is not named.
    ``None`` stands for a run refused before its domain is made, where that is not known.
    """
    thickness = given.sand_thickness_m
    assert thickness is not None  # missing_inputs has named it otherwise
    if isinstance(thickness, tuple):
        sand = ", ".join(
            f"{axis} {_shown(m_to_mm(low))} / {_shown(m_to_mm(high))}"
            for axis, (low, high) in zip("xyz", thickness, strict=True)
        )
        sand = f"{sand} mm (minimum / maximum side)"
    else:
        sand = f"{_shown(m_to_mm(thickness))} mm on every side"
    if given.mold_above_open_top_m is not None and open_tops is None:  # it needs an open top
        sand += "; not used above the open top, where the mold height replaces it"
    elif given.mold_above_open_top_m is not None and open_tops:
        upper = f"{'xyz'[open_tops[0].axis]}_{'max' if open_tops[0].upwards else 'min'}"
        sand += f"; not used on {upper}, where the mold height above the open top replaces it"
    assert given.end_time_s is not None  # the same
    lines = [
        f"input pour temperature: {_given_temperature(given.pour_temperature_k)}",
        f"input mold temperature: {_given_temperature(given.mold_temperature_k)}",
        f"input sand: {given.sand_material}, {sand}",
        f"input end time: {_shown(given.end_time_s)} s"
        + (", or when all metal is solid" if given.stop_when_solid else ""),
    ]
    if given.mold_above_open_top_m is not None:  # takes the place of the sand thickness there
        height = _shown(m_to_mm(given.mold_above_open_top_m))
        lines.insert(3, f"input mold above the open top: {height} mm")
    if open_tops:
        first = open_tops[0]  # up is the same for all of them
        source = "the mold top of the project" if given.up is None else "from the input file"
        lines.insert(3, f"input up: {'+' if first.upwards else '-'}{'xyz'[first.axis]}, {source}")
    if given.outer is not None:
        if given.outer.open_metal is not None:
            lines.append(f"input open metal: {_condition(given.outer.open_metal)}")
        for side, condition in given.outer.sides.items():
            lines.append(f"input side {side.value}: {_condition(condition)}")
    for body, model in zip(given.bodies, bodies, strict=True):
        material = "" if body.material is None else f", {body.material}"
        top = ", open top" if body.open_top else ""
        lines.append(
            f"input body {body.name}: {body.role.value}{material}{top}, "
            f"{_size(model.surface_mesh.extent_m)}, {body.path}"
        )
    for point in given.thermocouples:
        x, y, z = (_shown(m_to_mm(value)) for value in point.position_m)
        lines.append(f"input thermocouple {point.name}: x {x}, y {y}, z {z} mm")
    return lines


def material_lines(
    given: SolidificationInputFile,
    domain: MaterialDomain,
    materials: Mapping[str, ResolvedMaterial],
) -> list[str]:
    """The values of the materials in ``domain``, before the run, so that a wrong one shows there.

    ``materials`` are those passed to the run. One line for each: the alloy, the sand, the
    materials of the other bodies, then each contact of the alloy with one of them.
    """
    present = [entry for entry in domain.table.entries if domain.cells_of(entry.material_id)]
    metals = [entry for entry in present if entry.category.is_metal]
    molds = [entry for entry in present if not entry.category.is_metal]
    alloy = metals[0].material  # all metal is one alloy
    assert given.sand_material is not None  # missing_inputs has named it otherwise
    uses = {alloy: ["alloy"]}
    # The roles are those of the inputs: in the domain a core is sand.
    for name, role in (
        (given.sand_material, "sand"),
        *((body.material, body.role.value) for body in given.bodies),
    ):
        if any(mold.material == name for mold in molds):
            assert name is not None  # as the material of a mold cell
            if role not in uses.setdefault(name, []):
                uses[name].append(role)
    lines = [
        f"material {name}: {', '.join([*use, *_property_texts(materials[name])])}"
        for name, use in uses.items()
    ]
    touching = {
        mold.material
        for mold in molds
        if any(domain.face_area_m2(metal.material_id, mold.material_id) > 0.0 for metal in metals)
    }
    for name in uses:
        lines += [
            f"contact {alloy} with {name}: {', '.join(_property_texts(contact))}"
            for contact in materials.values()
            if name in touching
            and (contact.material.alloy_id, contact.material.mold_id) == (alloy, name)
        ]
    return lines


def _property_texts(material: ResolvedMaterial) -> list[str]:
    """The values of ``material`` that the run uses, each with its unit."""
    entries = {resolved.entry.prop: resolved.entry for resolved in material.entries.values()}
    fraction = entries.get("solid_fraction")
    if fraction is None or fraction.basis != "volume":
        entries.pop("density_liquid_kg_per_m3", None)  # only converts a fraction by volume
    return [
        f"{label} {_property_value(entries[prop])}"
        + (" only for checks" if fraction is not None and prop in _ONLY_CHECKED else "")
        for prop, label in _PROPERTIES.items()
        if prop in entries
    ]


def _property_value(entry: ScalarProperty | TableProperty) -> str:
    if isinstance(entry, ScalarProperty):
        if entry.unit == "K":
            return _temperature(entry.value)
        return f"{_shown(entry.value)} {entry.unit}"
    points = list(zip(entry.temperature_k, entry.values, strict=True))
    low, high = min(entry.values), max(entry.values)
    if entry.prop == "solid_fraction":
        # The range of the whole table would hide where the metal freezes.
        solid_k = max(at for at, value in points if value == high)
        liquid_k = min(at for at, value in points if value == low)
        return (
            f"{_shown(high)} to {_shown(low)} by {entry.basis} "
            f"from {_temperature_range(solid_k, liquid_k)}"
        )
    values = _shown(low) if low == high else f"{_shown(low)} to {_shown(high)}"
    return f"{values} {entry.unit} from {_temperature_range(points[0][0], points[-1][0])}"


def _temperature_range(low_k: float, high_k: float) -> str:
    return (
        f"{_shown(low_k)} to {_shown(high_k)} K "
        f"({_shown(k_to_degc(low_k))} to {_shown(k_to_degc(high_k))} degC)"
    )


def _lines_before_run(
    given: SolidificationInputFile,
    bodies: Sequence[MoldAssemblyBody],
    ready: PreparedSolidification | RunRefusedError,
    materials: Mapping[str, ResolvedMaterial],
) -> list[str]:
    """The inputs, the materials and the estimate of a run that is ready or refused.

    Of a run refused before its domain is made only the inputs are known: which materials and
    contacts it has follows from the domain, and its estimate is about one grid or a part of the
    memory, as the error says. The spacing and the wall of the input file stand in for the line of
    the voxel size then, because they can be the reason.
    """
    from mrfoundry.app.solidification_rows import casting_size_m, estimate_rows, spacing_mm_texts

    if ready.domain is None:
        lengths = {
            "input voxel spacing": given.spacing_m,
            "input thinnest wall": given.thinnest_wall_m,
        }
        return [
            *input_lines(given, bodies, None),
            *(
                f"{label}: {_shown(m_to_mm(length_m))} mm"
                for label, length_m in lengths.items()
                if length_m is not None
            ),
        ]
    domain = ready.domain.domain
    assert ready.spacing_source is not None  # known with the domain
    return [
        *input_lines(given, bodies, ready.domain.open_tops),
        *material_lines(given, domain, materials),
        f"casting size on the voxel grid: {_size(casting_size_m(domain))}",
        f"casting volume on the voxel grid: {_grid_volume(ready.domain, ready.model_volume_m3)}",
        f"voxel size: {' x '.join(spacing_mm_texts(domain))} mm"
        + _SPACING_SOURCE_TEXTS[ready.spacing_source],
        *estimate_lines(estimate_rows(ready.estimate), may_end_earlier=given.stop_when_solid),
    ]


def estimate_lines(rows: EstimateRows, *, may_end_earlier: bool) -> list[str]:
    """The printed lines of an estimate.

    A run refused for its memory alone has no time steps and no duration.
    """
    most = "at most " if may_end_earlier else ""
    lines = [
        f"estimate cells: {rows.cells}, {rows.metal_cells} of them metal",
        f"estimate memory: {rows.memory_mb} MB",
    ]
    if rows.duration is None:
        return lines
    return [
        *lines,
        f"estimate time steps: {most}{rows.time_steps} of {rows.time_step_s} s",
        f"estimate duration: {most}about {_time(rows.duration)} on this computer",
    ]


def _grid_volume(domain: GeneratedMaterialDomain, model_m3: float | None) -> str:
    """The volume of the voxels of the casting, and how far it is from that of its model."""
    from mrfoundry.app.mesh_numbers import format_quantity
    from mrfoundry.app.modulus_text import deviation_percent
    from mrfoundry.workflow.solidification import CASTING_BODY_NAME

    # The grid ends outside all metal, and no other body takes a cell from the casting.
    (casting,) = (body for body in domain.bodies if body.name == CASTING_BODY_NAME)
    volume_m3 = casting.cell_count * domain.domain.cell_volume_m3
    # Written as in the line "casting:" of the result, the model volume as mrf info writes it.
    text = f"{format_significant(m3_to_cm3(volume_m3), _RESULT_DIGITS)} cm3"
    if model_m3 is None or model_m3 <= 0.0:  # as mrf info withholds it
        return f"{text}; volume of the model not available (see the warnings)"
    deviation = deviation_percent((volume_m3 - model_m3) / model_m3, limit=None)
    model = f"{format_quantity(m3_to_cm3(model_m3))} cm3"
    return f"{text}, {deviation} % from the model volume of {model}"


def _outcome(rows: SolidificationRows) -> str:
    """Whether the numbers below are those of a whole run, said before any of them."""
    if rows.solid_after is None:
        why = "stopped by Ctrl-C" if rows.stopped else "the run ended"
        return f"INCOMPLETE, {why} before all metal was solid"
    if rows.stopped:
        return "all metal was solid, but the run was stopped by Ctrl-C before its end time"
    return "all metal is solid"


def solidification_lines(run: SolidificationRun, rows: SolidificationRows) -> list[str]:
    """The printed lines of a result, without its warnings and the voxel size."""
    from mrfoundry.workflow import compare_risers_with_casting
    from mrfoundry.workflow.solidification import SEPARATE_CASTINGS_QUANTITY

    inputs = run.provenance["inputs"]
    lines = [
        f"result: {_outcome(rows)}",
        f"model: {NOT_VALIDATED}",
        f"stored: {NOT_STORED}",
        f"alloy: {inputs['alloy_id']}",
    ]
    for label in ("pour", "mold"):
        used = inputs[f"{label}_temperature"]
        origin = _ORIGINS.get(used["origin"], used["origin"])
        lines.append(
            f"{label} temperature: {_temperature(used['value_k'])}, {origin}, "
            f"{_source_keys(tuple(used['source_keys']))}"
        )
    if rows.stopped:
        lines.append(f"stopped by Ctrl-C at: {_time(rows.end)}")
    if rows.solid_after is not None:
        lines.append(f"all metal solid after: {_time(rows.solid_after)}")
    else:
        lines.append(
            f"all metal solid after: not reached; {rows.unfinished_percent} % of the metal was not "
            f"solid at {_time(rows.end)}"
        )
    for body in rows.bodies:
        kind = _KINDS[body.category.value]
        # "body" keeps the name of a body apart from the other lines.
        label = f"{kind}:" if body.category.value == "casting" else f"body {body.name}: {kind},"
        if body.unfinished_percent is None:
            lines.append(f"{label} no voxel on this grid, so no time")
            continue
        if body.solid_after is not None:
            text = f"solid after {_time(body.solid_after)}"
        else:
            text = f"{body.unfinished_percent} % not solid at the end"
        lines.append(f"{label} {text}, volume {body.volume_cm3} cm3")
    separate = any(w.quantity == SEPARATE_CASTINGS_QUANTITY for w in run.warnings)
    for comparison in compare_risers_with_casting(run.bodies, run.result.end_time_s):
        early = comparison.describe_early(separate_castings=separate)
        if early is not None:
            lines.append(f"note on body {comparison.name}: {early}")
    if rows.last_place is not None:
        x, y, z = rows.last_place.position_mm
        lines.append(
            f"last place to freeze: x {x}, y {y}, z {z} mm, in the "
            f"{_KINDS[rows.last_place.category.value]}"
        )
    for record in run.result.thermocouples:
        lines.append(
            f"thermocouple {record.name}: in {record.material}, "
            f"highest {_calculated_k(float(record.temperature_k.max()))}, "
            f"at the end {_calculated_k(float(record.temperature_k[-1]))}"
        )
    if rows.remelted_cells:
        lines.append(f"voxels that melted again after they were solid: {rows.remelted_cells}")
    return lines


def pocket_lines(found: CutOffPockets, domain: MaterialDomain) -> list[str]:
    """The printed lines of the pockets of a run on ``domain``."""
    from mrfoundry.app.solidification_rows import pocket_rows
    from mrfoundry.workflow import MIN_POCKET_CELLS

    if not found.has_riser:  # its model has no voxel on this grid
        return [_NO_RISER_FOR_POCKETS]
    rows = pocket_rows(found, domain)
    if rows:
        head = (
            f"pockets: {len(rows)} cut off from every riser while not solid; places to look at, "
            "not a verdict"
        )
    else:
        head = (
            "pockets: none was found that was cut off from every riser while not solid; this does "
            "not mean that the casting is fed: a riser can run empty while it is still connected"
        )
    lines = [head]
    for number, row in enumerate(rows[:_MAX_POCKET_LINES], start=1):
        x, y, z = row.position_mm
        when = "from the start" if row.time is None else f"at {_time(row.time)}"
        again = (
            ""
            if row.connected_again is None
            else f", it or a part of it was connected with a riser again at "
            f"{_time(row.connected_again)}"
        )
        lines.append(
            f"pocket {number}: {when}, near x {x}, y {y}, z {z} mm, {row.volume_cm3} cm3 not solid "
            f"({row.casting_percent} % of the casting), {_POCKET_CAUSES[row.cause.value]}{again}"
        )
    if len(rows) > _MAX_POCKET_LINES:
        lines.append(f"smaller pockets not shown: {len(rows) - _MAX_POCKET_LINES}")
    if found.small_count:
        lines.append(
            f"pockets too small for this grid: {found.small_count} of fewer than "
            f"{MIN_POCKET_CELLS} voxels, not listed; a smaller voxel can show whether they are real"
        )
    return lines
