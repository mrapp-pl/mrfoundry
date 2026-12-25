"""Saving a run of the solidification workflow to a results file (ADR 0014).

The solver knows only its own warnings. Those of the workflow can say that the whole result is not
reliable, for example that a cut face lies in sand, so :func:`save_solidification_run` puts them
into the same list of the file, where every reader shows them.
"""

from __future__ import annotations

import math
import os
from dataclasses import asdict, replace
from pathlib import PurePosixPath
from typing import Any

from mrfoundry.core.validity import RuleWarning, ValidityRange, WarningCode
from mrfoundry.project import AnalysisWarning
from mrfoundry.solid import DEFAULT_MAX_RESULTS_BYTES, save_solidification_result
from mrfoundry.workflow.distance_analysis import _rule_warning
from mrfoundry.workflow.solidification import SolidificationRun

__all__ = ["save_solidification_run"]


def save_solidification_run(
    run: SolidificationRun,
    path: str | os.PathLike[str],
    *,
    max_uncompressed_bytes: int = DEFAULT_MAX_RESULTS_BYTES,
) -> None:
    """Write ``run`` to a results file (``docs/solidification-results-format.md``).

    :func:`mrfoundry.solid.load_solidification_result` reads it. The ``warnings`` of the loaded
    result are all warnings of the run, in the order of ``run.warnings``, and its
    ``workflow_provenance`` holds the sources of the pouring and mold temperatures, the hashes of
    the model and of the casting surface, the times of the metal bodies (``run.bodies``, under
    ``bodies``), and the estimate without its duration, which is
    measured on the machine: two equal runs give equal files.

    A warning of the import has a code that the file does not know. It is saved with the code
    ``low_confidence`` and its own code in the quantity, such as ``import.not_watertight``. The
    name of the model file is left out of its message, and the file names neither the project nor
    the path of the model.

    The id of a foundry profile can be in the file, in source keys (``profile:<id>@...``) and in
    warnings, and it can name the foundry. It is kept as the link to the source of a value. The
    names of the bodies are in the times of the bodies, and can be in warnings and in the
    provenance of the solver.

    The file is written as :func:`mrfoundry.solid.save_solidification_result` writes it, with the
    same limit and errors.
    """
    result = replace(
        run.result, warnings=_warnings_of(run), workflow_provenance=_workflow_provenance(run)
    )
    save_solidification_result(result, path, max_uncompressed_bytes=max_uncompressed_bytes)


def _warnings_of(run: SolidificationRun) -> tuple[RuleWarning, ...]:
    """The warnings of the run, those of the solver as it gave them.

    The form of a project in ``run.warnings`` has no infinite or NaN values.
    """
    of_solver = {_rule_warning(warning): warning for warning in reversed(run.result.warnings)}
    model = run.provenance["model"]
    file_name = None if model is None else PurePosixPath(model["path"]).name
    return tuple(
        of_solver.get(warning) or _as_rule_warning(warning, file_name) for warning in run.warnings
    )


def _as_rule_warning(warning: AnalysisWarning, file_name: str | None) -> RuleWarning:
    quantity, message = warning.quantity, warning.message
    assert quantity is not None  # every warning of a run names one
    try:
        code = WarningCode(warning.code)
    except ValueError:  # a code of the import
        code = WarningCode.LOW_CONFIDENCE
        quantity = f"{quantity}.{warning.code}"
        if file_name:
            message = message.replace(file_name, "the model file")
    valid_range = None
    if warning.unit is not None:
        valid_range = ValidityRange(
            min=-math.inf if warning.valid_min is None else warning.valid_min,
            max=math.inf if warning.valid_max is None else warning.valid_max,
            unit=warning.unit,
        )
    return RuleWarning(
        code=code,
        message=message,
        quantity=quantity,
        value=warning.value,
        valid_range=valid_range,
    )


def _workflow_provenance(run: SolidificationRun) -> dict[str, Any]:
    """The part of ``run.provenance`` that belongs in the file, without the names of the project
    and the model file."""
    given = run.provenance
    casting = given["inputs"]["bodies"][0]  # the workflow puts the casting first
    return {
        "workflow": given["workflow"],
        "model_sha256": None if given["model"] is None else given["model"]["sha256"],
        "casting_surface_sha256": casting["surface_sha256"],
        "pour_temperature": given["inputs"]["pour_temperature"],
        "mold_temperature": given["inputs"]["mold_temperature"],
        "estimate": {
            name: value for name, value in given["estimate"].items() if name != "duration_s"
        },
        "bodies": [{**asdict(body), "category": body.category.value} for body in run.bodies],
    }
