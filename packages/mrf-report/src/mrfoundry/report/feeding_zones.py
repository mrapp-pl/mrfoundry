"""Report section "Hot spots and feeding zones", rendered from the stored record only.

The section shows what ``AnalysisRecord.feeding_zones`` holds (schema 4, ADR 0011,
proposed): the methods and their versions, the prominence threshold, one row per hot spot and
feeding zone, the necks between touching zones and the warnings. Nothing is recomputed:
every number is the stored value in the display unit (mm, cm3, cm2). An analysis without a
record (``feeding_zones`` is ``None``, for example a project migrated from schema 3) gets no
section at all.

The geometric method is a first approximation and the section says so: it works on the
distance field of the voxel model, so corner overheating, cores and chills are not modeled.
"""

from collections.abc import Iterable, Sequence

from mrfoundry.core.units import format_significant
from mrfoundry.project import (
    AnalysisRecord,
    FeedingZonesRecord,
    HotSpotRecord,
    ZoneConnectionRecord,
)
from mrfoundry.report.html import (
    _RISER_MODULUS_QUANTITIES,
    _area,
    _exact,
    _header_row,
    _mm,
    _table,
    _table_open,
    _volume,
    _warnings_block,
    zone_moduli_note,
)
from mrfoundry.report.html import escape_bidi_closed as _e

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
_UNKNOWN = "not known"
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
_NECK_HEADERS = (
    "Zones",
    "Neck radius",
    "True radius smaller by up to",
    "True radius larger by up to",
    "Note",
)


def feeding_zones_sections(analyses: Iterable[AnalysisRecord]) -> list[str]:
    """One section per analysis that stores feeding zones; none for the others."""
    return [
        _section(number, record.feeding_zones)
        for number, record in enumerate(analyses, start=1)
        if record.feeding_zones is not None
    ]


def _section(number: int, zones: FeedingZonesRecord) -> str:
    shortfall_m = zones.max_radius_shortfall_m
    rows = [
        ("Method", f"{_e(zones.method)} v{_e(zones.version)} (geometric method)"),
        ("Modulus method", f"{_e(zones.modulus_method)} v{_e(zones.modulus_version)}"),
        *zone_moduli_note(zones),
        ("Minimum prominence", _mm(zones.min_prominence_m)),
        (
            "Largest sphere larger than the inscribed radius by up to",
            _UNKNOWN
            if shortfall_m is None
            else f"{_mm(shortfall_m)} (because of the voxel grid, for every zone)",
        ),
        ("Feeding zones", _exact(zones.zone_count)),
        ("Zone label file", _label_file(zones)),
    ]
    parts = [
        f'<h2 id="feeding-zones-{number}">Hot spots and feeding zones (analysis {number})</h2>',
        f'<p class="note">{_e(_LIMITS_NOTE)}</p>',
        f'<p class="note">{_e(_SOURCE_NOTE)}</p>',
        "<h3>Warnings of the hot spots and zones</h3>",
        _warnings_block(zones.warnings),
        _table(rows),
        _zone_table(zones.hot_spots),
        f'<p class="note">{_e(_K_NOTE)}</p>',
        "<h3>Necks between zones</h3>",
        _neck_table(zones.connections),
    ]
    for spot in zones.hot_spots:
        if spot.warnings:
            parts.append(f"<h3>Warnings of zone {spot.zone}</h3>")
            parts.append(_warnings_block(spot.warnings))
    return "\n".join(parts)


def _label_file(zones: FeedingZonesRecord) -> str:
    return "none" if zones.results_file is None else f"<code>{_e(zones.results_file)}</code>"


def _data_table(headers: Iterable[str], rows: Iterable[Sequence[str]]) -> str:
    """A table with one header row; the cells of ``rows`` are HTML."""
    body = "".join("<tr>" + "".join(f"<td>{cell}</td>" for cell in row) + "</tr>" for row in rows)
    return f"{_table_open()}{_header_row(headers)}{body}</table>"


def _zone_table(spots: Sequence[HotSpotRecord]) -> str:
    if not spots:
        return "<p>No hot spot is stored.</p>"
    return _data_table(_HEADERS, map(_zone_cells, spots))


def _zone_cells(spot: HotSpotRecord) -> tuple[str, ...]:
    return (
        str(spot.zone),
        _vector_mm(spot.position_m),
        _index(spot.index),
        _index(spot.peak_index),
        _vector_mm(spot.core_centroid_m),
        _mm(spot.inscribed_radius_m),
        "none (highest of its body)" if spot.prominence_m is None else _mm(spot.prominence_m),
        _volume(spot.volume_m3),
        _modulus(spot),
        _area(spot.cooling_area_m2),
        _area(spot.contact_area_m2),
        "n/a"
        if spot.shape_factor is None
        else _exact(spot.shape_factor, shown=format_significant(spot.shape_factor)),
        _exact(len(spot.warnings)),
    )


def _modulus(spot: HotSpotRecord) -> str:
    """The modulus V/A; a riser sized from it can be too small when a warning says so."""
    text = "undefined" if spot.modulus_m is None else _mm(spot.modulus_m)
    if any(warning.quantity in _RISER_MODULUS_QUANTITIES for warning in spot.warnings):
        text += " (not for a riser: see the warnings)"
    return text


def _neck_table(connections: Sequence[ZoneConnectionRecord]) -> str:
    if not connections:
        return "<p>No neck is stored.</p>"
    return _data_table(_NECK_HEADERS, map(_neck_cells, connections))


def _neck_cells(neck: ZoneConnectionRecord) -> tuple[str, ...]:
    below_m, above_m = neck.neck_radius_uncertainty_m, neck.neck_radius_uncertainty_above_m
    # As ZoneConnection.connection_shown of mrfoundry.analysis.hot_spots.
    unclear = below_m is not None and below_m >= neck.neck_radius_m
    return (
        f"{neck.zone_a} and {neck.zone_b}",
        _mm(neck.neck_radius_m),
        _UNKNOWN if below_m is None else _mm(below_m),
        _UNKNOWN if above_m is None else _mm(above_m),
        "the voxel grid cannot tell whether the zones are connected here" if unclear else "",
    )


def _vector_mm(vector: Iterable[float]) -> str:
    return ", ".join(_mm(component) for component in vector)


def _index(index: Iterable[int]) -> str:
    return "(" + ", ".join(str(i) for i in index) + ")"
