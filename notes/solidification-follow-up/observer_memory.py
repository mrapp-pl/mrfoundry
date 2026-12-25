"""Peak memory of a solidification run with observers against its estimate. FICTITIOUS materials.

Run from the root of the repository on the branch feat/solidification-observers:
python notes/solidification-follow-up/observer_memory.py
"""

import sys
import tracemalloc
from functools import partial

sys.path[:0] = ["packages/mrf-workflow/tests"]
from test_solidification_workflow import (  # noqa: E402
    alloy,
    by_id,
    contact,
    inputs,
    mold,
    module,
    t0,
)

from mrfoundry.geometry.surface_mesh import SurfaceMesh  # noqa: E402
from mrfoundry.solid import (  # noqa: E402
    EvaluationTemperature,
    LiquidRegions,
    NativeUpdateStep,
    Niyama,
    RunSettings,
)
from mrfoundry.workflow import prepare_solidification  # noqa: E402

BLOCK = [((0.0, 0.0, 0.0), (0.2, 0.2, 0.1))]
LUMPS = [((0.0, 0.0, 0.0), (0.2, 0.2, 0.012))] + [
    ((i * 0.04 + 0.004, j * 0.04 + 0.004, 0.012), (i * 0.04 + 0.036, j * 0.04 + 0.036, 0.044))
    for i in range(5)
    for j in range(5)
]
CASES = {
    "block": (BLOCK, 0.0025, 0.02),
    "lumps": (LUMPS, 0.002, 0.02),
    "full": (BLOCK, 0.004, 0.004),
}

for case, (boxes, spacing_m, sand_m) in CASES.items():
    union = t0.boxes_union_mesh(boxes)
    mesh = SurfaceMesh.from_arrays(union.vertices, union.faces, merge_vertices=False)
    for kind in ("none", "regions", "niyama", "both"):
        niyama = Niyama(EvaluationTemperature(temperature_k=790.0, source="fictitious"))
        regions = LiquidRegions()
        observers = {
            "none": [],
            "regions": [regions],
            "niyama": [niyama],
            "both": [niyama, regions],
        }[kind]
        prepared = prepare_solidification(
            mesh,
            inputs(
                materials=by_id(alloy(), mold(c_p=1000.0), contact(1000.0)),
                spacing_m=spacing_m,
                sand_thickness_m=sand_m,
                settings=RunSettings(end_time_s=2000.0, stop_when_solid=True),
            ),
            observers=observers,
            update_step=partial(NativeUpdateStep, threads=2),
        )
        tracemalloc.start()
        run = prepared.run()
        peak = tracemalloc.get_traced_memory()[1]
        tracemalloc.stop()
        estimate = prepared.estimate
        unused = estimate.time_steps - run.result.time_step.step_count
        used = estimate.memory_bytes - unused * module._CURVE_BYTES_PER_STEP
        print(
            f"{case} {kind}: {estimate.cells} cells, {estimate.metal_cells} metal, "
            f"peak {peak / 1e6:.1f} MB, estimate {used / 1e6:.1f} MB ({used / peak - 1:+.0%})",
            flush=True,
        )
