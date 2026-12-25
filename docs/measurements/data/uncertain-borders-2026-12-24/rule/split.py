"""A copy of _split_at_narrowest_stretch with its decisions as parameters, for experiments."""
import numpy as np
from mrfoundry.analysis import hot_spots as hs
def split(zone, values, ascent, inside, lookup, shape, spacing, peaks, *, tol=0.5, below=0.0, above=None, levels=None, info=None):
    """tol: step width; above: top + above is given out first (default tol); below: a step is
    divided down to its lowest pass minus this. All in voxel diagonals. Defaults = the module."""
    n = inside.size; diag = float(np.linalg.norm(spacing)); t = tol*diag
    ab = t if above is None else above*diag
    strides = (shape[1]*shape[2], shape[2], 1)
    if levels is None: levels = hs._contact_passes(zone, values, inside, lookup, shape)
    if not levels: return zone
    res = np.full(n, -1, np.int32); res[peaks] = zone[peaks]
    phase = np.zeros(n, np.int8)
    def grow(above_, ph):
        free = np.flatnonzero((res < 0) & above_)
        if not free.size: return
        part = hs._components(inside[free], shape)
        lo = np.full(part.max()+1, np.iinfo(np.int32).max, np.int32); hi = np.full(part.max()+1, -1, np.int32)
        for o in hs._OFFSETS:
            other = lookup[inside[free] + int(np.dot(o, strides))]
            near = np.where(other >= 0, res[other], -1); to = near >= 0
            np.minimum.at(lo, part[to], near[to]); np.maximum.at(hi, part[to], near[to])
        con = lo < hi; sing = lo == hi; dis = free[con[part]]
        s = free[sing[part]]; res[s] = lo[part[sing[part]]]; phase[s] = ph
        if dis.size:
            res[dis] = hs._nearest_zone(dis, res, inside, lookup, strides, spacing); phase[dis] = ph+1
    lv = list(levels); steps = []
    while lv:
        top = lv[0]; step = [x for x in lv if x >= top - t]; lv = lv[len(step):]; steps.append(step)
        grow(values > top + ab, 1); grow(values >= step[-1] - below*diag, 1)
    jump = np.where(res >= 0, np.arange(n, dtype=ascent.dtype), ascent); 
    left = res < 0
    while not np.array_equal(f := jump[jump], jump): jump = f
    res = res[jump]; phase[left] = 3
    grow(np.ones(n, bool), 4)
    if info is not None: info.update(steps=steps, phase=phase, diag=diag)
    return res
