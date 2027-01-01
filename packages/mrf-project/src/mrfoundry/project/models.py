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
import re
import sys
from collections.abc import Mapping
from datetime import datetime, timedelta
from types import MappingProxyType
from typing import Annotated, Final, Literal

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    JsonValue,
    field_validator,
    model_validator,
)
from pydantic_core._pydantic_core import _recursion_limit as _pydantic_recursion_limit

from mrfoundry.core.units import format_significant
from mrfoundry.project.errors import UnsafeArchiveError
from mrfoundry.project.paths import INPUT_DIR, RESULTS_DIR, validate_member_name

CURRENT_SCHEMA_VERSION = 4
"""Schema version written by this version of mrFOUNDRY."""

JsonScalar = str | int | float | bool | None


def _real_number(value: object) -> object:
    # ``bool`` is a subclass of ``int``, and ``numpy.bool_`` and numeric strings are
    # turned into floats by lax pydantic, so check the type before pydantic converts.
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        msg = f"a number must be an int or a float, got {type(value).__name__}"
        raise ValueError(msg)
    return value


_RealNumber = Annotated[float, BeforeValidator(_real_number)]
"""A float stored in ``project.json`` that must be given as an int or a float.

Lax pydantic would read a JSON ``true`` as ``1.0`` and ``"2.5"`` as ``2.5``, so a damaged
file holding ``"offset_m": true`` would load as 1 m."""

# A constraint must come before the validator in ``Annotated``: after it, pydantic cannot
# put the constraint into the JSON schema (it writes ``gt`` instead of ``exclusiveMinimum``).
_PositiveNumber = Annotated[float, Field(gt=0.0), BeforeValidator(_real_number)]
"""A :data:`_RealNumber` greater than 0."""

_NonNegativeNumber = Annotated[float, Field(ge=0.0), BeforeValidator(_real_number)]
"""A :data:`_RealNumber` greater than or equal to 0."""

_PositiveLength = _PositiveNumber
_Duration = _NonNegativeNumber


def _check_utf8(value: str) -> None:
    try:
        value.encode("utf-8")
    except UnicodeEncodeError as exc:
        # ``!a`` shows the lone surrogate as an escape instead of a character that
        # cannot be printed.
        msg = f"text cannot be encoded as UTF-8 (lone surrogate): {value!a}"
        raise ValueError(msg) from exc


def _utf8_strings[J](value: J) -> J:
    """Return ``value`` if every string in it, dict keys included, can be encoded as UTF-8.

    Pydantic checks a plain ``str`` field only in some cases, and dict keys and the strings
    inside a dict or a list not at all. A lone surrogate (what Python gives for a file name
    that is not valid UTF-8) would then either make saving fail with an undocumented
    pydantic error or be written as U+FFFD, so the loaded model would differ from the saved
    one. Nested models are skipped: they check their own fields.
    """
    pending: list[object] = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, str):
            _check_utf8(item)
        elif isinstance(item, dict):
            pending.extend(item.keys())
            pending.extend(item.values())
        elif isinstance(item, (list, tuple)):
            pending.extend(item)
    return value


class _FiniteFrozenModel(BaseModel):
    """Frozen model that round-trips through JSON.

    Its floats must be finite, and every string in it, including dict keys and the
    strings inside dicts and lists, must be encodable as UTF-8.
    """

    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    @field_validator("*")
    @classmethod
    def _strings_encode_as_utf8[J](cls, value: J) -> J:
        return _utf8_strings(value)


def _safe_member_name(value: str) -> str:
    """Return ``value`` if it is a safe archive entry name; raise ``ValueError`` otherwise."""
    try:
        validate_member_name(value)
    except UnsafeArchiveError as exc:
        raise ValueError(str(exc)) from exc
    return value


_ArchivePath = Annotated[str, AfterValidator(_safe_member_name)]
"""Archive entry name checked with :func:`~mrfoundry.project.paths.validate_member_name`."""


def _whole_minute_offset(value: datetime) -> datetime:
    # JSON stores the UTC offset as +HH:MM: the seconds and microseconds of an offset
    # would be dropped on save and move the stored instant without an error.
    offset = value.utcoffset()
    if offset is not None and offset % timedelta(minutes=1):
        msg = (
            f"the UTC offset of a timestamp must be a whole number of minutes, got {offset} "
            f"in {value.isoformat()}"
        )
        raise ValueError(msg)
    return value


_UNIX_TIME_TEXT: Final = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?", re.ASCII)
"""A string that lax pydantic reads as Unix time instead of an ISO 8601 date-time."""


def _iso_datetime(value: object) -> object:
    # Lax pydantic reads a JSON number, and a string holding a number such as "0", as Unix time
    # in UTC, so a damaged file holding ``"created_at": 0`` would load as 1970-01-01.
    # Python ``datetime`` objects pass; the formats of a string are left to pydantic.
    if isinstance(value, datetime):
        return value
    if not isinstance(value, str):
        msg = f"a timestamp must be an ISO 8601 date-time string, got {type(value).__name__}"
        raise ValueError(msg)
    if _UNIX_TIME_TEXT.fullmatch(value):
        msg = (
            f"a timestamp must be an ISO 8601 date-time string, not a number (Unix time): {value!r}"
        )
        raise ValueError(msg)
    return value


_IsoDatetime = Annotated[AwareDatetime, BeforeValidator(_iso_datetime)]
"""Aware datetime read only from a ``datetime`` or an ISO 8601 date-time string."""

_Timestamp = Annotated[_IsoDatetime, AfterValidator(_whole_minute_offset)]
"""Aware :data:`_IsoDatetime` whose UTC offset is a whole number of minutes, so it round-trips."""


_MAX_INT_DIGITS: Final = sys.int_info.default_max_str_digits
"""Most decimal digits of an integer that ``json.loads`` reads with Python's default limit.

Python's default of ``sys.get_int_max_str_digits()``, not a physical quantity. The fixed
default is used instead of the current process's setting, so a file written by a process
that raised or disabled the limit can still be opened with the default."""

_INT_DIGITS_BOUND: Final = 10**_MAX_INT_DIGITS
"""The smallest integer with more than :data:`_MAX_INT_DIGITS` decimal digits."""


def _check_int_digits(value: object) -> None:
    # ``int(str)``, and so ``json.loads``, refuses integers with more digits than the
    # limit. Pydantic would write such an integer, and the saved file could then not be
    # loaded.
    if isinstance(value, int) and not isinstance(value, bool) and abs(value) >= _INT_DIGITS_BOUND:
        msg = (
            "an integer has too many digits to be read back from JSON "
            f"(the limit is {_MAX_INT_DIGITS} digits)"
        )
        raise ValueError(msg)


def _readable_ints[J](value: J) -> J:
    """Return ``value`` if every integer in it can be read back by ``json.loads``."""
    pending: list[object] = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, dict):
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)
        else:
            _check_int_digits(item)
    return value


_SERIALIZER_NESTING: Final = _pydantic_recursion_limit - 2
"""Most lists or dicts pydantic's JSON serializer writes a ``JsonValue`` nested in.

Two less than pydantic-core's recursion limit, which depends on how pydantic-core was
built: with pydantic-core 2.50.5 this is 253, and 97 on Windows. Pydantic's validator
accepts one level more, so a deeper grid would validate and load but fail to save with
``PydanticSerializationError``. ``test_mrcast_grid_nesting.py`` checks it against the
installed pydantic, so an upgrade that changes the serializer depth fails a test instead of
a save."""

_FORMAT_GRID_NESTING: Final = 97
"""Most lists or dicts the ``.mrcast`` format allows a grid value to be nested in.

Not a physical quantity: it is :data:`_SERIALIZER_NESTING` on Windows, the lowest of the
supported platforms. Without this cap a grid nested 98 to 253 levels deep would be saved on
Linux or macOS and the same file reported as damaged on Windows (#1622)."""

_MAX_GRID_NESTING: Final = min(_SERIALIZER_NESTING, _FORMAT_GRID_NESTING)
"""Most lists or dicts a value of ``AnalysisRecord.grid`` may be nested in, per entry.

The smaller of the format limit and the depth the installed pydantic can serialize, so a
saved grid opens on every platform and every accepted grid can be saved."""


def _serializable_nesting[J](value: J) -> J:
    """Return ``value`` if no entry of the dict nests deeper than :data:`_MAX_GRID_NESTING`.

    The entry itself is at level 0, and each list or dict it holds adds a level to its
    items, so ``[[1]]`` puts ``1`` at level 2. An empty list or dict adds no level.
    """
    if not isinstance(value, dict):
        return value
    # Iterative, so a deep value cannot hit Python's recursion limit here.
    pending: list[tuple[object, int]] = [(item, 0) for item in value.values()]
    while pending:
        item, level = pending.pop()
        if level > _MAX_GRID_NESTING:
            msg = (
                "a value is nested too deeply for a .mrcast file "
                f"(the limit is {_MAX_GRID_NESTING} levels of lists or dicts)"
            )
            raise ValueError(msg)
        if isinstance(item, dict):
            pending.extend((child, level + 1) for child in item.values())
        elif isinstance(item, list):
            pending.extend((child, level + 1) for child in item)
    return value


def _file_under(value: str, directory: str, what: str) -> str:
    _safe_member_name(value)
    if value.endswith("/") or not value.startswith(directory):
        msg = f"{what} path must be a file under '{directory}', got {value!r}"
        raise ValueError(msg)
    return value


MoldUpAxis = Literal["+x", "-x", "+y", "-y", "+z", "-z"]
"""Axis-aligned mold-top directions, named by the model axis and its sense."""

Vector3 = tuple[float, float, float]


_CheckedVector3 = tuple[_RealNumber, _RealNumber, _RealNumber]
"""A :data:`Vector3` whose components must be ints or floats, never booleans or strings.

Without the check, a damaged file holding ``[true, false, false]`` would load as the +x
direction."""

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

    up: _CheckedVector3 = Field(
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

    offset_m: _RealNumber = Field(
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
    scale_to_m: _PositiveNumber = Field(
        description="Factor that converts the original model units to meters."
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
    scale_to_m: _PositiveNumber = Field(description="Length of one source unit in meters.")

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
    value: _RealNumber | None = Field(default=None, description="Value of the quantity (SI).")
    valid_min: _RealNumber | None = Field(default=None, description="Lower end of the valid range.")
    valid_max: _RealNumber | None = Field(default=None, description="Upper end of the valid range.")
    unit: str | None = Field(default=None, description="SI unit of the value and the range.")

    @model_validator(mode="after")
    def _range_ordered(self) -> "AnalysisWarning":
        low, high = self.valid_min, self.valid_max
        if low is not None and high is not None and low > high:
            msg = f"valid_min {low} is greater than valid_max {high}"
            raise ValueError(msg)
        return self


def _version_number(version: str) -> int | None:
    """The number of a method version, or ``None`` when it cannot be compared.

    Versions are whole numbers written as text (``"1"``, ``"2"``).
    """
    if not (version.isascii() and version.isdigit()):
        return None
    try:
        return int(version)
    except ValueError:  # more digits than Python converts
        return None


def _is_older_version(version: str, current_version: str) -> bool:
    """Whether a stored method version is older than ``current_version``.

    A version that is not a whole number cannot be compared and is never reported as older.
    """
    stored, current = _version_number(version), _version_number(current_version)
    return stored is not None and current is not None and stored < current


def _is_newer_version(version: str, current_version: str) -> bool:
    """Whether a stored method version is newer than ``current_version``.

    A later version of the program wrote it. A version that is not a whole number cannot be
    compared and is never reported as newer.
    """
    stored, current = _version_number(version), _version_number(current_version)
    return stored is not None and current is not None and stored > current


class ModulusRecord(_FiniteFrozenModel):
    """Solidification modulus ``M = V/A`` of a region of the voxel grid (ADR 0005).

    In M0 the region is the whole casting (``region`` ``"whole_casting"``): ``V`` is the
    volume of the casting on the voxel grid and ``A`` the area of its surface mesh. Analyses stored
    before the modulus was computed have no such record.
    """

    method: str = Field(min_length=1, description="Name of the modulus method.")
    version: str = Field(min_length=1, description="Version of the modulus method.")
    region: Literal["whole_casting"] = Field(
        default="whole_casting", description="The region the modulus is computed for."
    )
    modulus_m: _PositiveNumber | None = Field(
        default=None,
        description="V/A; None when the region has no voxel or no cooling surface.",
    )
    volume_m3: _NonNegativeNumber = Field(description="Volume of the region on the voxel grid.")
    cooling_area_m2: _NonNegativeNumber = Field(
        description="Area of the casting surface attributed to the region."
    )
    contact_area_m2: _NonNegativeNumber = Field(
        default=0.0, description="Contact area with neighboring regions (not cooling)."
    )
    unattributed_area_m2: _NonNegativeNumber = Field(
        default=0.0, description="Casting surface area that belongs to no region."
    )
    reference_volume_m3: _PositiveNumber | None = Field(
        default=None,
        description=(
            "Volume enclosed by the surface mesh, for the check. Where separate bodies overlap, "
            "the overlap counts once."
        ),
    )

    def is_older_than(self, current_version: str) -> bool:
        """Whether the record was computed with an older method version than ``current_version``.

        See :func:`_is_older_version`.
        """
        return _is_older_version(self.version, current_version)

    def is_newer_than(self, current_version: str) -> bool:
        """Whether the record was computed with a newer method version than ``current_version``.

        See :func:`_is_newer_version`.
        """
        return _is_newer_version(self.version, current_version)


_VoxelIndex = tuple[
    Annotated[int, Field(ge=0)], Annotated[int, Field(ge=0)], Annotated[int, Field(ge=0)]
]

_ZoneLabel = Annotated[int, Field(ge=1)]
"""Label of a feeding zone: 1, 2, ..."""


class HotSpotRecord(_FiniteFrozenModel):
    """One hot spot and its feeding zone (``mrfoundry.workflow.hot_spots.FeedingZone``).

    The field names follow ``FeedingZone`` of ``mrfoundry.workflow`` and, for
    ``peak_index`` and ``core_centroid_m``, ``HotSpot`` of ``mrfoundry.analysis.hot_spots``.
    Voxel indices refer to the grid of the analysis (``AnalysisRecord.grid``).
    """

    zone: _ZoneLabel = Field(
        description=(
            "Label of the feeding zone (1, 2, ... in the order of decreasing inscribed "
            "radius); the value of its voxels in the zone label file."
        ),
    )
    position_m: _CheckedVector3 = Field(
        description="Reported position of the hot spot, in model coordinates in meters: the "
        "center of a voxel with the peak value of the distance field."
    )
    index: _VoxelIndex = Field(description="Voxel index of position_m.")
    peak_index: _VoxelIndex = Field(description="Voxel index of the highest voxel of the zone.")
    core_centroid_m: _CheckedVector3 = Field(
        description="Centroid of the core voxel centers, in meters (it can lie outside the "
        "core when the core is curved)."
    )
    inscribed_radius_m: _PositiveNumber = Field(
        description="Distance field at the peak: radius of the largest inscribed sphere.",
    )
    prominence_m: _NonNegativeNumber | None = Field(
        default=None,
        description="Prominence of the hot spot; None for the highest hot spot of a body.",
    )
    volume_m3: _NonNegativeNumber = Field(
        description="Volume of the feeding zone, the V of its modulus."
    )
    modulus_m: _PositiveNumber | None = Field(
        default=None,
        description="Modulus V/A of the zone; None when it is undefined (a warning says why).",
    )
    cooling_area_m2: _NonNegativeNumber = Field(
        description="Casting surface attributed to the zone."
    )
    contact_area_m2: _NonNegativeNumber = Field(
        default=0.0,
        description="Area of the sections shared with neighboring zones (not cooling).",
    )
    shape_factor: _PositiveNumber | None = Field(
        default=None,
        description=(
            "inscribed_radius_m / modulus_m, a descriptor for comparison only (not a "
            "classification); None without a modulus."
        ),
    )
    warnings: list[AnalysisWarning] = Field(
        default_factory=list,
        description="Warnings of the hot spot, of the zone modulus and of the voxel volume.",
    )
    undecided_with: list[_ZoneLabel] = Field(
        default_factory=list,
        description=(
            "Labels of the zones that a part of this zone could as well belong to, when a "
            "warning says so; else empty."
        ),
    )


class ZoneConnectionRecord(_FiniteFrozenModel):
    """A neck between two touching feeding zones (``mrfoundry.analysis.hot_spots``)."""

    zone_a: _ZoneLabel = Field(description="The zone with the smaller label.")
    zone_b: _ZoneLabel = Field(description="The zone with the larger label.")
    neck_radius_m: _NonNegativeNumber = Field(
        description="Highest pass between the zones: largest min(d_u, d_v)."
    )
    neck_radius_uncertainty_m: _NonNegativeNumber | None = Field(
        default=None,
        description=(
            "How much smaller than neck_radius_m the true radius can be at most, because of the "
            "voxel grid. Equal to neck_radius_m when the grid does not show that metal connects "
            "the zones here. None when no bound is known."
        ),
    )
    neck_radius_uncertainty_above_m: _NonNegativeNumber | None = Field(
        default=None,
        description=(
            "How much larger than neck_radius_m the true radius can be at most, because of the "
            "voxel grid. None when no bound is known."
        ),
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
    modulus_method: str = Field(min_length=1, description="Name of the method of the zone moduli.")
    modulus_version: str = Field(
        min_length=1,
        description=(
            "Version of the method of the zone moduli. It can differ from that of the modulus of "
            "the analysis, because the zones can be found later by another version of mrFOUNDRY."
        ),
    )
    min_prominence_m: _NonNegativeNumber = Field(
        description="Prominence threshold the hot spots were selected with."
    )
    max_radius_shortfall_m: _NonNegativeNumber | None = Field(
        default=None,
        description=(
            "How much larger than inscribed_radius_m the radius of the largest sphere at a hot "
            "spot can be at most, because of the voxel grid; one limit for all zones. None when "
            "no bound is known, also because the distances can belong to another surface."
        ),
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
        for spot in self.hot_spots:
            others = spot.undecided_with
            if spot.zone in others or any(other > len(labels) for other in others):
                msg = (
                    f"zone {spot.zone} can be undecided only with other zones of the "
                    f"{len(labels)} hot spots, got {others}"
                )
                raise ValueError(msg)
        return self

    @property
    def zone_count(self) -> int:
        """Number of feeding zones: the largest label in the zone label file."""
        return len(self.hot_spots)

    def has_older_moduli_than(self, current_version: str) -> bool:
        """Whether an older modulus method version than ``current_version`` gave the zone moduli.

        See :func:`_is_older_version`.
        """
        return _is_older_version(self.modulus_version, current_version)

    def has_newer_moduli_than(self, current_version: str) -> bool:
        """Whether a newer modulus method version than ``current_version`` gave the zone moduli.

        See :func:`_is_newer_version`.
        """
        return _is_newer_version(self.modulus_version, current_version)


class AnalysisRecord(_FiniteFrozenModel):
    """Provenance of one analysis run on the project."""

    name: str = Field(min_length=1, description="Analysis name, e.g. 'mrfoundry.analysis...'.")
    version: str = Field(min_length=1, description="Version of the analysis.")
    created_at: _IsoDatetime = Field(description="When the analysis ran, in UTC.")
    input_model: AnalysisInputRef = Field(description="The casting model analyzed.")
    grid: Annotated[
        dict[str, JsonValue],
        AfterValidator(_readable_ints),
        AfterValidator(_serializable_nesting),
    ] = Field(description="Provenance of the voxel grid (mrfoundry.mesh to_provenance()).")
    spacing_m: tuple[_PositiveLength, _PositiveLength, _PositiveLength] = Field(
        description="Voxel edge lengths along x, y and z."
    )
    max_distance_m: _NonNegativeNumber = Field(description="Largest value of the distance field.")
    thinnest_wall_m: _PositiveNumber | None = Field(
        default=None,
        description="Thinnest-wall thickness used for the resolution check.",
    )
    thinnest_wall_source: Literal["given", "estimated"] | None = Field(
        default=None, description="Whether the thinnest wall was given or estimated."
    )
    thinnest_wall_uncertainty_m: _NonNegativeNumber | None = Field(
        default=None,
        description=(
            "Stated uncertainty of an estimated thinnest wall (plus or minus); None for a "
            "given wall, for an estimate of fewer than four voxels or with a warning about a "
            "narrow place (not stated), and in analyses stored before it was recorded."
        ),
    )
    voxels_across_thinnest_wall: _PositiveNumber | None = Field(
        default=None, description="Thinnest wall over the largest voxel edge."
    )
    min_voxels_across_wall: _PositiveNumber = Field(
        description="Voxels required across the thinnest wall."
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

    def is_older_than(self, current_version: str) -> bool:
        """Whether the analysis ran with an older version than ``current_version``.

        See :func:`_is_older_version`.
        """
        return _is_older_version(self.version, current_version)

    def is_newer_than(self, current_version: str) -> bool:
        """Whether the analysis ran with a newer version than ``current_version``.

        See :func:`_is_newer_version`.
        """
        return _is_newer_version(self.version, current_version)


class CasterRemark(_FiniteFrozenModel):
    """One free-text remark of the caster, with the time it was written (UTC)."""

    text: str = Field(min_length=1, description="The remark, free text; shown escaped in reports.")
    created_at: _IsoDatetime = Field(description="When the remark was written, in UTC.")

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
    created_at: _Timestamp = Field(description="When the project was created.")
    modified_at: _Timestamp = Field(description="When the project was last modified.")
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
    timestamp: _Timestamp = Field(description="When the step ran.")
    parameters: Annotated[dict[str, JsonScalar], AfterValidator(_readable_ints)] = Field(
        default_factory=dict, description="Scalar parameters the step was called with."
    )
    outputs: list[_ArchivePath] = Field(
        default_factory=list,
        description=(
            "Archive paths the step produced. Each must pass the archive entry name "
            "check (validate_member_name), whose complete rules are listed in "
            "docs/mrcast-format.md, section 2, under 'Archive entry names'. The path "
            "need not exist in the archive."
        ),
    )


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
