"""The read-only tools: summary of the model, modulus, hot spots, feeding zones and gating.

Each tool calls one existing function of ``mrf-workflow`` or reads the open project. The
numbers are the ones of that function; nothing is rounded, converted or calculated here.
"""

from collections.abc import Iterable
from typing import Final, Literal

from pydantic import Field

from mrfoundry.analysis.gating_inputs import ReferenceLevelSource
from mrfoundry.assistant.call_log import LoggedWarning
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
from mrfoundry.assistant.tools import Tool, ToolContext, ToolRegistry, ToolResult
from mrfoundry.core.profile import EffectiveHeadMethod
from mrfoundry.core.validity import RuleWarning
from mrfoundry.geometry.surface_mesh import VOLUME_UNRELIABLE_CODES, ImportWarning
from mrfoundry.project import AnalysisRecord, AnalysisWarning, CastingModelRef
from mrfoundry.workflow import (
    ChartPourTime,
    FeedingZoneAnalysis,
    GatingCalculation,
    GatingInputs,
    GatingSizing,
    ManualPourTime,
    SqrtMassPourTime,
    analyze_hot_spots,
    calculate_gating,
    load_distance_field,
)

__all__ = [
    "FEEDING_ZONES",
    "GATING_CALCULATION",
    "MODEL_SUMMARY",
    "MODULUS_AND_HOT_SPOTS",
    "read_only_registry",
]

Point = tuple[Meters, Meters, Meters]
Direction = tuple[Ratio, Ratio, Ratio]


def _warnings(
    *groups: Iterable[ImportWarning | AnalysisWarning | RuleWarning],
) -> tuple[LoggedWarning, ...]:
    """The warnings of all steps in order; one that is equal in every field is given once."""
    return tuple(dict.fromkeys(logged_warning(item) for group in groups for item in group))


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
    surface_area_m2: SquareMeters
    volume_m3: CubicMeters | None = Field(
        description="Volume of the casting; null when the surface does not give a reliable one."
    )


def _model_reference(context: ToolContext) -> CastingModelRef:
    project = context.loaded.project
    if project.casting_model is None:
        raise ValueError(f"project {project.name!r} has no casting model")
    return project.casting_model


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
    plane, orientation = reference.parting_plane, reference.mold_orientation
    alloy = project.alloy_id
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
            surface_area_m2=mesh.area_m2,
            volume_m3=mesh.volume_m3 if reliable else None,
        ),
        warnings=_warnings(imported.warnings),
    )


MODEL_SUMMARY: Final = Tool(
    name="model_summary",
    version="1",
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
    min_prominence_m: Meters | None = Field(
        default=None,
        ge=0.0,
        description="Prominence a maximum needs to be a hot spot; null for one voxel diagonal.",
    )


class CastingModulus(ToolOutput):
    method: UntrustedText
    method_version: UntrustedText
    modulus_m: Meters | None = Field(description="Volume over cooling area; null if undefined.")
    volume_m3: CubicMeters
    cooling_area_m2: SquareMeters
    contact_area_m2: SquareMeters
    unattributed_area_m2: SquareMeters
    reference_volume_m3: CubicMeters | None


class HotSpotOutput(ToolOutput):
    zone: Count = Field(description="Label of the hot spot and of its feeding zone.")
    position_m: Point
    inscribed_radius_m: Meters
    prominence_m: Meters | None = Field(
        description="Null for the highest hot spot of a connected body."
    )


class ModulusAndHotSpots(ToolOutput):
    analysis_number: Count
    spacing_m: Point = Field(description="Voxel edge lengths along x, y and z.")
    thinnest_wall_m: Meters | None
    thinnest_wall_source: Literal["given", "estimated"] | None
    thinnest_wall_uncertainty_m: Meters | None
    voxels_across_thinnest_wall: Ratio | None
    min_voxels_across_wall: Ratio
    casting: CastingModulus | None = Field(
        description="Modulus of the whole casting; null in an old analysis without one."
    )
    min_prominence_m: Meters
    hot_spots: tuple[HotSpotOutput, ...]


class FeedingZoneOutput(ToolOutput):
    zone: Count
    position_m: Point = Field(description="Position of the hot spot of the zone.")
    inscribed_radius_m: Meters
    volume_m3: CubicMeters
    modulus_m: Meters | None = Field(description="Null when it is undefined; a warning says why.")
    cooling_area_m2: SquareMeters
    contact_area_m2: SquareMeters
    shape_factor: Ratio | None = Field(
        description="Inscribed radius over modulus, for comparison only, not a classification."
    )


class NeckOutput(ToolOutput):
    zone_a: Count
    zone_b: Count
    neck_radius_m: Meters


class FeedingZones(ToolOutput):
    analysis_number: Count
    spacing_m: Point
    min_prominence_m: Meters
    voxel_volume_m3: CubicMeters
    reference_volume_m3: CubicMeters | None
    zones: tuple[FeedingZoneOutput, ...]
    necks: tuple[NeckOutput, ...]


def _select_analysis(
    analyses: list[AnalysisRecord], requested: int | None
) -> tuple[int, AnalysisRecord]:
    if not analyses:
        raise ValueError("the project has no analysis")
    if requested is None:
        for number in range(len(analyses), 0, -1):
            if analyses[number - 1].results_file is not None:
                return number, analyses[number - 1]
        raise ValueError("no analysis of the project stored a distance field")
    if requested > len(analyses):
        raise ValueError(f"the project has no analysis {requested}, the last is {len(analyses)}")
    return requested, analyses[requested - 1]


def _hot_spots(
    inputs: AnalysisInput, context: ToolContext
) -> tuple[int, AnalysisRecord, FeedingZoneAnalysis, tuple[LoggedWarning, ...]]:
    number, record = _select_analysis(context.loaded.project.analyses, inputs.analysis_number)
    field = load_distance_field(context.loaded, record)
    imported = context.imported
    result = analyze_hot_spots(field, imported.mesh, min_prominence_m=inputs.min_prominence_m)
    warnings = _warnings(
        record.warnings,
        imported.warnings,
        result.warnings,
        *(zone.warnings for zone in result.zones),
    )
    return number, record, result, warnings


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
    number, record, result, warnings = _hot_spots(inputs, context)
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
            min_prominence_m=result.min_prominence_m,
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
        warnings=warnings,
    )


def _feeding_zones(inputs: AnalysisInput, context: ToolContext) -> ToolResult[FeedingZones]:
    number, record, result, warnings = _hot_spots(inputs, context)
    return ToolResult(
        output=FeedingZones(
            analysis_number=number,
            spacing_m=record.spacing_m,
            min_prominence_m=result.min_prominence_m,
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
                )
                for zone in result.zones
            ),
            necks=tuple(
                NeckOutput(zone_a=neck.zone_a, zone_b=neck.zone_b, neck_radius_m=neck.neck_radius_m)
                for neck in result.necks
            ),
        ),
        warnings=warnings,
    )


_GEOMETRIC_METHOD: Final = (
    "It uses a stored distance-field analysis and the geometric method: overheated corners, "
    "cores and chills are not modeled. Nothing is stored in the project."
)

MODULUS_AND_HOT_SPOTS: Final = Tool(
    name="modulus_and_hot_spots",
    version="1",
    description=f"Modulus of the whole casting and its hot spots. {_GEOMETRIC_METHOD}",
    input_model=AnalysisInput,
    output_model=ModulusAndHotSpots,
    function=_modulus_and_hot_spots,
    side_effects=False,
)

FEEDING_ZONES: Final = Tool(
    name="feeding_zones",
    version="1",
    description=(
        f"Feeding zones of the casting with their moduli, and the necks between them. "
        f"{_GEOMETRIC_METHOD}"
    ),
    input_model=AnalysisInput,
    output_model=FeedingZones,
    function=_feeding_zones,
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
    """The inputs the engineer entered. Empty source keys mean that no source was given."""

    gate_level_m: Meters
    metal_level_m: Meters
    density_liquid_kg_per_m3: KilogramsPerCubicMeter
    density_liquid_source_keys: tuple[str, ...]
    density_solid_kg_per_m3: KilogramsPerCubicMeter
    density_solid_source_keys: tuple[str, ...]
    gating_mass_kg: Kilograms
    loss_coefficient: Ratio
    loss_coefficient_source_keys: tuple[str, ...]
    loss_coefficient_min: Ratio | None
    loss_coefficient_max: Ratio | None
    loss_coefficient_head_method: EffectiveHeadMethod | None
    gravity_m_per_s2: MetersPerSecondSquared
    gravity_source_keys: tuple[str, ...]
    mold_class: str
    pour_time_coefficient_s_per_sqrt_kg: SecondsPerSqrtKilogram | None
    pour_time_chart: PourTimeChart | None
    pour_time_mass_basis: str | None
    pour_time_source_keys: tuple[str, ...]
    manual_pour_time_s: Seconds | None
    gating_ratio: tuple[Ratio, Ratio, Ratio] = Field(
        description="Sprue bottom : runner : all ingates together."
    )
    system_type: str
    gating_ratio_source_keys: tuple[str, ...]
    velocity_limit_m_per_s: MetersPerSecond
    velocity_limit_source_keys: tuple[str, ...]
    velocity_limit_verified: bool
    ingates: tuple[EnteredIngate, ...]
    riser_volumes_m3: tuple[CubicMeters, ...]
    flow_split: tuple[Ratio, ...] | None
    filter_count: Count | None
    filter_capacity_kg_per_m2: KilogramsPerSquareMeter | None
    filter_capacity_source_keys: tuple[str, ...]
    filter_to_choke_ratio: Ratio | None
    filter_to_choke_ratio_source_keys: tuple[str, ...]


class IngateOutput(ToolOutput):
    given_point_m: Point
    snapped_point_m: Point
    snap_distance_m: Meters
    level_above_gate_m: Meters
    left_out: bool = Field(description="Whether no metal flows through this ingate.")
    area_m2: SquareMeters | None
    flow_m3_per_s: CubicMetersPerSecond | None
    velocity_m_per_s: MetersPerSecond | None
    exceeds_velocity_limit: bool | None


class FilterOutput(ToolOutput):
    from_capacity_m2: SquareMeters | None
    from_choke_m2: SquareMeters | None
    required_m2: SquareMeters = Field(description="Face area of each filter.")
    governing: str


class GatingSizingOutput(ToolOutput):
    pour_time_s: Seconds
    choke_area_m2: SquareMeters
    literature_choke_area_m2: SquareMeters = Field(description="For comparison only.")
    choke_to_literature_choke_ratio: Ratio
    choke_element: str
    sprue_bottom_m2: SquareMeters
    runner_m2: SquareMeters
    ingate_total_m2: SquareMeters
    ingate_areas_m2: tuple[SquareMeters, ...]
    flow_m3_per_s: CubicMetersPerSecond
    filter_areas: FilterOutput | None


class GatingOutput(ToolOutput):
    entered: EnteredGatingInputs
    mold_top: Direction
    casting_height_m: Meters
    casting_height_above_gate_m: Meters
    unclamped_height_above_gate_m: Meters
    bottom_level_m: Meters
    top_level_m: Meters
    reference_level_m: Meters
    reference_level_source: ReferenceLevelSource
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


def _entered(inputs: GatingInputs) -> EnteredGatingInputs:
    mu, pour_time, limit = inputs.loss_coefficient, inputs.pour_time, inputs.velocity_limit
    filters = inputs.filters
    capacity = None if filters is None else filters.capacity_kg_per_m2
    choke_ratio = None if filters is None else filters.filter_to_choke_ratio
    coefficient = chart = basis = manual = None
    pour_time_keys: tuple[str, ...] = ()
    match pour_time:
        case SqrtMassPourTime():
            coefficient = pour_time.coefficient_s_per_sqrt_kg.value
            pour_time_keys = tuple(pour_time.coefficient_s_per_sqrt_kg.source_keys)
            basis = str(pour_time.mass_basis)
        case ChartPourTime():
            chart = PourTimeChart(mass_kg=pour_time.chart.x, pour_time_s=pour_time.chart.y)
            pour_time_keys = tuple(pour_time.source_keys)
            basis = str(pour_time.mass_basis)
        case ManualPourTime():
            manual = pour_time.pour_time_s
    sprue_bottom, runner, ingate = inputs.gating_ratio.ratio
    return EnteredGatingInputs(
        gate_level_m=inputs.gate_level_m,
        metal_level_m=inputs.metal_level_m,
        density_liquid_kg_per_m3=inputs.density_liquid_kg_per_m3.value,
        density_liquid_source_keys=tuple(inputs.density_liquid_kg_per_m3.source_keys),
        density_solid_kg_per_m3=inputs.density_solid_kg_per_m3.value,
        density_solid_source_keys=tuple(inputs.density_solid_kg_per_m3.source_keys),
        gating_mass_kg=inputs.gating_mass_kg,
        loss_coefficient=mu.value,
        loss_coefficient_source_keys=tuple(mu.source_keys),
        loss_coefficient_min=None if mu.valid_range is None else mu.valid_range.min,
        loss_coefficient_max=None if mu.valid_range is None else mu.valid_range.max,
        loss_coefficient_head_method=mu.effective_head_method,
        gravity_m_per_s2=inputs.gravity_m_per_s2.value,
        gravity_source_keys=tuple(inputs.gravity_m_per_s2.source_keys),
        mold_class=str(inputs.mold_class),
        pour_time_coefficient_s_per_sqrt_kg=coefficient,
        pour_time_chart=chart,
        pour_time_mass_basis=basis,
        pour_time_source_keys=pour_time_keys,
        manual_pour_time_s=manual,
        gating_ratio=(sprue_bottom, runner, ingate),
        system_type=str(inputs.gating_ratio.system_type),
        gating_ratio_source_keys=tuple(inputs.gating_ratio.source_keys),
        velocity_limit_m_per_s=limit.velocity_limit_m_per_s.value,
        velocity_limit_source_keys=tuple(limit.velocity_limit_m_per_s.source_keys),
        velocity_limit_verified=limit.verified,
        ingates=tuple(
            EnteredIngate(point_m=ingate.point_m, area_m2=ingate.area_m2)
            for ingate in inputs.ingates
        ),
        riser_volumes_m3=tuple(inputs.riser_volumes_m3),
        flow_split=None if inputs.flow_split is None else tuple(inputs.flow_split),
        filter_count=None if filters is None else filters.count,
        filter_capacity_kg_per_m2=None if capacity is None else capacity.value,
        filter_capacity_source_keys=() if capacity is None else tuple(capacity.source_keys),
        filter_to_choke_ratio=None if choke_ratio is None else choke_ratio.value,
        filter_to_choke_ratio_source_keys=(
            () if choke_ratio is None else tuple(choke_ratio.source_keys)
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


def _gating_calculation(_inputs: NoInput, context: ToolContext) -> ToolResult[GatingOutput]:
    reference = _model_reference(context)
    if reference.mold_orientation is None:
        raise ValueError("the project has no mold top, which the levels are measured along")
    if context.gating_inputs is None:
        raise ValueError("no gating inputs were entered")
    up = reference.mold_orientation.up
    imported = context.imported
    result = calculate_gating(imported.mesh, up, context.gating_inputs)
    value = result.value
    heights, head, masses = value.heights, value.fill_head, value.masses
    return ToolResult(
        output=GatingOutput(
            entered=_entered(context.gating_inputs),
            mold_top=up,
            casting_height_m=heights.casting_height_m,
            casting_height_above_gate_m=heights.casting_height_above_gate_m,
            unclamped_height_above_gate_m=heights.unclamped_height_above_gate_m,
            bottom_level_m=heights.bottom_level_m,
            top_level_m=heights.top_level_m,
            reference_level_m=heights.reference_level_m,
            reference_level_source=heights.reference_level_source,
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
    )


GATING_CALCULATION: Final = Tool(
    name="gating_calculation",
    version="1",
    description=(
        "Choke, element areas and ingate velocities of the gating system, from the inputs the "
        "engineer entered in the program. It takes no numbers from the caller: ask the engineer "
        "to change an input there. The model is not validated against measured pours. Nothing is "
        "stored in the project."
    ),
    input_model=NoInput,
    output_model=GatingOutput,
    function=_gating_calculation,
    side_effects=False,
)


def read_only_registry() -> ToolRegistry:
    """Return a new registry with the read-only tools."""
    return ToolRegistry([MODEL_SUMMARY, MODULUS_AND_HOT_SPOTS, FEEDING_ZONES, GATING_CALCULATION])
