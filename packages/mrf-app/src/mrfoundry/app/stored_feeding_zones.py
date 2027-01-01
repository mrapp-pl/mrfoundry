"""Feeding zones of an opened project, read from the stored record (no widget, no ``tr()``).

A project saved with feeding zones (schema version 4) holds a
:class:`~mrfoundry.project.FeedingZonesRecord` in the analysis and the voxel labels in a
separate file (:mod:`mrfoundry.project.feeding_zones`). :func:`load_stored_feeding_zones`
reads both and :class:`StoredFeedingZones` turns the record into the types the existing
building blocks take, without computing anything:

* :attr:`StoredFeedingZones.zones` and :attr:`StoredFeedingZones.necks` are
  :class:`~mrfoundry.workflow.FeedingZone` and
  :class:`~mrfoundry.analysis.hot_spots.ZoneConnection`, the input of
  :func:`mrfoundry.app.feeding_zone_rows.zone_rows` and ``neck_rows``;
* :meth:`StoredFeedingZones.hot_spot_markers` builds the markers of
  :mod:`mrfoundry.app.hot_spot_markers` from the stored zones
  (:func:`~mrfoundry.app.hot_spot_markers.markers_from_zones`), because the record cannot
  rebuild the workflow result (that needs the distance field).

All values stay in SI as stored (rule 1); the unit conversion is the job of the row builders.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

from mrfoundry.analysis.hot_spots import HOT_SPOT_METHOD, HOT_SPOT_METHOD_VERSION, ZoneConnection
from mrfoundry.analysis.modulus import MODULUS_METHOD, MODULUS_METHOD_VERSION
from mrfoundry.app.feeding_zone_rows import NeckRow, ZoneRow, neck_rows, zone_rows
from mrfoundry.app.hot_spot_markers import HotSpotMarkers, markers_from_zones
from mrfoundry.app.number_text import C_DECIMAL_POINT
from mrfoundry.project import (
    AnalysisRecord,
    AnalysisWarning,
    FeedingZonesRecord,
    HotSpotRecord,
    LoadedProject,
    ZoneConnectionRecord,
)
from mrfoundry.project.feeding_zones import read_zone_labels
from mrfoundry.workflow import FeedingZone

__all__ = [
    "ZONE_METHOD_MISMATCH_CODE",
    "ZONE_MODULUS_MISMATCH_CODE",
    "StoredFeedingZones",
    "ZoneMethodMismatch",
    "feeding_zone_from_record",
    "load_stored_feeding_zones",
    "zone_connection_from_record",
]


ZONE_METHOD_MISMATCH_CODE = "zone_method_mismatch"
"""Code of the warning for stored zones made by another method or method version. The panel
translates it later; this module holds no text (no ``tr()``)."""

ZONE_MODULUS_MISMATCH_CODE = "zone_modulus_mismatch"
"""Code of the warning for stored zones whose moduli another modulus method or version gave."""


@dataclass(frozen=True)
class ZoneMethodMismatch:
    """Stored zones, or their moduli, come from another method (version) than the current code's.

    The zone numbering depends on the method version and the grid (ADR 0011), so the stored
    zones are shown as saved: nothing is recomputed and no feeder assignment is carried over.

    Attributes:
        stored_method: Method name in the record.
        stored_version: Method version in the record.
        current_method: Method name of the running code.
        current_version: Method version of the running code.
        code: Stable code the panel maps to a translated text.
    """

    stored_method: str
    stored_version: str
    current_method: str
    current_version: str
    code: str = ZONE_METHOD_MISMATCH_CODE


def feeding_zone_from_record(spot: HotSpotRecord) -> FeedingZone:
    """The workflow :class:`~mrfoundry.workflow.FeedingZone` of a stored hot spot.

    ``thick_part`` is ``None``: it is not stored. The warnings of the zone give its modulus.
    """
    return FeedingZone(
        zone=spot.zone,
        position_m=spot.position_m,
        index=spot.index,
        inscribed_radius_m=spot.inscribed_radius_m,
        prominence_m=spot.prominence_m,
        volume_m3=spot.volume_m3,
        modulus_m=spot.modulus_m,
        cooling_area_m2=spot.cooling_area_m2,
        contact_area_m2=spot.contact_area_m2,
        shape_factor=spot.shape_factor,
        warnings=tuple(spot.warnings),
        undecided_with=tuple(spot.undecided_with),
    )


def zone_connection_from_record(record: ZoneConnectionRecord) -> ZoneConnection:
    """The :class:`~mrfoundry.analysis.hot_spots.ZoneConnection` of a stored neck."""
    return ZoneConnection(
        zone_a=record.zone_a,
        zone_b=record.zone_b,
        neck_radius_m=record.neck_radius_m,
        neck_radius_uncertainty_m=record.neck_radius_uncertainty_m,
        neck_radius_uncertainty_above_m=record.neck_radius_uncertainty_above_m,
    )


@dataclass(frozen=True, eq=False)
class StoredFeedingZones:
    """The stored feeding zones of one analysis of an opened project.

    Attributes:
        record: The stored record.
        labels: Read-only unsigned-integer array of the grid shape, 0 outside the solid,
            otherwise the zone label; ``None`` when the record stored no label file.
        zones: One entry per zone, in the order of the zone labels.
        necks: Necks between touching zones, as stored (sorted by their labels).
        warnings: All warnings of the hot spots and zones, as stored (rule 11).
        spacing_m: Voxel edge lengths of the analysis along x, y and z.
        method_mismatch: Set when the record's method or version differs from the current
            code's (:data:`~mrfoundry.analysis.hot_spots.HOT_SPOT_METHOD_VERSION`); ``None``
            when they match.
        modulus_mismatch: The same for the method of the zone moduli
            (:data:`~mrfoundry.analysis.modulus.MODULUS_METHOD_VERSION`).
    """

    record: FeedingZonesRecord
    labels: NDArray[np.unsignedinteger] | None
    zones: tuple[FeedingZone, ...]
    necks: tuple[ZoneConnection, ...]
    warnings: tuple[AnalysisWarning, ...]
    spacing_m: tuple[float, float, float]
    method_mismatch: ZoneMethodMismatch | None = None
    modulus_mismatch: ZoneMethodMismatch | None = None

    @property
    def zone_count(self) -> int:
        """Number of feeding zones."""
        return len(self.zones)

    def zone_rows(self, decimal_point: str = C_DECIMAL_POINT) -> tuple[ZoneRow, ...]:
        """The rows of the zone table (:func:`mrfoundry.app.feeding_zone_rows.zone_rows`)."""
        return zone_rows(self.zones, self.spacing_m, decimal_point)

    def neck_rows(self, decimal_point: str = C_DECIMAL_POINT) -> tuple[NeckRow, ...]:
        """The rows of the neck table (:func:`mrfoundry.app.feeding_zone_rows.neck_rows`)."""
        return neck_rows(self.necks, decimal_point)

    def hot_spot_markers(self, *, include_cores: bool = False) -> HotSpotMarkers:
        """The markers of :func:`mrfoundry.app.hot_spot_markers.hot_spot_markers`.

        The sphere, label and color of a marker are those of the zone; with
        ``include_cores`` the core centroid is the stored ``core_centroid_m``.
        """
        cores = (
            {spot.zone: spot.core_centroid_m for spot in self.record.hot_spots}
            if include_cores
            else None
        )
        return markers_from_zones(self.zones, cores)


def load_stored_feeding_zones(
    loaded: LoadedProject, analysis: AnalysisRecord | int = -1
) -> StoredFeedingZones | None:
    """The stored feeding zones of an analysis of an opened project, or ``None`` without any.

    Args:
        loaded: The opened project (:func:`mrfoundry.project.load_project`).
        analysis: The analysis record or its index in ``loaded.project.analyses``; the
            last one by default.

    Returns:
        ``None`` when the analysis has no feeding zones (a project of schema version 3 or
        an analysis that did not look for them), or when the project has no analysis.

    Raises:
        IndexError: ``analysis`` is an index out of range of a project with analyses.
        CorruptedProjectError: The record names a zone label file that is missing, unreadable
            or inconsistent with the grid or the record (the message names the file).
    """
    if isinstance(analysis, AnalysisRecord):
        record = analysis
    elif not loaded.project.analyses:
        return None
    else:
        record = loaded.project.analyses[analysis]
    stored = record.feeding_zones
    if stored is None:
        return None
    labels = None if stored.results_file is None else read_zone_labels(loaded.files, record)
    return StoredFeedingZones(
        record=stored,
        labels=labels,
        zones=tuple(feeding_zone_from_record(spot) for spot in stored.hot_spots),
        necks=tuple(zone_connection_from_record(neck) for neck in stored.connections),
        warnings=tuple(stored.warnings),
        spacing_m=record.spacing_m,
        method_mismatch=_mismatch(
            (stored.method, stored.version),
            (HOT_SPOT_METHOD, HOT_SPOT_METHOD_VERSION),
            ZONE_METHOD_MISMATCH_CODE,
        ),
        modulus_mismatch=_mismatch(
            (stored.modulus_method, stored.modulus_version),
            (MODULUS_METHOD, MODULUS_METHOD_VERSION),
            ZONE_MODULUS_MISMATCH_CODE,
        ),
    )


def _mismatch(
    stored: tuple[str, str], current: tuple[str, str], code: str
) -> ZoneMethodMismatch | None:
    """The difference between two pairs of method name and version; ``None`` without one."""
    return None if stored == current else ZoneMethodMismatch(*stored, *current, code=code)
