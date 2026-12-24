"""Call logs for the tests. All values are geometry or fictitious."""

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

from mrfoundry.assistant.call_log import CallLog, LoggedData, LoggedWarning, NumberSpec
from mrfoundry.core.validity import ValidityRange

SUFFIX_UNITS = {
    "_kg_per_m3": "kg/m3",
    "_m3_per_s": "m3/s",
    "_m_per_s": "m/s",
    "_kg_per_s": "kg/s",
    "_s_per_sqrt_kg": "s/kg^0.5",
    "_m3": "m3",
    "_m2": "m2",
    "_m": "m",
    "_kg": "kg",
    "_s": "s",
    "_k": "K",
}


def unit_of(key: str) -> str:
    return next((unit for suffix, unit in SUFFIX_UNITS.items() if key.endswith(suffix)), "1")


def _specs(
    node: Any, path: str, key: str, ranges: Mapping[str, tuple[float, float]]
) -> list[NumberSpec]:
    if isinstance(node, Mapping):
        return [s for k, item in node.items() for s in _specs(item, f"{path}/{k}", k, ranges)]
    if isinstance(node, list | tuple):
        return [s for i, item in enumerate(node) for s in _specs(item, f"{path}/{i}", key, ranges)]
    if isinstance(node, bool) or not isinstance(node, int | float):
        return []
    unit = unit_of(key)
    limits = ranges.get(key)
    valid = None if limits is None else ValidityRange(min=limits[0], max=limits[1], unit=unit)
    return [NumberSpec(path=path, unit=unit, valid_range=valid)]


def logged(
    data: Mapping[str, Any], ranges: Mapping[str, tuple[float, float]] | None = None
) -> LoggedData:
    """Return ``data`` with the units its keys name."""
    return LoggedData(number_specs=tuple(_specs(data, "", "", ranges or {})), data=data)


def make_log(
    *calls: tuple[str, Mapping[str, Any], Mapping[str, Any]],
    ranges: Mapping[str, tuple[float, float]] | None = None,
    warnings: Sequence[LoggedWarning] = (),
) -> CallLog:
    """Return a log of ``(tool name, inputs, output)`` calls; the warnings go to the last."""
    log = CallLog()
    for index, (name, inputs, output) in enumerate(calls):
        log.append(
            tool_name=name,
            tool_version="1",
            inputs=logged(inputs),
            output=logged(output, ranges),
            started_at=datetime(2026, 1, 1, tzinfo=UTC),
            duration_s=0.0,
            warnings=warnings if index == len(calls) - 1 else (),
        )
    return log
