"""Notice that a stored analysis comes from an older version of the distance analysis.

The project keeps the distance field and the version of the analysis that made it
(:data:`~mrfoundry.analysis.distance_analysis.ANALYSIS_VERSION`). The hot spots, necks and feeding
routes are found again with the present methods each time, but in the stored field. A field of an
older version can give other radii: up to version 4 it was measured to the voxel centers outside the
casting and not to its surface (issue #2579). Nothing is calculated again and the stored data stays
as it is; the user is asked to repeat the analysis.

This module does not import Qt, so the ``mrf`` command can use it.
"""

from __future__ import annotations

from typing import Final

from mrfoundry.analysis.distance_analysis import ANALYSIS_VERSION
from mrfoundry.project import AnalysisRecord, AnalysisWarning

__all__ = [
    "OLD_DISTANCE_ANALYSIS_QUANTITY",
    "old_distance_analysis_warnings",
    "outdated_analysis_version",
]

OLD_DISTANCE_ANALYSIS_QUANTITY: Final = "distance_analysis_version"
"""Quantity of the warning; its value is the stored version and its range starts at the present."""


def outdated_analysis_version(record: AnalysisRecord | None) -> str | None:
    """The stored version of the distance analysis when it is older than the present one."""
    if record is None or not record.is_older_than(ANALYSIS_VERSION):
        return None
    return record.version


def old_distance_analysis_warnings(record: AnalysisRecord | None) -> tuple[AnalysisWarning, ...]:
    """The warning for what is taken from the distance field of ``record``, or nothing.

    It is made when the results are shown and is never stored.
    """
    stored = outdated_analysis_version(record)
    if stored is None:
        return ()
    return (
        AnalysisWarning(
            code="old_distance_analysis",
            message=(
                f"the distance field was stored by an older distance analysis (v{stored}, current "
                f"v{ANALYSIS_VERSION}): the hot spot radii, the shape factors, the feeding zones, "
                "the necks, the feeding routes and the padding advice taken from it can be wrong; "
                "run the analysis again (mrf analyze)"
            ),
            quantity=OLD_DISTANCE_ANALYSIS_QUANTITY,
            value=float(int(stored)),
            valid_min=float(int(ANALYSIS_VERSION)),
            unit="1",
        ),
    )
