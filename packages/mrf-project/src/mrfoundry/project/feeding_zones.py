"""The zone label file of a feeding-zone analysis: ``results/feeding_zones_NNN.npz``.

A :class:`~mrfoundry.project.models.FeedingZonesRecord` holds the hot spots and zones as
scalars; the voxel labels of the zones are an array, stored as a separate file under
``results/`` and referenced by the record's ``results_file`` (schema version 4, #236).

The file is a NumPy ``.npz`` (a ZIP of ``.npy`` arrays) with one array,
:data:`ZONE_LABELS_ARRAY`: an array of the grid shape of the analysis
(``AnalysisRecord.grid["shape"]``, the shape of the distance field), 0 outside the solid,
otherwise the label of the feeding zone of the voxel (1 to the number of zones). It is
stored as the smallest unsigned integer type that holds the number of zones
(:func:`zone_label_dtype`), because the whole project is capped at
:data:`~mrfoundry.project.archive.DEFAULT_MAX_UNCOMPRESSED_BYTES` uncompressed and the
distance field already takes four bytes per voxel. Like the distance field file, every entry
carries a fixed timestamp, so the same labels give the same bytes.

:func:`zone_labels_npz` writes the file and :func:`read_zone_labels` reads it back with
checks: the array is there, its shape is the grid shape of the analysis, its type is an
unsigned integer and no label exceeds the number of zones of the record.

This is the only module of ``mrfoundry.project`` that imports NumPy; it is not imported by
``mrfoundry.project`` itself, so reading and writing project files does not need it.
"""

import io
import zipfile
from collections.abc import Mapping
from typing import Any, Final

import numpy as np
from numpy.typing import ArrayLike, NDArray

from mrfoundry.project.errors import CorruptedProjectError
from mrfoundry.project.models import AnalysisRecord
from mrfoundry.project.paths import RESULTS_DIR

__all__ = [
    "ZONE_LABELS_ARRAY",
    "ZONE_LABELS_FILE_STEM",
    "next_zone_labels_file",
    "read_zone_labels",
    "zone_label_dtype",
    "zone_labels_npz",
]

ZONE_LABELS_ARRAY: Final = "zones"
"""Name of the label array in the zone label file."""

ZONE_LABELS_FILE_STEM: Final = "feeding_zones"
"""Stem of the zone label file names: ``results/feeding_zones_NNN.npz``."""

_UNSIGNED_TYPES: Final = (np.uint8, np.uint16, np.uint32, np.uint64)
_FIXED_ZIP_DATE_TIME: Final = (1980, 1, 1, 0, 0, 0)
"""Entry timestamp written to every entry so that writing is reproducible."""
_ZIP_CREATE_SYSTEM_UNIX: Final = 3
"""ZIP "version made by" host system, fixed so the bytes do not depend on the operating
system (as in :mod:`mrfoundry.project.archive`)."""


def zone_label_dtype(zone_count: int) -> np.dtype[np.unsignedinteger[Any]]:
    """The smallest unsigned integer type that holds the labels ``0`` to ``zone_count``.

    Raises:
        ValueError: ``zone_count`` is negative or beyond ``uint64``.
    """
    if zone_count < 0:
        raise ValueError(f"the number of zones must not be negative, got {zone_count}")
    for kind in _UNSIGNED_TYPES:
        if zone_count <= np.iinfo(kind).max:
            return np.dtype(kind)
    raise ValueError(f"{zone_count} zones do not fit in a 64-bit unsigned label")


def next_zone_labels_file(files: Mapping[str, bytes]) -> str:
    """Return the first free archive path ``results/feeding_zones_NNN.npz`` in ``files``."""
    index = 1
    while (name := f"{RESULTS_DIR}{ZONE_LABELS_FILE_STEM}_{index:03d}.npz") in files:
        index += 1
    return name


def zone_labels_npz(labels: ArrayLike, zone_count: int) -> bytes:
    """The zone label file for ``labels``, stored as :func:`zone_label_dtype` of ``zone_count``.

    Args:
        labels: Three-dimensional integer array of the grid shape: 0 outside the solid,
            otherwise the zone label (for example ``HotSpotAnalysis.zones``).
        zone_count: Number of zones, the length of ``FeedingZonesRecord.hot_spots``.

    Raises:
        ValueError: ``labels`` is not a three-dimensional integer array, or a label is
            negative or greater than ``zone_count``.
    """
    array = np.asarray(labels)
    if array.ndim != 3:
        raise ValueError(f"zone labels must be a three-dimensional array, got {array.ndim} axes")
    if array.dtype.kind not in "iu":
        raise ValueError(f"zone labels must be integers, got {array.dtype}")
    dtype = zone_label_dtype(zone_count)
    if array.size:
        low, high = int(array.min()), int(array.max())
        if low < 0 or high > zone_count:
            raise ValueError(
                f"zone labels must lie between 0 and the number of zones {zone_count}, "
                f"got {low} to {high}"
            )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        info = zipfile.ZipInfo(f"{ZONE_LABELS_ARRAY}.npy", date_time=_FIXED_ZIP_DATE_TIME)
        info.create_system = _ZIP_CREATE_SYSTEM_UNIX
        info.compress_type = zipfile.ZIP_DEFLATED
        info.external_attr = 0o644 << 16
        with archive.open(info, "w", force_zip64=True) as handle:
            np.lib.format.write_array(
                handle, np.ascontiguousarray(array, dtype=dtype), allow_pickle=False
            )
    return buffer.getvalue()


def read_zone_labels(
    files: Mapping[str, bytes], record: AnalysisRecord
) -> NDArray[np.unsignedinteger[Any]]:
    """Read and check the zone label file of ``record`` (a read-only array).

    Args:
        files: The data files of the project (``LoadedProject.files``).
        record: The analysis whose ``feeding_zones.results_file`` is read.

    Raises:
        ValueError: ``record`` has no feeding zones or they stored no label file.
        CorruptedProjectError: The file is missing or is not a readable ``.npz``, it has
            no :data:`ZONE_LABELS_ARRAY`, the array does not have the grid shape of the
            analysis, its type is not an unsigned integer, or a label is greater than the
            number of zones of the record.
    """
    zones = record.feeding_zones
    if zones is None or zones.results_file is None:
        raise ValueError("this analysis stored no zone label file")
    name = zones.results_file
    content = files.get(name)
    if content is None:
        raise CorruptedProjectError(f"zone label file {name!r} is missing from the project")
    try:
        with np.load(io.BytesIO(content), allow_pickle=False) as data:
            if ZONE_LABELS_ARRAY not in data.files:
                raise CorruptedProjectError(
                    f"zone label file {name!r} has no {ZONE_LABELS_ARRAY!r} array"
                )
            labels: NDArray[Any] = data[ZONE_LABELS_ARRAY]
    except CorruptedProjectError:
        raise
    except (OSError, ValueError, EOFError, zipfile.BadZipFile) as exc:
        raise CorruptedProjectError(f"zone label file {name!r} cannot be read ({exc})") from exc
    expected = _grid_shape(record)
    if labels.shape != expected:
        raise CorruptedProjectError(
            f"zone label file {name!r} holds an array of shape {labels.shape}, but the "
            f"analysis grid has shape {expected}"
        )
    if labels.dtype.kind != "u":
        raise CorruptedProjectError(
            f"zone label file {name!r} holds {labels.dtype} labels; an unsigned integer "
            f"type is required"
        )
    if labels.size and int(labels.max()) > zones.zone_count:
        raise CorruptedProjectError(
            f"zone label file {name!r} has the label {int(labels.max())}, but the analysis "
            f"has {zones.zone_count} zones"
        )
    labels.flags.writeable = False
    return labels


def _grid_shape(record: AnalysisRecord) -> tuple[int, int, int]:
    shape = record.grid.get("shape")
    sizes = (
        [n for n in shape if isinstance(n, int) and not isinstance(n, bool) and n >= 0]
        if isinstance(shape, list)
        else []
    )
    if not isinstance(shape, list) or len(sizes) != 3 or len(shape) != 3:
        raise CorruptedProjectError(
            f"the analysis grid records no valid shape (got {shape!r}), so its zone labels "
            f"cannot be checked"
        )
    return sizes[0], sizes[1], sizes[2]
