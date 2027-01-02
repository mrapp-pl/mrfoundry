"""The read-only tools: summary of the model, modulus, hot spots, feeding zones, mass and gating.

Each tool calls existing functions of the program or reads the open project. The
numbers are the ones of that function; nothing is rounded, converted or calculated here. The one
exception is the change of a value between the two grids of ``grid_check``, a difference.
"""

import math
from collections.abc import Callable, Iterable, Mapping
from types import ModuleType
from typing import Final, Literal, cast

from pydantic import Field

from mrfoundry.analysis import closed_gaps as analysis_closed_gaps
from mrfoundry.analysis import convergence as analysis_convergence
from mrfoundry.analysis import distance_analysis as analysis_distance_analysis
from mrfoundry.analysis import feeding as analysis_feeding
from mrfoundry.analysis import feeding_convergence as analysis_feeding_convergence
from mrfoundry.analysis import fill_order as analysis_fill_order
from mrfoundry.analysis import fill_profile as analysis_fill_profile
from mrfoundry.analysis import gating_inputs as analysis_gating_inputs
from mrfoundry.analysis import hot_spot_convergence as analysis_hot_spot_convergence
from mrfoundry.analysis import hot_spots as analysis_hot_spots
from mrfoundry.analysis import inscribed_radius as analysis_inscribed_radius
from mrfoundry.analysis import modulus as analysis_modulus
from mrfoundry.analysis import stored_analysis as analysis_stored_analysis
from mrfoundry.analysis import zone_block as analysis_zone_block
from mrfoundry.analysis import zone_radius as analysis_zone_radius
from mrfoundry.analysis.convergence import REFINEMENT_FACTOR, ZERO_ERROR_RTOL
from mrfoundry.analysis.distance_analysis import ANALYSIS_VERSION, OLDEST_CURRENT_FIELD_VERSION
from mrfoundry.analysis.feeding import (
    FEEDING_METHOD,
    FEEDING_METHOD_VERSION,
    FeedingAnalysis,
    FeedingRoute,
    feeding_routes,
)
from mrfoundry.analysis.feeding_convergence import FeedingRouteComparison, compare_feeding_routes
from mrfoundry.analysis.gating_inputs import mass_balance
from mrfoundry.analysis.hot_spot_convergence import HotSpotConvergence, hot_spot_convergence
from mrfoundry.analysis.hot_spots import (
    HOT_SPOT_METHOD,
    HOT_SPOT_METHOD_VERSION,
    HotSpotAnalysis,
    max_radius_shortfall_m,
    zone_moduli,
)
from mrfoundry.analysis.modulus import (
    MODULUS_METHOD_VERSION,
    MODULUS_VOLUME_COUNTED_QUANTITIES,
    RegionModulus,
    VolumeFallback,
    casting_modulus,
)
from mrfoundry.analysis.stored_analysis import (
    IMPORT_QUANTITY,
    grid_of_another_size,
    predates_grid_checks,
    predates_triangle_repair,
    turned_since_stored,
    with_casting_named,
    with_closed_gaps_of_today,
    without_unturned_triangles,
)
from mrfoundry.analysis.zone_block import (
    attribute_zones_and_blocks,
    block_moduli,
    with_riser_moduli,
)
from mrfoundry.assistant.call_log import CallLog, LoggedWarning, NumberOrigin
from mrfoundry.assistant.comparison import EVEN_FLOW_CODE, UNKNOWN_ERROR_CODE, comparison_tool
from mrfoundry.assistant.tool_data import (
    Count,
    CubicMeters,
    CubicMetersPerSecond,
    Kilograms,
    KilogramsPerCubicMeter,
    KilogramsPerSquareMeter,
    Meters,
    MetersPerSecond,
    MetersPerSecondSquared,
    Ratio,
    Seconds,
    SecondsPerSqrtKilogram,
    SquareMeters,
    ToolInput,
    ToolOutput,
    UntrustedText,
    logged_warning,
)
from mrfoundry.assistant.tools import (
    SelectedRisers,
    Tool,
    ToolContext,
    ToolRefusedError,
    ToolRegistry,
    ToolResult,
)
from mrfoundry.core.profile import EffectiveHeadMethod, MassBasis, MoldClass, SystemType
from mrfoundry.core.validity import RuleWarning, WarningCode
from mrfoundry.geometry.surface_area import SurfaceAreaProblem, surface_area_problem
from mrfoundry.geometry.surface_mesh import (
    VOLUME_UNRELIABLE_CODES,
    ImportWarning,
    ImportWarningCode,
    SurfaceMesh,
)
from mrfoundry.mesh import MAX_CELLS, CellLimitError, VoxelGrid
from mrfoundry.mesh import fill_check as mesh_fill_check
from mrfoundry.mesh import generate as mesh_generate
from mrfoundry.mesh import narrow_places as mesh_narrow_places
from mrfoundry.mesh import near_bodies as mesh_near_bodies
from mrfoundry.mesh import resolution as mesh_resolution
from mrfoundry.mesh import surface_attribution as mesh_surface_attribution
from mrfoundry.project import (
    UNIT_LENGTH_TOLERANCE,
    AnalysisRecord,
    AnalysisWarning,
    CastingModelRef,
)
from mrfoundry.rules import gating as rules_gating
from mrfoundry.rules.sources import check_source_keys, missing_source_warning
from mrfoundry.workflow import (
    ChartPourTime,
    FeedingZoneAnalysis,
    GatingCalculation,
    GatingInputs,
    GatingSizing,
    ManualPourTime,
    SourcedValue,
    SqrtMassPourTime,
    analyze_hot_spots,
    calculate_gating,
    load_distance_field,
)
from mrfoundry.workflow import distance_analysis as workflow_distance_analysis
from mrfoundry.workflow import gating as workflow_gating
from mrfoundry.workflow import hot_spots as workflow_hot_spots
from mrfoundry.workflow.gating import DENSITY_SOLID_QUANTITY

__all__ = [
    "CASTING_MASS",
    "FEEDING_ROUTES",
    "FEEDING_ZONES",
    "FEWER_GRID_CHECKS_CODE",
    "GATING_CALCULATION",
    "GRID_CHECK",
    "INCONSISTENT_MODULUS_CODE",
    "MODEL_SUMMARY",
    "MODULUS_AND_HOT_SPOTS",
    "NEWER_DISTANCE_ANALYSIS_CODE",
    "NEWER_MODULUS_METHOD_CODE",
    "OLDER_ANALYSIS_CODE",
    "OLD_DISTANCE_ANALYSIS_CODE",
    "OLD_MODULUS_METHOD_CODE",
    "OTHER_VALUES_CODE",
    "PROGRAM_QUANTITIES",
    "PROGRAM_WARNING_CODES",
    "ROUTES_NOT_CHECKED_CODE",
    "SURFACE_AREA_NOT_GIVEN_CODE",
    "UNTURNED_TRIANGLES_CODE",
    "read_only_registry",
]

OLD_MODULUS_METHOD_CODE: Final = "old_modulus_method"
"""Code of the warning that a stored modulus comes from an older version of its method."""

OLD_DISTANCE_ANALYSIS_CODE: Final = "old_distance_analysis"
"""Code of the warning that a stored distance field comes from an older version of the analysis."""

UNTURNED_TRIANGLES_CODE: Final = "stored_before_triangle_repair"
"""Code of the warning that an analysis was stored before the import turned triangles that face the
wrong way, and the model has such triangles."""

FEWER_GRID_CHECKS_CODE: Final = "stored_before_a_grid_check"
"""Code of the warning that an analysis was stored before a check of the voxel grid was added."""

NEWER_DISTANCE_ANALYSIS_CODE: Final = "newer_distance_analysis"
"""Code of the warning that a stored distance field comes from a newer version of the analysis."""

NEWER_MODULUS_METHOD_CODE: Final = "newer_modulus_method"
"""Code of the warning that a stored modulus comes from a newer version of its method."""

INCONSISTENT_MODULUS_CODE: Final = "inconsistent_modulus"
"""Code of the warning that a stored modulus is not its stored volume over its cooling area."""

OLDER_ANALYSIS_CODE: Final = "older_analysis"
"""Code of the warning that the values do not come from the last analysis of the project."""

OTHER_VALUES_CODE: Final = "other_values_than_the_analysis"
"""Code of the warning that a grid check does not get the values of the stored analysis."""

ROUTES_NOT_CHECKED_CODE: Final = "feeding_routes_not_checked"
"""Code of the warning that a grid check leaves out the feeding routes."""

SURFACE_AREA_NOT_GIVEN_CODE: Final = "surface_area_not_given"
"""Code of the warning that says why the summary of the model has no surface area."""

PROGRAM_WARNING_CODES: Final = frozenset(
    {*(code.value for code in WarningCode), *(code.value for code in ImportWarningCode)}
    | {OLD_MODULUS_METHOD_CODE, INCONSISTENT_MODULUS_CODE, OLDER_ANALYSIS_CODE}
    | {OLD_DISTANCE_ANALYSIS_CODE, UNTURNED_TRIANGLES_CODE, FEWER_GRID_CHECKS_CODE}
    | {NEWER_DISTANCE_ANALYSIS_CODE, NEWER_MODULUS_METHOD_CODE}
    | {OTHER_VALUES_CODE, ROUTES_NOT_CHECKED_CODE, SURFACE_AREA_NOT_GIVEN_CODE}
    | {UNKNOWN_ERROR_CODE, EVEN_FLOW_CODE}
)
"""Every code that a warning of these tools has. A stored analysis can hold any other text."""


def _quantities(module: ModuleType) -> Iterable[str]:
    """Return the names of the quantities of a module: its constants ``*_QUANTITY`` and what its
    constants ``*_QUANTITIES`` hold, which can be a mapping to the names."""
    for name, value in vars(module).items():
        if name.endswith("_QUANTITY") and isinstance(value, str):
            yield value
        elif name.endswith("_QUANTITIES"):
            yield from value.values() if isinstance(value, Mapping) else value


PROGRAM_QUANTITIES: Final = frozenset(
    quantity
    for module in (
        analysis_closed_gaps,
        analysis_convergence,
        analysis_distance_analysis,
        analysis_feeding,
        analysis_feeding_convergence,
        analysis_fill_order,
        analysis_fill_profile,
        analysis_gating_inputs,
        analysis_hot_spot_convergence,
        analysis_hot_spots,
        analysis_inscribed_radius,
        analysis_modulus,
        analysis_stored_analysis,
        analysis_zone_block,
        analysis_zone_radius,
        mesh_fill_check,
        mesh_generate,
        mesh_narrow_places,
        mesh_near_bodies,
        mesh_resolution,
        mesh_surface_attribution,
        rules_gating,
        workflow_distance_analysis,
        workflow_gating,
        workflow_hot_spots,
    )
    for quantity in _quantities(module)
) | {"import", "coordinate_band_voxels", "inside_cells"}
"""The names that the program gives to the quantities of its warnings: those of the modules behind
these tools (:func:`_quantities`) and the names without a constant. A stored analysis can hold any
other text. ``test_program_quantities.py`` finds a module that is missing here."""

Point = tuple[Meters, Meters, Meters]
Direction = tuple[Ratio, Ratio, Ratio]
SourceKeys = tuple[UntrustedText, ...]
"""Untrusted, because the engineer can enter any key, and the key of a value from a foundry
profile holds the id of the profile."""


def _keys(source_keys: Iterable[str]) -> SourceKeys:
    return tuple(UntrustedText(untrusted_text=key) for key in source_keys)


def _warnings(
    *steps: Iterable[ImportWarning | AnalysisWarning | RuleWarning],
    stored: Iterable[AnalysisWarning] = (),
) -> tuple[LoggedWarning, ...]:
    """The warnings of all steps in order, then the ``stored`` ones, marked as from the project.

    A finding that an earlier step reported with the same code, message and value is left out,
    e.g. a warning of the import that the stored analysis has too. Within one step nothing is
    left out: two ingates can have the same warning.
    """
    found: list[LoggedWarning] = []
    seen: set[tuple[str, str, float | None]] = set()
    of_project = [logged_warning(item).model_copy(update={"from_project": True}) for item in stored]
    for new in [*([logged_warning(item) for item in step] for step in steps), of_project]:
        found += [item for item in new if (item.code, item.message, item.value) not in seen]
        seen.update((item.code, item.message, item.value) for item in new)
    return tuple(found)


def _without_repeated_import(
    stored: Iterable[AnalysisWarning], current: Iterable[ImportWarning]
) -> tuple[AnalysisWarning, ...]:
    """Return ``stored`` without the import warnings that reading the model now gives again.

    A stored warning has the text of the version that stored it, whose advice can be out of date,
    so the code tells which finding it is about. One whose code does not come again stays. Two
    findings with one code are not told apart: when only one of them comes again, the other is lost.
    """
    codes = {warning.code.value for warning in current}
    return tuple(w for w in stored if w.quantity != IMPORT_QUANTITY or w.code not in codes)


# --- Summary of the model -----------------------------------------------------------------


class NoInput(ToolInput):
    """The tool takes no arguments."""


class ModelSummary(ToolOutput):
    project_name: UntrustedText
    model_file: UntrustedText
    source_unit: UntrustedText = Field(description="Length unit the model was read in.")
    alloy_id: UntrustedText | None
    mold_top: Direction | None = Field(
        description="Unit vector to the mold top in model coordinates; null if not set."
    )
    parting_plane_offset_m: Meters | None = Field(
        description="Distance of the parting plane from the model origin along the mold top."
    )
    bounds_min_m: Point
    bounds_max_m: Point
    extent_m: Point = Field(description="Edge lengths of the bounding box along x, y and z.")
    triangle_count: Count
    is_watertight: bool
    surface_area_m2: SquareMeters | None = Field(
        description=(
            "Area of the surface of the casting; null, with a warning that gives the reason, when "
            "bodies touch or overlap or this could not be checked. The area of a surface that is "
            "not watertight is given unchecked."
        )
    )
    volume_m3: CubicMeters | None = Field(
        description="Volume of the casting; null when the surface does not give a reliable one."
    )


def _model_reference(context: ToolContext) -> CastingModelRef:
    project = context.loaded.project
    if project.casting_model is None:
        raise ToolRefusedError("the project has no casting model")
    return project.casting_model


_NO_SURFACE_AREA: Final[Mapping[SurfaceAreaProblem, str]] = {
    SurfaceAreaProblem.BODIES_OVERLAP: (
        "separate bodies overlap, and the area of the model counts faces inside the metal"
    ),
    SurfaceAreaProblem.BODIES_TOUCH: (
        "separate bodies or voids touch, and the area of the model counts the faces between them"
    ),
    SurfaceAreaProblem.RUNS_THROUGH_ITSELF: (
        "the surface runs through itself, and the area of the model counts faces inside the metal"
    ),
    SurfaceAreaProblem.NOT_CHECKED: (
        "it could not be checked whether separate bodies touch or overlap, and the area of the "
        "model may count faces inside the metal"
    ),
}


def _model_summary(_inputs: NoInput, context: ToolContext) -> ToolResult[ModelSummary]:
    reference = _model_reference(context)
    project = context.loaded.project
    imported = context.imported
    mesh = imported.mesh
    low, high = mesh.bounds_m.tolist()
    # The same rule as the command line and the window.
    reliable = mesh.is_watertight and not any(
        warning.code in VOLUME_UNRELIABLE_CODES for warning in imported.warnings
    )
    area_problem = surface_area_problem(mesh, imported.warnings)
    own_warnings = []
    if area_problem is not None:
        text = f"the surface area is not given: {_NO_SURFACE_AREA[area_problem]}"
        own_warnings.append(LoggedWarning(code=SURFACE_AREA_NOT_GIVEN_CODE, message=text))
    plane, orientation = reference.parting_plane, reference.mold_orientation
    alloy = project.alloy_id
    origins: dict[str, NumberOrigin] = {}
    if orientation is not None:
        origins["/mold_top"] = "entered"
    if plane is not None:
        origins["/parting_plane_offset_m"] = "entered"
    return ToolResult(
        output=ModelSummary(
            project_name=UntrustedText(untrusted_text=project.name),
            model_file=UntrustedText(untrusted_text=reference.path),
            source_unit=UntrustedText(untrusted_text=imported.source_unit),
            alloy_id=None if alloy is None else UntrustedText(untrusted_text=alloy),
            mold_top=None if orientation is None else orientation.up,
            parting_plane_offset_m=None if plane is None else plane.offset_m,
            bounds_min_m=tuple(low),
            bounds_max_m=tuple(high),
            extent_m=tuple(mesh.extent_m.tolist()),
            triangle_count=len(mesh.faces),
            is_watertight=mesh.is_watertight,
            surface_area_m2=mesh.area_m2 if area_problem is None else None,
            volume_m3=mesh.volume_m3 if reliable else None,
        ),
        origins=origins,
        warnings=(*_warnings(imported.warnings), *own_warnings),
    )


MODEL_SUMMARY: Final = Tool(
    name="model_summary",
    version="2",
    description=(
        "Size, surface area and volume of the casting model of the open project, with its "
        "mold top, parting plane and alloy as far as they are set."
    ),
    input_model=NoInput,
    output_model=ModelSummary,
    function=_model_summary,
    side_effects=False,
)


# --- Modulus, hot spots and feeding zones --------------------------------------------------


class AnalysisInput(ToolInput):
    analysis_number: Count | None = Field(
        default=None,
        ge=1,
        description=(
            "Number of a stored analysis, the oldest being 1; null for the last one with a "
            "distance field."
        ),
    )
    # No prominence threshold here: a large one makes hot spots disappear, and the numbers of the
    # others would still look like the whole result.


_SPACING: Final = (
    "Voxel edge lengths along x, y and z, chosen by the engineer or by the program: the analysis "
    "does not store which."
)
_MIN_PROMINENCE: Final = "Prominence a maximum needs to be a hot spot: one voxel diagonal."
_MAX_RADIUS_SHORTFALL: Final = (
    "Half a voxel diagonal: an inscribed radius is the distance from a voxel center to the "
    "surface, and the largest sphere there can be up to this much larger. Null when the distance "
    "was measured to voxels outside the casting: it can then be too large or too small, and no "
    "bound is known."
)
_VOXEL_VOLUME: Final = "Volume of the metal on the voxel grid, V of the modulus."
_MESH_VOLUME: Final = "Volume the casting surface encloses; null when it gives no reliable one."


class CastingModulus(ToolOutput):
    method: UntrustedText
    method_version: UntrustedText
    modulus_m: Meters | None = Field(description="Volume over cooling area; null if undefined.")
    volume_m3: CubicMeters = Field(description=_VOXEL_VOLUME)
    cooling_area_m2: SquareMeters
    contact_area_m2: SquareMeters
    unattributed_area_m2: SquareMeters
    reference_volume_m3: CubicMeters | None = Field(description=_MESH_VOLUME)


class HotSpotOutput(ToolOutput):
    zone: Count = Field(description="Label of the hot spot and of its feeding zone.")
    position_m: Point
    inscribed_radius_m: Meters
    prominence_m: Meters | None = Field(
        description="Null for the highest hot spot of a connected body."
    )


class ModulusAndHotSpots(ToolOutput):
    analysis_number: Count
    spacing_m: Point = Field(description=_SPACING)
    thinnest_wall_m: Meters | None
    thinnest_wall_source: Literal["given", "estimated"] | None
    thinnest_wall_uncertainty_m: Meters | None
    voxels_across_thinnest_wall: Ratio | None
    min_voxels_across_wall: Ratio
    casting: CastingModulus | None = Field(
        description="Modulus of the whole casting; null in an old analysis without one."
    )
    hot_spot_method: str
    hot_spot_method_version: str
    min_prominence_m: Meters = Field(description=_MIN_PROMINENCE)
    max_radius_shortfall_m: Meters | None = Field(description=_MAX_RADIUS_SHORTFALL)
    regional_maxima: Count = Field(
        description="Maxima of the distance field before the prominence threshold."
    )
    hot_spots: tuple[HotSpotOutput, ...]


class ZoneWarning(ToolOutput):
    code: str
    quantity: str | None


class FeedingZoneOutput(ToolOutput):
    zone: Count
    position_m: Point = Field(description="Position of the hot spot of the zone.")
    inscribed_radius_m: Meters
    volume_m3: CubicMeters = Field(description=_VOXEL_VOLUME)
    modulus_m: Meters | None = Field(description="Null when it is undefined; a warning says why.")
    cooling_area_m2: SquareMeters
    contact_area_m2: SquareMeters
    shape_factor: Ratio | None = Field(
        description="Inscribed radius over modulus, for comparison only, not a classification."
    )
    zone_warnings: tuple[ZoneWarning, ...] = Field(
        description="Which warnings of the call concern this zone."
    )


_NECK_TOO_LARGE: Final = (
    "How much smaller the true radius can be at most, because of the voxel grid. Null when no "
    "bound is known."
)
_NECK_TOO_SMALL: Final = (
    "How much larger the true radius can be at most, because of the voxel grid. Null when no "
    "bound is known."
)
_CONNECTION_SHOWN: Final = (
    "False when the grid cannot tell whether metal connects the two zones here at all. Null when "
    "no bound is known."
)


class NeckOutput(ToolOutput):
    zone_a: Count
    zone_b: Count
    neck_radius_m: Meters
    neck_radius_uncertainty_m: Meters | None = Field(description=_NECK_TOO_LARGE)
    neck_radius_uncertainty_above_m: Meters | None = Field(description=_NECK_TOO_SMALL)
    is_connection_shown: bool | None = Field(description=_CONNECTION_SHOWN)


class FeedingZones(ToolOutput):
    analysis_number: Count
    spacing_m: Point = Field(description=_SPACING)
    hot_spot_method: str
    hot_spot_method_version: str
    min_prominence_m: Meters = Field(description=_MIN_PROMINENCE)
    max_radius_shortfall_m: Meters | None = Field(description=_MAX_RADIUS_SHORTFALL)
    voxel_volume_m3: CubicMeters = Field(description="Voxel volume of all zones together.")
    reference_volume_m3: CubicMeters | None = Field(description=_MESH_VOLUME)
    zones: tuple[FeedingZoneOutput, ...]
    necks: tuple[NeckOutput, ...]


def _select_analysis(
    analyses: list[AnalysisRecord], requested: int | None
) -> tuple[int, AnalysisRecord]:
    if not analyses:
        raise ToolRefusedError("the project has no analysis")
    if requested is None:
        for number in range(len(analyses), 0, -1):
            if analyses[number - 1].results_file is not None:
                return number, analyses[number - 1]
        raise ToolRefusedError("no analysis of the project stored a distance field")
    if requested > len(analyses):
        raise ToolRefusedError(
            f"the project has no analysis with the requested number, the last is {len(analyses)}"
        )
    return requested, analyses[requested - 1]


def _new_analysis_advice(number: int, context: ToolContext) -> str:
    """What to do when the values of analysis ``number`` are not to be used."""
    current = context.current_analysis_number
    if current is None or current == number:
        return "run the analysis again"
    return f"use the current analysis {current}"


def _is_of_newer_program(record: AnalysisRecord) -> bool:
    modulus = record.modulus
    return record.is_newer_than(ANALYSIS_VERSION) or (
        modulus is not None and modulus.is_newer_than(MODULUS_METHOD_VERSION)
    )


def _stored_values_advice(number: int, record: AnalysisRecord, context: ToolContext) -> str:
    """What to do when the stored values of ``record`` are not those of this program.

    A new analysis would replace the values of a newer program by those of an older method.
    """
    if _is_of_newer_program(record):
        return "update mrFOUNDRY"
    return _new_analysis_advice(number, context)


_OTHER_MODEL_ADVICE: Final = "; run the analysis again on this model"
"""The end of the warning of the hot spot step that the surface does not fit the grid."""
_TURNED_SURFACE_MESSAGE: Final = (
    "the volume V of the modulus V/A is counted in whole voxels, so the modulus of a feeding zone "
    "can be several percent too large or too small: the triangles were turned after the analysis "
    "was stored"
)


def _without_other_advice(
    warnings: Iterable[AnalysisWarning], record: AnalysisRecord, current: Iterable[ImportWarning]
) -> tuple[AnalysisWarning, ...]:
    """``warnings`` of the hot spot step for a ``record`` that has a warning about its version.

    When the surface does not fit the grid, the step gives another model as the reason and asks for
    a new analysis. The warning about the version says what to do, and that can be something else.
    The reason is not another model either when the import turns the triangles only now
    (``current`` are its warnings).
    """
    quantity = MODULUS_VOLUME_COUNTED_QUANTITIES[VolumeFallback.OTHER_SOLID]
    turned = turned_since_stored(record, current)

    def message(text: str) -> str:
        if turned:
            return _TURNED_SURFACE_MESSAGE
        return text.removesuffix(_OTHER_MODEL_ADVICE)

    return tuple(
        warning.model_copy(update={"message": message(warning.message)})
        if warning.quantity == quantity
        else warning
        for warning in warnings
    )


def _analysis_of_the_model(
    inputs: AnalysisInput, context: ToolContext
) -> tuple[int, AnalysisRecord]:
    """The number and the record of the analysis, if it is one of the model as it is read today."""
    number, record = _select_analysis(context.loaded.project.analyses, inputs.analysis_number)
    imported = context.imported
    analyzed = record.input_model
    # Another version of a CAD reader can round the scale differently.
    if analyzed.sha256 != imported.sha256 or not math.isclose(
        analyzed.scale_to_m, imported.scale_to_m
    ):
        raise ToolRefusedError(
            f"analysis {number} was made with another casting model or length unit than the one "
            f"in the project; {_new_analysis_advice(number, context)}"
        )
    x, y, z = (float(side) for side in imported.mesh.extent_m)
    if grid_of_another_size(record, (x, y, z)) is not None:
        raise ToolRefusedError(
            f"analysis {number} was calculated with the casting model in another size than the one "
            f"it is read in today; {_stored_values_advice(number, record, context)}"
        )
    return number, record


def _hot_spots(
    inputs: AnalysisInput,
    context: ToolContext,
    check_grid: Callable[[VoxelGrid], None] | None = None,
) -> tuple[int, AnalysisRecord, FeedingZoneAnalysis, float | None, tuple[LoggedWarning, ...]]:
    number, record = _analysis_of_the_model(inputs, context)
    imported = context.imported
    field = load_distance_field(context.loaded, record)
    if check_grid is not None:  # before the slow part
        check_grid(field.grid)
    context.raise_if_cancelled()
    result = analyze_hot_spots(field, imported.mesh)
    context.raise_if_cancelled()
    stored = with_casting_named(
        without_unturned_triangles(record.warnings, record, imported.warnings)
    )
    stored = with_closed_gaps_of_today(
        stored, record, (w for zone in result.zones for w in zone.warnings)
    )
    about_version = _analysis_version_warnings(
        record, _stored_values_advice(number, record, context)
    )
    steps = [result.warnings, *(zone.warnings for zone in result.zones)]
    if about_version or _is_of_newer_program(record):
        steps = [_without_other_advice(step, record, imported.warnings) for step in steps]
    # The stored ones last: a project can hold any number of them, also copies of the others.
    warnings = _warnings(
        imported.warnings,
        *steps,
        stored=_without_repeated_import(stored, imported.warnings),
    )
    last = len(context.loaded.project.analyses)
    return (
        number,
        record,
        result,
        max_radius_shortfall_m(field),
        (
            *_older_analysis_warnings(number, last),
            # Another version is the more serious reason; one new analysis is enough for both.
            *(about_version or _grid_checks_warnings(record)),
            *warnings,
        ),
    )


def _older_analysis_warnings(number: int, last: int) -> tuple[LoggedWarning, ...]:
    if number == last:
        return ()
    return (
        LoggedWarning(
            code=OLDER_ANALYSIS_CODE,
            message=(
                f"the values come from analysis {number}; the last analysis of the project is "
                f"analysis {last}"
            ),
        ),
    )


def _analysis_version_warnings(record: AnalysisRecord, advice: str) -> tuple[LoggedWarning, ...]:
    """Say that another version of the program made the distance field, and what to do.

    One new analysis is enough for both reasons why it can be too old, so they never give two
    warnings. ``advice`` is that of :func:`_stored_values_advice`.
    """
    if record.is_newer_than(ANALYSIS_VERSION):
        return (
            LoggedWarning(
                code=NEWER_DISTANCE_ANALYSIS_CODE,
                message=(
                    "the distance field was stored by a newer version of mrFOUNDRY: the hot spot "
                    "radii, the shape factors, the feeding zones, the necks, the feeding routes "
                    f"and the padding that this version takes from it can be wrong; {advice}"
                ),
            ),
        )
    if predates_triangle_repair(record):
        return (
            LoggedWarning(
                code=UNTURNED_TRIANGLES_CODE,
                message=(
                    "the analysis was stored before mrFOUNDRY turned triangles that face the wrong "
                    "way at import, and the model has such triangles: the modulus, the hot spots, "
                    "the shape factors, the feeding zones, the necks, the feeding routes and the "
                    f"padding taken from it can be wrong; {advice}"
                ),
            ),
        )
    if record.is_older_than(OLDEST_CURRENT_FIELD_VERSION):
        return (
            LoggedWarning(
                code=OLD_DISTANCE_ANALYSIS_CODE,
                message=(
                    "the distance field was stored by an older version of the distance analysis: "
                    "the hot spot radii, the shape factors, the feeding zones, the necks, the "
                    f"feeding routes and the padding taken from it can be wrong; {advice}"
                ),
            ),
        )
    return ()


def _grid_checks_warnings(record: AnalysisRecord) -> tuple[LoggedWarning, ...]:
    """Say that a check of the voxel grid was added after the analysis was stored.

    The advice names no current analysis: one with the present versions can lack the check, too.
    """
    if not predates_grid_checks(record):
        return ()
    advice = "update mrFOUNDRY" if _is_of_newer_program(record) else "run the analysis again"
    return (
        LoggedWarning(
            code=FEWER_GRID_CHECKS_CODE,
            message=(
                "the analysis was stored before a check of the voxel grid was added, so a warning "
                f"can be missing; the missing check does not change the values; {advice}"
            ),
        ),
    )


def _argument_origins(inputs: AnalysisInput) -> dict[str, NumberOrigin]:
    # The program chooses the analysis when the caller names none.
    return {} if inputs.analysis_number is None else {"/analysis_number": "argument"}


def _casting_modulus(record: AnalysisRecord) -> CastingModulus | None:
    modulus = record.modulus
    if modulus is None:
        return None
    return CastingModulus(
        method=UntrustedText(untrusted_text=modulus.method),
        method_version=UntrustedText(untrusted_text=modulus.version),
        modulus_m=modulus.modulus_m,
        volume_m3=modulus.volume_m3,
        cooling_area_m2=modulus.cooling_area_m2,
        contact_area_m2=modulus.contact_area_m2,
        unattributed_area_m2=modulus.unattributed_area_m2,
        reference_volume_m3=modulus.reference_volume_m3,
    )


def _modulus_and_hot_spots(
    inputs: AnalysisInput, context: ToolContext
) -> ToolResult[ModulusAndHotSpots]:
    number, record, result, shortfall_m, warnings = _hot_spots(inputs, context)
    advice = _stored_values_advice(number, record, context)
    origins = _argument_origins(inputs)
    if record.thinnest_wall_source == "given" and record.thinnest_wall_m is not None:
        origins["/thinnest_wall_m"] = "entered"
    return ToolResult(
        output=ModulusAndHotSpots(
            analysis_number=number,
            spacing_m=record.spacing_m,
            thinnest_wall_m=record.thinnest_wall_m,
            thinnest_wall_source=record.thinnest_wall_source,
            thinnest_wall_uncertainty_m=record.thinnest_wall_uncertainty_m,
            voxels_across_thinnest_wall=record.voxels_across_thinnest_wall,
            min_voxels_across_wall=record.min_voxels_across_wall,
            casting=_casting_modulus(record),
            hot_spot_method=HOT_SPOT_METHOD,
            hot_spot_method_version=HOT_SPOT_METHOD_VERSION,
            min_prominence_m=result.min_prominence_m,
            max_radius_shortfall_m=shortfall_m,
            regional_maxima=result.hot_spots.regional_maxima,
            hot_spots=tuple(
                HotSpotOutput(
                    zone=zone.zone,
                    position_m=zone.position_m,
                    inscribed_radius_m=zone.inscribed_radius_m,
                    prominence_m=zone.prominence_m,
                )
                for zone in result.zones
            ),
        ),
        warnings=(
            *_modulus_version_warnings(record, advice),
            *_inconsistent_modulus_warnings(record, advice),
            *warnings,  # the stored ones last
        ),
        origins=origins,
    )


def _modulus_version_warnings(record: AnalysisRecord, advice: str) -> tuple[LoggedWarning, ...]:
    modulus = record.modulus
    if modulus is None:
        return ()
    if modulus.is_newer_than(MODULUS_METHOD_VERSION):
        return (
            LoggedWarning(
                code=NEWER_MODULUS_METHOD_CODE,
                message=(
                    "the modulus of the casting was stored by a newer version of mrFOUNDRY, whose "
                    f"method this version does not know; {advice}"
                ),
            ),
        )
    if modulus.is_older_than(MODULUS_METHOD_VERSION):
        return (
            LoggedWarning(
                code=OLD_MODULUS_METHOD_CODE,
                message=(
                    "the modulus of the casting was stored by an older version of the method; "
                    f"{advice} to get the present one"
                ),
            ),
        )
    return ()


def _inconsistent_modulus_warnings(
    record: AnalysisRecord, advice: str
) -> tuple[LoggedWarning, ...]:
    """Find a modulus that was changed in the project file. The tool does not calculate it."""
    modulus = record.modulus
    if (
        modulus is None
        or modulus.modulus_m is None
        or math.isclose(modulus.modulus_m * modulus.cooling_area_m2, modulus.volume_m3)
    ):
        return ()
    return (
        LoggedWarning(
            code=INCONSISTENT_MODULUS_CODE,
            message=(
                "the stored modulus of the casting is not its stored volume divided by its "
                f"stored cooling area; {advice}"
            ),
        ),
    )


def _feeding_zones(inputs: AnalysisInput, context: ToolContext) -> ToolResult[FeedingZones]:
    number, record, result, shortfall_m, warnings = _hot_spots(inputs, context)
    return ToolResult(
        output=FeedingZones(
            analysis_number=number,
            spacing_m=record.spacing_m,
            hot_spot_method=HOT_SPOT_METHOD,
            hot_spot_method_version=HOT_SPOT_METHOD_VERSION,
            min_prominence_m=result.min_prominence_m,
            max_radius_shortfall_m=shortfall_m,
            voxel_volume_m3=result.voxel_volume_m3,
            reference_volume_m3=result.reference_volume_m3,
            zones=tuple(
                FeedingZoneOutput(
                    zone=zone.zone,
                    position_m=zone.position_m,
                    inscribed_radius_m=zone.inscribed_radius_m,
                    volume_m3=zone.volume_m3,
                    modulus_m=zone.modulus_m,
                    cooling_area_m2=zone.cooling_area_m2,
                    contact_area_m2=zone.contact_area_m2,
                    shape_factor=zone.shape_factor,
                    zone_warnings=tuple(
                        ZoneWarning(code=warning.code, quantity=warning.quantity)
                        for warning in zone.warnings
                    ),
                )
                for zone in result.zones
            ),
            necks=tuple(
                NeckOutput(
                    zone_a=neck.zone_a,
                    zone_b=neck.zone_b,
                    neck_radius_m=neck.neck_radius_m,
                    neck_radius_uncertainty_m=neck.neck_radius_uncertainty_m,
                    neck_radius_uncertainty_above_m=neck.neck_radius_uncertainty_above_m,
                    is_connection_shown=neck.connection_shown,
                )
                for neck in result.necks
            ),
        ),
        warnings=warnings,
        origins=_argument_origins(inputs),
    )


_GEOMETRIC_METHOD: Final = (
    "It uses a stored distance-field analysis and the geometric method: overheated corners, "
    "cores and chills are not modeled. Nothing is stored in the project."
)

MODULUS_AND_HOT_SPOTS: Final = Tool(
    name="modulus_and_hot_spots",
    version="3",
    description=f"Modulus of the whole casting and its hot spots. {_GEOMETRIC_METHOD}",
    input_model=AnalysisInput,
    output_model=ModulusAndHotSpots,
    function=_modulus_and_hot_spots,
    side_effects=False,
)

FEEDING_ZONES: Final = Tool(
    name="feeding_zones",
    version="4",
    description=(
        f"Feeding zones of the casting with their moduli, and the necks between them. "
        f"{_GEOMETRIC_METHOD}"
    ),
    input_model=AnalysisInput,
    output_model=FeedingZones,
    function=_feeding_zones,
    side_effects=False,
)


# --- Feeding routes ------------------------------------------------------------------------


_DEFICIT_ERROR: Final = (
    "How much larger the true deficit can be at most on this route, because of the voxel grid. "
    "It can also be smaller, and no bound is given for that. A finer grid can give another route, "
    "with a larger deficit. Null when no bound is known."
)


class RouteNeckOutput(ToolOutput):
    number: Count = Field(description="Number of the neck in the list of feeding_zones.")
    near_zone: Count = Field(description="Zone on the side of the riser.")
    far_zone: Count = Field(description="Zone on the other side.")
    position_m: Point
    neck_radius_m: Meters
    neck_radius_uncertainty_m: Meters | None = Field(description=_NECK_TOO_LARGE)
    neck_radius_uncertainty_above_m: Meters | None = Field(description=_NECK_TOO_SMALL)
    is_connection_shown: bool | None = Field(description=_CONNECTION_SHOWN)
    far_peak_zone: Count = Field(
        description="Zone with the largest hot spot among the zones of this route before the neck."
    )
    far_peak_radius_m: Meters = Field(description="Inscribed radius of that hot spot.")
    deficit_m: Meters = Field(
        description="How much smaller the radius of the neck is than that inscribed radius. "
        "Another route through the same neck can have a larger one."
    )
    deficit_error_m: Meters | None = Field(description=_DEFICIT_ERROR)


class FeedingRouteOutput(ToolOutput):
    zone: Count = Field(description="A zone without a riser.")
    is_connected_to_riser: bool = Field(
        description="Whether necks join the zone to one with a riser. It does not mean that the "
        "riser feeds the zone: see the deficit."
    )
    riser_zone: Count | None = Field(description="Zone with the riser at the end of the route.")
    route_zones: tuple[Count, ...] | None = Field(
        description="Zones of the route, the riser zone last. Null without a route."
    )
    necks: tuple[RouteNeckOutput, ...] | None = Field(
        description="Necks of the route, the one next to the riser last. Null without a route."
    )
    bottleneck_radius_m: Meters | None = Field(
        description="Radius of the narrowest neck of the route; null without a route."
    )
    bottleneck_radius_uncertainty_m: Meters | None = Field(description=_NECK_TOO_LARGE)
    bottleneck_radius_uncertainty_above_m: Meters | None = Field(description=_NECK_TOO_SMALL)
    max_deficit_m: Meters | None = Field(
        description="Largest deficit of the necks: the padding of the radius that the Heuvers "
        "criterion asks for. Null without a route."
    )
    max_deficit_error_m: Meters | None = Field(description=_DEFICIT_ERROR)
    inversion_far_zone: Count | None = Field(
        description="A zone farther from the riser with a larger hot spot than "
        "inversion_near_zone, so that padding of the necks is not enough. Null when there is "
        "none, or none larger than inversion_tolerance_m."
    )
    inversion_near_zone: Count | None
    inversion_m: Meters | None = Field(
        description="How much larger the inscribed radius of inversion_far_zone is."
    )
    undecided_inversion_far_zone: Count | None = Field(
        description="A zone farther from the riser whose hot spot measures larger than that of "
        "undecided_inversion_near_zone, but too little for the voxel grid to tell which is "
        "larger. If it is larger, padding of the necks is not enough."
    )
    undecided_inversion_near_zone: Count | None
    undecided_inversion_m: Meters | None = Field(
        description="How much larger the inscribed radius of undecided_inversion_far_zone measures."
    )


class FeedingRoutes(ToolOutput):
    analysis_number: Count
    spacing_m: Point = Field(description=_SPACING)
    method: str
    method_version: str
    hot_spot_method: str
    hot_spot_method_version: str
    min_prominence_m: Meters = Field(description=_MIN_PROMINENCE)
    max_radius_shortfall_m: Meters | None = Field(description=_MAX_RADIUS_SHORTFALL)
    riser_zones: tuple[Count, ...] = Field(
        description="Zones with a riser, selected by the engineer. Each riser is taken to sit "
        "at the hot spot of its zone, and nothing is checked inside that zone."
    )
    inversion_tolerance_m: Meters = Field(
        description="The largest difference of two inscribed radii that is too small for the "
        "voxel grid to tell which is larger. When max_radius_shortfall_m is null, no bound is "
        "known, and a larger difference can come from the grid too."
    )
    routes: tuple[FeedingRouteOutput, ...] = Field(
        description="One item for every zone without a riser."
    )


def _route_output(
    route: FeedingRoute, neck_numbers: Mapping[tuple[int, int], int]
) -> FeedingRouteOutput:
    far_zone, near_zone = route.inversion or (None, None)
    undecided_far_zone, undecided_near_zone = route.undecided_inversion or (None, None)
    narrowest = route.bottleneck
    return FeedingRouteOutput(
        zone=route.zone,
        is_connected_to_riser=route.fed,
        riser_zone=route.riser_zone,
        route_zones=route.zones if route.fed else None,
        necks=tuple(
            RouteNeckOutput(
                number=neck_numbers[
                    min(neck.near_zone, neck.far_zone), max(neck.near_zone, neck.far_zone)
                ],
                near_zone=neck.near_zone,
                far_zone=neck.far_zone,
                position_m=neck.position_m,
                neck_radius_m=neck.neck_radius_m,
                neck_radius_uncertainty_m=neck.neck_radius_uncertainty_m,
                neck_radius_uncertainty_above_m=neck.neck_radius_uncertainty_above_m,
                is_connection_shown=neck.connection_shown,
                far_peak_zone=neck.far_peak_zone,
                far_peak_radius_m=neck.far_peak_radius_m,
                deficit_m=neck.deficit_m,
                deficit_error_m=neck.deficit_error_m,
            )
            for neck in route.necks
        )
        if route.fed
        else None,
        bottleneck_radius_m=route.bottleneck_radius_m,
        bottleneck_radius_uncertainty_m=(
            None if narrowest is None else narrowest.neck_radius_uncertainty_m
        ),
        bottleneck_radius_uncertainty_above_m=(
            None if narrowest is None else narrowest.neck_radius_uncertainty_above_m
        ),
        # The function gives 0 without a route, which reads like a route without a deficit.
        max_deficit_m=route.max_deficit_m if route.fed else None,
        max_deficit_error_m=route.max_deficit_error_m,
        inversion_far_zone=far_zone,
        inversion_near_zone=near_zone,
        inversion_m=None if route.inversion is None else route.inversion_m,
        undecided_inversion_far_zone=undecided_far_zone,
        undecided_inversion_near_zone=undecided_near_zone,
        undecided_inversion_m=(
            None if route.undecided_inversion is None else route.undecided_inversion_m
        ),
    )


def _risers_of(number: int, record: AnalysisRecord, context: ToolContext) -> SelectedRisers:
    """Return the selected zones with a riser, if they are zones of this analysis."""
    risers = context.risers
    if risers is None or not risers.zones:
        raise ToolRefusedError(
            "no zones with a riser are selected, and there is no default; the engineer selects "
            "them in the Feeding zones panel"
        )
    if record != risers.analysis:
        raise ToolRefusedError(
            f"the zones with a riser were not selected for analysis {number}, where the same "
            "numbers can mean other zones; the engineer selects them again"
        )
    return risers


def _routes(result: FeedingZoneAnalysis, risers: SelectedRisers) -> FeedingAnalysis:
    if not math.isclose(result.min_prominence_m, risers.min_prominence_m):
        raise ToolRefusedError(
            "the zones with a riser were selected with another hot spot threshold, where the same "
            "numbers can mean other zones; the engineer selects them again"
        )
    return feeding_routes(result.hot_spots, risers.zones)


def _feeding_routes(inputs: AnalysisInput, context: ToolContext) -> ToolResult[FeedingRoutes]:
    _model_reference(context)
    # The model first: selecting zones of an analysis that is refused would be useless work.
    number, record = _analysis_of_the_model(inputs, context)
    risers = _risers_of(number, record, context)  # before the slow part
    _, _, result, shortfall_m, warnings = _hot_spots(inputs, context)
    feeding = _routes(result, risers)
    numbers = {(neck.zone_a, neck.zone_b): i for i, neck in enumerate(result.necks, 1)}
    return ToolResult(
        output=FeedingRoutes(
            analysis_number=number,
            spacing_m=record.spacing_m,
            method=FEEDING_METHOD,
            method_version=FEEDING_METHOD_VERSION,
            hot_spot_method=HOT_SPOT_METHOD,
            hot_spot_method_version=HOT_SPOT_METHOD_VERSION,
            min_prominence_m=result.min_prominence_m,
            max_radius_shortfall_m=shortfall_m,
            riser_zones=feeding.riser_zones,
            inversion_tolerance_m=feeding.inversion_tolerance_m,
            routes=tuple(_route_output(route, numbers) for route in feeding.routes),
        ),
        warnings=(*map(logged_warning, feeding.warnings), *warnings),  # the stored ones last
        origins={**_argument_origins(inputs), "/riser_zones": "entered"},
    )


FEEDING_ROUTES: Final = Tool(
    name="feeding_routes",
    version="1",
    description=(
        "For every feeding zone without a riser: the route through the necks to a zone with a "
        "riser, and the Heuvers check, which compares the radii along it. The engineer selects "
        "the zones with a riser in the program; ask for it when none are selected. It compares "
        "geometry only and gives no freezing order in time and no prediction of shrinkage. "
        f"{_GEOMETRIC_METHOD}"
    ),
    input_model=AnalysisInput,
    output_model=FeedingRoutes,
    function=_feeding_routes,
    side_effects=False,
)


# --- Grid check ----------------------------------------------------------------------------


_COARSE: Final = "on the grid with the spacing of the analysis"
_FINE: Final = "on the grid with half that spacing"
_CHANGE: Final = (
    "The value on the finer grid minus the other one, 0 when they differ by no more than the "
    "rounding error."
)
_CONFIRMED: Final = (
    "Whether the change is small enough that both grids can be right. True is no proof: both can "
    "be wrong in the same way. Null when no bound is known."
)


class CheckedModulus(ToolOutput):
    coarse_modulus_m: Meters | None = Field(description=f"Modulus {_COARSE}.")
    fine_modulus_m: Meters | None = Field(description=f"Modulus {_FINE}.")
    modulus_change_m: Meters | None = Field(description=_CHANGE)


class CheckedZone(CheckedModulus):
    zone: Count = Field(description="Label of the zone in the analysis.")
    coarse_inscribed_radius_m: Meters = Field(description=f"Radius at the hot spot {_COARSE}.")
    fine_inscribed_radius_m: Meters = Field(description=f"Radius at the hot spot {_FINE}.")
    inscribed_radius_change_m: Meters | None = Field(description=_CHANGE)
    hot_spot_shift_m: Meters = Field(
        description="Distance between the positions of the hot spot on the two grids."
    )
    is_position_confirmed: bool = Field(description=_CONFIRMED)


class CoarseOnlyHotSpot(ToolOutput):
    zone: Count = Field(description="Label of the hot spot and its zone in the analysis.")
    position_m: Point
    coarse_inscribed_radius_m: Meters


class FineOnlyHotSpot(ToolOutput):
    position_m: Point
    fine_inscribed_radius_m: Meters


class CheckedNeck(ToolOutput):
    zone_a: Count
    zone_b: Count
    coarse_neck_radius_m: Meters | None = Field(
        description=f"Radius of the neck {_COARSE}; null when the zones do not touch there."
    )
    fine_neck_radius_m: Meters | None = Field(
        description=f"Radius of the neck {_FINE}; null when the zones do not touch there."
    )
    neck_radius_change_m: Meters | None = Field(description=_CHANGE)
    coarse_is_metal_certain: bool = Field(
        description=f"Whether metal between the two zones is certain {_COARSE}. False when they "
        "do not touch, when the neck is so narrow that it can be a gap, or when no bound for its "
        "radius is known."
    )
    fine_is_metal_certain: bool = Field(description=f"The same {_FINE}.")
    is_widest_way_confirmed: bool | None = Field(
        description="Whether both grids join the two zones, directly or through other zones, and "
        "the widest way between them changes so little that both can be right. It says nothing "
        "about this neck itself. True is no proof. Null when no bound is known."
    )


class CheckedRoute(ToolOutput):
    zone: Count = Field(description="A zone without a riser.")
    coarse_is_connected_to_riser: bool
    fine_is_connected_to_riser: bool
    coarse_is_metal_certain: bool | None = Field(
        description=f"Whether metal is certain at every neck of the route {_COARSE}. False when "
        "one is so narrow that it can be a gap, or when no bound is known. Null without a route."
    )
    fine_is_metal_certain: bool | None = Field(description=f"The same {_FINE}.")
    is_same_route: bool | None = Field(
        description="Whether both routes pass the same zones. Null unless both grids have one."
    )
    coarse_max_deficit_m: Meters | None = Field(
        description=f"Largest deficit of the route {_COARSE}; null without a route."
    )
    fine_max_deficit_m: Meters | None = Field(
        description=f"Largest deficit of the route {_FINE}; null without a route."
    )
    max_deficit_change_m: Meters | None = Field(description=_CHANGE)
    do_grids_agree: bool | None = Field(
        description="Whether both grids join the zone to a riser and the change of the deficit is "
        "small enough that both can be right. True is no proof. Null when neither grid joins the "
        "zone to a riser, or when no bound is known."
    )


class GridCheck(ToolOutput):
    analysis_number: Count
    coarse_spacing_m: Point = Field(description="Voxel edge lengths of the analysis.")
    fine_spacing_m: Point = Field(description="Half of them, up to rounding to whole voxels.")
    coarse_inside_voxels: Count = Field(description="Voxels inside the casting.")
    fine_inside_voxels: Count
    hot_spot_method: str
    hot_spot_method_version: str
    casting: CheckedModulus = Field(description="The whole casting.")
    coarse_hot_spot_count: Count
    fine_hot_spot_count: Count
    hot_spot_count_change: Count = Field(description=_CHANGE)
    matched_zones: tuple[CheckedZone, ...] = Field(
        description="Only the zones that both grids have."
    )
    coarse_only_hot_spots: tuple[CoarseOnlyHotSpot, ...] = Field(
        description="Hot spots of the analysis that the finer grid does not have."
    )
    fine_only_hot_spots: tuple[FineOnlyHotSpot, ...] = Field(
        description="Hot spots that only the finer grid has. It also finds less prominent ones, "
        "since the threshold is one voxel diagonal."
    )
    checked_necks: tuple[CheckedNeck, ...]
    riser_zones: tuple[Count, ...] | None = Field(
        description="Zones with a riser, selected by the engineer. Null when none are selected "
        "for this analysis; then the feeding routes are not checked."
    )
    checked_routes: tuple[CheckedRoute, ...] | None = Field(
        description="Only the zones without a riser that both grids have. Null when the routes "
        "were not checked; a warning says why, unless no zones with a riser are selected."
    )


def _modulus_change_m(coarse_m: float | None, fine_m: float | None) -> float | None:
    if coarse_m is None or fine_m is None:
        return None
    return 0.0 if math.isclose(coarse_m, fine_m, rel_tol=ZERO_ERROR_RTOL) else fine_m - coarse_m


def _length_change_m(change_m: float | None, check: HotSpotConvergence) -> float | None:
    """Return the change of a radius or deficit, 0 within the rounding errors of the fields."""
    if change_m is None:
        return None
    # A deficit is a difference of two radii, so each field counts twice.
    rounding_m = 2 * sum(
        one.max_distance_m * one.field.rounding_rtol(one.max_distance_m)
        for one in (check.study.coarse, check.study.fine)
    )
    return 0.0 if abs(change_m) <= rounding_m else change_m


_CHECK_IN_PROGRAM: Final = (
    "the engineer can run the check in the Feeding zones panel of the program"
)
_TOO_MANY_CELLS: Final = (
    "too many for the program; run the analysis with a larger voxel spacing first"
)


def _check_size(grid: VoxelGrid, max_voxels: int) -> None:
    """Refuse a check that is too large for the application, before any slow step.

    All voxels count, not only those inside the casting: the time and the memory of a sparse
    casting go with the box around it, and a thin wall can have many more voxels inside on the
    finer grid than on the other one.
    """
    estimate = round(math.prod(grid.shape) * REFINEMENT_FACTOR**3)
    size = f"the grid with half the voxel spacing would have about {estimate} voxels"
    if estimate > MAX_CELLS:  # the panel of the program has this limit as well
        raise ToolRefusedError(f"{size}, and more than {MAX_CELLS} are {_TOO_MANY_CELLS}")
    if estimate > max_voxels:
        raise ToolRefusedError(
            f"{size}, and at most {max_voxels} are allowed from here; {_CHECK_IN_PROGRAM}"
        )


def _other_values_warnings(
    record: AnalysisRecord,
    stored: HotSpotAnalysis,
    checked: HotSpotAnalysis,
    modulus: RegionModulus,
    advice: str,
) -> tuple[LoggedWarning, ...]:
    """Find a check that does not repeat the stored analysis, e.g. one of an older version."""

    def is_same(first: float | None, second: float | None) -> bool:
        if first is None or second is None:
            return first is second
        return math.isclose(first, second)

    pairs = zip(stored.hot_spots, checked.hot_spots, strict=False)
    if (
        len(stored.hot_spots) == len(checked.hot_spots)
        and all(is_same(a.inscribed_radius_m, b.inscribed_radius_m) for a, b in pairs)
        and (record.modulus is None or is_same(record.modulus.modulus_m, modulus.modulus_m))
    ):
        return ()
    return (
        LoggedWarning(
            code=OTHER_VALUES_CODE,
            message=(
                "the grid check does not get the values of the stored analysis at the same voxel "
                f"spacing, so its zones can have other numbers; {advice}"
            ),
        ),
    )


def _on_fine_grid(warning: RuleWarning) -> LoggedWarning:
    """Return a warning about the finer grid, whose zones have numbers of their own."""
    logged = logged_warning(warning)
    message = (
        f"on the grid with half the voxel spacing, with its own zone numbers: {logged.message}"
    )
    return logged.model_copy(update={"message": message})


def _checked_zones(
    check: HotSpotConvergence,
    coarse_moduli: tuple[RegionModulus, ...],
    fine_moduli: tuple[RegionModulus, ...],
) -> tuple[CheckedZone, ...]:
    zones = []
    for match in check.comparison.matches:
        coarse = coarse_moduli[match.coarse_zone - 1].modulus_m
        fine = fine_moduli[match.fine_zone - 1].modulus_m
        zones.append(
            CheckedZone(
                zone=match.coarse_zone,
                coarse_modulus_m=coarse,
                fine_modulus_m=fine,
                modulus_change_m=_modulus_change_m(coarse, fine),
                coarse_inscribed_radius_m=match.coarse_inscribed_radius_m,
                fine_inscribed_radius_m=match.fine_inscribed_radius_m,
                inscribed_radius_change_m=_length_change_m(match.radius_change_m, check),
                hot_spot_shift_m=match.shift_m,
                is_position_confirmed=match.position_converged,
            )
        )
    return tuple(zones)


def _checked_necks(check: HotSpotConvergence) -> tuple[CheckedNeck, ...]:
    def is_certain(analysis: HotSpotAnalysis, zones: tuple[int, int]) -> bool:
        return any(
            {one.zone_a, one.zone_b} == set(zones) and one.connection_shown is True
            for one in analysis.connections
        )

    return tuple(
        CheckedNeck(
            zone_a=neck.coarse_zones[0],
            zone_b=neck.coarse_zones[1],
            coarse_neck_radius_m=neck.coarse_radius_m,
            fine_neck_radius_m=neck.fine_radius_m,
            neck_radius_change_m=_length_change_m(neck.radius_change_m, check),
            coarse_is_metal_certain=is_certain(check.coarse, neck.coarse_zones),
            fine_is_metal_certain=is_certain(check.fine, neck.fine_zones),
            is_widest_way_confirmed=neck.converged,
        )
        for neck in check.comparison.necks
    )


def _is_metal_certain(route: FeedingRoute) -> bool | None:
    """Return whether every neck of a route is certain to be metal, ``None`` without a route."""
    return all(neck.connection_shown is True for neck in route.necks) if route.fed else None


def _inversion_warnings(comparison: FeedingRouteComparison) -> tuple[LoggedWarning, ...]:
    """Return the warnings of the routes on which only the finer grid decides about an inversion.

    A thicker zone behind a thinner one needs more than padding of the necks. The comparison of
    the deficits does not look at that.
    """

    def state(route: FeedingRoute) -> tuple[bool, bool]:
        return route.inversion is not None, route.undecided_inversion is not None

    return tuple(
        _on_fine_grid(warning)
        for route in comparison.routes
        if state(route.coarse) != state(route.fine)
        for warning in route.fine.warnings
    )


def _checked_routes(
    comparison: FeedingRouteComparison, check: HotSpotConvergence
) -> tuple[CheckedRoute, ...] | None:
    if comparison.not_compared is not None:
        return None
    return tuple(
        CheckedRoute(
            zone=route.coarse.zone,
            coarse_is_connected_to_riser=route.coarse.fed,
            fine_is_connected_to_riser=route.fine.fed,
            coarse_is_metal_certain=_is_metal_certain(route.coarse),
            fine_is_metal_certain=_is_metal_certain(route.fine),
            is_same_route=route.same_route if route.coarse.fed and route.fine.fed else None,
            coarse_max_deficit_m=route.coarse.max_deficit_m if route.coarse.fed else None,
            fine_max_deficit_m=route.fine.max_deficit_m if route.fine.fed else None,
            max_deficit_change_m=_length_change_m(route.deficit_change_m, check),
            do_grids_agree=route.agrees if route.coarse.fed or route.fine.fed else None,
        )
        for route in comparison.routes
    )


def _zone_moduli(
    hot_spots: HotSpotAnalysis, mesh: SurfaceMesh, reference_volume_m3: float | None
) -> tuple[RegionModulus, ...]:
    """The zone moduli, with the same modulus for a riser in their warnings about unresolved walls
    as ``mrf hot-spots``. The warning about thick parts is not among them."""
    parts = attribute_zones_and_blocks(hot_spots, mesh)
    moduli = zone_moduli(
        hot_spots,
        mesh,
        reference_volume_m3=reference_volume_m3,
        attribution=parts.zone_surface,
        volumes=parts.zone_volumes,
    )
    return with_riser_moduli(hot_spots, moduli, block_moduli(hot_spots, mesh, parts))


def _grid_check(inputs: AnalysisInput, context: ToolContext) -> ToolResult[GridCheck]:
    _model_reference(context)
    limit = context.max_grid_check_voxels
    if limit is None:
        raise ToolRefusedError(f"no grid check is allowed from here; {_CHECK_IN_PROGRAM}")
    number, record, result, _, stored_warnings = _hot_spots(
        inputs, context, lambda grid: _check_size(grid, limit)
    )
    feeding: FeedingAnalysis | None = None
    own_warnings: list[LoggedWarning] = []
    if context.risers is not None and context.risers.zones:
        try:
            feeding = _routes(result, _risers_of(number, record, context))
        except ToolRefusedError as exc:
            text = f"the feeding routes were not checked: {exc}"
            own_warnings.append(LoggedWarning(code=ROUTES_NOT_CHECKED_CODE, message=text))

    mesh = context.imported.mesh
    try:
        check = hot_spot_convergence(
            mesh, record.spacing_m, check_cancelled=context.raise_if_cancelled
        )
    except CellLimitError:
        raise ToolRefusedError(
            f"the voxels of the grid with half the voxel spacing are {_TOO_MANY_CELLS}"
        ) from None
    context.raise_if_cancelled()
    volume_m3 = result.reference_volume_m3
    coarse, fine = (
        casting_modulus(one.grid, mesh, reference_volume_m3=volume_m3)
        for one in (check.study.coarse, check.study.fine)
    )
    context.raise_if_cancelled()
    coarse_moduli, fine_moduli = (
        _zone_moduli(one, mesh, volume_m3) for one in (check.coarse, check.fine)
    )
    routes = None if feeding is None else compare_feeding_routes(feeding, check.comparison)

    of_fine = [*check.study.fine.warnings, *check.fine.warnings]
    own_warnings += _other_values_warnings(
        record,
        result.hot_spots,
        check.coarse,
        coarse,
        _stored_values_advice(number, record, context),
    )
    new = [
        *own_warnings,
        *(
            _on_fine_grid(one) if any(one is other for other in of_fine) else logged_warning(one)
            for one in check.warnings
        ),
        *map(logged_warning, coarse.warnings),
        *(logged_warning(one) for zone in coarse_moduli for one in zone.warnings),
        *map(_on_fine_grid, fine.warnings),
        *(_on_fine_grid(one) for zone in fine_moduli for one in zone.warnings),
        *map(logged_warning, () if feeding is None else feeding.warnings),
        *map(logged_warning, () if routes is None else routes.warnings),
        *(() if routes is None else _inversion_warnings(routes)),
    ]
    # The stored ones last, without those that the check gives again: the same text once. The bodies
    # in the grids were checked again here, so the warning that a check was added is not needed. A
    # new check of the wall given for the analysis or of the automatic spacing would need it
    # (GRID_CHECKS_VERSION).
    new += [
        one
        for one in stored_warnings
        if one.code != FEWER_GRID_CHECKS_CODE
        and one.model_copy(update={"from_project": False}) not in new
    ]
    comparison = check.comparison
    coarse_count, fine_count = len(check.coarse.hot_spots), len(check.fine.hot_spots)
    return ToolResult(
        output=GridCheck(
            analysis_number=number,
            coarse_spacing_m=check.study.coarse.grid.spacing_m,
            fine_spacing_m=check.study.fine.grid.spacing_m,
            coarse_inside_voxels=check.study.coarse.grid.inside_count,
            fine_inside_voxels=check.study.fine.grid.inside_count,
            hot_spot_method=HOT_SPOT_METHOD,
            hot_spot_method_version=HOT_SPOT_METHOD_VERSION,
            casting=CheckedModulus(
                coarse_modulus_m=coarse.modulus_m,
                fine_modulus_m=fine.modulus_m,
                modulus_change_m=_modulus_change_m(coarse.modulus_m, fine.modulus_m),
            ),
            coarse_hot_spot_count=coarse_count,
            fine_hot_spot_count=fine_count,
            hot_spot_count_change=fine_count - coarse_count,
            matched_zones=_checked_zones(check, coarse_moduli, fine_moduli),
            coarse_only_hot_spots=tuple(
                CoarseOnlyHotSpot(
                    zone=spot.zone,
                    position_m=spot.position_m,
                    coarse_inscribed_radius_m=spot.inscribed_radius_m,
                )
                for spot in comparison.unmatched_coarse
            ),
            fine_only_hot_spots=tuple(
                FineOnlyHotSpot(
                    position_m=spot.position_m, fine_inscribed_radius_m=spot.inscribed_radius_m
                )
                for spot in comparison.unmatched_fine
            ),
            checked_necks=_checked_necks(check),
            riser_zones=None if feeding is None else feeding.riser_zones,
            checked_routes=None if routes is None else _checked_routes(routes, check),
        ),
        warnings=tuple(dict.fromkeys(new)),
        origins={
            **_argument_origins(inputs),
            **({} if feeding is None else {"/riser_zones": "entered"}),
        },
    )


GRID_CHECK: Final = Tool(
    name="grid_check",
    version="1",
    description=(
        "Repeats a stored analysis with half its voxel spacing and gives the moduli, the hot "
        "spots, the necks and, when zones with a riser are selected, the feeding routes on both "
        "grids, each with its change. It is slow, so call it only when the engineer asks how "
        "accurate the values are, how much they depend on the grid, or for a finer grid. The "
        "change shows how much a value depends on the grid, not its error against the real "
        "casting, and no change is no proof. A large model is refused; the engineer then runs the "
        f"check in the program. {_GEOMETRIC_METHOD}"
    ),
    input_model=AnalysisInput,
    output_model=GridCheck,
    function=_grid_check,
    side_effects=False,
)


# --- Mass ----------------------------------------------------------------------------------

_NO_VOLUME_REASONS: Final = {
    ImportWarningCode.NOT_WATERTIGHT: (
        "the surface is open or has edges that more than two triangles share"
    ),
    ImportWarningCode.INCONSISTENT_WINDING: (
        "neighboring triangles of the surface have opposite orientation"
    ),
    ImportWarningCode.INVERTED: "normals of the surface point inwards",
    ImportWarningCode.OVERLAPPING_SHELLS: "bodies overlap or lie inside one another",
    ImportWarningCode.SELF_CROSSING: "the surface of a body runs through itself",
}
"""Why a surface does not give the volume of the casting. The messages of the import are not
repeated: some of them hold the volume that is wrong."""


class CastingMass(ToolOutput):
    density_solid_kg_per_m3: KilogramsPerCubicMeter = Field(
        description="Density of the solid metal, as the engineer entered it."
    )
    density_solid_source_keys: SourceKeys = Field(
        description="Empty when the engineer gave no source."
    )
    casting_volume_m3: CubicMeters
    casting_mass_kg: Kilograms


def _entered_density(context: ToolContext) -> SourcedValue:
    alone = context.density_solid_kg_per_m3
    of_gating = None if context.gating is None else context.gating.inputs.density_solid_kg_per_m3
    if alone is not None and of_gating is not None and alone.value != of_gating.value:
        raise ToolRefusedError(
            "the program holds two densities of the solid metal, one of them with the gating "
            "inputs; the engineer has to say in the program which one is right"
        )
    entered = [density for density in (alone, of_gating) if density is not None]
    if not entered:
        raise ToolRefusedError(
            "the density of the solid metal is not entered; the engineer can enter it with its "
            "source in the gating inputs of the program. A density from the conversation cannot "
            "be used"
        )
    try:
        checked = [
            check_source_keys(density.source_keys, parameter=DENSITY_SOLID_QUANTITY)
            for density in entered
        ]
    except (TypeError, ValueError):
        # Its message can hold a text that the engineer entered.
        raise ToolRefusedError(
            "a source key of the density of the solid metal cannot be used; check it in the program"
        ) from None
    # The same value can have a source in one place only.
    keys = dict.fromkeys(key for keys in checked for key in keys)
    return SourcedValue(entered[0].value, tuple(keys))


def _casting_mass(_inputs: NoInput, context: ToolContext) -> ToolResult[CastingMass]:
    _model_reference(context)
    density = _entered_density(context)
    imported = context.imported
    no_volume = "the surface does not give the volume of the casting, so there is no mass"
    found = {
        warning.code
        for warning in imported.warnings
        if warning.code in VOLUME_UNRELIABLE_CODES
        or warning.code is ImportWarningCode.NOT_WATERTIGHT
    }
    if found:
        reasons = "; ".join(reason for code, reason in _NO_VOLUME_REASONS.items() if code in found)
        raise ToolRefusedError(f"{no_volume}: {reasons}. Repair the model in CAD first")
    try:
        # Without risers and gating: the other results of the balance are not those of the pour.
        masses = mass_balance(
            imported.mesh,
            density_solid_kg_per_m3=density.value,
            riser_volumes_m3=(),
            gating_mass_kg=0.0,
        ).value
    except (TypeError, ValueError):
        # Its message can hold the wrong volume.
        raise ToolRefusedError(
            "no mass can be calculated from this surface and this density; check both in the "
            "program"
        ) from None
    missing = missing_source_warning(quantity=DENSITY_SOLID_QUANTITY, value=density.value)
    return ToolResult(
        output=CastingMass(
            density_solid_kg_per_m3=masses.density_solid_kg_per_m3,
            density_solid_source_keys=_keys(density.source_keys),
            casting_volume_m3=masses.casting_volume_m3,
            casting_mass_kg=masses.casting_mass_kg,
        ),
        warnings=_warnings(imported.warnings, () if density.source_keys else (missing,)),
        source_keys=density.source_keys,
        origins={"/density_solid_kg_per_m3": "entered"},
    )


CASTING_MASS: Final = Tool(
    name="casting_mass",
    version="1",
    description=(
        "Mass of the casting: the volume of the model as imported times the density of the solid "
        "metal that the engineer entered in the program. It takes no numbers from the caller: a "
        "density in the conversation cannot be used, so ask the engineer to enter it. The whole "
        "model counts, also risers or gating in it. It gives neither the poured mass nor the "
        "yield; the gating calculation does."
    ),
    input_model=NoInput,
    output_model=CastingMass,
    function=_casting_mass,
    side_effects=False,
)


# --- Gating --------------------------------------------------------------------------------


class EnteredIngate(ToolOutput):
    point_m: Point
    area_m2: SquareMeters | None


class PourTimeChart(ToolOutput):
    mass_kg: tuple[Kilograms, ...]
    pour_time_s: tuple[Seconds, ...]


class EnteredGatingInputs(ToolOutput):
    """The inputs the engineer entered.

    Empty source keys mean that the engineer gave no source for the value. They are also empty
    when there is no such value, and for a pour time entered by hand, which needs no source.
    """

    gate_level_m: Meters
    metal_level_m: Meters
    density_liquid_kg_per_m3: KilogramsPerCubicMeter
    density_liquid_source_keys: SourceKeys
    density_solid_kg_per_m3: KilogramsPerCubicMeter
    density_solid_source_keys: SourceKeys
    gating_mass_kg: Kilograms
    loss_coefficient: Ratio
    loss_coefficient_source_keys: SourceKeys
    loss_coefficient_min: Ratio | None
    loss_coefficient_max: Ratio | None
    loss_coefficient_head_method: EffectiveHeadMethod | None
    gravity_m_per_s2: MetersPerSecondSquared
    gravity_source_keys: SourceKeys
    mold_class: MoldClass
    pour_time_coefficient_s_per_sqrt_kg: SecondsPerSqrtKilogram | None
    pour_time_chart: PourTimeChart | None
    pour_time_mass_basis: MassBasis | None
    pour_time_source_keys: SourceKeys
    manual_pour_time_s: Seconds | None
    gating_ratio: tuple[Ratio, Ratio, Ratio] = Field(
        description="Sprue bottom : runner : all ingates together."
    )
    system_type: SystemType
    gating_ratio_source_keys: SourceKeys
    velocity_limit_m_per_s: MetersPerSecond
    velocity_limit_source_keys: SourceKeys
    velocity_limit_verified: bool
    ingates: tuple[EnteredIngate, ...]
    riser_volumes_m3: tuple[CubicMeters, ...]
    flow_split: tuple[Ratio, ...] | None
    filter_count: Count | None
    filter_capacity_kg_per_m2: KilogramsPerSquareMeter | None
    filter_capacity_source_keys: SourceKeys
    filter_to_choke_ratio: Ratio | None
    filter_to_choke_ratio_source_keys: SourceKeys


_MEAN: Final = "Mean over the pour; the peak is higher by peak_to_mean_flow_ratio."


class IngateOutput(ToolOutput):
    given_point_m: Point
    snapped_point_m: Point
    snap_distance_m: Meters = Field(
        description=(
            "How far the entered point was moved to the surface of the casting. No warning is "
            "given for a large distance."
        )
    )
    level_above_gate_m: Meters
    left_out: bool = Field(description="Whether no metal flows through this ingate.")
    area_m2: SquareMeters | None = Field(
        description=(
            "Area used for the velocity: as entered, else by the gating ratio. Null when the "
            "ingate is left out or there is no sizing."
        )
    )
    flow_m3_per_s: CubicMetersPerSecond | None = Field(description=_MEAN)
    velocity_m_per_s: MetersPerSecond | None = Field(description=_MEAN)
    exceeds_velocity_limit: bool | None


class FilterOutput(ToolOutput):
    from_capacity_m2: SquareMeters | None
    from_choke_m2: SquareMeters | None
    required_m2: SquareMeters = Field(description="Face area of each filter.")
    governing: str


_BY_RATIO: Final = (
    "By the gating ratio, also when areas were entered. The areas used for the velocities are in "
    "the list of ingates."
)


class GatingSizingOutput(ToolOutput):
    pour_time_s: Seconds
    choke_area_m2: SquareMeters
    literature_choke_area_m2: SquareMeters = Field(description="For comparison only.")
    choke_to_literature_choke_ratio: Ratio
    choke_element: str
    sprue_bottom_m2: SquareMeters
    runner_m2: SquareMeters
    ingate_total_m2: SquareMeters = Field(description=_BY_RATIO)
    ingate_areas_m2: tuple[SquareMeters, ...] = Field(description=_BY_RATIO)
    flow_m3_per_s: CubicMetersPerSecond = Field(description=_MEAN)
    filter_areas: FilterOutput | None


class GatingOutput(ToolOutput):
    """The gating calculation, without the fill volume profile behind the effective head."""

    entered: EnteredGatingInputs
    mold_top: Direction
    casting_height_m: Meters
    casting_height_above_gate_m: Meters
    unclamped_height_above_gate_m: Meters
    bottom_level_m: Meters
    top_level_m: Meters
    reference_level_m: Meters
    metal_level_m: Meters
    head_m: Meters
    effective_head_m: Meters
    filled_volume_fraction: Ratio
    level_reached_above_gate_m: Meters
    peak_to_mean_flow_ratio: Ratio
    literature_effective_head_m: Meters = Field(description="For comparison only.")
    casting_volume_m3: CubicMeters
    casting_mass_kg: Kilograms
    riser_masses_kg: tuple[Kilograms, ...]
    gating_mass_kg: Kilograms
    gross_poured_mass_kg: Kilograms
    yield_fraction: Ratio
    pour_time_method: str
    ingates: tuple[IngateOutput, ...]
    sizing: GatingSizingOutput | None = Field(
        description="Null when the pour time chart does not cover the mass."
    )


def _point(values: Iterable[float]) -> tuple[float, float, float]:
    # The calculation also takes a list or an array.
    x, y, z = map(float, values)
    return x, y, z


def _entered(inputs: GatingInputs) -> EnteredGatingInputs:
    mu, pour_time, limit = inputs.loss_coefficient, inputs.pour_time, inputs.velocity_limit
    filters = inputs.filters
    capacity = None if filters is None else filters.capacity_kg_per_m2
    choke_ratio = None if filters is None else filters.filter_to_choke_ratio
    coefficient = chart = basis = manual = None
    pour_time_keys: SourceKeys = ()
    match pour_time:
        case SqrtMassPourTime():
            coefficient = pour_time.coefficient_s_per_sqrt_kg.value
            pour_time_keys = _keys(pour_time.coefficient_s_per_sqrt_kg.source_keys)
            basis = str(pour_time.mass_basis)
        case ChartPourTime():
            chart = PourTimeChart(mass_kg=pour_time.chart.x, pour_time_s=pour_time.chart.y)
            pour_time_keys = _keys(pour_time.source_keys)
            basis = str(pour_time.mass_basis)
        case ManualPourTime():
            manual = pour_time.pour_time_s
    if mu.valid_range is not None and mu.valid_range.unit != "1":
        raise ValueError(f"the range of the loss coefficient has the unit {mu.valid_range.unit!r}")
    sprue_bottom, runner, ingate = inputs.gating_ratio.ratio
    return EnteredGatingInputs(
        gate_level_m=inputs.gate_level_m,
        metal_level_m=inputs.metal_level_m,
        density_liquid_kg_per_m3=inputs.density_liquid_kg_per_m3.value,
        density_liquid_source_keys=_keys(inputs.density_liquid_kg_per_m3.source_keys),
        density_solid_kg_per_m3=inputs.density_solid_kg_per_m3.value,
        density_solid_source_keys=_keys(inputs.density_solid_kg_per_m3.source_keys),
        gating_mass_kg=inputs.gating_mass_kg,
        loss_coefficient=mu.value,
        loss_coefficient_source_keys=_keys(mu.source_keys),
        loss_coefficient_min=None if mu.valid_range is None else mu.valid_range.min,
        loss_coefficient_max=None if mu.valid_range is None else mu.valid_range.max,
        loss_coefficient_head_method=mu.effective_head_method,
        gravity_m_per_s2=inputs.gravity_m_per_s2.value,
        gravity_source_keys=_keys(inputs.gravity_m_per_s2.source_keys),
        mold_class=cast("MoldClass", str(inputs.mold_class)),
        pour_time_coefficient_s_per_sqrt_kg=coefficient,
        pour_time_chart=chart,
        pour_time_mass_basis=cast("MassBasis | None", basis),
        pour_time_source_keys=pour_time_keys,
        manual_pour_time_s=manual,
        gating_ratio=(sprue_bottom, runner, ingate),
        system_type=cast("SystemType", str(inputs.gating_ratio.system_type)),
        gating_ratio_source_keys=_keys(inputs.gating_ratio.source_keys),
        velocity_limit_m_per_s=limit.velocity_limit_m_per_s.value,
        velocity_limit_source_keys=_keys(limit.velocity_limit_m_per_s.source_keys),
        velocity_limit_verified=limit.verified,
        ingates=tuple(
            EnteredIngate(point_m=_point(ingate.point_m), area_m2=ingate.area_m2)
            for ingate in inputs.ingates
        ),
        riser_volumes_m3=tuple(inputs.riser_volumes_m3),
        flow_split=None if inputs.flow_split is None else tuple(inputs.flow_split),
        filter_count=None if filters is None else int(filters.count),
        filter_capacity_kg_per_m2=None if capacity is None else capacity.value,
        filter_capacity_source_keys=() if capacity is None else _keys(capacity.source_keys),
        filter_to_choke_ratio=None if choke_ratio is None else choke_ratio.value,
        filter_to_choke_ratio_source_keys=(
            () if choke_ratio is None else _keys(choke_ratio.source_keys)
        ),
    )


def _sizing_output(sizing: GatingSizing) -> GatingSizingOutput:
    areas, filters = sizing.areas, sizing.filters
    return GatingSizingOutput(
        pour_time_s=sizing.pour_time_s,
        choke_area_m2=sizing.choke_area_m2,
        literature_choke_area_m2=sizing.literature_choke_area_m2,
        choke_to_literature_choke_ratio=sizing.choke_to_literature_choke_ratio,
        choke_element=areas.choke.value,
        sprue_bottom_m2=areas.sprue_bottom_m2,
        runner_m2=areas.runner_m2,
        ingate_total_m2=areas.ingate_total_m2,
        ingate_areas_m2=areas.ingate_areas_m2,
        flow_m3_per_s=sizing.flow_m3_per_s,
        filter_areas=(
            None
            if filters is None
            else FilterOutput(
                from_capacity_m2=filters.from_capacity_m2,
                from_choke_m2=filters.from_choke_m2,
                required_m2=filters.required_m2,
                governing=filters.governing.value,
            )
        ),
    )


def _ingate_outputs(value: GatingCalculation) -> tuple[IngateOutput, ...]:
    return tuple(
        IngateOutput(
            given_point_m=placement.snapped.given_point_m,
            snapped_point_m=placement.snapped.snapped_point_m,
            snap_distance_m=placement.snapped.snap_distance_m,
            level_above_gate_m=placement.level_above_gate_m,
            left_out=placement.left_out,
            area_m2=None if flow is None else flow.area_m2,
            flow_m3_per_s=None if flow is None else flow.flow_m3_per_s,
            velocity_m_per_s=None if flow is None else flow.velocity_m_per_s,
            exceeds_velocity_limit=None if flow is None else flow.exceeds_limit,
        )
        for placement, flow in zip(value.ingates, value.ingate_flows, strict=True)
    )


def _gating_origins(value: GatingCalculation, inputs: GatingInputs) -> dict[str, NumberOrigin]:
    paths = ["/entered", "/mold_top", "/reference_level_m", "/metal_level_m", "/gating_mass_kg"]
    if value.sizing is not None and isinstance(inputs.pour_time, ManualPourTime):
        paths.append("/sizing/pour_time_s")
    for index, (ingate, flow) in enumerate(zip(inputs.ingates, value.ingate_flows, strict=True)):
        paths.append(f"/ingates/{index}/given_point_m")
        if ingate.area_m2 is not None and flow is not None:
            paths.append(f"/ingates/{index}/area_m2")
    return dict.fromkeys(paths, "entered")


def _gating_calculation(_inputs: NoInput, context: ToolContext) -> ToolResult[GatingOutput]:
    reference = _model_reference(context)
    if reference.mold_orientation is None:
        raise ToolRefusedError("the project has no mold top, which the levels are measured along")
    if context.gating is None:
        raise ToolRefusedError("no gating inputs were entered")
    inputs, up = context.gating.inputs, reference.mold_orientation.up
    entered_up = context.gating.mold_top.up
    if math.dist(entered_up, up) > UNIT_LENGTH_TOLERANCE:
        raise ToolRefusedError(
            f"the gating levels were entered for the mold top {entered_up}, but the mold top of "
            f"the project is {up}, where the same numbers mean other heights in the casting"
        )
    imported = context.imported
    result = calculate_gating(imported.mesh, up, inputs)
    value = result.value
    heights, head, masses = value.heights, value.fill_head, value.masses
    return ToolResult(
        output=GatingOutput(
            entered=_entered(inputs),
            mold_top=up,
            casting_height_m=heights.casting_height_m,
            casting_height_above_gate_m=heights.casting_height_above_gate_m,
            unclamped_height_above_gate_m=heights.unclamped_height_above_gate_m,
            bottom_level_m=heights.bottom_level_m,
            top_level_m=heights.top_level_m,
            reference_level_m=heights.reference_level_m,
            metal_level_m=value.metal_level_m,
            head_m=value.head_m,
            effective_head_m=head.effective_head_m,
            filled_volume_fraction=head.filled_volume_fraction,
            level_reached_above_gate_m=head.level_reached_above_gate_m,
            peak_to_mean_flow_ratio=head.peak_to_mean_flow_ratio,
            literature_effective_head_m=value.literature_effective_head_m,
            casting_volume_m3=masses.casting_volume_m3,
            casting_mass_kg=masses.casting_mass_kg,
            riser_masses_kg=masses.riser_masses_kg,
            gating_mass_kg=masses.gating_mass_kg,
            gross_poured_mass_kg=masses.gross_poured_mass_kg,
            yield_fraction=masses.yield_fraction,
            pour_time_method=value.pour_time_method.value,
            ingates=_ingate_outputs(value),
            sizing=None if value.sizing is None else _sizing_output(value.sizing),
        ),
        warnings=_warnings(imported.warnings, result.warnings),
        source_keys=result.source_keys,
        origins=_gating_origins(value, inputs),
    )


GATING_CALCULATION: Final = Tool(
    name="gating_calculation",
    version="1",
    description=(
        "Choke, element areas and ingate velocities of the gating system, from the inputs the "
        "engineer entered in the program. It takes no numbers from the caller: ask the engineer "
        "to change an input there. It is not a filling simulation and is not validated against "
        "measured pours. Nothing is stored in the project."
    ),
    input_model=NoInput,
    output_model=GatingOutput,
    function=_gating_calculation,
    side_effects=False,
)


def read_only_registry(log: CallLog | None = None) -> ToolRegistry:
    """Return a new registry with the read-only tools.

    With the ``log`` of the conversation, there is also the tool that compares results in it.
    """
    registry = ToolRegistry(
        [
            MODEL_SUMMARY,
            MODULUS_AND_HOT_SPOTS,
            FEEDING_ZONES,
            FEEDING_ROUTES,
            GRID_CHECK,
            CASTING_MASS,
            GATING_CALCULATION,
        ]
    )
    if log is not None:
        registry.register(comparison_tool(log))
    return registry
