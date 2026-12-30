"""One line for all values without a source in the output of the commands (issue #3044)."""

import pytest

from mrfoundry.app import cli_gating, cli_size_riser, cli_solidify
from mrfoundry.app.cli_sources import warning_texts_with_one_source_line
from mrfoundry.core.validity import RuleWarning, WarningCode
from mrfoundry.rules.sources import missing_source_warning

NAMES = {"a_m": ("size a", "--a-source"), "b_m": ("size b", "--b-source")}


def _lines(*warnings: RuleWarning) -> list[tuple[str, str]]:
    return warning_texts_with_one_source_line(warnings, NAMES, remedy="name it")


def test_the_values_without_a_source_share_one_line_at_the_first_of_them() -> None:
    first = RuleWarning(code=WarningCode.OUT_OF_RANGE, quantity="a_m", message="a is large")
    last = RuleWarning(code=WarningCode.LOW_CONFIDENCE, quantity="b_m", message="b is a guess")
    a = missing_source_warning(quantity="a_m", value=1.0)
    b = missing_source_warning(quantity="b_m", value=2.0)
    assert _lines(first, b, last, a, b) == [
        ("out_of_range", "a is large"),
        (
            "missing_source",
            "these 2 values were given without a source, so the result has low confidence: "
            "size b (--b-source), size a (--a-source); name it",
        ),
        ("low_confidence", "b is a guess"),
    ]


def test_one_value_reads_as_one_and_an_unknown_one_keeps_its_text() -> None:
    unknown = missing_source_warning(quantity="c_m", value=3.0)
    a = missing_source_warning(quantity="a_m", value=1.0)
    assert _lines(unknown, a) == [
        ("missing_source", unknown.message),
        (
            "missing_source",
            "this value was given without a source, so the result has low confidence: "
            "size a (--a-source); name it",
        ),
    ]
    assert _lines() == []


@pytest.mark.parametrize(
    "names",
    [cli_size_riser._SOURCE_OPTIONS, cli_gating._source_fields(), cli_solidify._SOURCE_FIELDS],
)
def test_the_lines_have_no_name_of_the_code_beside_the_field(
    names: dict[str, tuple[str, str]],
) -> None:
    assert not [name for name, _ in names.values() if "_" in name]
