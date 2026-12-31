"""Rows of the riser table, converted to and from :class:`~mrfoundry.core.risers.RiserSpec`.

:class:`RiserRow` is one riser as the GUI shows and edits it. :func:`row_from_spec` turns a
spec into a row; :func:`spec_from_row` turns an edited row back into a spec, or into a list of
:class:`RiserRowMessage` that say which field is wrong and why, instead of a raw pydantic
``ValidationError``. The module has no Qt, no ``tr()`` and no state: the panel that shows the
table translates its headers and messages.

Units (rule 1): a spec is in SI; the lengths of a row (body and neck diameters and heights,
the base point) are in millimeters. The conversions happen here, with
:func:`mrfoundry.core.units.m_to_mm` and :func:`mrfoundry.core.units.mm_to_m`, and nowhere
else in this module. The axis is a direction without a unit and is not converted.

Round trip: ``spec_from_row(row_from_spec(spec))`` equals ``spec`` when every length of the
spec survives ``mm_to_m(m_to_mm(length_m))`` unchanged. That holds for lengths entered as
decimal millimeters (``0.05`` m, ``0.0125`` m), but a float in meters may come back one
rounding step away (multiplying by 1000 and dividing by 1000 round twice).

The module adds no numeric defaults (those belong to the riser rules) and does not normalize
the axis: the spec does, so a row read back from it shows the unit vector.
"""

from __future__ import annotations

import math
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final, get_args

from pydantic import ValidationError

from mrfoundry.core.constants import SourceRef
from mrfoundry.core.risers import RISER_ID_PATTERN, RiserKind, RiserSpec
from mrfoundry.core.units import m_to_mm, mm_to_m

__all__ = [
    "RiserRow",
    "RiserRowMessage",
    "row_from_spec",
    "spec_from_row",
]

_COMPONENTS: Final = ("x", "y", "z")
"""Names of the three components of a point or a direction, in order."""

_RISER_KINDS: Final[tuple[str, ...]] = get_args(RiserKind)

_LENGTH_FIELDS: Final = {
    "body_d_mm": "body diameter",
    "body_h_mm": "body height",
    "neck_d_mm": "neck diameter",
    "neck_h_mm": "neck height",
}
"""Row fields that hold a length in millimeters, with the name a message uses for them."""

_SPEC_TO_ROW_FIELD: Final[dict[tuple[int | str, ...], str]] = {
    ("id",): "id",
    ("kind",): "kind",
    ("dimensions", "body_d_m"): "body_d_mm",
    ("dimensions", "body_h_m"): "body_h_mm",
    ("dimensions", "neck", "d_m"): "neck_d_mm",
    ("dimensions", "neck", "h_m"): "neck_h_mm",
    ("placement", "base_m"): "base_mm",
    ("placement", "axis"): "axis",
}
"""Row field of each location in a :class:`RiserSpec`, for messages of the spec itself."""


@dataclass(frozen=True)
class RiserRow:
    """One riser as the GUI shows and edits it, lengths in millimeters.

    The values are not checked here: a row may hold any numbers the user entered, and
    :func:`spec_from_row` says what is wrong with them. Parsing the typed text into numbers
    (and an empty neck cell into ``None``) is the job of the widget; the fields must have
    the types below, and the base point and the axis exactly three components.

    Attributes:
        id: Id of the riser, lowercase ``snake_case``
            (:data:`~mrfoundry.core.risers.RISER_ID_PATTERN`).
        kind: ``"open"`` or ``"blind"`` (:data:`~mrfoundry.core.risers.RiserKind`).
        body_d_mm: Diameter of the riser body, mm.
        body_h_mm: Height of the riser body along the axis, mm.
        neck_d_mm: Diameter of the neck, mm, or ``None`` (empty) for no neck.
        neck_h_mm: Height of the neck along the axis, mm, or ``None`` (empty) for no neck.
            Both neck fields are filled or both are empty.
        base_mm: ``x``, ``y`` and ``z`` of the base point in the coordinates of the casting
            model, mm.
        axis: ``x``, ``y`` and ``z`` of the direction of the riser axis, of any length but zero.
        sleeve_id: Id of the sleeve, carried unchanged from the spec; not a table column.
        sources: Citations of the spec, carried unchanged; not a table column.
    """

    id: str
    kind: str
    body_d_mm: float
    body_h_mm: float
    neck_d_mm: float | None
    neck_h_mm: float | None
    base_mm: tuple[float, float, float]
    axis: tuple[float, float, float]
    sleeve_id: str | None = None
    sources: tuple[SourceRef, ...] = ()


@dataclass(frozen=True)
class RiserRowMessage:
    """What is wrong with one field of a :class:`RiserRow`.

    Attributes:
        field: Name of the :class:`RiserRow` attribute, for example ``"neck_h_mm"``.
        text: The problem as a sentence for the user, in English.
    """

    field: str
    text: str


def row_from_spec(spec: RiserSpec) -> RiserRow:
    """Return the row of ``spec``, lengths in millimeters."""
    neck = spec.dimensions.neck
    base_x_m, base_y_m, base_z_m = spec.placement.base_m
    return RiserRow(
        id=spec.id,
        kind=spec.kind,
        body_d_mm=m_to_mm(spec.dimensions.body_d_m),
        body_h_mm=m_to_mm(spec.dimensions.body_h_m),
        neck_d_mm=None if neck is None else m_to_mm(neck.d_m),
        neck_h_mm=None if neck is None else m_to_mm(neck.h_m),
        base_mm=(m_to_mm(base_x_m), m_to_mm(base_y_m), m_to_mm(base_z_m)),
        axis=spec.placement.axis,
        sleeve_id=spec.sleeve_id,
        sources=spec.sources,
    )


def spec_from_row(row: RiserRow) -> RiserSpec | list[RiserRowMessage]:
    """Return the spec of ``row``, or the messages that say why the row is not a valid spec.

    Every wrong field gets a message, not only the first one; a field gets at most one
    message from these checks. A neck with only one of its two fields filled is a message for
    the empty field. A zero axis is reported with the message of
    :class:`~mrfoundry.core.risers.RiserPlacement`, which normalizes any other axis.
    """
    messages = _row_messages(row)
    neck = _neck(row)
    data = {
        "id": row.id,
        "kind": row.kind,
        "dimensions": {
            "body_d_m": mm_to_m(row.body_d_mm),
            "body_h_m": mm_to_m(row.body_h_mm),
            "neck": None if neck is None else {"d_m": neck[0], "h_m": neck[1]},
        },
        "placement": {
            "base_m": tuple(mm_to_m(value_mm) for value_mm in row.base_mm),
            "axis": row.axis,
        },
        "sleeve_id": row.sleeve_id,
        "sources": row.sources,
    }
    try:
        spec = RiserSpec.model_validate(data)
    except ValidationError as error:
        messages.extend(_spec_messages(error, {message.field for message in messages}))
        return messages
    # A half-filled neck passes the spec as "no neck", but it is still an error of the row.
    return messages or spec


def _row_messages(row: RiserRow) -> list[RiserRowMessage]:
    """Return the messages for the checks that read better in row terms than in spec terms."""
    messages: list[RiserRowMessage] = []
    if not re.fullmatch(RISER_ID_PATTERN, row.id):
        messages.append(
            RiserRowMessage(
                "id",
                f"The id {row.id!r} must start with a lowercase letter and contain only "
                "lowercase letters, digits and underscores.",
            )
        )
    if row.kind not in _RISER_KINDS:
        allowed = " or ".join(repr(kind) for kind in _RISER_KINDS)
        messages.append(RiserRowMessage("kind", f"The kind {row.kind!r} must be {allowed}."))
    for field, name in _LENGTH_FIELDS.items():
        value_mm: float | None = getattr(row, field)
        if value_mm is not None:
            text = _length_problem(name, value_mm)
            if text is not None:
                messages.append(RiserRowMessage(field, text))
    if (row.neck_d_mm is None) != (row.neck_h_mm is None):
        filled, empty = ("neck_d_mm", "neck_h_mm")
        if row.neck_d_mm is None:
            filled, empty = empty, filled
        messages.append(
            RiserRowMessage(
                empty,
                f"The {_LENGTH_FIELDS[empty]} is empty but the {_LENGTH_FIELDS[filled]} is "
                "not: fill both for a neck, or leave both empty for no neck.",
            )
        )
    messages.extend(_vector_messages("base_mm", "base point", row.base_mm))
    messages.extend(_vector_messages("axis", "axis", row.axis))
    return messages


def _length_problem(name: str, value_mm: float) -> str | None:
    """Return what is wrong with a length in millimeters, or ``None`` if it is usable."""
    if isinstance(value_mm, bool) or not math.isfinite(value_mm):
        return f"The {name} must be a finite number of millimeters, got {value_mm!r}."
    # A positive length too small for a float in meters becomes 0.0 there; report it here.
    if value_mm <= 0.0 or mm_to_m(value_mm) <= 0.0:
        return f"The {name} must be greater than 0 mm, got {value_mm!r} mm."
    return None


def _vector_messages(field: str, name: str, values: Sequence[float]) -> list[RiserRowMessage]:
    """Return one message for the non-finite components of a point or a direction, if any."""
    bad = [
        component
        for component, value in zip(_COMPONENTS, values, strict=True)
        if not math.isfinite(value)
    ]
    if not bad:
        return []
    return [RiserRowMessage(field, f"{', '.join(bad)} of the {name} must be a finite number.")]


def _neck(row: RiserRow) -> tuple[float, float] | None:
    """Return the neck diameter and height in meters, or ``None`` unless both are filled."""
    if row.neck_d_mm is None or row.neck_h_mm is None:
        return None
    return mm_to_m(row.neck_d_mm), mm_to_m(row.neck_h_mm)


def _spec_messages(error: ValidationError, reported: set[str]) -> list[RiserRowMessage]:
    """Return one message per row field the spec rejected, skipping fields in ``reported``."""
    messages: list[RiserRowMessage] = []
    for detail in error.errors():
        field = _row_field(detail["loc"])
        if field in reported:
            continue
        reported.add(field)
        if detail["type"] == "value_error":
            text = str(detail["ctx"]["error"])
            text = text[:1].upper() + text[1:] + "."
        else:
            text = f"{detail['msg']}."
        messages.append(RiserRowMessage(field, text))
    return messages


def _row_field(loc: tuple[int | str, ...]) -> str:
    """Return the row field of a location in a :class:`RiserSpec`, or the joined location."""
    for length in range(len(loc), 0, -1):
        field = _SPEC_TO_ROW_FIELD.get(loc[:length])
        if field is not None:
            return field
    return ".".join(str(part) for part in loc)
