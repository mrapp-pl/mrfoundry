"""Solids for several cylindrical risers, separately or fused with the casting.

All lengths are in meters (AGENTS.md rule 1). :class:`CylinderRiserGeometry` is the
placement of one riser inside ``mrf-cad``; it is not a tool contract and is not stored in
the project file. :func:`build_risers` and :func:`riser_solids_from_specs` take the shared
contract :class:`mrfoundry.core.risers.RiserSpec` instead and map it to
:class:`CylinderRiserGeometry`.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from OCP.BRep import BRep_Builder
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
from OCP.TopAbs import TopAbs_SOLID
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS_Compound, TopoDS_Shape, TopoDS_Solid

from mrfoundry.cad.solids import (
    Vector3,
    fuse_with_casting,
    is_valid,
    make_cylindrical_riser,
    shape_signature,
)
from mrfoundry.core.risers import RiserSpec

__all__ = [
    "CylinderRiserGeometry",
    "build_risers",
    "casting_with_risers",
    "geometry_from_spec",
    "riser_solids",
    "riser_solids_from_specs",
]


@dataclass(frozen=True)
class CylinderRiserGeometry:
    """Geometry and placement of one cylindrical riser.

    The fields are the arguments of :func:`mrfoundry.cad.solids.make_cylindrical_riser`.

    Attributes:
        d_m: riser body diameter.
        h_m: riser body height.
        neck_d_m: neck diameter.
        neck_h_m: neck height; ``0`` means no neck.
        position_m: center of the neck base, the point where the riser meets the casting.
        axis: direction from the casting into the riser; any non-zero length.
    """

    d_m: float
    h_m: float
    neck_d_m: float
    neck_h_m: float
    position_m: Vector3
    axis: Vector3

    def solid(self) -> TopoDS_Solid:
        """Build this riser with :func:`make_cylindrical_riser`."""
        return make_cylindrical_riser(
            self.d_m, self.h_m, self.neck_d_m, self.neck_h_m, self.position_m, self.axis
        )


def _has_solid(shape: TopoDS_Shape) -> bool:
    return bool(TopExp_Explorer(shape, TopAbs_SOLID).More())


def _index_labels(count: int) -> list[str]:
    """Name risers by their index in the sequence: ``riser 0``, ``riser 1``, ..."""
    return [f"riser {index}" for index in range(count)]


def _build_and_check_overlaps(
    risers: Sequence[CylinderRiserGeometry], labels: Sequence[str]
) -> list[TopoDS_Solid]:
    """Build every riser; raise ``ValueError`` naming both risers when two overlap.

    ``labels[i]`` names ``risers[i]`` in the error messages.

    Two risers overlap when the boolean intersection of the whole riser solids contains a
    solid, also when that part lies inside the casting. Risers that only touch (share a
    face, an edge or a point) do not overlap.
    """
    solids: list[TopoDS_Solid] = []
    for label, riser in zip(labels, risers, strict=True):
        try:
            solids.append(riser.solid())
        except ValueError as error:
            raise ValueError(f"{label}: {error}") from error
    for first in range(len(solids)):
        for second in range(first + 1, len(solids)):
            common = BRepAlgoAPI_Common(solids[first], solids[second])
            if not common.IsDone():
                raise RuntimeError(
                    f"OCCT boolean intersection failed for {labels[first]} and {labels[second]}"
                )
            if _has_solid(common.Shape()):
                raise ValueError(f"{labels[first]} and {labels[second]} overlap")
    return solids


def _compound_of(solids: Sequence[TopoDS_Solid]) -> TopoDS_Compound:
    compound = TopoDS_Compound()
    builder = BRep_Builder()
    builder.MakeCompound(compound)
    for solid in solids:
        builder.Add(compound, solid)
    return compound


def riser_solids(risers: Sequence[CylinderRiserGeometry]) -> TopoDS_Compound:
    """Build the risers as separate solids in one compound, in the order given.

    This is for projects without a B-rep casting, for example a casting read from STL.
    An empty ``risers`` gives an empty compound.

    Raises:
        ValueError: a riser has invalid dimensions, or two risers overlap; the message
            names the riser indices.
        RuntimeError: an OCCT boolean operation fails.
    """
    return _compound_of(_build_and_check_overlaps(risers, _index_labels(len(risers))))


def casting_with_risers(
    casting: TopoDS_Shape, risers: Sequence[CylinderRiserGeometry]
) -> TopoDS_Solid:
    """Fuse the risers with the casting, one after another, into one solid.

    Each riser must touch the casting itself, not only another riser, so that the union of
    the casting and that riser alone is one solid: contact along a face or a volume. A
    riser that meets the casting only along a line or at a point does not touch it. A
    riser that lies inside the casting is accepted and adds no volume. After each union
    the result is checked to be valid and a single solid.

    Raises:
        ValueError: ``casting`` is not one valid solid, ``risers`` is empty, a riser has
            invalid dimensions, two risers overlap, a riser does not touch the casting,
            or a union is not one valid solid; the message names the riser index.
        RuntimeError: an OCCT boolean operation fails.
    """
    return _fuse_risers(casting, risers, _index_labels(len(risers)))


def _fuse_risers(
    casting: TopoDS_Shape, risers: Sequence[CylinderRiserGeometry], labels: Sequence[str]
) -> TopoDS_Solid:
    """The body of :func:`casting_with_risers`; ``labels[i]`` names ``risers[i]``."""
    if not is_valid(casting) or shape_signature(casting).solids != 1:
        raise ValueError("the casting must be one valid solid")
    if not risers:
        raise ValueError("risers must contain at least one riser")
    solids = _build_and_check_overlaps(risers, labels)
    for label, riser in zip(labels, solids, strict=True):
        try:
            fuse_with_casting(casting, riser)
        except ValueError as error:
            raise ValueError(f"{label} does not touch the casting: {error}") from error

    # ``risers`` is not empty, so the loop assigns ``fused`` at least once.
    shape: TopoDS_Shape = casting
    for label, riser in zip(labels, solids, strict=True):
        try:
            fused: TopoDS_Solid = fuse_with_casting(shape, riser)
        except ValueError as error:
            raise ValueError(f"fusing {label} with the casting: {error}") from error
        if not is_valid(fused) or shape_signature(fused).solids != 1:
            raise ValueError(f"fusing {label} with the casting gave an invalid solid")
        shape = fused
    return fused


def geometry_from_spec(spec: RiserSpec) -> CylinderRiserGeometry:
    """Map a :class:`RiserSpec` (version 1) to a :class:`CylinderRiserGeometry`.

    ``body_d_m`` and ``body_h_m`` become ``d_m`` and ``h_m``, ``placement.base_m`` becomes
    ``position_m`` and ``placement.axis`` becomes ``axis``. A neck gives ``neck_d_m`` and
    ``neck_h_m``; a riser without a neck (``neck=None``) gets ``neck_h_m = 0`` and
    ``neck_d_m = body_d_m``, which :func:`make_cylindrical_riser` builds as the body alone,
    with its base at ``placement.base_m``. ``kind`` and ``sleeve_id`` do not change the
    geometry in version 1.
    """
    dimensions = spec.dimensions
    neck = dimensions.neck
    return CylinderRiserGeometry(
        d_m=dimensions.body_d_m,
        h_m=dimensions.body_h_m,
        neck_d_m=dimensions.body_d_m if neck is None else neck.d_m,
        neck_h_m=0.0 if neck is None else neck.h_m,
        position_m=spec.placement.base_m,
        axis=spec.placement.axis,
    )


def _geometries_and_labels(
    specs: Sequence[RiserSpec],
) -> tuple[list[CylinderRiserGeometry], list[str]]:
    """Map the specs and name each riser by its ``id``; reject duplicate ids."""
    seen: set[str] = set()
    for spec in specs:
        if spec.id in seen:
            raise ValueError(f"duplicate riser id {spec.id!r}")
        seen.add(spec.id)
    return [geometry_from_spec(spec) for spec in specs], [f"riser {spec.id!r}" for spec in specs]


def build_risers(casting: TopoDS_Shape, specs: Sequence[RiserSpec]) -> TopoDS_Solid:
    """Fuse the risers described by ``specs`` with a B-rep casting into one solid.

    Each spec is mapped with :func:`geometry_from_spec` and the risers are fused with
    :func:`casting_with_risers`, with the same rules: every riser must touch the casting
    itself, risers must not overlap, and each union must be one valid solid. ``kind`` and
    ``sleeve_id`` do not change the geometry in version 1. Lengths are in meters.

    Raises:
        ValueError: two specs have the same ``id``, ``casting`` is not one valid solid,
            ``specs`` is empty, a riser has invalid dimensions, two risers overlap, a
            riser does not touch the casting, or a union is not one valid solid; the
            message names the riser by its ``id``.
        RuntimeError: an OCCT boolean operation fails.
    """
    geometries, labels = _geometries_and_labels(specs)
    return _fuse_risers(casting, geometries, labels)


def riser_solids_from_specs(specs: Sequence[RiserSpec]) -> TopoDS_Compound:
    """Build the risers described by ``specs`` as separate solids in one compound.

    This is :func:`riser_solids` for :class:`RiserSpec` input, for a casting without a
    B-rep (for example one read from STL). Each spec is mapped with
    :func:`geometry_from_spec`; the solids are in the order of ``specs``, and an empty
    ``specs`` gives an empty compound. ``kind`` and ``sleeve_id`` do not change the
    geometry in version 1. Lengths are in meters.

    Raises:
        ValueError: two specs have the same ``id``, a riser has invalid dimensions, or two
            risers overlap; the message names the riser by its ``id``.
        RuntimeError: an OCCT boolean operation fails.
    """
    geometries, labels = _geometries_and_labels(specs)
    return _compound_of(_build_and_check_overlaps(geometries, labels))
