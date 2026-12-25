"""Report section that shows one gating calculation with its inputs and its limits (ADR 0016).

The section is an HTML fragment rendered from objects that already exist in ``mrf-workflow``: the
:class:`~mrfoundry.workflow.gating.GatingInputs` and the ``Result`` that
:func:`~mrfoundry.workflow.gating.calculate_gating` returned for them. It is not part of the
project report: a project does not store a gating calculation.

No number is calculated here. Every number comes from the inputs or from the result; the only
arithmetic is the display conversion, with the exact SI value next to it: lengths, areas and
volumes in mm, cm2 and cm3 as in the rest of the report, volume flows in cm3/s, and the share of
the casting volume that fills and the yield in percent. Inputs without a conversion are shown
exactly, results are rounded to six significant digits; a share or a yield below 100 % gets more
digits where six would round it to 100 %, and so does a velocity where six would write it as its
limit. The levels of the casting, the gate and the metal and the ingate points are positions in
model coordinates: they get more digits where six would be coarser than the four digits of the
casting height that ``mrf gating`` prints.

In the print variant (:func:`~mrfoundry.report.gating_page.render_gating_page` with
``for_print=True``) the exact SI value is in the text, and the tables of the ingates are split.

A parameter without a source key reads ``TODO(source)``, as in the rest of the report. The limits
repeat those of the module docstring of :mod:`mrfoundry.workflow.gating`; a test compares the two.
Every text from the inputs, the warnings and the source keys goes through
:func:`~mrfoundry.report.html.escape_bidi_closed`.
"""

import math
from collections.abc import Callable, Iterable, Sequence
from typing import Final

from mrfoundry.core.units import (
    LENGTH_ZERO_BELOW_M,
    display_zero,
    format_significant,
    m3_to_cm3,
    m_to_mm,
    si_unit_id_suffix,
)
from mrfoundry.core.validity import Result, RuleWarning, WarningCode
from mrfoundry.project import AnalysisWarning
from mrfoundry.report.digits import level_digits, pair_digits
from mrfoundry.report.gating_words import (
    CHOKE_ELEMENT_WORDS,
    FILTER_CRITERION_WORDS,
    HEAD_METHOD_WORDS,
    MASS_BASIS_WORDS,
    MOLD_CLASS_WORDS,
    NO_RANGE_WORDS,
    SYSTEM_TYPE_WORDS,
    WARNING_CODE_WORDS,
)
from mrfoundry.report.html import (
    _FOR_PRINT,
    _area,
    _exact,
    _notice_block,
    _scaled,
    _table,
    _table_open,
    _volume,
    _warnings_block,
)
from mrfoundry.report.html import escape_bidi_closed as _e
from mrfoundry.workflow.gating import (
    ChartPourTime,
    GatingCalculation,
    GatingInputs,
    GatingSizing,
    ManualPourTime,
    PourTimeInput,
    PourTimeMethod,
    SourcedValue,
    SqrtMassPourTime,
)

__all__ = ["render_gating_section"]

_NO_SOURCE: Final = "<strong>TODO(source): no source recorded</strong>"
_GIVEN: Final = "given for this casting"
_NO_RANGE: Final = "none stated"
_NOT_APPLICABLE: Final = "not applicable"
_NOT_GIVEN: Final = "not given"
_DASH: Final = "\N{EM DASH}"
_LEFT_OUT_CELLS: Final = (_DASH, _DASH, _DASH, "<strong>left out</strong>")
"""Area used, flow, velocity and limit check of an ingate that no metal flows through."""

# Mirrors mrfoundry.rules.gating.POUR_TIME_CHART_MASS_QUANTITY (this package does not depend on
# mrf-rules directly); a test compares the two.
_CHART_MASS_QUANTITY: Final = "pour_time_chart_mass_kg"

_METHOD_TEXT: Final = {
    PourTimeMethod.SQRT_MASS: "square root of the mass, tau = s sqrt(m) (G2)",
    PourTimeMethod.CHART: "mass-time chart of the foundry (G2), never extrapolated",
    PourTimeMethod.MANUAL: "entered by the engineer",
}

_LIMITS: Final = (
    "The loss coefficient mu and the metal level in the pouring basin are constant during the "
    "pour.",
    "Freezing of the metal, gas back pressure in the mold cavity, the inertia of the metal and the "
    "time to fill the gating system are left out.",
    "The flow and the ingate velocities are means over the pour. The flow is larger when the metal "
    "enters the casting, by the ratio of the peak flow to the mean flow, and the velocities are "
    "not raised by it.",
    "The risers fill together with the casting, but only their volume is known, not their shape. "
    "Their mass is in the poured mass; the volume profile, and so the effective head, covers the "
    "casting alone. Whether the metal level reaches the riser tops is not checked.",
    "With a metal level below the top of the casting the effective head is that of the part that "
    "fills, but the poured mass is still that of the whole casting. At the calculated "
    "effective head the choke, the flow and the velocities are then larger than those that fill "
    "that part in the pour time.",
    "The effective head and the choke use the reference gate level alone, also when the ingates "
    "lie at another level or at several levels. A warning says so.",
    "An ingate at the metal level or above it is left out: it gets no flow and no velocity, and "
    "the flow is divided among the other ingates, by their areas or by the engineer's fractions "
    "scaled to add up to 1 again. A warning says so. The element areas from the gating ratio, the "
    "choke and the pour time are not adjusted: the left-out ingate keeps its share of the total "
    "ingate area. Another warning says when the ingates that remain are together narrower than the "
    "calculated choke.",
    "Entered ingate areas are compared with the surface of the casting only as a whole: a warning "
    "says when they are together larger than it. An area that is wrong but still fits on the "
    "casting is not found, and areas from the gating ratio are not compared with the surface.",
    "The layout checks that need more than these inputs (velocity reducer, filter in free fall, "
    "one-sided runner) and the sprue taper (G5) are not made.",
)
"""The limits listed in the module docstring of :mod:`mrfoundry.workflow.gating`, in its order."""

_DIGITS: Final = 6
"""Significant digits of a rounded number, except where one would mislead."""

_UNIT_BY_NAME_SUFFIX: Final = {
    si_unit_id_suffix(unit): unit
    for unit in ("m", "m2", "m3", "s", "kg", "m/s", "m/s2", "m3/s", "kg/m2", "kg/m3", "s/kg^0.5")
}
"""SI unit by the suffix of a quantity name (rule 1 in AGENTS.md), for a warning without a range."""

_UNIT_WORDS: Final = frozenset(
    {"per", "sqrt", *(word for suffix in _UNIT_BY_NAME_SUFFIX for word in suffix.split("_"))}
)
"""Words that belong to a unit when they stand before a suffix."""

_InputRow = tuple[str, str, str, str]
"""Label (plain text), value, source and validity range (HTML)."""


def render_gating_section(
    inputs: GatingInputs,
    result: Result[GatingCalculation],
    *,
    has_other_warnings: bool = False,
    mold_top_shown: bool = False,
) -> str:
    """Return the HTML fragment that shows a gating calculation.

    The section has the warnings in full, the inputs with their sources and validity ranges, the
    method, the results, the limits of the model and the source keys of the result. Without a pour
    time (``sizing`` is ``None``) the results that need one are replaced by the reason, and the
    inputs that were not used are marked.

    The same arguments give the same text: no time, no file and no random number goes into it.

    Args:
        inputs: The inputs the calculation was made with.
        result: What :func:`~mrfoundry.workflow.gating.calculate_gating` returned for ``inputs``,
            with its warnings and source keys.
        has_other_warnings: The document around the section shows warnings that ``result`` does not
            have. Without a warning in ``result`` the section then says "No warnings of the
            calculation.", because "No warnings." would contradict them.
        mold_top_shown: The document around the section names the mold-top direction. Without it the
            section says that the calculation does not record the direction, so it is not shown.

    Raises:
        ValueError: The result was not calculated from ``inputs``: it repeats an input with another
            value, or lacks a source key of a parameter it used. The result does not repeat every
            input (for example ``mu``, ``g``, the liquid density and the gating ratio), so not every
            mix-up is found: the caller must pass the inputs of the calculation.
        TypeError: Source keys or the flow split are a one-shot iterator, which the calculation has
            already used up.
    """
    calculation = result.value
    _check_same_calculation(inputs, calculation)
    _check_source_keys(inputs, result)
    sizing = calculation.sizing
    heights = calculation.heights
    bottom, top, gate, metal = _positions(
        (
            heights.bottom_level_m,
            heights.top_level_m,
            heights.reference_level_m,
            calculation.metal_level_m,
        ),
        heights.casting_height_m,
    )
    parts = [
        "<section>",
        "<h2>Gating calculation</h2>",
        "<p><strong>This model is not validated against measured pours.</strong> It is a "
        "quasi-steady hydraulic calculation, not a filling simulation. Its limits are listed "
        "below.</p>",
        _warnings_block(
            (_stored_form(warning) for warning in _with_rounded_velocities(inputs, result)),
            none_text="No warnings of the calculation." if has_other_warnings else "No warnings.",
        ),
        "<h3>Inputs</h3>",
        _inputs_table(
            inputs,
            gate_level=gate,
            metal_level=metal,
            left_out=[placement.left_out for placement in calculation.ingates],
            used=sizing is not None,
            velocities_used=sizing is not None and sizing.velocities is not None,
        ),
        "<h3>Method</h3>",
        _method(inputs, calculation),
        "<h3>Heights and effective head</h3>",
        _levels_note(mold_top_shown=mold_top_shown),
        _heads_table(calculation, bottom_level=bottom, top_level=top),
        "<h3>Masses</h3>",
        _masses_table(calculation),
        "<h3>Ingate positions</h3>",
        _positions_table(calculation),
        "<h3>Pour time, choke and areas</h3>",
    ]
    if sizing is None:
        parts.append(_no_sizing(result.warnings))
    else:
        parts.extend(
            [
                _sizing_table(
                    sizing,
                    # Without an ingate below the metal level the entered areas have no effect.
                    areas_entered=_areas_entered(inputs) and sizing.velocities is not None,
                ),
                "<h3>Ingate areas and velocities</h3>",
                _velocities_table(inputs, calculation, sizing),
                "<h3>Filters</h3>",
                _filters(sizing),
            ]
        )
    parts.extend(
        [
            "<h3>Limits of the model</h3>",
            f"<ul>{''.join(f'<li>{_e(limit)}</li>' for limit in _LIMITS)}</ul>",
            "<h3>Source keys of the result</h3>",
            f"<p>{_keys(result.source_keys)}</p>",
            "</section>",
        ]
    )
    return "\n".join(parts)


def _check_same_calculation(inputs: GatingInputs, calculation: GatingCalculation) -> None:
    """Raise when the result repeats an input with another value."""
    masses = calculation.masses
    pairs: list[tuple[str, object, object]] = [
        ("gate_level_m", float(inputs.gate_level_m), calculation.heights.reference_level_m),
        ("metal_level_m", float(inputs.metal_level_m), calculation.metal_level_m),
        (
            "density_solid_kg_per_m3",
            float(inputs.density_solid_kg_per_m3.value),
            masses.density_solid_kg_per_m3,
        ),
        ("gating_mass_kg", float(inputs.gating_mass_kg), masses.gating_mass_kg),
        ("riser_volumes_m3", tuple(map(float, inputs.riser_volumes_m3)), masses.riser_volumes_m3),
        (
            "ingates",
            [tuple(map(float, ingate.point_m)) for ingate in inputs.ingates],
            [placement.snapped.given_point_m for placement in calculation.ingates],
        ),
        ("pour_time", _pour_time_method(inputs.pour_time), calculation.pour_time_method),
    ]
    sizing = calculation.sizing
    if sizing is not None:
        velocities = sizing.velocities
        pairs.append(
            (
                "effective_head_method of the loss coefficient",
                inputs.loss_coefficient.effective_head_method,
                sizing.loss_coefficient_head_method,
            )
        )
        if velocities is not None:
            pairs.append(
                (
                    "velocity_limit",
                    float(inputs.velocity_limit.velocity_limit_m_per_s.value),
                    velocities.velocity_limit_m_per_s,
                )
            )
        # Another number of ingates is found by the pair "ingates" above, which is compared first.
        if velocities is not None and _areas_entered(inputs):
            pairs.append(
                (
                    "ingate areas",
                    [
                        None if ingate.area_m2 is None else float(ingate.area_m2)
                        for ingate, placement in zip(
                            inputs.ingates, calculation.ingates, strict=False
                        )
                        if not placement.left_out
                    ],
                    [ingate.area_m2 for ingate in velocities.ingates],
                )
            )
        if isinstance(inputs.pour_time, ManualPourTime):
            pairs.append(("pour_time_s", float(inputs.pour_time.pour_time_s), sizing.pour_time_s))
        pairs.append(("filters", inputs.filters is None, sizing.filters is None))
    for name, given, repeated in pairs:
        if given != repeated:
            raise ValueError(f"the result was not calculated from these inputs: {name} differs")


def _check_source_keys(inputs: GatingInputs, result: Result[GatingCalculation]) -> None:
    """Raise when the result lacks a source key of a parameter that it used.

    A one-shot iterator would be empty by now, and the section would call a parameter with a
    source one without, so it is refused.
    """
    used: list[tuple[str, Sequence[str]]] = [
        ("density_solid_kg_per_m3", inputs.density_solid_kg_per_m3.source_keys)
    ]
    unused: list[tuple[str, Sequence[str]]] = []
    pour_time = inputs.pour_time
    if isinstance(pour_time, SqrtMassPourTime):
        used.append(("pour_time", pour_time.coefficient_s_per_sqrt_kg.source_keys))
    elif isinstance(pour_time, ChartPourTime):
        used.append(("pour_time", pour_time.source_keys))
    for_sizing: list[tuple[str, Sequence[str]]] = [
        ("density_liquid_kg_per_m3", inputs.density_liquid_kg_per_m3.source_keys),
        ("loss_coefficient", inputs.loss_coefficient.source_keys),
        ("gravity_m_per_s2", inputs.gravity_m_per_s2.source_keys),
        ("gating_ratio", inputs.gating_ratio.source_keys),
    ]
    sizing = result.value.sizing
    limit_keys = inputs.velocity_limit.velocity_limit_m_per_s.source_keys
    # Without an ingate below the metal level nothing is checked against the velocity limit.
    (unused if sizing is None or sizing.velocities is None else used).append(
        ("velocity_limit", limit_keys)
    )
    if inputs.filters is not None:
        for_sizing.extend(
            ("filters", parameter.source_keys)
            for parameter in (
                inputs.filters.capacity_kg_per_m2,
                inputs.filters.filter_to_choke_ratio,
            )
            if parameter is not None
        )
    (unused if sizing is None else used).extend(for_sizing)
    for name, keys in used + unused:
        if not isinstance(keys, Sequence):
            raise TypeError(f"the source keys of {name} must be a tuple of keys")
    if inputs.flow_split is not None and not isinstance(inputs.flow_split, Sequence):
        raise TypeError("flow_split must be a sequence of fractions")
    for name, keys in used:
        if not set(keys) <= set(result.source_keys):
            raise ValueError(
                f"the result was not calculated from these inputs: a source key of {name} is "
                "not in it"
            )


def _pour_time_method(pour_time: PourTimeInput) -> PourTimeMethod:
    if isinstance(pour_time, ManualPourTime):
        return PourTimeMethod.MANUAL
    if isinstance(pour_time, ChartPourTime):
        return PourTimeMethod.CHART
    return PourTimeMethod.SQRT_MASS


def _areas_entered(inputs: GatingInputs) -> bool:
    return any(ingate.area_m2 is not None for ingate in inputs.ingates)


# --- warnings ---------------------------------------------------------------------------


def _with_rounded_velocities(
    inputs: GatingInputs, result: Result[GatingCalculation]
) -> list[RuleWarning]:
    """The warnings; one about the velocity of an ingate has a sentence with rounded numbers.

    The message of the rule has the velocity with all its digits. The sentence here is made from the
    result, not from that text. The value of the warning is the velocity of the ingate; ingates with
    equal velocities are taken in their order, that of the warnings. A warning that belongs to no
    ingate keeps its message.
    """
    velocities = None if result.value.sizing is None else result.value.sizing.velocities
    if velocities is None:
        return list(result.warnings)
    limit = velocities.velocity_limit_m_per_s
    keys = dict.fromkeys(inputs.velocity_limit.velocity_limit_m_per_s.source_keys)
    sources = ", ".join(keys) or "no source"
    above = [
        (number, flow.velocity_m_per_s)
        for number, flow in enumerate(result.value.ingate_flows, start=1)
        if flow is not None and flow.exceeds_limit
    ]
    warnings = []
    for warning in result.warnings:
        shown = warning
        if warning.code is WarningCode.INGATE_VELOCITY_EXCEEDED:
            match = next((item for item in above if item[1] == warning.value), None)
            if match is not None:
                above.remove(match)
                number, velocity = match
                digits = pair_digits(velocity, limit, min_digits=_DIGITS)
                message = (
                    f"ingate {number} of {len(result.value.ingates)}: the metal velocity "
                    f"{format_significant(velocity, digits)} m/s is above the limit "
                    f"{format_significant(limit, digits)} m/s ({sources})"
                )
                shown = warning.model_copy(update={"message": message})
        warnings.append(shown)
    return warnings


def _stored_form(warning: RuleWarning) -> AnalysisWarning:
    """The warning as the project stores one, which the warning box of the report shows.

    Its code is in words here (:data:`~mrfoundry.report.gating_words.WARNING_CODE_WORDS`), because
    the box prints it; nothing stores this warning. ``OUT_OF_RANGE`` without a range has its own.

    An open end of the range is ``None`` there. The unit is that of the range; without a range it
    comes from the name of the quantity (:func:`_unit_of_name`). A value that is not finite is
    left out of the small print; the message of such a warning states it.
    """
    valid = warning.valid_range
    no_range = warning.code is WarningCode.OUT_OF_RANGE and valid is None
    return AnalysisWarning(
        code=NO_RANGE_WORDS if no_range else WARNING_CODE_WORDS[warning.code],
        message=warning.message,
        quantity=warning.quantity,
        value=_finite_or_none(warning.value),
        valid_min=None if valid is None else _finite_or_none(valid.min),
        valid_max=None if valid is None else _finite_or_none(valid.max),
        unit=_unit_of_name(warning.quantity) if valid is None else valid.unit,
    )


def _unit_of_name(quantity: str) -> str | None:
    """The SI unit that the suffix of a quantity name states; ``None`` without a known one.

    The longest known suffix counts, so ``_kg_per_m3`` is not read as ``_m3``. A unit word before
    it means that the name has a longer unit that is not known (``_kg_per_m_s``), so there is no
    unit then instead of a wrong one.
    """
    words = quantity.split("_")
    for start in range(1, len(words)):
        unit = _UNIT_BY_NAME_SUFFIX.get("_".join(words[start:]))
        if unit is not None:
            return None if words[start - 1] in _UNIT_WORDS else unit
    return None


def _finite_or_none(value: float | None) -> float | None:
    return value if value is not None and math.isfinite(value) else None


def _no_sizing(warnings: Iterable[RuleWarning]) -> str:
    reasons = [
        f"<li>{_e(warning.message)}</li>"
        for warning in warnings
        if warning.quantity == _CHART_MASS_QUANTITY
    ]
    return (
        "<p>There is no pour time, so the choke, the element areas, the flow, the ingate "
        "velocities and the filter areas were not calculated. The mass-time chart does not cover "
        "the mass, and a chart is never extrapolated.</p>"
    ) + (_notice_block("Reason", reasons) if reasons else "")


# --- inputs -----------------------------------------------------------------------------


def _inputs_table(
    inputs: GatingInputs,
    *,
    gate_level: str,
    metal_level: str,
    left_out: Sequence[bool],
    used: bool,
    velocities_used: bool,
) -> str:
    """The inputs with their sources.

    The two levels are HTML, because their digits depend on the casting. Without ``used`` the
    steps after the pour time did not run. Without ``velocities_used`` there are no ingate
    velocities, so what only they need had no effect. ``left_out`` says which ingates are left
    out: their entered areas had no effect either.
    """
    always: list[_InputRow] = [
        _given("Reference gate level", gate_level),
        _given("Metal level in the pouring basin", metal_level),
        _sourced("Solid density", inputs.density_solid_kg_per_m3, "kg/m3"),
        _given("Gating system mass", _number(inputs.gating_mass_kg, "kg")),
        _optional(
            "Riser volumes",
            _listed(_volume(float(volume)) for volume in inputs.riser_volumes_m3),
            "no risers",
        ),
        *_pour_time_rows(inputs.pour_time),
        _given("Number of ingates", _exact(len(inputs.ingates))),
    ]
    mu = inputs.loss_coefficient
    ratio = inputs.gating_ratio
    limit = inputs.velocity_limit
    split = inputs.flow_split
    # The section does not check these identifiers, so one without words is shown as it is.
    head_method = mu.effective_head_method
    mold_class = MOLD_CLASS_WORDS.get(inputs.mold_class, inputs.mold_class)
    system_type = SYSTEM_TYPE_WORDS.get(ratio.system_type, ratio.system_type)
    for_sizing: list[_InputRow] = [
        _sourced("Liquid density", inputs.density_liquid_kg_per_m3, "kg/m3"),
        (
            "Loss coefficient mu",
            _number(mu.value),
            _keys(mu.source_keys),
            _NO_RANGE if mu.valid_range is None else _e(mu.valid_range.format_bounds()),
        ),
        (
            "Effective-head method of mu",
            "<strong>not stated</strong>"
            if head_method is None
            else _e(HEAD_METHOD_WORDS.get(head_method, head_method)),
            _keys(mu.source_keys),
            _NOT_APPLICABLE,
        ),
        _sourced("Gravity g", inputs.gravity_m_per_s2, "m/s2"),
        _given("Mold class", _e(mold_class)),
        (
            "Gating ratio (sprue bottom : runner : ingates)",
            " : ".join(_number(part) for part in ratio.ratio),
            _keys(ratio.source_keys),
            _NO_RANGE,
        ),
        ("System type", _e(system_type), _keys(ratio.source_keys), _NOT_APPLICABLE),
    ]
    # Without velocities the label of the row has the mark, for all areas.
    marks = [" (not used)" if velocities_used and out else "" for out in left_out]
    for_velocities: list[_InputRow] = [
        _optional(
            "Ingate areas",
            _listed(
                _NOT_GIVEN if ingate.area_m2 is None else f"{_shown(ingate.area_m2, _area)}{mark}"
                for ingate, mark in zip(inputs.ingates, marks, strict=True)
            )
            if _areas_entered(inputs)
            else "",
            "not given: taken from the gating ratio, split evenly",
        ),
        _optional(
            "Flow split",
            ", ".join(_number(fraction) for fraction in split or ()),
            "not given: in proportion to the ingate areas" if split is None else "empty",
        ),
        _sourced("Ingate velocity limit", limit.velocity_limit_m_per_s, "m/s"),
        _given(
            "Velocity limit verified for the alloy family",
            "yes" if limit.verified else "<strong>no</strong>",
        ),
    ]
    for_sizing = [
        *_marked(for_sizing, used=used),
        *_marked(for_velocities, used=velocities_used),
        *_marked(_filter_rows(inputs), used=used),
    ]
    body = "".join(
        f"<tr><td>{_e(label)}</td><td>{value}</td><td>{source}</td><td>{valid}</td></tr>"
        for label, value, source, valid in always + for_sizing
    )
    if not used:
        note = (
            '<p class="note">The inputs marked "not used" need a pour time. Their values were '
            "not used or checked, and a missing source of one of them gave no warning.</p>"
        )
    elif not velocities_used:
        compared = (
            " The entered ingate areas were still compared with the surface of the casting."
            if _areas_entered(inputs)
            else ""
        )
        note = (
            '<p class="note">The inputs marked "not used" count only for an ingate below the '
            "metal level, and there is none. A missing source of the velocity limit gave no "
            f"warning.{compared}</p>"
        )
    elif _areas_entered(inputs) and any(left_out):
        note = (
            '<p class="note">An ingate area marked "not used" is that of an ingate at the metal '
            "level or above it, which is left out.</p>"
        )
    else:
        note = ""
    return (
        f"{_table_open()}{_header_row(('Input', 'Value', 'Source', 'Validity range'))}"
        f"{body}</table>{note}"
    )


def _marked(rows: Iterable[_InputRow], *, used: bool) -> list[_InputRow]:
    """The rows, with a mark in the label of an input that was not used."""
    mark = "" if used else " (not used)"
    return [(f"{label}{mark}", value, source, valid) for label, value, source, valid in rows]


def _given(label: str, value: str) -> _InputRow:
    """A row of an input that belongs to this casting, not to the literature or a foundry."""
    return (label, value, _GIVEN, _NOT_APPLICABLE)


def _optional(label: str, value: str, otherwise: str) -> _InputRow:
    """A row of an input of this casting that may be left out (``value`` is then empty)."""
    return _given(label, value) if value else (label, otherwise, _DASH, _NOT_APPLICABLE)


def _sourced(label: str, parameter: SourcedValue, unit: str = "") -> _InputRow:
    return (label, _number(parameter.value, unit), _keys(parameter.source_keys), _NO_RANGE)


def _pour_time_rows(pour_time: PourTimeInput) -> list[_InputRow]:
    if isinstance(pour_time, ManualPourTime):
        return [_given("Pour time (entered)", _number(pour_time.pour_time_s, "s"))]
    # The section does not check the mass basis, so one without words is shown as it is.
    mass = MASS_BASIS_WORDS.get(pour_time.mass_basis, pour_time.mass_basis)
    basis = ("Mass the pour time is stated for", _e(mass))
    if isinstance(pour_time, SqrtMassPourTime):
        coefficient = pour_time.coefficient_s_per_sqrt_kg
        return [
            _sourced("Pour time coefficient s", coefficient, "s/kg^0.5"),
            (*basis, _keys(coefficient.source_keys), _NOT_APPLICABLE),
        ]
    chart = pour_time.chart
    keys = _keys(pour_time.source_keys)
    points = "<br>".join(
        f"{_number(x, chart.x_unit)}: {_number(y, chart.y_unit)}"
        for x, y in zip(chart.x, chart.y, strict=True)
    )
    valid = f"mass from {_number(chart.x[0], chart.x_unit)} to {_number(chart.x[-1], chart.x_unit)}"
    return [
        ("Mass-time chart (mass: pour time)", points, keys, valid),
        (*basis, keys, _NOT_APPLICABLE),
    ]


def _filter_rows(inputs: GatingInputs) -> list[_InputRow]:
    filters = inputs.filters
    if filters is None:
        return [_optional("Filters", "", "no filter data")]
    rows = [_given("Number of filters", _e(filters.count))]
    for label, parameter, unit in (
        ("Filter capacity", filters.capacity_kg_per_m2, "kg/m2"),
        ("Filter face area over choke area", filters.filter_to_choke_ratio, ""),
    ):
        rows.append(
            (label, _NOT_GIVEN, _DASH, _NOT_APPLICABLE)
            if parameter is None
            else _sourced(label, parameter, unit)
        )
    return rows


# --- method and results -----------------------------------------------------------------


def _method(inputs: GatingInputs, calculation: GatingCalculation) -> str:
    steps = [
        "The effective head comes from the real shape of the casting, from its volume below a "
        "series of levels. It sets the choke, and with it the element areas. The loss coefficient "
        "must have been calibrated with this definition of the effective head; one calibrated with "
        "another definition does not belong to this calculation.",
        "The literature effective head (G1), and the choke it would give, are shown for comparison "
        "only.",
        f"Pour time: {_METHOD_TEXT[calculation.pour_time_method]}.",
    ]
    if calculation.sizing is not None:
        steps.append(
            "The choke (G3) follows from the gross poured mass, the liquid density, the pour time, "
            "the effective head, mu and g; the element areas (G4) from the choke and the gating "
            f"ratio.{_split_text(inputs, calculation)}"
        )
        if calculation.sizing.filters is not None:
            steps.append(
                "The filter area (G7) is the larger one of the given criteria: the capacity of the "
                "filter and the ratio to the choke area."
            )
    items = "".join(f"<li>{_e(step)}</li>" for step in steps)
    return (
        f"<ul>{items}</ul>"
        '<p class="note">G1 to G7 are the equation numbers of the module '
        "<code>mrfoundry.rules.gating</code>.</p>"
    )


def _split_text(inputs: GatingInputs, calculation: GatingCalculation) -> str:
    """How the flow is split, after a space; empty when no ingate has a flow."""
    if all(placement.left_out for placement in calculation.ingates):
        return ""
    by_areas = inputs.flow_split is None
    split = "in proportion to the ingate areas" if by_areas else "by the given fractions"
    where = "the ingates"
    if any(placement.left_out for placement in calculation.ingates):
        where = "the ingates below the metal level"
        split += "" if by_areas else ", scaled to add up to 1"
    return f" The mean flow is split over {where} {split} (G6)."


def _levels_note(*, mold_top_shown: bool) -> str:
    """What the levels are measured along; the direction itself is not in the calculation."""
    not_shown = (
        ""
        if mold_top_shown
        else " The calculation does not record that direction, so it is not shown here."
    )
    return (
        '<p class="note">Levels are heights along the mold-top direction in model coordinates, and '
        f"points are in model coordinates.{not_shown}</p>"
    )


def _heads_table(calculation: GatingCalculation, *, bottom_level: str, top_level: str) -> str:
    heights = calculation.heights
    fill = calculation.fill_head
    profile = calculation.volume_profile
    return _table(
        [
            ("Casting height", _length(heights.casting_height_m)),
            ("Lowest level of the casting", bottom_level),
            ("Highest level of the casting", top_level),
            ("Casting height above the gate", _length(heights.casting_height_above_gate_m)),
            (
                "Casting top above the gate, not limited to the casting height",
                _length(heights.unclamped_height_above_gate_m),
            ),
            ("Metal head above the gate", _length(calculation.head_m)),
            ("Levels of the volume profile", _exact(len(profile.levels_above_gate_m))),
            ("Effective head from the real shape", _length(fill.effective_head_m)),
            ("Share of the casting volume that fills", _percent(fill.filled_volume_fraction)),
            ("Highest level reached above the gate", _length(fill.level_reached_above_gate_m)),
            ("Peak flow over mean flow", _rounded(fill.peak_to_mean_flow_ratio)),
            (
                "Literature effective head (G1), for comparison only",
                _length(calculation.literature_effective_head_m),
            ),
        ]
    )


def _masses_table(calculation: GatingCalculation) -> str:
    masses = calculation.masses
    risers = _listed(_rounded(mass, "kg") for mass in masses.riser_masses_kg)
    return _table(
        [
            ("Casting volume", _volume(masses.casting_volume_m3)),
            ("Casting mass", _rounded(masses.casting_mass_kg, "kg")),
            ("Riser masses", risers or "no risers"),
            ("Gating system mass", _rounded(masses.gating_mass_kg, "kg")),
            ("Gross poured mass", _rounded(masses.gross_poured_mass_kg, "kg")),
            ("Yield (casting mass over gross poured mass)", _percent(masses.yield_fraction)),
        ]
    )


def _positions_table(calculation: GatingCalculation) -> str:
    snapped = [placement.snapped for placement in calculation.ingates]
    given, on_casting = _points(
        [ingate.given_point_m for ingate in snapped],
        [ingate.snapped_point_m for ingate in snapped],
        calculation.heights.casting_height_m,
    )
    return _columns(
        (
            "Ingate",
            "Given point (x, y, z)",
            "Point on the casting (x, y, z)",
            "Distance moved",
            "Level above the gate",
        ),
        (
            (
                _exact(number),
                given[number - 1],
                on_casting[number - 1],
                _length(placement.snapped.snap_distance_m),
                _length(placement.level_above_gate_m),
            )
            for number, placement in enumerate(calculation.ingates, start=1)
        ),
        print_split=3,
    )


def _sizing_table(sizing: GatingSizing, *, areas_entered: bool) -> str:
    areas = sizing.areas
    note = (
        '<p class="note">The choke and the element areas are those of the gating ratio. The ingate '
        "areas were entered; a warning says so when they move or resize the choke.</p>"
        if areas_entered
        else ""
    )
    table = _table(
        [
            ("Pour time", _rounded(sizing.pour_time_s, "s")),
            ("Choke area", _area(sizing.choke_area_m2)),
            ("Choke element from the gating ratio", _e(CHOKE_ELEMENT_WORDS[areas.choke.value])),
            (
                "Choke area from the literature head, for comparison only",
                _area(sizing.literature_choke_area_m2),
            ),
            (
                "Choke area over that from the literature head",
                _rounded(sizing.choke_to_literature_choke_ratio),
            ),
            ("Sprue bottom area", _area(areas.sprue_bottom_m2)),
            ("Runner area", _area(areas.runner_m2)),
            ("Total ingate area from the gating ratio", _area(areas.ingate_total_m2)),
            ("Mean flow", _flow(sizing.flow_m3_per_s)),
        ]
    )
    return table + note


def _velocities_table(
    inputs: GatingInputs, calculation: GatingCalculation, sizing: GatingSizing
) -> str:
    velocities = sizing.velocities
    cells = [
        _LEFT_OUT_CELLS
        if ingate is None or velocities is None
        else (
            _area(ingate.area_m2),
            _flow(ingate.flow_m3_per_s),
            _velocity(ingate.velocity_m_per_s, velocities.velocity_limit_m_per_s),
            "<strong>yes</strong>" if ingate.exceeds_limit else "no",
        )
        for ingate in calculation.ingate_flows
    ]
    used = "entered" if _areas_entered(inputs) else "from the gating ratio"
    table = _columns(
        (
            "Ingate",
            "Area from the gating ratio",
            f"Area used ({used})",
            "Mean flow",
            "Mean velocity",
            "Above the limit",
        ),
        (
            (
                _exact(number),
                _area(ratio_area),
                *row,
            )
            for number, (ratio_area, row) in enumerate(
                zip(sizing.areas.ingate_areas_m2, cells, strict=True), start=1
            )
        ),
        print_split=3,
    )
    if velocities is None:
        return (
            f"{table}<p>No ingate lies below the metal level, so there is no velocity to check "
            "against the velocity limit.</p>"
        )
    verified = "verified" if inputs.velocity_limit.verified else "not verified"
    limit = _number(velocities.velocity_limit_m_per_s, "m/s")
    return f"{table}<p>Velocity limit: {limit}, {verified} for the alloy family.</p>"


def _filters(sizing: GatingSizing) -> str:
    filters = sizing.filters
    if filters is None:
        return "<p>No filter data were given.</p>"

    def criterion(area_m2: float | None, keys: Sequence[str]) -> str:
        return _NOT_GIVEN if area_m2 is None else f"{_area(area_m2)} (source: {_keys(keys)})"

    return _table(
        [
            (
                "Face area per filter from the capacity",
                criterion(filters.from_capacity_m2, filters.from_capacity_source_keys),
            ),
            (
                "Face area per filter from the choke",
                criterion(filters.from_choke_m2, filters.from_choke_source_keys),
            ),
            ("Face area needed per filter", _area(filters.required_m2)),
            ("Governing criterion", _e(FILTER_CRITERION_WORDS[filters.governing.value])),
        ]
    )


# --- helpers ----------------------------------------------------------------------------


def _columns(names: Sequence[str], rows: Iterable[Sequence[str]], *, print_split: int) -> str:
    """A table with a header row; the names are plain text, the cells are HTML.

    For print the exact values are in the cells, and all columns side by side would be so narrow
    that numbers break in the middle. The columns from ``print_split`` on are then a second table,
    which repeats the first column.
    """
    if not _FOR_PRINT.get():
        return _header_table(names, rows)
    kept = list(rows)
    first = _header_table(names[:print_split], [row[:print_split] for row in kept])
    second = _header_table(
        (names[0], *names[print_split:]), [(row[0], *row[print_split:]) for row in kept]
    )
    return f"{first}<p>&nbsp;</p>{second}"


def _header_table(names: Iterable[str], rows: Iterable[Iterable[str]]) -> str:
    body = "".join("<tr>" + "".join(f"<td>{cell}</td>" for cell in row) + "</tr>" for row in rows)
    return f"{_table_open()}{_header_row(names)}{body}</table>"


def _header_row(names: Iterable[str]) -> str:
    """The header row; for print in a ``<thead>``, which the PDF repeats after a page break."""
    row = "<tr>" + "".join(f"<th>{_e(name)}</th>" for name in names) + "</tr>"
    return f"<thead>{row}</thead>" if _FOR_PRINT.get() else row


def _keys(keys: Sequence[str]) -> str:
    """The keys, or that there is no source. The keys of an unused input are not checked, so a
    single string counts as one key and a blank key as none."""
    given = (keys,) if isinstance(keys, str) else keys
    return ", ".join(f"<code>{_e(key)}</code>" for key in given if str(key).strip()) or _NO_SOURCE


def _number(value: float, unit: str = "") -> str:
    """An input, shown exactly."""
    return _shown(value, lambda number: _exact(number, unit))


def _shown(value: float, show: Callable[[float], str]) -> str:
    """An input as ``show`` writes it; ``float`` because it may be a NumPy scalar.

    An input that was not used was not checked either: what is not a number is shown as text.
    """
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return _e(value)
    return show(number)


def _rounded(value: float, unit: str = "", digits: int = _DIGITS) -> str:
    """A result, rounded for display, with its exact value."""
    number = format_significant(display_zero(value), digits)
    return _exact(value, unit, shown=f"{number} {unit}" if unit else number)


def _velocity(velocity_m_per_s: float, limit_m_per_s: float) -> str:
    """A velocity; it reads as its limit, which is shown exactly, only when it is equal to it."""
    digits = pair_digits(display_zero(velocity_m_per_s), limit_m_per_s, min_digits=_DIGITS)
    return _rounded(velocity_m_per_s, "m/s", digits)


def _percent(fraction: float) -> str:
    """A fraction of a whole in percent, with its exact value; below 1 it never reads 100 %."""
    percent = 100.0 * display_zero(fraction)
    digits = _DIGITS
    number = format_significant(percent, digits)
    # Ends at 17 digits at the latest: they tell the largest float below 1, in percent, from 100.
    while fraction < 1.0 and float(number) >= 100.0:
        digits += 1
        number = format_significant(percent, digits)
    return _exact(fraction, shown=f"{number} %")


def _flow(flow_m3_per_s: float) -> str:
    """A volume flow in cm3/s."""
    return _scaled(flow_m3_per_s, m3_to_cm3(flow_m3_per_s), "m3/s", "cm3/s")


def _length(length_m: float, digits: int = _DIGITS) -> str:
    """A length or a level in mm; a rounding residue such as ``1e-17`` m reads 0."""
    exact = float(length_m)
    shown = _shown_mm(exact)
    number = format_significant(display_zero(shown), digits)
    return _scaled(exact, shown, "m", "mm", number=number)


def _shown_mm(length_m: float) -> float:
    return m_to_mm(display_zero(float(length_m), LENGTH_ZERO_BELOW_M))


def _positions(positions_m: Sequence[float], casting_height_m: float) -> list[str]:
    """Levels, or coordinates along one axis, at least as fine as the casting height."""
    digits = level_digits(
        [_shown_mm(position) for position in positions_m],
        m_to_mm(casting_height_m),
        min_digits=_DIGITS,
    )
    return [_length(position, count) for position, count in zip(positions_m, digits, strict=True)]


def _points(
    given_m: Sequence[Sequence[float]],
    snapped_m: Sequence[Sequence[float]],
    casting_height_m: float,
) -> tuple[list[str], list[str]]:
    """The given points and the points on the casting, each as one cell.

    The coordinates along one axis are compared with each other: two that differ by a step of the
    casting height or more do not read the same.
    """
    axes = [_positions(axis, casting_height_m) for axis in zip(*given_m, *snapped_m, strict=True)]
    points = [_listed(point) for point in zip(*axes, strict=True)]
    return points[: len(given_m)], points[len(given_m) :]


def _listed(values: Iterable[str]) -> str:
    """Several values (HTML) in one cell; for print one per line, so that a unit at the start of a
    line does not read as part of the next value."""
    return (",<br>" if _FOR_PRINT.get() else ", ").join(values)
