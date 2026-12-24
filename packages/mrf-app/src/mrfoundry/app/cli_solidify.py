"""``mrf solidify``: simulate how the casting of a project freezes.

Usage::

    mrf solidify <project.mrcast> --inputs FILE [--profile DIR] [--public-materials DIR]
                 (-o RESULTS | --no-file | --estimate-only) [--yes]
                 [--max-minutes N] [--max-memory-mb N] [--threads N] [--force]

It runs :func:`mrfoundry.workflow.prepare_solidification` (ADR 0014) with the inputs of a TOML file,
whose format is in :mod:`mrfoundry.app.solidification_input_file`, and prints the rows of
:mod:`mrfoundry.app.solidification_rows`. The casting, its alloy and its mold top come from the
project, the materials and, when the file leaves them out, the two temperatures from the foundry
profile. This module has no formula and no default for a physical value. Nothing is stored in the
project; the file is only read.

Everything that is missing is named in one error before the grid is made. Then the command prints
the inputs of the file and the estimate. On a terminal it asks whether to start, unless ``--yes`` is
given. Without a terminal there is nobody to ask, so ``--yes`` or ``--estimate-only`` is required,
and the command says so before any work. ``--max-minutes`` and ``--max-memory-mb`` refuse a run
whose estimate is larger.

While it runs, a line on stderr that is written again and again shows the progress, only when
stderr is a terminal. Ctrl-C ends the run after the current step: the result up to that time is
printed and stored like a finished one, with its warning, and the command then ends as interrupted,
so that a script does not go on with it. A second Ctrl-C, or one before the run has started, ends
the command without a result.

``-o`` stores the whole result as an HDF5 file (``docs/solidification-results-format.md``). It
needs h5py, which the installed program does not have yet (issue #2435); this is checked first. The
file does not hold the warnings of the workflow (issue #2551); a note says when there are any.

The results go to stdout and the warnings to stderr. Exit codes: 0 success (warnings allowed, also
when not all metal is solid at the end time), 1 error, a refused run or the answer no, 2 invalid
command line, 130 or the end by SIGINT after Ctrl-C. This module does not import Qt.
"""

from __future__ import annotations

import argparse
import contextlib
import re
import signal
import sys
from collections.abc import Callable, Iterator, Mapping
from functools import partial
from pathlib import Path
from types import FrameType
from typing import TYPE_CHECKING, Final, TextIO

from mrfoundry.app.cli_analysis import print_progress
from mrfoundry.app.cli_args import EXIT_ERROR, EXIT_OK, EXIT_USAGE, positive_length
from mrfoundry.app.cli_gating import _require_replaceable, _same_file
from mrfoundry.app.cli_profile import public_layer
from mrfoundry.app.path_checks import path_is_file
from mrfoundry.core.materials import MaterialLoadError, load_materials
from mrfoundry.core.profile import (
    ProfileLoadError,
    ProfileResolutionError,
    ProfileResolver,
    load_profile,
)
from mrfoundry.core.units import format_significant, k_to_degc, m_to_mm, min_to_s
from mrfoundry.project import load_project

if TYPE_CHECKING:
    # Imported in the functions that use them: they load trimesh and SciPy, which
    # ``mrf --help`` and the commands without a model do not need.
    from mrfoundry.app.solidification_input_file import SolidificationInputFile
    from mrfoundry.app.solidification_rows import EstimateRows, SolidificationRows, TimeCell
    from mrfoundry.workflow import (
        PreparedSolidification,
        RunProgress,
        SolidificationRun,
        SourcedValue,
    )

__all__ = [
    "add_solidify_parser",
    "estimate_lines",
    "run_solidify",
    "solidification_lines",
    "warning_texts",
]

NOT_VALIDATED: Final = "simulation of the heat flow, not compared with measured castings"
NOT_STORED: Final = "nothing is stored in the project"

_KINDS: Final[Mapping[str, str]] = {
    "casting": "casting",
    "riser": "risers",
    "gating": "gating system",
}
"""The kinds of metal by the value of ``MaterialCategory``."""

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

_KELVIN: Final = re.compile(r"\d K\b")

_INPUT_DIGITS: Final = 12
"""Significant digits of an input: enough to show it as it was entered, few enough to hide the
rounding of a unit conversion."""

_BYTES_PER_MB: Final = 1_000_000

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
        help="do not start a run that is estimated to need more memory, in MB (10^6 bytes)",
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


def run_solidify(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    """Run ``mrf solidify``; errors are raised as the exceptions ``cli.main`` reports."""
    if not args.yes and not args.estimate_only and not _can_ask(err):
        print(f"error: {_NO_TERMINAL}", file=err)
        return EXIT_USAGE
    try:
        from mrfoundry.app.solidification_input_file import (
            SolidificationInputFileError,
            missing_inputs,
            read_solidification_input_file,
        )
        from mrfoundry.solid import (
            NativeUpdateStep,
            ResultsFileError,
            save_solidification_result,
        )
    except ImportError as exc:
        raise ValueError(str(exc)) from exc  # reported like any other error, see cli.main()
    from mrfoundry.app.model_readers import build_reader_registry
    from mrfoundry.app.solidification_rows import (
        estimate_rows,
        solidification_rows,
        spacing_mm_texts,
    )
    from mrfoundry.mesh.errors import CellLimitError
    from mrfoundry.workflow import (
        MissingInputsError,
        RunLimits,
        RunRefusedError,
        prepare_solidification,
    )

    # The check and its text are the ones of cli._require_project_file (``cli`` imports this
    # module, so it cannot be imported from there).
    project, inputs_path = Path(args.project), Path(args.inputs)
    if not path_is_file(project):
        raise FileNotFoundError(f"project file not found: {project}")
    output = None if args.output is None else Path(args.output)
    if output is not None:
        _require_h5py()
        _require_replaceable("results", output, project, inputs_path, overwrite=args.force)
    limits = RunLimits(
        max_duration_s=None if args.max_minutes is None else min_to_s(args.max_minutes),
        max_memory_bytes=(
            None if args.max_memory_mb is None else max(1, int(args.max_memory_mb * _BYTES_PER_MB))
        ),
    )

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
        missing = missing_inputs(loaded, given, bodies.bodies, registry=registry, resolver=resolver)
        if missing:
            raise ValueError(_missing_text(missing, inputs_path, args))
        inputs = given.to_inputs(bodies.bodies)
    except SolidificationInputFileError as exc:
        raise ValueError(str(exc)) from exc

    try:
        prepared = prepare_solidification(
            loaded,
            inputs,
            registry=registry,
            resolver=resolver,
            limits=limits,
            update_step=partial(NativeUpdateStep, threads=args.threads),
            report_stage=lambda stage: print_progress(_stage_text(stage), err),
        )
    except MissingInputsError as exc:
        raise ValueError(_missing_text(exc.missing, inputs_path, args)) from exc
    except RunRefusedError as exc:
        raise ValueError(_in_megabytes(str(exc))) from exc
    except CellLimitError as exc:
        # The rest of its text is about an argument that the command does not have.
        reason = str(exc).split(";", 1)[0]
        raise ValueError(
            f"{reason}; give a larger spacing_m or a smaller sand_thickness_m in {inputs_path} "
            "(both are in meters)"
        ) from exc
    except (ValueError, ProfileResolutionError) as exc:
        text = _in_file_words(str(exc))
        if _KELVIN.search(text):  # degrees Celsius in the file are the usual reason
            text += " (temperatures in the input file are in K, not in degC)"
        raise ValueError(f"solidification run with {inputs_path}: {text}") from exc

    for line in [
        *input_lines(given),
        f"voxel size: {' x '.join(spacing_mm_texts(prepared.domain.domain))} mm",
        *estimate_lines(estimate_rows(prepared.estimate), may_end_earlier=given.stop_when_solid),
    ]:
        print(line, file=out)
    out.flush()  # before the question and the run, which can take hours
    if args.estimate_only:
        for text in bodies.warnings:
            print(f"warning: {text}", file=err)
        return EXIT_OK
    if not args.yes and not _confirmed(err):
        print("not started", file=out)
        return EXIT_ERROR

    run = _simulate(prepared, err)
    not_saved: Exception | None = None
    if output is not None:
        try:  # first: a closed stdout must not lose the result
            save_solidification_result(run.result, output)
        except (OSError, ValueError, MemoryError, ResultsFileError) as exc:
            not_saved = exc  # the summary of a long run is printed all the same
    warnings = tuple(dict.fromkeys([*bodies.warnings, *warning_texts(run)]))
    lines = [*solidification_lines(run, solidification_rows(run)), f"warnings: {len(warnings)}"]
    if output is not None and not_saved is None:
        lines.append(f"wrote {output}")
    for line in lines:
        print(line, file=out)
    for text in warnings:
        print(f"warning: {text}", file=err)
    if not_saved is not None:
        raise ValueError(f"the results file was not written: {not_saved}") from not_saved
    if output is not None:
        _print_warnings_not_in_file(run, warnings, err)
    if run.result.stopped_by_caller:
        out.flush()
        raise KeyboardInterrupt  # cli.main ends the program as for any other Ctrl-C
    return EXIT_OK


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


def _missing_text(missing: tuple[str, ...], inputs_path: Path, args: argparse.Namespace) -> str:
    materials = (
        "materials come from a foundry profile, given with --profile"
        if args.profile is None
        else f"material data belongs in the foundry profile {args.profile}"
    )
    head = f"inputs are missing in {inputs_path} (there are no defaults; {materials}):"
    return "\n".join([head, *(f"- {line}" for line in missing)])


def _in_megabytes(text: str) -> str:
    """The text of a refused run with its sizes in MB, as ``--max-memory-mb`` takes them."""
    return re.sub(
        r"(\d+) bytes",
        lambda found: f"{format_significant(int(found[1]) / _BYTES_PER_MB)} MB",
        text,
    )


def _in_file_words(text: str) -> str:
    """``text`` of the workflow with the kinds of the input file instead of its Python classes."""
    for name, kind in _CLASS_NAMES.items():
        text = re.sub(rf"\b{name}\b", kind, text)
    return text


# --- the run --------------------------------------------------------------------------------


def _simulate(prepared: PreparedSolidification, err: TextIO) -> SolidificationRun:
    line = _ProgressLine(err)
    with _stop_on_ctrl_c() as stop_requested:
        try:
            return prepared.run(
                report_stage=lambda stage: print_progress(_stage_text(stage), err),
                report_progress=line.show,
                stop_requested=stop_requested,
            )
        finally:
            line.end()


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


class _ProgressLine:
    """One line on a terminal that every report writes again."""

    def __init__(self, err: TextIO) -> None:
        self._err = err
        self._width = 0

    def show(self, progress: RunProgress) -> None:
        from mrfoundry.app.solidification_rows import progress_row

        row = progress_row(progress)
        text = (
            f"{row.time.seconds} s of at most {row.end.seconds} s simulated, "
            f"{row.solid_percent} % of the metal solid, at most {_time(row.remaining)} left "
            "(Ctrl-C stops)"
        )
        # The spaces cover the rest of a longer line before.
        self._write("\r" + text.ljust(self._width))
        self._width = len(text)

    def end(self) -> None:
        if self._width:
            self._write("\n")

    def _write(self, text: str) -> None:
        # A line that cannot be written is dropped, as cli_analysis.print_progress does.
        print_progress(text, self._err, end="")


def warning_texts(run: SolidificationRun) -> tuple[str, ...]:
    """The warnings of ``run`` in the words of the input file, each once.

    Two inputs can have the same warning, such as two temperatures of one draft profile.
    """
    return tuple(dict.fromkeys(_in_file_words(warning.message) for warning in run.warnings))


def _print_warnings_not_in_file(
    run: SolidificationRun, printed: tuple[str, ...], err: TextIO
) -> None:
    """Say how many of the ``printed`` warnings the results file does not hold (issue #2551)."""
    held = {_in_file_words(warning.message) for warning in run.result.warnings}
    lost = sum(text not in held for text in printed)
    if lost:
        print(
            f"note: warnings above that the results file does not hold: {lost} of {len(printed)}; "
            "keep this output with the file",
            file=err,
        )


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
    return f"{cell.seconds} s" + (f" ({cell.minutes} min)" if cell.minutes is not None else "")


def _shown(value: float) -> str:
    return format_significant(value, _INPUT_DIGITS)


def _source_keys(keys: tuple[str, ...]) -> str:
    # The text for no key is not a valid BibTeX key; "none" is one.
    return f"source keys: {', '.join(keys) or '(no key given)'}"


def _temperature(value_k: float) -> str:
    return f"{_shown(value_k)} K ({_shown(k_to_degc(value_k))} degC)"


def _given_temperature(value: SourcedValue | None) -> str:
    if value is None:
        return "not in the input file; the value of the foundry profile is used"
    return f"{_temperature(value.value)}, {_source_keys(tuple(value.source_keys))}"


def input_lines(given: SolidificationInputFile) -> list[str]:
    """The main inputs of the file, before the run, so that a wrong unit shows there."""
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
    assert given.end_time_s is not None  # the same
    lines = [
        f"input pour temperature: {_given_temperature(given.pour_temperature_k)}",
        f"input mold temperature: {_given_temperature(given.mold_temperature_k)}",
        f"input sand: {given.sand_material}, {sand}",
        f"input end time: {_shown(given.end_time_s)} s"
        + (", or when all metal is solid" if given.stop_when_solid else ""),
    ]
    for body in given.bodies:
        material = "" if body.material is None else f", {body.material}"
        top = ", open top" if body.open_top else ""
        lines.append(f"input body {body.name}: {body.role.value}{material}{top}, {body.path}")
    return lines


def estimate_lines(rows: EstimateRows, *, may_end_earlier: bool) -> list[str]:
    """The printed lines of an estimate."""
    most = "at most " if may_end_earlier else ""
    assert rows.duration is not None  # known for a run that was not refused
    return [
        f"estimate cells: {rows.cells}, {rows.metal_cells} of them metal",
        f"estimate memory: {rows.memory_mb} MB",
        f"estimate time steps: {most}{rows.time_steps} of {rows.time_step_s} s",
        f"estimate duration: {most}about {_time(rows.duration)} on this computer",
    ]


def solidification_lines(run: SolidificationRun, rows: SolidificationRows) -> list[str]:
    """The printed lines of a result, without its warnings and the voxel size."""
    inputs = run.provenance["inputs"]
    lines = [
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
    for kind in rows.kinds:
        name = _KINDS[kind.category.value]
        if kind.solid_after is not None:
            text = f"solid after {_time(kind.solid_after)}"
        else:
            text = f"{kind.unfinished_percent} % not solid at the end"
        lines.append(f"{name}: {text}, volume {kind.volume_cm3} cm3")
    if rows.last_place is not None:
        x, y, z = rows.last_place.position_mm
        lines.append(
            f"last place to freeze: x {x}, y {y}, z {z} mm, in the "
            f"{_KINDS[rows.last_place.category.value]}"
        )
    if rows.remelted_cells:
        lines.append(f"voxels that melted again after they were solid: {rows.remelted_cells}")
    return lines
