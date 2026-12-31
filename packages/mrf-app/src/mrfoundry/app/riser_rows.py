"""Rows of the riser table, converted to and from :class:`~mrfoundry.core.risers.RiserSpec`.

:class:`RiserRow` is one riser as the GUI shows and edits it. :func:`row_from_spec` turns a
spec into a row; :func:`spec_from_row` turns an edited row back into a spec, or into a list of
:class:`RiserRowMessage` that say which field is wrong and why, instead of a raw pydantic
``ValidationError``. The module has no Qt, no ``tr()`` and no state: the panel that shows the
table translates its headers and messages. For that a message has a :class:`RiserProblem` and the
values of its sentence besides the sentence in English.

A field that is not filled in is ``None`` (or an empty text) in a row and gives a "missing"
message. :func:`duplicate_id_messages` checks what one row cannot tell: that no two risers of a
list have the same id.

Units (rule 1): a spec is in SI; the lengths of a row (body and neck diameters and heights,
the base point) are in millimeters. The conversions happen here, with
:func:`mrfoundry.core.units.m_to_mm` and :func:`mrfoundry.core.units.mm_to_m`, and nowhere
else in this module. The axis is a direction without a unit and is not converted.

Round trip: ``spec_from_row(row_from_spec(spec))`` equals ``spec`` when every length of the
spec survives ``mm_to_m(m_to_mm(length_m))`` unchanged. That holds for lengths entered as
decimal millimeters (``0.05`` m, ``0.0125`` m), but a float in meters may come back one
rounding step away (multiplying by 1000 and dividing by 1000 round twice). With the spec that the
row was made from as ``original``, :func:`spec_from_row` takes every length that was not changed
from it, so the round trip is exact for every spec.

The module also gives the volume of a riser (:func:`riser_volume_m3`), which is geometry only.

The module adds no numeric defaults (those belong to the riser rules) and does not normalize
the axis: the spec does, so a row read back from it shows the unit vector.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from dataclasses import field as dataclass_field
from enum import Enum, auto
from typing import Final, get_args

from pydantic import ValidationError

from mrfoundry.core.constants import SourceRef
from mrfoundry.core.risers import RISER_ID_PATTERN, RiserKind, RiserPlacement, RiserSpec
from mrfoundry.core.units import m_to_mm, mm_to_m

__all__ = [
    "RiserProblem",
    "RiserRow",
    "RiserRowMessage",
    "duplicate_id_messages",
    "riser_volume_m3",
    "row_from_spec",
    "spec_from_row",
    "unit_axis",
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

_NECK_FIELDS: Final = ("neck_d_mm", "neck_h_mm")
"""The two length fields that are both filled or both empty."""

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
    (and an empty cell into ``None``) is the job of the widget; the fields must have
    the types below, and the base point and the axis exactly three components. ``None`` and an
    empty id or kind stand for a value that is missing, except in the neck fields.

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
    body_d_mm: float | None
    body_h_mm: float | None
    neck_d_mm: float | None
    neck_h_mm: float | None
    base_mm: tuple[float | None, float | None, float | None]
    axis: tuple[float | None, float | None, float | None]
    sleeve_id: str | None = None
    sources: tuple[SourceRef, ...] = ()


class RiserProblem(Enum):
    """What a :class:`RiserRowMessage` says, with the keys of its ``values``."""

    MISSING = auto()
    """The field is empty; no values."""
    MISSING_COMPONENTS = auto()
    """``components`` of the base point or the axis are empty."""
    BAD_ID = auto()
    """``id`` does not have the form of an id."""
    DUPLICATE_ID = auto()
    """``id`` is also the id of the riser with the number ``other``, counted from 1."""
    BAD_KIND = auto()
    """``kind`` is not one of the kinds."""
    NOT_FINITE = auto()
    """The length ``value`` is no finite number."""
    NOT_POSITIVE = auto()
    """The length ``value`` is not above 0."""
    HALF_NECK = auto()
    """The field is empty, but the other one of the neck is not; no values."""
    NOT_FINITE_COMPONENTS = auto()
    """``components`` of the base point or the axis are no finite numbers."""
    ZERO_AXIS = auto()
    """The axis is the zero vector; no values."""
    OTHER = auto()
    """What the spec says, as ``reason``: a text in English that this module does not know."""


@dataclass(frozen=True)
class RiserRowMessage:
    """What is wrong with one field of a :class:`RiserRow`.

    Attributes:
        field: Name of the :class:`RiserRow` attribute, for example ``"neck_h_mm"``.
        text: The problem as a sentence for the user, in English.
        problem: What the sentence says, for a translation of it.
        values: The values in the sentence, by the keys that :class:`RiserProblem` names.
        components: Which of ``x``, ``y`` and ``z`` of the base point or the axis are wrong;
            empty when the field is wrong as a whole.
    """

    field: str
    text: str
    problem: RiserProblem = dataclass_field(default=RiserProblem.OTHER, compare=False)
    values: Mapping[str, str] = dataclass_field(default_factory=dict, compare=False)
    components: tuple[str, ...] = dataclass_field(default=(), compare=False)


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


def spec_from_row(
    row: RiserRow, original: RiserSpec | None = None
) -> RiserSpec | list[RiserRowMessage]:
    """Return the spec of ``row``, or the messages that say why the row is not a valid spec.

    Every wrong field gets a message, not only the first one; a field gets at most one
    message from these checks. A neck with only one of its two fields filled is a message for
    the empty field. A zero axis is reported with the message of
    :class:`~mrfoundry.core.risers.RiserPlacement`, which normalizes any other axis.

    ``original`` is the spec that the row was made from, if there is one: a length that is still
    the one of its row is taken from it unchanged (see "Round trip" in the module docstring).
    """
    messages = _row_messages(row)
    known_m: dict[str, _Known] = {}
    known_base: Sequence[_Known] = (_UNKNOWN,) * len(_COMPONENTS)
    if original is not None:
        before = row_from_spec(original)
        size, neck = original.dimensions, original.dimensions.neck
        known_m = {
            "body_d_mm": (before.body_d_mm, size.body_d_m),
            "body_h_mm": (before.body_h_mm, size.body_h_m),
        }
        if neck is not None:
            known_m["neck_d_mm"] = (before.neck_d_mm, neck.d_m)
            known_m["neck_h_mm"] = (before.neck_h_mm, neck.h_m)
        known_base = tuple(zip(before.base_mm, original.placement.base_m, strict=True))

    def length_m(name: str) -> float | None:
        return _to_m(getattr(row, name), *known_m.get(name, _UNKNOWN))

    has_neck = row.neck_d_mm is not None and row.neck_h_mm is not None
    data = {
        "id": row.id,
        "kind": row.kind,
        "dimensions": {
            "body_d_m": length_m("body_d_mm"),
            "body_h_m": length_m("body_h_mm"),
            "neck": (
                {"d_m": length_m("neck_d_mm"), "h_m": length_m("neck_h_mm")} if has_neck else None
            ),
        },
        "placement": {
            "base_m": tuple(
                _to_m(value_mm, *known)
                for value_mm, known in zip(row.base_mm, known_base, strict=True)
            ),
            "axis": row.axis,
        },
        "sleeve_id": row.sleeve_id,
        "sources": row.sources,
    }
    try:
        spec = RiserSpec.model_validate(data)
    except ValidationError as error:
        reported = {message.field for message in messages}
        messages.extend(_spec_messages(error, reported))
        return messages
    # A half-filled neck passes the spec as "no neck", but it is still an error of the row.
    return messages or spec


def unit_axis(
    axis: tuple[float | None, float | None, float | None],
) -> tuple[float, float, float] | None:
    """Return ``axis`` as the unit vector that a spec holds, or ``None`` if it is not valid."""
    try:
        return RiserPlacement.model_validate({"base_m": (0.0, 0.0, 0.0), "axis": axis}).axis
    except ValidationError:
        return None


def duplicate_id_messages(ids: Sequence[str]) -> dict[int, RiserRowMessage]:
    """Return a message for every id that a riser before it in the list has already.

    The keys are indices into ``ids``. An empty id is missing, not a duplicate.
    """
    first: dict[str, int] = {}
    messages: dict[int, RiserRowMessage] = {}
    for index, riser_id in enumerate(ids):
        if not riser_id:
            continue
        earlier = first.setdefault(riser_id, index)
        if earlier != index:
            other = str(earlier + 1)
            messages[index] = RiserRowMessage(
                "id",
                f"The id {riser_id!r} is also the id of riser {other}: every riser needs an id of "
                "its own.",
                RiserProblem.DUPLICATE_ID,
                {"id": repr(riser_id), "other": other},
            )
    return messages


def riser_volume_m3(spec: RiserSpec) -> float:
    """Return the volume of the body and the neck of ``spec``, both full cylinders, m³.

    The neck stands on the casting and the body on the neck, so the two share no volume. What a
    riser shares with the casting or with another riser is not taken off. The volume of sizes far
    beyond any riser can be infinite or zero.
    """
    size, neck = spec.dimensions, spec.dimensions.neck
    body_m3 = _cylinder_volume_m3(size.body_d_m, size.body_h_m)
    return body_m3 if neck is None else body_m3 + _cylinder_volume_m3(neck.d_m, neck.h_m)


def _cylinder_volume_m3(d_m: float, h_m: float) -> float:
    return math.pi / 4.0 * d_m * d_m * h_m


type _Known = tuple[float | None, float | None]
"""A length of a row in millimeters, with the length in meters that it was made from."""
_UNKNOWN: Final[_Known] = (None, None)


def _to_m(value_mm: float | None, known_mm: float | None, known_m: float | None) -> float | None:
    """Return ``value_mm`` in meters: ``known_m`` when it is still the length ``known_mm``."""
    if value_mm is None:
        return None
    if known_m is not None and value_mm == known_mm:
        return known_m
    return mm_to_m(value_mm)


def _row_messages(row: RiserRow) -> list[RiserRowMessage]:
    """Return the messages for the checks that read better in row terms than in spec terms."""
    messages: list[RiserRowMessage] = []
    if not re.fullmatch(RISER_ID_PATTERN, row.id):
        messages.append(
            RiserRowMessage(
                "id",
                f"The id {row.id!r} must start with a lowercase letter and contain only "
                "lowercase letters, digits and underscores.",
                RiserProblem.BAD_ID,
                {"id": repr(row.id)},
            )
        )
    if not row.kind:
        messages.append(_missing("kind", "kind"))
    elif row.kind not in _RISER_KINDS:
        allowed = " or ".join(repr(kind) for kind in _RISER_KINDS)
        messages.append(
            RiserRowMessage(
                "kind",
                f"The kind {row.kind!r} must be {allowed}.",
                RiserProblem.BAD_KIND,
                {"kind": repr(row.kind)},
            )
        )
    for name, words in _LENGTH_FIELDS.items():
        value_mm: float | None = getattr(row, name)
        if value_mm is not None:
            message = _length_message(name, words, value_mm)
            if message is not None:
                messages.append(message)
        elif name not in _NECK_FIELDS:
            messages.append(_missing(name, words))
    if (row.neck_d_mm is None) != (row.neck_h_mm is None):
        filled, empty = _NECK_FIELDS
        if row.neck_d_mm is None:
            filled, empty = empty, filled
        messages.append(
            RiserRowMessage(
                empty,
                f"The {_LENGTH_FIELDS[empty]} is empty but the {_LENGTH_FIELDS[filled]} is "
                "not: fill both for a neck, or leave both empty for no neck.",
                RiserProblem.HALF_NECK,
            )
        )
    messages.extend(_vector_messages("base_mm", "base point", row.base_mm))
    messages.extend(_vector_messages("axis", "axis", row.axis))
    return messages


def _missing(name: str, words: str) -> RiserRowMessage:
    return RiserRowMessage(name, f"The {words} is missing.", RiserProblem.MISSING)


def _length_message(name: str, words: str, value_mm: float) -> RiserRowMessage | None:
    """Return what is wrong with a length in millimeters, or ``None`` if it is usable."""
    values = {"value": repr(value_mm)}
    if isinstance(value_mm, bool) or not math.isfinite(value_mm):
        text = f"The {words} must be a finite number of millimeters, got {value_mm!r}."
        return RiserRowMessage(name, text, RiserProblem.NOT_FINITE, values)
    # A positive length too small for a float in meters becomes 0.0 there; report it here.
    if value_mm <= 0.0 or mm_to_m(value_mm) <= 0.0:
        text = f"The {words} must be greater than 0 mm, got {value_mm!r} mm."
        return RiserRowMessage(name, text, RiserProblem.NOT_POSITIVE, values)
    return None


def _vector_messages(
    name: str, words: str, values: Sequence[float | None]
) -> list[RiserRowMessage]:
    """Return one message for the wrong components of a point or a direction, if any.

    Components that are no finite numbers go before empty ones.
    """
    named = list(zip(_COMPONENTS, values, strict=True))
    bad = tuple(part for part, value in named if value is not None and not math.isfinite(value))
    if bad:
        listed = ", ".join(bad)
        text = f"{listed} of the {words} must be a finite number."
        problem = RiserProblem.NOT_FINITE_COMPONENTS
        return [RiserRowMessage(name, text, problem, {"components": listed}, bad)]
    empty = tuple(part for part, value in named if value is None)
    if empty:
        listed = ", ".join(empty)
        text = f"Missing from the {words}: {listed}."
        problem = RiserProblem.MISSING_COMPONENTS
        return [RiserRowMessage(name, text, problem, {"components": listed}, empty)]
    return []


def _spec_messages(error: ValidationError, reported: set[str]) -> list[RiserRowMessage]:
    """Return one message per row field the spec rejected, skipping fields in ``reported``."""
    messages: list[RiserRowMessage] = []
    for detail in error.errors():
        name = _row_field(detail["loc"])
        if name in reported:
            continue
        reported.add(name)
        if detail["type"] == "value_error":
            text = str(detail["ctx"]["error"])
            text = text[:1].upper() + text[1:] + "."
        else:
            text = f"{detail['msg']}."
        if name == "axis" and detail["type"] == "value_error":
            messages.append(RiserRowMessage(name, text, RiserProblem.ZERO_AXIS))
            continue
        messages.append(RiserRowMessage(name, text, RiserProblem.OTHER, {"reason": text}))
    return messages


def _row_field(loc: tuple[int | str, ...]) -> str:
    """Return the row field of a location in a :class:`RiserSpec`, or the joined location."""
    for length in range(len(loc), 0, -1):
        field = _SPEC_TO_ROW_FIELD.get(loc[:length])
        if field is not None:
            return field
    return ".".join(str(part) for part in loc)
