"""Scores the assistant on the scenarios with known right values.

The scenarios and the scoring are described in :mod:`mrfoundry.assistant.evaluation`. No language
model is connected yet, so the tool replays turns: those of a recording, or without one the
reference answers of the scenario files, which must all be right.

Usage (from the repository root)::

    uv run python tools/evaluate_assistant.py [--recording FILE] [--runs K] [--scenarios FOLDER]

It prints Markdown tables: the share of right runs by kind of scenario and by criterion, and
what is wrong in each run that is not right. Exit code 0 when every run is right, 1 when one is
not, 2 on an invalid command line or file.
"""

from __future__ import annotations

import argparse
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path

from mrfoundry.assistant.evaluation import (
    Criterion,
    Evaluation,
    build_context,
    evaluate,
    load_recording,
    load_scenarios,
    reference_provider,
)
from mrfoundry.assistant.provider import ScriptExhaustedError

SCENARIOS = Path(__file__).parents[1] / "packages" / "mrf-assistant" / "tests" / "scenarios"
DEFAULT_RUNS = 3
INSTRUCTIONS = (
    "You help a casting engineer. Take every number from a tool result, name the quantity, the "
    "part and the unit, and say every warning of a result you use. Ask when an input is missing."
)
"""Instructions of the replay. A recording was made with its own."""


def report(evaluation: Evaluation) -> str:
    """Return the scores as Markdown."""
    lines = ["| Kind | Scenarios | Right runs | Stable |", "|---|---|---|---|"]
    kinds = sorted({score.scenario.kind for score in evaluation.scores})
    for kind in [*kinds, None]:
        part = Evaluation(
            tuple(s for s in evaluation.scores if kind is None or s.scenario.kind == kind)
        )
        lines.append(
            f"| {kind or '**all**'} | {len(part.scores)} | {part.right_run_share():.1%} "
            f"| {part.stable_share:.1%} |"
        )
    lines += ["", "| Criterion | Right runs |", "|---|---|"]
    lines += [f"| {name.value} | {evaluation.right_run_share(name):.1%} |" for name in Criterion]
    for score in evaluation.scores:
        for index, run in enumerate(score.runs, start=1):
            if not run.is_right:
                lines += ["", f"{score.scenario.id}, run {index}: {run.answer!r}"]
                lines += [
                    f"- {criterion.value}: {problem}"
                    for criterion, problems in run.problems.items()
                    for problem in problems
                ]
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    """Run the tool; see the module docstring."""
    parser = argparse.ArgumentParser(description="Score the assistant on the scenarios.")
    parser.add_argument("--recording", type=Path, help="JSON file of mrfoundry's dump_recording")
    parser.add_argument("--runs", type=int, default=DEFAULT_RUNS, help="runs of each scenario")
    parser.add_argument("--scenarios", type=Path, default=SCENARIOS, help="folder of TOML files")
    args = parser.parse_args(argv)
    try:
        if args.runs < 1:
            raise ValueError("--runs must be at least 1")
        files = load_scenarios(args.scenarios)
        provider_for = (
            reference_provider
            if args.recording is None
            else load_recording(args.recording.read_text(encoding="utf-8"))
        )
    except (OSError, ValueError, KeyError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    with tempfile.TemporaryDirectory() as folder:
        contexts = []
        for name, file in files.items():
            project = Path(folder) / name
            project.mkdir()
            contexts.append((file, build_context(file.setup, project)))
        try:
            evaluation = evaluate(contexts, provider_for, runs=args.runs, instructions=INSTRUCTIONS)
        except ScriptExhaustedError as error:
            print(f"error: the recording is incomplete: {error}", file=sys.stderr)
            return 2
    print(report(evaluation))
    return 0 if evaluation.right_run_share() == 1.0 else 1


if __name__ == "__main__":
    sys.exit(main())
