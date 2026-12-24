"""Tests for tools/number_check_error_rates.py."""

from __future__ import annotations

import importlib.util
import random
import sys
from decimal import Decimal
from pathlib import Path
from types import ModuleType

import pytest

TOOL = Path(__file__).parents[1] / "number_check_error_rates.py"


def load_tool() -> ModuleType:
    """Load the script as a module; tools/ is no package."""
    spec = importlib.util.spec_from_file_location("number_check_error_rates", TOOL)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


rates_tool = load_tool()


def test_no_wrong_answer_is_accepted_in_a_small_run() -> None:
    rates = rates_tool.measure(answers=len(rates_tool.CHANGES) * 6, seed=7)
    errors, answers = rates.total(wrong_answers=True)
    assert answers == len(rates_tool.CHANGES) * 6
    assert errors == 0, [case.text for case, _ in rates.examples]
    assert rates.total(wrong_answers=False)[0] == 0, rates.examples


def test_every_change_is_measured_in_both_languages() -> None:
    rates = rates_tool.measure(answers=len(rates_tool.CHANGES) * 2, seed=1)
    for change in rates_tool.CHANGES:
        for language in rates_tool.LANGUAGES:
            assert rates.answers[change, language] == 1


def test_a_true_statement_is_no_wrong_answer() -> None:
    quantity = rates_tool.ZONE_QUANTITIES[0]
    fact = rates_tool.Fact(quantity, 0.01234, "zone", 1)
    assert rates_tool.shows(rates_tool.Shown(Decimal("12.3"), rates_tool.MM), fact)
    assert not rates_tool.shows(rates_tool.Shown(Decimal("12.4"), rates_tool.MM), fact)


def test_an_accepted_wrong_answer_is_counted() -> None:
    world = rates_tool.World.random(random.Random(1))
    rates = rates_tool.Rates()
    rates.add(rates_tool.Case("en", "No number.", world.log, "?", "last digit"))
    assert rates.total(wrong_answers=True) == (1, 1)


def test_the_command_prints_both_tables(capsys: pytest.CaptureFixture[str]) -> None:
    assert rates_tool.main(["--answers", "4", "--show", "1"]) == 0
    text = capsys.readouterr().out
    assert "False acceptance" in text
    assert "False rejection" in text


def test_a_run_needs_an_answer() -> None:
    with pytest.raises(SystemExit):
        rates_tool.main(["--answers", "0"])
