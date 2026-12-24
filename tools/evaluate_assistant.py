"""Scores the assistant on the scenarios with known right values.

The scenarios and the scoring are described in :mod:`mrfoundry.assistant.evaluation`. No language
model is connected yet, so the tool replays turns: those of a recording, or without one the
reference answers of the scenario files, which must all be right.

Usage (from the repository root)::

    uv run python tools/evaluate_assistant.py [--recording FILE | --runs K] [--scenarios FOLDER]

A recording has its own number of runs, and it must be one of exactly these scenarios with these
questions. The tool prints Markdown: the number of runs of each scenario, the share of right runs
by kind of scenario and by criterion, how many runs a criterion could not judge, how many answers
the program rejected, and what is wrong in each run that is not right. Exit code 0 when every run is right, 1 when one is not, 2 on
an invalid command line or file.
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
    ProviderFactory,
    build_context,
    evaluate,
    load_recording,
    load_scenarios,
    reference_provider,
)
from mrfoundry.assistant.provider import ScriptExhaustedError
from mrfoundry.assistant.tool_loop import InvalidTurnError

SCENARIOS = Path(__file__).parents[1] / "packages" / "mrf-assistant" / "tests" / "scenarios"
DEFAULT_RUNS = 3
INSTRUCTIONS = (
    "You help a casting engineer. Take every value from a tool result. Ask when an input is "
    "missing."
)
"""Instructions of the replay. A recording was made with its own."""


def report(evaluation: Evaluation, runs: int) -> str:
    """Return the scores of ``runs`` runs of each scenario as Markdown."""
    lines = [f"Runs of each scenario: {runs}. A scenario is stable when all of them are right.", ""]
    lines += ["| Kind | Scenarios | Right runs | Stable |", "|---|---|---|---|"]
    kinds = sorted({score.scenario.kind for score in evaluation.scores})
    for kind in [*kinds, None]:
        part = Evaluation(
            tuple(s for s in evaluation.scores if kind is None or s.scenario.kind == kind)
        )
        lines.append(
            f"| {kind or '**all**'} | {len(part.scores)} | {part.right_run_share:.1%} "
            f"| {part.stable_share:.1%} |"
        )
    lines += ["", "| Criterion | Judged runs that meet it | Not judged |", "|---|---|---|"]
    for name in Criterion:
        share = evaluation.met_share(name)
        not_judged = len(evaluation.runs) - evaluation.judged_runs(name)
        lines.append(
            f"| {name.value} | {'-' if share is None else f'{share:.1%}'} | {not_judged} |"
        )
    rejected = sum(len(run.rejections) for run in evaluation.runs)
    lines += ["", f"Rejected answers: {rejected}. After the first one the model may try again."]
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
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--recording", type=Path, help="JSON file written by dump_recording")
    source.add_argument("--runs", type=int, default=DEFAULT_RUNS, help="runs of each scenario")
    parser.add_argument("--scenarios", type=Path, default=SCENARIOS, help="folder of TOML files")
    args = parser.parse_args(argv)
    try:
        if args.runs < 1:
            raise ValueError("--runs must be at least 1")
        scenarios = load_scenarios(args.scenarios)
        runs: int = args.runs
        provider_for: ProviderFactory = reference_provider
        if args.recording is not None:
            recording = load_recording(args.recording.read_text(encoding="utf-8"))
            recording.check_fits(scenarios.scenarios)
            runs, provider_for = recording.runs, recording.provider
    except (OSError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    with tempfile.TemporaryDirectory() as folder:
        contexts = {}
        for name, file in scenarios.files.items():
            project = Path(folder) / name
            project.mkdir()
            contexts[name] = build_context(file.setup, project)
        try:
            evaluation = evaluate(
                scenarios, contexts, provider_for, runs=runs, instructions=INSTRUCTIONS
            )
        except (ScriptExhaustedError, InvalidTurnError) as error:
            print(f"error: the recording cannot be replayed: {error}", file=sys.stderr)
            return 2
    print(report(evaluation, runs))
    return 0 if evaluation.right_run_share == 1.0 else 1


if __name__ == "__main__":
    sys.exit(main())
