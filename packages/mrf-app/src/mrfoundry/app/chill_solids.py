"""The solids of the chills of the panel "Chills", built with ``mrfoundry.cad.chills``.

``mrfoundry.cad`` loads OCP, so the functions import it only when they are called. There is no Qt
here.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING, Any

from mrfoundry.app.chill_geometry import length_direction
from mrfoundry.app.chill_record import BlockChill, Chill

if TYPE_CHECKING:
    from mrfoundry.cad import ChillGeometry

__all__ = ["chill_geometry", "solids_of_chills"]


def chill_geometry(chill: Chill) -> ChillGeometry:
    """Return what ``mrfoundry.cad`` builds for ``chill``.

    Raises:
        PartError: The direction out of the metal is the zero vector.
    """
    from mrfoundry.cad import BlockChillGeometry, CylinderChillGeometry

    if isinstance(chill, BlockChill):
        return BlockChillGeometry(
            length_m=chill.length_m,
            width_m=chill.width_m,
            thickness_m=chill.thickness_m,
            contact_m=chill.contact_m,
            out=chill.out,
            along=length_direction(chill.out, chill.turn_rad),
        )
    return CylinderChillGeometry(
        diameter_m=chill.diameter_m,
        length_m=chill.length_m,
        contact_m=chill.contact_m,
        out=chill.out,
    )


def solids_of_chills(chills: Iterable[Chill]) -> dict[str, Any]:
    """Build every chill and return the solids by the names of the chills, in the same order.

    A solid is a ``TopoDS_Solid``; ``mrf-app`` names no type of OCP.

    Raises:
        ValueError: Two chills have the same name, or one cannot exist; the message names it.
        RuntimeError: OCCT fails to build a chill; the message names it.
    """
    from mrfoundry.cad import chill_solids

    geometries: dict[str, ChillGeometry] = {}
    for chill in chills:
        if chill.name in geometries:
            raise ValueError(f"two chills have the name {chill.name}")
        geometries[chill.name] = chill_geometry(chill)
    return chill_solids(geometries)
