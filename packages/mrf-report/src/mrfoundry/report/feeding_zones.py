"""Report section "Hot spots and feeding zones", rendered from the stored record only.

The section shows what ``AnalysisRecord.feeding_zones`` holds (schema 4, ADR 0011,
proposed): the method and its version, the prominence threshold, one row per hot spot and
feeding zone, the necks between touching zones and the warnings. Nothing is recomputed:
every number is the stored value in the display unit (mm, cm3, cm2). An analysis without a
record (``feeding_zones`` is ``None``, for example a project migrated from schema 3) gets no
section at all.

The geometric method is a first approximation and the section says so: it works on the
distance field of the voxel model, so corner overheating, cores and chills are not modeled.
"""

from collections.abc import Iterable

from mrfoundry.core.units import format_significant, m_to_mm
from mrfoundry.project import (
    AnalysisRecord,
    FeedingZonesRecord,
    HotSpotRecord,
    ZoneConnectionRecord,
)

__all__ = ["feeding_zones_sections"]

_LIMITS_NOTE = (
    "Geometric method: hot spots are local maxima of the distance field and feeding zones "
    "are found from the geometry alone. Corner overheating, cores and chills are not "
    "modeled."
)
_SOURCE_NOTE = (
    "The partition into feeding zones is our own method (ADR 0005 records that no "
    "literature was found for it); it is not taken from the literature. "
    "TODO(source): no literature source is recorded for the hot spot detection."
)
_K_NOTE = (
    "k is the stored ratio of the inscribed radius to the zone modulus. It is a descriptor "
    "for comparison only, not a classification."
)
_HEADERS = (
    "Zone",
    "Position (x, y, z)",
    "Voxel index",
    "Peak voxel index",
    "Core centroid (x, y, z)",
    "Inscribed radius",
    "Prominence",
    "Volume",
    "Modulus",
    "Cooling area",
    "Contact area",
    "k (comparison only)",
    "Warnings",
)


def feeding_zones_sections(analyses: Iterable[AnalysisRecord]) -> list[str]:
    """One section per analysis that stores feeding zones; none for the others."""
    return [
        _section(number, record.feeding_zones)
        for number, record in enumerate(analyses, start=1)
        if record.feeding_zones is not None
    ]


def _section(number: int, zones: FeedingZonesRecord) -> str:
    # html.py imports this module; its helpers are imported here to avoid a cycle.
    from mrfoundry.report.html import _e, _mm, _table, _warnings_block

    rows = [
        ("Method", f"{_e(zones.method)} v{_e(zones.version)} (geometric method)"),
        ("Minimum prominence", _mm(zones.min_prominence_m)),
        ("Feeding zones", _e(zones.zone_count)),
        ("Zone label file", _label_file(zones)),
    ]
    parts = [
        f'<h2 id="feeding-zones-{number}">Hot spots and feeding zones (analysis {number})</h2>',
        f'<p class="note">{_e(_LIMITS_NOTE)}</p>',
        f'<p class="note">{_e(_SOURCE_NOTE)}</p>',
        _table(rows),
        _zone_table(zones.hot_spots),
        f'<p class="note">{_e(_K_NOTE)}</p>',
        _connection_table(zones.connections),
        "<h3>Warnings of the hot spots and zones</h3>",
        _warnings_block(zones.warnings),
    ]
    for spot in zones.hot_spots:
        if spot.warnings:
            parts.append(f"<h3>Warnings of zone {_e(spot.zone)}</h3>")
            parts.append(_warnings_block(spot.warnings))
    return "\n".join(parts)


def _label_file(zones: FeedingZonesRecord) -> str:
    if zones.results_file is None:
        return "none"
    return f"<code>{_esc(zones.results_file)}</code>"


def _zone_table(spots: list[HotSpotRecord]) -> str:
    if not spots:
        return "<p>No hot spot is stored.</p>"
    head = "".join(f'<th style="width:auto">{_esc(h)}</th>' for h in _HEADERS)
    body = "".join(_zone_row(spot) for spot in spots)
    return f"<table><tr>{head}</tr>{body}</table>"


def _zone_row(spot: HotSpotRecord) -> str:
    from mrfoundry.report.html import _area, _mm, _volume

    cells = [
        _esc(spot.zone),
        _vector_mm(spot.position_m),
        _esc(_index(spot.index)),
        _esc(_index(spot.peak_index)),
        _vector_mm(spot.core_centroid_m),
        _mm(spot.inscribed_radius_m),
        "none (highest of its body)" if spot.prominence_m is None else _mm(spot.prominence_m),
        _volume(spot.volume_m3),
        "undefined" if spot.modulus_m is None else _mm(spot.modulus_m),
        _area(spot.cooling_area_m2),
        _area(spot.contact_area_m2),
        "n/a" if spot.shape_factor is None else _esc(format_significant(spot.shape_factor)),
        _esc(len(spot.warnings)),
    ]
    return "<tr>" + "".join(f"<td>{cell}</td>" for cell in cells) + "</tr>"


def _connection_table(connections: list[ZoneConnectionRecord]) -> str:
    from mrfoundry.report.html import _mm

    if not connections:
        return "<h3>Necks between zones</h3><p>No neck is stored.</p>"
    rows = "".join(
        f"<tr><td>{_esc(c.zone_a)}</td><td>{_esc(c.zone_b)}</td><td>{_mm(c.neck_radius_m)}</td></tr>"
        for c in connections
    )
    head = "".join(
        f'<th style="width:auto">{_esc(h)}</th>' for h in ("Zone", "Zone", "Neck radius")
    )
    return f"<h3>Necks between zones</h3><table><tr>{head}</tr>{rows}</table>"


def _vector_mm(vector: Iterable[float]) -> str:
    return _esc(", ".join(format_significant(m_to_mm(c)) for c in vector)) + " mm"


def _index(index: Iterable[int]) -> str:
    return "(" + ", ".join(str(i) for i in index) + ")"


def _esc(value: object) -> str:
    from mrfoundry.report.html import _e

    return _e(value)
