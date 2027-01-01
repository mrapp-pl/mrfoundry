"""Numbers of the scheme, for the reference solver and the fast one.

None is a property of a material or of a mold, and none was fitted to a measurement.
docs/theory/filling-solver.md ("Numbers of the scheme") gives the reason of each.
"""

from __future__ import annotations

COURANT_NUMBER = 0.4
"""Share of a cell that may flow through it in one step."""
MAX_TRANSPORT_COURANT_NUMBER = 0.5
"""The transport of the metal is split into shorter steps above this share."""
WAVE_STEP_FACTOR = 0.25
"""Longest step over ``sqrt(voxel / gravity)``, the time scale of the shortest waves."""
SOLVED_FILL = 0.5
"""A cell with more metal than this has a pressure: its center lies in the metal."""
CAPPED_FILL = 0.95
"""Up to this fill, air below a ceiling keeps the pressure 0 in its cell."""
ALMOST_FULL = 1.0 - 1e-5
"""Above this fill a cell needs no surface plane."""
ALMOST_EMPTY = 1e-6
"""Up to this fill a cell gives no plane for the distance to the surface."""
MIN_SURFACE_DISTANCE = 1e-7
"""Smallest distance of a cell center to the surface, in voxels."""
MAX_SURFACE_DISTANCE = 1.5
"""Largest distance between a cell center and a surface in the next cell, in voxels."""
DROP_END_FILL = 1e-2
"""The rear of a free drop with less metal than this moves on as a whole."""
ROUNDING_FILL = 1e-12
"""A fill this close to 0 or 1 is set to 0 or 1; the state reports the sum."""
SMALLEST_WAY = 1e-30
"""Metal that moves by a smaller part of a cell in a step stays where it is. Far below the rounding
of a fill; without it, the volume below a plane underflows and is no number."""
FULL_REGION_ROOM = 1e-9
"""A region with less room than this share of its cells is full. Larger than what the rounding of
:data:`ROUNDING_FILL` adds up to in a run, or a full region would get one more, tiny step."""
EXTRAPOLATED_LAYERS = 3
"""Layers of faces around the metal that get a velocity. The advection reads two."""
SETTLE_PASSES = 8
"""Largest number of passes that move metal from overfull cells to their neighbors."""
PRESSURE_TOLERANCE = 1e-10
"""Largest error of the volume of a cell that the pressure of the fast solver may leave in a step,
in cells. The reference solves the pressure directly and has no such number."""
