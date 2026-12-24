"""Print the tables of docs/theory/gating-network.md: how far the split by area can be off.

    uv run python tools/study_gating_network.py

The systems are invented; their sizes are only meant to be of a realistic order. No loss
coefficient has a source, so none is recommended: every coefficient is scanned over a range that
is also only an example, and the tables give the smallest and the largest result over the scan.
``g`` is a test input too.
"""

import itertools
import math
from collections.abc import Callable, Iterator, Sequence
from dataclasses import replace
from typing import Final, NamedTuple

from mrfoundry.rules.gating_network import (
    NetworkFlow,
    NetworkSegment,
    fill_through_network,
    network_flow_from_level,
    network_split_of_flow,
)

GRAVITY_M_PER_S2: Final = 9.81
FLOW_M3_PER_S: Final = 4e-4
FAKE: Final = ("FakeLoss2000",)


class Losses(NamedTuple):
    """One choice of the unknown coefficients, the same for all segments of a kind."""

    gate: float = 0.0
    """K of an ingate, by its own velocity."""
    gate_feeding: float = 0.0
    """K_f of an ingate, by the velocity in the runner in front of the junction."""
    run: float = 0.0
    """K of a runner part behind a junction, by its own velocity."""
    friction: float = 0.0
    """lambda of the runner."""


SCAN: Final = {
    "gate": (0.0, 0.5, 1.0, 2.0),
    "gate_feeding": (0.0, 0.5, 1.0),
    "run": (0.0, 0.25, 0.5),
    "friction": (0.0, 0.03, 0.06),
}
MIDDLE: Final = Losses(gate=1.0, gate_feeding=0.5, run=0.25, friction=0.03)

System = Callable[[Losses], list[NetworkSegment]]


def part(
    name: str,
    fed_by: str | None,
    area_cm2: float,
    *,
    level_m: float = 0.0,
    loss: float = 0.0,
    feeding: float = 0.0,
    friction: float = 0.0,
    length_m: float = 0.05,
    start_level_m: float | None = None,
    start_area_cm2: float | None = None,
) -> NetworkSegment:
    """A segment with a square cross-section, whose hydraulic diameter is its side."""
    area_m2 = area_cm2 * 1e-4
    return NetworkSegment(
        name=name,
        fed_by=fed_by,
        area_m2=area_m2,
        end_level_m=level_m,
        loss_coefficient=loss,
        feeding_loss_coefficient=feeding,
        friction_factor=friction,
        length_m=length_m,
        hydraulic_diameter_m=math.sqrt(area_m2),
        loss_source_keys=FAKE,
        start_level_m=start_level_m,
        start_area_m2=None if start_area_cm2 is None else start_area_cm2 * 1e-4,
    )


def sprue(area_cm2: float) -> NetworkSegment:
    """A sprue of 0.25 m shaped like the free stream from a basin level of 0.3 m."""
    return part(
        "sprue",
        None,
        area_cm2,
        length_m=0.25,
        start_level_m=0.25,
        start_area_cm2=area_cm2 * math.sqrt(0.3 / 0.05),
    )


def one_sided(
    runner_cm2: Sequence[float], gates_cm2: Sequence[float], *, sprue_cm2: float = 4.0
) -> System:
    """Ingates one after another, 0.1 m apart, on a runner fed from one end."""

    def build(losses: Losses) -> list[NetworkSegment]:
        segments = [sprue(sprue_cm2)]
        before = "sprue"
        for number, (runner, gate) in enumerate(zip(runner_cm2, gates_cm2, strict=True), start=1):
            segments.append(
                part(
                    f"runner {number}",
                    before,
                    runner,
                    loss=0.0 if number == 1 else losses.run,
                    friction=losses.friction,
                    length_m=0.1,
                )
            )
            before = f"runner {number}"
            segments.append(
                part(f"gate {number}", before, gate, loss=losses.gate, feeding=losses.gate_feeding)
            )
        return segments

    return build


def central(runner_cm2: float, gate_cm2: float) -> System:
    """Two equal arms with two ingates each."""

    def build(losses: Losses) -> list[NetworkSegment]:
        segments = [sprue(4.0)]
        for side in "LR":
            before = "sprue"
            for number in (1, 2):
                name = f"runner {side}{number}"
                segments.append(
                    part(
                        name,
                        before,
                        runner_cm2,
                        loss=0.0 if number == 1 else losses.run,
                        friction=losses.friction,
                        length_m=0.1,
                    )
                )
                segments.append(
                    part(
                        f"gate {side}{number}",
                        name,
                        gate_cm2,
                        loss=losses.gate,
                        feeding=losses.gate_feeding,
                    )
                )
                before = name
        return segments

    return build


SYSTEMS: Final[tuple[tuple[str, System], ...]] = (
    ("A one-sided, 4:8:8", one_sided([8] * 4, [2] * 4)),
    ("B one-sided, 4:8:4", one_sided([8] * 4, [1] * 4)),
    ("C one-sided, 4:8:2", one_sided([8] * 4, [0.5] * 4)),
    ("D as A, runner 8-6-4-2", one_sided([8, 6, 4, 2], [2] * 4)),
    ("E central, 4:8:8, arms of 4", central(4, 2)),
    ("F one-sided, 4:8:8, 2 ingates", one_sided([8] * 2, [4] * 2)),
    ("G as A, 8 ingates", one_sided([8] * 8, [1] * 8)),
)


def scan() -> Iterator[Losses]:
    for values in itertools.product(*SCAN.values()):
        yield Losses(**dict(zip(SCAN, values, strict=True)))


def split(segments: Sequence[NetworkSegment]) -> NetworkFlow:
    return network_split_of_flow(
        segments,
        flow_m3_per_s=FLOW_M3_PER_S,
        gravity_m_per_s2=GRAVITY_M_PER_S2,
        gravity_source_keys=FAKE,
    ).value


def ratios(segments: Sequence[NetworkSegment]) -> list[float]:
    """Velocity of every ingate over the common velocity of the split by area."""
    gates = [item for item in split(segments).segments if item.is_ingate]
    areas = [item.area_m2 for item in segments if item.name.startswith("gate")]
    today = FLOW_M3_PER_S / math.fsum(areas)
    return [gate.velocity_m_per_s / today for gate in gates]


def row(*cells: object) -> None:
    print("| " + " | ".join(str(cell) for cell in cells) + " |")


def head(*cells: str) -> None:
    row(*cells)
    print("|" + "---|" * len(cells))


def percent(ratio: float) -> str:
    number = round(100 * (ratio - 1))
    return f"{number:+d} %" if number else "0 %"


def print_scan() -> None:
    print("\n### Velocity against the split by area, over the whole scan\n")
    head("System", "First ingate", "Last ingate", "Fastest, worst case", "Slowest, worst case")
    for name, system in SYSTEMS:
        found = [ratios(system(losses)) for losses in scan()]
        first, last = [r[0] for r in found], [r[-1] for r in found]
        row(
            name,
            f"{percent(min(first))} to {percent(max(first))}",
            f"{percent(min(last))} to {percent(max(last))}",
            percent(max(max(r) for r in found)),
            percent(min(min(r) for r in found)),
        )


def print_one_at_a_time() -> None:
    print("\n### System A, one coefficient at a time, the others at 0\n")
    head("Coefficient", "Value", "Gate 1", "Gate 2", "Gate 3", "Gate 4")
    system = SYSTEMS[0][1]
    for name, values in SCAN.items():
        for value in (values[1], values[-1]):
            row(name, value, *(percent(r) for r in ratios(system(Losses(**{name: value})))))
    print("\nThe middle of the scan:", MIDDLE, "\n")
    head("System", "First ingate", "Last ingate")
    for name, system in SYSTEMS:
        found = ratios(system(MIDDLE))
        row(name, percent(found[0]), percent(found[-1]))


def print_runs_full() -> None:
    print("\n### What the sprue base must lose so that the system runs full\n")
    head("System", "Without losses behind the sprue", "Over the scan")
    for name, system in SYSTEMS:

        def needed(losses: Losses, system: System = system) -> float:
            # The pressure head at the sprue bottom is the head that the rest of the system needs
            # minus the velocity head there, plus the loss of the sprue base.
            segments = system(losses)
            speed = FLOW_M3_PER_S / segments[0].area_m2
            bottom = split(segments).segments[0]
            return max(0.0, -bottom.end_pressure_head_m / (speed * speed / 2 / GRAVITY_M_PER_S2))

        found = [needed(losses) for losses in scan()]
        row(name, f"{needed(Losses()):.2f}", f"{min(found):.2f} to {max(found):.2f}")


def print_levels() -> None:
    print("\n### Two ingates at two levels, casting 0.2 m high, basin level 0.3 m\n")
    volume = 2e-3
    layers = 200
    levels = [0.2 * n / layers for n in range(layers + 1)]
    head(
        "Upper ingate (mm)",
        "Share of the lower one at the start",
        "Share of the lower one in the volume",
        "Peak velocity, lower",
        "Peak velocity, upper",
    )
    for upper in (0.0, 0.02, 0.05, 0.1, 0.15):
        segments = [
            part("sprue", None, 8.0, start_level_m=0.0, loss=0.0),
            part("gate low", "sprue", 1.0, loss=1.0),
            part("gate high", "sprue", 1.0, loss=1.0, level_m=upper),
        ]
        filling = fill_through_network(
            segments,
            metal_level_m=0.3,
            gravity_m_per_s2=GRAVITY_M_PER_S2,
            gravity_source_keys=FAKE,
            levels_m=levels,
            cumulative_volumes_m3=[volume * level / 0.2 for level in levels],
        ).value
        mean = volume / filling.fill_time_s / 2e-4
        row(
            f"{upper * 1e3:.0f}",
            f"{100 * filling.flows[0].segments[1].flow_fraction:.1f} %",
            f"{100 * filling.ingate_volumes_m3[0] / volume:.1f} %",
            *(percent(peak / mean) for peak in filling.ingate_peak_velocities_m_per_s),
        )


def first_over_last(count: int, area_ratio: float, losses: Losses) -> tuple[float, float, int]:
    """First and last ingate against the mean, and the number of the fastest, for equal ingates."""
    runner_cm2 = 8.0
    gate_cm2 = runner_cm2 / area_ratio / count
    found = ratios(one_sided([runner_cm2] * count, [gate_cm2] * count)(losses))
    return found[0], found[-1], found.index(max(found)) + 1


def print_long_runner() -> None:
    print("\n### One-sided runner, equal ingates: first and last (K of the ingates 1)\n")
    head("Ingates", "Runner / ingates (area)", "Runner loss 0.2, K_f 0", "0.2, 0.2", "0.2, 1")
    for count, area_ratio in itertools.product((2, 4, 8), (0.5, 1.0, 2.0, 4.0)):
        cells = []
        for feeding in (0.0, 0.2, 1.0):
            first, last, fastest = first_over_last(
                count, area_ratio, Losses(gate=1.0, gate_feeding=feeding, run=0.2)
            )
            cells.append(f"{percent(first)}, {percent(last)} (fastest: {fastest})")
        row(count, area_ratio, *cells)


def threshold(count: int, area_ratio: float) -> float:
    """The K_f of the ingates, over the loss of a runner part, at which first and last are equal."""
    run = 0.2
    low, high = 0.0, 100.0
    for _ in range(60):
        middle = (low + high) / 2
        first, last, _fastest = first_over_last(
            count, area_ratio, Losses(gate=1.0, gate_feeding=middle * run, run=run)
        )
        low, high = (middle, high) if first > last else (low, middle)
    return (low + high) / 2


def print_threshold() -> None:
    print("\n### K_f over the loss of a runner part at which first and last are equal\n")
    areas = (1.0, 2.0, 4.0)
    head("Ingates", "n (2 n - 1) / (6 (n + 1))", *(f"Runner / ingates = {a:g}" for a in areas))
    for count in (2, 3, 4, 6, 8, 12):
        estimate = count * (2 * count - 1) / (6 * (count + 1))
        row(count, f"{estimate:.2f}", *(f"{threshold(count, a):.2f}" for a in areas))


def print_split_during_fill() -> None:
    print("\n### Share of each ingate in the flow as the metal rises, basin level 0.3 m\n")
    systems = (
        ("Two ingates at 0 and 100 mm", (0.0, 0.1)),
        ("Four on the runner of A, all at 0", (0.0,) * 4),
        ("Four on the runner of A, the last at 100 mm", (0.0, 0.0, 0.0, 0.1)),
        ("Four on the runner of A, at 0, 50, 100, 150 mm", (0.0, 0.05, 0.1, 0.15)),
    )
    rises = (0.0, 0.05, 0.1, 0.15, 0.2)
    head("System", *(f"Metal at {rise * 1e3:.0f} mm" for rise in rises))
    for name, gate_levels in systems:
        count = len(gate_levels)
        base = one_sided([8] * count, [8 / count] * count)(MIDDLE)
        level_of = {f"gate {n}": level for n, level in enumerate(gate_levels, start=1)}
        segments = [
            replace(item, end_level_m=level_of[item.name]) if item.name in level_of else item
            for item in base
        ]
        cells = []
        for rise in rises:
            flow = network_flow_from_level(
                segments,
                metal_level_m=0.3,
                gravity_m_per_s2=GRAVITY_M_PER_S2,
                gravity_source_keys=FAKE,
                casting_metal_level_m=rise,
            ).value
            shares = [100 * item.flow_fraction for item in flow.segments if item.is_ingate]
            cells.append(" / ".join(f"{share:.0f}" for share in shares) + " %")
        row(name, *cells)


def main() -> None:
    print_scan()
    print_one_at_a_time()
    print_runs_full()
    print_levels()
    print_long_runner()
    print_threshold()
    print_split_during_fill()


if __name__ == "__main__":
    main()
