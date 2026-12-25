"""The results file of a solidification run (ADR 0014).

:func:`save_solidification_result` writes a :class:`~mrfoundry.solid.SolidificationResult` to an
HDF5 file and :func:`load_solidification_result` reads it back without any loss.
``docs/solidification-results-format.md`` describes the layout. Both need h5py, which comes with
the extra ``results`` of ``mrf-solid``; this module can be imported without it.

Storage
-------

Fields are float64 without compression, each in one contiguous block, because which precision
and compression to use is still an open question of ADR 0014. Every dataset carries the SHA-256
of its bytes: HDF5 checks its own structures but not contiguous data, so a damaged field would
otherwise load as other temperatures.

The arrays of the grid are ``(nx, ny, nz)`` in memory and ``(nz, ny, nx)`` in the file. There x
varies fastest, which is the order that XDMF and VTK expect: a viewer would show a file with the
order of the memory as a mirrored casting, without any error. One array at a time is turned, so a
save needs memory for one more field, and a load for one more than it returns.

Reading a file that nobody vouches for
--------------------------------------

The reader accepts only what the writer makes. Everything a dataset declares is checked before
any of its data is read: it must be a hard link in the root group, stored contiguously in this
very file (so no filter runs, and no external file or virtual dataset is opened), of the exact
type and shape. The declared sizes must fit in the byte limit and in the file itself, so a small
file cannot ask for much memory. The rules a result must keep (:func:`_check_result`) are the
same for writing and reading: whatever is saved can be loaded.
"""

from __future__ import annotations

import contextlib
import errno
import hashlib
import json
import math
import os
import stat
import sys
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Annotated, Any, BinaryIO, Final, Literal, NoReturn, Self

import numpy as np
from numpy.typing import NDArray
from pydantic import (
    BaseModel,
    ConfigDict,
    FailFast,
    Field,
    TypeAdapter,
    ValidationError,
    model_validator,
)

from mrfoundry.core.tempfiles import create_temp_file
from mrfoundry.core.validity import RuleWarning, ValidityRange, WarningCode
from mrfoundry.mesh import (
    Alignment,
    MaterialCategory,
    MaterialDomain,
    MaterialEntry,
    MaterialTable,
    PlanePlacement,
    ReferencePlane,
)
from mrfoundry.project.archive import existing_regular_file, keep_owner_and_mode
from mrfoundry.solid.result import (
    OutputState,
    SolidificationResult,
    ThermocoupleRecord,
    TimeStepRecord,
)

try:
    import h5py
except ImportError as _error:  # not installed, or one of its libraries does not load
    h5py = None
    _H5PY_ERROR: ImportError | None = _error
else:
    _H5PY_ERROR = None

__all__ = [
    "DEFAULT_MAX_RESULTS_BYTES",
    "MAX_JSON_BYTES",
    "RESULTS_FORMAT_NAME",
    "RESULTS_FORMAT_VERSION",
    "CorruptedResultsFileError",
    "NewerResultsVersionError",
    "ResultsFileError",
    "ResultsFileTooLargeError",
    "UnsupportedResultsVersionError",
    "load_solidification_result",
    "save_solidification_result",
]

RESULTS_FORMAT_NAME: Final = "mrfoundry-solidification-results"
"""Value of the root attribute ``format``; it tells the file from any other HDF5 file."""

RESULTS_FORMAT_VERSION: Final = 4
"""Value of the root attribute ``format_version``. Raise it with every change of the layout: the
reader refuses anything it does not know. Version 3 had no ``bodies`` in
``workflow_provenance_json``, and version 2 did not have that dataset; both are still read.
Version 1 had the fields in the order of the memory; no release wrote it."""

_VERSION_WITHOUT_WORKFLOW: Final = 2
_VERSION_WITHOUT_BODIES: Final = 3

DEFAULT_MAX_RESULTS_BYTES: Final = 8 * 1024**3
"""Default cap on the bytes of all datasets together (8 GiB).

A software safety limit, not a physical constant. Everything that is read stays in memory, so it
also bounds the memory of a load, apart from one more field while its axes are turned. It holds
four output states with a solid fraction on the largest grid that ``mrfoundry.mesh`` builds by
default (1e8 cells, 8 bytes per cell and field). Callers can pass another
``max_uncompressed_bytes``.
"""

MAX_JSON_BYTES: Final = 16 * 1024**2
"""Cap on each JSON document in the file (16 MiB).

A software safety limit, not a physical constant. Parsed JSON can take tens of times the memory
of its text (every empty list is an object of its own), so the byte limit of the whole file is
too loose for it. The documents grow with the materials, the thermocouples, the warnings and the
requested output times, which the provenance lists, but not with the grid or the steps. Those of
an ordinary run take kilobytes; a million output times take more than the cap, so such a result
is refused when it is saved.
"""

_TIME_ROUNDING: Final = 4.0 * float(np.finfo(np.float64).eps)
"""How far a freezing time may be late, as a part of it. The solver adds a part of a step to the
start of the step, so its rounding can put a time just after the end of that step: after the end
of the run, or after a time in the next step."""

_HDF5_SIGNATURE: Final = b"\x89HDF\r\n\x1a\n"
# The oldest HDF5 file format that protects its own structures with checksums. Fixed, so that the
# bytes do not depend on the default of the installed library.
_HDF5_VERSION_BOUNDS: Final = ("v108", "v108")
# Longest text attribute that is read; the longest one written is a SHA-256 of 64 characters.
_MAX_ATTRIBUTE_BYTES: Final = 256
# Longest part of a message that can hold text of the file, so that no file fills a log. Long
# enough for the name and the reason of any error of a file that is only damaged.
_MAX_REASON_CHARS: Final = 300
# What h5py makes of the errors of the HDF5 library, and what a damaged value can raise in the
# checks of the classes a result is built from.
_CONTENT_ERRORS: Final = (
    OSError,
    LookupError,
    ValueError,
    TypeError,
    AttributeError,
    ArithmeticError,
    RuntimeError,  # NotImplementedError and RecursionError included
)

# Most file systems limit one name to 255 bytes (ext4, APFS, XFS) or 255 UTF-16 units (NTFS).
_MAX_NAME_BYTES: Final = 255
_TEMP_RANDOM_BYTES: Final = 16  # ``create_temp_file`` puts 16 hex digits after the prefix
_TEMP_SUFFIX: Final = ".tmp"
_PRIVATE_MODE: Final = 0o600

type FloatArray = NDArray[np.float64]
type Shape = tuple[int, ...]


class ResultsFileError(Exception):
    """Base class of every error about the content of a results file."""


class CorruptedResultsFileError(ResultsFileError):
    """The file is not a solidification results file, or its content is damaged."""


class ResultsFileTooLargeError(ResultsFileError):
    """The datasets are larger than the byte limit.

    Attributes:
        size_bytes: bytes of the datasets.
        limit_bytes: the limit.
    """

    def __init__(self, message: str, *, size_bytes: int, limit_bytes: int) -> None:
        super().__init__(message)
        self.size_bytes = size_bytes
        self.limit_bytes = limit_bytes


class UnsupportedResultsVersionError(ResultsFileError):
    """The format version is not one this version of mrFOUNDRY reads."""


class NewerResultsVersionError(UnsupportedResultsVersionError):
    """The file was written by a newer mrFOUNDRY."""


# --- layout -------------------------------------------------------------------------------


@dataclass(frozen=True)
class _ArrayKind:
    """What the file says about a numeric dataset besides its shape."""

    unit: str
    dtype: str = "<f8"
    axes: str | None = None
    """The attribute ``axes`` of an array of the grid, whose axes are turned in the file."""


_GRID: Final = "z y x"
_GRID_PER_OUTPUT: Final = f"output {_GRID}"

_ARRAYS: Final = {
    "material_ids": _ArrayKind("1", "|u1", _GRID),
    "origin_m": _ArrayKind("m"),
    "spacing_m": _ArrayKind("m"),
    "output_time_s": _ArrayKind("s"),
    "temperature_k": _ArrayKind("K", axes=_GRID_PER_OUTPUT),
    "solid_fraction": _ArrayKind("1", axes=_GRID_PER_OUTPUT),
    "stored_heat_change_j": _ArrayKind("J"),
    "outer_heat_j": _ArrayKind("J"),
    "liquidus_time_s": _ArrayKind("s", axes=_GRID),
    "solidification_time_s": _ArrayKind("s", axes=_GRID),
    "thermocouple_time_s": _ArrayKind("s"),
    "thermocouple_temperature_k": _ArrayKind("K"),
}
_OPTIONAL_ARRAYS: Final = frozenset(
    {"solid_fraction", "thermocouple_time_s", "thermocouple_temperature_k"}
)
_RUN: Final = "run_json"
_WARNINGS: Final = "warnings_json"
_PROVENANCE: Final = "provenance_json"
_WORKFLOW: Final = "workflow_provenance_json"
_DOCUMENTS: Final = (_RUN, _WARNINGS, _PROVENANCE, _WORKFLOW)
_OPTIONAL: Final = _OPTIONAL_ARRAYS | {_WORKFLOW}


class _Document(BaseModel):
    """Part of a JSON document: exact types, no unknown names, finite numbers.

    pydantic keeps about 2 kB for every fault it finds, so a small file with millions of faults
    could take all memory. A list therefore stops at its first bad item (``FailFast``), and
    unknown names are one fault, however many there are.
    """

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True, allow_inf_nan=False)

    @model_validator(mode="before")
    @classmethod
    def _known_names(cls, given: object) -> object:
        if isinstance(given, dict):
            for name in given:
                if name not in cls.model_fields:
                    raise ValueError(f"unknown name {_shortened(repr(name))}")
        return given


type _ListOf[T] = Annotated[list[T], FailFast()]


class _MaterialDocument(_Document):
    material_id: int
    material: str
    category: str


class _PlaneDocument(_Document):
    name: str
    axis: Literal["x", "y", "z"]
    coordinate_m: float
    placement: str


class _AlignmentDocument(_Document):
    bounding_box: bool
    # One per axis at most. Alignment checks that too, but takes minutes for a file full of planes.
    planes: Annotated[_ListOf[_PlaneDocument], Field(max_length=3)]


class _ThermocoupleDocument(_Document):
    name: str
    position_m: _ListOf[float]
    cell: _ListOf[int]
    material: str
    interpolated: bool


class _TimeStepDocument(_Document):
    time_step_s: float
    # JSON has no infinity; the text is the one of RuleWarning.
    limit_s: float | Literal["Infinity"]
    safety_factor: float
    limiting_material: str | None
    step_count: int


class _RunDocument(_Document):
    """Everything of a result that is neither an array, a warning nor the provenance."""

    materials: _ListOf[_MaterialDocument]
    alignment: _AlignmentDocument
    thermocouples: _ListOf[_ThermocoupleDocument]
    time_step: _TimeStepDocument
    end_time_s: float
    remelted_cells: int
    assumptions: _ListOf[str]
    source_keys: _ListOf[str]


class _RangeDocument(_Document):
    min: float | Literal["-Infinity", "Infinity"]
    max: float | Literal["-Infinity", "Infinity"]
    unit: str


class _WarningDocument(_Document):
    """A RuleWarning in ``warnings_json``, whose own fields take other types as well."""

    code: str
    message: str
    quantity: str
    value: float | Literal["-Infinity", "Infinity", "NaN"] | None
    valid_range: _RangeDocument | None


type _Sha256 = Annotated[str, Field(pattern="^[0-9a-f]{64}$")]
type _Count = Annotated[int, Field(ge=0)]


class _WorkflowStepDocument(_Document):
    name: str
    version: str


class _TemperatureDocument(_Document):
    value_k: float
    source_keys: _ListOf[str]
    origin: str


class _EstimateDocument(_Document):
    cells: _Count
    metal_cells: _Count
    memory_bytes: _Count
    time_step_s: float | None
    time_steps: _Count | None
    limiting_material: str | None


class _WorkflowDocumentWithoutBodies(_Document):
    """What a workflow adds to a result, as in version 3. It names no file and no project."""

    workflow: _WorkflowStepDocument
    model_sha256: _Sha256 | None
    casting_surface_sha256: _Sha256
    pour_temperature: _TemperatureDocument
    mold_temperature: _TemperatureDocument
    estimate: _EstimateDocument


class _BodyDocument(_Document):
    """When one metal body froze (``mrfoundry.workflow.BodyTimes``)."""

    name: str
    category: Literal["casting", "riser", "gating"]
    volume_m3: Annotated[float, Field(ge=0.0)]
    last_solidification_time_s: Annotated[float, Field(ge=0.0)] | None
    unfinished_volume_m3: Annotated[float, Field(ge=0.0)]

    @model_validator(mode="after")
    def _agrees_with_itself(self) -> Self:
        if self.unfinished_volume_m3 > self.volume_m3:
            raise ValueError("unfinished_volume_m3 is larger than volume_m3")
        solid = self.volume_m3 > 0.0 and self.unfinished_volume_m3 == 0.0
        if solid != (self.last_solidification_time_s is not None):
            raise ValueError(
                "last_solidification_time_s must be given for a body that has a volume and is "
                "solid, and for no other"
            )
        return self


class _WorkflowDocument(_WorkflowDocumentWithoutBodies):
    bodies: _ListOf[_BodyDocument] | None
    """``None``: not known, because the result comes from a file of version 3."""


_RUN_DOCUMENT: Final = TypeAdapter(_RunDocument)
_WORKFLOW_DOCUMENT: Final = TypeAdapter(_WorkflowDocument)
_WORKFLOW_DOCUMENT_WITHOUT_BODIES: Final = TypeAdapter(_WorkflowDocumentWithoutBodies)
_WARNING_DOCUMENTS: Final = TypeAdapter(_ListOf[_WarningDocument])
_WARNINGS_TO_WRITE: Final = TypeAdapter(tuple[RuleWarning, ...])


# --- what a result must keep --------------------------------------------------------------


def _require(condition: object, message: str) -> None:
    if not condition:
        raise ValueError(message)


def _shortened(text: str) -> str:
    """``text`` cut to a length that fits a message."""
    return text if len(text) <= _MAX_REASON_CHARS else text[:_MAX_REASON_CHARS] + "..."


def _reason(error: Exception) -> str:
    """Why ``error`` was raised, in a text of bounded length.

    The text of a ValidationError lists every fault with its input; the first one is enough.
    """
    if isinstance(error, ValidationError):
        first = error.errors(include_url=False, include_context=False, include_input=False)[0]
        where = ".".join(str(part) for part in first["loc"])
        return _shortened(f"{where}: {first['msg']}" if where else first["msg"])
    return _shortened(str(error))


def _check_array(array: object, name: str, shape: Shape) -> None:
    if not isinstance(array, np.ndarray) or array.dtype != np.float64:
        kind = array.dtype if isinstance(array, np.ndarray) else type(array).__name__
        raise ValueError(f"{name} must be a float64 array, not {kind}")
    _require(array.shape == shape, f"{name} must have the shape {shape}, not {array.shape}")


def _check_field(
    field: FloatArray, name: str, where: NDArray[np.bool_], *, unknown: bool = False
) -> None:
    """NaN outside ``where`` and finite inside, where NaN may also mean "not known"."""
    _require(not np.isinf(field).any(), f"{name} must not be infinite")
    empty = np.isnan(field)
    _require(empty[~where].all(), f"{name} must be NaN in the cells that have no such value")
    _require(unknown or not empty[where].any(), f"{name} must not be NaN in a cell that has one")


def _check_increasing(times: FloatArray, name: str) -> None:
    _require(np.isfinite(times).all(), f"{name} must be finite")
    _require(times[0] >= 0.0, f"{name} must not be negative")
    _require((np.diff(times) > 0.0).all(), f"{name} must be strictly increasing")


def _check_result(result: SolidificationResult) -> None:
    """Raise a ValueError unless ``result`` is one the solver could have returned.

    Only what follows from the definition of a run is checked, not whether its numbers are
    plausible.
    """
    domain, step = result.domain, result.time_step
    metal = domain.mask_of(*(category for category in MaterialCategory if category.is_metal))
    materials = {entry.material for entry in domain.table.entries}

    _require(result.outputs, "a result needs at least one output state")
    for state in result.outputs:
        _check_array(state.temperature_k, "temperature_k", domain.shape)
        _check_field(state.temperature_k, "temperature_k", domain.material_ids != 0)
        if state.solid_fraction is not None:
            _check_array(state.solid_fraction, "solid_fraction", domain.shape)
            _check_field(state.solid_fraction, "solid_fraction", metal)
        for name in ("stored_heat_change_j", "outer_heat_j"):
            _require(math.isfinite(getattr(state, name)), f"{name} must be finite")
    _require(
        len({state.solid_fraction is None for state in result.outputs}) == 1,
        "either every output state has a solid fraction or none has",
    )
    times = np.array([state.time_s for state in result.outputs], dtype=np.float64)
    _check_increasing(times, "output_time_s")
    _require(
        times[-1] == result.end_time_s,
        f"the last output state must be that at end_time_s ({result.end_time_s} s)",
    )
    for name in ("liquidus_time_s", "solidification_time_s"):
        field = getattr(result, name)
        _check_array(field, name, domain.shape)
        _check_field(field, name, metal, unknown=True)
    _check_freezing_times(result)
    _require(
        0 <= result.remelted_cells <= np.count_nonzero(metal),
        "remelted_cells must be a number of metal cells",
    )

    _require(step.step_count >= 1, "a run has at least one step")
    _require(
        math.isfinite(step.time_step_s) and step.time_step_s > 0.0,
        "time_step_s must be positive and finite",
    )
    _require(step.limit_s > 0.0, "limit_s must be positive")  # NaN is refused as well
    _require(
        math.isfinite(step.safety_factor) and step.safety_factor >= 0.0,
        "safety_factor must be finite and not negative",
    )
    _require(
        step.limiting_material is None or step.limiting_material in materials,
        f"the limiting material {step.limiting_material!r} is not in the material table",
    )
    _check_thermocouples(result)


def _check_freezing_times(result: SolidificationResult) -> None:
    """The known times lie within the run, and no cell is solid before it began to freeze.

    The solver takes both times back when a cell melts again, so this also holds then.
    """
    liquidus_s, solid_s = result.liquidus_time_s, result.solidification_time_s
    # A comparison with NaN, a time that is not known, is false.
    for name, field in (("liquidus_time_s", liquidus_s), ("solidification_time_s", solid_s)):
        _require(not (field < 0.0).any(), f"{name} must not be negative")
        _require(
            not (field > result.end_time_s * (1.0 + _TIME_ROUNDING)).any(),
            f"{name} must not be after the end of the run ({result.end_time_s} s)",
        )
    _require(
        not (np.isnan(liquidus_s) & ~np.isnan(solid_s)).any(),
        "a cell with a solidification_time_s needs a liquidus_time_s",
    )
    _require(
        not (liquidus_s > solid_s * (1.0 + _TIME_ROUNDING)).any(),
        "liquidus_time_s must not be after solidification_time_s",
    )


def _check_thermocouples(result: SolidificationResult) -> None:
    records, domain = result.thermocouples, result.domain
    if not records:
        return
    names = [record.name for record in records]
    _require(len(set(names)) == len(names), "every thermocouple needs its own name")
    # All curves of a run hold time zero and the end of every step, so one time axis is stored.
    times = records[0].time_s
    shape = (result.time_step.step_count + 1,)
    _check_array(times, "thermocouple_time_s", shape)
    _check_increasing(times, "thermocouple_time_s")
    _require(
        times[0] == 0.0 and times[-1] == result.end_time_s,
        "thermocouple_time_s must go from 0 to end_time_s",
    )
    for record in records:
        name = f"thermocouple {record.name!r}"
        _require(record.name.strip(), "a thermocouple needs a name")
        _require(
            record.time_s is times or np.array_equal(record.time_s, times),
            f"{name} must have the times of the other thermocouples",
        )
        _check_array(record.temperature_k, f"the temperature_k of {name}", shape)
        _require(
            np.isfinite(record.temperature_k).all(), f"the temperature_k of {name} must be finite"
        )
        _require(len(record.position_m) == 3, f"the position_m of {name} must have 3 values")
        _require(
            len(record.cell) == 3
            and all(0 <= i < n for i, n in zip(record.cell, domain.shape, strict=True)),
            f"the cell of {name} is not in the grid",
        )
        number = int(domain.material_ids[record.cell])
        _require(
            number != 0 and domain.table[number].material == record.material,
            f"the material of {name} is not that of its cell",
        )


# --- the file under HDF5 ------------------------------------------------------------------


class _Stream:
    """The open file as HDF5 sees it: its errors are kept in ``error`` instead of raised.

    Two other ways fail when the disk is full (seen with h5py 3.16.0 and HDF5 2.0.0). If HDF5
    opens the file by its name, it tries a failed write again when the file is closed and when the
    process ends, and can crash the process. If it gets a Python file that raises, the process
    lives, but h5py cannot pass every error on: a ``SystemError`` comes out, or only a message on
    stderr. So HDF5 is told that all went well, and the caller looks at ``error`` afterwards.
    After an error the data and the position are wrong, so nothing read or written then counts.

    For a read this also tells an error of the disk from damaged content, which HDF5 reports alike.
    """

    def __init__(self, handle: BinaryIO) -> None:
        self._handle = handle
        self.error: OSError | None = None

    def raise_error(self) -> None:
        """Raise the first error of the file, if there was one."""
        if self.error is not None:
            raise self.error

    def seek(self, offset: int, whence: int = os.SEEK_SET) -> int:
        # The file is buffered: moving in it writes the buffer, so a full disk often shows here.
        with self._kept():
            return self._handle.seek(offset, whence)
        return offset

    def tell(self) -> int:
        with self._kept():
            return self._handle.tell()
        return 0

    def read(self, size: int = -1) -> bytes:
        # h5py takes only an object with this method for a file; it calls ``readinto``.
        with self._kept():
            return self._handle.read(size)
        return b""

    def readinto(self, buffer: Any) -> int:
        view = memoryview(buffer)
        count = 0
        with self._kept():
            count = self._handle.readinto(view)  # type: ignore[attr-defined]
        # HDF5 reads parts of a new file that were not written yet; they count as zeros.
        view[count:] = bytes(len(view) - count)
        return len(view)

    def write(self, data: Any) -> int:
        with self._kept():
            self._handle.write(data)
        return len(data)

    def truncate(self, size: int | None = None) -> int:
        with self._kept():
            self._handle.truncate(size)
        return self.tell() if size is None else size

    def flush(self) -> None:
        with self._kept():
            self._handle.flush()

    @contextlib.contextmanager
    def _kept(self) -> Iterator[None]:
        try:
            yield
        except OSError as error:
            # Without its traceback: that leads to the frames of h5py and so to an HDF5 object that
            # refers to this stream. Python cannot see that cycle, so it would never be freed, and
            # HDF5 then crashes the process when the interpreter ends (seen with h5py 3.16.0).
            self.error = self.error or error.with_traceback(None)


# --- writing ------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Array:
    """An array to write: one array, or several of one shape stacked under a new first axis.

    Stacked arrays are written one by one, so they are never copied together in memory.
    """

    parts: list[NDArray[Any]]
    stacked: bool = False

    @property
    def shape(self) -> Shape:
        shape = self.parts[0].shape
        return (len(self.parts), *shape) if self.stacked else shape


def _require_h5py() -> None:
    if h5py is None:
        raise ImportError(
            "saving and loading a solidification run needs h5py, the extra 'results' of "
            f"mrf-solid ({_H5PY_ERROR})",
            name="h5py",
        ) from _H5PY_ERROR


def save_solidification_result(
    result: SolidificationResult,
    path: str | os.PathLike[str],
    *,
    max_uncompressed_bytes: int = DEFAULT_MAX_RESULTS_BYTES,
) -> None:
    """Write ``result`` to an HDF5 file at ``path`` (``docs/solidification-results-format.md``).

    This saves only what the solver knows. For a run of ``mrfoundry.workflow.run_solidification``
    use ``mrfoundry.workflow.save_solidification_run`` instead: ``run.result`` has neither the
    warnings of the workflow, which can say that the result is not reliable, nor its provenance.

    The results of observers, such as the regions of ``LiquidRegions`` or the fields of ``Niyama``,
    are not part of ``result`` and so not in the file, although its warnings and its provenance
    name them. Store them separately if you need them.

    The file is written under a temporary name next to ``path``, synced and then moved into
    place, so an existing file is replaced as a whole or not at all. The same result gives the
    same bytes with the same version of the HDF5 library.

    As with :func:`mrfoundry.project.save_project`, a symbolic link is followed: the file it
    points to is replaced and the link stays. On POSIX a replaced file keeps its permission bits
    and, as far as the process may set them, its owner and group
    (:func:`~mrfoundry.project.archive.keep_owner_and_mode`); the temporary file is private until
    then. A new file follows the umask. On Windows nothing is copied, and a read-only file is not
    replaced (:class:`PermissionError`).

    Raises:
        ImportError: h5py is missing (module docstring). Nothing is written.
        ValueError: ``max_uncompressed_bytes`` is not positive, or ``result`` is not one the
            solver could have returned, or its provenance would not come back from strict JSON
            unchanged (NaN, tuples, keys that are not text), or its ``workflow_provenance``
            is not one the format describes. Nothing is written.
        ResultsFileTooLargeError: the arrays exceed ``max_uncompressed_bytes``, or a JSON
            document exceeds :data:`MAX_JSON_BYTES`. Nothing is written.
        IsADirectoryError: ``path`` is a directory.
        FileNotFoundError: the folder of ``path``, or of the file it links to, does not exist.
        OSError: the file cannot be written, or ``path`` is a device, a named pipe or a socket,
            which is never replaced (``errno.EINVAL``). ``filename`` is ``path``, never the
            temporary file, which is removed.
    """
    _require_h5py()
    _check_limit(max_uncompressed_bytes)
    _check_result(result)
    arrays = _arrays_of(result)
    documents = _documents_of(result)
    sizes = {name: _byte_count(array.shape, name) for name, array in arrays.items()}
    sizes |= {name: len(text) for name, text in documents.items()}
    _check_sizes(sizes, max_uncompressed_bytes, "the result")

    target = _resolve_target(path)
    try:
        existing = existing_regular_file(target)
        fd, temp_name = create_temp_file(
            target.parent, prefix=_temp_prefix(target.name), suffix=_TEMP_SUFFIX
        )
    except OSError as error:
        raise _write_error(error, path) from error
    stream: _Stream | None = None
    try:
        try:
            if existing is not None:
                # Private while it is written, because the replaced file can be. The final mode
                # comes last, on the open file: it may not let the owner write.
                with contextlib.suppress(OSError):
                    os.fchmod(fd, _PRIVATE_MODE)
        finally:
            os.close(fd)
        # Opened again, because HDF5 also reads from the file it writes.
        with open(temp_name, "r+b") as handle:
            stream = _Stream(handle)
            with h5py.File(
                stream, "w", libver=_HDF5_VERSION_BOUNDS, track_order=False, track_times=False
            ) as file:
                _write(file, arrays, documents, stream)
            stream.flush()
            stream.raise_error()
            if existing is not None:
                keep_owner_and_mode(handle.fileno(), existing)
            # The bytes must be on disk before the rename makes them the results file.
            os.fsync(handle.fileno())
        # Closed before: Windows moves no open file.
        os.replace(temp_name, target)
    except BaseException as error:
        # A failed removal must not hide the error that stopped the save.
        with contextlib.suppress(OSError):
            os.unlink(temp_name)
        # An error of the disk is the reason for whatever h5py raised after it. It is not raised
        # itself: chained to the error of h5py it would make the cycle of :meth:`_Stream._kept`.
        cause = stream.error if stream is not None and stream.error is not None else error
        if isinstance(error, Exception) and isinstance(cause, OSError):
            raise _write_error(cause, path, temp_name) from error
        raise


def _arrays_of(result: SolidificationResult) -> dict[str, _Array]:
    domain, outputs, records = result.domain, result.outputs, result.thermocouples

    def values(name: str) -> _Array:
        return _Array([np.array([getattr(state, name) for state in outputs], dtype="<f8")])

    arrays = {
        "material_ids": _Array([domain.material_ids]),
        "origin_m": _Array([np.array(domain.origin_m, dtype="<f8")]),
        "spacing_m": _Array([np.array(domain.spacing_m, dtype="<f8")]),
        "output_time_s": values("time_s"),
        "temperature_k": _Array([state.temperature_k for state in outputs], stacked=True),
        "stored_heat_change_j": values("stored_heat_change_j"),
        "outer_heat_j": values("outer_heat_j"),
        "liquidus_time_s": _Array([result.liquidus_time_s]),
        "solidification_time_s": _Array([result.solidification_time_s]),
    }
    fractions = [state.solid_fraction for state in outputs if state.solid_fraction is not None]
    if fractions:
        arrays["solid_fraction"] = _Array([*fractions], stacked=True)
    if records:
        arrays["thermocouple_time_s"] = _Array([records[0].time_s])
        arrays["thermocouple_temperature_k"] = _Array(
            [record.temperature_k for record in records], stacked=True
        )
    # The reader turns the same ones back. Only views: each is copied when it is written.
    return {
        name: array
        if _ARRAYS[name].axes is None
        else replace(array, parts=[part.T for part in array.parts])
        for name, array in arrays.items()
    }


def _documents_of(result: SolidificationResult) -> dict[str, bytes]:
    domain, step = result.domain, result.time_step
    for plane in domain.alignment.planes:
        _check_text(plane.name, "the name of a reference plane")
    for record in result.thermocouples:
        _check_text(record.name, "the name of a thermocouple")
    for text in result.assumptions:
        _check_text(text, "an assumption")
    for text in result.source_keys:
        _check_text(text, "a source key")
    run = _RunDocument(
        materials=[
            _MaterialDocument(
                material_id=entry.material_id,
                material=entry.material,
                category=entry.category.value,
            )
            for entry in domain.table.entries
        ],
        alignment=_AlignmentDocument(
            bounding_box=domain.alignment.bounding_box,
            planes=[
                _PlaneDocument(
                    name=plane.name,
                    axis=plane.axis,
                    coordinate_m=plane.coordinate_m,
                    placement=plane.placement.value,
                )
                for plane in domain.alignment.planes
            ],
        ),
        thermocouples=[
            _ThermocoupleDocument(
                name=record.name,
                position_m=list(record.position_m),
                cell=list(record.cell),
                material=record.material,
                interpolated=record.interpolated,
            )
            for record in result.thermocouples
        ],
        time_step=_TimeStepDocument(
            time_step_s=step.time_step_s,
            limit_s="Infinity" if step.limit_s == math.inf else step.limit_s,
            safety_factor=step.safety_factor,
            limiting_material=step.limiting_material,
            step_count=step.step_count,
        ),
        end_time_s=result.end_time_s,
        remelted_cells=result.remelted_cells,
        assumptions=list(result.assumptions),
        source_keys=list(result.source_keys),
    )
    try:
        provenance = _to_json(result.provenance)
        unchanged = json.loads(provenance) == result.provenance
    except (TypeError, ValueError, RecursionError) as error:
        raise ValueError(f"the provenance cannot be written as strict JSON: {error}") from error
    _require(
        unchanged and isinstance(result.provenance, dict),
        "the provenance would come back changed from JSON; use only dicts with text keys, "
        "lists, text, numbers, booleans and None",
    )
    documents = {
        _RUN: _to_json(run.model_dump()),
        # RuleWarning writes its own non-finite numbers as text.
        _WARNINGS: _WARNINGS_TO_WRITE.dump_json(result.warnings),
        _PROVENANCE: provenance,
    }
    if result.workflow_provenance is not None:
        workflow = _checked(_WORKFLOW_DOCUMENT, result.workflow_provenance, "workflow_provenance")
        try:
            documents[_WORKFLOW] = _to_json(workflow.model_dump())
        except UnicodeEncodeError as error:
            raise ValueError(
                f"workflow_provenance holds a text that is no UTF-8: {error}"
            ) from error
    return documents


def _checked[T](adapter: TypeAdapter[T], value: object, name: str) -> T:
    """``value`` as the document of ``adapter``, or a short error that names it."""
    try:
        return adapter.validate_python(value)
    except ValidationError as error:
        reason = _reason(error)
    raise ValueError(f"{name}: {reason}")


def _check_text(text: str, what: str) -> None:
    """Refuse half of a surrogate pair, which Python keeps in a text but UTF-8 cannot write."""
    try:
        text.encode("utf-8")
    except UnicodeEncodeError as error:
        raise ValueError(f"{what} is not valid text: {text!r}") from error


def _to_json(value: object) -> bytes:
    text = json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    return text.encode("utf-8")


def _write(
    file: h5py.File, arrays: dict[str, _Array], documents: dict[str, bytes], stream: _Stream
) -> None:
    file.attrs["format"] = np.bytes_(RESULTS_FORMAT_NAME)
    file.attrs["format_version"] = np.int64(RESULTS_FORMAT_VERSION)
    for name, kind in _ARRAYS.items():
        if name not in arrays:
            continue
        array = arrays[name]
        dataset = file.create_dataset(name, array.shape, dtype=kind.dtype, track_times=False)
        digest = hashlib.sha256()
        for index, part in enumerate(array.parts):
            data = np.ascontiguousarray(part, dtype=kind.dtype)
            dataset[index if array.stacked else ...] = data
            stream.raise_error()  # a full disk ends the save at once
            digest.update(data.data)
            del data  # before the next one is turned
        dataset.attrs["units"] = np.bytes_(kind.unit)
        if kind.axes is not None:
            dataset.attrs["axes"] = np.bytes_(kind.axes)
        dataset.attrs["sha256"] = np.bytes_(digest.hexdigest())
    for name, text in documents.items():
        dtype = h5py.string_dtype("utf-8", len(text))
        dataset = file.create_dataset(
            name, data=np.array(text, dtype=dtype), dtype=dtype, track_times=False
        )
        dataset.attrs["sha256"] = np.bytes_(hashlib.sha256(text).hexdigest())


def _temp_prefix(target_name: str) -> str:
    """Prefix of the temporary file, with the target name cut so that all of it fits one name."""
    budget = _MAX_NAME_BYTES - _TEMP_RANDOM_BYTES - len(_TEMP_SUFFIX) - len("..")
    name = target_name
    while len(os.fsencode(name)) > budget:
        name = name[:-1]
    return f".{name}."


def _resolve_target(path: str | os.PathLike[str]) -> Path:
    """The file to replace, symbolic links followed, once it is known that it can be written.

    ``os.replace`` would replace a link itself and leave the file it points to as it was.
    """
    if os.path.isdir(path):
        raise IsADirectoryError(errno.EISDIR, "cannot save the results: a folder", os.fspath(path))
    target = Path(os.path.realpath(path))
    if target.is_symlink():  # ``realpath`` stops at a loop of links
        raise OSError(errno.ELOOP, os.strerror(errno.ELOOP), os.fspath(path))
    folder = target.parent
    if not folder.is_dir():
        missing = not folder.exists()
        raise (FileNotFoundError if missing else NotADirectoryError)(
            errno.ENOENT if missing else errno.ENOTDIR,
            f"cannot save the results: {str(folder)!r} "
            + ("does not exist" if missing else "is not a folder"),
            os.fspath(path),
        )
    return target


def _write_error(
    error: OSError, path: str | os.PathLike[str], temp_name: str | None = None
) -> OSError:
    """An OSError like ``error`` that names ``path`` instead of the temporary file."""
    name = os.fspath(path)
    reason = error.strerror or str(error)  # some errors have only a text
    if temp_name is not None:
        reason = reason.replace(temp_name, name)
    if error.errno is None:
        return type(error)(f"cannot save the results {name}: {reason}")
    return type(error)(error.errno, f"cannot save the results: {reason}", name)


# --- limits -------------------------------------------------------------------------------


def _check_limit(max_uncompressed_bytes: int) -> None:
    if max_uncompressed_bytes <= 0:
        raise ValueError(f"max_uncompressed_bytes must be positive, got {max_uncompressed_bytes}")


def _byte_count(shape: Shape, name: str) -> int:
    # Python integers: the product cannot overflow, whatever a file declares.
    return math.prod(int(n) for n in shape) * np.dtype(_ARRAYS[name].dtype).itemsize


def _check_sizes(sizes: dict[str, int], max_uncompressed_bytes: int, what: str) -> None:
    for name in _DOCUMENTS:
        if sizes.get(name, 0) > MAX_JSON_BYTES:
            raise ResultsFileTooLargeError(
                f"{what} has {sizes[name]} bytes of {name}, over the limit of {MAX_JSON_BYTES}",
                size_bytes=sizes[name],
                limit_bytes=MAX_JSON_BYTES,
            )
    total = sum(sizes.values())
    if total > max_uncompressed_bytes:
        raise ResultsFileTooLargeError(
            f"{what} has {total} bytes of data, over the limit of {max_uncompressed_bytes} bytes",
            size_bytes=total,
            limit_bytes=max_uncompressed_bytes,
        )


# --- reading ------------------------------------------------------------------------------


def load_solidification_result(
    path: str | os.PathLike[str],
    *,
    max_uncompressed_bytes: int = DEFAULT_MAX_RESULTS_BYTES,
) -> SolidificationResult:
    """Read a file written by :func:`save_solidification_result`, of format version 2, 3 or 4.

    The arrays are read-only and in memory; the file is closed again. A file that was saved with
    ``mrfoundry.workflow.save_solidification_run`` also gives the warnings of the workflow in
    ``warnings`` and its record in ``workflow_provenance``, which is ``None`` for any other file.

    Raises:
        ImportError: h5py is missing (module docstring).
        ValueError: ``max_uncompressed_bytes`` is not positive.
        FileNotFoundError: ``path`` does not exist.
        IsADirectoryError: ``path`` is a directory.
        OSError: the file cannot be opened or read (for example :class:`PermissionError`, or
            ``errno.EIO`` from a disk); its content may be intact.
        CorruptedResultsFileError: the file is not a solidification results file or not a
            regular file (a named pipe, a device), or it is damaged, incomplete or changed.
        ResultsFileTooLargeError: the file declares more than ``max_uncompressed_bytes`` of data,
            or a JSON document above :data:`MAX_JSON_BYTES`. Nothing of it was read.
        UnsupportedResultsVersionError: the format version is 1, unknown or, as the subclass
            :class:`NewerResultsVersionError`, newer than this version of mrFOUNDRY.
    """
    _require_h5py()
    _check_limit(max_uncompressed_bytes)
    return _read_file(path, lambda reader, size: reader.read(size, max_uncompressed_bytes))


@dataclass(frozen=True)
class ResultsLayout:
    """Where a viewer finds the fields of a results file: the grid, the times and the names."""

    shape: tuple[int, int, int]
    """Numbers of cells along x, y and z."""
    origin_m: tuple[float, float, float]
    spacing_m: tuple[float, float, float]
    output_time_s: tuple[float, ...]
    fields: Mapping[str, FieldLayout]


@dataclass(frozen=True)
class FieldLayout:
    """A dataset over the cells of the grid."""

    unit: str
    dtype: str
    per_output: bool
    """Whether it has a first axis with the output states."""


def read_results_layout(path: str | os.PathLike[str]) -> ResultsLayout:
    """Read what :mod:`mrfoundry.solid.results_xdmf` describes, without reading any field.

    Raises the errors of :func:`load_solidification_result`. Damage inside a field is not found.
    """
    return _read_file(path, _Reader.layout)


def _read_file[T](path: str | os.PathLike[str], read: Callable[[_Reader, int], T]) -> T:
    """Open a results file and return ``read(reader, bytes of the file)``."""
    _require_h5py()
    name = os.fspath(path)
    if os.path.isdir(name):
        raise IsADirectoryError(errno.EISDIR, os.strerror(errno.EISDIR), name)
    with open(name, "rb", opener=_open_without_waiting) as handle:
        status = os.fstat(handle.fileno())
        if not stat.S_ISREG(status.st_mode):
            raise CorruptedResultsFileError(
                f"{name} is not a results file: it is not a regular file"
            )
        stream = _Stream(handle)
        try:
            if stream.read(len(_HDF5_SIGNATURE)) != _HDF5_SIGNATURE:
                raise CorruptedResultsFileError(f"{name} is not a results file: it is not HDF5")
            with h5py.File(stream, "r") as file:
                result = read(_Reader(file, name), status.st_size)
            stream.raise_error()
        except (*_CONTENT_ERRORS, ResultsFileError) as error:
            if stream.error is not None:
                # The file could not be read, which says nothing about its content.
                reason = stream.error.strerror or str(stream.error)
                raise OSError(stream.error.errno, reason, name) from error
            if isinstance(error, ResultsFileError):
                raise
            # A traceback prints the text of the cause too, so a cause with a long one is left out.
            cause = None if isinstance(error, ValidationError) or _is_long(error) else error
            raise CorruptedResultsFileError(f"{name} is damaged: {_reason(error)}") from cause
    return result


def _open_without_waiting(path: str, flags: int) -> int:
    """Open a file for :func:`open`, but do not wait for the other end of a named pipe.

    What was opened is checked afterwards, on the open file: a check before could be of another
    file. Windows has neither the flag nor named pipes in folders.
    """
    return os.open(path, flags | getattr(os, "O_NONBLOCK", 0))


def _is_long(error: Exception) -> bool:
    return len(str(error)) > _MAX_REASON_CHARS


class _Reader:
    """Reads one open file. A ValueError from any method means that the file is damaged."""

    def __init__(self, file: h5py.File, name: str) -> None:
        self._file = file
        self._name = name
        self._version = RESULTS_FORMAT_VERSION
        self._datasets: dict[str, h5py.Dataset] = {}

    def read(self, file_bytes: int, max_uncompressed_bytes: int) -> SolidificationResult:
        result = self._result(self._open(file_bytes, max_uncompressed_bytes))
        _check_result(result)
        return result

    def layout(self, file_bytes: int) -> ResultsLayout:
        self._open(file_bytes, sys.maxsize)  # no field is read, so its size does not matter
        nz, ny, nx = self._shape("material_ids")
        origin, spacing = (_three(self._array(name).tolist()) for name in ("origin_m", "spacing_m"))
        _require(all(map(math.isfinite, origin)), "origin_m must be finite")
        _require(all(0 < edge < math.inf for edge in spacing), "spacing_m must be positive")
        times = self._array("output_time_s")
        _check_increasing(times, "output_time_s")
        return ResultsLayout(
            shape=(nx, ny, nz),
            origin_m=origin,
            spacing_m=spacing,
            output_time_s=tuple(times.tolist()),
            fields={
                name: FieldLayout(kind.unit, kind.dtype, kind.axes == _GRID_PER_OUTPUT)
                for name, kind in _ARRAYS.items()
                if kind.axes is not None and name in self._datasets
            },
        )

    def _open(self, file_bytes: int, max_uncompressed_bytes: int) -> _RunDocument:
        """Check everything that the file declares, before any field is read."""
        # The version first: a newer file may differ in everything else.
        version = self._version = self._check_version()
        _check_attributes(self._file, "the root group", ("format", "format_version"))
        self._open_datasets(version)
        sizes = {name: _byte_count(self._shape(name), name) for name in self._arrays()}
        sizes |= {
            name: self._datasets[name].id.get_type().get_size()
            for name in _DOCUMENTS
            if name in self._datasets
        }
        _check_sizes(sizes, max_uncompressed_bytes, self._name)
        # Contiguous data lies in the file as it is, so it cannot be larger than the file. That
        # also refuses datasets that share their bytes or were never written.
        _require(
            sum(sizes.values()) <= file_bytes,
            f"it declares {sum(sizes.values())} bytes of data but has only {file_bytes} bytes",
        )
        run = self._validated(_RUN, _RUN_DOCUMENT)
        self._check_shapes(run)
        return run

    def _check_version(self) -> int:
        if not h5py.h5a.exists(self._file.id, b"format") or (
            self._text_attribute(self._file, "format") != RESULTS_FORMAT_NAME
        ):
            raise CorruptedResultsFileError(
                f"{self._name} is an HDF5 file but not a mrFOUNDRY solidification results file"
            )
        attribute = h5py.h5a.open(self._file.id, b"format_version")
        kind = attribute.get_type()
        _require(
            isinstance(kind, h5py.h5t.TypeIntegerID) and _is_scalar(attribute),
            "format_version must be one integer",
        )
        value = np.empty((), dtype=np.int64)
        attribute.read(value)
        version = int(value)
        if version > RESULTS_FORMAT_VERSION:
            raise NewerResultsVersionError(
                f"{self._name} has the results format version {version}, but this version of "
                f"mrFOUNDRY reads up to version {RESULTS_FORMAT_VERSION}; update mrFOUNDRY to "
                "open it"
            )
        if version == 1:
            raise UnsupportedResultsVersionError(
                f"{self._name} has the results format version 1 of a development version of "
                f"mrFOUNDRY; this one reads versions {_VERSION_WITHOUT_WORKFLOW} to "
                f"{RESULTS_FORMAT_VERSION}, so run the simulation again and save it"
            )
        if version < _VERSION_WITHOUT_WORKFLOW:
            raise UnsupportedResultsVersionError(
                f"{self._name} has the unknown results format version {version}"
            )
        return version

    def _open_datasets(self, version: int) -> None:
        """Open every dataset and check how it is stored, before its shape or data is used."""
        allowed = {*_ARRAYS, *_DOCUMENTS}
        if version == _VERSION_WITHOUT_WORKFLOW:
            allowed.remove(_WORKFLOW)
        # Counted first, so that a file with millions of names is not listed.
        _require(len(self._file) <= len(allowed), "it holds more datasets than the format has")
        names = set(self._file)
        unexpected = sorted(names - allowed)
        _require(not unexpected, f"it holds unexpected entries: {unexpected}")
        missing = sorted(allowed - _OPTIONAL - names)
        _require(not missing, f"it has no {', '.join(missing)}")
        for name in sorted(names):
            # A soft or external link could lead to another file.
            link = self._file.get(name, getlink=True)
            _require(isinstance(link, h5py.HardLink), f"{name} is a link, not a dataset")
            dataset = self._file[name]
            _require(isinstance(dataset, h5py.Dataset), f"{name} is not a dataset")
            # Contiguous and in this file: no filter, no external file, no virtual dataset.
            # Asked before the shape, for which HDF5 may open the sources of a virtual dataset.
            storage = dataset.id.get_create_plist()
            _require(
                storage.get_layout() == h5py.h5d.CONTIGUOUS and storage.get_external_count() == 0,
                f"{name} is not stored as one block in the file",
            )
            kind = dataset.id.get_type()
            attributes = ["sha256"]
            if name in _ARRAYS:
                expected = h5py.h5t.py_create(np.dtype(_ARRAYS[name].dtype))
                _require(kind.equal(expected), f"{name} has the wrong data type")
                unit = self._text_attribute(dataset, "units")
                _require(unit == _ARRAYS[name].unit, f"{name} has the wrong unit {unit!r}")
                attributes.append("units")
                if _ARRAYS[name].axes is not None:
                    axes = self._text_attribute(dataset, "axes")
                    _require(axes == _ARRAYS[name].axes, f"{name} has the wrong axes {axes!r}")
                    attributes.append("axes")
            else:
                _require(
                    isinstance(kind, h5py.h5t.TypeStringID)
                    and not kind.is_variable_str()
                    and _is_scalar(dataset.id),
                    f"{name} must be one text of fixed length",
                )
            _check_attributes(dataset, name, tuple(attributes))
            self._datasets[name] = dataset

    def _check_shapes(self, run: _RunDocument) -> None:
        grid, times = self._shape("material_ids"), self._shape("output_time_s")
        _require(len(grid) == 3 and math.prod(grid) > 0, f"the grid has the shape {grid}")
        _require(len(times) == 1 and times[0] > 0, f"output_time_s has the shape {times}")
        shapes: dict[str, Shape] = {
            "material_ids": grid,
            "origin_m": (3,),
            "spacing_m": (3,),
            "output_time_s": times,
            "temperature_k": (*times, *grid),
            "stored_heat_change_j": times,
            "outer_heat_j": times,
            "liquidus_time_s": grid,
            "solidification_time_s": grid,
        }
        if "solid_fraction" in self._datasets:
            shapes["solid_fraction"] = (*times, *grid)
        if run.thermocouples:
            instants = run.time_step.step_count + 1
            shapes["thermocouple_time_s"] = (instants,)
            shapes["thermocouple_temperature_k"] = (len(run.thermocouples), instants)
        found = {name: self._shape(name) for name in self._arrays()}
        for name in sorted(shapes.keys() | found.keys()):
            _require(
                found.get(name) == shapes.get(name),
                f"{name} has the shape {found.get(name)} instead of {shapes.get(name)}",
            )

    def _result(self, run: _RunDocument) -> SolidificationResult:
        origin, spacing = self._array("origin_m"), self._array("spacing_m")
        domain = MaterialDomain(
            material_ids=self._array("material_ids"),
            origin_m=(float(origin[0]), float(origin[1]), float(origin[2])),
            spacing_m=(float(spacing[0]), float(spacing[1]), float(spacing[2])),
            table=MaterialTable(
                tuple(
                    MaterialEntry(m.material_id, m.material, MaterialCategory(m.category))
                    for m in run.materials
                )
            ),
            alignment=Alignment(
                bounding_box=run.alignment.bounding_box,
                planes=tuple(
                    ReferencePlane(p.name, p.axis, p.coordinate_m, PlanePlacement(p.placement))
                    for p in run.alignment.planes
                ),
            ),
        )
        times = self._array("output_time_s").tolist()
        temperatures = self._stack("temperature_k")
        fractions: list[FloatArray | None] = [None] * len(times)
        if "solid_fraction" in self._datasets:
            fractions = [*self._stack("solid_fraction")]
        stored = self._array("stored_heat_change_j").tolist()
        outer = self._array("outer_heat_j").tolist()
        outputs = tuple(
            OutputState(*values)
            for values in zip(times, temperatures, fractions, stored, outer, strict=True)
        )
        records: tuple[ThermocoupleRecord, ...] = ()
        if run.thermocouples:
            instants = self._array("thermocouple_time_s")
            curves = self._stack("thermocouple_temperature_k")
            records = tuple(
                ThermocoupleRecord(
                    name=given.name,
                    position_m=_three(given.position_m),
                    cell=_three(given.cell),
                    material=given.material,
                    interpolated=given.interpolated,
                    time_s=instants,
                    temperature_k=curve,
                )
                for given, curve in zip(run.thermocouples, curves, strict=True)
            )
        step = run.time_step
        provenance = self._json(_PROVENANCE)
        _require(isinstance(provenance, dict), f"{_PROVENANCE} must hold a JSON object")
        return SolidificationResult(
            domain=domain,
            outputs=outputs,
            liquidus_time_s=self._array("liquidus_time_s"),
            solidification_time_s=self._array("solidification_time_s"),
            remelted_cells=run.remelted_cells,
            thermocouples=records,
            time_step=TimeStepRecord(
                time_step_s=step.time_step_s,
                limit_s=float(step.limit_s),
                safety_factor=step.safety_factor,
                limiting_material=step.limiting_material,
                step_count=step.step_count,
            ),
            end_time_s=run.end_time_s,
            assumptions=tuple(run.assumptions),
            warnings=self._warnings(),
            source_keys=tuple(run.source_keys),
            provenance=provenance,
            workflow_provenance=self._workflow_provenance(),
        )

    def _workflow_provenance(self) -> dict[str, Any] | None:
        if _WORKFLOW not in self._datasets:
            return None
        if self._version == _VERSION_WITHOUT_BODIES:
            older = self._validated(_WORKFLOW, _WORKFLOW_DOCUMENT_WITHOUT_BODIES)
            return {**older.model_dump(), "bodies": None}
        return self._validated(_WORKFLOW, _WORKFLOW_DOCUMENT).model_dump()

    def _warnings(self) -> tuple[RuleWarning, ...]:
        documents = self._validated(_WARNINGS, _WARNING_DOCUMENTS)
        try:
            return tuple(_warning_of(document) for document in documents)
        except ValidationError as error:
            reason = _reason(error)
        raise ValueError(f"{_WARNINGS}: {reason}")

    def _validated[T](self, name: str, adapter: TypeAdapter[T]) -> T:
        """The JSON document ``name``, with a short error that names it."""
        return _checked(adapter, self._json(name), name)

    def _arrays(self) -> list[str]:
        return [name for name in _ARRAYS if name in self._datasets]

    def _shape(self, name: str) -> Shape:
        shape = self._datasets[name].shape
        _require(shape is not None, f"{name} has no shape")
        return tuple(shape)

    def _array(self, name: str) -> NDArray[Any]:
        (array,) = self._parts(name, [...], self._shape(name))
        return array

    def _stack(self, name: str) -> list[FloatArray]:
        """The arrays along the first axis, each with memory of its own."""
        count, *shape = self._shape(name)
        return self._parts(name, list(range(count)), tuple(shape))

    def _parts(self, name: str, selections: list[Any], shape: Shape) -> list[NDArray[Any]]:
        dataset, digest = self._datasets[name], hashlib.sha256()
        turned = _ARRAYS[name].axes is not None
        parts = []
        for selection in selections:
            part = np.empty(shape, dtype=_ARRAYS[name].dtype)
            dataset.read_direct(part, source_sel=np.s_[selection])
            digest.update(part.data)
            if turned:
                part = np.ascontiguousarray(part.T)
            # The dtype of the solver's arrays; a copy only where that is not little-endian.
            part = part.astype(part.dtype.newbyteorder("="), copy=False)
            part.setflags(write=False)
            parts.append(part)
        self._check_digest(name, digest.hexdigest())
        return parts

    def _document(self, name: str) -> bytes:
        text = bytes(self._datasets[name][()])
        self._check_digest(name, hashlib.sha256(text).hexdigest())
        return text

    def _json(self, name: str) -> Any:
        value = json.loads(
            self._document(name).decode("utf-8"),
            parse_constant=_reject_constant,
            parse_float=_finite_float,
            object_pairs_hook=_unique_names,
        )
        _to_json(value)  # an escaped half of a surrogate pair is no text and could not be saved
        return value

    def _check_digest(self, name: str, digest: str) -> None:
        _require(
            self._text_attribute(self._datasets[name], "sha256") == digest,
            f"the data of {name} does not match its SHA-256",
        )

    def _text_attribute(self, owner: h5py.HLObject, name: str) -> str:
        attribute = h5py.h5a.open(owner.id, name.encode("ascii"))
        kind = attribute.get_type()
        _require(
            isinstance(kind, h5py.h5t.TypeStringID)
            and not kind.is_variable_str()
            and kind.get_size() <= _MAX_ATTRIBUTE_BYTES
            and _is_scalar(attribute),
            f"the attribute {name} must be a short text of fixed length",
        )
        value = np.empty((), dtype=f"S{kind.get_size()}")
        attribute.read(value)
        return bytes(value[()]).decode("ascii")


def _check_attributes(owner: h5py.HLObject, what: str, names: tuple[str, ...]) -> None:
    # Counted, so that a file with millions of attributes is not listed.
    _require(
        h5py.h5a.get_num_attrs(owner.id) == len(names)
        and all(h5py.h5a.exists(owner.id, name.encode("ascii")) for name in names),
        f"{what} must have these attributes and no other: {', '.join(names)}",
    )


def _warning_of(given: _WarningDocument) -> RuleWarning:
    bounds = given.valid_range
    return RuleWarning(
        code=WarningCode(given.code),
        message=given.message,
        quantity=given.quantity,
        value=None if given.value is None else float(given.value),
        valid_range=None
        if bounds is None
        else ValidityRange(min=float(bounds.min), max=float(bounds.max), unit=bounds.unit),
    )


def _is_scalar(item: h5py.h5a.AttrID | h5py.h5d.DatasetID) -> bool:
    return bool(item.get_space().get_simple_extent_type() == h5py.h5s.SCALAR)


def _three[T](values: list[T]) -> tuple[T, T, T]:
    x, y, z = values
    return x, y, z


def _reject_constant(literal: str) -> NoReturn:
    # json.loads accepts NaN, Infinity and -Infinity, which strict JSON does not allow.
    raise ValueError(f"{literal} is not a JSON number")


def _finite_float(literal: str) -> float:
    # A number too large for a float (1e999) would become infinity.
    value = float(literal)
    _require(math.isfinite(value), f"the number {literal[:20]} is out of range")
    return value


def _unique_names(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    # json.loads keeps the last of several values; other programs may take the first.
    value = dict(pairs)
    _require(len(value) == len(pairs), "a JSON object has a name twice")
    return value
