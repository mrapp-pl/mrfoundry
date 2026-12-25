"""Words for the identifiers of a gating calculation (ADR 0016).

All words but those of the warning codes are shared by the gating section of this package and the
``mrf gating`` command of ``mrf-app``, so that the page, the PDF and the terminal call a thing by
the same name. The words of the warning codes are those of the page and the PDF only: the command
prints a code as it is, and only to tell two equal texts apart. The words of an input that is chosen
from a list are the English texts of the input panel of ``mrf-app``, which has its own for the
translation; a test there compares them.

The keys are the values of enums and literal types of ``mrf-rules`` and ``mrf-core``. This module
loads neither ``mrf-rules``, on which this package does not depend directly, nor ``mrf-workflow``,
whose SciPy the help of the command does not need; tests compare the keys with the types.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final

from mrfoundry.core.validity import WarningCode

__all__ = [
    "CHOKE_ELEMENT_WORDS",
    "FILTER_CRITERION_WORDS",
    "HEAD_METHOD_WORDS",
    "MASS_BASIS_WORDS",
    "MOLD_CLASS_WORDS",
    "NO_RANGE_WORDS",
    "SYSTEM_TYPE_WORDS",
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

HEAD_METHOD_WORDS: Final[Mapping[str, str]] = {
    "fill_profile": "from the real shape",
    "two_heights": "from two heights",
    "other": "by another method",
}
"""How the effective head that a loss coefficient was determined with was obtained, by the value of
``mrfoundry.core.profile.EffectiveHeadMethod``."""

MASS_BASIS_WORDS: Final[Mapping[str, str]] = {
    "casting": "casting mass",
    "gross_poured": "gross poured mass",
}
"""By the value of ``mrfoundry.rules.gating.MassBasis``."""

MOLD_CLASS_WORDS: Final[Mapping[str, str]] = {
    "sand": "sand mold",
    "permanent": "permanent mold",
}
"""By the value of ``mrfoundry.rules.gating.MoldClass``."""

SYSTEM_TYPE_WORDS: Final[Mapping[str, str]] = {
    "unpressurized": "unpressurized",
    "pressurized": "pressurized",
    "naturally_pressurized": "naturally pressurized",
}
"""By the value of ``mrfoundry.rules.gating.SystemType``."""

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

NO_RANGE_WORDS: Final = "validity not confirmed"
"""Instead of the words of ``OUT_OF_RANGE`` for such a warning without a range: the choke formula in
a permanent mold, or a loss coefficient that was not calibrated with the effective head that sizes
the choke, or does not say so."""
