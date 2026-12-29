"""The length unit of a STEP file: what the file declares and what OCCT does without one.

Holds :class:`StepLengthUnit`, the search for the unit of the geometric contexts
(:func:`_declared_length_unit`), the replacement of contexts OCCT does not resolve, and the
check for numbers that OCCT took as meters (:func:`_some_numbers_in_meters`).
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
from OCP.gp import gp_Pnt, gp_Trsf
from OCP.STEPConstruct import STEPConstruct_UnitContext
from OCP.STEPControl import STEPControl_Reader
from OCP.StepGeom import (
    StepGeom_Axis2Placement3d,
    StepGeom_CartesianTransformationOperator3d,
    StepGeom_GeometricRepresentationContext,
    StepGeom_GeometricRepresentationContextAndGlobalUnitAssignedContext,
    StepGeom_GeomRepContextAndGlobUnitAssCtxAndGlobUncertaintyAssCtx,
)
from OCP.StepRepr import (
    StepRepr_MappedItem,
    StepRepr_Representation,
    StepRepr_RepresentationContext,
    StepRepr_RepresentationRelationshipWithTransformation,
    StepRepr_ShapeRepresentationRelationship,
)
from OCP.StepShape import StepShape_ShapeDefinitionRepresentation, StepShape_ShapeRepresentation
from OCP.TCollection import TCollection_HAsciiString
from OCP.TopoDS import TopoDS_Shape

from mrfoundry.cad.step_entities import _mapped_items
from mrfoundry.core.units import LENGTH_UNITS, length_unit_scale_to_m, m_to_mm, mm_to_m

# OCCT expresses the length unit of a shape as the size of that unit in millimeters; the
# shapes inside mrFOUNDRY are in meters, so their unit is one meter in millimeters.
_SHAPE_UNIT_MM = m_to_mm(1.0)
# Relative tolerance for recognizing a declared unit as one of the known length units.
_UNIT_MATCH_RTOL = 1e-9
# A name of a unit that a message may quote: at most 20 letters and blanks, a letter first.
# Enough for a real unit ("us survey foot"), too short for a sentence. No digits: a message must
# not show a number that only the file states (#3080). Not a physical constant.
_PLAIN_UNIT_NAME = re.compile(r"[a-z][a-z ]{0,19}")

# The OCCT classes of a geometric context that assigns units: with an uncertainty block
# (``GLOBAL_UNCERTAINTY_ASSIGNED_CONTEXT``, as OCCT itself writes) and without one.
type _UnitContext = (
    StepGeom_GeomRepContextAndGlobUnitAssCtxAndGlobUncertaintyAssCtx
    | StepGeom_GeometricRepresentationContextAndGlobalUnitAssignedContext
)
_UNIT_CONTEXT_TYPES = (
    StepGeom_GeomRepContextAndGlobUnitAssCtxAndGlobUncertaintyAssCtx,
    StepGeom_GeometricRepresentationContextAndGlobalUnitAssignedContext,
)


@dataclass(frozen=True)
class StepLengthUnit:
    """The length unit declared in a STEP file.

    Attributes:
        name: ``"mm"``, ``"cm"``, ``"m"`` or ``"in"`` when the unit is one of those,
            otherwise the lower-case name from the file, e.g. ``"foot"``. That name can be any
            text of any length; a message quotes :attr:`message_name` instead.
        scale_to_m: Length of one file unit in meters.
        declared: ``False`` when no context used by a shape representation declares a
            usable length unit. The coordinates are then taken in an assumed unit:
            millimeters, or the ``assumed_unit`` given to
            :func:`~mrfoundry.cad.step_io.read_step_with_unit`; ``name`` and ``scale_to_m``
            describe that assumed unit.
        consistent: ``False`` when representations in the file declare different units.
            OCCT converts each representation with its own unit; ``name`` and
            ``scale_to_m`` describe the first one.
        partly_declared: ``True`` when some shape representations reference a context
            with a usable length unit and others reference one without. ``name`` and
            ``scale_to_m`` describe the declared unit. :func:`_some_numbers_in_meters` says
            in which unit the others are read.
        partly_in_meters: ``True`` when the numbers of a shape without a length unit were
            taken as meters, so a part drawn in millimeters comes out 1000 times too large.
            Only for a partly declared file. ``False`` when the numbers without a unit were
            read in the unit of other parts, for example the positions in an assembly.
    """

    name: str
    scale_to_m: float
    declared: bool = True
    consistent: bool = True
    partly_declared: bool = False
    partly_in_meters: bool = False

    @property
    def message_name(self) -> str:
        """The unit for a message: ``name`` when it is short and plain, else the scale.

        The limit keeps long texts, punctuation (#2994) and digits (#3080) of the file out of a
        message; a few plain words without a number still pass. The scale is also given when the
        file calls a unit of another size ``MM``, for example. ``name`` itself stays as it is,
        because a project stores it and is refused when reading its model again gives another one.
        """
        if not _PLAIN_UNIT_NAME.fullmatch(self.name):
            return _scale_name(self.scale_to_m)
        if self.name in LENGTH_UNITS and not math.isclose(
            self.scale_to_m, length_unit_scale_to_m(self.name), rel_tol=_UNIT_MATCH_RTOL
        ):
            return _scale_name(self.scale_to_m)
        return self.name


def _scaled(shape: TopoDS_Shape, factor: float) -> TopoDS_Shape:
    """Return a copy of ``shape`` scaled by ``factor`` about the origin."""
    transformation = gp_Trsf()
    transformation.SetScale(gp_Pnt(0.0, 0.0, 0.0), factor)
    return BRepBuilderAPI_Transform(shape, transformation, True).Shape()


def _shape_contexts(reader: STEPControl_Reader) -> list[StepRepr_RepresentationContext | None]:
    """Distinct contexts referenced by the shape representations of the file.

    OCCT converts the coordinates of each shape representation with the unit of the context
    it references; a context no shape representation references does not affect the shape.
    """
    model = reader.StepModel()
    contexts: list[StepRepr_RepresentationContext | None] = []
    for index in range(1, model.NbEntities() + 1):
        entity = model.Value(index)
        if not isinstance(entity, StepShape_ShapeRepresentation):
            continue
        context = entity.ContextOfItems()
        # OCP returns the same Python object for the same OCCT entity while it is alive (the
        # list keeps it alive). ``model.Number`` cannot be used: it returned 0 for every
        # entity with the OCP build in uv.lock.
        # A shape representation whose context OCCT could not resolve (``None``, e.g. a
        # complex entity of an unregistered combination) has no usable unit either.
        if context is None or not any(context is seen for seen in contexts):
            contexts.append(context)
    return contexts


class _InvalidLengthFactorError(Exception):
    """OCCT computed a length unit factor that is zero, negative or not finite."""

    def __init__(self, factor_mm: float) -> None:
        super().__init__(factor_mm)
        self.factor_mm = factor_mm


def _length_factor_mm(context: StepRepr_RepresentationContext | None) -> float | None:
    """The length unit of a context in millimeters as OCCT computes it; None without a unit."""
    if not isinstance(context, _UNIT_CONTEXT_TYPES):
        return None
    units = STEPConstruct_UnitContext()
    # The status is ignored on purpose: it is not 0 when the context also assigns a unit
    # other than a length or an angle (e.g. a mass), yet OCCT applies LengthFactor() then.
    units.ComputeFactors(context.GlobalUnitAssignedContext())
    return units.LengthFactor() if units.LengthDone() else None


def _declared_length_unit(reader: STEPControl_Reader) -> StepLengthUnit:
    """Find the length unit of the geometric contexts the shapes in a parsed STEP file use.

    A context assigns a unit with or without an uncertainty block; OCCT parses the two forms
    as different classes (:data:`_UNIT_CONTEXT_TYPES`) and applies the unit in both. OCCT
    computes the conversion factor of each context's unit (SI units with a prefix and
    conversion-based units such as the inch) as millimeters per file unit.

    Raises:
        _InvalidLengthFactorError: OCCT computed the length factor of a context, but it is
            zero, negative or not finite.
    """
    factors_mm: list[float] = []
    undeclared = 0
    for context in _shape_contexts(reader):
        factor_mm = _length_factor_mm(context)
        if factor_mm is None:
            undeclared += 1
            continue
        # OCCT applies a computed factor in the transfer whatever its value, so a zero,
        # negative or non-finite one is not an undeclared unit: scaling the shape again with
        # the assumed unit would give it the wrong size (#1198).
        if not (math.isfinite(factor_mm) and factor_mm > 0):
            raise _InvalidLengthFactorError(factor_mm)
        factors_mm.append(factor_mm)
    if not factors_mm:
        return StepLengthUnit(name="mm", scale_to_m=mm_to_m(1.0), declared=False)
    scale_to_m = mm_to_m(factors_mm[0])
    consistent = all(
        math.isclose(factor, factors_mm[0], rel_tol=_UNIT_MATCH_RTOL) for factor in factors_mm
    )
    return StepLengthUnit(
        name=_unit_name(scale_to_m, reader),
        scale_to_m=scale_to_m,
        consistent=consistent,
        partly_declared=undeclared > 0,
    )


def _replace_unresolved_contexts(reader: STEPControl_Reader) -> None:
    """Give the shape representations with an unresolved context one without units (#2295).

    OCCT does not resolve some contexts (``ContextOfItems`` is ``None``), for example the
    complex entity ``( GEOMETRIC_REPRESENTATION_CONTEXT(3) REPRESENTATION_CONTEXT(...) )``. It
    then drops the component of an assembly without a message, and reads the positions of the
    parts in an assembly as meters. With the context set here the component is built, and the
    representation is read as if the file had the simple entity
    ``GEOMETRIC_REPRESENTATION_CONTEXT('','',3)`` there; :func:`_some_numbers_in_meters` says
    in which unit.
    """
    context = StepGeom_GeometricRepresentationContext()
    context.Init(TCollection_HAsciiString(""), TCollection_HAsciiString(""), 3)
    model = reader.StepModel()
    for index in range(1, model.NbEntities() + 1):
        entity = model.Value(index)
        if isinstance(entity, StepShape_ShapeRepresentation) and entity.ContextOfItems() is None:
            entity.SetContextOfItems(context)


def _some_numbers_in_meters(entities: list[object], built: set[int]) -> bool:
    """Whether OCCT took numbers of a shape representation without a length unit as meters.

    What OCCT does with such a representation was measured with the OCP build in uv.lock:

    - A context with units but without a length: always meters.
    - A context without units: the geometry is in meters, unless only a ``MAPPED_ITEM`` of a
      representation with a unit places it; then it is in that unit. The position of a part
      in an assembly is in the unit of the representation of the part that the placement
      names. If that one has no unit either, the position is in meters, and so is always the
      origin of a part without a unit. A position given by a
      ``CARTESIAN_TRANSFORMATION_OPERATOR_3D`` is in meters too.

    When it depends on the order in which OCCT builds the shapes, the answer is True.

    ``entities`` and ``built`` are the result of
    :func:`~mrfoundry.cad.step_dropped_solids._transfer_results`. A representation that no
    product uses is not read, so it does not count.
    """
    declared: set[int] = set()
    without: list[StepShape_ShapeRepresentation] = []
    placed_by: dict[int, list[StepRepr_Representation]] = {}
    placements: list[StepRepr_RepresentationRelationshipWithTransformation] = []
    # Representations OCCT can build without a mapped item.
    own_shape: set[int] = set()
    for entity in entities:
        if isinstance(entity, StepShape_ShapeRepresentation):
            if _length_factor_mm(entity.ContextOfItems()) is None:
                without.append(entity)
            else:
                declared.add(id(entity))
            if id(entity) in built:
                for _item, mapped in _mapped_items(entity):
                    placed_by.setdefault(id(mapped), []).append(entity)
        elif isinstance(entity, StepRepr_RepresentationRelationshipWithTransformation):
            placements.append(entity)
        elif isinstance(entity, StepRepr_ShapeRepresentationRelationship):
            own_shape.update((id(entity.Rep1()), id(entity.Rep2())))
        elif isinstance(entity, StepShape_ShapeDefinitionRepresentation):
            own_shape.add(id(entity.UsedRepresentation()))

    tied: set[int] = set()
    for placement in placements:
        part, assembly = id(placement.Rep1()), id(placement.Rep2())
        tied.update((part, assembly))
        operator = placement.TransformationOperator().ItemDefinedTransformation()
        if operator is None:  # a CARTESIAN_TRANSFORMATION_OPERATOR_3D
            if part not in declared or assembly not in declared:
                return True
            continue
        if part in declared:
            continue
        if _is_away_from_origin(operator.TransformItem1()) or (
            assembly not in declared and _is_away_from_origin(operator.TransformItem2())
        ):
            return True

    def in_unit_of_placing(representation: StepRepr_Representation) -> bool:
        pending, seen = [representation], {id(representation)}
        while pending:
            key = id(pending.pop())
            placing = placed_by.get(key, [])
            if not placing or key in own_shape or key in tied:
                return False
            for shape in placing:
                if id(shape) in declared or id(shape) in seen:
                    continue
                if isinstance(shape.ContextOfItems(), _UNIT_CONTEXT_TYPES):
                    return False
                seen.add(id(shape))
                pending.append(shape)
        return True

    for representation in without:
        key = id(representation)
        if isinstance(representation.ContextOfItems(), _UNIT_CONTEXT_TYPES):
            if key in built or key in tied:
                return True
            continue
        if key not in built:
            continue
        if any(
            isinstance(item.MappingTarget(), StepGeom_CartesianTransformationOperator3d)
            for item, _mapped in _mapped_items(representation)
        ):
            return True
        items = map(representation.ItemsValue, range(1, representation.NbItems() + 1))
        if any(
            id(item) in built and not isinstance(item, StepRepr_MappedItem) for item in items
        ) and not in_unit_of_placing(representation):
            return True
    return False


def _is_away_from_origin(placement: object) -> bool:
    if not isinstance(placement, StepGeom_Axis2Placement3d):
        return False
    point = placement.Location()
    return any(point.CoordinatesValue(number) != 0.0 for number in (1, 2, 3))


def _unit_name(scale_to_m: float, reader: STEPControl_Reader) -> str:
    """Short name of a known unit, else the name the file uses, else the scale itself."""
    for unit in LENGTH_UNITS:
        if math.isclose(scale_to_m, length_unit_scale_to_m(unit), rel_tol=_UNIT_MATCH_RTOL):
            return unit
    names = _file_length_unit_names(reader)
    if len(names) == 1:
        return names[0].lower()
    return _scale_name(scale_to_m)


def _scale_name(scale_to_m: float) -> str:
    return f"{scale_to_m:.12g} m"


def _file_length_unit_names(reader: STEPControl_Reader) -> list[str]:
    try:
        from OCP.collections import Sequence_TCollection_AsciiString as Sequence
    except ImportError:  # the sequence type lives elsewhere in older OCP builds
        return []
    lengths, angles, solid_angles = Sequence(), Sequence(), Sequence()
    reader.FileUnits(lengths, angles, solid_angles)
    return sorted({lengths.Value(i).ToCString() for i in range(1, lengths.Length() + 1)})
