"""Self-contained HTML page that lists the risers and the parts of a gating system.

The page is for the people who make the pattern: number, sizes, position and volume of each part. It
has the styles of the project report: inline CSS, no script and nothing loaded from the network. A
project does not store these lists, so the page is not part of the project report and says so. It
names the model file with its SHA-256 and the length unit it was read in, the build commit and the
app version, as the page of a gating calculation does (:mod:`mrfoundry.report.gating_page`).

The caller gives plain values and the volumes. Nothing is calculated here but the units of the
display. There is no sum of the volumes: parts can overlap, and the page says so.

Every length is in millimeters. On a screen the exact SI value is in the tooltip. The print variant
(``for_print=True``, for a PDF) does not print it in parentheses as the other pages do: a second
unit beside every size is a trap for somebody who reads the page at a machine.

Every text from the caller goes through :func:`~mrfoundry.report.html.escape_bidi_closed`.
"""

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final

from mrfoundry.core.risers import RiserSpec
from mrfoundry.core.units import (
    LENGTH_ZERO_BELOW_M,
    VECTOR_COMPONENT_ZERO_BELOW,
    display_zero,
    format_significant,
    m3_to_cm3,
    m_to_mm,
)
from mrfoundry.report.gating_page import _length_unit
from mrfoundry.report.html import (
    _DOCUMENT_END,
    _FOR_PRINT,
    _document_start,
    _header_row,
    _table,
    _table_open,
)
from mrfoundry.report.html import escape_bidi_closed as _e

__all__ = ["ListedPart", "ListedRiser", "PartVolume", "render_parts_page"]

Vector3 = tuple[float, float, float]

_ROUNDED_NOTE: Final = "Numbers are rounded to six significant digits"
_EXACT_NOTE: Final = (
    "; the exact SI value is in the <code>data-si</code> attribute and the tooltip of the number"
)
_MODEL_SIZES_NOTE: Final = (
    "These are the sizes of the model. They have no allowance for shrinkage and none for "
    "machining, and no draft except the one that is listed with a part."
)
_NO_SUM_NOTE: Final = (
    "Each volume is that of the part alone. There is no sum, because parts can overlap each other "
    "or reach into the casting, and a sum would count that metal twice."
)
_POSITIONS: Final = (
    "x, y and z in mm from the origin of the casting model, along the axes of that model"
)
_BASE_POINT_NOTE: Final = (
    "The base point is the center of the end of the neck at the casting, or of the body for a "
    "riser without a neck. The axis points from there into the riser; neck and body stand on it "
    "one after the other. The volume is that of both, as full cylinders."
)
_DIRECTIONS_NOTE: Final = "Axes and directions are vectors of length 1 and have no unit."
_RISER_COLUMNS: Final = (
    "No.",
    "ID",
    "Kind",
    "Body (mm)",
    "Neck (mm)",
    "Base point (mm)",
    "Axis",
    "Volume (cm3)",
)
_PART_COLUMNS: Final = ("Part", "Sizes", "Points and directions", "Volume (cm3)")


@dataclass(frozen=True)
class PartVolume:
    """The volume of one part alone, or why there is none.

    Attributes:
        volume_m3: The volume, a finite number above 0, or ``None``.
        reason: Why there is no volume, as text; empty when there is one.
    """

    volume_m3: float | None
    reason: str = ""

    def __post_init__(self) -> None:
        if self.volume_m3 is None:
            if not self.reason:
                raise ValueError("a part without a volume needs a reason")
        elif self.reason or not (math.isfinite(self.volume_m3) and self.volume_m3 > 0.0):
            raise ValueError(f"not a volume without a reason: {self!r}")


@dataclass(frozen=True)
class ListedRiser:
    """One riser of the page. Its number is its place in the list, from 1."""

    spec: RiserSpec
    volume: PartVolume


@dataclass(frozen=True)
class ListedPart:
    """One part of the gating system.

    Attributes:
        name: What the part is, with its number if there can be several: ``"Ingate 1"``.
        lengths_m: The label and the value of each size.
        angles_rad: The same for angles, which the page shows in degrees.
        points_m: The label and the coordinates of each point of the part.
        directions: The label and the unit vector of each direction.
        volume: The volume of the part alone.
        note: What the reader has to know about the sizes and the points. It stands above the table,
            once for all parts that have the same one, so it names the kind of part.
    """

    name: str
    lengths_m: Sequence[tuple[str, float]]
    points_m: Sequence[tuple[str, Vector3]]
    directions: Sequence[tuple[str, Vector3]]
    volume: PartVolume
    angles_rad: Sequence[tuple[str, float]] = ()
    note: str = ""


def render_parts_page(
    risers: Sequence[ListedRiser],
    parts: Sequence[ListedPart],
    *,
    project_name: str,
    model_path: str,
    model_sha256: str,
    model_length_unit: str,
    model_scale_to_m: float,
    model_unit_assumed: bool,
    mold_top: str | None,
    listed_at: datetime,
    build_commit: str,
    app_version: str,
    for_print: bool = False,
) -> str:
    """Return the HTML document that lists ``risers`` and ``parts``.

    The same arguments give the same text.

    Args:
        risers: The risers, in the order of their numbers.
        parts: The parts of the gating system.
        project_name: The name of the project.
        model_path: The path of its casting model in the project, e.g. ``"input/part.stl"``.
        model_sha256: SHA-256 (hex) of that model file.
        model_length_unit: The length unit that file was read in, e.g. ``"mm"``.
        model_scale_to_m: Length of one ``model_length_unit`` in meters.
        model_unit_assumed: Whether the import assumed that unit.
        mold_top: The direction of the model that is up in the mold, as text, or ``None``.
        listed_at: When the lists held these parts, with a time zone.
        build_commit: The commit of the program that makes the page.
        app_version: The version of that program.
        for_print: Return the variant for a renderer without tooltips (a PDF).

    Raises:
        ValueError: There is neither a riser nor a part, or ``listed_at`` has no time zone.
    """
    if not risers and not parts:
        raise ValueError("there is neither a riser nor a part to list")
    if listed_at.tzinfo is None:
        raise ValueError("listed_at needs a time zone")
    token = _FOR_PRINT.set(for_print)
    try:
        moment = f"{listed_at.astimezone(UTC):%Y-%m-%d %H:%M:%S} UTC"
        top = "not set in the project" if mold_top is None else f"{mold_top} of the casting model"
        return "\n".join(
            [
                _document_start(f"{_e(project_name)} - mrFOUNDRY parts list"),
                f"<h1>{_e(project_name)}</h1>",
                '<p class="note">mrFOUNDRY Cast Design - list of the risers and the parts of the '
                "gating system. The lists are not stored in the project: this page shows what the "
                "window of the program held at the time below, and a later change there does not "
                f"change the page. {_ROUNDED_NOTE}{'' if for_print else _EXACT_NOTE}.</p>",
                f"<p><strong>{_MODEL_SIZES_NOTE}</strong></p>",
                "<h2>Casting, units and positions</h2>",
                _table(
                    [
                        ("Project name", _e(project_name)),
                        ("Model file of the casting", f"<code>{_e(model_path)}</code>"),
                        ("Model file SHA-256", f"<code>{_e(model_sha256)}</code>"),
                        (
                            "Input length unit",
                            _length_unit(
                                model_length_unit, model_scale_to_m, assumed=model_unit_assumed
                            ),
                        ),
                        ("Unit of all sizes", "mm; volumes are in cm3 and angles in degrees"),
                        ("Positions", _POSITIONS),
                        ("Up in the mold (mold top)", _e(top)),
                        ("Lists as of", _e(moment)),
                    ]
                ),
                f"<p>{_NO_SUM_NOTE} {_DIRECTIONS_NOTE}</p>",
                "<h2>Risers</h2>",
                _risers(risers),
                "<h2>Gating system</h2>",
                _parts(parts),
                "<h2>Software versions</h2>",
                _table(
                    [
                        ("Build commit", f"<code>{_e(build_commit)}</code>"),
                        ("App version (mrf-app)", _e(app_version)),
                    ]
                ),
                _DOCUMENT_END,
            ]
        )
    finally:
        _FOR_PRINT.reset(token)


def _risers(risers: Sequence[ListedRiser]) -> str:
    if not risers:
        return "<p>The list of risers was empty.</p>"
    # A sleeve is no geometry, so there is a column only when a riser has one.
    has_sleeve = any(riser.spec.sleeve_id is not None for riser in risers)
    rows = []
    for number, riser in enumerate(risers, start=1):
        size, neck = riser.spec.dimensions, riser.spec.dimensions.neck
        cells = [
            str(number),
            _e(riser.spec.id),
            _e(riser.spec.kind),
            _cylinder(size.body_d_m, size.body_h_m),
            "no neck" if neck is None else _cylinder(neck.d_m, neck.h_m),
            _by_axis(_point(riser.spec.placement.base_m)),
            _by_axis(_direction(riser.spec.placement.axis)),
            _volume(riser.volume),
        ]
        if has_sleeve:
            cells.append("none" if riser.spec.sleeve_id is None else _e(riser.spec.sleeve_id))
        rows.append(cells)
    columns = (*_RISER_COLUMNS, "Sleeve ID") if has_sleeve else _RISER_COLUMNS
    return f"<p>{_BASE_POINT_NOTE}</p>{_grid(columns, rows)}"


def _cylinder(d_m: float, h_m: float) -> str:
    return f"diameter {_length(d_m)}<br>height {_length(h_m)}"


def _by_axis(components: Sequence[str]) -> str:
    """One component on each line: side by side, a PDF breaks long ones between their digits."""
    return "<br>".join(f"{name} {text}" for name, text in zip("xyz", components, strict=True))


def _parts(parts: Sequence[ListedPart]) -> str:
    if not parts:
        return "<p>The list of the parts of the gating system was empty.</p>"
    rows = []
    for part in parts:
        sizes = [f"{_e(label)}: {_length(value_m)} mm" for label, value_m in part.lengths_m]
        sizes += [f"{_e(label)}: {_angle(rad)} degrees" for label, rad in part.angles_rad]
        places = [
            f"{_e(label)}: {', '.join(_point(point_m))} mm" for label, point_m in part.points_m
        ]
        places += [
            f"{_e(label)}: {', '.join(_direction(vector))}" for label, vector in part.directions
        ]
        rows.append([_e(part.name), "<br>".join(sizes), "<br>".join(places), _volume(part.volume)])
    # Above the table and once for parts with the same note, such as the ingates.
    notes = dict.fromkeys(part.note for part in parts if part.note)
    listed = "".join(f"<li>{_e(note)}</li>" for note in notes)
    return (f"<ul>{listed}</ul>" if listed else "") + _grid(_PART_COLUMNS, rows)


def _grid(columns: Iterable[str], rows: Iterable[Iterable[str]]) -> str:
    """A table with a header row; ``columns`` are plain text and the cells HTML."""
    body = "".join("<tr>" + "".join(f"<td>{cell}</td>" for cell in row) + "</tr>" for row in rows)
    return f"{_table_open()}{_header_row(columns)}{body}</table>"


def _number(value_si: float, shown: float, unit_si: str) -> str:
    """A number without its unit, which stands beside it or in the head of its column."""
    text = _e(format_significant(display_zero(shown)))
    if _FOR_PRINT.get():
        return text
    si = _e(f"{value_si!r} {unit_si}")
    return f'<span data-si="{si}" title="{si}">{text}</span>'


def _length(length_m: float) -> str:
    return _number(length_m, m_to_mm(length_m), "m")


def _angle(angle_rad: float) -> str:
    return _number(angle_rad, math.degrees(angle_rad), "rad")


def _point(point_m: Vector3) -> list[str]:
    return [
        _number(value_m, m_to_mm(display_zero(value_m, LENGTH_ZERO_BELOW_M)), "m")
        for value_m in point_m
    ]


def _direction(vector: Vector3) -> list[str]:
    return [
        format_significant(display_zero(component, VECTOR_COMPONENT_ZERO_BELOW))
        for component in vector
    ]


def _volume(volume: PartVolume) -> str:
    if volume.volume_m3 is None:
        return f"no volume: {_e(volume.reason)}"
    return _number(volume.volume_m3, m3_to_cm3(volume.volume_m3), "m3")
