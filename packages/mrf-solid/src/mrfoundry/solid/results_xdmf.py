"""An XDMF description of a results file, so that viewers such as ParaView can open it (ADR 0014).

:func:`save_xdmf_description` writes a small XML file next to a results file. It holds the grid,
the times, the names of the fields and their units, and refers to the datasets of the results
file; it holds no field values. ``docs/solidification-results-format.md`` describes how to open it.

Nothing in mrFOUNDRY reads the description: a missing or outdated one changes nothing for
:func:`~mrfoundry.solid.load_solidification_result`.

XDMF gives a regular grid and its arrays in the order z, y, x, which is the order of the fields in
the results file. The origin and the spacing are x, y, z there and are turned here.
"""

from __future__ import annotations

import contextlib
import os
import re
from collections.abc import Iterable
from pathlib import Path
from typing import Final
from xml.etree import ElementTree

from mrfoundry.core.tempfiles import create_temp_file
from mrfoundry.solid.results_file import FieldLayout, ResultsLayout, read_results_layout

__all__ = ["XDMF_SUFFIX", "save_xdmf_description"]

XDMF_SUFFIX: Final = ".xdmf"
"""Added to the whole name of the results file: ``results.h5`` gets ``results.h5.xdmf``."""

# With some other names the XDMF reader of VTK (9.7.2, and that of ParaView 5.11.2) does not find
# the results file, and then shows wrong values without an error. Seen with a colon, which ends the
# file name in a reference, with letters outside ASCII, with a space at the start and with the bare
# names ``core``, ``file`` and ``gass``, in any case.
_SAFE_NAME_RE: Final = re.compile(r"[A-Za-z0-9_.()+-][A-Za-z0-9_. ()+-]*\.h5")
_START: Final = b"<?xml version='1.0' encoding='utf-8'?>\n<Xdmf "
_NUMBER_TYPES: Final = {"<f8": ("Float", "8"), "|u1": ("UChar", "1")}


def save_xdmf_description(results_path: str | os.PathLike[str]) -> Path:
    """Write the XDMF description of a results file next to it and return its path.

    An older description is replaced as a whole or not at all. The description refers to the
    results file by its name only, so both can be moved together, but not renamed. Write it again
    after the results file has been replaced: with the old one a viewer shows wrong values, often
    without an error.

    No field is read, so damage inside one is not found here, and a viewer would not find it
    either: only :func:`~mrfoundry.solid.load_solidification_result` checks the fields.

    Raises:
        ValueError: viewers may not find a results file with this name, or in this folder, and
            would show wrong values. Nothing is written.
        FileExistsError: something else has the name of the description, such as a results file.
            It is not replaced.
        ImportError, ResultsFileError: h5py is missing, or the file is not a results file that
            :func:`~mrfoundry.solid.load_solidification_result` would open.
        OSError: the results file cannot be read or the description cannot be written.
            ``filename`` is the path of that file, never of the temporary one, which is removed.
    """
    results = Path(results_path)
    if _SAFE_NAME_RE.fullmatch(results.name) is None:
        raise ValueError(
            f"viewers may not find the results file {results.name!r}: rename it so that it ends "
            "with .h5, has only the letters A to Z and a to z, digits, spaces and _ . ( ) + -, "
            "and does not start with a space"
        )
    if os.name != "nt" and "\\" in os.path.abspath(results):
        raise ValueError(f"viewers do not find a file in a folder with a backslash: {results}")
    content = _description(results.name, read_results_layout(results))
    target = results.with_name(results.name + XDMF_SUFFIX)
    _check_target(target)
    try:
        _replace(target, content)
    except OSError as error:
        reason = f"cannot save the XDMF description: {error.strerror or error}"
        raise type(error)(error.errno, reason, str(target)) from error
    return target


def _replace(target: Path, content: bytes) -> None:
    fd, temp_name = create_temp_file(target.parent, prefix=".", suffix=".tmp")
    try:
        with open(fd, "wb") as handle:
            handle.write(content)
        os.replace(temp_name, target)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(temp_name)
        raise


def _check_target(target: Path) -> None:
    if not os.path.lexists(target):
        return
    if target.is_symlink() or not target.is_file():
        raise FileExistsError(f"{target} exists and is not an ordinary file")
    with open(target, "rb") as handle:
        if handle.read(len(_START)) != _START:
            raise FileExistsError(f"{target} exists and is not a description of mrFOUNDRY")


def _description(results_name: str, layout: ResultsLayout) -> bytes:
    root = ElementTree.Element("Xdmf", Version="2.0")
    domain = ElementTree.SubElement(root, "Domain")
    run = ElementTree.SubElement(
        domain, "Grid", Name="solidification", GridType="Collection", CollectionType="Temporal"
    )
    for index, time_s in enumerate(layout.output_time_s):
        grid = ElementTree.SubElement(run, "Grid", Name="cells", GridType="Uniform")
        ElementTree.SubElement(grid, "Time", Value=repr(time_s))
        points = _numbers(count + 1 for count in reversed(layout.shape))
        ElementTree.SubElement(grid, "Topology", TopologyType="3DCoRectMesh", Dimensions=points)
        geometry = ElementTree.SubElement(grid, "Geometry", GeometryType="ORIGIN_DXDYDZ")
        for point in (layout.origin_m, layout.spacing_m):
            item = ElementTree.SubElement(
                geometry, "DataItem", Dimensions="3", NumberType="Float", Precision="8"
            )
            item.set("Format", "XML")
            item.text = _numbers(reversed(point))
        for name, field in layout.fields.items():
            attribute = ElementTree.SubElement(
                grid, "Attribute", Name=name, AttributeType="Scalar", Center="Cell"
            )
            ElementTree.SubElement(attribute, "Information", Name="units", Value=field.unit)
            _add_values(attribute, f"{results_name}:/{name}", field, layout, index)
    ElementTree.indent(root)
    text: bytes = ElementTree.tostring(root, encoding="utf-8", xml_declaration=True)
    return text + b"\n"


def _add_values(
    parent: ElementTree.Element,
    reference: str,
    field: FieldLayout,
    layout: ResultsLayout,
    index: int,
) -> None:
    """Refer to a field, or to its part at the output ``index``."""
    cells = _numbers(reversed(layout.shape))
    stored = cells
    if field.per_output:
        parent = ElementTree.SubElement(parent, "DataItem", ItemType="HyperSlab", Dimensions=cells)
        part = ElementTree.SubElement(
            parent, "DataItem", Dimensions="3 4", NumberType="Int", Format="XML"
        )
        part.text = f"{index} 0 0 0 1 1 1 1 1 {cells}"  # start, stride and count of each axis
        stored = f"{len(layout.output_time_s)} {cells}"
    number_type, precision = _NUMBER_TYPES[field.dtype]
    item = ElementTree.SubElement(
        parent, "DataItem", Dimensions=stored, NumberType=number_type, Precision=precision
    )
    item.set("Format", "HDF")
    item.text = reference


def _numbers(values: Iterable[float]) -> str:
    return " ".join(map(repr, values))
