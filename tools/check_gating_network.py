"""Second, independent solver for the flow through a gating system, compared with the first.

``mrfoundry.rules.gating_network`` is the first solver. This script imports only its public
models and functions. The equations below were derived from the statement of the physics, before
the code of the first solver was read, and the numerical method is of another kind: all ingate
flows at once, no bracketing along the branches.

The problem
-----------

The unknowns are the ingate flows ``q``. The flow of a segment is the sum of those behind it.
The head deficit of ingate ``i`` is::

    F_i(q) = z_i - H + sum over its path of (K + lambda L/D) v_s^2/(2g) + K_f v_f^2/(2g)
             + v_i^2/(2g),       z_i = max(own end level, metal level in the casting)

and the flow obeys ``q_i >= 0, F_i >= 0, q_i F_i = 0``. When the total flow is given instead of
the metal level ``H``, then ``H`` is one more unknown and the given sum one more equation.

The methods
-----------

* **Newton:** semismooth Newton on the Fischer-Burmeister form of the complementarity system,
  with a line search, from several starts; at the end Newton on the ingates that flow only.
* **Transient:** ``M dq/dt = -F(q)``, ``q >= 0``, with the inertia ``L/(g A)`` of the metal in
  every segment, from almost no flow to the steady state. Every step is implicit: a linear
  complementarity problem for a linearized ``F``. The time step grows as the residual falls.

A solution is judged by its own residual only (:func:`residual`), never by the first solver.
A network that a method does not solve is counted and named.

``fill_through_network`` is compared with a Runge-Kutta integration of ``dV/dt = Q(level)``.

All networks, levels, losses and the gravity are random or round **fictitious** values, chosen
to cover the range of the code; they are no foundry data. SI units.

    uv run python tools/check_gating_network.py --seed 1 --count 1000
    uv run python tools/check_gating_network.py --seed 1 --network 17

Exit code 1: a difference above the tolerance, a network no own method solved, an error of the
first solver, two solutions of one network, or a fill time outside its bounds.
"""

import argparse
import itertools
import sys
import time
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field, replace

import numpy as np
import numpy.typing as npt

from mrfoundry.rules.gating_network import (
    NetworkFlow,
    NetworkSegment,
    fill_through_network,
    network_flow_from_level,
    network_split_of_flow,
)

Array = npt.NDArray[np.float64]
Mask = npt.NDArray[np.bool_]

# Fictitious round value: the check needs the same number in both solvers, not a real one.
G_M_PER_S2 = 10.0

# Own solution accepted: head error over the driving head, or flow over the total flow.
RESIDUAL_LIMIT = 1e-14
# Below this the iteration stops: rounding.
RESIDUAL_GOAL = 2e-16
# Largest difference allowed between the solvers, relative. A flow near zero goes with the root
# of a head, so a head error at RESIDUAL_LIMIT may move it by the root of that, 1e-7.
DIFFERENCE_LIMIT = 1e-6
# Networks above this are named as well, but do not fail the check.
NOTABLE_DIFFERENCE = 1e-9

SHAPES = ("single", "series", "central", "star", "tree", "tree of runners")
LEVEL_STYLES = ("equal", "groups", "random", "some above the basin", "near the basin")


@dataclass(frozen=True)
class Case:
    """One random network."""

    label: str
    segments: tuple[NetworkSegment, ...]
    metal_level_m: float
    casting_metal_level_m: float | None


@dataclass(frozen=True)
class System:
    """Complementarity system in scaled numbers: flows over ``flow``, heads over ``head``.

    ``behind[s, i]`` is 1 when the flow of ingate ``i`` passes segment ``s``. With ``free_level``
    the last unknown is the metal level above the lowest discharge level, and the flows sum to 1.
    """

    behind: Array
    feeding: Array
    own: Array
    fed: Array
    exit: Array
    base: Array
    inertia: Array
    free_level: bool
    flow: float
    head: float

    def deficit(self, x: Array, level: float) -> Array:
        """Return ``F``; a negative flow, met only during the iteration, loses negative head."""
        through, before = self.behind @ x, self.feeding @ x
        loss = self.own * through * np.abs(through) + self.fed * before * np.abs(before)
        return np.asarray(self.base - level + self.behind.T @ loss + self.exit * x * np.abs(x))

    def slope(self, x: Array) -> Array:
        """Return the matrix ``dF/dx``."""
        through, before = np.abs(self.behind @ x), np.abs(self.feeding @ x)
        matrix = self.behind.T @ (
            (2 * self.own * through)[:, None] * self.behind
            + (2 * self.fed * before)[:, None] * self.feeding
        )
        matrix[np.diag_indices_from(matrix)] += 2 * self.exit * np.abs(x)
        return np.asarray(matrix)


@dataclass(frozen=True)
class Solution:
    """Ingate flows, metal level and the residual of one own solve."""

    flows_m3_per_s: Array
    metal_level_m: float
    residual: float
    starts: int = 1

    @property
    def converged(self) -> bool:
        """Whether the own residual is small enough."""
        return self.residual <= RESIDUAL_LIMIT


def ingate_names(segments: Sequence[NetworkSegment]) -> list[str]:
    """Return the names of the segments that feed no other, in order."""
    feeders = {s.fed_by for s in segments}
    return [s.name for s in segments if s.name not in feeders]


def build(
    segments: Sequence[NetworkSegment],
    casting_metal_level_m: float | None,
    *,
    metal_level_m: float | None = None,
    flow_m3_per_s: float | None = None,
) -> tuple[System, float]:
    """Return the scaled system and the lowest discharge level, its zero of head."""
    by_name = {s.name: k for k, s in enumerate(segments)}
    names = ingate_names(segments)
    behind = np.zeros((len(segments), len(names)))
    feeding = np.zeros_like(behind)
    for i, name in enumerate(names):
        at: str | None = name
        while at is not None:
            k = by_name[at]
            behind[k, i] = 1.0
            at = segments[k].fed_by
    own, fed = np.zeros(len(segments)), np.zeros(len(segments))
    for k, s in enumerate(segments):
        friction = s.friction_factor * s.length_m / s.hydraulic_diameter_m
        own[k] = (s.loss_coefficient + friction) / (2 * G_M_PER_S2 * s.area_m2**2)
        if s.fed_by is not None:
            feeder = by_name[s.fed_by]
            feeding[k] = behind[feeder]
            area_m2 = segments[feeder].area_m2
            fed[k] = s.feeding_loss_coefficient / (2 * G_M_PER_S2 * area_m2**2)
    areas = np.array([segments[by_name[n]].area_m2 for n in names])
    leave = 1 / (2 * G_M_PER_S2 * areas**2)
    levels = np.array([segments[by_name[n]].end_level_m for n in names])
    if casting_metal_level_m is not None:
        levels = np.maximum(levels, casting_metal_level_m)
    lowest = float(levels.min())
    # Head that flows in proportion to the ingate areas would need, for the scales.
    split = areas / areas.sum()
    need = behind.T @ (own * (behind @ split) ** 2 + fed * (feeding @ split) ** 2)
    need = need + leave * split**2
    if metal_level_m is not None:
        head = metal_level_m - lowest
        flow = float(np.sqrt(head / np.median(need)))
        # Exact differences of the given levels, so a large datum costs no digits.
        base = (levels - metal_level_m) / head
    else:
        assert flow_m3_per_s is not None
        flow = flow_m3_per_s
        head = float(np.median(need)) * flow**2
        base = (levels - lowest) / head
    scale = flow**2 / head
    inertia = behind.T @ (
        np.array([s.length_m / (G_M_PER_S2 * s.area_m2) for s in segments])[:, None] * behind
    )
    # An ingate has some length of metal in it even if its own length were zero.
    inertia[np.diag_indices_from(inertia)] += 1e-3 * float(np.max(np.diag(inertia))) + 1e-300
    system = System(
        behind=behind,
        feeding=feeding,
        own=own * scale,
        fed=fed * scale,
        exit=leave * scale,
        base=base,
        inertia=inertia / float(np.max(np.diag(inertia))),
        free_level=metal_level_m is None,
        flow=flow,
        head=head,
    )
    return system, lowest


def residual(system: System, x: Array, level: float) -> float:
    """Return the largest violation of the system: relative head error, or relative flow.

    An ingate counts with the smaller of its deficit and its flow, so one with flow must balance
    the heads and one without must not lack a flow. Negative flows count in full.
    """
    total = float(x.sum())
    drive = level if system.free_level else 1.0
    if not (np.isfinite(total) and np.isfinite(level)) or total <= 0 or drive <= 0:
        return float("inf")
    worst = np.abs(np.minimum(system.deficit(x, level) / drive, x / total)).max()
    return max(float(worst), abs(total - 1.0) if system.free_level else 0.0)


def _solve(matrix: Array, right: Array) -> Array:
    try:
        return np.asarray(np.linalg.solve(matrix, right))
    except np.linalg.LinAlgError:
        return np.asarray(np.linalg.lstsq(matrix, right, rcond=None)[0])


def _border(system: System, matrix: Array, weight: Array) -> Array:
    """Add the unknown metal level, with ``-weight`` in the rows of the ingates."""
    n = len(weight)
    full = np.zeros((n + 1, n + 1))
    full[:n, :n] = matrix
    full[:n, n] = -weight
    full[n, :n] = 1.0
    return full


def polish(system: System, x: Array, level: float) -> tuple[Array, float, float]:
    """Newton on the ingates with flow only, the others at exactly zero; keep the best."""
    x = np.maximum(x, 0.0)
    best = (x, level, residual(system, x, level))
    drive = level if system.free_level else 1.0
    for cut in (1e-10, 1e-7, 1e-5):
        off = (system.deficit(x, level) / max(drive, 1e-300) > x / x.sum()) | (x < cut * x.sum())
        if off.all():
            continue
        y, high, on = np.where(off, 0.0, x), level, ~off
        for _ in range(8):
            right = -system.deficit(y, high)[on]
            matrix = system.slope(y)[np.ix_(on, on)]
            if system.free_level:
                matrix = _border(system, matrix, np.ones(int(on.sum())))
                right = np.append(right, 1.0 - y.sum())
            step = _solve(matrix, right)
            y = y.copy()
            y[on] += step[: int(on.sum())]
            if system.free_level:
                high += float(step[-1])
            error = residual(system, y, high)
            if error < best[2]:
                best = (y, high, error)
    return best


def newton(system: System, start: Array, level: float, max_steps: int = 200) -> Solution:
    """Semismooth Newton with a line search on the Fischer-Burmeister function."""
    n, x = len(start), start.copy()

    def merit(at: Array, high: float) -> tuple[Array, Array, float]:
        lack = system.deficit(at, high)
        value = np.hypot(at, lack) - at - lack
        if system.free_level:
            value = np.append(value, at.sum() - 1.0)
        return lack, value, float(value @ value)

    lack, value, size = merit(x, level)
    for _ in range(max_steps):
        if size < 1e-32:
            break
        norm = np.hypot(x, lack)
        safe = np.where(norm > 0, norm, 1.0)
        by_flow = np.where(norm > 0, x / safe, np.sqrt(0.5)) - 1.0
        by_lack = np.where(norm > 0, lack / safe, np.sqrt(0.5)) - 1.0
        matrix = by_lack[:, None] * system.slope(x)
        matrix[np.diag_indices(n)] += by_flow
        if system.free_level:
            matrix = _border(system, matrix, by_lack)
        step = _solve(matrix, -value)
        share, moved = 1.0, False
        while share > 1e-10:
            y = x + share * step[:n]
            high = level + share * float(step[n]) if system.free_level else level
            new = merit(y, high)
            if new[2] <= (1 - 1e-4 * share) * size:
                x, level, moved = y, high, True
                lack, value, size = new
                break
            share *= 0.5
        if not moved:
            break
    return finish(system, x, level)


def finish(system: System, x: Array, level: float) -> Solution:
    """Polish and return a solution in SI units, the level above the lowest discharge level."""
    if not np.isfinite(x).all() or np.maximum(x, 0.0).sum() <= 0:
        return Solution(np.full(len(x), np.nan), np.nan, float("inf"))
    x, level, error = polish(system, x, level)
    return Solution(x * system.flow, level * system.head, error)


def _linear_complementarity(
    system: System, matrix: Array, right: Array, guess: Mask
) -> tuple[Array, float] | None:
    """Solve ``y >= 0, matrix y - level + right >= 0``, product 0, by its active set."""
    on, n = guess.copy(), len(right)
    for _ in range(3 * n + 10):
        if not on.any():
            if system.free_level:
                return None
            y, high = np.zeros(n), 0.0
        else:
            part, back = matrix[np.ix_(on, on)], -right[on]
            if system.free_level:
                part = _border(system, part, np.ones(int(on.sum())))
                back = np.append(back, 1.0)
            found = _solve(part, back)
            y = np.zeros(n)
            y[on] = found[: int(on.sum())]
            high = float(found[-1]) if system.free_level else 0.0
        slack = matrix @ y - high + right
        new = np.where(on, y > 0, slack < 0)
        if (new == on).all():
            return y, high
        on = new
    return None


def transient(system: System, max_steps: int = 400) -> Solution:
    """Accelerate the metal from almost rest to the steady state, with implicit time steps."""
    n = len(system.base)
    x, level, step_time = np.full(n, 1e-3 / n), 0.0, 0.1
    if system.free_level:
        x, level = np.full(n, 1.0 / n), 1.0
    best = (x, level, residual(system, x, level))
    previous, idle = best[2], 0
    for _ in range(max_steps):
        slope, mass = system.slope(x), system.inertia / step_time
        right = system.deficit(x, 0.0) - (slope + mass) @ x
        found = _linear_complementarity(system, slope + mass, right, x > 0)
        if found is None:
            step_time *= 0.1
            if step_time < 1e-12:
                break
            continue
        x, high = found
        level = high if system.free_level else 0.0
        error = residual(system, x, level)
        idle = 0 if error < 0.9 * best[2] else idle + 1
        if error < best[2]:
            best = (x, level, error)
        if best[2] <= RESIDUAL_GOAL or (best[2] < RESIDUAL_LIMIT and idle > 5):
            break
        ratio = previous / error if 0 < error < float("inf") else 2.0
        step_time = min(step_time * float(np.clip(2 * ratio, 0.5, 20.0)), 1e14)
        previous = error
    return finish(system, best[0], best[1])


def starts(system: System, rng: np.random.Generator, count: int) -> list[tuple[Array, float]]:
    """Return the start in proportion to the areas, then random ones over several decades."""
    n = len(system.base)
    share = system.exit**-0.5
    out = [(share / share.sum(), 1.0 if system.free_level else 0.0)]
    for _ in range(count - 1):
        x = 10 ** rng.uniform(-4, 1, n) * 10 ** rng.uniform(-1, 1)
        x[rng.random(n) < rng.choice([0.0, 0.5])] = 0.0
        out.append((x, 10 ** rng.uniform(-2, 2) if system.free_level else 0.0))
    return out


def newton_from_starts(system: System, rng: np.random.Generator, count: int = 12) -> Solution:
    """Return the first converged Newton solution, or the one with the smallest residual."""
    best: Solution | None = None
    for number, (x, level) in enumerate(starts(system, rng, count), 1):
        new = replace(newton(system, x, level), starts=number)
        if best is None or new.residual < best.residual:
            best = new
        if best.converged:
            break
    assert best is not None
    return best


def _coefficient(rng: np.random.Generator, style: int, largest: float) -> float:
    """Return a loss: 0 (style 0), of the order 1 (1), up to ``largest`` (2), or a mixture (3)."""
    if style == 3:
        style = int(rng.integers(3))
    if style == 0:
        return 0.0
    if style == 1:
        return float(rng.uniform(0, min(2.0, largest)))
    return float(10 ** rng.uniform(-2, np.log10(largest)))


def _parents(rng: np.random.Generator, shape: str) -> list[int | None]:
    """Return the feeding segment of each segment; 0 is the root."""
    parents: list[int | None] = [None]

    def runner(start: int, ingates: int) -> None:
        at = start
        for _ in range(ingates):
            parents.append(at)
            at = len(parents) - 1
            parents.append(at)

    if shape == "series":
        runner(0, int(rng.integers(1, 13)))
    elif shape == "central":
        for _ in range(2):
            runner(0, int(rng.integers(1, 7)))
    elif shape == "star":
        parents += [0] * int(rng.integers(1, 25))
    elif shape == "tree":
        for k in range(1, int(rng.integers(2, 26))):
            parents.append(int(rng.integers(k)))
    elif shape == "tree of runners":
        arms = int(rng.integers(2, 5))
        for _ in range(arms):
            parents.append(0)
            arm = len(parents) - 1
            for _ in range(int(rng.integers(1, 3))):
                runner(arm, int(rng.integers(1, 3)))
    return parents


def random_case(seed: int, index: int) -> Case:
    """Return network ``index`` of a seed; every value is fictitious."""
    rng = np.random.default_rng([seed, index])
    shape = SHAPES[index % len(SHAPES)] if index % 25 else "single"
    if shape == "single" and index % 25:
        shape = "tree"
    style = str(rng.choice(LEVEL_STYLES))
    parents = _parents(rng, shape)
    count = len(parents)
    feeders = set(parents)
    datum, head = float(rng.choice([0.0, 0.0, rng.uniform(-5, 5)])), float(rng.uniform(0.05, 1.0))
    top = datum + head
    groups = datum + head * rng.uniform(0, 0.9, 3)
    losses, feeding, friction = (int(k) for k in rng.integers(0, 4, 3))
    spread = float(rng.choice([0.0, 1.0, 2.0]))
    levels = np.zeros(count)
    for k in range(count):
        levels[k] = {
            "equal": groups[0],
            "groups": rng.choice(groups),
            "random": datum + head * rng.uniform(0, 0.95),
            "some above the basin": datum + head * rng.uniform(0, 1.6),
            "near the basin": top - head * 10 ** rng.uniform(-6, 0),
        }[style]
    leaves = [k for k in range(count) if k not in feeders]
    if rng.random() < 0.15:
        levels[int(rng.choice(leaves))] = top  # exactly at the basin: no flow, no deficit
    if min(levels[k] for k in leaves) >= top:
        levels[leaves[0]] = datum + 0.5 * head
    lowest = min(levels[k] for k in leaves)
    kind = int(rng.integers(5))
    casting: float | None = None
    if kind == 1:
        casting = datum - 0.1 * head  # below every ingate
    elif kind == 2:
        casting = lowest + (top - lowest) * float(rng.uniform(0, 0.99))  # mixed
    elif kind == 3:
        below = [levels[k] for k in leaves if levels[k] < top]
        casting = float(rng.choice(below))  # exactly the level of an ingate
    elif kind == 4:
        casting = top - head * 10 ** float(rng.uniform(-4, -0.5))  # high
    segments = []
    for k, parent in enumerate(parents):
        area = 1e-5 * 10 ** (2 * float(rng.random()) if spread == 2 else spread * rng.random())
        area = float(area)
        segments.append(
            NetworkSegment(
                name=f"s{k}",
                fed_by=None if parent is None else f"s{parent}",
                area_m2=area,
                end_level_m=float(levels[k]) if k in leaves else datum,
                loss_coefficient=_coefficient(rng, losses, 100.0),
                feeding_loss_coefficient=0.0 if parent is None else _coefficient(rng, feeding, 5.0),
                friction_factor=_coefficient(rng, friction, 0.1) if friction else 0.0,
                length_m=float(rng.uniform(0.01, 0.5)),
                hydraulic_diameter_m=float(np.sqrt(area)),
                loss_source_keys=(),
                start_level_m=top if parent is None else None,
            )
        )
    order = rng.permutation(count)
    label = f"{shape}, levels {style}, casting level kind {kind}"
    return Case(label, tuple(segments[int(k)] for k in order), top, casting)


def at_threshold(case: Case, index: int) -> Case:
    """Lower one ingate without flow to the head in front of it, in every fifth network.

    There both its flow and its head deficit are zero, but for rounding: the hardest place.
    """
    if index % 5:
        return case
    system, _ = build(case.segments, case.casting_metal_level_m, metal_level_m=case.metal_level_m)
    own = newton_from_starts(system, np.random.default_rng(index))
    if not own.converged:
        return case
    x = own.flows_m3_per_s / system.flow
    lack_m = system.deficit(x, 0.0) * system.head
    by_name = {s.name: k for k, s in enumerate(case.segments)}
    for i, name in enumerate(ingate_names(case.segments)):
        segment = case.segments[by_name[name]]
        level = segment.end_level_m - float(lack_m[i])
        casting = case.casting_metal_level_m
        if x[i] <= 0 < lack_m[i] and (casting is None or level > casting):
            changed = list(case.segments)
            changed[by_name[name]] = replace(segment, end_level_m=level)
            return replace(case, label=f"{case.label}, threshold", segments=tuple(changed))
    return case


def _first(case: Case, flow_m3_per_s: float | None = None) -> NetworkFlow:
    if flow_m3_per_s is None:
        return network_flow_from_level(
            case.segments,
            metal_level_m=case.metal_level_m,
            gravity_m_per_s2=G_M_PER_S2,
            gravity_source_keys=(),
            casting_metal_level_m=case.casting_metal_level_m,
        ).value
    return network_split_of_flow(
        case.segments,
        flow_m3_per_s=flow_m3_per_s,
        gravity_m_per_s2=G_M_PER_S2,
        gravity_source_keys=(),
        casting_metal_level_m=case.casting_metal_level_m,
    ).value


def _ingate_flows(flow: NetworkFlow) -> Array:
    return np.array([s.flow_m3_per_s for s in flow.segments if s.is_ingate])


@dataclass
class Report:
    """Counts and largest differences of a run."""

    compared: Counter[str] = field(default_factory=Counter)
    unsolved: dict[str, list[int]] = field(default_factory=dict)
    differences: dict[str, list[tuple[float, int]]] = field(default_factory=dict)
    coverage: Counter[str] = field(default_factory=Counter)
    refused: dict[str, list[int]] = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)

    def fail(self, what: str, index: int) -> None:
        """Record a solve that did not converge."""
        self.unsolved.setdefault(what, []).append(index)

    def refuse(self, what: str, index: int, error: Exception) -> None:
        """Record a ValueError of the first solver: neither an agreement nor a difference."""
        self.refused.setdefault(what, []).append(index)
        self.problems.append(f"network {index}, {what}: the first solver raises: {error}")

    def add(self, what: str, value: float, index: int) -> None:
        """Record one difference."""
        self.differences.setdefault(what, []).append((value, index))


def compare(case: Case, index: int, rng: np.random.Generator, report: Report, many: int) -> None:
    """Compare one network at its metal level and at a random given flow."""
    drawn = float(10 ** rng.uniform(-1.5, 0.5))
    flow_m3_per_s: float | None = None
    for mode in ("level", "split"):
        if mode == "split" and flow_m3_per_s is None:
            report.problems.append(f"network {index}: no own flow, split not compared")
            return
        system, lowest = build(
            case.segments,
            case.casting_metal_level_m,
            metal_level_m=case.metal_level_m if mode == "level" else None,
            flow_m3_per_s=flow_m3_per_s,
        )
        own = {"newton": newton_from_starts(system, rng), "transient": transient(system)}
        for name, solution in own.items():
            if not solution.converged:
                report.fail(f"{mode}: {name}", index)
        if own["newton"].converged and own["newton"].starts > 1:
            report.fail(f"{mode}: newton from its first start, solved from another one", index)
        good = {k: v for k, v in own.items() if v.converged}
        try:
            first = _first(case, flow_m3_per_s)
        except ValueError as error:
            report.refuse(mode, index, error)
            first = None
        if not good:
            report.problems.append(f"network {index}, {mode}: no own method converged")
        if good and first is not None:
            report.compared[mode] += 1
        for name, solution in good.items():
            q = solution.flows_m3_per_s
            if first is not None:
                other = _ingate_flows(first)
                worst = float(np.abs(other - q).max() / q.sum())
                report.add(f"{mode}: ingate flow, first - {name}", worst, index)
                total = abs(first.flow_m3_per_s - q.sum()) / q.sum()
                report.add(f"{mode}: total flow, first - {name}", float(total), index)
                if mode == "split":
                    drive = solution.metal_level_m
                    away = abs(first.metal_level_m - lowest - drive) / drive
                    report.add(f"split: metal level, first - {name}", away, index)
                    ulp = float(np.spacing(max(abs(lowest), abs(first.metal_level_m))))
                    report.add(
                        f"split: metal level in rounding units, first - {name} (no limit)",
                        away * drive / ulp,
                        index,
                    )
        if first is not None:
            level = (first.metal_level_m - lowest) / system.head if system.free_level else 0.0
            stated = first.max_head_error_m / system.head
            report.add(f"{mode}: head error the first solver states (no limit)", stated, index)
            error_of_first = residual(system, _ingate_flows(first) / system.flow, level)
            report.add(
                f"{mode}: own residual of the first solver (no limit)", error_of_first, index
            )
        for name, solution in good.items():
            report.add(f"{mode}: own residual of {name} (no limit)", solution.residual, index)
        if good and many:
            unique(system, next(iter(good.values())), mode, index, rng, report, many)
        if good and mode == "level":
            best = min(good.values(), key=lambda s: s.residual)
            flow_m3_per_s = float(best.flows_m3_per_s.sum()) * drawn
            still = int((best.flows_m3_per_s <= 0).sum())
            report.coverage[f"segments {5 * ((len(case.segments) - 1) // 5) + 1}+"] += 1
            report.coverage["with ingates without flow"] += still > 0
            report.coverage["ingates without flow"] += still
            report.coverage["ingates"] += len(system.base)
            report.coverage[case.label.split(",")[0]] += 1
            report.coverage["ingate at the threshold"] += case.label.endswith("threshold")


def unique(
    system: System,
    known: Solution,
    mode: str,
    index: int,
    rng: np.random.Generator,
    report: Report,
    many: int,
) -> None:
    """Solve again from random starts and compare all converged solutions with the known one."""
    q = known.flows_m3_per_s
    for x, level in starts(system, rng, many + 1)[1:]:
        new = newton(system, x, level)
        report.compared[f"{mode}: random starts"] += 1
        if not new.converged:
            report.fail(f"{mode}: random start", index)
            continue
        apart = float(np.abs(new.flows_m3_per_s - q).max() / q.sum())
        report.add(f"{mode}: two solutions from two starts", apart, index)


def check_fill(seed: int, index: int, report: Report) -> None:
    """Compare the filling of a stepped casting with an own integration in time.

    The casting has four layers, each of a constant cross-section, so its volume profile is
    exact for every refinement. ``dt/dV = 1/Q(level)`` is integrated with the classical
    Runge-Kutta steps; since ``Q`` depends on the level only, they are Simpson steps.
    """
    rng = np.random.default_rng([seed, index, 7])
    case = random_case(seed, index)
    leaves = set(ingate_names(case.segments))
    ends = [s.end_level_m for s in case.segments if s.name in leaves]
    low = min(ends)
    head = case.metal_level_m - low
    edges = low + head * np.array([-0.2, 0.1, 0.3, 0.6, float(rng.uniform(0.7, 0.97))])
    # Every ingate must lie in the casting: one above it moves to a random level inside.
    segments = tuple(
        replace(s, end_level_m=float(rng.uniform(low, edges[-1])))
        if s.name in leaves and s.end_level_m > edges[-1]
        else s
        for s in case.segments
    )
    ends = [s.end_level_m for s in segments if s.name in leaves]
    volumes = np.append(0.0, np.cumsum(np.diff(edges) * 10 ** rng.uniform(-3, -1, 4)))
    cache: dict[float, Array] = {}

    def flows(level: float) -> Array | None:
        if level not in cache:
            system, _ = build(segments, level, metal_level_m=case.metal_level_m)
            solution = newton_from_starts(system, rng)
            if not solution.converged:
                solution = transient(system)
            if not solution.converged:
                report.fail(f"fill: level {level!r}", index)
                return None
            cache[level] = solution.flows_m3_per_s
        return cache[level]

    def integrate(steps: int) -> tuple[float, Array] | None:
        fill_time, through = 0.0, np.zeros(len(ends))
        # The flow has a kink at every ingate level, so no step runs across one.
        stops = np.unique(np.concatenate([edges, ends]))
        contents = np.interp(stops, edges, volumes)
        for k in range(len(stops) - 1):
            nodes = np.linspace(stops[k], stops[k + 1], 2 * steps + 1)
            weights = np.tile([2.0, 4.0], steps + 1)[: 2 * steps + 1]
            weights[0] = weights[-1] = 1.0
            part = (contents[k + 1] - contents[k]) * weights / (6 * steps)
            for level, volume in zip(nodes, part, strict=True):
                q = flows(float(level))
                if q is None:
                    return None
                fill_time += float(volume / q.sum())
                through += volume * q / q.sum()
        return fill_time, through

    coarse, fine = integrate(32), integrate(64)
    if coarse is None or fine is None:
        report.problems.append(f"fill {index}: no own fill time")
        return
    own_error = abs(coarse[0] - fine[0]) / fine[0]
    print(f"  fill {index}: {case.label}; own time {fine[0]:.9g} s, own step error {own_error:.1e}")
    errors: list[float] = []
    for parts in (1, 4, 16, 64, 249):
        levels = np.append(
            np.concatenate(
                [np.linspace(a, b, parts + 1)[:-1] for a, b in itertools.pairwise(edges)]
            ),
            edges[-1],
        )
        profile = np.interp(levels, edges, volumes)
        try:
            filling = fill_through_network(
                segments,
                metal_level_m=case.metal_level_m,
                gravity_m_per_s2=G_M_PER_S2,
                gravity_source_keys=(),
                levels_m=[float(v) for v in levels],
                cumulative_volumes_m3=[float(v) for v in profile],
            ).value
        except ValueError as refusal:
            report.refuse("fill", index, refusal)
            return
        error = filling.fill_time_s / fine[0] - 1
        errors.append(abs(error))
        slack = 2 * own_error * fine[0] + 1e-12 * fine[0]
        inside = filling.fill_time_min_s - slack <= fine[0] <= filling.fill_time_max_s + slack
        volume_error = np.abs(np.array(filling.ingate_volumes_m3) - fine[1]).max() / volumes[-1]
        print(
            f"    {4 * parts:5d} layers: min {filling.fill_time_min_s / fine[0] - 1:+.2e}, "
            f"time {error:+.2e}, max {filling.fill_time_max_s / fine[0] - 1:+.2e}, "
            f"ingate volume {volume_error:.1e}{'' if inside else '  OUTSIDE'}"
        )
        if not inside:
            report.problems.append(f"fill {index}: own time outside the bounds, {4 * parts} layers")
    if errors[-1] > max(1e-4, 2 * own_error) or errors[-1] > max(errors[0], 2 * own_error, 1e-12):
        report.problems.append(f"fill {index}: fill_time_s does not converge to the own time")
    report.compared["fill"] += 1


def show(seed: int, index: int) -> None:
    """Print one network with the solutions of all solvers."""
    case = at_threshold(random_case(seed, index), index)
    print(case.label, f"metal {case.metal_level_m!r} casting {case.casting_metal_level_m!r}")
    for s in case.segments:
        print(f"  {s!r}")
    system, _ = build(case.segments, case.casting_metal_level_m, metal_level_m=case.metal_level_m)
    first = _first(case)
    flows = _ingate_flows(first)
    print("first", flows, residual(system, flows / system.flow, 0.0))
    rng = np.random.default_rng([seed, index, 1])
    for name, own in (
        ("newton", newton_from_starts(system, rng)),
        ("transient", transient(system)),
    ):
        print(name, own.flows_m3_per_s, own.residual)


def main() -> int:
    """Run the comparison and return the exit code."""
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--count", type=int, default=500, help="networks to compare")
    parser.add_argument("--first", type=int, default=0, help="index of the first network")
    parser.add_argument("--unique-every", type=int, default=10, help="0: no uniqueness check")
    parser.add_argument("--starts", type=int, default=20, help="random starts for uniqueness")
    parser.add_argument("--fills", type=int, default=3, help="networks with a filling")
    parser.add_argument("--network", type=int, help="only print this network and its solutions")
    args = parser.parse_args()
    if args.network is not None:
        show(args.seed, args.network)
        return 0
    begin, report = time.perf_counter(), Report()
    for index in range(args.first, args.first + args.count):
        rng = np.random.default_rng([args.seed, index, 1])
        many = args.starts if args.unique_every and index % args.unique_every == 0 else 0
        compare(at_threshold(random_case(args.seed, index), index), index, rng, report, many)
    print(f"seed {args.seed}, networks {args.first} to {args.first + args.count - 1}")
    print("coverage: " + ", ".join(f"{k}: {v}" for k, v in sorted(report.coverage.items())))
    for index in range(args.first, args.first + args.fills):
        check_fill(args.seed, index, report)
    print("compared: " + ", ".join(f"{k}: {v}" for k, v in report.compared.items()))
    names = ("level: newton", "level: transient", "split: newton", "split: transient")
    for what in dict.fromkeys((*names, *report.unsolved)):
        where = report.unsolved.get(what, [])
        print(f"own solves not converged, {what}: {len(where)} {sorted(set(where)) or ''}")
    for what in ("level", "split", "fill"):
        where = report.refused.get(what, [])
        print(f"first solver raises ValueError, {what}: {len(where)} {where or ''}")
    for what, values in sorted(report.differences.items()):
        value, index = max(values)
        middle = float(np.median([v for v, _ in values]))
        seen = sorted({i for v, i in values if v > NOTABLE_DIFFERENCE})
        line = f"{what}: largest {value:.2e} (network {index}), median {middle:.1e}"
        if "rounding units" not in what:
            line += f", above {NOTABLE_DIFFERENCE:g}: {len(seen)} networks {seen or ''}"
        print(line)
        if "no limit" not in what:
            over = sorted({i for v, i in values if not v <= DIFFERENCE_LIMIT})
            if over:
                report.problems.append(f"{what}: above {DIFFERENCE_LIMIT:g} in networks {over}")
    print(f"tolerance {DIFFERENCE_LIMIT:g}, time {time.perf_counter() - begin:.0f} s")
    for problem in report.problems:
        print(f"PROBLEM {problem}")
    print("FAILED" if report.problems else "OK")
    return 1 if report.problems else 0


if __name__ == "__main__":
    sys.exit(main())
