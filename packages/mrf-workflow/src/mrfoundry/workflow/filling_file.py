"""The results file of the order of filling (``docs/filling-results-format.md``).

:func:`fill_results_bytes` makes the content of the file from a preview and
:func:`load_fill_results` reads the file back. The file is HDF5 and lies next to the
project, as the results of a solidification do. It holds two fields on the grid, the place of the
grid, and one JSON document with everything else, so another program can read it without this
module.

Both need h5py, the extra ``results`` of ``mrf-workflow``; the module can be imported without it.
The errors are those of :mod:`mrfoundry.solid.results_file`.

The reader reads the file into memory first, up to a limit. It checks how every dataset is stored
and how long every list may be before it uses their data, so a file cannot lead to other files, and
a small one cannot ask for much memory.
"""

from __future__ import annotations

import hashlib
import io
import math
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any, Final, Literal, Self

import numpy as np
from numpy.typing import NDArray
from pydantic import BaseModel, ConfigDict, FailFast, Field, ValidationError, model_validator

from mrfoundry.analysis.fill_order import FILL_ORDER_METHOD
from mrfoundry.core.validity import RuleWarning
from mrfoundry.solid import (
    CorruptedResultsFileError,
    NewerResultsVersionError,
    ResultsFileTooLargeError,
)
from mrfoundry.workflow.filling import FillPreview

try:
    import h5py
except ImportError as _error:  # not installed, or one of its libraries does not load
    h5py = None
    _H5PY_ERROR: ImportError | None = _error
else:
    _H5PY_ERROR = None

__all__ = [
    "FILL_RESULTS_FORMAT_NAME",
    "FILL_RESULTS_FORMAT_VERSION",
    "FillResults",
    "FillSummary",
    "StoredIngate",
    "StoredPlace",
    "fill_results_bytes",
    "load_fill_results",
    "require_h5py",
]

FILL_RESULTS_FORMAT_NAME: Final = "mrfoundry-fill-order-results"
"""Value of the root attribute ``format``."""

FILL_RESULTS_FORMAT_VERSION: Final = 1
"""Value of the root attribute ``format_version``. Raise it with every change of the layout: the
reader refuses anything it does not know."""

DEFAULT_MAX_BYTES: Final = 1024**3
"""Largest file that is read (1 GiB). A software safety limit; a grid of 1e8 voxels takes half."""

MAX_STORED_PLACES: Final = 1000
"""Last places that are written, the latest first. ``last_place_count`` tells how many there are."""

MAX_SUMMARY_BYTES: Final = 4 * 1024**2
"""Largest JSON document (4 MiB). A software safety limit: parsed JSON takes much more memory than
its text. Everything that :data:`MAX_STORED_PLACES` and :data:`_MAX_ENTRIES` allow fits in it."""

_MAX_ENTRIES: Final = 1000
"""Most ingates and most warnings in a file. A software safety limit."""

_LARGEST_TIME_S: Final = float(np.finfo(np.float32).max)

_GRID_AXES: Final = "z y x"
# Name, type, unit and whether the array is one of the grid.
_ARRAYS: Final[dict[str, tuple[str, str, bool]]] = {
    "metal": ("|u1", "1", True),
    "fill_time_s": ("<f4", "s", True),
    "origin_m": ("<f8", "m", False),
    "spacing_m": ("<f8", "m", False),
}
_SUMMARY: Final = "summary_json"
_CONTENT_ERRORS: Final = (
    OSError,
    LookupError,
    ValueError,
    TypeError,
    AttributeError,
    ArithmeticError,
    RuntimeError,
)
"""What h5py makes of the errors of the HDF5 library."""

type _Positive = Annotated[float, Field(gt=0)]
type _Share = Annotated[float, Field(ge=0, le=1)]
type _Point = tuple[float, float, float]


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False, strict=True)


class StoredIngate(_Model):
    """An ingate: the point and area as given, the center of its voxel, and its part of the flow."""

    point_m: _Point
    area_m2: _Positive | None
    center_m: _Point
    flow_share: _Share


class StoredPlace(_Model):
    """A last place, as :class:`mrfoundry.analysis.fill_order.LastPlace`."""

    point_m: _Point
    volume_m3: _Positive
    poured_share: _Share


class FillSummary(_Model):
    """Everything in the file that is not an array. Lengths, volumes and times are SI.

    ``end_time_s`` is the poured volume over the given flow, the end of the scale of
    ``fill_time_s``. It is not a calculated filling time and must not be shown as one.
    """

    method: str
    method_version: str
    approximate: Literal[True]
    model_sha256: Annotated[str, Field(pattern="^[0-9a-f]{64}$")] | None
    up: _Point
    flow_m3_per_s: _Positive
    gravity_m_per_s2: _Positive | None
    ingates: Annotated[
        tuple[StoredIngate, ...], Field(min_length=1, max_length=_MAX_ENTRIES), FailFast()
    ]
    end_time_s: Annotated[float, Field(gt=0, le=_LARGEST_TIME_S)]
    poured_volume_m3: _Positive
    largest_fall_m: Annotated[float, Field(ge=0)] | None
    last_places_share: _Share
    last_place_count: Annotated[int, Field(ge=1)]
    last_places: Annotated[tuple[StoredPlace, ...], Field(max_length=MAX_STORED_PLACES), FailFast()]
    warnings: Annotated[tuple[RuleWarning, ...], Field(max_length=_MAX_ENTRIES), FailFast()]

    @model_validator(mode="after")
    def _places_are_counted(self) -> Self:
        if len(self.last_places) != min(self.last_place_count, MAX_STORED_PLACES):
            raise ValueError("last_place_count does not fit last_places")
        if sorted(abs(value) for value in self.up) != [0.0, 0.0, 1.0]:
            raise ValueError("up must be a unit vector along an axis")
        return self


@dataclass(frozen=True, eq=False)
class FillResults:
    """The content of a results file.

    Attributes:
        metal: per voxel ``(nx, ny, nz)``, whether it is metal. Read-only.
        fill_time_s: per voxel, when the metal level stands at its middle; NaN outside the metal and
            where no metal arrives. Read-only. At the time ``t`` the metal is where
            ``fill_time_s <= t``, for ``t`` from 0 to ``summary.end_time_s``. With the method
            ``free_surface_flow`` it is when the voxel is first more than half full, and the metal
            can have left it again.
        origin_m: minimum corner of voxel ``(0, 0, 0)``.
        spacing_m: edges of a voxel.
        summary: everything else.
    """

    metal: NDArray[np.bool_]
    fill_time_s: NDArray[np.float32]
    origin_m: _Point
    spacing_m: _Point
    summary: FillSummary


def fill_results_bytes(preview: FillPreview, *, model_sha256: str | None = None) -> bytes:
    """The content of the results file of ``preview``.

    The same preview gives the same bytes with the same version of the HDF5 library. The file does
    not name the project or the model.

    Args:
        preview: The result to store.
        model_sha256: SHA-256 of the file of the casting model, so that a reader can tell whether
            the project still has the model of this result.

    Raises:
        ImportError: h5py is missing.
        ValueError: A time is too large for the file, there are more than 1000 ingates, or
            ``model_sha256`` is not a hash.
    """
    require_h5py()
    order = preview.order
    grid = order.grid
    if order.end_time_s > _LARGEST_TIME_S:
        raise ValueError(f"the flow is too small to store the fill times: {order.flow_m3_per_s}")
    summary = FillSummary(
        method=order.method,
        method_version=order.method_version,
        approximate=True,
        model_sha256=model_sha256,
        up=order.up,
        flow_m3_per_s=order.flow_m3_per_s,
        gravity_m_per_s2=order.gravity_m_per_s2,
        ingates=tuple(
            StoredIngate(
                point_m=ingate.given.point_m,
                area_m2=ingate.given.area_m2,
                center_m=ingate.center_m,
                flow_share=ingate.flow_share,
            )
            for ingate in order.ingates
        ),
        end_time_s=order.end_time_s,
        poured_volume_m3=order.poured_volume_m3,
        largest_fall_m=order.largest_fall_m,
        last_places_share=min(1.0, order.last_places_share),
        last_place_count=len(order.last_places),
        last_places=tuple(
            StoredPlace(
                point_m=place.point_m, volume_m3=place.volume_m3, poured_share=place.poured_share
            )
            for place in order.last_places[:MAX_STORED_PLACES]
        ),
        warnings=preview.warnings,
    )
    # Rounded to float32, the time of the last voxel could lie after the end; NaN stays NaN.
    end = np.float32(order.end_time_s)
    if float(end) > order.end_time_s:
        end = np.nextafter(end, np.float32(0))
    arrays = {
        "metal": grid.mask,
        "fill_time_s": np.minimum(order.fill_time_s.astype(np.float32), end),
        "origin_m": np.array(grid.origin_m),
        "spacing_m": np.array(grid.spacing_m),
    }
    content = io.BytesIO()
    with h5py.File(content, "w", libver=("v108", "v108"), track_times=False) as file:
        file.attrs["format"] = np.bytes_(FILL_RESULTS_FORMAT_NAME)
        file.attrs["format_version"] = np.int64(FILL_RESULTS_FORMAT_VERSION)
        for name, (dtype, unit, on_grid) in _ARRAYS.items():
            # x varies fastest in the file, as XDMF and VTK expect.
            data = np.ascontiguousarray(arrays[name].T, dtype=dtype)
            dataset = file.create_dataset(name, data=data, track_times=False)
            dataset.attrs["units"] = np.bytes_(unit)
            if on_grid:
                dataset.attrs["axes"] = np.bytes_(_GRID_AXES)
            dataset.attrs["sha256"] = np.bytes_(hashlib.sha256(data.data).hexdigest())
        text = summary.model_dump_json().encode("utf-8")
        kind = h5py.string_dtype("utf-8", len(text))
        dataset = file.create_dataset(
            _SUMMARY, data=np.array(text, dtype=kind), dtype=kind, track_times=False
        )
        dataset.attrs["sha256"] = np.bytes_(hashlib.sha256(text).hexdigest())
    return content.getvalue()


def load_fill_results(
    path: str | os.PathLike[str], *, max_bytes: int = DEFAULT_MAX_BYTES
) -> FillResults:
    """Read a results file of :func:`fill_results_bytes`.

    Raises:
        ImportError: h5py is missing.
        CorruptedResultsFileError: The file is of another kind, or damaged.
        NewerResultsVersionError: A newer mrFOUNDRY wrote it.
        ResultsFileTooLargeError: It is larger than ``max_bytes``.
        OSError: It cannot be read.
    """
    require_h5py()
    path = Path(path)
    if path.exists() and not path.is_file():
        raise CorruptedResultsFileError(f"{path.name} is not a file")
    with path.open("rb") as handle:
        content = handle.read(max_bytes + 1)
    if len(content) > max_bytes:
        raise ResultsFileTooLargeError(
            f"{path.name} is over the limit of {max_bytes} bytes",
            size_bytes=path.stat().st_size,
            limit_bytes=max_bytes,
        )
    try:
        with h5py.File(io.BytesIO(content), "r") as file:
            return _read(file, len(content), path.name)
    except ValidationError as error:
        first = error.errors()[0]
        where = ".".join(str(part) for part in first["loc"])
        raise _damaged(path.name, f"{_SUMMARY}: {where}: {first['msg']}") from error
    except _CONTENT_ERRORS as error:
        raise _damaged(path.name, str(error)) from error


def _damaged(name: str, reason: str) -> CorruptedResultsFileError:
    return CorruptedResultsFileError(
        f"{name} is not a results file of the order of filling, or is damaged: {reason[:300]}"
    )


def require_h5py() -> None:
    """Raise ``ImportError`` if h5py is missing, so that a caller can ask before a calculation."""
    if h5py is None:
        raise ImportError(
            "the results file of the order of filling needs h5py, the extra 'results' of "
            f"mrf-workflow ({_H5PY_ERROR})",
            name="h5py",
        ) from _H5PY_ERROR


def _require(condition: object, message: str) -> None:
    if not condition:
        raise ValueError(message)


def _read(file: h5py.File, file_bytes: int, name: str) -> FillResults:
    _require(_text(file, "format") == FILL_RESULTS_FORMAT_NAME, "it has another format")
    version = file.attrs["format_version"]
    _require(isinstance(version, np.integer), "format_version must be one integer")
    if version > FILL_RESULTS_FORMAT_VERSION:
        raise NewerResultsVersionError(
            f"{name} has the format version {version}, but this version of mrFOUNDRY reads up to "
            f"version {FILL_RESULTS_FORMAT_VERSION}; update mrFOUNDRY to open it"
        )
    _require(version == FILL_RESULTS_FORMAT_VERSION, f"unknown format version {version}")
    _require(
        len(file) == len(_ARRAYS) + 1 and set(file) == {*_ARRAYS, _SUMMARY},
        "it does not hold the datasets of the format",
    )
    # Everything is checked before any data is read.
    total = sum(_checked_bytes(file, dataset) for dataset in (*_ARRAYS, _SUMMARY))
    _require(total <= file_bytes, "it declares more data than it has")
    shape = file["metal"].shape
    _require(len(shape) == 3 and math.prod(shape) > 0, f"the grid has the shape {shape}")
    _require(file["fill_time_s"].shape == shape, "the two fields have different shapes")

    metal, times = _array(file, "metal"), _array(file, "fill_time_s")
    summary = FillSummary.model_validate_json(_checked_data(file, _SUMMARY))
    _require(metal.max() <= 1, "metal must be 0 or 1")
    arrives = ~np.isnan(times)
    _require(not (arrives & (metal == 0)).any(), "there is a fill time outside the metal")
    _require(arrives.any(), "no voxel has a fill time")
    found = times[arrives]
    _require(
        found.min() >= 0 and float(found.max()) <= summary.end_time_s,
        "a fill time is outside the pour",
    )
    if summary.method == FILL_ORDER_METHOD:
        # The last level holds at most all metal, and its middle is half of it before the end. In a
        # calculated flow a jet can wet every voxel long before the mold is full.
        _require(float(found.max()) >= 0.499 * summary.end_time_s, "the fill times end too early")
    spacing_m = _point(_array(file, "spacing_m"))
    _require(min(spacing_m) > 0, "spacing_m must be positive")
    inside = metal.astype(np.bool_)
    inside.flags.writeable = False
    return FillResults(
        metal=inside,
        fill_time_s=times,
        origin_m=_point(_array(file, "origin_m")),
        spacing_m=spacing_m,
        summary=summary,
    )


def _checked_bytes(file: h5py.File, name: str) -> int:
    """The bytes of a dataset, after a check that it lies in this file as the format says."""
    # A soft or external link could lead to another file.
    _require(isinstance(file.get(name, getlink=True), h5py.HardLink), f"{name} is a link")
    dataset = file[name]
    _require(isinstance(dataset, h5py.Dataset), f"{name} is not a dataset")
    storage = dataset.id.get_create_plist()
    _require(
        storage.get_layout() == h5py.h5d.CONTIGUOUS and storage.get_external_count() == 0,
        f"{name} is not stored as one block in the file",
    )
    if name == _SUMMARY:
        kind = dataset.id.get_type()
        _require(
            isinstance(kind, h5py.h5t.TypeStringID)
            and not kind.is_variable_str()
            and dataset.shape == (),
            f"{name} must be one text of fixed length",
        )
        size = int(kind.get_size())
        _require(size <= MAX_SUMMARY_BYTES, f"{name} has {size} bytes, over {MAX_SUMMARY_BYTES}")
        return size
    dtype, unit, on_grid = _ARRAYS[name]
    _require(dataset.dtype == np.dtype(dtype), f"{name} has the wrong data type")
    _require(_text(dataset, "units") == unit, f"{name} has the wrong unit")
    if on_grid:
        _require(_text(dataset, "axes") == _GRID_AXES, f"{name} has the wrong axes")
    else:
        _require(dataset.shape == (3,), f"{name} must have three numbers")
    return int(math.prod(dataset.shape)) * np.dtype(dtype).itemsize


def _checked_data(file: h5py.File, name: str) -> bytes:
    data = file[name][()].tobytes() if name in _ARRAYS else bytes(file[name][()])
    _require(
        _text(file[name], "sha256") == hashlib.sha256(data).hexdigest(),
        f"the data of {name} does not match its SHA-256",
    )
    return data


def _array(file: h5py.File, name: str) -> NDArray[Any]:
    """The array as in memory: x first, native byte order, read-only."""
    data = np.frombuffer(_checked_data(file, name), dtype=_ARRAYS[name][0])
    array = np.ascontiguousarray(data.reshape(file[name].shape).T)
    array = array.astype(array.dtype.newbyteorder("="), copy=False)
    array.flags.writeable = False
    return array


def _point(array: NDArray[np.float64]) -> _Point:
    x, y, z = array.tolist()
    _require(all(math.isfinite(value) for value in (x, y, z)), "a coordinate is not finite")
    return x, y, z


def _text(owner: h5py.HLObject, name: str) -> str:
    value = owner.attrs[name]
    _require(isinstance(value, bytes), f"the attribute {name} must be a text of fixed length")
    return bytes(value).decode("ascii")
