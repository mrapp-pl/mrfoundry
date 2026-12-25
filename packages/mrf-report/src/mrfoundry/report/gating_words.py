"""Words for the identifiers of a gating calculation (ADR 0016).

Shared by the gating section of this package and the ``mrf gating`` command of ``mrf-app``, so that
the page, the PDF and the terminal call a thing by the same name. The keys are the values of enums
of ``mrf-rules`` and ``mrf-core``. This module loads neither ``mrf-rules``, on which this package
does not depend directly, nor ``mrf-workflow``, whose SciPy the help of the command does not need;
tests compare the keys with the enums.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final

from mrfoundry.core.validity import WarningCode

__all__ = [
    "CHOKE_ELEMENT_WORDS",
    "FILTER_CRITERION_WORDS",
    "MASS_BASIS_WORDS",
    "WARNING_CODE_WORDS",
]

CHOKE_ELEMENT_WORDS: Final[Mapping[str, str]] = {
    "sprue_bottom": "sprue bottom",
    "runner": "runner",
    "ingate": "ingates (their total area)",
}
"""By the value of ``mrfoundry.rules.gating.GatingElement``."""

FILTER_CRITERION_WORDS: Final[Mapping[str, str]] = {
    "capacity": "the filter capacity",
    "choke": "the ratio of the filter area to the choke area",
}
"""By the value of ``mrfoundry.rules.gating.FilterCriterion``."""

MASS_BASIS_WORDS: Final[Mapping[str, str]] = {
    "casting": "casting mass",
    "gross_poured": "gross poured mass",
}
"""By the value of ``mrfoundry.rules.gating.MassBasis``."""

WARNING_CODE_WORDS: Final[Mapping[WarningCode, str]] = {
    WarningCode.OUT_OF_RANGE: "out of range",
    WarningCode.NON_FINITE: "not a finite number",
    WarningCode.MISSING_SOURCE: "missing source",
    WarningCode.LOW_CONFIDENCE: "low confidence",
    WarningCode.INGATE_VELOCITY_EXCEEDED: "ingate velocity above the limit",
    WarningCode.UNVERIFIED_THRESHOLD: "limit without a verified source",
    WarningCode.NO_VELOCITY_REDUCER: "no velocity reducer",
    WarningCode.FILTER_FREE_FALL: "filter in free fall",
    WarningCode.FILTER_REQUIRES_SPRUE_CHOKE: "filter, but the choke is not at the sprue bottom",
    WarningCode.SERIES_RUNNER_SPLIT: "several ingates on a one-sided runner",
}
"""What kind of warning a code of a gating calculation stands for."""
