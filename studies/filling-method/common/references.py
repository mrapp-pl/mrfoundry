"""Reference values that need more than one line. Derived here, not taken from a book."""

from __future__ import annotations

from functools import lru_cache

import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.linalg import spsolve


def _corner_length(m: int) -> float:
    """Inertial length of the U-bend, over the width of an arm, on m cells per width.

    An ideal liquid that starts from rest has u = grad(phi) with laplace(phi) = 0 and no flow
    through walls. A column that moves with u along straight arms needs the potential
    difference u * L, so L of the bend is what is left after the straight arms.
    """
    arm = 3
    nx, nz = 3 * m, (1 + arm) * m
    inside = np.ones((nx, nz), bool)
    inside[m : 2 * m, m:] = False
    index = -np.ones((nx, nz), int)
    index[inside] = np.arange(inside.sum())
    rows, cols, vals = [], [], []
    diag = np.zeros(inside.sum())
    rhs = np.zeros(inside.sum())
    for a, b in (
        (index[:-1, :], index[1:, :]),
        (index[:, :-1], index[:, 1:]),
    ):
        ok = (a >= 0) & (b >= 0)
        i, j = a[ok], b[ok]
        rows += [i, j]
        cols += [j, i]
        vals += [-np.ones(i.size), -np.ones(i.size)]
        np.add.at(diag, i, 1.0)
        np.add.at(diag, j, 1.0)
    # Potential 1 at the top of the left arm and 0 at the top of the right arm.
    left, right = index[:m, -1], index[2 * m :, -1]
    diag[left] += 2.0
    diag[right] += 2.0
    rhs[left] += 2.0
    n = diag.size
    rows.append(np.arange(n))
    cols.append(np.arange(n))
    vals.append(diag)
    matrix = coo_matrix((np.concatenate(vals), (np.concatenate(rows), np.concatenate(cols))))
    phi = spsolve(matrix.tocsr(), rhs)
    flux = 2.0 * float((1.0 - phi[left]).sum())
    return 1.0 / flux - 2 * arm


@lru_cache(maxsize=1)
def corner_length_ratio() -> float:
    """The bend of ``u_oscillation``, extrapolated from two grids (observed order 4/3)."""
    coarse, fine = _corner_length(16), _corner_length(32)
    return fine + (fine - coarse) / (2 ** (4 / 3) - 1)


def inertial_length_m(width_m: float) -> float:
    return corner_length_ratio() * width_m
