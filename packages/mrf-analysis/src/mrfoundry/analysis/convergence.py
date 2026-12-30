"""Grid convergence study: the distance-field analysis at spacing h and h/2.

M0 acceptance criterion "convergence test h vs h/2". :func:`convergence_study` generates
two voxel grids of the same surface mesh with ``mrfoundry.mesh`` (requested spacing ``h``
and ``h / 2``, same alignment), runs :func:`~mrfoundry.analysis.distance_analysis.
analyze_distance_field` on both and compares two quantities:

* ``max_distance_m``: the radius of the largest inscribed sphere, searched between the voxel
  centers (:mod:`.inscribed_radius`); where the field is not measured to the surface, the largest
  value at a voxel center;
* ``volume_m3``: the volume of the solid on the grid, summed from the part of every voxel that is
  metal (:mod:`mrfoundry.mesh.volume_attribution`), as the modulus takes it. Where these volume
  fractions cannot be used on one of the two grids, the voxels are counted on both and the study
  warns (:data:`VOLUME_COUNTED_QUANTITY`).

Each quantity is compared with a reference: a value given by the caller (for example the
analytic value of a T0 solid, or the volume of the metal inside the surface mesh) or, without one,
the value on the finer grid. The study reports the relative error at both spacings, the
relative change from ``h`` to ``h / 2`` and, when both errors are nonzero, the observed
order of convergence ``p = ln(e_h / e_h2) / ln(h / h2)`` computed with the spacings the grids
actually have (the bounding-box alignment may reduce the requested spacing per axis, so the
ratio is not exactly 2).

Neither value depends on the grid placement: the radius is that of the largest sphere inside the
surface mesh, within a proven bound, and the volume is that of the metal inside it, up to rounding
(of overlapping bodies, that of their union, partly estimated from sample lines). The references
have to be those of the surface mesh too, which are smaller than those of a round solid (ADR 0015).
Only a counted volume depends on the placement: it is exact where the flat faces lie on voxel
faces, and its error need not decrease with every single placement.

An error counts as zero when it is within the rounding error of the computation. The volume and its
fractions are computed in float64 (:data:`ZERO_ERROR_RTOL`), but a surface within the coordinate
band of a grid plane counts as lying on it, which matters far from the origin
(:func:`_volume_zero_rtol`). The distance field is stored with float32 precision; the bound of its
rounding error is taken from the analysis on each grid
(:meth:`~mrfoundry.analysis.edt_field.DistanceField.rounding_rtol`). An error of the radius within
the tolerance of the search (:attr:`~.inscribed_radius.InscribedRadius.tolerance_m`) is zero as
well, because the search ends there and tells nothing smaller. After a search that ended early it is
not: the study can then report an error, or none that decreased, that is only the bound of the
search. When both grids are exact, the study reports the error as zero at both spacings and as
decreased, with no observed order.

The two grids can get different kinds of distance field: bodies less than one voxel diagonal apart
at h may be further apart than that at h / 2 (:mod:`.edt_field`). Part of the difference
between the grids is then the change of the field, and the study warns
(:data:`DISTANCE_REFERENCE_QUANTITY`).
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

import numpy as np
from numpy.typing import ArrayLike

from mrfoundry.analysis._checks import real_number_as_float, thread_count
from mrfoundry.analysis._provenance import warning_provenance
from mrfoundry.analysis.distance_analysis import DistanceAnalysis, analyze_distance_field
from mrfoundry.core.validity import RuleWarning, WarningCode
from mrfoundry.mesh import DEFAULT_ALIGNMENT, Alignment, generate_voxel_grid
from mrfoundry.mesh.alignment import coordinate_band_voxels
from mrfoundry.mesh.volume_attribution import VolumeAttribution, VolumeMethod, attribute_volume

if TYPE_CHECKING:
    from mrfoundry.geometry.surface_mesh import SurfaceMesh

__all__ = [
    "DISTANCE_REFERENCE_QUANTITY",
    "REFINEMENT_FACTOR",
    "VOLUME_COUNTED_QUANTITY",
    "ZERO_ERROR_RTOL",
    "ConvergenceQuantity",
    "ConvergenceStudy",
    "ReferenceKind",
    "convergence_study",
]

REFINEMENT_FACTOR = 2.0
"""Ratio of the requested coarse and fine spacings (h and h/2)."""

ZERO_ERROR_RTOL = 1e-9
"""Relative errors at or below this are treated as zero for quantities computed in float64
(rounding of exact results, such as the sum of the volume fractions, whose errors on the T0 solids
are below 1e-14). The default of :attr:`ConvergenceQuantity.coarse_zero_rtol` and
:attr:`ConvergenceQuantity.fine_zero_rtol`. It is far below the float32 rounding of the
distance field, which uses the bound of the field instead. A numerical tolerance, not a
physical constant."""

DISTANCE_REFERENCE_QUANTITY = "distance_reference"
"""Quantity name of the warning that the fields at h and h / 2 are not measured to the same thing
(module docstring)."""

_DIFFERENT_REFERENCES = RuleWarning(
    code=WarningCode.LOW_CONFIDENCE,
    quantity=DISTANCE_REFERENCE_QUANTITY,
    message=(
        "the distance fields at h and h/2 are not measured the same way: separate bodies lie "
        "less than one voxel diagonal apart on one of the two grids only, so part of the "
        "difference between the grids comes from that and not from the voxel size; use a voxel "
        "spacing at which neither grid warns that the distances can be too large"
    ),
)

VOLUME_COUNTED_QUANTITY = "convergence_volume_counted"
"""Quantity name of the warning that the volume was counted in whole voxels (module docstring)."""

_COUNTED_VOLUME = RuleWarning(
    code=WarningCode.LOW_CONFIDENCE,
    quantity=VOLUME_COUNTED_QUANTITY,
    message=(
        "the volume at h and h/2 is counted in whole voxels, because the part of every voxel that "
        "is metal is not known on one of the two grids: its error depends on where the faces lie "
        "between the voxels and need not decrease"
    ),
)

ReferenceKind = Literal["given", "finer"]


def _relative(value: float, reference: float) -> float:
    if reference == 0.0:
        return 0.0 if value == 0.0 else math.inf
    return abs(value - reference) / abs(reference)


@dataclass(frozen=True)
class ConvergenceQuantity:
    """One quantity of a convergence study at spacing h and h/2.

    Attributes:
        name: Name of the quantity, e.g. ``"max_distance_m"``.
        unit: SI unit of the values.
        coarse: Value on the grid with spacing h.
        fine: Value on the grid with spacing h/2.
        reference: Reference value: given by the caller, or ``fine``.
        reference_kind: ``"given"`` or ``"finer"``.
        coarse_spacing_m: Largest voxel edge of the coarse grid.
        fine_spacing_m: Largest voxel edge of the fine grid.
        coarse_zero_rtol: Relative errors of the coarse value at or below this count as
            zero: the rounding error of the computation on the coarse grid.
        fine_zero_rtol: The same for the fine value.
    """

    name: str
    unit: str
    coarse: float
    fine: float
    reference: float
    reference_kind: ReferenceKind
    coarse_spacing_m: float
    fine_spacing_m: float
    coarse_zero_rtol: float = ZERO_ERROR_RTOL
    fine_zero_rtol: float = ZERO_ERROR_RTOL

    @property
    def relative_change(self) -> float:
        """``|fine - coarse| / |fine|``: the change from h to h/2."""
        return _relative(self.coarse, self.fine)

    @property
    def coarse_error(self) -> float:
        """Relative error of the coarse value against the reference."""
        return _relative(self.coarse, self.reference)

    @property
    def fine_error(self) -> float | None:
        """Relative error of the fine value, or ``None`` when the fine value is the
        reference."""
        if self.reference_kind == "finer":
            return None
        return _relative(self.fine, self.reference)

    @property
    def coarse_error_is_zero(self) -> bool:
        """Whether the coarse error is within the rounding error of the coarse grid."""
        return self.coarse_error <= self.coarse_zero_rtol

    @property
    def fine_error_is_zero(self) -> bool | None:
        """Whether the fine error is within the rounding error of the fine grid.

        ``None`` when the fine value is the reference.
        """
        fine = self.fine_error
        if fine is None:
            return None
        return fine <= self.fine_zero_rtol

    @property
    def error_decreased(self) -> bool | None:
        """Whether the error at h/2 is smaller than at h, or zero at h/2.

        An error within the rounding error of its grid counts as zero, so a result that is
        exact on both grids counts as decreased. ``None`` when the fine value is the
        reference.
        """
        fine = self.fine_error
        if fine is None:
            return None
        if self.fine_error_is_zero:
            return True
        if self.coarse_error_is_zero:
            return False
        return fine < self.coarse_error

    @property
    def observed_order(self) -> float | None:
        """Observed order of convergence, or ``None`` when it is not defined.

        It is not defined without a given reference, when an error is zero (within the
        rounding error of its grid), or when the two grids have the same spacing.
        """
        fine = self.fine_error
        coarse = self.coarse_error
        if fine is None or self.fine_error_is_zero or self.coarse_error_is_zero:
            return None
        if not math.isfinite(fine) or not math.isfinite(coarse):
            return None
        ratio = self.coarse_spacing_m / self.fine_spacing_m
        if ratio <= 1.0:
            return None
        return math.log(coarse / fine) / math.log(ratio)

    def to_provenance(self) -> dict[str, Any]:
        """JSON-serializable record of the comparison."""
        return {
            "name": self.name,
            "unit": self.unit,
            "coarse": self.coarse,
            "fine": self.fine,
            "reference": self.reference,
            "reference_kind": self.reference_kind,
            "coarse_error": self.coarse_error,
            "fine_error": self.fine_error,
            "coarse_zero_rtol": self.coarse_zero_rtol,
            "fine_zero_rtol": self.fine_zero_rtol,
            "relative_change": self.relative_change,
            "observed_order": self.observed_order,
        }


@dataclass(frozen=True, eq=False)
class ConvergenceStudy:
    """Result of :func:`convergence_study`.

    Attributes:
        requested_spacing_m: The requested coarse spacing h.
        coarse: Analysis on the grid with spacing h.
        fine: Analysis on the grid with spacing h/2.
        max_distance: Comparison of the maximum distances.
        volume: Comparison of the volumes.
        volume_method: Whether they are sums of the volume fractions or voxel counts.
        volume_warnings: Warning that the volumes are voxel counts, unless that was asked for.
    """

    requested_spacing_m: tuple[float, float, float]
    coarse: DistanceAnalysis
    fine: DistanceAnalysis
    max_distance: ConvergenceQuantity
    volume: ConvergenceQuantity
    volume_method: VolumeMethod = VolumeMethod.VOXEL_COUNT
    volume_warnings: tuple[RuleWarning, ...] = ()

    @property
    def quantities(self) -> tuple[ConvergenceQuantity, ...]:
        """All compared quantities."""
        return (self.max_distance, self.volume)

    @property
    def warnings(self) -> tuple[RuleWarning, ...]:
        """Warnings of both analyses, coarse first, and those about the comparison (rule 11)."""
        return self.coarse.warnings + self.fine.warnings + self.comparison_warnings

    @property
    def comparison_warnings(self) -> tuple[RuleWarning, ...]:
        """The warnings about the comparison itself, not about one grid (rule 11)."""
        if self.coarse.field.reference is not self.fine.field.reference:
            return (_DIFFERENT_REFERENCES, *self.volume_warnings)
        return self.volume_warnings

    def to_provenance(self) -> dict[str, Any]:
        """JSON-serializable record of both grids, both analyses and the comparison.

        ``warnings`` holds :attr:`comparison_warnings`; those of a grid are in its analysis.
        """
        return {
            "requested_spacing_m": list(self.requested_spacing_m),
            "refinement_factor": REFINEMENT_FACTOR,
            "coarse": self.coarse.to_provenance(),
            "fine": self.fine.to_provenance(),
            "volume_method": self.volume_method.value,
            "quantities": [q.to_provenance() for q in self.quantities],
            "warnings": [warning_provenance(w) for w in self.comparison_warnings],
        }


def _spacing(spacing_m: ArrayLike) -> tuple[float, float, float]:
    # Each value is checked before it is converted (issue #1662): a float64 array would
    # read True as 1 m, parse "0.01" and raise OverflowError for 10**400.
    items = np.broadcast_to(np.asarray(spacing_m, dtype=object), (3,))
    values = [real_number_as_float(item, "spacing_m") for item in items]
    if not all(math.isfinite(v) and v > 0.0 for v in values):
        raise ValueError(f"spacing_m must be positive and finite, got {spacing_m!r}")
    return values[0], values[1], values[2]


def _reference(value: float | None, name: str) -> float | None:
    """The reference as a ``float`` (``None`` without one); the provenance records it."""
    if value is None:
        return None
    reference = real_number_as_float(value, name)
    if not (math.isfinite(reference) and reference > 0.0):
        raise ValueError(f"{name} must be positive and finite, got {value!r}")
    return reference


def _analyze(
    surface_mesh: SurfaceMesh,
    spacing_m: tuple[float, float, float],
    alignment: Alignment,
    min_voxels_across_wall: float | None,
    parallel: int,
    search_radius: bool,
) -> DistanceAnalysis:
    start = time.perf_counter()
    generated = generate_voxel_grid(surface_mesh, spacing_m, alignment=alignment, parallel=parallel)
    elapsed = time.perf_counter() - start
    return analyze_distance_field(
        generated,
        min_voxels_across_wall=min_voxels_across_wall,
        grid_generation_s=elapsed,
        parallel=parallel,
        search_radius=search_radius,
    )


def _radius_zero_rtol(analysis: DistanceAnalysis) -> float:
    """Relative error of the radius that counts as zero: the float32 rounding of the field, the
    proven bound of the search for the sphere within its tolerance, or the float64 tolerance."""
    radius_m = analysis.max_distance_m
    rounding = max(ZERO_ERROR_RTOL, analysis.field.rounding_rtol(radius_m))
    found = analysis.inscribed
    if found is None or not found.within_tolerance:
        return rounding  # a wide bound must not hide an error, with a warning or without one
    # Relative to the reference, which is not below the radius found.
    return max(rounding, found.tolerance_m / radius_m)


def _volume_zero_rtol(analysis: DistanceAnalysis, surface_mesh: SurfaceMesh) -> float:
    """Relative error of the volume from the fractions that counts as zero.

    A cell that the surface enters by less than the coordinate band ``b`` counts as whole
    (:mod:`mrfoundry.mesh.volume_fractions`). Seen along a grid axis, the metal this adds or leaves
    out is at most ``b`` thick over the area the surface has in that direction. The areas in the
    three directions add up to at most ``sqrt(3)`` times the surface, so the volume changes by at
    most ``sqrt(3) * b * A``. (Own derivation.)
    """
    volume_m3 = abs(surface_mesh.volume_m3)
    if not volume_m3 > 0.0:
        return ZERO_ERROR_RTOL
    grid = analysis.grid
    largest_m = float(np.abs(surface_mesh.vertices_m).max())
    band_m = float((coordinate_band_voxels(largest_m, grid.spacing_m) * grid.spacing_m).max())
    return max(ZERO_ERROR_RTOL, math.sqrt(3.0) * band_m * surface_mesh.area_m2 / volume_m3)


def _uncertain_share(volume: VolumeAttribution) -> float:
    """Estimated error of the volume as a share of it: overlapping bodies are partly sampled."""
    if volume.total_cells <= 0.0:
        return 0.0
    return sum(volume.uncertain_by_label.values()) / volume.total_cells


def convergence_study(
    surface_mesh: SurfaceMesh,
    spacing_m: float | tuple[float, float, float],
    *,
    alignment: Alignment = DEFAULT_ALIGNMENT,
    reference_max_distance_m: float | None = None,
    reference_volume_m3: float | None = None,
    min_voxels_across_wall: float | None = None,
    parallel: int = 1,
    search_radius: bool = True,
    volume_fractions: bool = True,
    check_cancelled: Callable[[], None] | None = None,
) -> ConvergenceStudy:
    """Run the distance-field analysis at spacing h and h/2 and compare the results.

    Args:
        surface_mesh: Watertight surface mesh in meters.
        spacing_m: Coarse voxel spacing h, one value or one per axis. Each value may be
            any real number and is used as the ``float`` it converts to.
        alignment: Grid placement used for both grids.
        reference_max_distance_m: Reference for the maximum distance: the radius of the
            largest sphere inside the surface mesh; ``None`` compares with the finer grid. Any
            real number is used and recorded as the ``float`` it converts to.
        reference_volume_m3: Reference volume: that of the metal inside the surface mesh; ``None``
            compares with the finer grid. Converted as ``reference_max_distance_m``.
        min_voxels_across_wall: Required voxels across the thinnest wall (see
            :func:`~mrfoundry.analysis.distance_analysis.analyze_distance_field`).
        parallel: Number of threads of the exact distance to the surface and, in making the grids,
            of the checks of narrow gaps and the search for thin places, at least 1. The result
            does not depend on it. The distance transform does not use it
            (:data:`~mrfoundry.mesh.resolution.EDT_THREADS`).
        search_radius: ``False`` compares the largest values at a voxel center instead of the
            radii of the largest sphere, which take longer (see
            :func:`~mrfoundry.analysis.distance_analysis.analyze_distance_field`).
        volume_fractions: ``False`` counts the volume in whole voxels, which takes less time.
        check_cancelled: Called before each of the two grids; raises to stop.

    Returns:
        The study with both analyses (their timings include the grid generation).

    Raises:
        ValueError: For an invalid spacing, reference or ``parallel`` (below 1), or for any
            error of the grid generator (open mesh, impossible alignment, too many cells).
        TypeError: If a spacing value or a reference is not a real number (a ``bool`` is
            not one), if ``parallel`` is not an integer, or for an argument
            :func:`~mrfoundry.analysis.distance_analysis.analyze_distance_field` refuses by
            its type.
    """
    coarse_spacing = _spacing(spacing_m)
    fine_spacing = (
        coarse_spacing[0] / REFINEMENT_FACTOR,
        coarse_spacing[1] / REFINEMENT_FACTOR,
        coarse_spacing[2] / REFINEMENT_FACTOR,
    )
    reference_max_distance_m = _reference(reference_max_distance_m, "reference_max_distance_m")
    reference_volume_m3 = _reference(reference_volume_m3, "reference_volume_m3")
    # Checked here as well, so that a bad thread count fails before any grid is generated.
    thread_count(parallel)

    def analyze(spacing: tuple[float, float, float]) -> DistanceAnalysis:
        return _analyze(
            surface_mesh, spacing, alignment, min_voxels_across_wall, parallel, search_radius
        )

    if check_cancelled is not None:
        check_cancelled()
    coarse = analyze(coarse_spacing)
    if check_cancelled is not None:
        check_cancelled()
    fine = analyze(fine_spacing)

    def quantity(
        name: str,
        unit: str,
        c: float,
        f: float,
        ref: float | None,
        zero_rtol: tuple[float, float] = (ZERO_ERROR_RTOL, ZERO_ERROR_RTOL),
    ) -> ConvergenceQuantity:
        return ConvergenceQuantity(
            name=name,
            unit=unit,
            coarse=c,
            fine=f,
            reference=f if ref is None else ref,
            reference_kind="finer" if ref is None else "given",
            coarse_spacing_m=coarse.grid.max_spacing_m,
            fine_spacing_m=fine.grid.max_spacing_m,
            coarse_zero_rtol=zero_rtol[0],
            fine_zero_rtol=zero_rtol[1],
        )

    coarse_m3, fine_m3 = coarse.grid.volume_m3, fine.grid.volume_m3
    volume_zero_rtol = (ZERO_ERROR_RTOL, ZERO_ERROR_RTOL)
    volume_method = VolumeMethod.VOXEL_COUNT
    volume_warnings: tuple[RuleWarning, ...] = ()
    if volume_fractions:
        volumes = [
            attribute_volume(level.grid, level.grid.mask, surface_mesh) for level in (coarse, fine)
        ]
        if all(volume.fallback is None for volume in volumes):
            coarse_m3, fine_m3 = (volume.attributed_volume_m3 for volume in volumes)
            volume_method = VolumeMethod.CUT_CELL_FRACTIONS
            coarse_rtol, fine_rtol = (
                _volume_zero_rtol(level, surface_mesh) + _uncertain_share(volume)
                for level, volume in zip((coarse, fine), volumes, strict=True)
            )
            volume_zero_rtol = (coarse_rtol, fine_rtol)
        else:
            volume_warnings = (_COUNTED_VOLUME,)

    return ConvergenceStudy(
        requested_spacing_m=coarse_spacing,
        coarse=coarse,
        fine=fine,
        max_distance=quantity(
            "max_distance_m",
            "m",
            coarse.max_distance_m,
            fine.max_distance_m,
            reference_max_distance_m,
            (_radius_zero_rtol(coarse), _radius_zero_rtol(fine)),
        ),
        volume=quantity(
            "volume_m3", "m^3", coarse_m3, fine_m3, reference_volume_m3, volume_zero_rtol
        ),
        volume_method=volume_method,
        volume_warnings=volume_warnings,
    )
