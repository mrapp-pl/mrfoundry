"""Distance-field analysis of the casting model stored in a ``.mrcast`` project.

:func:`run_distance_analysis` is the one workflow entry point used by the ``mrf analyze``
command (and meant for the desktop app once it opens projects). It chains the layers:

1. the casting model stored in the project is imported again through the unified import
   path (:func:`~mrfoundry.workflow.import_casting_model_from_project`, ADR 0008);
2. ``mrfoundry.mesh`` generates the voxel grid (ADR 0007), with automatic spacing unless
   ``spacing_m`` is given, and decides the thinnest wall: ``thinnest_wall_m`` as given, or
   the estimate on the generated grid (refined until it settles, with a warning when it
   does not);
3. ``mrfoundry.analysis`` computes the distance field and carries the thinnest wall and the
   resolution check (warnings, rule 11);
4. optionally the distance field is written as a compressed ``.npz`` file under
   ``results/``;
5. an :class:`~mrfoundry.project.AnalysisRecord` with the full provenance is appended to
   the project, a provenance step is recorded, and the project is saved in place.

Everything is stored in SI units. The results file is a standard NumPy ``.npz`` archive
with the arrays ``distance_m`` (float32, the precision the distance transform computes
in), ``origin_m`` and ``spacing_m``; its entries carry a fixed timestamp, so the same
input gives the same bytes.
"""

from __future__ import annotations

import io
import math
import os
import time
import zipfile
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

import numpy as np
from numpy.typing import NDArray

from mrfoundry.analysis.distance_analysis import (
    ANALYSIS_NAME,
    ANALYSIS_VERSION,
    DistanceAnalysis,
    analyze_distance_field,
)
from mrfoundry.core.validity import RuleWarning
from mrfoundry.geometry.model_readers import ReaderRegistry
from mrfoundry.geometry.surface_mesh import ImportWarning
from mrfoundry.mesh import generate_voxel_grid
from mrfoundry.project import (
    AnalysisInputRef,
    AnalysisRecord,
    AnalysisWarning,
    LoadedProject,
    Project,
    Provenance,
    ProvenanceStep,
    load_project,
    save_project,
)
from mrfoundry.project.paths import RESULTS_DIR
from mrfoundry.workflow.model_import import (
    ImportResult,
    import_casting_model_from_project,
    tool_versions,
)

__all__ = [
    "ANALYSIS_STEP_NAME",
    "DISTANCE_FIELD_ARRAYS",
    "STAGE_MODEL_IMPORT",
    "STAGE_RESULTS_FILE",
    "DistanceAnalysisRun",
    "read_distance_field",
    "run_distance_analysis",
]

ANALYSIS_STEP_NAME = "analysis"
"""Name of the provenance step recorded by :func:`run_distance_analysis`."""

STAGE_MODEL_IMPORT = "model_import"
"""Timing key of the import of the stored casting model."""

STAGE_RESULTS_FILE = "results_file"
"""Timing key of writing the results file."""

DISTANCE_FIELD_ARRAYS = ("distance_m", "origin_m", "spacing_m")
"""Arrays stored in a distance-field results file."""

_RESULTS_FILE_STEM = "distance_field"
_FIXED_ZIP_DATE_TIME = (1980, 1, 1, 0, 0, 0)
# Distributions whose versions are recorded in the provenance of an analysis.
_TRACKED_DISTRIBUTIONS = ("mrf-mesh", "mrf-analysis", "edt", "numpy", "scipy")


@dataclass(frozen=True, eq=False)
class DistanceAnalysisRun:
    """A distance-field analysis run on a project and stored in it.

    Attributes:
        project_path: The ``.mrcast`` file that was analyzed and saved.
        project: The saved project, with :attr:`record` as its last analysis.
        record: The stored provenance entry.
        analysis: The analysis result, including the distance field in memory.
        import_result: The import of the stored casting model.
    """

    project_path: Path
    project: Project
    record: AnalysisRecord
    analysis: DistanceAnalysis
    import_result: ImportResult

    @property
    def warnings(self) -> tuple[AnalysisWarning, ...]:
        """Warnings of the import and the analysis, as stored (rule 11)."""
        return tuple(self.record.warnings)


def run_distance_analysis(
    project: str | os.PathLike[str],
    spacing_m: float | None = None,
    store_field: bool = True,
    *,
    registry: ReaderRegistry,
    thinnest_wall_m: float | None = None,
    now: datetime | None = None,
    parallel: int = 1,
) -> DistanceAnalysisRun:
    """Analyze the casting model of a project and store the provenance in the project.

    Args:
        project: The ``.mrcast`` file; it is updated in place.
        spacing_m: Voxel edge length, or ``None`` to choose it from the thinnest wall.
        store_field: Write the distance field to ``results/`` and reference it.
        registry: Readers for the stored model, as for
            :func:`~mrfoundry.workflow.import_casting_model`.
        thinnest_wall_m: Known thickness of the thinnest relevant wall, used as given
            instead of the estimate (for the spacing, when it is chosen, and for the check).
        now: Time of the analysis; the current UTC time when ``None``. Stored in UTC.
        parallel: Number of threads of the distance transforms.

    Returns:
        The analysis and its stored record.

    Raises:
        ValueError: The project has no casting model, ``spacing_m`` or ``thinnest_wall_m``
            is not positive and finite, or the model cannot be voxelized (for example, it
            is open).
        mrfoundry.project.ProjectFileError: The project file cannot be read.
        mrfoundry.geometry.model_readers.ModelImportError: The stored model cannot be read.
    """
    if spacing_m is not None and not (math.isfinite(spacing_m) and spacing_m > 0.0):
        raise ValueError(f"spacing_m must be positive and finite, got {spacing_m!r}")
    if thinnest_wall_m is not None and not (
        math.isfinite(thinnest_wall_m) and thinnest_wall_m > 0.0
    ):
        raise ValueError(f"thinnest_wall_m must be positive and finite, got {thinnest_wall_m!r}")
    path = Path(project)
    created_at = (now if now is not None else datetime.now(UTC)).astimezone(UTC)
    loaded = load_project(path)
    reference = loaded.project.casting_model
    if reference is None:
        raise ValueError(f"project {loaded.project.name!r} has no casting model to analyze")

    start = time.perf_counter()
    imported = import_casting_model_from_project(loaded, registry, now=created_at)
    import_s = time.perf_counter() - start

    start = time.perf_counter()
    generated = generate_voxel_grid(
        imported.mesh, spacing_m, thinnest_wall_m=thinnest_wall_m, parallel=parallel
    )
    grid_s = time.perf_counter() - start
    analysis = analyze_distance_field(generated, grid_generation_s=grid_s, parallel=parallel)

    timings = {STAGE_MODEL_IMPORT: import_s, **analysis.timings_s}
    files = dict(loaded.files)
    results_file: str | None = None
    if store_field:
        start = time.perf_counter()
        results_file = _next_results_file(files)
        files[results_file] = _distance_field_npz(analysis)
        timings[STAGE_RESULTS_FILE] = time.perf_counter() - start

    record = AnalysisRecord(
        name=ANALYSIS_NAME,
        version=ANALYSIS_VERSION,
        created_at=created_at,
        input_model=AnalysisInputRef(
            path=reference.path,
            sha256=imported.sha256,
            source_unit=imported.source_unit,
            scale_to_m=imported.scale_to_m,
        ),
        grid=generated.to_provenance(),
        spacing_m=analysis.grid.spacing_m,
        max_distance_m=analysis.max_distance_m,
        thinnest_wall_m=analysis.thinnest_wall_m,
        thinnest_wall_source=_wall_source(analysis.thinnest_wall_source),
        voxels_across_thinnest_wall=analysis.voxels_across_thinnest_wall,
        min_voxels_across_wall=analysis.min_voxels_across_wall,
        timings_s=timings,
        warnings=[
            *(_import_warning(w) for w in imported.warnings),
            *(_rule_warning(w) for w in analysis.warnings),
        ],
        results_file=results_file,
    )
    updated = loaded.project.model_copy(
        update={"analyses": [*loaded.project.analyses, record], "modified_at": created_at}
    )
    step = ProvenanceStep(
        name=ANALYSIS_STEP_NAME,
        timestamp=created_at,
        parameters={
            "analysis": ANALYSIS_NAME,
            "analysis_version": ANALYSIS_VERSION,
            "input_model": reference.path,
            "requested_spacing_m": spacing_m,
            "given_thinnest_wall_m": thinnest_wall_m,
            "store_field": store_field,
        },
        outputs=[results_file] if results_file is not None else [],
    )
    provenance = _with_step(loaded.provenance, step)
    save_project(updated, path, files, provenance=provenance)
    return DistanceAnalysisRun(
        project_path=path,
        project=updated,
        record=record,
        analysis=analysis,
        import_result=imported,
    )


def read_distance_field(loaded: LoadedProject, record: AnalysisRecord) -> dict[str, NDArray[Any]]:
    """Read the arrays of the results file of ``record`` (see :data:`DISTANCE_FIELD_ARRAYS`).

    Raises:
        ValueError: ``record`` has no results file.
    """
    if record.results_file is None:
        raise ValueError("this analysis stored no results file")
    with np.load(io.BytesIO(loaded.files[record.results_file]), allow_pickle=False) as data:
        return {name: data[name] for name in data.files}


def _next_results_file(files: dict[str, bytes]) -> str:
    index = 1
    while (name := f"{RESULTS_DIR}{_RESULTS_FILE_STEM}_{index:03d}.npz") in files:
        index += 1
    return name


def _distance_field_npz(analysis: DistanceAnalysis) -> bytes:
    """A compressed ``.npz`` of the distance field, byte-for-byte reproducible."""
    grid = analysis.grid
    arrays: dict[str, NDArray[Any]] = {
        # The distance transform computes in float32, so float32 storage is lossless.
        "distance_m": analysis.field.values_m.astype(np.float32),
        "origin_m": np.asarray(grid.origin_m, dtype=np.float64),
        "spacing_m": np.asarray(grid.spacing_m, dtype=np.float64),
    }
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, array in arrays.items():
            info = zipfile.ZipInfo(f"{name}.npy", date_time=_FIXED_ZIP_DATE_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            with archive.open(info, "w", force_zip64=True) as handle:
                np.lib.format.write_array(handle, np.ascontiguousarray(array), allow_pickle=False)
    return buffer.getvalue()


def _wall_source(source: str | None) -> Literal["given", "estimated"] | None:
    if source == "given":
        return "given"
    if source == "estimated":
        return "estimated"
    if source is None:
        return None
    raise ValueError(f"unknown thinnest-wall source {source!r}")


def _finite_or_none(value: float | None) -> float | None:
    return value if value is not None and math.isfinite(value) else None


def _rule_warning(warning: RuleWarning) -> AnalysisWarning:
    valid = warning.valid_range
    return AnalysisWarning(
        code=warning.code.value,
        message=warning.message,
        quantity=warning.quantity,
        value=_finite_or_none(warning.value),
        valid_min=_finite_or_none(valid.min) if valid is not None else None,
        valid_max=_finite_or_none(valid.max) if valid is not None else None,
        unit=valid.unit if valid is not None else None,
    )


def _import_warning(warning: ImportWarning) -> AnalysisWarning:
    return AnalysisWarning(code=warning.code.value, message=warning.message, quantity="import")


def _with_step(provenance: Provenance, step: ProvenanceStep) -> Provenance:
    versions = {**provenance.tool_versions, **tool_versions(_TRACKED_DISTRIBUTIONS)}
    return provenance.model_copy(
        update={"tool_versions": versions, "steps": [*provenance.steps, step]}
    )
