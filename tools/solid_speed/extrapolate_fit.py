"""Does every body of question f have the size on the grid that it should have?

A voxel is metal when its center is. A center exactly on a face can fall to either side, and a wall
that is no whole number of voxels becomes thicker or thinner. This checks every body and voxel size
of the study before its times are used: layers across each wall and volume against the exact ones,
and the smallest distance of a cell center from a face, in voxels (0.5 where the wall fits).

    uv run --no-sync python tools/solid_speed/extrapolate_fit.py
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np
from cases import CASTING, RISER, study  # type: ignore[import-not-found]
from extrapolate_runs import NAMES, Shape, make_domain  # type: ignore[import-not-found]

from mrfoundry.mesh import MaterialCategory, generate_voxel_grid

TOLERANCE = 1e-6


def exact_volumes_m3(shape: Shape) -> tuple[float, float]:
    """Casting and riser of the half model."""
    a = shape.lengths_m()
    boss, riser = a["half_boss"], a["half_riser"]
    height = a["rib_top"] - a["base"]
    casting = a["length"] * a["half_width"] * a["base"]
    if shape.round:
        # The union of the round boss and the rib: the rib without its part inside the circle.
        w = a["half_rib"]
        inside = w * math.sqrt(boss**2 - w**2) + boss**2 * math.asin(w / boss)
        area = math.pi * boss**2 / 2 + a["length"] * w - inside
        top = math.pi * riser**2 / 2
    else:
        area = 2 * boss * boss + (a["length"] - 2 * boss) * a["half_rib"]
        top = 2 * riser * riser
    return casting + area * height, top * (a["riser_top"] - a["rib_top"])


def check_bracket(name: str, n: float) -> None:
    """Print one line for a bracket."""
    shape = NAMES[name]
    h = shape.grid_m / n
    domain = make_domain(shape, h)
    ids, a = domain.material_ids, shape.lengths_m()
    metal = np.isin(ids, (CASTING, RISER))
    x, y, z = (domain.origin_m[i] + (np.arange(ids.shape[i]) + 0.5) * h for i in range(3))
    ix, iy = (
        int(np.argmin(np.abs(x - 0.75 * a["length"]))),
        int(np.argmin(np.abs(y - 0.75 * a["half_width"]))),
    )
    iz = int(np.argmin(np.abs(z - (a["base"] + a["rib_top"]) / 2)))
    iboss = int(np.argmin(np.abs(x - a["boss_x"])))
    layers = {
        "length": (
            np.count_nonzero(metal[:, iy, int(np.argmin(np.abs(z - a["base"] / 2)))]),
            a["length"],
        ),
        "half_width": (
            np.count_nonzero(metal[ix, :, int(np.argmin(np.abs(z - a["base"] / 2)))]),
            a["half_width"],
        ),
        "base": (np.count_nonzero(metal[ix, iy, :]), a["base"]),
        "half_rib": (np.count_nonzero(metal[ix, :, iz]), a["half_rib"]),
        "rib_top": (np.count_nonzero(metal[ix, 0, :]), a["rib_top"]),
        "riser_top": (np.count_nonzero(metal[iboss, 0, :]), a["riser_top"]),
    }
    wrong = {
        k: f"{c}/{size / h:.2f}" for k, (c, size) in layers.items() if abs(c - size / h) > TOLERANCE
    }
    faces = [size / h for size in a.values()]
    nearest = min(abs(f - math.floor(f) - 0.5) for f in faces)
    casting, riser = (np.count_nonzero(ids == i) * h**3 for i in (CASTING, RISER))
    exact = exact_volumes_m3(shape)
    print(
        f"| {name} | {n:g} | {1e3 * h:.3f} | {casting / exact[0]:.4f} | {riser / exact[1]:.4f} "
        f"| {nearest:.2f} | {'fits' if not wrong else 'NOT: ' + str(wrong)} |"
    )


def check_body(body: Any, voxel_m: float) -> tuple[int, float]:
    """Layers through the middle of a body of the published study, and its volume ratio."""
    solid = body.solid(voxel_m)
    grid = generate_voxel_grid(solid.mesh, voxel_m, thinnest_wall_m=body.wall_m).grid
    domain = study.generate_material_domain(
        [study.DomainBody("casting", MaterialCategory.CASTING, "fictitious_alloy", solid.mesh)],
        grid,
        sand_thickness_m=2 * voxel_m,
        sand_material="fictitious_sand",
    ).domain
    metal = domain.mask_of(MaterialCategory.CASTING)
    middle = [size // 2 for size in metal.shape]
    middle[body.probe_axis] = slice(None)
    return (
        int(np.count_nonzero(metal[tuple(middle)])),
        domain.volume_of_m3(MaterialCategory.CASTING) / solid.volume_m3,
    )


def main() -> None:
    """Print both tables."""
    print(
        "| bracket | n | h, mm | casting volume | riser volume | center to face | layers |\n|"
        + "---|" * 7
    )
    for name in NAMES:
        for n in (1, 2, 3, 4, 6):
            if NAMES[name].scale <= 2 * NAMES[name].wall_scale or n <= 2:
                check_bracket(name, n)
    bodies: list[tuple[Any, tuple[int, ...]]] = [
        (study.plate(w), (2, 3, 4, 5, 6, 7, 8, 9, 10, 12, 14, 16, 24, 32))
        for w in (0.008, 0.02, 0.06)
    ]
    bodies += [(study.cube(0.04), (4, 5, 6, 7, 8, 9, 10, 12, 14, 16, 24, 32))]
    # The plates of part misfit-plate: a whole number of layers of any voxel size.
    odd = [(k, 0.02 / r) for r in np.linspace(4.05, 15.6, 9).tolist() for k in range(2, 17)]
    for body, numbers in bodies:
        bad: list[Any] = []
        for n in numbers:
            layers, ratio = check_body(body, body.wall_m / n)
            if layers != n or abs(ratio - 1) > TOLERANCE:
                bad.append((n, layers, ratio))
        print(f"{body.name} {1e3 * body.wall_m:g} mm, voxels {numbers}: {bad or 'all fit'}")
    bad = [(k, h) for k, h in odd if check_body(study.plate(k * h), h)[0] != k]
    print(f"{len(odd)} plates of a whole number of layers: {bad or 'all fit'}")


if __name__ == "__main__":
    main()
