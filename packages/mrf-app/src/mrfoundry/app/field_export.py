"""Export a stored distance field to a ParaView ``.vti`` file.

Module only: no command line option and no window action calls it yet.

Units (AGENTS.md rule 1, SI internally): the project stores the field in meters. The results
file holds ``distance_m``, ``origin_m`` and ``spacing_m`` (see
:func:`mrfoundry.workflow.distance_analysis.load_distance_field`). The ``.vti`` keeps those
numbers unchanged, so the distance, the origin and the spacing are all in meters, not in the
millimeters the window shows. The unit is stated in the file itself, in the field data
:data:`UNIT_FIELD_DATA` (and :data:`VALUES_UNIT_FIELD_DATA`, :data:`GEOMETRY_UNIT_FIELD_DATA`),
and in the name of the cell array, :data:`DISTANCE_ARRAY`.
"""

from __future__ import annotations

import errno
import os
from pathlib import Path

import numpy as np
import pyvista as pv
from numpy.typing import NDArray
from vtkmodules.vtkIOXML import vtkXMLImageDataWriter

from mrfoundry.app.file_suffix import file_suffix
from mrfoundry.app.report_export import write_report_bytes
from mrfoundry.project import AnalysisRecord, LoadedProject
from mrfoundry.workflow import load_distance_field

DISTANCE_ARRAY = "distance_m"
"""Name of the cell array: the distance field as stored, in meters. The export does not say whether
it is the distance to the surface or to the nearest outside voxel center
(``distance_reference`` of the results file)."""

UNIT = "m"
VALUES_UNIT_FIELD_DATA = "values_unit"
"""Field data entry: the unit of the values of :data:`DISTANCE_ARRAY`."""
GEOMETRY_UNIT_FIELD_DATA = "geometry_unit"
"""Field data entry: the unit of the image origin and spacing."""
UNIT_FIELD_DATA = "unit"
"""Field data entry: the one unit of everything in the file."""

VTI_SUFFIX = ".vti"

_VTI_END = "</VTKFile>\n"  # the last bytes of a complete file


def export_distance_field_vti(
    loaded: LoadedProject, record: AnalysisRecord, output: Path | str
) -> Path:
    """Write the stored distance field of ``record`` to ``output`` as a ParaView image.

    The file is an ``ImageData`` with one cell per voxel. The image origin is the lower corner
    of the grid (``origin_m``) and its spacing the voxel edges (``spacing_m``); both and the
    cell array :data:`DISTANCE_ARRAY` are in meters, as stored. The array is 0 outside the
    solid, as in the project. It keeps the stored floating-point type (float32 for the
    ``edt`` package), so nothing is rounded.

    The complete content is built in memory, written to a temporary file in the folder of
    ``output`` and moved into place (see
    :func:`mrfoundry.app.report_export.write_report_bytes`). So a failure leaves an existing
    ``output`` unchanged and no partial or temporary file. When ``output`` is a symbolic
    link, the file it points to is written and the link is kept.

    Args:
        loaded: The project the analysis is stored in.
        record: A stored analysis with a results file.
        output: Target path, ending in ``.vti``. An existing file is overwritten. A missing
            folder is created, and stays if the write fails afterwards.

    Returns:
        ``output`` as a path.

    Raises:
        ValueError: ``output`` does not end in ``.vti``, or the analysis has no usable field
            (see :func:`mrfoundry.workflow.load_distance_field`).
        KeyError: The results file is not in the project.
        OSError: The file cannot be written, for example because ``output`` is a folder
            (:class:`IsADirectoryError`), its folder cannot be used or the disk is full. The
            ``filename`` is ``output``.
    """
    path = Path(output)
    if file_suffix(path).lower() != VTI_SUFFIX:
        raise ValueError(f"output must end in {VTI_SUFFIX}, got {path.name!r}")
    field = load_distance_field(loaded, record)
    grid = field.grid
    # VTK stores the cells of an image with x fastest: Fortran order.
    values: NDArray[np.floating] = np.asarray(field.values_m, dtype=field.computed_dtype)
    image = pv.ImageData(
        dimensions=tuple(n + 1 for n in grid.shape),
        spacing=grid.spacing_m,
        origin=grid.origin_m,
    )
    image.cell_data[DISTANCE_ARRAY] = values.ravel(order="F")
    image.field_data[UNIT_FIELD_DATA] = UNIT
    image.field_data[VALUES_UNIT_FIELD_DATA] = UNIT
    image.field_data[GEOMETRY_UNIT_FIELD_DATA] = UNIT
    content = _vti_bytes(image, path)
    try:
        _create_folder(path.parent)
        write_report_bytes(path, content, error_prefix="")
    except OSError as error:
        if error.filename == os.fspath(path):
            raise
        # ``_create_folder`` failed: the error names the folder, not the file.
        reason = error.strerror or str(error)
        raise OSError(error.errno, reason, os.fspath(path)) from error
    return path


def _create_folder(folder: Path) -> None:
    """Create ``folder`` and its parents if missing.

    Raises:
        OSError: The folder cannot be created. The text names the folder.
    """
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except FileExistsError:
        # ``folder`` is a file. ``write_report_bytes`` reports it as "not a directory";
        # "file exists" would read as if the output file were in the way.
        return
    except OSError as error:
        reason = f"its folder {str(folder)!r} cannot be created: {error.strerror}"
        raise OSError(error.errno, reason, os.fspath(folder)) from error


def _vti_bytes(image: pv.ImageData, output: Path) -> bytes:
    """Return the bytes ``image.save`` writes to a ``.vti`` file.

    Raises:
        OSError: VTK did not return a complete file. VTK itself only logs an error, so its
            return value, its error code and the end of the text are checked. The
            ``filename`` is ``output``.
    """
    writer = vtkXMLImageDataWriter()
    writer.SetInputData(image)
    # The settings of ``image.save``. Selecting zlib again is not redundant: it changes the
    # compression level from the one of a new writer, and with it the bytes.
    writer.SetDataModeToBinary()
    writer.SetCompressorTypeToZLib()
    writer.WriteToOutputStringOn()
    written = writer.Write()
    text = str(writer.GetOutputString())
    if written != 1 or writer.GetErrorCode() != 0 or not text.endswith(_VTI_END):
        raise OSError(errno.EIO, "VTK did not write the complete image", os.fspath(output))
    return text.encode("ascii")
