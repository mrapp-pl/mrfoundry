import collections, sys, time
import numpy as np
from mrfoundry.geometry import SurfaceMesh
from mrfoundry.mesh import generate_voxel_grid


def box_hole(wall, radius, size=(0.1, 0.08), height=0.04, sectors=48, cy=None):
    SIZE = np.array(size)
    C = np.array([wall + radius, size[1] / 2 if cy is None else cy])
    ang = [2 * np.pi * k / sectors for k in range(sectors)]
    for c in ([0, 0], [1, 0], [0, 1], [1, 1]):
        x, y = SIZE * c - C
        ang.append(np.arctan2(y, x) % (2 * np.pi))
    ang = np.array(sorted(ang))
    ang = ang[np.r_[True, np.diff(ang) > 1e-9]]
    r = np.c_[np.cos(ang), np.sin(ang)]
    with np.errstate(divide="ignore"):
        reach = np.where(r > 1e-12, (SIZE - C) / r, np.where(r < -1e-12, -C / r, np.inf))
    o = C + r * reach.min(1)[:, None]
    i = C + r * radius
    n = len(r)
    f = np.vstack([o, i])
    P = np.vstack([np.c_[f, np.zeros(2 * n)], np.c_[f, np.full(2 * n, height)]])
    F = []
    t = 2 * n
    for a in range(n):
        b = (a + 1) % n
        O, Q, q, s = a, b, n + a, n + b
        F += [
            (O, s, Q),
            (O, q, s),
            (O + t, Q + t, s + t),
            (O + t, s + t, q + t),
            (O, Q, Q + t),
            (O, Q + t, O + t),
            (q, s + t, s),
            (q, q + t, s + t),
        ]
    return P, np.array(F)


def mesh(P, F, rng=None):
    return SurfaceMesh.from_arrays(P, F if rng is None else F[rng.permutation(len(F))])


mm = lambda v: None if v is None else round(v * 1e3, 2)
