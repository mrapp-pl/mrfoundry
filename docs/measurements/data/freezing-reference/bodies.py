"""Time of each metal body against the exact front (docs/theory/freezing-reference.md, section 6).

Three metal bodies in a row on sand, one-dimensional, FICTITIOUS materials. Run from the root of
the repository: python docs/measurements/data/freezing-reference/bodies.py
"""

import math
import sys

sys.path[:0] = ["packages/mrf-workflow/tests"]
from exact import Piecewise  # noqa: E402

from mrfoundry.solid import OuterConditions, RunSettings, Side, SymmetryPlane  # noqa: E402
from mrfoundry.workflow import BodyRole, MoldAssemblyBody, run_solidification  # noqa: E402
from test_solidification_workflow import (  # noqa: E402  (its fictitious inputs)
    box,
    by_id,
    contact,
    inputs,
    mold,
    tabulated,
)

FRONT = Piecewise(10.0, 1e5, 5e7, 750.0, 850.0, 1000.0, sand=(10.0, 1e5, 300.0))
CELLS = (4, 6, 10, 20)  # depth of the far end of each body from the sand, in cells of 2 mm
NAMES = ("casting", "feeder", "runner", "second_runner")
print(f"eta_s {FRONT.es:.6g} eta_l {FRONT.el:.6g} contact {FRONT.t0:.2f} K")


def layer(a, b, w):
    return box((a, 0.0, 0.0), (b, w, w))


def measure(h, depths, margin):
    end = (depths[-1] / FRONT.es) ** 2 * 1.02
    length = math.ceil(margin * FRONT.w * math.sqrt(end) / 0.004) * 0.004
    w = 2 * h
    roles = (BodyRole.RISER, BodyRole.GATING, BodyRole.GATING)
    ends = list(zip(NAMES[1:], roles, depths, depths[1:], strict=False))
    ends.append(("rest", BodyRole.GATING, depths[-1], length))
    sides = (Side.X_MAX, Side.Y_MIN, Side.Y_MAX, Side.Z_MIN, Side.Z_MAX)
    cut = {side: SymmetryPlane() for side in sides}
    run = run_solidification(
        layer(0.0, depths[0], w),
        inputs(
            materials=by_id(tabulated(), mold(), contact(1e9)),
            spacing_m=h,
            sand_thickness_m=[(length, 0.0), (0.0, 0.0), (0.0, 0.0)],
            outer=OuterConditions(cut),
            bodies=tuple(MoldAssemblyBody(n, r, layer(a, b, w)) for n, r, a, b in ends),
            settings=RunSettings(end_time_s=end),
        ),
    )
    times = {body.name: body.last_solidification_time_s for body in run.bodies}
    print(f"cells of {h * 1e3:g} mm, domain {run.result.domain.shape}, margin {margin}")
    for name, depth in zip(NAMES, depths, strict=False):
        exact = ((depth - h / 2) / FRONT.es) ** 2  # the last cell of the body, at its center
        got = times[name]
        print(
            f"  {name:14s} {depth / h:4.0f} cells  run {got:10.4f} s  exact {exact:10.4f} s"
            f"  {100 * (got / exact - 1):+.3f} %"
        )
    regions = {r.category.value: r.last_solidification_time_s for r in run.regions}
    print("  regions", regions, flush=True)


mm2 = [n * 0.002 for n in CELLS]
measure(0.002, mm2, 5.2)
measure(0.002, mm2, 3.0)  # a shorter row: what the cut ends do
measure(0.001, mm2[:3], 3.0)
