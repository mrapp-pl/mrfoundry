"""Summarize repeated benchmark runs and compare them with a previous nightly.

Usage::

    uv run python tools/bench_compare.py RUN.json [RUN.json ...] --out summary.json \
        [--kind {auto,edt,hot-spots}] [--baseline previous/summary.json] [--markdown report.md]

Each ``RUN.json`` is the ``--out`` file of one ``tools/bench_edt.py`` run (kind ``edt``) or of
one ``tools/bench_hot_spots.py`` run (kind ``hot-spots``); ``--kind auto`` (the default) tells
them apart by the JSON layout (an object with ``cases`` against a list of case results). The
runs are repetitions of the same benchmark; the tool reduces every case to the median of its
total time and records the spread across the repetitions. All repetitions use one runner, so the
spread is the noise within that runner; it cannot show the difference between two runners. The
summary and the report therefore name the CPU model (``cpu_model``) of the machine this tool runs
on, so run it on the machine that ran the benchmark, as the nightly does. The model comes from
``/proc/cpuinfo``; where that file does not give one it is ``null``, and the report says that it
is unknown. An EDT case is identified by label, grid path and
voxel size (time = grid + EDT); a hot-spots case by shape and target voxel count (time = the
median ``total_s`` of the run's repetitions; cases whose status is not ``ok`` are failures).
The step (``--step``) is part of a hot-spots key unless it is the default ``zones``.

Cases that did not end ok never reach the summary, so they are reported as ``::warning::``
annotations and in the Markdown report: a case that failed in any run, with why (an EDT case
with an ``error``: crashed, killed at the memory limit, unreadable model; a hot-spots case whose
``status`` is ``aborted`` or ``failed``, with its ``detail``; a case of either kind without a
total time); a case that is ok in only some of the runs (it is compared from fewer samples);
and a baseline case that is missing or not ok in the current runs. A set of
runs in which no case ended ok at all is reported the same way and is the one condition that
makes the tool exit with status 1 (after writing the summary and the report; the nightly
appends the report to the job summary before it fails the step): it means the benchmark itself
is broken, and a failed nightly is not used as the next night's baseline, so the empty summary
does not replace the last good one.

Comparison with a baseline (the summary of a previous nightly) is informational: a case
whose median time grew by more than ``REGRESSION_THRESHOLD`` is reported as a GitHub
``::warning::`` annotation and in the Markdown report, unless the growth is within the noise
measured by the runs themselves: it must also exceed the larger of the two summaries' spreads
(``(max - min) / median``). The report names the CPU of both runs. When they differ, or one is
unknown (for example a baseline written before ``cpu_model`` was recorded), the growth is still
reported, with the note that it may come from the runner. The tool never fails because of a
regression, and without ``--baseline`` it only reports that there is nothing to compare
with. A baseline that cannot be read (corrupt or truncated download, not a summary) is
reported as a ``::warning::`` and treated as no baseline. A run file that cannot be read, or
that is not of the kind given by ``--kind``, stops the tool with a one-line error instead of a
traceback. No baseline value is stored in the repository.

The output paths and the baseline are checked before any run file is read: an ``--out`` or
``--markdown`` whose folder is missing or is not a folder, or that is itself a directory, and a
``--baseline`` that does not exist, stop the tool with exit code 2 and a one-line message, as in
the other benchmark tools. A mistyped ``--baseline`` is therefore not mistaken for a first run;
the nightly passes ``--baseline`` only when the previous summary was downloaded. A baseline
that exists but cannot be read stays a warning, as described above.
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
"""The summary layout is the same for every kind (``{version, runs, cpu_model, cases}``), so the
version did not change when the ``hot-spots`` kind was added. The optional ``cpu_model`` did not
change it either: a summary without it is still read, and its CPU is unknown."""

CPUINFO = Path("/proc/cpuinfo")
"""Where Linux names the CPU model (the nightly runs on Linux)."""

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
    return _flat(str(exc)) or type(exc).__name__


def _flat(text: str) -> str:
    """``text`` with every run of whitespace (newlines included) turned into one space."""
    return " ".join(text.split())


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


def read_cpu_model(cpuinfo: Path = CPUINFO) -> str | None:
    """CPU model of this machine (first ``model name`` of ``cpuinfo``), ``None`` if unknown.

    The file does not exist outside Linux and has no ``model name`` on some architectures.
    """
    try:
        text = cpuinfo.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    for line in text.splitlines():
        name, _, value = line.partition(":")
        if name.strip() == "model name" and value.strip():
            return _known_cpu(value)
    return None


def _known_cpu(value: Any) -> str | None:
    """``value`` as a CPU model on one line; ``None`` if not a text, empty or ``unknown``.

    ``unknown`` is not a model: two runs that both say it need not share a CPU.
    """
    text = _flat(value) if isinstance(value, str) else ""
    return text if text and text.casefold() != "unknown" else None


def summary_cpu_model(summary: dict[str, Any]) -> str | None:
    """CPU model recorded in ``summary``; ``None`` if it is absent or unknown."""
    return _known_cpu(summary.get("cpu_model"))


def runner_note(current_cpu: str | None, baseline_cpu: str | None) -> str:
    """Why a growth may come from the runner, or ``""`` when both runs name the same CPU.

    The same model does not rule the runner out (two machines with it can differ in load or
    clock speed); there is only no sign of a difference to report.
    """
    if current_cpu is None or baseline_cpu is None:
        return "the CPU of at least one run is unknown, so a growth may come from the runner"
    if current_cpu != baseline_cpu:
        return "the CPUs differ, so a growth may come from the runner"
    return ""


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


def _hot_spots_failure(result: dict[str, Any]) -> str:
    """``status: detail`` of a hot-spots result that is not ok (``status`` alone without detail).

    ``bench_hot_spots.py`` writes ``aborted`` (with the memory limit it passed) or
    ``failed`` (with the child's exit code) as ``status`` and the reason as ``detail``.
    """
    status = _flat(str(result.get("status") or "")) or "no status"
    detail = _flat(str(result.get("detail") or ""))
    return f"{status}: {detail}" if detail else status


def _read_hot_spots(
    data: list[dict[str, Any]], failures: dict[str, str] | None = None
) -> dict[str, float]:
    times: dict[str, float] = {}
    seen: set[str] = set()
    for entry in data:
        result = entry.get("result", {})
        key = hot_spots_case_key(result)
        if key in seen:
            raise ValueError(f"duplicate benchmark case {key!r} in one file")
        seen.add(key)
        failure = ""
        total = None
        if result.get("status") != "ok":
            failure = _hot_spots_failure(result)
        else:
            total = entry.get("summary", {}).get("median_total_s")
            if total is None:
                reps = [seconds(r["total_s"]) for r in result.get("reps", [])]
                if reps:
                    total = statistics.median(reps)
                else:
                    failure = "no total time"
        if failure:
            if failures is not None:
                failures[key] = failure
            continue
        times[key] = seconds(total)
    return times


def _read_edt(data: dict[str, Any], failures: dict[str, str] | None = None) -> dict[str, float]:
    times: dict[str, float] = {}
    seen: set[str] = set()
    for row in data.get("cases", []):
        if not isinstance(row, dict):
            raise TypeError(f"case {row!r} is not an object")
        key = case_key(row)
        if key in seen:
            raise ValueError(f"duplicate benchmark case {key!r} in one file")
        seen.add(key)
        if "error" in row or "total_s" not in row:
            if failures is not None:
                failures[key] = _flat(str(row.get("error") or "")) or "no total time"
            continue
        times[key] = seconds(row["total_s"])
    return times


def read_run(path: Path, kind: str = "auto") -> dict[str, float]:
    """Total time (s) per case of one benchmark JSON file; failed cases are skipped.

    A file that cannot be parsed, is not of ``kind``, has malformed cases or has two cases with
    one case key (for example two ``bench_edt.py`` meshes with the same file name) stops the
    tool with a one-line error naming the file.
    """
    return read_run_and_failures(path, kind)[0]


def read_run_and_failures(
    path: Path, kind: str = "auto"
) -> tuple[dict[str, float], dict[str, str]]:
    """:func:`read_run` and the failed cases of the file: case key to its one-line error.

    The error of an ``edt`` case is the ``error`` of its ``bench_edt.py`` row; that of a
    ``hot-spots`` case whose ``status`` is not ``ok`` is ``status: detail`` of its
    ``bench_hot_spots.py`` result (for example ``aborted: memory ... passed the limit ...``).
    A case of either kind that has no total time fails with ``no total time``.
    """
    data = load_json(path)
    actual = detect_kind(data, str(path))
    if kind == "auto":
        kind = actual
    elif actual != kind:
        raise SystemExit(f"{path}: --kind {kind} does not match this {actual} benchmark file")
    failures: dict[str, str] = {}
    try:
        if kind == "hot-spots":
            return _read_hot_spots(data, failures), failures
        return _read_edt(data, failures), failures
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        raise SystemExit(
            f"{path}: malformed {kind} benchmark file: {type(exc).__name__}: {_one_line(exc)}"
        ) from None


def summarize(runs: Sequence[dict[str, float]], cpu_model: str | None = None) -> dict[str, Any]:
    """Median, minimum, maximum and relative spread of the total time per case.

    The spread is ``(max - min) / median`` over the repetitions of the case. ``cpu_model`` is
    the CPU the runs were measured on (``None``: unknown).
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
    return {
        "version": SUMMARY_VERSION,
        "runs": len(runs),
        "cpu_model": cpu_model,
        "cases": cases,
    }


def compare(
    current: dict[str, Any], baseline: dict[str, Any], threshold: float = REGRESSION_THRESHOLD
) -> list[dict[str, Any]]:
    """Cases present in both summaries, with the relative change of the median time.

    ``regression`` is ``True`` when the median grew by more than ``threshold`` and also by
    more than the larger of the baseline's and the current spread (the noise within
    one runner, see :func:`summarize`; a missing spread counts as 0). Cases that exist in only one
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


def failed_cases(failures: Sequence[dict[str, str]]) -> list[tuple[str, int, str]]:
    """Cases that failed in any run: ``(key, number of runs it failed in, first error)``.

    ``failures`` holds one mapping per run, as :func:`read_run_and_failures` returns it.
    """
    counts: dict[str, int] = {}
    first: dict[str, str] = {}
    for run in failures:
        for key, error in run.items():
            counts[key] = counts.get(key, 0) + 1
            first.setdefault(key, error)
    return [(key, counts[key], first[key]) for key in sorted(counts)]


def _annotation(text: str) -> str:
    """``text`` on one line, with ``%`` escaped for a GitHub workflow command."""
    return _flat(text).replace("%", "%25")


def markdown(
    summary: dict[str, Any],
    comparison: list[dict[str, Any]] | None,
    kind: str = "edt",
    missing: Sequence[str] = (),
    baseline_unreadable: bool = False,
    failed: Sequence[tuple[str, int, str]] = (),
    baseline_cpu: str | None = None,
) -> str:
    """The Markdown report; ``baseline_cpu`` is the baseline's CPU model (``None``: unknown)."""
    current_cpu = summary_cpu_model(summary)
    what = "(total time = grid + EDT)" if kind == "edt" else "(median total time per run)"
    lines = [
        f"{KIND_TITLES[kind]} benchmark, {summary['runs']} repetitions {what}.",
        "",
        f"CPU of this run: {current_cpu or 'unknown'}.",
        "",
        "| case | median s | min s | max s | spread |",
        "|---|---|---|---|---|",
    ]
    for key, c in summary["cases"].items():
        lines.append(
            f"| {key} | {c['median_s']:.3f} | {c['min_s']:.3f} | {c['max_s']:.3f} "
            f"| {c['spread'] * 100:.1f} % |"
        )
    if not summary["cases"]:
        lines.append("| (no case ended ok) | | | | |")
    lines.append("")
    if not summary["cases"]:
        lines += [
            f"No case ended ok in any of the {summary['runs']} runs: the benchmark is broken "
            "(see the failed cases and the benchmark log).",
            "",
        ]
    if failed:
        lines += [
            "Failed cases (not ok, left out of the summary): "
            + ", ".join(
                f"{key} ({n} of {summary['runs']} runs: {error})" for key, n, error in failed
            )
            + ".",
            "",
        ]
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
        note = runner_note(current_cpu, baseline_cpu)
        lines += [
            f"Comparison with the previous nightly (warning above {REGRESSION_THRESHOLD:.0%}):",
            "",
            f"CPU of the previous nightly: {baseline_cpu or 'unknown'}; "
            f"of this run: {current_cpu or 'unknown'}"
            + (f" ({note})." if note else " (same model)."),
            "",
            "| case | previous s | current s | change | |",
            "|---|---|---|---|---|",
        ]
        for r in comparison:
            flag = ""
            if r["regression"]:
                flag = "REGRESSION (may come from the runner)" if note else "REGRESSION"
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
    for option, path in (("--out", args.out), ("--markdown", args.markdown)):
        if path is None:
            continue
        folder = path.parent
        if not folder.exists():
            parser.error(f"argument {option}: folder '{folder}' does not exist")
        if not folder.is_dir():
            parser.error(f"argument {option}: '{folder}' is not a directory")
        if path.is_dir():
            parser.error(f"argument {option}: '{path}' is a directory, not a file")
    if args.baseline is not None and not args.baseline.exists():
        parser.error(f"argument --baseline: '{args.baseline}' does not exist")

    missing = [str(p) for p in args.runs if not p.is_file()]
    if missing:
        raise SystemExit(f"run file(s) not found: {', '.join(missing)}")
    kind = args.kind
    if kind == "auto":
        kinds = {detect_kind(load_json(p), str(p)) for p in args.runs}
        if len(kinds) != 1:
            raise SystemExit("run files mix benchmark kinds; pass --kind or separate them")
        kind = kinds.pop()
    read = [read_run_and_failures(p, kind) for p in args.runs]
    summary = summarize([times for times, _ in read], read_cpu_model())
    failed = failed_cases([failures for _, failures in read])
    args.out.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")

    title = KIND_TITLES[kind]
    for key, n, error in failed:
        print(
            f"::warning title={title} benchmark case failed::{_annotation(key)} failed in {n} of "
            f"{summary['runs']} runs ({_annotation(error)}); it is left out of the summary"
        )
    no_ok_case = not summary["cases"]
    if no_ok_case:
        print(
            f"::warning title={title} benchmark has no ok case::no case ended ok in any of the "
            f"{summary['runs']} runs; the benchmark is broken and the tool exits with status 1"
        )

    for key, n, total in partial_cases(summary):
        print(
            f"::warning title={KIND_TITLES[kind]} benchmark case partial::{key} was ok in only "
            f"{n} of {total} runs; its median and spread come from fewer samples"
        )
    comparison: list[dict[str, Any]] | None = None
    absent: list[str] = []
    baseline: dict[str, Any] | None = None
    baseline_cpu: str | None = None
    baseline_unreadable = False
    if args.baseline is not None:
        baseline, reason = load_baseline(args.baseline)
        if baseline is None:
            baseline_unreadable = True
            print(
                f"::warning title={KIND_TITLES[kind]} benchmark baseline unreadable::"
                f"{args.baseline}: {reason}; it is treated as no baseline"
            )
    if baseline is not None:
        comparison = compare(summary, baseline)
        current_cpu = summary_cpu_model(summary)
        baseline_cpu = summary_cpu_model(baseline)
        cpus = f"CPU {current_cpu or 'unknown'} against {baseline_cpu or 'unknown'}"
        note = runner_note(current_cpu, baseline_cpu)
        cpu_text = _annotation(f"{cpus}: {note}" if note else f"{cpus}, same model")
        for r in comparison:
            if r["regression"]:
                print(
                    f"::warning title={KIND_TITLES[kind]} benchmark regression::{r['case']} took "
                    f"{r['current_s']:.3f} s against {r['baseline_s']:.3f} s "
                    f"({r['change'] * 100:+.1f} %, threshold {REGRESSION_THRESHOLD:.0%}); "
                    f"{cpu_text}"
                )
        absent = missing_cases(summary, baseline)
        for key in absent:
            print(
                f"::warning title={KIND_TITLES[kind]} benchmark case missing::{key} ended ok "
                "in the previous nightly but is missing or not ok in this run (killed at "
                "the memory limit, crashed or skipped); it is not compared"
            )
    report = markdown(summary, comparison, kind, absent, baseline_unreadable, failed, baseline_cpu)
    print(report)
    if args.markdown is not None:
        args.markdown.write_text(report, encoding="utf-8")
    return 1 if no_ok_case else 0


if __name__ == "__main__":
    sys.exit(main())
