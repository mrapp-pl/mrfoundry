"""Mold filling simulation: free-surface flow of the metal on a grid of cubic cells.

``FillingSolver`` is the one to use; ``ReferenceFillingSolver`` is the slow reference for small
grids.
"""

from mrfoundry.flow.problem import MODEL_LIMITS, FillingProblem, FillingState
from mrfoundry.flow.reference import ReferenceFillingSolver
from mrfoundry.flow.solver import FillingSolver

__all__ = [
    "MODEL_LIMITS",
    "FillingProblem",
    "FillingSolver",
    "FillingState",
    "ReferenceFillingSolver",
]
