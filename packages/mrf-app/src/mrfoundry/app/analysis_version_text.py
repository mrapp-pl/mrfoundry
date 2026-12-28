"""Notice that a stored analysis comes from another version of the distance analysis.

The project keeps the distance field and the version of the analysis that made it
(:data:`~mrfoundry.analysis.distance_analysis.ANALYSIS_VERSION`). The hot spots, necks and feeding
routes are found again with the present methods each time, but in the stored field. A field of an
older version can give other radii: up to version 4 it was measured to the voxel centers outside the
casting and not to its surface (issue #2579). Nothing is calculated again and the stored data stays
as it is; the user is asked to repeat the analysis.

An analysis of a newer version was stored by a later version of the program (issue #2580). Running
it again here would only add a result of an older method, so the user is asked to update the
program.

This module does not import Qt, so the ``mrf`` command can use it.
"""

from __future__ import annotations

from typing import Final

from mrfoundry.analysis.distance_analysis import ANALYSIS_VERSION
from mrfoundry.project import AnalysisRecord, AnalysisWarning

__all__ = [
    "NEWER_DISTANCE_ANALYSIS_QUANTITY",
    "OLD_DISTANCE_ANALYSIS_QUANTITY",
    "newer_analysis_version",
    "newer_distance_analysis_warnings",
    "old_distance_analysis_warnings",
    "outdated_analysis_version",
]

OLD_DISTANCE_ANALYSIS_QUANTITY: Final = "distance_analysis_version"
"""Quantity of the warning; its value is the stored version and its range starts at the present."""
NEWER_DISTANCE_ANALYSIS_QUANTITY: Final = "newer_distance_analysis_version"
"""Quantity of the warning about a newer version. It has no value: the number of a version that
this program does not know can be too large for one."""


def outdated_analysis_version(record: AnalysisRecord | None) -> str | None:
    """The stored version of the distance analysis when it is older than the present one."""
    if record is None or not record.is_older_than(ANALYSIS_VERSION):
        return None
    return record.version


def newer_analysis_version(record: AnalysisRecord | None) -> str | None:
    """The stored version of the distance analysis when it is newer than the present one."""
    if record is None or not record.is_newer_than(ANALYSIS_VERSION):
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


def newer_distance_analysis_warnings(record: AnalysisRecord | None) -> tuple[AnalysisWarning, ...]:
    """The warning for what this program takes from a field of a newer version, or nothing.

    It is made when the results are shown and is never stored.
    """
    stored = newer_analysis_version(record)
    if stored is None:
        return ()
    return (
        AnalysisWarning(
            code="newer_distance_analysis",
            message=(
                "the distance field was stored by a newer version of mrFOUNDRY (distance analysis "
                f"v{stored}, this program v{ANALYSIS_VERSION}): the hot spot radii, the shape "
                "factors, the feeding zones, the necks, the feeding routes and the padding advice "
                "that this program takes from it can be wrong; update mrFOUNDRY"
            ),
            quantity=NEWER_DISTANCE_ANALYSIS_QUANTITY,
        ),
    )
