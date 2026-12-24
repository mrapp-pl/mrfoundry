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
   voxel volume over the area of the surface mesh, with a warning when the voxel volume
   deviates from the volume enclosed by the surface mesh by more than
   :data:`~mrfoundry.analysis.modulus.MODULUS_VOLUME_DEVIATION_RTOL` (8 %);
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
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

import numpy as np
from numpy.typing import NDArray

from mrfoundry.analysis.distance_analysis import (
    ANALYSIS_NAME,
    ANALYSIS_VERSION,
    STAGE_DISTANCE_FIELD,
    STAGE_GRID_GENERATION,
    DistanceAnalysis,
    analyze_distance_field,
)
from mrfoundry.analysis.edt_field import DistanceField
from mrfoundry.analysis.modulus import (
    MODULUS_METHOD,
    MODULUS_METHOD_VERSION,
    RegionModulus,
    casting_modulus,
)
from mrfoundry.core.validity import RuleWarning
from mrfoundry.geometry.model_readers import ReaderRegistry
from mrfoundry.geometry.surface_mesh import ImportWarning, SurfaceMesh
from mrfoundry.mesh import GeneratedVoxelGrid, VoxelGrid, generate_voxel_grid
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
    "ANALYSIS_STEP_NAME",
    "DISTANCE_FIELD_ARRAYS",
    "STAGE_DISTANCE_FIELD",
    "STAGE_GRID_GENERATION",
    "STAGE_MODEL_IMPORT",
    "STAGE_MODULUS",
    "STAGE_RESULTS_FILE",
    "AnalysisTooLargeToStoreError",
    "CastingModelAnalysis",
    "DistanceAnalysisRun",
    "StageReporter",
    "analyze_casting_model",
    "format_megabytes",
    "load_distance_field",
    "modulus_record",
    "read_distance_field",
    "run_distance_analysis",
]

ANALYSIS_STEP_NAME = "analysis"
"""Name of the provenance step recorded by :func:`run_distance_analysis`."""

STAGE_MODEL_IMPORT = "model_import"
"""Timing key of the import of the stored casting model."""

STAGE_MODULUS = "modulus"
"""Timing key of the solidification modulus of the whole casting."""

STAGE_RESULTS_FILE = "results_file"
"""Timing key of writing the results file (the stage also saves the project)."""

StageReporter = Callable[[str], None]
"""Called with a stage key (``STAGE_*``) before the stage starts."""

DISTANCE_FIELD_ARRAYS = ("distance_m", "origin_m", "spacing_m")
"""Arrays stored in a distance-field results file."""

_RESULTS_FILE_STEM = "distance_field"
_FIXED_ZIP_DATE_TIME = (1980, 1, 1, 0, 0, 0)
# Distributions whose versions are recorded in the provenance of an analysis.
_TRACKED_DISTRIBUTIONS = ("mrf-mesh", "mrf-analysis", "edt", "numpy", "scipy")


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
    """

    analysis: DistanceAnalysis
    timings_s: Mapping[str, float]
    warnings: tuple[AnalysisWarning, ...]
    modulus: RegionModulus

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
    parallel: int = 1,
    report_stage: StageReporter | None = None,
) -> CastingModelAnalysis:
    """Generate the voxel grid of a surface mesh and analyze its distance field.

    This is the analysis that :func:`run_distance_analysis` stores in a project; called on
    its own, nothing is stored.

    Args:
        mesh: Watertight surface mesh in meters.
        spacing_m: Voxel edge length, or ``None`` to choose it from the thinnest wall.
        thinnest_wall_m: Known thickness of the thinnest relevant wall, used as given
            instead of the estimate.
        parallel: Number of threads, at least 1. The distance transforms do not use it
            (:data:`~mrfoundry.mesh.resolution.EDT_THREADS`).
        report_stage: Called with :data:`STAGE_GRID_GENERATION`,
            :data:`STAGE_DISTANCE_FIELD` and :data:`STAGE_MODULUS` before each stage.

    Raises:
        ValueError: ``spacing_m`` or ``thinnest_wall_m`` is not positive and finite, or the
            mesh cannot be voxelized (for example, it is open).
    """
    _check_positive("spacing_m", spacing_m)
    _check_positive("thinnest_wall_m", thinnest_wall_m)
    if report_stage is not None:
        report_stage(STAGE_GRID_GENERATION)
    start = time.perf_counter()
    generated = generate_voxel_grid(
        mesh, spacing_m, thinnest_wall_m=thinnest_wall_m, parallel=parallel
    )
    grid_s = time.perf_counter() - start
    if report_stage is not None:
        report_stage(STAGE_DISTANCE_FIELD)
    analysis = analyze_distance_field(generated, grid_generation_s=grid_s, parallel=parallel)
    if report_stage is not None:
        report_stage(STAGE_MODULUS)
    start = time.perf_counter()
    modulus = casting_modulus(
        generated.grid,
        mesh.triangles_m,
        reference_volume_m3=_reference_volume_m3(generated, mesh),
    )
    timings = {**analysis.timings_s, STAGE_MODULUS: time.perf_counter() - start}
    return CastingModelAnalysis(
        analysis=analysis,
        timings_s=timings,
        warnings=tuple(_rule_warning(w) for w in (*analysis.warnings, *modulus.warnings)),
        modulus=modulus,
    )


def _reference_volume_m3(generated: GeneratedVoxelGrid, mesh: SurfaceMesh) -> float | None:
    """The volume enclosed by the surface mesh, as the grid's fill check counts it."""
    if generated.fill_check is not None:
        return generated.fill_check.mesh_volume_m3
    volume = mesh.volume_m3
    return volume if math.isfinite(volume) and volume > 0.0 else None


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
        parallel: Number of threads, at least 1. The distance transforms do not use it
            (:data:`~mrfoundry.mesh.resolution.EDT_THREADS`).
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
            "input_model": reference.path,
            "requested_spacing_m": spacing_m,
            "given_thinnest_wall_m": thinnest_wall_m,
            "store_field": store_field,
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


# Bytes of a member read to find its ``.npy`` header. The writer below emits headers of about
# 128 bytes (numpy pads them to a multiple of 64); 1 KiB leaves ample room for a longer key
# order or a version 2 header.
_NPY_HEADER_MAX_BYTES = 1024
_ZIP_MAGIC = b"PK\x03\x04"


def _recorded_shape(record: AnalysisRecord) -> tuple[int, ...]:
    shape = record.grid.get("shape")
    if isinstance(shape, list) and len(shape) == 3:
        dims = [n for n in shape if isinstance(n, int) and not isinstance(n, bool) and n > 0]
        if len(dims) == 3:
            return tuple(dims)
    raise ValueError("the analysis recorded no valid grid shape")


def _npy_header(head: bytes) -> tuple[tuple[int, ...], np.dtype[Any], int]:
    """Shape, type and length of the ``.npy`` header at the start of ``head``."""
    stream = io.BytesIO(head)
    try:
        version = np.lib.format.read_magic(stream)
        if version == (1, 0):
            shape, fortran_order, dtype = np.lib.format.read_array_header_1_0(stream)
        elif version == (2, 0):
            shape, fortran_order, dtype = np.lib.format.read_array_header_2_0(stream)
        else:
            raise ValueError(f"unsupported .npy version {version}")
    except Exception as exc:
        # numpy evaluates the header as Python source, so a damaged one raises almost anything:
        # TokenError, SyntaxError, IndexError, and MemoryError for deep nesting.
        raise ValueError(f"damaged .npy header: {exc}") from exc
    if fortran_order:
        # Never written. A flipped flag would mix up the axes without any other sign.
        raise ValueError("the .npy header declares column order")
    return shape, dtype, stream.tell()


def _check_members(data: bytes, shape: tuple[int, ...]) -> None:
    """Refuse a ``.npz`` whose :data:`DISTANCE_FIELD_ARRAYS` do not fit the recorded grid.

    ``np.load`` allocates what the ``.npy`` header of a member declares before it reads the
    values, whatever the size of the member. So the header is read first, from the first
    bytes of the member, and must declare the recorded shape and the stored type; the size
    in the zip directory must be that of the header and its values.
    """
    expected: dict[str, tuple[tuple[int, ...], np.dtype[Any]]] = {
        "distance_m.npy": (shape, np.dtype("<f4")),
        "origin_m.npy": ((3,), np.dtype("<f8")),
        "spacing_m.npy": ((3,), np.dtype("<f8")),
    }
    # np.load goes by the first bytes: with others it would not read the members checked here.
    if not data.startswith(_ZIP_MAGIC):
        raise ValueError("not an .npz archive")
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        for info in archive.infolist():
            if info.filename not in expected:
                continue  # another array is never read (docs/mrcast-format.md, section 1.1)
            if info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                raise ValueError(
                    f"member {info.filename} uses the unsupported compression method "
                    f"{info.compress_type}"
                )
            with archive.open(info) as member:
                found_shape, found_dtype, header_bytes = _npy_header(
                    member.read(_NPY_HEADER_MAX_BYTES)
                )
            member_shape, member_dtype = expected[info.filename]
            if found_shape != member_shape or found_dtype != member_dtype:
                raise ValueError(
                    f"member {info.filename} declares shape {found_shape} and type "
                    f"{found_dtype}, expected {member_shape} and {member_dtype}"
                )
            size = header_bytes + math.prod(member_shape) * member_dtype.itemsize
            if info.file_size != size:
                raise ValueError(
                    f"member {info.filename} declares {info.file_size} bytes, expected {size}"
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

    The shape, type and size each member of the ``.npz`` declares are checked against the
    grid shape recorded in ``record`` before an array is allocated, because the project size
    limit counts only the compressed layer.

    Raises:
        ValueError: ``record`` has no results file or no valid grid shape, or the ``.npz`` is
            damaged or its arrays do not fit the recorded grid. The message names the file.
        KeyError: The results file is not in the project.
        MemoryError: The recorded grid does not fit in memory.
    """
    name = record.results_file
    if name is None:
        raise ValueError("this analysis stored no results file")
    data = loaded.files[name]
    try:
        _check_members(data, _recorded_shape(record))
        with np.load(io.BytesIO(data), allow_pickle=False) as npz:
            # By the full member name: a member "distance_m" without the suffix is not checked.
            members = {key: f"{key}.npy" for key in DISTANCE_FIELD_ARRAYS}
            stored = set(npz.zip.namelist())
            return {key: npz[member] for key, member in members.items() if member in stored}
    except MemoryError:
        raise
    except Exception as exc:
        # zipfile, zlib and numpy raise many types for damaged bytes (BadZipFile, zlib.error,
        # EOFError, NotImplementedError, RuntimeError, struct.error); some have no message.
        reason = str(exc) or type(exc).__name__
        raise ValueError(f"results file {name} is damaged or does not match: {reason}") from exc


def _check_against_record(
    name: str,
    record: AnalysisRecord,
    values: NDArray[np.float32],
    origin_m: list[float],
    spacing_m: list[float],
) -> None:
    """Refuse a field that is not the one ``record`` describes.

    The comparisons are exact. The record holds the same float64 numbers as the file (the
    largest distance is a float32 value in both), and JSON round-trips them without loss.
    The origin and the number of voxels inside are compared when the grid record has them;
    every version of ``VoxelGrid.to_provenance`` wrote both.
    """
    if not np.all(np.isfinite(values)) or np.any(values < 0.0):
        raise ValueError(
            f"results file {name} holds distances that are not finite and non-negative"
        )
    if not all(math.isfinite(v) for v in origin_m):
        raise ValueError(f"results file {name} holds an origin that is not finite")
    checks: list[tuple[str, object, object]] = [
        ("spacing in m", spacing_m, list(record.spacing_m)),
        ("largest distance in m", float(values.max()), record.max_distance_m),
    ]
    if "origin_m" in record.grid:
        checks.append(("origin in m", origin_m, record.grid["origin_m"]))
    if "inside_cells" in record.grid:
        inside = int(np.count_nonzero(values))
        checks.append(("number of voxels inside", inside, record.grid["inside_cells"]))
    for what, found, recorded in checks:
        if found != recorded:
            raise ValueError(
                f"results file {name} does not match the analysis: {what} is {found}, "
                f"but the analysis recorded {recorded}"
            )


def load_distance_field(loaded: LoadedProject, record: AnalysisRecord) -> DistanceField:
    """Read the stored distance field of ``record`` for display, without recomputing it.

    The results file holds the distance, the origin and the spacing, not the material mask.
    The mask is rebuilt from the distance: the field is exactly 0 outside the solid and at
    least the smallest voxel edge inside it (see :mod:`mrfoundry.analysis.edt_field`), so
    the voxels with a positive distance are the voxels inside the solid. The distance is
    returned as float64, converted from the stored float32 without loss.

    Raises:
        ValueError: ``record`` has no results file, the ``.npz`` is damaged or its arrays are
            incomplete, or the field does not match the grid shape, spacing, origin, number of
            voxels inside or largest distance recorded in ``record``, or holds a negative or
            non-finite distance. The message names the file.
        KeyError: The results file is not in the project.
    """
    arrays = read_distance_field(loaded, record)
    missing = [name for name in DISTANCE_FIELD_ARRAYS if name not in arrays]
    if missing:
        raise ValueError(f"results file {record.results_file} lacks {', '.join(missing)}")
    stored = np.asarray(arrays["distance_m"])
    origin = np.asarray(arrays["origin_m"], dtype=np.float64)
    spacing = np.asarray(arrays["spacing_m"], dtype=np.float64)
    _check_against_record(
        str(record.results_file), record, stored, origin.tolist(), spacing.tolist()
    )
    # Only now, because the copy needs twice the memory of the stored array.
    values = np.array(stored, dtype=np.float64)
    ox, oy, oz = (float(v) for v in origin)
    sx, sy, sz = (float(v) for v in spacing)
    grid = VoxelGrid(mask=values > 0.0, origin_m=(ox, oy, oz), spacing_m=(sx, sy, sz))
    values.flags.writeable = False
    # The stored type is the precision the values carry (float32 from the transform).
    return DistanceField(grid=grid, values_m=values, computed_dtype=stored.dtype)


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
