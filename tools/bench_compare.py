"""Summarize repeated benchmark runs and compare them with a previous nightly.

Usage::

    uv run python tools/bench_compare.py RUN.json [RUN.json ...] --out summary.json \
        [--kind {auto,edt,hot-spots}] [--baseline previous/summary.json] [--markdown report.md]

Each ``RUN.json`` is the ``--out`` file of one ``tools/bench_edt.py`` run (kind ``edt``) or of
one ``tools/bench_hot_spots.py`` run (kind ``hot-spots``); ``--kind auto`` (the default) tells
them apart by the JSON layout (an object with ``cases`` against a list of case results). The
runs are repetitions of the same benchmark; the tool reduces every case to the median of its
total time and records the spread across the repetitions, so that the noise of the runner is
measured before any threshold is trusted. An EDT case is identified by label, grid path and
voxel size (time = grid + EDT); a hot-spots case by shape and target voxel count (time = the
median ``total_s`` of the run's repetitions; cases whose status is not ``ok`` are skipped,
and a baseline case that is then missing from the
current run is reported as a ``::warning::``). A case that is ok in only some of the runs is
compared from fewer samples and is reported as a ``::warning::`` too (both kinds). The step
(``--step``) is part of a hot-spots key unless it is the default ``zones``.

Comparison with a baseline (the summary of a previous nightly) is informational: a case
whose median time grew by more than ``REGRESSION_THRESHOLD`` is reported as a GitHub
``::warning::`` annotation and in the Markdown report, unless the growth is within the noise
measured by the runs themselves: it must also exceed the larger of the two summaries' spreads
(``(max - min) / median``). The tool never fails because of a
regression, and without ``--baseline`` it only reports that there is nothing to compare
with. A baseline that cannot be read (corrupt or truncated download, not a summary) is
reported as a ``::warning::`` and treated as no baseline. A run file that cannot be read, or
that is not of the kind given by ``--kind``, stops the tool with a one-line error instead of a
traceback. No baseline value is stored in the repository.
"""

from __future__ import annotations

import argparse
import json
import math
import statistics
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

REGRESSION_THRESHOLD = 0.20
"""Relative growth of the median time that counts as a regression: PLAN section 5 (CI
workflows, row "nightly": "benchmark (alert on regression over 20 %)"; docs/PLAN.md line 153
of the internal plan repository)."""

SUMMARY_VERSION = 1
"""The summary layout is the same for every kind (``{version, runs, cases}``), so the version
did not change when the ``hot-spots`` kind was added."""

KINDS = ("edt", "hot-spots")
KIND_TITLES = {"edt": "EDT", "hot-spots": "Hot-spots"}


def case_key(row: dict[str, Any]) -> str:
    """Stable identifier of a benchmark case: label, grid path and voxel size."""
    voxel = row.get("voxel_m")
    where = "auto" if voxel is None else f"{float(voxel) * 1000.0:g}mm"
    return f"{row['label']}/{row.get('path', 'fixed')}/{where}"


def hot_spots_case_key(result: dict[str, Any]) -> str:
    """Stable identifier of a ``bench_hot_spots.py`` case: shape, target voxel count and step.

    The target is written exactly (``.17g``: 1.5e6 is ``1500000``, 2e6 ``2000000``). A format
    with fewer digits (``.0e``) merged 1.5e6, 2e6 and 2.5e6 into one key. The step
    (``--step``) is appended for every step except the default ``zones``, so that runs of
    different steps on the same shape and size are not mistaken for one case, while the keys of
    ``zones`` runs (the nightly ones, and files written before ``step`` was recorded) stay
    unchanged and still match a previous nightly's summary.
    """
    key = f"{result['shape']}/{float(result['target_voxels']):.17g}vox"
    step = result.get("step", "zones")
    return key if step == "zones" else f"{key}/{step}"


def detect_kind(data: Any, source: str = "benchmark JSON") -> str:
    """``edt`` for the ``bench_edt.py`` object, ``hot-spots`` for the list of case results."""
    if isinstance(data, dict) and "cases" in data:
        return "edt"
    if isinstance(data, list):
        return "hot-spots"
    raise SystemExit(
        f"{source}: unrecognized benchmark JSON: expected an object with 'cases' or a list"
    )


def _one_line(exc: BaseException) -> str:
    return " ".join(str(exc).split()) or type(exc).__name__


def seconds(value: Any) -> float:
    """``value`` as a finite number of seconds; booleans, NaN and infinities are refused.

    A NaN time would never be flagged as a regression and would be written to the summary
    (the next nightly's baseline) as the non-standard JSON token ``NaN``.
    """
    if isinstance(value, bool):
        raise TypeError(f"time {value!r} is not a number")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"time {value!r} is not finite")
    return result


def load_json(path: Path) -> Any:
    """Parsed JSON of ``path``; a file that cannot be read or parsed is a one-line error."""
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise SystemExit(f"{path}: cannot read benchmark JSON: {_one_line(exc)}") from None


def load_baseline(path: Path) -> tuple[dict[str, Any] | None, str]:
    """The baseline summary at ``path`` and ``""``, or ``None`` and why it cannot be used.

    A usable baseline is an object whose ``cases`` map every case to an object with a numeric
    ``median_s`` (and a numeric ``spread`` if present), as :func:`summarize` writes it.
    """
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError, RecursionError) as exc:
        return None, _one_line(exc)
    cases = data.get("cases") if isinstance(data, dict) else None
    if not isinstance(cases, dict):
        return None, "not a benchmark summary (no 'cases' object)"
    for key, case in cases.items():
        try:
            seconds(case["median_s"])
            seconds(case.get("spread", 0.0))
        except (AttributeError, KeyError, TypeError, ValueError):
            return None, f"case {key!r} has no finite numeric 'median_s' or 'spread'"
    return data, ""


def _read_hot_spots(data: list[dict[str, Any]]) -> dict[str, float]:
    times: dict[str, float] = {}
    for entry in data:
        result = entry.get("result", {})
        if result.get("status") != "ok":
            continue
        total = entry.get("summary", {}).get("median_total_s")
        if total is None:
            reps = [seconds(r["total_s"]) for r in result.get("reps", [])]
            if not reps:
                continue
            total = statistics.median(reps)
        key = hot_spots_case_key(result)
        if key in times:
            raise ValueError(f"duplicate benchmark case {key!r} in one file")
        times[key] = seconds(total)
    return times


def _read_edt(data: dict[str, Any]) -> dict[str, float]:
    times: dict[str, float] = {}
    for row in data.get("cases", []):
        if not isinstance(row, dict):
            raise TypeError(f"case {row!r} is not an object")
        if "error" in row or "total_s" not in row:
            continue
        times[case_key(row)] = seconds(row["total_s"])
    return times


def read_run(path: Path, kind: str = "auto") -> dict[str, float]:
    """Total time (s) per case of one benchmark JSON file; failed cases are skipped.

    A file that cannot be parsed, is not of ``kind`` or has malformed cases stops the tool
    with a one-line error naming the file.
    """
    data = load_json(path)
    actual = detect_kind(data, str(path))
    if kind == "auto":
        kind = actual
    elif actual != kind:
        raise SystemExit(f"{path}: --kind {kind} does not match this {actual} benchmark file")
    try:
        return _read_hot_spots(data) if kind == "hot-spots" else _read_edt(data)
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        raise SystemExit(
            f"{path}: malformed {kind} benchmark file: {type(exc).__name__}: {_one_line(exc)}"
        ) from None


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


def missing_cases(current: dict[str, Any], baseline: dict[str, Any]) -> list[str]:
    """Cases of the baseline summary that the current summary does not have.

    Summaries hold only cases that ended ``ok``, so a case that was killed at the memory
    limit, crashed or was skipped in the current run is absent here although the previous
    nightly measured it. :func:`compare` leaves such a case out, so it is reported separately.
    """
    have = current.get("cases", {})
    return sorted(key for key in baseline.get("cases", {}) if key not in have)


def partial_cases(summary: dict[str, Any]) -> list[tuple[str, int, int]]:
    """Cases measured in fewer runs than the summary has: ``(key, repetitions, runs)``.

    A case that was not ok in some of the runs (failed, killed at the memory limit, skipped) is
    absent from those runs' results, so its median and spread come from fewer samples; with one
    sample the spread is 0 and the noise rule of :func:`compare` is blind for that case.
    """
    runs = int(summary.get("runs", 0))
    return [
        (key, int(c["repetitions"]), runs)
        for key, c in summary.get("cases", {}).items()
        if int(c.get("repetitions", runs)) < runs
    ]


def markdown(
    summary: dict[str, Any],
    comparison: list[dict[str, Any]] | None,
    kind: str = "edt",
    missing: Sequence[str] = (),
    baseline_unreadable: bool = False,
) -> str:
    what = "(total time = grid + EDT)" if kind == "edt" else "(median total time per run)"
    lines = [
        f"{KIND_TITLES[kind]} benchmark, {summary['runs']} repetitions {what}.",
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
    partial = partial_cases(summary)
    if partial:
        lines += [
            "Cases measured in fewer runs than the others (not ok in the rest; the median and "
            "spread come from fewer samples): "
            + ", ".join(f"{key} ({n} of {runs})" for key, n, runs in partial)
            + ". See the benchmark log.",
            "",
        ]
    if comparison is None:
        if baseline_unreadable:
            lines.append(
                "The previous nightly benchmark summary could not be read (see the warning): "
                "nothing to compare with."
            )
        else:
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
        if missing:
            lines += [
                "",
                "Cases measured ok in the previous nightly but not ok (or absent) now: "
                + ", ".join(missing)
                + ". See the benchmark log.",
            ]
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0] if __doc__ else None)
    parser.add_argument(
        "runs", nargs="+", type=Path, help="bench_edt.py or bench_hot_spots.py JSON files"
    )
    parser.add_argument("--kind", choices=("auto", *KINDS), default="auto", help="input format")
    parser.add_argument("--out", type=Path, required=True, help="write the summary JSON here")
    parser.add_argument("--baseline", type=Path, help="summary JSON of a previous nightly")
    parser.add_argument("--markdown", type=Path, help="write the Markdown report here")
    args = parser.parse_args(argv)

    missing = [str(p) for p in args.runs if not p.is_file()]
    if missing:
        raise SystemExit(f"run file(s) not found: {', '.join(missing)}")
    kind = args.kind
    if kind == "auto":
        kinds = {detect_kind(load_json(p), str(p)) for p in args.runs}
        if len(kinds) != 1:
            raise SystemExit("run files mix benchmark kinds; pass --kind or separate them")
        kind = kinds.pop()
    summary = summarize([read_run(p, kind) for p in args.runs])
    args.out.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")

    for key, n, total in partial_cases(summary):
        print(
            f"::warning title={KIND_TITLES[kind]} benchmark case partial::{key} was ok in only "
            f"{n} of {total} runs; its median and spread come from fewer samples"
        )
    comparison: list[dict[str, Any]] | None = None
    absent: list[str] = []
    baseline: dict[str, Any] | None = None
    baseline_unreadable = False
    if args.baseline is not None and args.baseline.is_file():
        baseline, reason = load_baseline(args.baseline)
        if baseline is None:
            baseline_unreadable = True
            print(
                f"::warning title={KIND_TITLES[kind]} benchmark baseline unreadable::"
                f"{args.baseline}: {reason}; it is treated as no baseline"
            )
    if baseline is not None:
        comparison = compare(summary, baseline)
        for r in comparison:
            if r["regression"]:
                print(
                    f"::warning title={KIND_TITLES[kind]} benchmark regression::{r['case']} took "
                    f"{r['current_s']:.3f} s against {r['baseline_s']:.3f} s "
                    f"({r['change'] * 100:+.1f} %, threshold {REGRESSION_THRESHOLD:.0%})"
                )
        if kind == "hot-spots":
            absent = missing_cases(summary, baseline)
            for key in absent:
                print(
                    f"::warning title={KIND_TITLES[kind]} benchmark case missing::{key} ended ok "
                    "in the previous nightly but is missing or not ok in this run (killed at "
                    "the memory limit, crashed or skipped); it is not compared"
                )
    report = markdown(summary, comparison, kind, absent, baseline_unreadable)
    print(report)
    if args.markdown is not None:
        args.markdown.write_text(report, encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
