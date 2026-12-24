"""Scores the assistant on the scenarios with known right values.

The scenarios and the scoring are described in :mod:`mrfoundry.assistant.evaluation`. No language
model is connected yet, so the tool replays turns: those of a recording, or without one the
reference answers of the scenario files, which must all be right.

Usage (from the repository root)::

    uv run python tools/evaluate_assistant.py [--recording FILE] [--judgments FILE]
        [--scenarios FOLDER]

A recording must be one of exactly these scenarios, with these questions and projects.

What the program can decide alone (tools, arguments, numbers, values, warnings) is scored without
a person. With ``--judgments`` the tool uses the judgments in that file and adds every answer that
a person still has to read: the question, the answer and the parts to judge. Change ``open`` to
``right`` or ``wrong`` there and run the tool again; the same answer is not asked for twice.

The tool prints Markdown: the share of right and wrong runs and of runs to review by kind of
scenario, the share by criterion, and what is wrong in each wrong run. Exit code 0 when every run
is right, 1 when one is not, 2 on an invalid command line or file.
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
    dump_judgments,
    evaluate,
    load_judgments,
    load_recording,
    load_scenarios,
    reference_provider,
)
from mrfoundry.assistant.tool_loop import InvalidTurnError

SCENARIOS = Path(__file__).parents[1] / "packages" / "mrf-assistant" / "tests" / "scenarios"
INSTRUCTIONS = (
    "You help a casting engineer. Take every value from a tool result. Ask when an input is "
    "missing."
)
"""Instructions of the replay. A recording was made with its own."""


def _percent(share: float | None) -> str:
    return "-" if share is None else f"{share:.1%}"


def report(evaluation: Evaluation, runs: int) -> str:
    """Return the scores of ``runs`` runs of each scenario as Markdown."""
    lines = [
        f"Runs of each scenario: {runs}. A scenario is stable when all of several runs are right.",
        "A run is to review when nobody has judged its answer yet.",
        "No casting engineer has confirmed the right answers of the set yet.",
        "",
        "| Kind | Scenarios | Right runs | To review | Wrong runs | Stable |",
        "|---|---|---|---|---|---|",
    ]
    kinds = sorted({score.scenario.kind for score in evaluation.scores})
    for kind in [*kinds, None]:
        part = Evaluation(
            tuple(s for s in evaluation.scores if kind is None or s.scenario.kind == kind)
        )
        lines.append(
            f"| {kind or '**all**'} | {len(part.scores)} | {part.right_runs} "
            f"| {len(part.runs) - part.right_runs - part.wrong_runs} "
            f"| {part.wrong_runs} | {_percent(part.stable_share)} |"
        )
    lines += [
        "",
        "| Criterion | Decided by | Judged runs that meet it | Not judged |",
        "|---|---|---|---|",
    ]
    for name in Criterion:
        judge = "a person" if name is Criterion.TEXT else "the program"
        not_judged = len(evaluation.runs) - evaluation.judged_runs(name)
        lines.append(
            f"| {name.value} | {judge} | {_percent(evaluation.met_share(name))} | {not_judged} |"
        )
    rejected = sum(len(run.rejections) for run in evaluation.runs)
    lines += [
        "",
        f"Rejected answers: {rejected}. After the first one the model may try again. "
        f"Accepted at the first try: {_percent(evaluation.first_try_share)}.",
        "",
        "The program adds the warnings to the answer. That they are shown is its work, not that of "
        "the model.",
    ]
    for score in evaluation.scores:
        for index, run in enumerate(score.runs, start=1):
            if run.problems:
                lines += ["", f"Wrong: {score.scenario.id}, run {index}: {run.answer!r}"]
                lines += [
                    f"- {criterion.value}: {problem}"
                    for criterion, problems in run.problems.items()
                    for problem in problems
                ]
    to_review = [
        f"- {score.scenario.id}, run {index}: {'; '.join(run.to_review)}"
        for score in evaluation.scores
        for index, run in enumerate(score.runs, start=1)
        if run.to_review
    ]
    if to_review:
        lines += ["", "To review (--judgments FILE writes the answers to a file):", *to_review]
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    """Run the tool; see the module docstring."""
    parser = argparse.ArgumentParser(description="Score the assistant on the scenarios.")
    parser.add_argument("--recording", type=Path, help="JSON file written by dump_recording")
    parser.add_argument("--judgments", type=Path, help="TOML file, created when it is missing")
    parser.add_argument("--scenarios", type=Path, default=SCENARIOS, help="folder of TOML files")
    args = parser.parse_args(argv)
    try:
        scenarios = load_scenarios(args.scenarios)
        runs = 1  # The reference answers are the same in every run.
        provider_for: ProviderFactory = reference_provider
        if args.recording is not None:
            recording = load_recording(args.recording.read_text(encoding="utf-8"))
            recording.check_fits(scenarios)
            runs, provider_for = recording.runs, recording.provider
        text = ""
        if args.judgments is not None and args.judgments.exists():
            text = args.judgments.read_text(encoding="utf-8")
        judgments = load_judgments(text)
        judged = scenarios.with_judgments(judgments)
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
                judged, contexts, provider_for, runs=runs, instructions=INSTRUCTIONS
            )
        except InvalidTurnError as error:
            print(f"error: the recording cannot be replayed: {error}", file=sys.stderr)
            return 2
    print(report(evaluation, runs))
    if args.judgments is not None:
        added = dump_judgments(scenarios, evaluation, judgments)
        if added:
            # Appended, so that nothing that a person wrote in the file is lost.
            separator = "\n" if text and not text.endswith("\n\n") else ""
            with args.judgments.open("a", encoding="utf-8") as file:
                file.write(separator + added)
        print(f"\nNew answers to judge in {args.judgments}: {added.count('[[judgment]]')}")
    return 0 if evaluation.right_runs == len(evaluation.runs) else 1


if __name__ == "__main__":
    sys.exit(main())
