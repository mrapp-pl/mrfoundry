"""Compares results of the call log, so that the model does not have to (AGENTS.md rule 6).

The model names the values by their references and types none. The result has no number either:
it says which of the references is the smallest, which the largest, and their order. The program
writes the values from the call they come from, with its warnings.

Only values that mean the same are compared: results of one call, with the same name and unit.
Two calls can differ in their inputs or their method, and nothing states how much that matters.

Two values are not distinguishable when they differ by no more than one step of the last digit
shown, or by no more than their stated uncertainties together (a field ``<quantity>_uncertainty``
next to the value; an empty one states nothing). That does not carry over: the first of three can
be like the second and the second like the third, while the first and the third differ. So every
statement is about two values only.

The result is no judgment: that a zone has the smallest modulus does not say that it is fed.
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from itertools import pairwise
from typing import Annotated, Final

from pydantic import Field, ValidationError

from mrfoundry.assistant.call_log import CallLog, LoggedNumber, ToolCallRecord
from mrfoundry.assistant.display_value import is_beyond_rounding, is_finite, is_same_unit
from mrfoundry.assistant.logged_phrase import CallView, Entry, is_part_number, is_vector
from mrfoundry.assistant.tool_data import ToolInput, ToolOutput
from mrfoundry.assistant.tools import Tool, ToolContext, ToolRefusedError, ToolResult

__all__ = [
    "COMPARE_VALUES",
    "COMPARISON_PATHS",
    "MAX_COMPARED",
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

COMPARISON_PATHS: Final = ("/smallest", "/largest", "/ascending")
"""The entries of a :class:`Comparison` that an answer can show."""

MAX_COMPARED: Final = 100

_REFERENCE: Final = r"\[\[call-[0-9]{1,9}:/[^:\[\]\n]*\]\]"
_UNCERTAINTY: Final = "_uncertainty"


class CompareInput(ToolInput):
    references: tuple[Annotated[str, Field(pattern=f"^{_REFERENCE}$", max_length=300)], ...] = (
        Field(
            min_length=2,
            max_length=MAX_COMPARED,
            description=(
                "References of the values, copied from one tool result, such as "
                "[[call-2:/zones/0/modulus_m]]."
            ),
        )
    )


class RankedValue(ToolOutput):
    reference: str
    is_like_previous: bool = Field(
        description="Whether the value is not distinguishable from the one before it."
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
        description="Values of the same name in the same result that you left out."
    )


@dataclass(frozen=True, slots=True)
class _Value:
    reference: str
    entry: Entry
    number: LoggedNumber
    uncertainty: float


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
    if len(set(references)) != len(references):
        raise ToolRefusedError("a reference is there twice")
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
        if value.entry.key != first.entry.key or not is_same_unit(
            value.number.unit, first.number.unit
        ):
            raise ToolRefusedError(
                f"{first.reference} and {value.reference} are different quantities"
            )
    values.sort(key=lambda value: value.number.value)
    low, high = values[0], values[-1]
    others = [
        reference
        for entry in view.leaves(first.entry.key)
        if entry.value is None or entry.number is not None
        if (reference := f"[[{record.call_id}:{entry.path}]]") not in references
    ]
    comparison = Comparison(
        smallest=(low.reference, *(x.reference for x in values[1:] if _is_like(low, x))),
        largest=(high.reference, *(x.reference for x in values[-2::-1] if _is_like(x, high))),
        ascending=(
            RankedValue(reference=low.reference, is_like_previous=False),
            *(
                RankedValue(reference=x.reference, is_like_previous=_is_like(previous, x))
                for previous, x in pairwise(values)
            ),
        ),
        not_compared=tuple(others),
    )
    return record, comparison


def _value(view: CallView, path: str, reference: str) -> _Value:
    entry = view.entry(path)
    if entry is None or entry.number is None or entry.path != path:
        raise ToolRefusedError(f"{reference} is no number of a result")
    if entry.number.origin == "argument":
        raise ToolRefusedError(f"{reference} repeats an argument that you chose")
    if is_part_number(entry):
        raise ToolRefusedError(f"{reference} is the number of a part, not a value")
    if any(is_vector(level.key) for level in entry.levels):
        raise ToolRefusedError(f"{reference} belongs to a point or a direction")
    if not is_finite(entry.number.value):
        raise ToolRefusedError(f"{reference} has no finite value")
    return _Value(reference, entry, entry.number, _uncertainty(view, entry))


def _uncertainty(view: CallView, entry: Entry) -> float:
    """Return the uncertainty that the result states next to a value, else 0."""
    assert entry.number is not None
    parent = entry.path.rpartition("/")[0]
    holder = entry.levels[-2].value if len(entry.levels) > 1 else view.data
    for key in holder if isinstance(holder, Mapping) else ():
        other = view.entry(f"{parent}/{key}")
        if (
            other is not None
            and other.number is not None
            and other.quantity == entry.quantity + _UNCERTAINTY
            and is_same_unit(other.number.unit, entry.number.unit)
        ):
            return other.number.value
    return 0.0


def _is_like(low: _Value, high: _Value) -> bool:
    """Return whether ``high`` is not distinguishable from the smaller ``low``."""
    is_beyond_uncertainty = (
        high.number.value - low.number.value > low.uncertainty + high.uncertainty
    )
    return not (
        is_beyond_uncertainty and is_beyond_rounding(low.number, high.number, low.entry.quantity)
    )


def logged_comparison(
    records: Iterable[ToolCallRecord], comparison: ToolCallRecord
) -> Comparison | None:
    """Return the result of a record of the tool, ``None`` if the log now gives another one."""
    if comparison.inputs is None or comparison.output is None:
        return None
    try:
        inputs = CompareInput.model_validate(dict(comparison.inputs.data))
        _, result = compare(records, inputs.references)
    except (ValidationError, ToolRefusedError):
        return None
    # The log has mappings and tuples of its own.
    stored = comparison.output.model_dump(mode="json")["data"]
    return result if result.model_dump(mode="json") == stored else None


def comparison_tool(log: CallLog) -> Tool[CompareInput, Comparison]:
    """Return the tool that compares results of ``log``, the log of the conversation."""

    def run(inputs: CompareInput, _context: ToolContext) -> ToolResult[Comparison]:
        record, comparison = compare(log, inputs.references)
        return ToolResult(
            output=comparison, warnings=record.warnings, source_keys=record.source_keys
        )

    return Tool(
        name=COMPARE_VALUES,
        version="1",
        description=(
            "Compares values of one tool result that have the same name, such as the modulus of "
            "every zone. Give their references, no numbers, and all of them unless the engineer "
            "asks about some only. In the answer, put the ref of smallest, largest or ascending "
            "on its own; the program writes the parts and values there. Values too close to be "
            "told apart are marked. It does not judge whether a value is enough, and it cannot "
            "compare with a number of the engineer or with another calculation."
        ),
        input_model=CompareInput,
        output_model=Comparison,
        function=run,
        side_effects=False,
    )
