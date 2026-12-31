"""Temporary (PR #3393): variants of the linear programs, to find a crash on Windows."""

import os
from types import SimpleNamespace

import scipy.optimize

from mrfoundry.analysis import inscribed_radius

variant = os.environ["MRF_VARIANT"]
print("VARIANT", variant, flush=True)
if variant == "as-is":
    inscribed_radius._solve_program = lambda cost, **p: scipy.optimize.linprog(cost, **p)
elif variant == "no-linprog":
    inscribed_radius._solve_program = lambda cost, **p: SimpleNamespace(x=None, status=4)
elif variant != "one-thread":
    raise SystemExit(f"unknown variant {variant}")
