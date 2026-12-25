"""Whether the length unit of a project's casting model was assumed.

``mrf info``, ``mrf gating`` and the gating page of the app say so with the unit. The module imports
neither Qt nor, at import time, the workflow, so that ``mrf --help`` does not load trimesh or SciPy.
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from mrfoundry.geometry import ImportWarning
    from mrfoundry.project import LoadedProject, ProvenanceStep
    from mrfoundry.workflow import ImportResult

__all__ = ["model_import_warnings", "unit_was_assumed"]


def unit_was_assumed(loaded: LoadedProject, imported: ImportResult) -> bool:
    """Whether neither the model file nor the user gave the model's length unit.

    ``imported`` is the import of the model of ``loaded``. For a format without units, such as STL,
    the stored import step says it; this is ``False`` also for a project saved before the step
    recorded it, because that is not known. A STEP file without a unit was read in millimeters when
    the step has no requested unit.
    """
    step = _import_step(loaded)
    if step is None:
        return False
    if step.parameters.get("unit_assumed") is True:
        return True
    if not _no_unit_requested(step):
        return False
    texts = _no_unit_texts(imported)
    return any(warning.message in texts for warning in imported.warnings)


def model_import_warnings(loaded: LoadedProject, imported: ImportResult) -> list[ImportWarning]:
    """The warnings of ``imported`` for the import step that ``loaded`` has now.

    Only the window needs this. The warnings are right when the model is read, but the window keeps
    them when a save takes over a newer import step of the project file, and that step can differ
    in whether a unit was requested. The warning about a STEP file without a unit then gets the
    text of the newer step. A step that does not record the request changes nothing.
    """
    step = _import_step(loaded)
    if step is None or "requested_unit" not in step.parameters:
        return list(imported.warnings)
    texts = _no_unit_texts(imported)
    assumed, requested = texts
    text = assumed if _no_unit_requested(step) else requested
    return [
        replace(warning, message=text) if warning.message in texts else warning
        for warning in imported.warnings
    ]


def _import_step(loaded: LoadedProject) -> ProvenanceStep | None:
    from mrfoundry.workflow import IMPORT_STEP_NAME

    steps = [step for step in loaded.provenance.steps if step.name == IMPORT_STEP_NAME]
    return steps[-1] if steps else None


def _no_unit_requested(step: ProvenanceStep) -> bool:
    """Whether the step says that no unit was requested; without the key that is not known."""
    return "requested_unit" in step.parameters and step.parameters["requested_unit"] is None


def _no_unit_texts(imported: ImportResult) -> tuple[str, str]:
    """The two warnings of :class:`mrfoundry.cad.StepReader` for a file without a length unit: in
    assumed millimeters, and in a requested unit.

    The code of the warning is not enough: a file with units for some parts only has the same one.
    """
    start = f"{imported.source_path.name} declares no length unit; "
    return (
        f"{start}millimeters were assumed",
        f"{start}the requested unit '{imported.source_unit}' was used",
    )
