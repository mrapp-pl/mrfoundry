"""Do the liquid regions of a run show the metal that no riser can reach? FICTITIOUS materials.

Run in the root of the repository::

    uv run python docs/measurements/data/feeding-2026-12-28/regions.py
"""

import importlib
import sys
from typing import Any

import numpy as np

sys.path.insert(0, "tools")
cases = importlib.import_module("feeding_cases")
study = importlib.import_module("feeding_study")

SHAPES = ("two blocks", "120 x 120", "walls of 10, 40 long")


def row(name: str, case: Any) -> None:
    """One run: the times, the void of the feeding model and the largest region cut off."""
    regions = study.LiquidRegions()
    variant = {"": study.VARIANTS["highest, slurry"]}
    result, ledgers = study.freeze(case, variant, observers=[regions], every_steps=8)
    cell_m3 = float(np.prod(case.domain.spacing_m))
    casting_m3 = np.count_nonzero(case.domain.material_ids == study.C) * cell_m3
    void = study.prototype.riser_pipe(ledgers[""]).casting_void_m3 / casting_m3
    riser_s, casting_s = (study.last_solid_s(case, result, part) for part in (study.R, study.C))
    found = [event for region in regions.result.isolated_regions for event in region.isolations]
    largest = max(found, key=lambda event: event.volume_m3, default=None)
    share, cause = "0", "-"
    if largest is not None:
        share, cause = f"{100 * largest.volume_m3 / casting_m3:.2f}", str(largest.cause)
    print(f"| {name} | {riser_s / casting_s:.2f} | {100 * void:.3f} | {share} | {cause} |")


print(
    "| Casting, riser in mm | Riser time / casting time | Void (%) | Largest region (%) | Cause |"
)
print("|---|---|---|---|---|")
for wide, high in ((14, 16), (12, 12), (8, 10), (6, 6)):
    row(f"cube, {wide * 5} x {high * 5}", study.on_cube(wide, high))
for given in study.decision_cases():
    if not any(shape in given["name"] for shape in SHAPES):
        continue
    h_m = given["h_m"]
    quarter = h_m < 0.005
    for mm in (25, 40, 50) if quarter else (30, 50, 70):
        cells = round(mm * 1e-3 / h_m)
        high = round(1.5 * cells)
        if len(given["centers"]) == 2:
            shape = study._both(given["metal"], cells, high)
        else:
            shape = cases.with_riser(given["metal"], given["centers"][0], cells, high, square=True)
        sand = round(0.035 / h_m)
        case = cases.mold("", shape, h_m, sand, open_top=True, quarter=quarter)
        row(f"{given['name']}, {mm} wide", case)
