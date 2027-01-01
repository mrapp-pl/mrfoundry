# mrf-flow

Mold filling simulation on a grid of cubic cells: free-surface flow of the metal (ADR 0023).
Import name: `mrfoundry.flow`.

What is here today:

- `mrfoundry.flow.FillingProblem`: the open cells, the metal at the start, the inlets with their
  velocity, density and gravity. All in SI units.
- `mrfoundry.flow.FillingSolver`: the solver, in C++ (`mrf-native`) and on several threads.
  `advance(time_s)` goes on to a time, `state()` returns the fill, the velocities and the pressure.
- `mrfoundry.flow.ReferenceFillingSolver`: the same method in NumPy and SciPy, to read and to check
  the fast one with. For small grids.
- `mrfoundry.flow.scheme`: the numbers of the method.
- `mrfoundry.flow.surface_planes`: the volume below a plane in a cell and its inverse.

**Not validated, and with limits.** Walls have no friction, the metal has no viscosity, does not cool
and does not freeze, and there is no air. A time to fill through a sprue cannot be trusted. Every
`FillingState` carries these limits (`model_limits`).
[How the solvers work](../../docs/theory/filling-solver.md) derives the method and lists its errors.

No other package uses it yet.

```python
import numpy as np
from mrfoundry.flow import FillingProblem, FillingSolver

open_cells = np.ones((4, 4, 9), dtype=bool)
open_cells[:, :, 0] = False  # the bottom layer is the inlet
problem = FillingProblem(
    voxel_size_m=0.003,
    open_cells=open_cells,
    density_kg_per_m3=7000.0,  # fictitious
    gravity_m_per_s2=(0.0, 0.0, -9.81),
    inlet_cells=~open_cells,
    inlet_velocity_m_per_s=(0.0, 0.0, 0.1),
)
solver = FillingSolver(problem)
solver.advance(0.12)
print(solver.state().fill.sum() / open_cells.sum())  # 0.5: half full
```

`tools/bench_filling_solver.py` measures time and memory.
