"""The notices for a stored distance field of an older version of the distance analysis.

A new version of the analysis can give other distances for the same grid: version 5 measures to
the surface of the casting, version 4 measured to the nearest voxel center outside it. A stored
field stays readable, and every place that shows numbers from it says that it is old and that the
analysis should be run again. :func:`outdated_analysis_version` decides that for all of them.

The ``mrf`` command prints the English texts (:func:`distance_field_note` and the ``*_NOTE``
constants); the desktop app shows the translated ones (``*_notice``). The module does not import
Qt at import time, so the command does not load it. The report package has the words of its row
itself (``mrfoundry.report.html``), because it does not depend on this package; the tests compare
the two.

The solidification modulus has a version and a notice of its own
(:mod:`mrfoundry.app.modulus_text`).
"""

from __future__ import annotations

from typing import Final

from mrfoundry.analysis.distance_analysis import ANALYSIS_VERSION
from mrfoundry.analysis.feeding import FEEDING_HEUVERS_DEFICIT_QUANTITY, FeedingAnalysis
from mrfoundry.project import AnalysisRecord

__all__ = [
    "CONVERGENCE_NOTE",
    "PADDING_NOTE",
    "RADII_NOTE",
    "advises_padding",
    "convergence_notice",
    "current_analysis_version",
    "distance_field_note",
    "distance_field_notice",
    "outdated_analysis_version",
    "padding_notice",
    "radii_notice",
]

RADII_NOTE: Final = "the radii of the hot spots and necks can differ from those of a new analysis"
"""Follows :func:`distance_field_note` where hot spots and necks are listed."""

CONVERGENCE_NOTE: Final = (
    "the check calculates new distance fields with the current version, so its numbers cannot be "
    "compared with those of the stored field"
)
"""Printed with the convergence check of an old field."""

PADDING_NOTE: Final = (
    "the deficits come from the old distance field, so the padding of the necks can be too small"
)
"""Printed where the padding of a neck is advised from an old field."""


def current_analysis_version() -> str:
    """The version of the distance analysis this program runs."""
    return ANALYSIS_VERSION


def outdated_analysis_version(record: AnalysisRecord | None) -> str | None:
    """The version of a stored analysis when it is older than the current one, else ``None``.

    ``None`` too without a record: the analysis was just run and is not in a project.
    """
    if record is None or not record.is_older_than(ANALYSIS_VERSION):
        return None
    return record.version


def advises_padding(routes: FeedingAnalysis) -> bool:
    """Whether a warning of the feeding routes advises to pad necks."""
    return any(w.quantity == FEEDING_HEUVERS_DEFICIT_QUANTITY for w in routes.warnings)


def distance_field_note(record: AnalysisRecord) -> str | None:
    """The note of the ``mrf`` command for an old distance field, ``None`` for a current one."""
    stored = outdated_analysis_version(record)
    if stored is None:
        return None
    return (
        f"computed with an older version of the distance analysis (v{stored}, "
        f"current v{ANALYSIS_VERSION}); run the analysis again (mrf analyze)"
    )


def distance_field_notice(record: AnalysisRecord | None) -> str | None:
    """The translated notice for an old distance field, ``None`` for a current one."""
    from PySide6.QtCore import QCoreApplication

    stored = outdated_analysis_version(record)
    if stored is None:
        return None
    return QCoreApplication.translate(
        "DistanceText",
        "The distance field was computed with an older version of the distance analysis "
        "(v{stored}, current v{current}); run the analysis again.",
    ).format(stored=stored, current=ANALYSIS_VERSION)


def radii_notice() -> str:
    """:data:`RADII_NOTE` as a translated sentence."""
    from PySide6.QtCore import QCoreApplication

    return QCoreApplication.translate(
        "DistanceText",
        "The radii of the hot spots and necks can differ from those of a new analysis.",
    )


def convergence_notice() -> str:
    """:data:`CONVERGENCE_NOTE` as a translated sentence."""
    from PySide6.QtCore import QCoreApplication

    return QCoreApplication.translate(
        "DistanceText",
        "The check calculates new distance fields with the current version, so its numbers cannot "
        "be compared with those of the stored field.",
    )


def padding_notice() -> str:
    """:data:`PADDING_NOTE` as a translated sentence."""
    from PySide6.QtCore import QCoreApplication

    return QCoreApplication.translate(
        "DistanceText",
        "The deficits come from the old distance field, so the padding of the necks can be too "
        "small.",
    )
