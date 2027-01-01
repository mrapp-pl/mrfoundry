"""Hot-spot convergence report h vs h/2 on the T0 solids (nightly, PLAN section 5).

Usage::

    uv run python tools/hot_spot_convergence_report.py [--t0-solids cube plate ...]
        [--voxel-mm 5] [--t0-size-mm 100] [--t0-wall-mm 20] [--threads 1]
        [--out hot-spots.json]

For every T0 solid the tool runs ``mrfoundry.analysis.hot_spot_convergence`` at the voxel
spacing h (``--voxel-mm``) and h/2 (ADR 0011, "To verify": convergence of the number and
the positions of the hot spots) and prints Markdown tables: the hot-spot counts, the
matched, unmatched and position-converged hot spots, the largest position shift, the
largest offset of a coarse position from the fine position region and its limit, and the
warnings of the function (rule 11). A pair counts as position-converged when its offset is
within the limit, not when the shift is small, so a shift larger than h can still be
"converged"; the two offset columns show why. ``--out`` writes the full provenance as JSON in
SI units.

The report states numbers and warnings only. It has **no pass/fail threshold**: the
repository defines no criterion for "converged" for the hot-spot set (the function's own
``agrees`` flag is shown, not enforced). TODO(source): a threshold needs a number from the
people who own the acceptance criteria (see ``docs/measurements/hot-spots.md``, "Not
measured"); until then the exit status is 0 whenever the study ran.

The tool exits with a one-line error and prints no table when the study cannot run, for
example when the grid at h/2 is not finer than the one at h (a voxel spacing larger than
the solid). The folder of ``--out`` is checked before any study runs, as in
``tools/convergence_report.py``: a missing folder, a folder that is not a directory, or an
``--out`` that is a directory ends with exit code 2 and a usage message.

The ``h [mm]`` and ``h/2 [mm]`` columns show the largest voxel edge of each grid
(``max_spacing_m``), as ``tools/convergence_report.py`` does: the grid layout can shorten
the spacing per axis, so one axis alone is not h.

Lengths below one picometer (``LENGTH_ZERO_BELOW_M``) are printed as 0.

The T0 solids and their symmetric grid placement are those of ``tools/convergence_report.py``.
Lengths are shown in millimeters; the conversion happens only on output (rule 1).
"""

from __future__ import annotations

import argparse
import importlib
import math
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

from mrfoundry.core.units import LENGTH_ZERO_BELOW_M, display_zero, m_to_mm, mm_to_m

# The sibling tool is not a package; it is found through the script directory above.
_CONVERGENCE_REPORT = importlib.import_module("convergence_report")
DEFAULT_T0_SIZE_MM: float = _CONVERGENCE_REPORT.DEFAULT_T0_SIZE_MM
DEFAULT_T0_WALL_MM: float = _CONVERGENCE_REPORT.DEFAULT_T0_WALL_MM
DEFAULT_VOXEL_MM: float = _CONVERGENCE_REPORT.DEFAULT_VOXEL_MM
T0_SOLIDS: tuple[str, ...] = _CONVERGENCE_REPORT.T0_SOLIDS
t0_cases = _CONVERGENCE_REPORT.t0_cases
out_path_error = _CONVERGENCE_REPORT.out_path_error
write_out = _CONVERGENCE_REPORT.write_out


def _mm(value: float | None) -> str:
    """A length in meters as millimeters (``.4g``); ``-`` for None.

    A length below ``LENGTH_ZERO_BELOW_M`` (one picometer) is printed as 0: it is a float
    residue (for example ``2.4e-14`` mm of a shift between two grids that agree), not a
    length. This is the display threshold of the report, the same as in the app tables.
    """
    return "-" if value is None else f"{m_to_mm(display_zero(value, LENGTH_ZERO_BELOW_M)):.4g}"


def format_report(results: Sequence[tuple[str, Any]]) -> str:
    """Markdown tables of the hot-spot convergence results."""
    summary = [
        "### Hot spots at h and h/2",
        "",
        "| case | h [mm] | h/2 [mm] | hot spots at h | hot spots at h/2 | matched "
        "| unmatched at h | unmatched at h/2 | max shift [mm] | max offset [mm] "
        "| offset limit [mm] | positions converged | agrees | warnings |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    warning_lines: list[str] = []
    for label, result in results:
        cmp = result.comparison
        study = result.study
        # The limit is the same for every pair of one study (half the sum of the diagonals).
        max_offset = max((m.offset_m for m in cmp.matches), default=None)
        offset_limit = max((m.offset_limit_m for m in cmp.matches), default=None)
        converged = sum(1 for m in cmp.matches if m.position_converged)
        summary.append(
            f"| {label} | {_mm(study.coarse.grid.max_spacing_m)} "
            f"| {_mm(study.fine.grid.max_spacing_m)} | {cmp.coarse_count} | {cmp.fine_count} "
            f"| {len(cmp.matches)} | {len(cmp.unmatched_coarse)} | {len(cmp.unmatched_fine)} "
            f"| {_mm(cmp.max_shift_m)} | {_mm(max_offset)} | {_mm(offset_limit)} "
            f"| {converged} of {len(cmp.matches)} "
            f"| {'yes' if cmp.agrees else '**no**'} | {len(result.warnings)} |"
        )
        warning_lines.extend(f"- {label}: {w.message}" for w in result.warnings)
    lines = summary
    if warning_lines:
        lines += ["", "### Warnings", "", *warning_lines]
    return "\n".join(lines)


def _positive(text: str) -> float:
    value = float(text)
    if not (math.isfinite(value) and value > 0.0):
        raise argparse.ArgumentTypeError(f"must be positive and finite, got {text!r}")
    return value


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="hot_spot_convergence_report",
        description="Hot-spot convergence h vs h/2 on the T0 solids (Markdown tables).",
    )
    parser.add_argument(
        "--t0-solids", nargs="+", choices=T0_SOLIDS, default=list(T0_SOLIDS), metavar="NAME"
    )
    parser.add_argument("--t0-size-mm", type=_positive, default=DEFAULT_T0_SIZE_MM)
    parser.add_argument("--t0-wall-mm", type=_positive, default=DEFAULT_T0_WALL_MM)
    parser.add_argument("--voxel-mm", type=_positive, default=DEFAULT_VOXEL_MM, help="spacing h")
    parser.add_argument(
        "--threads",
        type=int,
        default=1,
        help="threads for the exact distance to the surface; the edt package always runs on one",
    )
    parser.add_argument("--out", type=Path, help="write the provenance of all studies as JSON")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    from mrfoundry.analysis.hot_spot_convergence import hot_spot_convergence

    parser = build_parser()
    args = parser.parse_args(argv)
    if args.out is not None and (out_error := out_path_error(args.out)) is not None:
        parser.error(f"argument --out: {out_error}")
    if args.threads < 1:
        raise SystemExit("--threads must be at least 1")
    try:
        cases = t0_cases(args.t0_solids, mm_to_m(args.t0_size_mm), mm_to_m(args.t0_wall_mm))
    except ValueError as error:
        raise SystemExit(str(error)) from error

    results = []
    for case in cases:
        print(f"running {case.label} at {args.voxel_mm:g} mm ...", file=sys.stderr)
        try:
            result = hot_spot_convergence(
                case.mesh,
                mm_to_m(args.voxel_mm),
                alignment=case.alignment,
                parallel=args.threads,
            )
        except ValueError as error:
            # Raised before any table is printed, e.g. when the grid at h/2 is not finer
            # than the grid at h; the message of the library is one line.
            raise SystemExit(f"{case.label}: {error}") from error
        results.append((case.label, result))

    print(f"## Hot-spot convergence h vs h/2 (h = {args.voxel_mm:g} mm requested)\n")
    print(format_report(results))

    if args.out is not None:
        record: list[dict[str, Any]] = [
            {"case": label, "convergence": result.to_provenance()} for label, result in results
        ]
        write_out(args.out, record)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
