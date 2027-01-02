"""Distance-field analysis of the casting model stored in a ``.mrcast`` project.

:func:`run_distance_analysis` is the one workflow entry point used by the ``mrf analyze``
command and by the desktop app when a project is open. It chains the layers:

1. the casting model stored in the project is imported again through the unified import
   path (:func:`~mrfoundry.workflow.import_casting_model_from_project`, ADR 0008);
2. :func:`analyze_casting_model` analyzes the surface mesh: ``mrfoundry.mesh`` generates
   the voxel grid (ADR 0007), with automatic spacing unless ``spacing_m`` is given, and
   decides the thinnest wall: ``thinnest_wall_m`` as given, or the estimate on the
   generated grid with its stated uncertainty (refined until it settles, with a warning
   when it does not; not determined when the grid does not resolve the whole solid);
3. ``mrfoundry.analysis`` computes the distance field and carries the thinnest wall and the
   resolution check (warnings, rule 11);
4. ``mrfoundry.analysis.modulus`` computes the solidification modulus ``M = V/A`` of the
   whole casting as one region (ADR 0005, option 1; feeding zones come with M1): the
   voxel volume (from the exact volume fractions of the voxels, or for some models the
   voxel count, :mod:`mrfoundry.mesh.volume_attribution`) over the area of the surface mesh,
   with a warning when the voxel volume deviates from the volume enclosed by the surface mesh
   by more than :data:`~mrfoundry.analysis.modulus.MODULUS_VOLUME_DEVIATION_RTOL` (8 %).
   Where bodies overlap, both volumes count the overlap once
   (:func:`~mrfoundry.analysis.modulus.region_reference_volume_m3`); a mesh that gives no such
   volume, for example because its triangles are not consistently oriented, gets a warning
   that the check was not possible;
5. optionally the distance field is written as a compressed ``.npz`` file under
   ``results/``;
6. an :class:`~mrfoundry.project.AnalysisRecord` with the full provenance (the modulus in
   its ``modulus`` entry, a :class:`~mrfoundry.project.ModulusRecord`) is appended to
   the project, a provenance step is recorded, and the project is saved in place. All three
   are added to the project as read again right before saving, so what another program
   stored in the file during the calculation is kept.

:func:`analyze_casting_model` on its own is the same analysis without a project: the
desktop app calls it for a model opened without a project, and nothing is stored. Both
functions report their stages to an optional ``report_stage`` callable (the ``STAGE_*``
keys), so a caller can show progress. :func:`load_distance_field` reads a stored distance
field back for display, without recomputing it.

Everything is stored in SI units. The results file is a standard NumPy ``.npz`` archive
with the arrays ``distance_m`` (float32, the precision of the distance field), ``origin_m``
and ``spacing_m``, and ``distance_reference``, the name of what the distance is measured to
(:class:`~mrfoundry.analysis.edt_field.DistanceReference`); its entries carry a fixed
timestamp, so the same input gives the same bytes.
"""

from __future__ import annotations

import contextlib
import io
import math
import os
import time
import zipfile
from collections.abc import Callable, Collection, Iterator, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final, Literal

import numpy as np
from numpy.typing import NDArray

from mrfoundry.analysis.closed_gaps import closed_gap_warning
from mrfoundry.analysis.distance_analysis import (
    ANALYSIS_NAME,
    ANALYSIS_VERSION,
    STAGE_DISTANCE_FIELD,
    STAGE_GRID_GENERATION,
    STAGE_INSCRIBED_RADIUS,
    DistanceAnalysis,
    analyze_distance_field,
)
from mrfoundry.analysis.edt_field import DistanceField, DistanceReference
from mrfoundry.analysis.hot_spots import (
    HOT_SPOT_UNRESOLVED_PROMINENCE_QUANTITY,
    find_hot_spots,
)
from mrfoundry.analysis.modulus import (
    MODULUS_METHOD,
    MODULUS_METHOD_VERSION,
    RegionModulus,
    VolumeAttribution,
    attribute_volume,
    casting_modulus,
    reference_volume_warning,
    region_reference_volume_m3,
    union_reference_volume_m3,
)
from mrfoundry.core.validity import RuleWarning, WarningCode
from mrfoundry.geometry.mirrored_model import ModelSide, mirrored_model
from mrfoundry.geometry.model_readers import ReaderRegistry
from mrfoundry.geometry.separate_bodies import separate_bodies
from mrfoundry.geometry.surface_mesh import ImportWarning, SurfaceMesh
from mrfoundry.mesh import GeneratedVoxelGrid, VoxelGrid, generate_voxel_grid
from mrfoundry.mesh.generate import finer_spacing_possible
from mrfoundry.mesh.shell_gaps import closed_gap_area_m2
from mrfoundry.project import (
    AnalysisInputRef,
    AnalysisRecord,
    AnalysisWarning,
    ArchiveTooLargeError,
    LoadedProject,
    ModulusRecord,
    Project,
    ProjectFileError,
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
    "ANALYSIS_GRID_CELLS",
    "ANALYSIS_STEP_NAME",
    "DISTANCE_FIELD_ARRAYS",
    "DISTANCE_REFERENCE_ARRAY",
    "FINER_GRID_MEMORY_QUANTITY",
    "MIN_REFINEMENT",
    "REFINED_GRID_CELLS",
    "STAGE_DISTANCE_FIELD",
    "STAGE_FINER_GRID",
    "STAGE_GRID_GENERATION",
    "STAGE_HOT_SPOT_CHECK",
    "STAGE_MODEL_IMPORT",
    "STAGE_MODULUS",
    "STAGE_RESULTS_FILE",
    "AnalysisTooLargeToStoreError",
    "CastingModelAnalysis",
    "DistanceAnalysisRun",
    "FirstGrid",
    "StageReporter",
    "analyze_casting_model",
    "format_megabytes",
    "load_distance_field",
    "modulus_record",
    "read_distance_field",
    "run_distance_analysis",
]

ANALYSIS_GRID_CELLS: Final = 1_000_000
"""Cells that the automatic grid of the analysis uses even where the thinnest wall needs fewer.

A software parameter, not a physical constant, like :data:`REFINED_GRID_CELLS`: both are a
compromise between hot spots found and run time. In 480 runs of 80 invented castings the two grids
together miss hot spots in 16, all with a prominence of at most 0.6 mm, and 10 of these have no
warning; a first grid of 2 or 4 million cells changes that little
(``docs/measurements/data/thinnest-wall-2026-12-29``).

It counts the cells around the casting. A solidification run has a budget of its own, which is
smaller and holds the mold too, because its cost grows much faster with the cells: it does not use
this number.
"""

REFINED_GRID_CELLS: Final = 50_000_000
"""Cells of the second automatic grid, which is made only where the first one leaves hot spots open.

The first grid leaves them open when the hot spot search warns about maxima below the prominence
threshold (:data:`~mrfoundry.analysis.hot_spots.HOT_SPOT_UNRESOLVED_PROMINENCE_QUANTITY`). There is
one refinement: when the second grid has the warning too, it stays.
"""

MIN_REFINEMENT: Final = 2
"""How many times the cells of the first grid the second one must be allowed to have.

With fewer, the voxel edge would shrink by less than a fifth, for the full time of a second pass.
"""

FINER_GRID_MEMORY_QUANTITY: Final = "finer_grid_memory"
"""Quantity of the warning that the memory did not suffice for the second grid. Its value is the
number of cells of the grid that was kept."""

ANALYSIS_STEP_NAME = "analysis"
"""Name of the provenance step recorded by :func:`run_distance_analysis`."""

STAGE_MODEL_IMPORT = "model_import"
"""Timing key of the import of the stored casting model."""

STAGE_MODULUS = "modulus"
"""Timing key of the solidification modulus of the whole casting."""

STAGE_FINER_GRID = "finer_grid"
"""Stage key of the second, finer grid (:data:`REFINED_GRID_CELLS`), reported in place of
:data:`STAGE_GRID_GENERATION`. Its time is part of the timings of the grid generation."""

STAGE_HOT_SPOT_CHECK = "hot_spot_check"
"""Timing key of the search for maxima that the first automatic grid leaves open."""

STAGE_RESULTS_FILE = "results_file"
"""Timing key of writing the results file (the stage also saves the project)."""

StageReporter = Callable[[str], None]
"""Called with a stage key (``STAGE_*``) before the stage starts."""

DISTANCE_FIELD_ARRAYS = ("distance_m", "origin_m", "spacing_m")
"""Arrays every distance-field results file holds."""

DISTANCE_REFERENCE_ARRAY = "distance_reference"
"""Array of a results file with one string, the
:class:`~mrfoundry.analysis.edt_field.DistanceReference` of the field. Files of analyses up to
version 4 do not have it."""

_RESULTS_FILE_STEM = "distance_field"
_FIXED_ZIP_DATE_TIME = (1980, 1, 1, 0, 0, 0)
# Distributions whose versions are recorded in the provenance of an analysis.
_TRACKED_DISTRIBUTIONS = ("mrf-mesh", "mrf-analysis", "mrf-native", "edt", "numpy", "scipy")

_VOXEL_CENTER_VERSIONS = frozenset({"1", "2", "3", "4"})
"""Versions of the analysis (``ANALYSIS_VERSION``) whose field always holds the distance to the
nearest outside voxel center; later ones store what it is measured to."""


@dataclass(frozen=True)
class FirstGrid:
    """The first automatic grid, where a second, finer one took its place.

    Attributes:
        spacing_m: Voxel edge lengths of the first grid.
        cell_count: Its number of cells.
        open_zones: Number of its hot spots whose zones hold maxima that it leaves open.
    """

    spacing_m: tuple[float, float, float]
    cell_count: int
    open_zones: int

    def to_provenance(self) -> dict[str, Any]:
        """JSON-serializable record of the first grid and of why it was refined."""
        return {
            "spacing_m": list(self.spacing_m),
            "cell_count": self.cell_count,
            "open_zones": self.open_zones,
            "refined_because_of": HOT_SPOT_UNRESOLVED_PROMINENCE_QUANTITY,
        }


@dataclass(frozen=True, eq=False)
class CastingModelAnalysis:
    """A distance-field analysis of a casting model's surface mesh, not stored anywhere.

    Attributes:
        analysis: The analysis result, including the distance field in memory.
        timings_s: Wall-clock time of each stage in seconds (grid generation, distance
            field and modulus), keyed by stage name.
        warnings: Warnings of the grid generation, of the analysis and of the modulus, in
            the form a project stores them (rule 11).
        modulus: The solidification modulus of the whole casting (ADR 0005, option 1).
        first_grid: The first automatic grid, when a finer one was made for the hot spots;
            ``None`` when the analysis has only one grid.
    """

    analysis: DistanceAnalysis
    timings_s: Mapping[str, float]
    warnings: tuple[AnalysisWarning, ...]
    modulus: RegionModulus
    first_grid: FirstGrid | None = None

    @property
    def surface_mesh(self) -> SurfaceMesh:
        """The mesh that was analyzed, which the distance field holds: the one given, or the whole
        model when it was mirrored at a plane of symmetry."""
        mesh = self.analysis.field.surface_mesh
        if mesh is None:
            raise ValueError("the surface mesh was removed from the distance field")
        return mesh

    @property
    def modulus_record(self) -> ModulusRecord:
        """The modulus in the form a project stores it."""
        return modulus_record(self.modulus)

    @property
    def total_time_s(self) -> float:
        """Sum of all recorded stage times."""
        return math.fsum(self.timings_s.values())


def analyze_casting_model(
    mesh: SurfaceMesh,
    spacing_m: float | None = None,
    *,
    thinnest_wall_m: float | None = None,
    cut_sides: Collection[ModelSide] = (),
    parallel: int = 1,
    report_stage: StageReporter | None = None,
) -> CastingModelAnalysis:
    """Generate the voxel grid of a surface mesh and analyze its distance field.

    This is the analysis that :func:`run_distance_analysis` stores in a project; called on
    its own, nothing is stored.

    Without ``spacing_m`` there can be two grids. The first has up to :data:`ANALYSIS_GRID_CELLS`
    cells, or more where the thinnest wall needs them. When the hot spot search warns that it leaves
    maxima open, the analysis is made on a second grid of up to :data:`REFINED_GRID_CELLS` cells,
    and :attr:`CastingModelAnalysis.first_grid` says so. There is no second grid when the first one
    has more than half as many cells already (:data:`MIN_REFINEMENT`). If Python runs out of memory
    in the second pass, the result is that of the first grid, with a warning
    (:data:`FINER_GRID_MEMORY_QUANTITY`).

    Args:
        mesh: Watertight surface mesh in meters.
        spacing_m: Voxel edge length, or ``None`` to choose it from the thinnest wall.
        thinnest_wall_m: Known thickness of the thinnest relevant wall, used as given
            instead of the estimate.
        cut_sides: The sides of the bounding box where the model is cut at a plane of symmetry.
            The model is mirrored there (:func:`~mrfoundry.geometry.mirrored_model.
            mirrored_model`), and every result is that of the whole casting. ``thinnest_wall_m``
            is that of the whole casting too. The mirrored mesh is
            :attr:`CastingModelAnalysis.surface_mesh`: give it to every later step.
            :func:`~mrfoundry.workflow.hot_spots.analyze_hot_spots` refuses the cut mesh, but the
            convergence check, the mass and the gating would take it and give the values of
            the part. A whole model with a flat face on that side is doubled without a warning.
        parallel: Number of threads of the exact distance to the surface and, in making the grid,
            of the checks of narrow gaps and the search for thin places, at least 1. The distance
            transforms do not use it (:data:`~mrfoundry.mesh.resolution.EDT_THREADS`).
        report_stage: Called with :data:`STAGE_GRID_GENERATION`,
            :data:`STAGE_DISTANCE_FIELD` and :data:`STAGE_MODULUS` before each stage; before a
            second grid with :data:`STAGE_FINER_GRID`, and then :data:`STAGE_DISTANCE_FIELD` again.

    Raises:
        ValueError: ``spacing_m`` or ``thinnest_wall_m`` is not positive and finite, or the
            mesh cannot be voxelized (for example, it is open). Also if the model cannot be
            mirrored at ``cut_sides``, for example because it has no flat face there.
    """
    _check_positive("spacing_m", spacing_m)
    _check_positive("thinnest_wall_m", thinnest_wall_m)
    mesh = mirrored_model(mesh, cut_sides)

    timings: dict[str, float] = {}

    @contextlib.contextmanager
    def timed(stage: str) -> Iterator[None]:
        # Also the time of a second pass that is dropped is part of the total.
        start = time.perf_counter()
        try:
            yield
        finally:
            timings[stage] = timings.get(stage, 0.0) + time.perf_counter() - start

    def report(stage: str) -> None:
        if report_stage is not None:
            report_stage(stage)

    def on_grid(stage: str, cells: int) -> DistanceAnalysis:
        report(stage)
        start = time.perf_counter()
        with timed(STAGE_GRID_GENERATION):
            generated = generate_voxel_grid(
                mesh,
                spacing_m,
                thinnest_wall_m=thinnest_wall_m,
                parallel=parallel,
                refine_to_cells=cells,
            )
        grid_s = time.perf_counter() - start
        report(STAGE_DISTANCE_FIELD)
        with timed(STAGE_DISTANCE_FIELD):
            found = analyze_distance_field(generated, grid_generation_s=grid_s, parallel=parallel)
        # A stage of its own, as in the analysis itself.
        if (search_s := found.timings_s.get(STAGE_INSCRIBED_RADIUS)) is not None:
            timings[STAGE_DISTANCE_FIELD] -= search_s
            timings[STAGE_INSCRIBED_RADIUS] = timings.get(STAGE_INSCRIBED_RADIUS, 0.0) + search_s
        return found

    def modulus_of(analysis: DistanceAnalysis) -> RegionModulus:
        report(STAGE_MODULUS)
        with timed(STAGE_MODULUS):
            return _casting_modulus(analysis, mesh, parallel=parallel)

    analysis = on_grid(STAGE_GRID_GENERATION, ANALYSIS_GRID_CELLS)
    modulus: RegionModulus | None = None
    first_grid: FirstGrid | None = None
    warnings: list[RuleWarning] = []
    if spacing_m is None and analysis.grid.cell_count * MIN_REFINEMENT <= REFINED_GRID_CELLS:
        # Too little memory anywhere in here: the first result stays, with a warning.
        finer: DistanceAnalysis | None = None
        try:
            with timed(STAGE_HOT_SPOT_CHECK):
                open_zones = _zones_with_open_maxima(analysis.field)
            if open_zones:
                finer = on_grid(STAGE_FINER_GRID, REFINED_GRID_CELLS)
                if finer.grid.max_spacing_m < analysis.grid.max_spacing_m:
                    modulus = modulus_of(finer)
                    first = analysis.grid
                    first_grid = FirstGrid(first.spacing_m, first.cell_count, open_zones)
                    analysis = finer
        except MemoryError:
            finer = None  # free its field: the modulus of the first grid comes next
            warnings.append(_no_memory_for_finer_grid(analysis.grid.cell_count))
    if modulus is None:
        modulus = modulus_of(analysis)
    return CastingModelAnalysis(
        analysis=analysis,
        timings_s=timings,
        warnings=tuple(
            _rule_warning(w) for w in (*analysis.warnings, *warnings, *modulus.warnings)
        ),
        modulus=modulus,
        first_grid=first_grid,
    )


def _casting_modulus(
    analysis: DistanceAnalysis, mesh: SurfaceMesh, *, parallel: int
) -> RegionModulus:
    """The modulus of the whole casting, with the warnings about its volume and closed gaps."""
    generated = analysis.generated
    assert generated is not None  # analyze_distance_field carries the generated grid
    volumes = attribute_volume(generated.grid, generated.grid.mask, mesh)
    reference_volume_m3, reference_warnings = _reference_volume(generated, mesh, volumes)
    modulus = casting_modulus(
        generated.grid,
        mesh,
        reference_volume_m3=reference_volume_m3,
        volumes=volumes,
        finer_possible=finer_spacing_possible(generated.warnings),
    )
    more_warnings = list(reference_warnings)
    # The field is measured to voxel centers only where parts of one body, which touch or overlap,
    # face each other across less than a voxel diagonal. Without that none of them has a gap
    # narrower than a voxel. Bodies that touch nowhere have the warning of the grid about them.
    if analysis.field.reference is DistanceReference.OUTSIDE_VOXEL_CENTER:
        gap_area_m2 = closed_gap_area_m2(
            generated.grid, mesh, body_of_face=separate_bodies(mesh), threads=parallel
        )
        gap_warning = closed_gap_warning(modulus, gap_area_m2)
        if gap_warning is not None:
            more_warnings.append(gap_warning)
    if more_warnings:
        modulus = replace(modulus, warnings=(*modulus.warnings, *more_warnings))
    return modulus


def _no_memory_for_finer_grid(cell_count: int) -> RuleWarning:
    """The warning that the first grid was kept because the memory did not suffice."""
    return RuleWarning(
        code=WarningCode.LOW_CONFIDENCE,
        quantity=FINER_GRID_MEMORY_QUANTITY,
        value=float(cell_count),
        message=(
            "there was not enough memory for the finer grid that unclear hot spots may need, so "
            "the hot spots of this analysis can be incomplete; close other programs and run the "
            "analysis again"
        ),
    )


def _zones_with_open_maxima(field: DistanceField) -> int:
    """How many hot spots have the warning about maxima that the grid leaves open."""
    if not field.grid.mask.any():
        return 0
    return sum(
        warning.quantity == HOT_SPOT_UNRESOLVED_PROMINENCE_QUANTITY
        for warning in find_hot_spots(field).warnings
    )


def _reference_volume(
    generated: GeneratedVoxelGrid, mesh: SurfaceMesh, volumes: VolumeAttribution
) -> tuple[float | None, tuple[RuleWarning, ...]]:
    """The reference volume of the modulus check, or ``None`` with the warning that the mesh
    gives none. For a voxel count, the stacked voxel volume is the one of the grid's fill
    check."""
    # Triangles that are not consistently oriented enclose no known volume, and the fill cannot
    # tell an overlap of theirs (parity rule).
    if not mesh.to_trimesh().is_winding_consistent:
        return None, (unknown_volume_warning("the modulus"),)
    fill = generated.fill_check
    if fill is None:
        volume = mesh.volume_m3
        return (volume if math.isfinite(volume) and volume > 0.0 else None), ()
    # Triangles collapsed to an edge can pass the test above.
    if fill.mesh_volume_m3 is None:
        return None, (unknown_volume_warning("the modulus"),)
    reference_m3 = region_reference_volume_m3(fill.mesh_volume_m3, volumes)
    if reference_m3 is not None and reference_m3 > 0.0:
        return reference_m3, ()
    return union_reference_volume(
        fill.mesh_volume_m3, fill.voxel_volume_m3, generated.grid, subject="the modulus"
    )


def unknown_volume_warning(subject: str) -> RuleWarning:
    """The warning that ``subject`` has no reference volume, as the triangles of the surface are
    not consistently oriented."""
    return reference_volume_warning(
        subject=subject,
        reason=(
            "the triangles of the surface mesh are not consistently oriented and enclose no "
            "known volume"
        ),
    )


def union_reference_volume(
    enclosed_volume_m3: float, stacked_volume_m3: float, grid: VoxelGrid, *, subject: str
) -> tuple[float | None, tuple[RuleWarning, ...]]:
    """:func:`~mrfoundry.analysis.modulus.union_reference_volume_m3`, or ``None`` with a
    warning about ``subject`` where the result is not a positive volume."""
    volume = union_reference_volume_m3(enclosed_volume_m3, stacked_volume_m3, grid)
    if volume > 0.0:
        return volume, ()
    return None, (
        reference_volume_warning(
            subject=subject,
            reason=(
                "the bodies of the model overlap, and the voxel grid counts more overlap than "
                "the bodies have volume"
            ),
            value_m3=volume,
        ),
    )


def modulus_record(modulus: RegionModulus) -> ModulusRecord:
    """The modulus of the whole casting in the form a project stores it."""
    return ModulusRecord(
        method=MODULUS_METHOD,
        version=MODULUS_METHOD_VERSION,
        region="whole_casting",
        modulus_m=modulus.modulus_m,
        volume_m3=modulus.volume_m3,
        cooling_area_m2=modulus.cooling_area_m2,
        contact_area_m2=modulus.contact_area_m2,
        unattributed_area_m2=modulus.unattributed_area_m2,
        reference_volume_m3=modulus.reference_volume_m3,
    )


BYTES_PER_MEGABYTE = 1_000_000
"""Size unit of the messages about the project size limit (decimal, 10^6 bytes)."""


def format_megabytes(*sizes_bytes: int) -> tuple[str, ...]:
    """Format sizes in MB (10^6 bytes) without an exponent, with a dot as decimal point.

    One decimal place, or more when the sizes would otherwise read the same (a size just
    over a limit), so that "over the limit" never shows two equal numbers.
    """
    for places in range(1, 7):
        texts = tuple(f"{size / BYTES_PER_MEGABYTE:.{places}f}" for size in sizes_bytes)
        if len(set(texts)) == len(set(sizes_bytes)):
            return texts
    return texts


class AnalysisTooLargeToStoreError(ProjectFileError):
    """The analysis finished, but storing it would push the project over the size limit.

    The project file is unchanged and the result is lost. The limit is not changed by this
    error (it is ``DEFAULT_MAX_UNCOMPRESSED_BYTES`` of ``mrfoundry.project``).

    Attributes:
        size_bytes: The uncompressed project content that would have been written.
        limit_bytes: The limit it exceeds.
    """

    def __init__(self, size_bytes: int, limit_bytes: int) -> None:
        size_text, limit_text = format_megabytes(size_bytes, limit_bytes)
        super().__init__(
            "the analysis finished, but its result is too large to store in the project file: "
            f"the project content would be {size_text} MB, over the limit of {limit_text} MB "
            "(the project file is unchanged); use a coarser voxel spacing (--spacing-mm), "
            "or --no-field to store no distance field"
        )
        self.size_bytes = size_bytes
        self.limit_bytes = limit_bytes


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
    report_stage: StageReporter | None = None,
) -> DistanceAnalysisRun:
    """Analyze the casting model of a project and store the provenance in the project.

    The project is read again right before saving, and only the new analysis, its results file
    and its provenance step are added to that copy. What another program stored during the
    calculation (an analysis, the mold setup, the alloy) is kept. There is no file lock: a
    change written between that second read and the end of the save is still lost.

    Args:
        project: The ``.mrcast`` file; it is updated in place.
        spacing_m: Voxel edge length, or ``None`` to choose it from the thinnest wall.
        store_field: Write the distance field to ``results/`` and reference it.
        registry: Readers for the stored model, as for
            :func:`~mrfoundry.workflow.import_casting_model`.
        thinnest_wall_m: Known thickness of the thinnest relevant wall, used as given
            instead of the estimate (for the spacing, when it is chosen, and for the check).
        now: Time of the analysis; the current UTC time when ``None``. Stored in UTC.
        parallel: Number of threads of the exact distance to the surface and, in making the grid,
            of the checks of narrow gaps and the search for thin places, at least 1. The distance
            transforms do not use it (:data:`~mrfoundry.mesh.resolution.EDT_THREADS`).
        report_stage: Called with a stage key before each stage: :data:`STAGE_MODEL_IMPORT`,
            then those of :func:`analyze_casting_model`, then :data:`STAGE_RESULTS_FILE`
            (writing the results and saving the project).

    Returns:
        The analysis and its stored record.

    Raises:
        ValueError: The project has no casting model, ``spacing_m`` or ``thinnest_wall_m``
            is not positive and finite, or the model cannot be voxelized (for example, it
            is open).
        AnalysisTooLargeToStoreError: The analysis is done but the project with it would
            be over the size limit; the project file is unchanged.
        ProjectMismatchError: The file holds another casting model than at the start; it is
            left as it is and the result is lost.
        FileNotFoundError: The project file does not exist, or no longer exists after the
            calculation (it is not created again and the result is lost).
        mrfoundry.project.ProjectFileError: The project file cannot be read, at the start or
            after the calculation (it is left as it is and the result is lost).
        mrfoundry.geometry.model_readers.ModelImportError: The stored model cannot be read.
    """
    _check_positive("spacing_m", spacing_m)
    _check_positive("thinnest_wall_m", thinnest_wall_m)
    path = Path(project)
    created_at = (now if now is not None else datetime.now(UTC)).astimezone(UTC)
    loaded = load_project(path)
    reference = loaded.project.casting_model
    if reference is None:
        raise ValueError(f"project {loaded.project.name!r} has no casting model to analyze")

    if report_stage is not None:
        report_stage(STAGE_MODEL_IMPORT)
    start = time.perf_counter()
    imported = import_casting_model_from_project(loaded, registry, now=created_at)
    import_s = time.perf_counter() - start

    result = analyze_casting_model(
        imported.mesh,
        spacing_m,
        thinnest_wall_m=thinnest_wall_m,
        parallel=parallel,
        report_stage=report_stage,
    )
    analysis = result.analysis
    generated = analysis.generated
    if generated is None:  # pragma: no cover - analyze_casting_model passes a generated grid
        raise RuntimeError("the analysis carries no generated grid")

    timings = {STAGE_MODEL_IMPORT: import_s, **result.timings_s}
    field_npz: bytes | None = None
    if report_stage is not None:
        report_stage(STAGE_RESULTS_FILE)
    if store_field:
        start = time.perf_counter()
        field_npz = _distance_field_npz(analysis)
        timings[STAGE_RESULTS_FILE] = time.perf_counter() - start

    current = _read_again(path, loaded)
    files = dict(current.files)
    results_file: str | None = None
    if field_npz is not None:
        results_file = next_results_file(files)
        files[results_file] = field_npz
    grid_record = generated.to_provenance()
    if result.first_grid is not None:
        grid_record["first_grid"] = result.first_grid.to_provenance()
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
        grid=grid_record,
        spacing_m=analysis.grid.spacing_m,
        max_distance_m=analysis.max_distance_m,
        sampled_max_distance_m=(
            None if analysis.inscribed is None else analysis.sampled_max_distance_m
        ),
        max_distance_error_m=(
            None if analysis.inscribed is None else analysis.inscribed.max_error_m
        ),
        thinnest_wall_m=analysis.thinnest_wall_m,
        thinnest_wall_source=_wall_source(analysis.thinnest_wall_source),
        thinnest_wall_uncertainty_m=analysis.thinnest_wall_uncertainty_m,
        voxels_across_thinnest_wall=analysis.voxels_across_thinnest_wall,
        min_voxels_across_wall=analysis.min_voxels_across_wall,
        timings_s=timings,
        warnings=[*(_import_warning(w) for w in imported.warnings), *result.warnings],
        results_file=results_file,
        modulus=result.modulus_record,
    )
    modified_at = created_at
    if current.project.modified_at != loaded.project.modified_at:
        # Another program saved after this run started: do not set its time back.
        modified_at = max(current.project.modified_at, created_at)
    updated = current.project.model_copy(
        update={"analyses": [*current.project.analyses, record], "modified_at": modified_at}
    )
    step = ProvenanceStep(
        name=ANALYSIS_STEP_NAME,
        timestamp=created_at,
        parameters={
            "analysis": ANALYSIS_NAME,
            "analysis_version": ANALYSIS_VERSION,
            "modulus_method": MODULUS_METHOD,
            "modulus_method_version": MODULUS_METHOD_VERSION,
            "modulus_volume_method": result.modulus.volume_method.value,
            "modulus_volume_fallback": (
                None
                if result.modulus.volume_fallback is None
                else result.modulus.volume_fallback.value
            ),
            "input_model": reference.path,
            "requested_spacing_m": spacing_m,
            "given_thinnest_wall_m": thinnest_wall_m,
            "store_field": store_field,
            "distance_reference": analysis.field.reference.value,
        },
        outputs=[results_file] if results_file is not None else [],
    )
    provenance = _with_step(current.provenance, step)
    try:
        save_project(updated, path, files, provenance=provenance)
    except ArchiveTooLargeError as exc:
        if exc.size_bytes is None or exc.limit_bytes is None:
            raise
        raise AnalysisTooLargeToStoreError(exc.size_bytes, exc.limit_bytes) from exc
    return DistanceAnalysisRun(
        project_path=path,
        project=updated,
        record=record,
        analysis=analysis,
        import_result=imported,
    )


def _read_again(path: Path, loaded: LoadedProject) -> LoadedProject:
    """Return the project as it is in the file now, right before the analysis is stored.

    Raises:
        ProjectMismatchError: The file holds another casting model than ``loaded``.
        FileNotFoundError: The file no longer exists.
        mrfoundry.project.ProjectFileError: The file cannot be read.
    """
    # Imported here because ``project_merge`` imports this module.
    from mrfoundry.workflow.project_merge import ProjectMismatchError, check_same_model

    try:
        current = load_project(path)
        check_same_model(current, loaded)
    except FileNotFoundError as exc:
        raise FileNotFoundError(
            "the project file was removed while the analysis ran, "
            f"so the analysis was not stored: {path}"
        ) from exc
    except ProjectMismatchError as exc:
        raise ProjectMismatchError(
            "the project file was replaced by one with another casting model while the "
            f"analysis ran, so the analysis was not stored (the file is unchanged): {path}"
        ) from exc
    return current


def read_distance_field(loaded: LoadedProject, record: AnalysisRecord) -> dict[str, NDArray[Any]]:
    """Read the arrays of the results file of ``record`` (see :data:`DISTANCE_FIELD_ARRAYS`).

    Raises:
        ValueError: ``record`` has no results file.
    """
    if record.results_file is None:
        raise ValueError("this analysis stored no results file")
    with np.load(io.BytesIO(loaded.files[record.results_file]), allow_pickle=False) as data:
        return {name: data[name] for name in data.files}


def load_distance_field(loaded: LoadedProject, record: AnalysisRecord) -> DistanceField:
    """Read the stored distance field of ``record`` for display, without recomputing it.

    The results file holds the distance, the origin and the spacing, not the material mask.
    The mask is rebuilt from the distance: the field is exactly 0 outside the solid and
    positive inside it (see :mod:`mrfoundry.analysis.edt_field`), so the voxels with a
    positive distance are the voxels inside the solid. The distance is returned as float64,
    converted from the stored float32 without loss. The file names what it is measured to
    (:data:`DISTANCE_REFERENCE_ARRAY`); in an analysis up to version 4
    (:data:`_VOXEL_CENTER_VERSIONS`) that is always the nearest outside voxel center. The
    nearest triangles are not stored.

    Raises:
        ValueError: ``record`` has no results file, or the stored arrays are incomplete or
            do not match the grid shape recorded in ``record``, or name an unknown reference.
        KeyError: The results file is not in the project.
    """
    arrays = read_distance_field(loaded, record)
    from_voxel_centers = record.version in _VOXEL_CENTER_VERSIONS
    needed = DISTANCE_FIELD_ARRAYS + (() if from_voxel_centers else (DISTANCE_REFERENCE_ARRAY,))
    missing = [name for name in needed if name not in arrays]
    if missing:
        raise ValueError(f"results file {record.results_file} lacks {', '.join(missing)}")
    stored = np.asarray(arrays["distance_m"])
    values = np.array(stored, dtype=np.float64)
    shape = record.grid.get("shape")
    if values.ndim != 3 or (isinstance(shape, list) and list(values.shape) != shape):
        raise ValueError(
            f"results file {record.results_file} holds a field of shape {values.shape}, "
            f"but the analysis recorded {shape}"
        )
    ox, oy, oz = (float(v) for v in arrays["origin_m"])
    sx, sy, sz = (float(v) for v in arrays["spacing_m"])
    grid = VoxelGrid(mask=values > 0.0, origin_m=(ox, oy, oz), spacing_m=(sx, sy, sz))
    values.flags.writeable = False
    # The stored type is the precision the values carry (float32).
    return DistanceField(
        grid=grid,
        values_m=values,
        computed_dtype=stored.dtype,
        reference=(
            DistanceReference.OUTSIDE_VOXEL_CENTER
            if from_voxel_centers
            else DistanceReference(arrays[DISTANCE_REFERENCE_ARRAY].item())
        ),
        finer_possible=finer_spacing_possible(record.warnings),
    )


def _check_positive(name: str, value: float | None) -> None:
    if value is not None and not (math.isfinite(value) and value > 0.0):
        raise ValueError(f"{name} must be positive and finite, got {value!r}")


def next_results_file(files: Mapping[str, bytes]) -> str:
    """Return the first free archive path ``results/distance_field_NNN.npz`` in ``files``."""
    index = 1
    while (name := f"{RESULTS_DIR}{_RESULTS_FILE_STEM}_{index:03d}.npz") in files:
        index += 1
    return name


def _distance_field_npz(analysis: DistanceAnalysis) -> bytes:
    """A compressed ``.npz`` of the distance field, byte-for-byte reproducible."""
    grid = analysis.grid
    arrays: dict[str, NDArray[Any]] = {
        # The distance field carries float32 precision, so float32 storage is lossless.
        "distance_m": analysis.field.values_m.astype(np.float32),
        "origin_m": np.asarray(grid.origin_m, dtype=np.float64),
        "spacing_m": np.asarray(grid.spacing_m, dtype=np.float64),
        DISTANCE_REFERENCE_ARRAY: np.array([analysis.field.reference.value]),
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
