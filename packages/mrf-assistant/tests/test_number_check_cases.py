"""Checks the number check against a fixed set of answers.

``data/number_check_cases.jsonl`` has one answer per line. They were written by reviewers who
did not write the check: wrong answers meant to get through, and right answers as a language
model writes them. A line names its log (``data/number_check_log_*.json``), says whether the
answer is right, and what the check says. A change that turns a verdict has to change the file
as well, so that a review sees it.

The Polish texts are test data. All values are made up and have no foundry meaning.
"""

import json
from pathlib import Path
from typing import Any

import pytest

from mrfoundry.assistant.call_log import CallLog
from mrfoundry.assistant.number_validator import check_answer

DATA = Path(__file__).parent / "data"
CASES: list[dict[str, Any]] = [
    json.loads(line)
    for line in (DATA / "number_check_cases.jsonl").read_text(encoding="utf-8").splitlines()
]
LOGS = {
    name: CallLog.from_json((DATA / f"number_check_log_{name}.json").read_text(encoding="utf-8"))
    for name in sorted({case["log"] for case in CASES})
}
KNOWN_GAPS = {
    "Ingate 3 in. by hand.",  # reads as the ingate with the number 3
    "No hot spots were found.",  # a statement without a number
    "This riser is for zone 1; its diameter is 120 mm.",  # wrong in the part without a number
}
"""Wrong answers that the check accepts."""


@pytest.mark.parametrize("case", CASES, ids=lambda case: case["text"][:60])
def test_the_verdict_is_the_recorded_one(case: dict[str, Any]) -> None:
    result = check_answer(
        case["text"],
        log=LOGS[case["log"]],
        language=case["language"],
        user_texts=case["user_texts"],
    )
    assert result.is_accepted is case["is_accepted"], result.explanation()


def test_only_the_known_gaps_are_accepted() -> None:
    accepted = {case["text"] for case in CASES if case["is_accepted"] and not case["is_right"]}
    assert accepted == KNOWN_GAPS
