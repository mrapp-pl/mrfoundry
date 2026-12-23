"""Report section that lists the foundry profile values an analysis used (ADR 0017).

The section is an HTML fragment rendered from objects that already exist in ``mrf-core``: a
loaded :class:`~mrfoundry.core.profile.Profile` and the
:class:`~mrfoundry.core.profile.Resolved` values a
:class:`~mrfoundry.core.profile.ProfileResolver` returned. It is not part of the project
report yet: where a project stores its profile reference and the values it used is not
decided.

Only fields that exist on these objects are shown; a field an object does not have (for
example the origin of a project override or of a public constant) is shown as a dash, never
filled in. Every text that comes from the profile or a resolved value goes through
:func:`~mrfoundry.report.html.escape_bidi_closed`, the escape of the rest of the report, so a
bidi control the text leaves open cannot reorder the report text after it. Values are
printed as stored (``repr`` of the number), so nothing is rounded.
"""

from collections.abc import Sequence
from typing import Any

from mrfoundry.core.profile import (
    Parameter,
    Preset,
    Profile,
    ProfileTable,
    ResolutionLayer,
    Resolved,
    profile_source_key,
)
from mrfoundry.report.html import escape_bidi_closed as _e

__all__ = ["render_profile_section"]

_ABSENT = "\N{EM DASH}"
"""Shown where an object has no such field."""

_RELEASED = "released"

_COLUMNS = (
    "Id",
    "Entry id",
    "Value",
    "Unit",
    "Layer",
    "Origin",
    "Confidence",
    "Source key",
    "Warnings",
)


def render_profile_section(profile: Profile, resolved: Sequence[Resolved[Any]]) -> str:
    """Return the HTML fragment that shows which profile values an analysis used.

    The header names the profile (label, id, revision, status, content hash). A profile
    whose status is not ``released`` gets a visible warning (rule 11: never silent). The
    table has one row per resolved value, in the given order, with every warning the value
    carries.

    Args:
        profile: the loaded profile the values were resolved against.
        resolved: the resolved values, from any layer (project override, profile, public).

    Raises:
        ValueError: a value from the profile layer does not carry the source key of this
            profile, so it was resolved against another profile or revision.
    """
    rows = [_row(profile, value) for value in resolved]
    parts = [
        "<section>",
        "<h2>Foundry profile</h2>",
        _header(profile),
    ]
    if profile.manifest.status != _RELEASED:
        parts.append(
            '<div class="warnings"><h3>Profile not released</h3>'
            f"<p>Profile {_e(profile.id)} revision {_e(profile.revision)} has status "
            f"{_e(profile.manifest.status)}. Its values are not released for production "
            "use.</p></div>"
        )
    if rows:
        head = "".join(f"<th>{_e(name)}</th>" for name in _COLUMNS)
        parts.append(f"<table><thead><tr>{head}</tr></thead><tbody>{''.join(rows)}</tbody></table>")
    else:
        parts.append('<p class="note">No resolved values.</p>')
    parts.append("</section>")
    return "".join(parts)


def _header(profile: Profile) -> str:
    rows = (
        ("Label", _e(profile.manifest.name)),
        ("Id", f"<code>{_e(profile.id)}</code>"),
        ("Revision", _e(profile.revision)),
        ("Status", _e(profile.manifest.status)),
        ("Content hash", f"<code>{_e(profile.content_hash)}</code>"),
    )
    body = "".join(f"<tr><th>{_e(label)}</th><td>{value}</td></tr>" for label, value in rows)
    return f"<table>{body}</table>"


def _row(profile: Profile, resolved: Resolved[Any]) -> str:
    entry = resolved.entry
    entry_id: str | None = None
    origin: str | None = None
    if isinstance(entry, Parameter | Preset | ProfileTable):
        entry_id = entry.entry_key
        origin = entry.origin.value
    source_key = None
    if resolved.layer is ResolutionLayer.PROFILE and entry_id is not None:
        source_key = profile_source_key(profile.id, profile.revision, entry_id)
        if source_key not in resolved.result.source_keys:
            raise ValueError(
                f"{resolved.id} was not resolved against profile {profile.id} "
                f"revision {profile.revision} (no source key {source_key})"
            )
    cells = (
        f"<code>{_e(resolved.id)}</code>",
        _code_or_absent(entry_id),
        _e(_value(resolved.result.value)),
        _e(resolved.result.unit),
        _e(resolved.layer.value),
        _e(origin if origin is not None else _ABSENT),
        _e(resolved.confidence.value),
        _code_or_absent(source_key),
        _warnings(resolved),
    )
    return "<tr>" + "".join(f"<td>{cell}</td>" for cell in cells) + "</tr>"


def _warnings(resolved: Resolved[Any]) -> str:
    """Every warning the resolved value carries (rule 11: a value is never shown silently)."""
    warnings = resolved.result.warnings
    if not warnings:
        return "none"
    items = "".join(
        f"<li><code>{_e(warning.code.value)}</code>: {_e(warning.message)}</li>"
        for warning in warnings
    )
    return f"<ul>{items}</ul>"


def _value(value: object) -> str:
    if value is None:
        return "no value"
    if isinstance(value, tuple):
        return ", ".join(_value(item) for item in value)
    return repr(value) if isinstance(value, float) else str(value)


def _code_or_absent(text: str | None) -> str:
    return _ABSENT if text is None else f"<code>{_e(text)}</code>"
