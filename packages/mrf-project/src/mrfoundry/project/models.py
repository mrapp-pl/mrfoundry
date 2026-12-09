"""Pydantic models stored inside a ``.mrcast`` project file.

All quantities are SI. The imported casting model keeps a record of the length
unit it was drawn in and the scale that converts that unit to meters, so the
import can be reproduced. Timestamps are always passed in by the caller; nothing
in this package reads the clock.

Every analysis run on the project is recorded as an :class:`AnalysisRecord` in
``Project.analyses``. The records hold plain JSON values only: array results (such as a
distance field, written by ``mrfoundry.workflow``, or the voxel labels of the feeding zones,
written by :mod:`mrfoundry.project.feeding_zones`) are stored as separate files under
``results/``. This module does not import NumPy.

Since schema version 4 an analysis may carry a :class:`FeedingZonesRecord`: the hot spots,
feeding zones and necks found in its distance field (ADR 0011, proposed).

The casting model may carry a :class:`MoldOrientation`: the direction of the mold top
chosen by the technologist (workflow step 2, "Orientation"). It is ``None`` until one is
chosen, and in projects written before schema version 3.

It may also carry a :class:`PartingPlane` (workflow step 3, "Parting"): a flat plane
perpendicular to the mold-top direction, stored as its offset from the model origin along
that direction. A parting plane needs a mold orientation, because the offset is measured
along it.
"""

import math
from collections.abc import Mapping
from datetime import timedelta
from types import MappingProxyType
from typing import Annotated, Final, Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    field_validator,
    model_validator,
)

from mrfoundry.core.units import format_significant
from mrfoundry.project.errors import UnsafeArchiveError
from mrfoundry.project.paths import INPUT_DIR, RESULTS_DIR, validate_member_name

CURRENT_SCHEMA_VERSION = 4
"""Schema version written by this version of mrFOUNDRY."""

JsonScalar = str | int | float | bool | None
_PositiveLength = Annotated[float, Field(gt=0.0)]
_Duration = Annotated[float, Field(ge=0.0)]


class _FiniteFrozenModel(BaseModel):
    """Frozen model whose floats must be finite, so that it round-trips through JSON."""

    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)


def _file_under(value: str, directory: str, what: str) -> str:
    try:
        validate_member_name(value)
    except UnsafeArchiveError as exc:
        raise ValueError(str(exc)) from exc
    if value.endswith("/") or not value.startswith(directory):
        msg = f"{what} path must be a file under '{directory}', got {value!r}"
        raise ValueError(msg)
    return value


MoldUpAxis = Literal["+x", "-x", "+y", "-y", "+z", "-z"]
"""Axis-aligned mold-top directions, named by the model axis and its sense."""

Vector3 = tuple[float, float, float]

AXIS_DIRECTIONS: Final[Mapping[MoldUpAxis, Vector3]] = MappingProxyType(
    {
        "+x": (1.0, 0.0, 0.0),
        "-x": (-1.0, 0.0, 0.0),
        "+y": (0.0, 1.0, 0.0),
        "-y": (0.0, -1.0, 0.0),
        "+z": (0.0, 0.0, 1.0),
        "-z": (0.0, 0.0, -1.0),
    }
)
"""Unit vector of each axis-aligned mold-top direction, in model coordinates."""

UNIT_LENGTH_TOLERANCE: Final = 1e-9
"""Largest accepted difference between the length of a direction vector and 1.

A numerical tolerance for floating-point rounding, not a physical quantity."""


class MoldOrientation(_FiniteFrozenModel):
    """How the casting model sits in the mold: the direction of the mold top.

    ``up`` is a unit vector in the coordinates of the casting model that points to the
    mold top, that is against gravity while pouring. Any unit vector is accepted; the
    axis-aligned ones offered by the app are reported by :attr:`axis`.
    """

    up: Vector3 = Field(
        description="Unit vector in model coordinates pointing to the mold top (against gravity)."
    )

    @field_validator("up")
    @classmethod
    def _unit_vector(cls, value: Vector3) -> Vector3:
        length = math.hypot(*value)
        if length == 0.0:
            msg = "the mold-top direction must not be the zero vector"
            raise ValueError(msg)
        if abs(length - 1.0) > UNIT_LENGTH_TOLERANCE:
            shown = format_significant(length, 12)
            msg = f"the mold-top direction must be a unit vector, got length {shown}"
            raise ValueError(msg)
        return value

    @classmethod
    def from_axis(cls, axis: MoldUpAxis) -> "MoldOrientation":
        """Return the orientation whose mold top points along the model axis ``axis``."""
        return cls(up=AXIS_DIRECTIONS[axis])

    @property
    def axis(self) -> MoldUpAxis | None:
        """The axis-aligned direction equal to :attr:`up`, or ``None`` for any other."""
        for axis, direction in AXIS_DIRECTIONS.items():
            if self.up == direction:
                return axis
        return None


class PartingPlane(_FiniteFrozenModel):
    """A flat parting plane perpendicular to the mold-top direction (MVP: flat only).

    The plane holds the points ``p`` of the casting model, in model coordinates in meters
    (the original coordinates times ``scale_to_m``), for which ``dot(up, p) == offset_m``,
    where ``up`` is the unit vector of the casting model's :class:`MoldOrientation`. Its
    normal is therefore ``up``, and ``offset_m`` is its signed distance from the model
    origin along ``up``. The meaning of the offset depends on ``up``, so a parting plane
    only exists together with a mold orientation.
    """

    offset_m: float = Field(
        description=(
            "Signed distance in meters from the model origin to the plane, along the "
            "mold-top direction."
        )
    )


class CastingModelRef(_FiniteFrozenModel):
    """Reference to the imported casting model stored under ``input/``."""

    path: str = Field(description="Archive path of the model file, e.g. 'input/part.stl'.")
    original_units: str = Field(
        min_length=1, description="Length unit the model was drawn in, e.g. 'mm'."
    )
    scale_to_m: float = Field(
        gt=0.0, description="Factor that converts the original model units to meters."
    )
    mold_orientation: MoldOrientation | None = Field(
        default=None,
        description="Chosen direction of the mold top in model coordinates; None if not set.",
    )
    parting_plane: PartingPlane | None = Field(
        default=None,
        description=(
            "Chosen flat parting plane, perpendicular to the mold-top direction; None if "
            "not set. Requires mold_orientation."
        ),
    )

    @field_validator("path")
    @classmethod
    def _path_under_input(cls, value: str) -> str:
        return _file_under(value, INPUT_DIR, "casting model")

    @model_validator(mode="after")
    def _parting_plane_needs_orientation(self) -> "CastingModelRef":
        if self.parting_plane is not None and self.mold_orientation is None:
            msg = "a parting plane needs a mold orientation: its offset is measured along it"
            raise ValueError(msg)
        return self


class AnalysisInputRef(_FiniteFrozenModel):
    """The casting model an analysis ran on."""

    path: str = Field(description="Archive path of the model file, e.g. 'input/part.stl'.")
    sha256: str = Field(
        pattern=r"^[0-9a-f]{64}$", description="SHA-256 of the model file, hex-encoded."
    )
    source_unit: str = Field(min_length=1, description="Length unit the model was read in.")
    scale_to_m: float = Field(gt=0.0, description="Length of one source unit in meters.")

    @field_validator("path")
    @classmethod
    def _path_under_input(cls, value: str) -> str:
        return _file_under(value, INPUT_DIR, "analysis input model")


class AnalysisWarning(_FiniteFrozenModel):
    """A warning of an analysis (rule 11), with the values it refers to.

    An open end of the validity range is stored as ``None``.
    """

    code: str = Field(min_length=1, description="Machine-readable warning code.")
    message: str = Field(min_length=1, description="Human-readable explanation.")
    quantity: str | None = Field(default=None, description="Name of the checked quantity.")
    value: float | None = Field(default=None, description="Value of the quantity (SI).")
    valid_min: float | None = Field(default=None, description="Lower end of the valid range.")
    valid_max: float | None = Field(default=None, description="Upper end of the valid range.")
    unit: str | None = Field(default=None, description="SI unit of the value and the range.")


class ModulusRecord(_FiniteFrozenModel):
    """Solidification modulus ``M = V/A`` of a region of the voxel grid (ADR 0005).

    In M0 the region is the whole casting (``region`` ``"whole_casting"``): ``V`` is the
    voxel volume of the casting and ``A`` the area of its surface mesh. Analyses stored
    before the modulus was computed have no such record.
    """

    method: str = Field(min_length=1, description="Name of the modulus method.")
    version: str = Field(min_length=1, description="Version of the modulus method.")
    region: Literal["whole_casting"] = Field(
        default="whole_casting", description="The region the modulus is computed for."
    )
    modulus_m: float | None = Field(
        default=None,
        gt=0.0,
        description="V/A; None when the region has no voxel or no cooling surface.",
    )
    volume_m3: float = Field(ge=0.0, description="Voxel volume of the region.")
    cooling_area_m2: float = Field(
        ge=0.0, description="Area of the casting surface attributed to the region."
    )
    contact_area_m2: float = Field(
        default=0.0, ge=0.0, description="Contact area with neighboring regions (not cooling)."
    )
    unattributed_area_m2: float = Field(
        default=0.0, ge=0.0, description="Casting surface area with no region voxel near it."
    )
    reference_volume_m3: float | None = Field(
        default=None, gt=0.0, description="Volume enclosed by the surface mesh, for the check."
    )

    def is_older_than(self, current_version: str) -> bool:
        """Whether the record was computed with an older method version than ``current_version``.

        Versions are whole numbers written as text (``"1"``, ``"2"``). A version that is not a
        whole number cannot be compared and is never reported as older.
        """
        try:
            return int(self.version) < int(current_version)
        except ValueError:
            return False


_VoxelIndex = tuple[
    Annotated[int, Field(ge=0)], Annotated[int, Field(ge=0)], Annotated[int, Field(ge=0)]
]


class HotSpotRecord(_FiniteFrozenModel):
    """One hot spot and its feeding zone (``mrfoundry.workflow.hot_spots.FeedingZone``).

    The field names follow ``FeedingZone`` of ``mrfoundry.workflow`` and, for
    ``peak_index`` and ``core_centroid_m``, ``HotSpot`` of ``mrfoundry.analysis.hot_spots``.
    Voxel indices refer to the grid of the analysis (``AnalysisRecord.grid``).
    """

    zone: int = Field(
        ge=1,
        description=(
            "Label of the feeding zone (1, 2, ... in the order of decreasing inscribed "
            "radius); the value of its voxels in the zone label file."
        ),
    )
    position_m: Vector3 = Field(
        description="Reported position of the hot spot: center of the core voxel nearest to "
        "the core centroid, in model coordinates in meters."
    )
    index: _VoxelIndex = Field(description="Voxel index of position_m.")
    peak_index: _VoxelIndex = Field(description="Voxel index of the highest voxel of the zone.")
    core_centroid_m: Vector3 = Field(
        description="Centroid of the core voxel centers, in meters (it can lie outside the "
        "core when the core is curved)."
    )
    inscribed_radius_m: float = Field(
        gt=0.0,
        description="Distance field at the peak: radius of the largest inscribed sphere.",
    )
    prominence_m: float | None = Field(
        default=None,
        ge=0.0,
        description="Prominence of the hot spot; None for the highest hot spot of a body.",
    )
    volume_m3: float = Field(ge=0.0, description="Voxel volume of the feeding zone.")
    modulus_m: float | None = Field(
        default=None,
        gt=0.0,
        description="Modulus V/A of the zone; None when it is undefined (a warning says why).",
    )
    cooling_area_m2: float = Field(ge=0.0, description="Casting surface attributed to the zone.")
    contact_area_m2: float = Field(
        default=0.0,
        ge=0.0,
        description="Area of the sections shared with neighboring zones (not cooling).",
    )
    shape_factor: float | None = Field(
        default=None,
        gt=0.0,
        description=(
            "inscribed_radius_m / modulus_m, a descriptor for comparison only (not a "
            "classification); None without a modulus."
        ),
    )
    warnings: list[AnalysisWarning] = Field(
        default_factory=list,
        description="Warnings of the hot spot, of the zone modulus and of the voxel volume.",
    )


class ZoneConnectionRecord(_FiniteFrozenModel):
    """A neck between two touching feeding zones (``mrfoundry.analysis.hot_spots``)."""

    zone_a: int = Field(ge=1, description="The zone with the smaller label.")
    zone_b: int = Field(ge=1, description="The zone with the larger label.")
    neck_radius_m: float = Field(
        ge=0.0, description="Highest pass between the zones: largest min(d_u, d_v)."
    )

    @model_validator(mode="after")
    def _ordered(self) -> "ZoneConnectionRecord":
        if self.zone_a >= self.zone_b:
            msg = f"zone_a must be smaller than zone_b, got {self.zone_a} and {self.zone_b}"
            raise ValueError(msg)
        return self


class FeedingZonesRecord(_FiniteFrozenModel):
    """Hot spots, feeding zones and necks of one analysis (ADR 0011, proposed; schema 4).

    The voxel labels of the zones are stored in a separate file under ``results/``
    (``results_file``, written by :mod:`mrfoundry.project.feeding_zones`): an array of the
    grid shape of the analysis, 0 outside the solid, otherwise the ``zone`` of the voxel.
    """

    method: str = Field(min_length=1, description="Name of the hot spot method.")
    version: str = Field(min_length=1, description="Version of the hot spot method.")
    min_prominence_m: float = Field(
        ge=0.0, description="Prominence threshold the hot spots were selected with."
    )
    hot_spots: list[HotSpotRecord] = Field(
        default_factory=list, description="One entry per zone, in the order of the zone labels."
    )
    connections: list[ZoneConnectionRecord] = Field(
        default_factory=list, description="Necks between touching zones, sorted by their labels."
    )
    warnings: list[AnalysisWarning] = Field(
        default_factory=list, description="All warnings of the hot spots and zones (rule 11)."
    )
    results_file: str | None = Field(
        default=None,
        description="Archive path of the zone label file under 'results/', if stored.",
    )

    @field_validator("results_file")
    @classmethod
    def _results_under_results_dir(cls, value: str | None) -> str | None:
        return None if value is None else _file_under(value, RESULTS_DIR, "zone label file")

    @model_validator(mode="after")
    def _zones_are_consistent(self) -> "FeedingZonesRecord":
        labels = [spot.zone for spot in self.hot_spots]
        expected = list(range(1, len(labels) + 1))
        if labels != expected:
            msg = f"hot spot zones must be 1, 2, ... in order, got {labels}"
            raise ValueError(msg)
        for connection in self.connections:
            if connection.zone_b > len(labels):
                msg = (
                    f"connection {connection.zone_a}-{connection.zone_b} refers to a zone "
                    f"beyond the {len(labels)} hot spots"
                )
                raise ValueError(msg)
        return self

    @property
    def zone_count(self) -> int:
        """Number of feeding zones: the largest label in the zone label file."""
        return len(self.hot_spots)


class AnalysisRecord(_FiniteFrozenModel):
    """Provenance of one analysis run on the project."""

    name: str = Field(min_length=1, description="Analysis name, e.g. 'mrfoundry.analysis...'.")
    version: str = Field(min_length=1, description="Version of the analysis.")
    created_at: AwareDatetime = Field(description="When the analysis ran, in UTC.")
    input_model: AnalysisInputRef = Field(description="The casting model analyzed.")
    grid: dict[str, JsonValue] = Field(
        description="Provenance of the voxel grid (mrfoundry.mesh to_provenance())."
    )
    spacing_m: tuple[_PositiveLength, _PositiveLength, _PositiveLength] = Field(
        description="Voxel edge lengths along x, y and z."
    )
    max_distance_m: float = Field(ge=0.0, description="Largest value of the distance field.")
    thinnest_wall_m: float | None = Field(
        default=None, description="Thinnest-wall thickness used for the resolution check."
    )
    thinnest_wall_source: Literal["given", "estimated"] | None = Field(
        default=None, description="Whether the thinnest wall was given or estimated."
    )
    thinnest_wall_uncertainty_m: float | None = Field(
        default=None,
        ge=0.0,
        description=(
            "Stated uncertainty of an estimated thinnest wall (plus or minus); None for a "
            "given wall, for an estimate of fewer than four voxels (not stated), and in "
            "analyses stored before it was recorded."
        ),
    )
    voxels_across_thinnest_wall: float | None = Field(
        default=None, description="Thinnest wall over the largest voxel edge."
    )
    min_voxels_across_wall: float = Field(
        gt=0.0, description="Voxels required across the thinnest wall."
    )
    timings_s: dict[str, _Duration] = Field(
        default_factory=dict, description="Wall-clock time of each stage in seconds."
    )
    warnings: list[AnalysisWarning] = Field(
        default_factory=list, description="Warnings of the analysis (rule 11)."
    )
    results_file: str | None = Field(
        default=None, description="Archive path of the results file under 'results/', if any."
    )
    modulus: ModulusRecord | None = Field(
        default=None,
        description=(
            "Solidification modulus of the whole casting; None in analyses stored before it "
            "was computed."
        ),
    )
    feeding_zones: FeedingZonesRecord | None = Field(
        default=None,
        description=(
            "Hot spots and feeding zones found in the distance field; None if not computed "
            "and in analyses stored before schema version 4."
        ),
    )

    @field_validator("created_at")
    @classmethod
    def _utc(cls, value: AwareDatetime) -> AwareDatetime:
        if value.utcoffset() != timedelta(0):
            msg = f"analysis created_at must be in UTC, got {value.isoformat()}"
            raise ValueError(msg)
        return value

    @field_validator("results_file")
    @classmethod
    def _results_under_results_dir(cls, value: str | None) -> str | None:
        return None if value is None else _file_under(value, RESULTS_DIR, "results file")


class CasterRemark(_FiniteFrozenModel):
    """One free-text remark of the caster, with the time it was written (UTC)."""

    text: str = Field(min_length=1, description="The remark, free text; shown escaped in reports.")
    created_at: AwareDatetime = Field(description="When the remark was written, in UTC.")

    @field_validator("text")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            msg = "a remark must not be blank"
            raise ValueError(msg)
        return value

    @field_validator("created_at")
    @classmethod
    def _utc(cls, value: AwareDatetime) -> AwareDatetime:
        if value.utcoffset() != timedelta(0):
            msg = f"remark created_at must be in UTC, got {value.isoformat()}"
            raise ValueError(msg)
        return value


class Project(_FiniteFrozenModel):
    """Content of ``project.json``."""

    schema_version: int = Field(
        default=CURRENT_SCHEMA_VERSION, ge=0, description="Version of the project schema."
    )
    name: str = Field(min_length=1, description="Human-readable project name.")
    units: Literal["SI"] = Field(default="SI", description="Internal unit system.")
    casting_model: CastingModelRef | None = Field(
        default=None, description="The imported casting model, if any."
    )
    alloy_id: str | None = Field(
        default=None, description="Alloy identifier (placeholder until the alloy catalog)."
    )
    created_at: AwareDatetime = Field(description="When the project was created.")
    modified_at: AwareDatetime = Field(description="When the project was last modified.")
    analyses: list[AnalysisRecord] = Field(
        default_factory=list, description="Analyses run on the project, oldest first."
    )
    remarks: tuple[CasterRemark, ...] = Field(
        default=(),
        description=(
            "Remarks of the caster, oldest first; empty in projects stored before schema version 4."
        ),
    )


class ProvenanceStep(_FiniteFrozenModel):
    """One recorded step of the workflow that produced the project content."""

    name: str = Field(min_length=1, description="Step name, e.g. 'import'.")
    timestamp: AwareDatetime = Field(description="When the step ran.")
    parameters: dict[str, JsonScalar] = Field(
        default_factory=dict, description="Scalar parameters the step was called with."
    )
    outputs: list[str] = Field(default_factory=list, description="Archive paths the step produced.")


class Provenance(_FiniteFrozenModel):
    """Content of ``provenance.json``."""

    tool_versions: dict[str, str] = Field(
        default_factory=dict, description="Versions of the tools used, by tool name."
    )
    constants_hash: str | None = Field(
        default=None,
        description="Hash of the constants registry (placeholder until the registry exists).",
    )
    steps: list[ProvenanceStep] = Field(
        default_factory=list, description="Workflow steps, in the order they ran."
    )
