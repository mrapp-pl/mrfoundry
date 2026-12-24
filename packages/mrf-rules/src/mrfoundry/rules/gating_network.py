"""One-dimensional hydraulic network of a gating system (study; nothing in the program uses it).

:func:`mrfoundry.rules.gating.ingate_velocities` splits the flow of the pour by the ingate areas
or by the engineer's fractions. This module calculates the split from the mass balance and the
energy balance with losses. The derivation, the proofs and the limits are in
``docs/theory/gating-network.md``.

**The network** is a tree of segments (:class:`NetworkSegment`). Its root starts in the pouring
basin; a segment without a segment after it is an ingate. **Heads** are total heads: level plus
pressure head plus velocity head. With ``v = Q / A`` at the end of a segment and ``v_f`` the
velocity at the end of the segment that feeds it, the total head falls along the segment by::

    (K + lambda L / D) v^2 / (2 g) + K_f v_f^2 / (2 g)

An ingate discharges at the level ``z``: its own, or that of the metal in the casting when that is
higher (submerged). Its velocity head is lost in the casting, so the head at its end is
``z + v^2 / (2 g)``. Metal never flows back through an ingate: when the head does not reach ``z``,
its flow is zero, with a warning.

**No coefficient is built in.** Every loss coefficient, the friction factor and ``g`` are inputs
with source keys, as in :mod:`mrfoundry.rules.gating`. A loss coefficient is constant here,
although that of a junction depends on the ratio of the flows in reality.

**The solver.** A part of the tree whose ingates all discharge at one level behaves as one
resistance, ``h = z + C Q^2``, and its split does not depend on the flow. Where the levels differ,
the flow that is left over at the far end of a branch rises strictly with the flow assumed at its
start, so there is one solution and a bracket always holds it. Both need losses that are not
negative, which the inputs must be.

**The model does not hold** where the pressure head in a segment is negative (the metal leaves the
wall or draws in gas, and the segment does not run full) or where an ingate gets no metal; both give
an ``out_of_range`` warning. It is quasi-steady and not validated against measured pours.
"""

import itertools
import math
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Final, NamedTuple

from pydantic import BaseModel, ConfigDict

from mrfoundry.core.validity import Result, RuleWarning, ValidityRange, WarningCode
from mrfoundry.rules.fill_profile import _levels, _volumes
from mrfoundry.rules.gating import (
    GRAVITY_QUANTITY,
    _computed,
    _merge,
    _not_subnormal,
    _positive,
    _sum,
)
from mrfoundry.rules.sources import (
    SourceKeys,
    check_finite,
    check_source_keys,
    missing_source_warning,
)

__all__ = [
    "INGATE_WITHOUT_FLOW_QUANTITY",
    "MAX_SEGMENTS",
    "NETWORK_LOSS_QUANTITY",
    "PRESSURE_HEAD_QUANTITY",
    "PRESSURE_HEAD_RTOL",
    "NetworkFilling",
    "NetworkFlow",
    "NetworkSegment",
    "SegmentFlow",
    "fill_through_network",
    "network_flow_from_level",
    "network_split_of_flow",
]

MAX_SEGMENTS: Final = 100
"""Largest number of segments of a network. A software resource limit, not a physical value."""

NETWORK_LOSS_QUANTITY: Final = "network_loss_coefficients"
"""Quantity of the ``missing_source`` warning about the losses of segments without a source."""

PRESSURE_HEAD_QUANTITY: Final = "segment_pressure_head_m"
"""Quantity of the warning that a segment does not run full."""

INGATE_WITHOUT_FLOW_QUANTITY: Final = "ingate_head_above_discharge_level_m"
"""Quantity of the warning that no metal flows through an ingate."""

PRESSURE_HEAD_RTOL: Final = 1e-9
"""A pressure head is negative only below minus this part of the driving head. It absorbs the
rounding of a segment at exactly the pressure of the air; it is not a physical value."""

_MAX_ITERATIONS: Final = 400
"""Safety stop of one root search, far above the number of steps it needs."""


# ---------------------------------------------------------------------------
# Inputs and results
# ---------------------------------------------------------------------------


@dataclass(frozen=True, kw_only=True)
class NetworkSegment:
    """One segment of the gating system: a sprue, a part of a runner or an ingate.

    Every level is measured upwards from one common datum. Coefficients refer to the velocity
    ``Q / area_m2`` at the end of the segment, except ``feeding_loss_coefficient``.

    Attributes:
        name: Unique name.
        fed_by: Name of the segment that feeds it; ``None`` for the root, fed by the basin.
        area_m2: Cross-section at the end of the segment; for an ingate, the ingate area.
        end_level_m: For an ingate, the level at which it discharges. For another segment, the
            top of its cross-section at its end, where its pressure is lowest.
        loss_coefficient: ``K``, the local losses (entry, bends, filter), not negative.
        feeding_loss_coefficient: ``K_f``, the part of the junction loss that goes with the
            velocity of the feeding segment, not negative; 0 for the root.
        friction_factor: ``lambda`` of the wall friction ``lambda L / D``, not negative.
        length_m: ``L``.
        hydraulic_diameter_m: ``D``, four times the area over the wetted perimeter.
        loss_source_keys: Source keys of the three coefficients; ``()`` without a source.
        start_area_m2: Cross-section at the start of a tapered segment, for the pressure there;
            ``None`` when it is ``area_m2``.
        start_level_m: Top of the cross-section at the start; ``None`` for the end level of the
            feeding segment. The root needs it.
    """

    name: str
    fed_by: str | None
    area_m2: float
    end_level_m: float
    loss_coefficient: float
    feeding_loss_coefficient: float
    friction_factor: float
    length_m: float
    hydraulic_diameter_m: float
    loss_source_keys: SourceKeys
    start_area_m2: float | None = None
    start_level_m: float | None = None


class SegmentFlow(BaseModel):
    """Flow through one segment.

    Attributes:
        name: Name of the segment.
        is_ingate: Whether it is an ingate.
        flow_m3_per_s: ``Q``; that of a runner is the sum of the ingates behind it.
        velocity_m_per_s: Mean velocity ``Q / area_m2`` at its end.
        flow_fraction: ``Q`` over the flow of the root.
        end_total_head_m: Total head at its end, as a level above the datum.
        start_pressure_head_m: Pressure head at its start, behind the local losses.
        end_pressure_head_m: Pressure head at its end; for an ingate, the depth of its level
            below the metal in the casting, or 0.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str
    is_ingate: bool
    flow_m3_per_s: float
    velocity_m_per_s: float
    flow_fraction: float
    end_total_head_m: float
    start_pressure_head_m: float
    end_pressure_head_m: float


class NetworkFlow(BaseModel):
    """Steady flow through a network at one metal level in the casting.

    Attributes:
        flow_m3_per_s: Flow of the root, the sum of the ingate flows.
        metal_level_m: Metal level in the basin: the one given, or the one the given flow needs.
        segments: One :class:`SegmentFlow` per segment, in the order given.
        runs_full: Whether no pressure head is negative (:data:`PRESSURE_HEAD_RTOL`).
        max_head_error_m: Largest error of the energy balance over all paths from the basin to
            an ingate with flow, recalculated from the returned flows.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    flow_m3_per_s: float
    metal_level_m: float
    segments: tuple[SegmentFlow, ...]
    runs_full: bool
    max_head_error_m: float


class NetworkFilling(BaseModel):
    """Filling of a casting through a network.

    Attributes:
        fill_time_s: Time to fill the profile. Exact for a flow whose value falls linearly with
            time in every layer, as through one submerged ingate and a constant cross-section.
        fill_time_min_s: Time if every layer filled at the flow of its lower level.
        fill_time_max_s: Time if every layer filled at the flow of its upper level. The time of
            the model lies between the two.
        ingate_names: The ingates, in the order given.
        ingate_volumes_m3: Volume that enters through each of them; they add up to the casting.
        ingate_peak_velocities_m_per_s: Largest velocity of each over the levels of the profile.
        flows: The network at every level of the profile.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    fill_time_s: float
    fill_time_min_s: float
    fill_time_max_s: float
    ingate_names: tuple[str, ...]
    ingate_volumes_m3: tuple[float, ...]
    ingate_peak_velocities_m_per_s: tuple[float, ...]
    flows: tuple[NetworkFlow, ...]


# ---------------------------------------------------------------------------
# Checked network
# ---------------------------------------------------------------------------


class _Link(NamedTuple):
    """A checked segment. Resistances are heads over squared flows, in s2/m5."""

    name: str
    children: tuple[int, ...]
    own_loss: float  # local losses and friction, by the own flow
    local_loss: float  # the local part of own_loss
    feeding_loss: float  # by the flow of the feeding segment
    end_velocity_head: float  # 1 / (2 g A^2) at the end
    start_velocity_head: float  # the same at the start
    area_m2: float
    start_level_m: float
    end_level_m: float


def _not_negative(value: float, *, name: str) -> float:
    number = check_finite(value, name=name)
    if number < 0.0:
        raise ValueError(f"{name} = {number} must not be negative")
    return number if number == 0.0 else _not_subnormal(number, name=name)


def _level(value: float, *, name: str) -> float:
    number = check_finite(value, name=name)
    return number if number == 0.0 else _not_subnormal(number, name=name)


def _checked(
    segments: Sequence[NetworkSegment], *, gravity_m_per_s2: float
) -> tuple[tuple[_Link, ...], int, tuple[int, ...]]:
    """Return the links, the index of the root and an order with every feeder before its links."""
    items = tuple(itertools.islice(segments, MAX_SEGMENTS + 1))
    if not items:
        raise ValueError("a network needs at least one segment")
    if len(items) > MAX_SEGMENTS:
        raise ValueError(f"a network has at most {MAX_SEGMENTS} segments (MAX_SEGMENTS)")
    index_of: dict[str, int] = {}
    for index, item in enumerate(items):
        if not isinstance(item, NetworkSegment):
            raise TypeError(f"segments[{index}] is not a NetworkSegment")
        if not isinstance(item.name, str) or not item.name.strip():
            raise ValueError(f"segments[{index}] needs a name")
        if item.name in index_of:
            raise ValueError(f"two segments are named {item.name!r}")
        index_of[item.name] = index
    children: list[list[int]] = [[] for _ in items]
    roots = []
    for index, item in enumerate(items):
        if item.fed_by is None:
            roots.append(index)
        elif item.fed_by not in index_of:
            raise ValueError(f"segment {item.name!r} is fed by {item.fed_by!r}, which is unknown")
        else:
            children[index_of[item.fed_by]].append(index)
    if len(roots) != 1:
        raise ValueError(f"exactly one segment is fed by the basin, not {len(roots)}")
    order = [roots[0]]
    for index in order:  # grows while it is read
        order.extend(children[index])
    if len(order) != len(items):
        raise ValueError("the network has a loop: some segments are not fed by the basin")

    links = []
    for index, item in enumerate(items):
        label = f"segment {item.name!r}: "
        area = _positive(item.area_m2, name=label + "area_m2")
        start_area = (
            area
            if item.start_area_m2 is None
            else _positive(item.start_area_m2, name=label + "start_area_m2")
        )
        local = _not_negative(item.loss_coefficient, name=label + "loss_coefficient")
        feeding = _not_negative(
            item.feeding_loss_coefficient, name=label + "feeding_loss_coefficient"
        )
        factor = _not_negative(item.friction_factor, name=label + "friction_factor")
        length = _positive(item.length_m, name=label + "length_m")
        diameter = _positive(item.hydraulic_diameter_m, name=label + "hydraulic_diameter_m")
        end_level = _level(item.end_level_m, name=label + "end_level_m")
        if item.fed_by is None:
            if feeding != 0.0:
                raise ValueError(
                    f"{label}feeding_loss_coefficient must be 0: no segment feeds the root"
                )
            if item.start_level_m is None:
                raise ValueError(f"{label}the root needs start_level_m")
            feeder = item
        else:
            feeder = items[index_of[item.fed_by]]
        start_level = _level(
            feeder.end_level_m if item.start_level_m is None else item.start_level_m,
            name=label + "start_level_m",
        )

        def velocity_head(area_m2: float, label: str = label) -> float:
            # The head 1 / (2 g A^2) of a unit flow; A is squared after the division by it.
            return _computed(
                _computed(1.0 / area_m2, name=label + "1 / A") / area_m2 / 2.0 / gravity_m_per_s2,
                name=label + "1 / (2 g A^2)",
            )

        own_velocity_head = velocity_head(area)
        friction = factor * (length / diameter)
        coefficient = local + friction
        feeding_loss = 0.0 if feeding == 0.0 else feeding * velocity_head(feeder.area_m2)
        for number, what in (
            (coefficient * own_velocity_head, "the loss"),
            (feeding_loss, "the junction loss"),
        ):
            if number != 0.0:
                _computed(number, name=label + what)
        links.append(
            _Link(
                name=item.name,
                children=tuple(children[index]),
                own_loss=coefficient * own_velocity_head,
                local_loss=local * own_velocity_head,
                feeding_loss=feeding_loss,
                end_velocity_head=own_velocity_head,
                start_velocity_head=velocity_head(start_area),
                area_m2=area,
                start_level_m=start_level,
                end_level_m=end_level,
            )
        )
    return tuple(links), roots[0], tuple(order)


# ---------------------------------------------------------------------------
# Solver
# ---------------------------------------------------------------------------


def _root(function: Callable[[float], float], low: float, high: float) -> float:
    """Return the zero of a strictly increasing ``function`` between ``low`` and ``high``.

    ``function`` is not above 0 at ``low`` and not below 0 at ``high``, and the zero stays
    between them. A secant step (the Illinois variant) is taken while it halves the bracket at
    least once in three steps; otherwise the bracket is halved, so the search always ends.
    """
    at_low, at_high = function(low), function(high)
    if at_low >= 0.0:
        return low
    if at_high <= 0.0:
        return high
    last_side = 0
    width_before = high - low
    for step in range(1, _MAX_ITERATIONS + 1):
        width = high - low
        if width <= 4.0 * sys.float_info.epsilon * abs(high):
            break
        halve = False
        if step % 3 == 0:
            halve = width > width_before / 2.0
            width_before = width
        guess = low + width / 2.0
        if not halve:
            secant = low + width * (-at_low / (at_high - at_low))
            if low < secant < high:
                guess = secant
        if not low < guess < high:
            break
        value = function(guess)
        if value == 0.0:
            return guess
        if value < 0.0:
            low, at_low = guess, value
            if last_side < 0:
                at_high /= 2.0
            last_side = -1
        else:
            high, at_high = guess, value
            if last_side > 0:
                at_low /= 2.0
            last_side = 1
    return low + (high - low) / 2.0


class _Solver:
    """The network at fixed discharge levels. Heads are relative to the lowest of them."""

    def __init__(self, links: tuple[_Link, ...], order: tuple[int, ...], levels: list[float]):
        # levels: for an ingate its discharge level; the entries of other links are not read.
        self.links = links
        count = len(links)
        self.level: list[float | None] = [None] * count
        """The common discharge level of the ingates behind a link; None if they differ."""
        self.resistance = [0.0] * count
        """``C`` of ``h = level + C Q^2`` at the start of a link with a common level."""
        self.junction = [0.0] * count
        """The same at the end of the link, in front of its junction."""
        self.lowest = [0.0] * count
        self.main = [-1] * count
        """The branch that a march follows; every other one with unequal levels is solved."""
        nesting = [0] * count
        for index in reversed(order):
            link = links[index]
            if not link.children:
                self.level[index] = self.lowest[index] = levels[index]
                self.resistance[index] = link.own_loss + link.end_velocity_head
                continue
            self.lowest[index] = min(self.lowest[child] for child in link.children)
            common = {self.level[child] for child in link.children}
            if len(common) == 1 and None not in common:
                self.level[index] = self.lowest[index]
                self.junction[index] = self._junction_resistance(link.children)
                self.resistance[index] = _computed(
                    link.own_loss + self.junction[index], name=f"resistance behind {link.name!r}"
                )
                continue
            unequal = sorted(
                (child for child in link.children if self.level[child] is None),
                key=lambda child: nesting[child],
            )
            if unequal:
                self.main[index] = unequal[-1]
                others = nesting[unequal[-2]] + 1 if len(unequal) > 1 else 0
                nesting[index] = max(nesting[unequal[-1]], others)

    def _junction_resistance(self, children: tuple[int, ...]) -> float:
        # h = C Q^2 in front of the junction: sum over the branches of
        # sqrt((C - K_f,j) / C_j) = 1, with the left side rising in C.
        feeding = [self.links[child].feeding_loss for child in children]
        if min(feeding) == max(feeding):
            conductance = math.fsum(1.0 / math.sqrt(self.resistance[c]) for c in children)
            return feeding[0] + 1.0 / conductance / conductance
        high = min(
            loss + self.resistance[child] for loss, child in zip(feeding, children, strict=True)
        )
        return _root(
            lambda c: math.fsum(self._shares(children, c)) - 1.0,
            min(feeding),
            high,
        )

    def _shares(self, children: tuple[int, ...], junction: float) -> list[float]:
        return [
            math.sqrt(max(0.0, junction - self.links[child].feeding_loss) / self.resistance[child])
            for child in children
        ]

    def _most(self, index: int, head: float) -> float:
        """An upper bound of the flow that ``head`` drives into a link."""
        level = self.level[index]
        if level is not None:
            return math.sqrt(max(0.0, head - level) / self.resistance[index])
        return math.fsum(self._most(child, head) for child in self.links[index].children)

    def draw(self, index: int, head: float) -> float:
        """The flow that ``head`` at the start of a link drives into it."""
        if self.level[index] is not None:
            return self._most(index, head)  # exact for a common level
        if head <= self.lowest[index]:
            return 0.0
        return _root(lambda flow: self.excess(index, head, flow), 0.0, self._most(index, head))

    def excess(self, index: int, head: float, flow: float) -> float:
        """``flow`` into a link minus what the ingates behind it take at that flow and head.

        Strictly increasing in ``flow`` and not increasing in ``head``.
        """
        while True:
            level = self.level[index]
            if level is not None:
                return flow - self._most(index, head)
            link = self.links[index]
            head -= link.own_loss * flow * flow
            main = self.main[index]
            rest = flow
            for child in link.children:
                if child != main:
                    rest -= self.draw(child, head - self.links[child].feeding_loss * flow * flow)
            if main < 0 or rest < 0.0:
                return rest
            head -= self.links[main].feeding_loss * flow * flow
            index, flow = main, rest

    def head_for(self, index: int, flow: float) -> float:
        """The head at the start of a link that drives ``flow`` into it."""
        high = self._head_bound(index, flow)
        if self.level[index] is not None:
            return high  # exact for a common level
        return _root(
            lambda head: -self.excess(index, head, flow), min(self.lowest[index], high), high
        )

    def _head_bound(self, index: int, flow: float) -> float:
        level = self.level[index]
        square = flow * flow
        if level is not None:
            return level + self.resistance[index] * square
        link = self.links[index]
        return link.own_loss * square + min(
            self.links[child].feeding_loss * square + self._head_bound(child, flow)
            for child in link.children
        )

    def ingate_flows(self, root: int, head: float, flow: float) -> dict[int, float]:
        """The flows of all ingates for a solved ``head`` and ``flow`` at the root."""
        flows: dict[int, float] = {}
        stack = [(root, head, flow)]
        while stack:
            index, at_start, through = stack.pop()
            link = self.links[index]
            if not link.children:
                flows[index] = through
                continue
            if self.level[index] is not None:
                shares = self._shares(link.children, self.junction[index])
                total = math.fsum(shares)
                stack.extend(
                    (child, 0.0, through * (share / total))
                    for child, share in zip(link.children, shares, strict=True)
                )
                continue
            at_end = at_start - link.own_loss * through * through
            for child in link.children:
                # Each branch is solved again from its own head: the flow left over by a march
                # along a long branch would carry the rounding of all the links before it.
                start = at_end - self.links[child].feeding_loss * through * through
                stack.append((child, start, self.draw(child, start)))
        return flows


# ---------------------------------------------------------------------------
# Rules
# ---------------------------------------------------------------------------


def _network_flow(
    links: tuple[_Link, ...],
    root: int,
    order: tuple[int, ...],
    *,
    metal_level_m: float | None,
    flow_m3_per_s: float | None,
    casting_metal_level_m: float | None,
) -> tuple[NetworkFlow, tuple[RuleWarning, ...]]:
    ingates = [index for index, link in enumerate(links) if not link.children]
    discharge = [
        link.end_level_m
        if casting_metal_level_m is None
        else max(link.end_level_m, casting_metal_level_m)
        for link in links
    ]
    datum = min(discharge[index] for index in ingates)
    solver = _Solver(links, order, [level - datum for level in discharge])
    if metal_level_m is not None:
        head = metal_level_m - datum
        if head <= 0.0:
            raise ValueError(
                f"the metal level, {metal_level_m} m, is not above the lowest level at which an "
                f"ingate discharges, {datum} m: no metal flows"
            )
        flow = solver.draw(root, head)
    else:
        assert flow_m3_per_s is not None
        flow = flow_m3_per_s
        head = solver.head_for(root, flow)
    _computed(head, name="the driving head")
    _computed(flow, name="flow_m3_per_s")
    solved = solver.ingate_flows(root, head, flow)

    # Mass is conserved exactly: a runner carries the sum of the ingates behind it.
    flows = [solved.get(index, 0.0) for index in range(len(links))]
    for index in reversed(order):
        if links[index].children:
            flows[index] = math.fsum(flows[child] for child in links[index].children)
    total = _computed(flows[root], name="flow_m3_per_s")

    results: list[SegmentFlow | None] = [None] * len(links)
    end_heads = [0.0] * len(links)
    warnings: list[RuleWarning] = []
    lowest_pressure: list[tuple[float, int]] = []
    head_error = 0.0
    feeder = {child: index for index, link in enumerate(links) for child in link.children}
    for index in order:
        link, through = links[index], flows[index]
        square = through * through
        if index == root:
            start = head
        else:
            before = flows[feeder[index]]
            start = end_heads[feeder[index]] - link.feeding_loss * before * before
        start_pressure = (
            start
            + datum
            - link.local_loss * square
            - link.start_velocity_head * square
            - link.start_level_m
        )
        end_heads[index] = start - link.own_loss * square
        if link.children:
            end_pressure = (
                end_heads[index] + datum - link.end_velocity_head * square - link.end_level_m
            )
        else:
            end_pressure = discharge[index] - link.end_level_m
            if through > 0.0:
                at_exit = discharge[index] - datum + link.end_velocity_head * square
                head_error = max(head_error, abs(end_heads[index] - at_exit))
                end_heads[index] = at_exit
        if through > 0.0:
            pressure = min(start_pressure, end_pressure)
            if pressure < -PRESSURE_HEAD_RTOL * head:
                lowest_pressure.append((pressure, index))
        results[index] = SegmentFlow(
            name=link.name,
            is_ingate=not link.children,
            flow_m3_per_s=through,
            velocity_m_per_s=through / link.area_m2,
            flow_fraction=through / total,
            end_total_head_m=end_heads[index] + datum,
            start_pressure_head_m=start_pressure,
            end_pressure_head_m=end_pressure,
        )
    warnings.extend(
        RuleWarning(
            code=WarningCode.OUT_OF_RANGE,
            quantity=PRESSURE_HEAD_QUANTITY,
            value=pressure,
            valid_range=ValidityRange(min=0.0, max=math.inf, unit="m"),
            message=(
                f"segment {links[index].name!r}: the pressure head falls to {pressure} m, below "
                "that of the air: the segment does not run full or draws in gas, so the model "
                "does not hold and the flows have low confidence"
            ),
        )
        for pressure, index in sorted(lowest_pressure, key=lambda item: item[1])
    )
    for index in ingates:
        if flows[index] == 0.0:
            missing = end_heads[index] - (discharge[index] - datum)
            warnings.append(
                RuleWarning(
                    code=WarningCode.OUT_OF_RANGE,
                    quantity=INGATE_WITHOUT_FLOW_QUANTITY,
                    value=missing,
                    valid_range=ValidityRange(min=0.0, max=math.inf, unit="m"),
                    message=(
                        f"ingate {links[index].name!r}: the head in front of it does not reach "
                        "the level at which it discharges, so no metal flows through it; metal "
                        "that flows back or gas that is drawn in is not calculated"
                    ),
                )
            )
    value = NetworkFlow(
        flow_m3_per_s=total,
        metal_level_m=head + datum if metal_level_m is None else metal_level_m,
        segments=tuple(result for result in results if result is not None),
        runs_full=not lowest_pressure,
        max_head_error_m=head_error,
    )
    return value, tuple(warnings)


def _sources(
    segments: Sequence[NetworkSegment], gravity: float, gravity_source_keys: SourceKeys
) -> tuple[SourceKeys, tuple[RuleWarning, ...]]:
    keys = check_source_keys(gravity_source_keys, parameter="gravity_m_per_s2")
    warnings = [] if keys else [missing_source_warning(quantity=GRAVITY_QUANTITY, value=gravity)]
    without = []
    merged = []
    for item in segments:
        own = check_source_keys(item.loss_source_keys, parameter=f"the losses of {item.name!r}")
        merged.append(own)
        if not own:
            without.append(repr(item.name))
    if without:
        warnings.append(
            RuleWarning(
                code=WarningCode.MISSING_SOURCE,
                quantity=NETWORK_LOSS_QUANTITY,
                message=(
                    f"the losses of {', '.join(without)} were given without a source "
                    "(TODO(source)); the result has low confidence"
                ),
            )
        )
    return _merge(*merged, keys), tuple(warnings)


def network_flow_from_level(
    segments: Sequence[NetworkSegment],
    *,
    metal_level_m: float,
    gravity_m_per_s2: float,
    gravity_source_keys: SourceKeys,
    casting_metal_level_m: float | None = None,
) -> Result[NetworkFlow]:
    """Return the flow that the metal level in the basin drives through every segment.

    Args:
        segments: The tree of segments, in any order, at most :data:`MAX_SEGMENTS`.
        metal_level_m: Constant metal level in the pouring basin.
        gravity_m_per_s2: Gravitational acceleration ``g``.
        gravity_source_keys: Source keys of ``g``; ``()`` when it has none.
        casting_metal_level_m: Metal level in the casting, the same at every ingate; ``None``
            while no ingate is submerged.

    Returns:
        :class:`NetworkFlow` in ``"m3/s"`` with these warnings:

        * ``missing_source`` on :data:`NETWORK_LOSS_QUANTITY` or
          :data:`~mrfoundry.rules.gating.GRAVITY_QUANTITY`;
        * ``out_of_range`` on :data:`PRESSURE_HEAD_QUANTITY` per segment that does not run full;
        * ``out_of_range`` on :data:`INGATE_WITHOUT_FLOW_QUANTITY` per ingate without flow.

    Raises:
        ValueError: if the segments are not a tree with one root, a number is out of its range,
            the metal level drives no flow, or a value leaves the normal floating-point range.
        TypeError: if an input has the wrong type.
    """
    gravity = _positive(gravity_m_per_s2, name="gravity_m_per_s2")
    items = tuple(itertools.islice(segments, MAX_SEGMENTS + 1))
    links, root, order = _checked(items, gravity_m_per_s2=gravity)
    keys, source_warnings = _sources(items, gravity, gravity_source_keys)
    value, warnings = _network_flow(
        links,
        root,
        order,
        metal_level_m=_level(metal_level_m, name="metal_level_m"),
        flow_m3_per_s=None,
        casting_metal_level_m=_optional_level(casting_metal_level_m),
    )
    return Result[NetworkFlow](
        value=value, unit="m3/s", warnings=source_warnings + warnings, source_keys=keys
    )


def network_split_of_flow(
    segments: Sequence[NetworkSegment],
    *,
    flow_m3_per_s: float,
    gravity_m_per_s2: float,
    gravity_source_keys: SourceKeys,
    casting_metal_level_m: float | None = None,
) -> Result[NetworkFlow]:
    """Return how a given total flow divides, and the metal level in the basin it needs.

    With ``Q`` of :func:`~mrfoundry.rules.gating.pour_flow_m3_per_s` this replaces only the split.
    When all ingates discharge at one level, the fractions depend on neither ``Q`` nor ``g``.

    The arguments, the warnings and the errors are those of :func:`network_flow_from_level`.
    """
    gravity = _positive(gravity_m_per_s2, name="gravity_m_per_s2")
    items = tuple(itertools.islice(segments, MAX_SEGMENTS + 1))
    links, root, order = _checked(items, gravity_m_per_s2=gravity)
    keys, source_warnings = _sources(items, gravity, gravity_source_keys)
    value, warnings = _network_flow(
        links,
        root,
        order,
        metal_level_m=None,
        flow_m3_per_s=_positive(flow_m3_per_s, name="flow_m3_per_s"),
        casting_metal_level_m=_optional_level(casting_metal_level_m),
    )
    return Result[NetworkFlow](
        value=value, unit="m3/s", warnings=source_warnings + warnings, source_keys=keys
    )


def _optional_level(value: float | None) -> float | None:
    return None if value is None else _level(value, name="casting_metal_level_m")


def fill_through_network(
    segments: Sequence[NetworkSegment],
    *,
    metal_level_m: float,
    gravity_m_per_s2: float,
    gravity_source_keys: SourceKeys,
    levels_m: Sequence[float],
    cumulative_volumes_m3: Sequence[float],
) -> Result[NetworkFilling]:
    """Return the fill time and the volume through each ingate as the metal rises in the casting.

    The casting is its fill volume profile, one connected cavity with one metal level. At every
    level of the profile the network is solved as a steady flow. The flow does not rise with the
    level, so the times at the two flows of a layer bracket its fill time.

    Args:
        levels_m: Levels of the profile, from the bottom of the casting to its top, strictly
            increasing, above the same datum as the segments and all below ``metal_level_m``.
        cumulative_volumes_m3: Volume of the casting below each level, from 0.

    The other arguments and the errors are those of :func:`network_flow_from_level`.

    Returns:
        :class:`NetworkFilling` in ``"s"``; a warning that several levels give is there once, as
        at the first of them.
    """
    gravity = _positive(gravity_m_per_s2, name="gravity_m_per_s2")
    items = tuple(itertools.islice(segments, MAX_SEGMENTS + 1))
    links, root, order = _checked(items, gravity_m_per_s2=gravity)
    keys, source_warnings = _sources(items, gravity, gravity_source_keys)
    metal_level = _level(metal_level_m, name="metal_level_m")
    levels = _levels(levels_m)
    volumes = _volumes(cumulative_volumes_m3, count=len(levels))
    if not levels[-1] < metal_level:
        raise ValueError(
            f"the top of the profile, {levels[-1]} m, must be below the metal level, "
            f"{metal_level} m"
        )
    flows = []
    warnings: dict[tuple[str, str], RuleWarning] = {}
    for level in levels:
        value, found = _network_flow(
            links,
            root,
            order,
            metal_level_m=metal_level,
            flow_m3_per_s=None,
            casting_metal_level_m=level,
        )
        flows.append(value)
        for warning in found:
            # The message starts with the kind and the name of the segment.
            warnings.setdefault((warning.quantity, warning.message.split(":")[0]), warning)
    ingates = [index for index, link in enumerate(links) if not link.children]
    times, shortest, longest = [], [], []
    parts: list[list[float]] = [[] for _ in ingates]
    for (volume_below, volume_above), (before, after) in zip(
        itertools.pairwise(volumes), itertools.pairwise(flows), strict=True
    ):
        volume = volume_above - volume_below
        both = before.flow_m3_per_s + after.flow_m3_per_s
        times.append(2.0 * volume / both)
        shortest.append(volume / before.flow_m3_per_s)
        longest.append(volume / after.flow_m3_per_s)
        for part, index in zip(parts, ingates, strict=True):
            pair = before.segments[index].flow_m3_per_s + after.segments[index].flow_m3_per_s
            part.append(volume * (pair / both))
    result = NetworkFilling(
        fill_time_s=_sum(times, name="fill_time_s"),
        fill_time_min_s=_sum(shortest, name="fill_time_min_s"),
        fill_time_max_s=_sum(longest, name="fill_time_max_s"),
        ingate_names=tuple(links[index].name for index in ingates),
        ingate_volumes_m3=tuple(math.fsum(part) for part in parts),
        ingate_peak_velocities_m_per_s=tuple(
            max(flow.segments[index].velocity_m_per_s for flow in flows) for index in ingates
        ),
        flows=tuple(flows),
    )
    return Result[NetworkFilling](
        value=result,
        unit="s",
        warnings=source_warnings + tuple(warnings.values()),
        source_keys=keys,
    )
