"""Whether the length unit of a project's casting model was assumed.

``mrf info``, ``mrf gating`` and the gating page of the app say so with the unit. The module imports
neither Qt nor, at import time, the workflow, so that ``mrf --help`` does not load trimesh or SciPy.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from mrfoundry.project import LoadedProject

__all__ = ["unit_was_assumed"]


def unit_was_assumed(loaded: LoadedProject) -> bool:
    """Whether the stored import step says that the model's length unit was assumed.

    ``False`` also for a project saved before the step recorded it: that is not known.
    """
    from mrfoundry.workflow import IMPORT_STEP_NAME

    steps = [step for step in loaded.provenance.steps if step.name == IMPORT_STEP_NAME]
    return bool(steps) and steps[-1].parameters.get("unit_assumed") is True
