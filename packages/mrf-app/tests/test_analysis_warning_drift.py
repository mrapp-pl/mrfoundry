"""``analysis_warning`` of the panel must not drift from the workflow's stored-warning copy."""

import math

import pytest

from mrfoundry.app.feeding_zone_panel import analysis_warning
from mrfoundry.core.validity import RuleWarning, ValidityRange, WarningCode
from mrfoundry.workflow.distance_analysis import _rule_warning  # private: compared on purpose

_WARNINGS = [
    RuleWarning(code=WarningCode.OUT_OF_RANGE, message="m", quantity="q"),
    RuleWarning(
        code=WarningCode.OUT_OF_RANGE,
        message="outside",
        quantity="modulus",
        value=0.2,
        valid_range=ValidityRange(min=0.001, max=0.1, unit="m"),
    ),
    RuleWarning(
        code=WarningCode.OUT_OF_RANGE,
        message="open ends",
        quantity="x",
        value=1.0,
        valid_range=ValidityRange(min=-math.inf, max=math.inf, unit="m"),
    ),
    RuleWarning(
        code=WarningCode.NON_FINITE,
        message="nan value",
        quantity="x",
        value=math.nan,
        valid_range=ValidityRange(min=0.0, max=math.inf, unit="s"),
    ),
    RuleWarning(code=WarningCode.MISSING_SOURCE, message="src", quantity="c", value=math.inf),
]


@pytest.mark.parametrize("warning", _WARNINGS)
def test_the_panel_conversion_equals_the_workflow_conversion(warning: RuleWarning) -> None:
    assert analysis_warning(warning) == _rule_warning(warning)
