"""Figures of a generated voxel grid as display texts, without words.

:func:`mesh_figures` turns a :class:`~mrfoundry.mesh.GeneratedVoxelGrid` with its located fill
check into figures that ``mrf mesh`` and a panel can both show. The module has no Qt, no
``tr()`` and no state, and it calculates nothing new: every number is a field of the grid or of
its checks, a sum of the located counts, or the memory bound of
:data:`~mrfoundry.mesh.generate.PEAK_BYTES_PER_CELL`. A figure names its quantity
(:class:`MeshQuantity`) and, where a word belongs to it, its state (:class:`MeshState`); the
labels and the words are written by the caller.

Units (rule 1): the grid is in SI. Lengths are shown in millimeters, volumes in cubic
centimeters, shares and the volume deviation in percent and the memory in megabytes. The
conversions happen only here and in the formatting functions this module calls
(:mod:`mrfoundry.app.wall_text`, :mod:`mrfoundry.app.modulus_text`). The decimal separator is a
parameter (:func:`mrfoundry.app.number_text.localize_number`).
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Any, Final

from mrfoundry.app.modulus_text import deviation_percent
from mrfoundry.app.number_text import C_DECIMAL_POINT, localize_number
from mrfoundry.app.wall_text import (
    format_length_mm,
    format_with_uncertainty_mm,
    voxels_across_significant_text,
    wall_hidden_by_near_bodies,
)
from mrfoundry.core.units import format_significant, m3_to_cm3
from mrfoundry.mesh.fill_check import VOLUME_DEVIATION_RTOL
from mrfoundry.mesh.generate import PEAK_BYTES_PER_CELL
from mrfoundry.project import AnalysisWarning
from mrfoundry.workflow.distance_analysis import BYTES_PER_MEGABYTE

if TYPE_CHECKING:
    from numpy.typing import NDArray

    from mrfoundry.mesh import GeneratedVoxelGrid
    from mrfoundry.mesh.fill_check import FillCheck, LocatedFillCheck

__all__ = ["MeshFigure", "MeshQuantity", "MeshState", "MeshValue", "mesh_figures"]

_SIGNIFICANT_DIGITS: Final = 3
"""Significant digits of a share in percent and of the memory."""


class MeshQuantity(StrEnum):
    """What a figure shows, in display order. The docstrings name the values of the figure."""

    SPACING = "spacing"
    """The voxel edges along x, y and z."""
    REQUESTED_SPACING = "requested_spacing"
    """The spacing before alignment and cell limit, with where it comes from as the state."""
    GRID_SHAPE = "grid_shape"
    """The number of voxels along x, y and z."""
    CELL_COUNT = "cell_count"
    INSIDE_COUNT = "inside_count"
    PEAK_MEMORY = "peak_memory"
    """The upper bound of the working memory of one pass that grows with the grid, then the
    bytes per cell it is made of."""

    THINNEST_WALL = "thinnest_wall"
    """The thickness, then its uncertainty when one is stated. No value when there is none; the
    state then says why."""
    VOXELS_ACROSS_THINNEST_WALL = "voxels_across_thinnest_wall"
    """The voxel count, with the count needed as the limit. No value when not determined."""

    VOXEL_VOLUME = "voxel_volume"
    MODEL_VOLUME = "model_volume"
    VOLUME_DEVIATION = "volume_deviation"
    """Deviation of the voxel volume from the model volume, with its sign."""
    UNRESOLVED_SURFACE = "unresolved_surface"
    """Share of the surface with no inside voxel nearby."""
    UNRESOLVED_GAP = "unresolved_gap"
    """Share of the surface with no outside voxel nearby."""
    THIN_SECTION = "thin_section"
    """Share of the surface on too thin sections, with the thickness below which a section is
    too thin as the limit. Neither exists when it was not measured."""

    LOCATED_UNRESOLVED_SURFACE = "located_unresolved_surface"
    """Surface samples with no inside voxel nearby, samples checked, triangles with a hit."""
    LOCATED_UNRESOLVED_GAP = "located_unresolved_gap"
    """Surface samples with no outside voxel nearby, samples checked, triangles with a hit."""
    LOCATED_THIN_SECTION = "located_thin_section"
    """Surface samples on too thin sections, samples checked, triangles with a hit. No value
    when it was not measured."""

    ESTIMATE_PASSES = "estimate_passes"
    """The number of automatic-spacing passes, with whether the estimate settled as the state.
    No value without a pass; the state then names the input that was given."""
    WARNINGS = "warnings"
    """The number of warnings of the model import and of the grid together."""


class MeshState(StrEnum):
    """What a figure says next to its values, or instead of them."""

    GIVEN = "given"
    """The spacing or the thinnest wall was entered."""
    ESTIMATED = "estimated"
    """The thinnest wall was estimated on the grid."""
    FROM_THINNEST_WALL = "from_thinnest_wall"
    """The spacing was chosen from the thinnest wall."""
    REFINED_TO_CELLS = "refined_to_cells"
    """The spacing is finer than the thinnest wall needs, for the hot spots."""

    NOT_DETERMINED = "not_determined"
    """There is no thinnest wall to count the voxels across."""
    SOLID_NOT_RESOLVED = "solid_not_resolved"
    """The thinnest wall is not determined: the grid does not resolve part of the solid."""
    BODIES_NEARLY_TOUCH = "bodies_nearly_touch"
    """The thinnest wall is not determined: the grid cannot show the gap between two bodies."""
    NOT_FOUND = "not_found"
    """No thinnest wall was found."""
    NOT_MEASURED = "not_measured"

    SETTLED = "settled"
    NOT_SETTLED = "not_settled"
    SPACING_GIVEN = "spacing_given"
    """No automatic-spacing pass, because the spacing was given."""
    THINNEST_WALL_GIVEN = "thinnest_wall_given"
    """No automatic-spacing pass, because the thinnest wall was given."""


@dataclass(frozen=True)
class MeshValue:
    """One number for display.

    Attributes:
        text: The number in ``unit``, without the unit.
        unit: Symbol of the unit of ``text``, in ASCII (``cm3``); ``""`` for a count.
    """

    text: str
    unit: str = ""


@dataclass(frozen=True)
class MeshFigure:
    """One figure of a generated grid.

    Attributes:
        quantity: What the figure is; :class:`MeshQuantity` names the values of each.
        values: The numbers, in the order :class:`MeshQuantity` gives; empty when the figure
            does not exist, and ``state`` then says why.
        state: The word that belongs to the figure; ``None`` when the numbers say everything.
        limit: The number that the figure is held against; ``None`` when it has none.
    """

    quantity: MeshQuantity
    values: tuple[MeshValue, ...]
    state: MeshState | None = None
    limit: MeshValue | None = None


@dataclass(frozen=True)
class _Values:
    """Makes the values with one decimal separator."""

    decimal_point: str

    def number(self, text: str, unit: str = "") -> MeshValue:
        return MeshValue(localize_number(text, self.decimal_point), unit)

    def length(self, length_m: float) -> MeshValue:
        return self.number(format_length_mm(length_m), "mm")

    def volume(self, volume_m3: float) -> MeshValue:
        return self.number(format_significant(m3_to_cm3(volume_m3)), "cm3")

    def share(self, fraction: float) -> MeshValue:
        return self.number(format_significant(100 * fraction, _SIGNIFICANT_DIGITS), "%")


def mesh_figures(
    generated: GeneratedVoxelGrid,
    *,
    import_warnings: int,
    decimal_point: str = C_DECIMAL_POINT,
) -> tuple[MeshFigure, ...]:
    """The figures of a generated grid, one per :class:`MeshQuantity`, in its order.

    ``generated`` must carry the fill check and the located fill check, as
    :func:`~mrfoundry.mesh.generate_voxel_grid` gives them with ``locate_quality=True``.
    ``import_warnings`` is the number of warnings of the model import, counted with those of
    the grid, as ``mrf analyze`` counts both.

    Raises:
        ValueError: ``generated`` has no fill check or no located fill check.
    """
    fill, located = generated.fill_check, generated.located_fill_check
    if fill is None or located is None:
        raise ValueError("the generated grid has no located fill check (use locate_quality=True)")
    values = _Values(decimal_point)
    warnings = import_warnings + len(generated.warnings)
    return (
        *_grid_figures(generated, values),
        _wall_figure(generated, values),
        _voxels_across_figure(generated, values),
        *_fill_figures(fill, values),
        *_located_figures(located),
        _passes_figure(generated),
        MeshFigure(MeshQuantity.WARNINGS, (MeshValue(str(warnings)),)),
    )


def _spacing_given(generated: GeneratedVoxelGrid) -> bool:
    return generated.spacing_mode == "explicit"


def _grid_figures(generated: GeneratedVoxelGrid, values: _Values) -> tuple[MeshFigure, ...]:
    grid = generated.grid
    memory_mb = PEAK_BYTES_PER_CELL * grid.cell_count / BYTES_PER_MEGABYTE
    return (
        MeshFigure(MeshQuantity.SPACING, tuple(values.length(h) for h in grid.spacing_m)),
        MeshFigure(
            MeshQuantity.REQUESTED_SPACING,
            (values.length(generated.requested_spacing_m[0]),),
            _spacing_state(generated),
        ),
        MeshFigure(MeshQuantity.GRID_SHAPE, tuple(MeshValue(str(n)) for n in grid.shape)),
        MeshFigure(MeshQuantity.CELL_COUNT, (MeshValue(str(grid.cell_count)),)),
        MeshFigure(MeshQuantity.INSIDE_COUNT, (MeshValue(str(grid.inside_count)),)),
        MeshFigure(
            MeshQuantity.PEAK_MEMORY,
            (
                values.number(format_significant(memory_mb, _SIGNIFICANT_DIGITS), "MB"),
                MeshValue(str(PEAK_BYTES_PER_CELL), "B"),
            ),
        ),
    )


def _wall_figure(generated: GeneratedVoxelGrid, values: _Values) -> MeshFigure:
    quantity = MeshQuantity.THINNEST_WALL
    thickness, source = generated.thinnest_wall_m, generated.thinnest_wall_source
    if thickness is None:
        if source != "estimated":
            return MeshFigure(quantity, (), MeshState.NOT_FOUND)
        near = wall_hidden_by_near_bodies(generated.warnings)
        return MeshFigure(
            quantity, (), MeshState.BODIES_NEARLY_TOUCH if near else MeshState.SOLID_NOT_RESOLVED
        )
    state = MeshState.ESTIMATED if source == "estimated" else MeshState.GIVEN
    uncertainty = generated.thinnest_wall_uncertainty_m
    if uncertainty is None or not uncertainty > 0:
        return MeshFigure(quantity, (values.length(thickness),), state)
    texts = format_with_uncertainty_mm(thickness, uncertainty)
    return MeshFigure(quantity, tuple(values.number(text, "mm") for text in texts), state)


def _voxels_across_figure(generated: GeneratedVoxelGrid, values: _Values) -> MeshFigure:
    quantity = MeshQuantity.VOXELS_ACROSS_THINNEST_WALL
    minimum = generated.min_voxels_across_wall
    limit = values.number(format_significant(minimum))
    voxels = generated.voxels_across_thinnest_wall
    if voxels is None:
        return MeshFigure(quantity, (), MeshState.NOT_DETERMINED, limit)
    flags = [
        AnalysisWarning(code=w.code.value, message=w.message, quantity=w.quantity)
        for w in generated.warnings
    ]
    count = values.number(voxels_across_significant_text(voxels, minimum, flags))
    return MeshFigure(quantity, (count,), limit=limit)


def _fill_figures(fill: FillCheck, values: _Values) -> tuple[MeshFigure, ...]:
    share, thin_m = fill.thin_section_fraction, fill.thin_section_m
    return (
        MeshFigure(MeshQuantity.VOXEL_VOLUME, (values.volume(fill.voxel_volume_m3),)),
        *_model_volume_figures(fill, values),
        MeshFigure(
            MeshQuantity.UNRESOLVED_SURFACE, (values.share(fill.unresolved_surface_fraction),)
        ),
        MeshFigure(MeshQuantity.UNRESOLVED_GAP, (values.share(fill.unresolved_gap_fraction),)),
        MeshFigure(
            MeshQuantity.THIN_SECTION,
            () if share is None else (values.share(share),),
            MeshState.NOT_MEASURED if share is None else None,
            None if thin_m is None else values.length(thin_m),
        ),
    )


def _model_volume_figures(fill: FillCheck, values: _Values) -> tuple[MeshFigure, MeshFigure]:
    volume_m3, deviation = fill.mesh_volume_m3, fill.volume_deviation
    if volume_m3 is None or deviation is None:
        return (
            MeshFigure(MeshQuantity.MODEL_VOLUME, (), MeshState.NOT_DETERMINED),
            MeshFigure(MeshQuantity.VOLUME_DEVIATION, (), MeshState.NOT_DETERMINED),
        )
    percent = deviation_percent(deviation, VOLUME_DEVIATION_RTOL)
    return (
        MeshFigure(MeshQuantity.MODEL_VOLUME, (values.volume(volume_m3),)),
        MeshFigure(MeshQuantity.VOLUME_DEVIATION, (values.number(percent, "%"),)),
    )


def _located_figures(located: LocatedFillCheck) -> tuple[MeshFigure, ...]:
    return (
        _located_figure(
            MeshQuantity.LOCATED_UNRESOLVED_SURFACE,
            located.unresolved_surface_samples,
            located.samples,
            located.unresolved_surface,
        ),
        _located_figure(
            MeshQuantity.LOCATED_UNRESOLVED_GAP,
            located.unresolved_gap_samples,
            located.samples,
            located.unresolved_gap,
        ),
        _located_figure(
            MeshQuantity.LOCATED_THIN_SECTION,
            located.thin_section_hits,
            located.thin_section_samples,
            located.thin_section,
        ),
    )


def _located_figure(quantity: MeshQuantity, *per_triangle: NDArray[Any] | None) -> MeshFigure:
    """The sums of the hits, the samples and the flags of one measure over the triangles."""
    values = tuple(
        MeshValue(str(int(counts.sum()))) for counts in per_triangle if counts is not None
    )
    if len(values) < len(per_triangle):
        return MeshFigure(quantity, (), MeshState.NOT_MEASURED)
    return MeshFigure(quantity, values)


def _spacing_state(generated: GeneratedVoxelGrid) -> MeshState:
    if _spacing_given(generated):
        return MeshState.GIVEN
    if generated.refined_to_cells is not None:
        return MeshState.REFINED_TO_CELLS
    return MeshState.FROM_THINNEST_WALL


def _passes_figure(generated: GeneratedVoxelGrid) -> MeshFigure:
    quantity = MeshQuantity.ESTIMATE_PASSES
    passes = len(generated.estimate_passes)
    if passes:
        settled = MeshState.SETTLED if generated.estimate_stable else MeshState.NOT_SETTLED
        return MeshFigure(quantity, (MeshValue(str(passes)),), settled)
    given = _spacing_given(generated)
    return MeshFigure(
        quantity, (), MeshState.SPACING_GIVEN if given else MeshState.THINNEST_WALL_GIVEN
    )
