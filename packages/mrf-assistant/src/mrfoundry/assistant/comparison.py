"""Compares results of the call log, so that the model does not have to (AGENTS.md rule 6).

The model names the values by their references and types none. The result has no number either:
it says which of the references is the smallest, which the largest, and their order. The program
writes the values from the call they come from, with its warnings.

Only values that mean the same are compared: the same field of the items of one list, such as the
modulus of every zone, in one call. The total flow is no flow of an ingate, and two calls can differ
in their inputs or their method, and nothing states how much that matters.

Two values are not distinguishable when they differ by no more than one step of the last significant
digit shown, or by no more than their stated uncertainties together (a field
``<quantity>_uncertainty`` next to the value; an empty one states nothing). With a field
``<quantity>_uncertainty_above`` beside it, the first only says how much smaller the true value can
be, and this one how much larger; then the smaller value counts with how much larger it can be, and
the larger one with how much smaller. That does not carry over: the first of three can be like the
second and the second like the third, while the first and the third differ. So every statement is
about two values only.

The voxel grid has an error that no result states for a single zone, and it is not the same in all
zones: two equal cubes can get different moduli (#2481). So a comparison of values from the grid has
the warning :data:`UNKNOWN_ERROR_CODE`, unless every value states its uncertainty. The gating
calculation has no such error, but without an entered flow split it assumes that all ingates have
the same velocity. A comparison must not show that as a finding, so it has a warning as well.

The result is no judgment: that a zone has the smallest modulus does not say that it is fed.
"""

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Annotated, Final

from pydantic import Field, ValidationError

from mrfoundry.assistant.call_log import CallLog, LoggedNumber, LoggedWarning, ToolCallRecord
from mrfoundry.assistant.display_value import is_beyond_rounding, is_finite, is_same_unit
from mrfoundry.assistant.logged_phrase import (
    CallView,
    Entry,
    has_clear_parts,
    is_part_number,
    is_vector,
)
from mrfoundry.assistant.tool_data import ToolInput, ToolOutput
from mrfoundry.assistant.tools import Tool, ToolContext, ToolRefusedError, ToolResult

__all__ = [
    "COMPARE_VALUES",
    "COMPARISON_PATHS",
    "EVEN_FLOW_CODE",
    "MAX_COMPARED",
    "UNKNOWN_ERROR_CODE",
    "CompareInput",
    "Comparison",
    "RankedValue",
    "compare",
    "comparison_tool",
    "logged_comparison",
    "split_reference",
]

COMPARE_VALUES: Final = "compare_values"
"""Name of the tool. A record of this name comes from :func:`comparison_tool`."""

UNKNOWN_ERROR_CODE: Final = "unknown_error_of_compared_values"
"""Code of the warning that the compared values do not state their error."""

EVEN_FLOW_CODE: Final = "flow_divided_by_area"
"""Code of the warning that the compared flows of the ingates are an assumption."""

_EXACT_TOOLS: Final = frozenset({"model_summary", "casting_mass", "gating_calculation"})
"""The tools whose values do not come from a voxel grid. Any other tool gets the warning."""

COMPARISON_PATHS: Final = ("/smallest", "/largest", "/ascending")
"""The entries of a :class:`Comparison` that an answer can show."""

MAX_COMPARED: Final = 100
"""So many values can be compared at once."""

_REFERENCE: Final = r"^\[\[call-[0-9]{1,9}:/[^:\[\]\n]*\]\]$"
_UNCERTAINTY: Final = "_uncertainty"
_UNCERTAINTY_ABOVE: Final = "_uncertainty_above"
"""With this field, the other one only says how much smaller the true value can be."""
_INGATE_FLOW_RE: Final = re.compile(r"/ingates/\d+/(?:flow_m3|velocity_m)_per_s")
_ALL_INGATES_RE: Final = re.compile(r"/(?:entered/ingates|sizing/ingate_areas_m2)/.*")
"""Values that an ingate has even when no metal flows through it."""


class CompareInput(ToolInput):
    references: tuple[Annotated[str, Field(pattern=_REFERENCE, max_length=300)], ...] = Field(
        min_length=2,
        max_length=MAX_COMPARED,
        description=(
            "References of the values, copied from one tool result, such as "
            "[[call-2:/zones/0/modulus_m]]."
        ),
    )


class RankedValue(ToolOutput):
    reference: str
    is_like_smaller: bool = Field(
        description="Whether the value is not distinguishable from one before it."
    )


class Comparison(ToolOutput):
    smallest: tuple[str, ...] = Field(
        description="The smallest value, then the values that are not distinguishable from it."
    )
    largest: tuple[str, ...] = Field(
        description="The largest value, then the values that are not distinguishable from it."
    )
    ascending: tuple[RankedValue, ...] = Field(description="All values, the smallest first.")
    not_compared: tuple[str, ...] = Field(
        description="Values of the same field of the list that you left out."
    )
    without_value: tuple[str, ...] = Field(
        description="Items of the list where this field has no value."
    )


@dataclass(frozen=True, slots=True)
class _Value:
    reference: str
    entry: Entry
    number: LoggedNumber
    excess: float | None
    """How much smaller the true value can be, ``None`` when the result does not say so."""
    shortfall: float | None
    """How much larger the true value can be."""


UNKNOWN_ERROR: Final = LoggedWarning(
    code=UNKNOWN_ERROR_CODE,
    message=(
        "The compared values come from a voxel grid, and how far each of them is off is not known. "
        "Two equal parts of a casting can get different values, so the order alone does not show "
        "which part really has the smaller value. A finer grid that gives the same order does not "
        "prove it."
    ),
)

EVEN_FLOW: Final = LoggedWarning(
    code=EVEN_FLOW_CODE,
    message=(
        "No flow split was entered, so the calculation divided the flow by the ingate areas and "
        "every ingate has the same mean velocity. This is an assumption, not a result: a real "
        "system does not split evenly."
    ),
)


def split_reference(reference: str) -> tuple[str, str]:
    """Return the call and the path of a reference that fits :class:`CompareInput`."""
    call_id, _, path = reference.removeprefix("[[").removesuffix("]]").partition(":")
    return call_id, path


def compare(
    records: Iterable[ToolCallRecord], references: Sequence[str]
) -> tuple[ToolCallRecord, Comparison]:
    """Compare results of one call. Return its record and the comparison.

    Raises:
        ToolRefusedError: if the values cannot be compared.
    """
    if repeated := [ref for index, ref in enumerate(references) if ref in references[:index]]:
        raise ToolRefusedError(f"{repeated[0]} is given twice")
    places = [split_reference(reference) for reference in references]
    call_ids = {call_id for call_id, _ in places}
    if len(call_ids) != 1:
        raise ToolRefusedError(
            "the values come from different calls; two calculations can differ in their inputs, "
            "and no result says how much that matters, so only values of one call are compared; "
            "tell the engineer so if one call does not give all of them"
        )
    record = next((record for record in records if record.call_id in call_ids), None)
    if record is None or record.output is None:
        raise ToolRefusedError("the references name no call with a result")
    view = CallView(record)
    values = [_value(view, path, ref) for (_, path), ref in zip(places, references, strict=True)]
    first = values[0]
    for value in values[1:]:
        if value.entry.field != first.entry.field or not is_same_unit(
            value.number.unit, first.number.unit
        ):
            raise ToolRefusedError(
                f"{first.reference} and {value.reference} are not the same field of one list"
            )
    values.sort(key=lambda value: value.number.value)
    low, high = values[0], values[-1]
    others = {
        reference: entry
        for entry in view.field(first.entry.field)
        if entry.number is None or entry.number.origin != "argument"
        if (reference := f"[[{record.call_id}:{entry.path}]]") not in references
    }
    comparison = Comparison(
        smallest=(low.reference, *(x.reference for x in values[1:] if _is_like(low, x))),
        largest=(high.reference, *(x.reference for x in values[-2::-1] if _is_like(x, high))),
        ascending=tuple(
            RankedValue(
                reference=x.reference,
                is_like_smaller=any(_is_like(smaller, x) for smaller in values[:index][::-1]),
            )
            for index, x in enumerate(values)
        ),
        not_compared=tuple(ref for ref, entry in others.items() if _has_value(entry)),
        without_value=tuple(ref for ref, entry in others.items() if not _has_value(entry)),
    )
    return record, comparison


_CHANGE_RE: Final = re.compile(r"_change(?:_[a-z0-9]+)?\Z")


def _value(view: CallView, path: str, reference: str) -> _Value:
    entry = view.entry(path)
    if entry is not None and entry.value is None:
        raise ToolRefusedError(f"{reference} has no value; leave it out, the program says so")
    if entry is None or entry.number is None:
        raise ToolRefusedError(f"{reference} is no number of a result")
    if entry.number.origin == "argument":
        raise ToolRefusedError(f"{reference} repeats an argument that you chose")
    if not has_clear_parts(entry):
        raise ToolRefusedError(f"{reference} belongs to a part without a clear number")
    if _ALL_INGATES_RE.fullmatch(entry.path):
        raise ToolRefusedError(
            f"{reference} is also there for an ingate without metal; compare the values under "
            "/ingates of the result"
        )
    if is_part_number(entry):
        raise ToolRefusedError(f"{reference} is the number of a part, not a value")
    if _CHANGE_RE.search(entry.path):
        raise ToolRefusedError(
            f"{reference} is a change with a sign, so the smallest one is not the least change; "
            "show the changes next to each other"
        )
    if any(is_vector(level.key) for level in entry.levels):
        raise ToolRefusedError(f"{reference} belongs to a point or a direction")
    if not is_finite(entry.number.value):
        raise ToolRefusedError(
            f"{reference} has no finite value; leave it out, the program says so"
        )
    excess, shortfall = _uncertainties(view, entry)
    return _Value(reference, entry, entry.number, excess, shortfall)


def _has_value(entry: Entry) -> bool:
    return entry.number is not None and is_finite(entry.number.value)


def _uncertainties(view: CallView, entry: Entry) -> tuple[float | None, float | None]:
    """Return how much smaller and how much larger than a value the true one can be.

    The result states it next to the value, either once for both directions or for each.
    """
    below = _stated(view, entry, _UNCERTAINTY)
    if view.entry(_beside(entry, _UNCERTAINTY_ABOVE)) is None:
        return below, below
    return below, _stated(view, entry, _UNCERTAINTY_ABOVE)


def _stated(view: CallView, entry: Entry, name: str) -> float | None:
    assert entry.number is not None
    other = view.entry(_beside(entry, name))
    if other is None or other.number is None:
        return None
    return other.number.value if is_same_unit(other.number.unit, entry.number.unit) else None


def _beside(entry: Entry, name: str) -> str:
    """Return the path of the field ``radius_uncertainty_m`` for that of ``radius_m``."""
    unit_suffix = entry.key.removeprefix(entry.quantity)
    return f"{entry.path.rpartition('/')[0]}/{entry.quantity}{name}{unit_suffix}"


def _own_warnings(record: ToolCallRecord, references: Sequence[str]) -> tuple[LoggedWarning, ...]:
    """Return what the engineer must know about a comparison, besides the warnings of the call."""
    if not _has_known_errors(record, references):
        return (UNKNOWN_ERROR,)
    assert record.output is not None
    is_flow = _INGATE_FLOW_RE.fullmatch(split_reference(references[0])[1])
    entered = record.output.data.get("entered")
    if is_flow and isinstance(entered, Mapping) and entered.get("flow_split") is None:
        return (EVEN_FLOW,)
    return ()


def _has_known_errors(record: ToolCallRecord, references: Sequence[str]) -> bool:
    """Return whether nothing but the rounding and the stated uncertainties blurs an order."""
    if record.tool_name in _EXACT_TOOLS:
        return True
    view = CallView(record)
    values = (_value(view, split_reference(reference)[1], reference) for reference in references)
    return all(None not in (value.excess, value.shortfall) for value in values)


def _is_like(low: _Value, high: _Value) -> bool:
    """Return whether ``high`` is not distinguishable from the smaller ``low``."""
    stated = (low.shortfall or 0.0) + (high.excess or 0.0)
    is_beyond_uncertainty = high.number.value - low.number.value > stated
    return not (is_beyond_uncertainty and is_beyond_rounding(low.number, high.number))


def logged_comparison(
    records: Iterable[ToolCallRecord], comparison: ToolCallRecord
) -> Comparison | None:
    """Return the result of a record of the tool, ``None`` if the log now gives another one."""
    if comparison.inputs is None or comparison.output is None:
        return None
    try:
        inputs = CompareInput.model_validate(dict(comparison.inputs.data))
        record, result = compare(records, inputs.references)
    except (ValidationError, ToolRefusedError):
        return None
    own_warnings = _own_warnings(record, inputs.references)
    if any(warning not in comparison.warnings for warning in own_warnings):
        return None
    # The log has mappings and tuples of its own.
    stored = comparison.output.model_dump(mode="json")["data"]
    return result if result.model_dump(mode="json") == stored else None


def comparison_tool(log: CallLog) -> Tool[CompareInput, Comparison]:
    """Return the tool that compares results of ``log``, the log of the conversation."""

    def run(inputs: CompareInput, _context: ToolContext) -> ToolResult[Comparison]:
        record, comparison = compare(log, inputs.references)
        warnings = (*_own_warnings(record, inputs.references), *record.warnings)
        return ToolResult(output=comparison, warnings=warnings, source_keys=record.source_keys)

    return Tool(
        name=COMPARE_VALUES,
        version="1",
        description=(
            "Compares values of one tool result that have the same name, such as the modulus of "
            "every zone. Give their references, no numbers, and those of the whole list unless "
            "the engineer asks about some only. In the answer, put the ref of smallest, largest "
            "or ascending in a paragraph of its own, with no other reference; the "
            "program writes the parts and values there. Values too close to be told apart are "
            "marked. It does not judge whether a value is enough, and it cannot compare with a "
            "number of the engineer or with another calculation."
        ),
        input_model=CompareInput,
        output_model=Comparison,
        function=run,
        side_effects=False,
    )
