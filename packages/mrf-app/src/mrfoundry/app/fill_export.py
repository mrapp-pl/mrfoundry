"""Export the order of filling to a ParaView ``.vti`` file.

One cell per voxel, as :mod:`mrfoundry.app.field_export` writes the distance field, in SI units:
:data:`FILL_TIME_ARRAY` in seconds and :data:`POURED_SHARE_ARRAY` from 0 to 1, both NaN outside the
metal and where no metal arrives. The threshold filter of ParaView on either array shows the filling
as an animation. The field data of the file says that it is an approximate preview.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Final

import numpy as np
import pyvista as pv

from mrfoundry.analysis.fill_order import FILL_ORDER_METHOD, FILL_ORDER_VERSION
from mrfoundry.app.field_export import GEOMETRY_UNIT_FIELD_DATA, _vti_bytes
from mrfoundry.app.report_export import write_report_bytes

if TYPE_CHECKING:
    from mrfoundry.analysis.fill_order import FillOrder

__all__ = ["FILL_TIME_ARRAY", "POURED_SHARE_ARRAY", "write_fill_order_vti"]

FILL_TIME_ARRAY: Final = "fill_time_s"
"""Cell array: when the metal level stands at the middle of the voxel, for the given flow."""

POURED_SHARE_ARRAY: Final = "poured_share"
"""Cell array: the part of the metal that is poured by then."""


def write_fill_order_vti(order: FillOrder, output: Path) -> None:
    """Write ``order`` to ``output``, replacing it atomically.

    Raises:
        OSError: The file cannot be written.
    """
    grid = order.grid
    image = pv.ImageData(
        dimensions=tuple(n + 1 for n in grid.shape), spacing=grid.spacing_m, origin=grid.origin_m
    )
    # VTK stores the cells of an image with x fastest: Fortran order.
    times = order.fill_time_s.ravel(order="F")
    image.cell_data[FILL_TIME_ARRAY] = times.astype(np.float32)
    image.cell_data[POURED_SHARE_ARRAY] = (times / order.end_time_s).astype(np.float32)
    image.field_data["result"] = "order of filling, preview (approximate)"
    image.field_data["method"] = f"{FILL_ORDER_METHOD} v{FILL_ORDER_VERSION}"
    image.field_data["flow_m3_per_s"] = [order.flow_m3_per_s]
    image.field_data[GEOMETRY_UNIT_FIELD_DATA] = "m"
    write_report_bytes(output, _vti_bytes(image, output), error_prefix="")
