"""Records shared by the provenance of the analyses (private to ``mrfoundry.analysis``).

The distance field, modulus, hot spot, hot spot convergence and feeding analyses record
their warnings in the same form; :func:`warning_provenance` builds it, so the records
cannot drift apart between modules.
"""

from __future__ import annotations

from typing import Any

from mrfoundry.core.validity import RuleWarning

__all__ = ["warning_provenance"]


def warning_provenance(warning: RuleWarning) -> dict[str, Any]:
    """Return the JSON-serializable record of ``warning`` in an analysis provenance.

    The record holds the code, the quantity, the value (``None`` without one) and the
    message, in this order. The valid range of the warning is not recorded.
    """
    return {
        "code": warning.code.value,
        "quantity": warning.quantity,
        "value": warning.value,
        "message": warning.message,
    }
