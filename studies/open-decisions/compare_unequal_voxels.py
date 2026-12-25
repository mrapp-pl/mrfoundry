"""The comparison behind #2255: a 20 mm cube on unequal voxels, 100 random positions per row.

uv run python studies/open-decisions/compare_unequal_voxels.py

For the numbers from before #2320, check out 5b96b95 in a second folder and put the ``src`` folders
of its packages first in PYTHONPATH. All values are invented.
"""

from __future__ import annotations

from collections import Counter

from examples import box, surface, turns

from mrfoundry.mesh import generate_voxel_grid, resolution

print(resolution.__file__)
for edge_mm in (2.0, 2.5):
    for ratio in (1.0, 0.5, 0.35, 0.2, 0.12):
        for axis in (0, 2):
            count: Counter[str] = Counter()
            for turn in turns(100):
                spacing_m = [1e-3 * edge_mm] * 3
                spacing_m[axis] *= ratio
                grid = generate_voxel_grid(surface(box((20, 20, 20)), turn), spacing_m)
                wall_m, plus_m = grid.thinnest_wall_m, grid.thinnest_wall_uncertainty_m
                count["thinner section"] += any("hidden" in w.quantity for w in grid.warnings)
                if wall_m is None:
                    count["no value"] += 1
                elif plus_m is not None and abs(wall_m - 0.02) > plus_m:
                    count["wrong, silent"] += not grid.warnings
            print(edge_mm, ratio, axis, {k: v for k, v in count.items() if v})
