"""Summarize repeated EDT benchmark runs and compare them with a previous nightly.

Usage::

    uv run python tools/bench_compare.py RUN.json [RUN.json ...] --out summary.json \
        [--baseline previous/summary.json] [--markdown report.md]

Each ``RUN.json`` is the ``--out`` file of one ``tools/bench_edt.py`` run. The runs are
repetitions of the same benchmark; the tool reduces every case (label, grid path, voxel
size) to the median of its total time (grid + EDT) and records the spread across the
repetitions, so that the noise of the runner is measured before any threshold is trusted.

Comparison with a baseline (the summary of a previous nightly) is informational: a case
whose median time grew by more than ``REGRESSION_THRESHOLD`` is reported as a GitHub
``::warning::`` annotation and in the Markdown report, unless the growth is within the noise
measured by the runs themselves: it must also exceed the larger of the two summaries' spreads
(``(max - min) / median``). The tool never fails because of a
regression, and without ``--baseline`` it only reports that there is nothing to compare
with. No baseline value is stored in the repository.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

REGRESSION_THRESHOLD = 0.20
"""Relative growth of the median time that counts as a regression: PLAN section 5 (CI
workflows, row "nightly": "benchmark (alert on regression over 20 %)")."""

SUMMARY_VERSION = 1


def case_key(row: dict[str, Any]) -> str:
    """Stable identifier of a benchmark case: label, grid path and voxel size."""
    voxel = row.get("voxel_m")
    where = "auto" if voxel is None else f"{float(voxel) * 1000.0:g}mm"
    return f"{row['label']}/{row.get('path', 'fixed')}/{where}"


def read_run(path: Path) -> dict[str, float]:
    """Total time (s) per case of one ``bench_edt.py`` JSON file; failed cases are skipped."""
    data = json.loads(path.read_text(encoding="utf-8"))
    times: dict[str, float] = {}
    for row in data.get("cases", []):
        if "error" in row or "total_s" not in row:
            continue
        times[case_key(row)] = float(row["total_s"])
    return times


def summarize(runs: Sequence[dict[str, float]]) -> dict[str, Any]:
    """Median, minimum, maximum and relative spread of the total time per case.

    The spread is ``(max - min) / median`` over the repetitions of the case.
    """
    samples: dict[str, list[float]] = {}
    for run in runs:
        for key, value in run.items():
            samples.setdefault(key, []).append(value)
    cases: dict[str, Any] = {}
    for key in sorted(samples):
        values = samples[key]
        median = statistics.median(values)
        cases[key] = {
            "median_s": median,
            "min_s": min(values),
            "max_s": max(values),
            "spread": (max(values) - min(values)) / median if median > 0 else 0.0,
            "repetitions": len(values),
        }
    return {"version": SUMMARY_VERSION, "runs": len(runs), "cases": cases}


def compare(
    current: dict[str, Any], baseline: dict[str, Any], threshold: float = REGRESSION_THRESHOLD
) -> list[dict[str, Any]]:
    """Cases present in both summaries, with the relative change of the median time.

    ``regression`` is ``True`` when the median grew by more than ``threshold`` and also by
    more than the larger of the baseline's and the current spread (the runner's own noise,
    see :func:`summarize`; a missing spread counts as 0). Cases that exist in only one
    summary are left out.
    """
    rows: list[dict[str, Any]] = []
    base_cases = baseline.get("cases", {})
    for key, cur in sorted(current.get("cases", {}).items()):
        base = base_cases.get(key)
        if base is None or float(base["median_s"]) <= 0:
            continue
        change = float(cur["median_s"]) / float(base["median_s"]) - 1.0
        noise = max(float(base.get("spread", 0.0)), float(cur.get("spread", 0.0)))
        rows.append(
            {
                "case": key,
                "baseline_s": float(base["median_s"]),
                "current_s": float(cur["median_s"]),
                "change": change,
                "regression": change > threshold and change > noise,
            }
        )
    return rows


def markdown(summary: dict[str, Any], comparison: list[dict[str, Any]] | None) -> str:
    lines = [
        f"EDT benchmark, {summary['runs']} repetitions (total time = grid + EDT).",
        "",
        "| case | median s | min s | max s | spread |",
        "|---|---|---|---|---|",
    ]
    for key, c in summary["cases"].items():
        lines.append(
            f"| {key} | {c['median_s']:.3f} | {c['min_s']:.3f} | {c['max_s']:.3f} "
            f"| {c['spread'] * 100:.1f} % |"
        )
    lines.append("")
    if comparison is None:
        lines.append("No previous nightly benchmark found: nothing to compare with.")
    else:
        lines += [
            f"Comparison with the previous nightly (warning above {REGRESSION_THRESHOLD:.0%}):",
            "",
            "| case | previous s | current s | change | |",
            "|---|---|---|---|---|",
        ]
        for r in comparison:
            flag = "REGRESSION" if r["regression"] else ""
            lines.append(
                f"| {r['case']} | {r['baseline_s']:.3f} | {r['current_s']:.3f} "
                f"| {r['change'] * 100:+.1f} % | {flag} |"
            )
        if not comparison:
            lines.append("| (no common cases) | | | | |")
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0] if __doc__ else None)
    parser.add_argument("runs", nargs="+", type=Path, help="bench_edt.py JSON files")
    parser.add_argument("--out", type=Path, required=True, help="write the summary JSON here")
    parser.add_argument("--baseline", type=Path, help="summary JSON of a previous nightly")
    parser.add_argument("--markdown", type=Path, help="write the Markdown report here")
    args = parser.parse_args(argv)

    missing = [str(p) for p in args.runs if not p.is_file()]
    if missing:
        raise SystemExit(f"run file(s) not found: {', '.join(missing)}")
    summary = summarize([read_run(p) for p in args.runs])
    args.out.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")

    comparison: list[dict[str, Any]] | None = None
    if args.baseline is not None and args.baseline.is_file():
        baseline = json.loads(args.baseline.read_text(encoding="utf-8"))
        comparison = compare(summary, baseline)
        for r in comparison:
            if r["regression"]:
                print(
                    f"::warning title=EDT benchmark regression::{r['case']} took "
                    f"{r['current_s']:.3f} s against {r['baseline_s']:.3f} s "
                    f"({r['change'] * 100:+.1f} %, threshold {REGRESSION_THRESHOLD:.0%})"
                )
    report = markdown(summary, comparison)
    print(report)
    if args.markdown is not None:
        args.markdown.write_text(report, encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
