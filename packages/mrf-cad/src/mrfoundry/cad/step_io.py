"""STEP import and export.

Shapes inside mrFOUNDRY are in meters (SI, AGENTS.md rule 1). STEP files are written in
millimeters, the unit CAD programs expect. The conversion happens only here, at the
import/export boundary:

- :func:`read_step` tells the OCCT reader to return the shape in meters, whatever length
  unit the file declares.
- :func:`write_step` tells the OCCT writer that the shape is in meters and that the file
  must be written in millimeters.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from OCP.IFSelect import IFSelect_RetDone
from OCP.Interface import Interface_Static
from OCP.STEPControl import STEPControl_AsIs, STEPControl_Reader, STEPControl_Writer
from OCP.TopoDS import TopoDS_Shape

__all__ = ["StepError", "StepSchema", "read_step", "write_step"]

StepSchema = Literal["AP214", "AP242"]
"""STEP application protocols supported by :func:`write_step`."""

# Values of the OCCT ``write.step.schema`` parameter for each supported protocol.
_OCCT_SCHEMA: dict[str, str] = {
    "AP214": "AP214IS",
    "AP242": "AP242DIS",
}

# OCCT expresses the length unit of a shape as the size of that unit in millimeters.
_MM_PER_M = 1000.0
_FILE_LENGTH_UNIT = "MM"


class StepError(RuntimeError):
    """A STEP file could not be read or written."""


def read_step(path: str | Path) -> TopoDS_Shape:
    """Read a STEP file and return its geometry as one OCCT shape in meters.

    The length unit declared in the file (for example millimeters or meters) is converted
    to meters by the OCCT reader.

    Raises:
        FileNotFoundError: the file does not exist.
        StepError: the file cannot be parsed or contains no transferable shape.
    """
    file_path = Path(path)
    if not file_path.is_file():
        raise FileNotFoundError(f"STEP file not found: {file_path}")

    reader = STEPControl_Reader()
    if reader.ReadFile(str(file_path)) != IFSelect_RetDone:
        raise StepError(f"cannot parse STEP file: {file_path}")
    # Must be set after ReadFile: the reader then scales the file units to meters.
    reader.SetSystemLengthUnit(_MM_PER_M)
    if reader.TransferRoots() == 0 or reader.NbShapes() == 0:
        raise StepError(f"STEP file contains no transferable shape: {file_path}")
    shape = reader.OneShape()
    if shape.IsNull():
        raise StepError(f"STEP file produced an empty shape: {file_path}")
    return shape


def write_step(shape: TopoDS_Shape, path: str | Path, schema: StepSchema = "AP214") -> None:
    """Write ``shape`` (in meters) to a STEP file in millimeters.

    Args:
        shape: the shape to export, in meters.
        path: the output file; its parent directory must exist.
        schema: ``"AP214"`` or ``"AP242"``.

    The OCCT writer is configured through process-wide parameters. They are restored
    after the call, but the function is not thread-safe.

    Raises:
        ValueError: unsupported schema or empty shape.
        StepError: OCCT fails to translate or write the shape.
    """
    if schema not in _OCCT_SCHEMA:
        raise ValueError(f"unsupported STEP schema {schema!r}; use one of {sorted(_OCCT_SCHEMA)}")
    if shape.IsNull():
        raise ValueError("cannot write an empty shape")

    file_path = Path(path)
    writer = STEPControl_Writer()
    saved = {
        name: Interface_Static.CVal_s(name) for name in ("write.step.schema", "write.step.unit")
    }
    try:
        Interface_Static.SetCVal_s("write.step.schema", _OCCT_SCHEMA[schema])
        Interface_Static.SetCVal_s("write.step.unit", _FILE_LENGTH_UNIT)
        # The shape is in meters; the writer converts it to the file unit.
        writer.Model().SetLocalLengthUnit(_MM_PER_M)
        if writer.Transfer(shape, STEPControl_AsIs) != IFSelect_RetDone:
            raise StepError(f"cannot translate shape to STEP {schema}")
        if writer.Write(str(file_path)) != IFSelect_RetDone:
            raise StepError(f"cannot write STEP file: {file_path}")
    finally:
        for name, value in saved.items():
            Interface_Static.SetCVal_s(name, value)
