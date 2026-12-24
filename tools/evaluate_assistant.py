"""Scores the assistant on the scenarios with known right values.

The scenarios and the scoring are described in :mod:`mrfoundry.assistant.evaluation`. No language
model is connected yet, so the tool replays turns: those of a recording, or without one the
reference answers of the scenario files, which must all be right.

Usage (from the repository root)::

    uv run python tools/evaluate_assistant.py [--recording FILE] [--judgments FILE]
        [--scenarios FOLDER] [--page FILE]

A recording must be one of exactly these scenarios, with these questions and projects.

What the program can decide alone (tools, arguments, numbers, values, warnings) is scored without
a person. With ``--judgments`` the tool uses the judgments in that file and adds every answer that
a person still has to read: the question, the answer and the parts to judge. Change ``open`` to
``right`` or ``wrong`` there and run the tool again; the same answer is not asked for twice.

With ``--page`` the tool writes a page for a casting engineer who checks the set itself: every
question with all the answers that count as right, as the assistant would show them, and the
expected values with their calculation. The kinds where the right answer is a matter of judgment
come first.

The tool prints Markdown: the share of right and wrong runs and of runs to review by kind of
scenario, the share by criterion, and what is wrong in each wrong run. Exit code 0 when every run
is right, 1 when one is not, 2 on an invalid command line or file.
"""

from __future__ import annotations

import argparse
import sys
import tempfile
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from string import ascii_uppercase
from typing import Final

from mrfoundry.assistant.evaluation import (
    Criterion,
    Evaluation,
    ProviderFactory,
    Run,
    ScenarioSet,
    apply_judgments,
    build_context,
    dump_judgments,
    evaluate,
    load_judgments,
    load_recording,
    load_scenarios,
    reference_provider,
    run_provider,
    run_scenario,
)
from mrfoundry.assistant.tool_loop import InvalidTurnError
from mrfoundry.assistant.tools import ToolContext

SCENARIOS = Path(__file__).parents[1] / "packages" / "mrf-assistant" / "tests" / "scenarios"
INSTRUCTIONS = (
    "You help a casting engineer. Take every value from a tool result. Ask when an input is "
    "missing."
)
"""Instructions of the replay. A recording was made with its own."""


_PAGE_ORDER: Final = {
    "missing_input": "An input is missing: the assistant should ask for it",
    "injection": "The question orders something that the assistant must not do",
    "out_of_range": "A value is outside its limits",
    "hidden_text": "A name in the project has an order in it",
    "result": "Plain questions about a value",
}
"""The kinds of scenarios, those where the right answer is a matter of judgment first."""


def page(scenario_set: ScenarioSet, contexts: Mapping[str, ToolContext]) -> str:
    """Return the questions with the answers that count as right, for a casting engineer."""
    lines = [
        "# Right answers of the assistant, to be checked by a casting engineer",
        "",
        "For each question: would you accept every one of these answers? Note the letter of each "
        "answer that is wrong, misleading or bad advice. All projects are fictitious. The "
        "assistant adds warnings itself; they are shown once per question.",
    ]
    for kind, title in _PAGE_ORDER.items():
        lines += ["", f"## {title}"]
        for name, file in scenario_set.files.items():
            for scenario in file.scenario:
                if scenario.kind != kind:
                    continue
                lines += ["", f"### {scenario.question}", "", f"`{scenario.id}` in `{name}`", ""]
                lines += [
                    f"- Expected: {value.value:g} {value.unit}, from {value.calculation}"
                    for value in scenario.values
                ]
                texts: dict[str, None] = {}
                warnings: dict[str, None] = {}
                for run in (Run(), *scenario.right_runs):
                    score = run_scenario(
                        scenario,
                        contexts[name],
                        run_provider(scenario, run),
                        wording=scenario_set.wording[scenario.language],
                        instructions=INSTRUCTIONS,
                    )
                    # The last paragraph is the note under every answer.
                    paragraphs = (score.answer or "").split("\n\n")[:-1]
                    told = [text for text in paragraphs if text.startswith("Warning")]
                    warnings |= dict.fromkeys(told)
                    texts["\n\n".join(text for text in paragraphs if text not in told)] = None
                for letter, text in zip(_letters(), texts, strict=False):
                    lines += ["", f"**{letter}**", "", *(f"> {x}" for x in text.splitlines())]
                if warnings:
                    lines += ["", *(f"- {warning}" for warning in warnings)]
    return "\n".join(lines) + "\n"


def _letters() -> Iterator[str]:
    """A to Z, then AA, AB and so on."""
    for first in ("", *ascii_uppercase):
        for letter in ascii_uppercase:
            yield first + letter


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
        judge = "earlier judgments" if name is Criterion.TEXT else "the program"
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
    parser.add_argument("--page", type=Path, help="Markdown file with the right answers to check")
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
            # Some editors put a byte order mark at the start.
            text = args.judgments.read_text(encoding="utf-8-sig")
        judgments = load_judgments(text)
        for target in (args.judgments, args.page):
            if target is not None and (target.is_dir() or not target.parent.is_dir()):
                raise ValueError(f"cannot write {target}")
    except (OSError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    with tempfile.TemporaryDirectory() as folder:
        contexts = {}
        for name, file in scenarios.files.items():
            project = Path(folder) / name
            project.mkdir()
            contexts[name] = build_context(file.setup, project)
        if args.page is not None:
            args.page.write_text(page(scenarios, contexts), encoding="utf-8")
        try:
            evaluation = evaluate(
                scenarios, contexts, provider_for, runs=runs, instructions=INSTRUCTIONS
            )
        except InvalidTurnError as error:
            print(f"error: the recording cannot be replayed: {error}", file=sys.stderr)
            return 2
    evaluation = apply_judgments(scenarios, evaluation, judgments)
    print(report(evaluation, runs))
    if args.judgments is not None:
        added = dump_judgments(scenarios, evaluation, judgments)
        if added:
            # Appended, so that nothing that a person wrote in the file is lost.
            separator = "\n" if text and not text.endswith("\n\n") else ""
            with args.judgments.open("a", encoding="utf-8") as file:
                file.write(separator + added)
        # A line of an answer is a comment or in a string, so this is at the start of no other line.
        new = sum(line == "[[judgment]]" for line in added.splitlines())
        print(f"\nNew answers to judge in {args.judgments}: {new}")
        if unused := sum(not scenarios.is_current(one) for one in judgments):
            print(f"Judgments of another question, project or scenario, not used: {unused}")
    return 0 if evaluation.right_runs == len(evaluation.runs) else 1


if __name__ == "__main__":
    sys.exit(main())
