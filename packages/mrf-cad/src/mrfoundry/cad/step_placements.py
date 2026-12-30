"""Placements in a STEP file whose transformation OCCT applies wrong (#1335, #1866, #1896).

:func:`_placement_operator_problems` checks the mapped items and the assembly placements of a
parsed model: a scale, a mirroring, or a placement OCCT does not resolve.
"""

from __future__ import annotations

import math
from collections.abc import Iterator

from OCP.StepData import StepData_StepModel, StepData_UndefinedEntity
from OCP.StepGeom import (
    StepGeom_Axis2Placement3d,
    StepGeom_CartesianTransformationOperator3d,
    StepGeom_Direction,
    StepGeom_GeometricRepresentationContext,
    StepGeom_GeometricRepresentationContextAndParametricRepresentationContext,
)
from OCP.StepRepr import (
    StepRepr_ItemDefinedTransformation,
    StepRepr_MappedItem,
    StepRepr_PropertyDefinitionRepresentation,
    StepRepr_Representation,
    StepRepr_RepresentationRelationship,
    StepRepr_RepresentationRelationshipWithTransformation,
    StepRepr_ShapeRepresentationRelationshipWithTransformation,
)
from OCP.StepShape import (
    StepShape_ContextDependentShapeRepresentation,
    StepShape_FaceBasedSurfaceModel,
    StepShape_ShapeRepresentation,
    StepShape_ShellBasedSurfaceModel,
    StepShape_SolidModel,
    StepShape_TopologicalRepresentationItem,
)
from OCP.StepVisual import StepVisual_StyledItem

from mrfoundry.cad.step_entities import _entity_name, _mapped_items, _type_names
from mrfoundry.cad.step_shape_graph import _AUXILIARY_REPRESENTATIONS
from mrfoundry.cad.step_units import _UNIT_CONTEXT_TYPES

# Relative tolerance for the scale of a transformation operator to count as 1 (no scaling). The
# scale is a plain real in the file; the tolerance only absorbs a scale written with rounding
# (for example ``0.9999999999``), the same relative tolerance as
# :data:`~mrfoundry.cad.step_units._UNIT_MATCH_RTOL`.
_OPERATOR_SCALE_RTOL = 1e-9

# The default axes of a ``CARTESIAN_TRANSFORMATION_OPERATOR_3D`` whose axis is omitted (ISO
# 10303-42, ``base_axis``): x, y and z of the frame of the operator.
_DEFAULT_OPERATOR_AXES = ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))

# The OCCT classes of a geometric context, which states the dimension of its coordinate space.
_GEOMETRIC_CONTEXT_TYPES = (
    *_UNIT_CONTEXT_TYPES,
    StepGeom_GeometricRepresentationContext,
    StepGeom_GeometricRepresentationContextAndParametricRepresentationContext,
)

# The OCCT classes of the items of a representation that hold solids or faces, which are 3D
# whatever the context says.
_SOLID_ITEM_TYPES = (
    StepShape_SolidModel,
    StepShape_ShellBasedSurfaceModel,
    StepShape_FaceBasedSurfaceModel,
    StepShape_TopologicalRepresentationItem,
)

# The STEP names of the entities that tie a representation to a product or to another
# representation, for one OCCT does not resolve; see :func:`_shape_placing_items`.
_TIE_NAMES = frozenset({"PROPERTY_DEFINITION_REPRESENTATION", "REPRESENTATION_RELATIONSHIP"})


def _placement_operator_problems(model: StepData_StepModel) -> list[str]:
    """Placements of ``model`` whose transformation OCCT reads wrong (#1335, #1866, #1896).

    A ``MAPPED_ITEM`` places a representation with its mapping target, and a
    ``REPRESENTATION_RELATIONSHIP_WITH_TRANSFORMATION`` places a component of an assembly with
    its transformation operator. A ``CONTEXT_DEPENDENT_SHAPE_REPRESENTATION`` ties that
    relationship to the component. OCCT builds the shape with the wrong transformation, or
    drops the component, and gives no warning, when:

    - the target or operator is a ``CARTESIAN_TRANSFORMATION_OPERATOR_3D`` that scales or
      mirrors, or whose origin is not a 3D point (:func:`_operator_problems`);
    - OCCT does not resolve the target of the mapped item (it is ``None``), for example an
      operator written as a complex entity: OCCT leaves the whole transformation out;
    - the target of a mapped item that places a 3D shape is of another type, or its origin is not
      one OCCT reads (:func:`_mapped_shape_problems`);
    - the operator of the relationship is something else than a
      ``CARTESIAN_TRANSFORMATION_OPERATOR_3D`` or an ``ITEM_DEFINED_TRANSFORMATION`` between
      two ``AXIS2_PLACEMENT_3D`` that OCCT resolved: OCCT leaves it out too
      (:func:`_relationship_problems`);
    - the relationship that places a component is itself not in the form OCCT reads
      (:func:`_component_problems`).

    A mapped item is checked only if it can place a shape (:func:`_shape_placing_items`): a
    drawing next to the model can show a view or a symbol at a scale (#2290). A target that is
    resolved and is no 3D operator is reported only for a 3D shape (:func:`_is_3d`), because a 2D
    operator is valid in a 2D one. Every assembly placement is checked, also one no shape uses.
    The transformation is not corrected, because OCCT builds the shape.
    """
    problems: list[str] = []
    placing = _shape_placing_items(model)
    placed = _placed_components(model)
    for index in range(1, model.NbEntities() + 1):
        entity = model.Value(index)
        found: list[str] = []
        if isinstance(entity, StepRepr_MappedItem):
            if id(entity) not in placing:
                continue
            target = entity.MappingTarget()
            if target is None:
                found = [
                    "the transformation is missing or OCCT does not resolve it (for example an "
                    "operator written as a complex entity), so OCCT leaves it out"
                ]
            elif isinstance(target, StepGeom_CartesianTransformationOperator3d):
                found = _operator_problems(target)
            elif _maps_3d_shape(entity):
                found = _mapped_shape_problems(entity)
        elif isinstance(entity, StepRepr_RepresentationRelationshipWithTransformation):
            found = _relationship_problems(entity)
        elif isinstance(entity, StepShape_ContextDependentShapeRepresentation):
            found = _component_problems(entity, placed)
        problems.extend(f"{_entity_name(index, entity)}: {problem}" for problem in found)
    return problems


def _shape_placing_items(model: StepData_StepModel) -> dict[int, StepRepr_MappedItem]:
    """The mapped items of ``model`` that can place a shape, by the ``id`` of the Python object.

    OCCT builds a shape only from a mapped item in a shape representation that maps another
    shape representation, and only when the first one is used: a definition
    (``SHAPE_DEFINITION_REPRESENTATION``) or a relationship names it, or a mapped item that
    places a shape maps it. An item in a drawing (``DRAUGHTING_MODEL``) or in a presentation
    view is left out, and so is one in a symbol that only a drawing uses.

    More is returned than OCCT builds, because a shape it leaves out without a message must not
    pass as a drawing. A definition or a relationship counts whatever it belongs to and also when
    OCCT does not resolve it, and in a used representation every mapped item counts: one that is
    styled, and one that maps something OCCT does not follow.

    OCP returns the same Python object for the same OCCT entity while it is alive; ``entities``
    keeps them alive here, and the values of the result keep the items alive.
    """
    entities = [model.Value(index) for index in range(1, model.NbEntities() + 1)]
    pending: list[StepRepr_Representation] = []
    items: list[StepRepr_MappedItem] = []
    for entity in entities:
        if isinstance(entity, StepRepr_PropertyDefinitionRepresentation):
            used = [entity.UsedRepresentation()]
        elif isinstance(entity, StepRepr_RepresentationRelationship):
            used = [entity.Rep1(), entity.Rep2()]
        elif isinstance(entity, StepData_UndefinedEntity):
            names = set(_type_names(entity))
            if not names.isdisjoint(_AUXILIARY_REPRESENTATIONS):
                continue
            references = list(_undefined_references(entity))
            if any("SHAPE_REPRESENTATION" in name for name in names):
                items.extend(item for item in references if isinstance(item, StepRepr_MappedItem))
            if names.isdisjoint(_TIE_NAMES):
                continue
            used = [other for other in references if isinstance(other, StepRepr_Representation)]
        else:
            continue
        pending.extend(
            representation
            for representation in used
            if isinstance(representation, StepShape_ShapeRepresentation)
            or type(representation) is StepRepr_Representation
        )
    placing: dict[int, StepRepr_MappedItem] = {}
    seen: set[int] = set()
    while pending or items:
        while items:
            item = items.pop()
            placing[id(item)] = item
            source = item.MappingSource()
            mapped = source.MappedRepresentation() if source is not None else None
            if mapped is not None:
                pending.append(mapped)
        if pending:
            representation = pending.pop()
            if id(representation) not in seen:
                seen.add(id(representation))
                items.extend(_placed_items(representation))
    return placing


def _placed_items(representation: StepRepr_Representation) -> Iterator[StepRepr_MappedItem]:
    """The mapped items of ``representation``, also those in a ``STYLED_ITEM``."""
    for number in range(1, representation.NbItems() + 1):
        item = representation.ItemsValue(number)
        if isinstance(item, StepVisual_StyledItem):
            item = item.Item()
        if isinstance(item, StepRepr_MappedItem):
            yield item


def _undefined_references(entity: StepData_UndefinedEntity) -> Iterator[object]:
    """The entities that an entity OCCT does not resolve references, also those in its lists."""
    part: StepData_UndefinedEntity | None = entity
    while part is not None:
        content = part.UndefinedContent()
        for number in range(1, content.NbParams() + 1):
            if not content.IsParamEntity(number):
                continue
            reference = content.ParamEntity(number)
            # OCCT keeps a list of parameters as an entity of its own.
            if isinstance(reference, StepData_UndefinedEntity) and reference.IsSub():
                yield from _undefined_references(reference)
            else:
                yield reference
        part = part.Next()


def _maps_3d_shape(item: StepRepr_MappedItem) -> bool:
    """Whether a mapped item places a shape representation with 3D geometry (:func:`_is_3d`)."""
    source = item.MappingSource()
    mapped = source.MappedRepresentation() if source is not None else None
    return isinstance(mapped, StepShape_ShapeRepresentation) and _is_3d(mapped)


def _is_3d(representation: StepRepr_Representation) -> bool:
    """Whether ``representation`` holds 3D geometry: by its context, or by a solid or a face.

    The context alone does not decide: OCCT does not resolve some contexts of a 2D drawing
    (for example one with both units and ``PARAMETRIC_REPRESENTATION_CONTEXT``), and it builds
    a solid also in a 2D context. A solid can be in a representation mapped by this one.
    """
    pending = [representation]
    seen: list[StepRepr_Representation] = []
    while pending:
        current = pending.pop()
        if any(current is other for other in seen):
            continue
        seen.append(current)
        context = current.ContextOfItems()
        if isinstance(context, _GEOMETRIC_CONTEXT_TYPES) and context.CoordinateSpaceDimension() > 2:
            return True
        if any(
            isinstance(current.ItemsValue(number), _SOLID_ITEM_TYPES)
            for number in range(1, current.NbItems() + 1)
        ):
            return True
        pending.extend(mapped for _item, mapped in _mapped_items(current) if mapped is not None)
    return False


def _mapped_shape_problems(item: StepRepr_MappedItem) -> list[str]:
    """Why OCCT leaves out the transformation of a mapped item that places a shape (#1896).

    For a target that is not a ``CARTESIAN_TRANSFORMATION_OPERATOR_3D``. OCCT then reads only
    an ``AXIS2_PLACEMENT_3D``, which it combines with the mapping origin. (With an operator,
    OCCT does not use the mapping origin.)
    """
    target = item.MappingTarget()
    if not isinstance(target, StepGeom_Axis2Placement3d):
        return [
            f"the mapping target is {_kind(target)}, not a CARTESIAN_TRANSFORMATION_OPERATOR_3D "
            f"or an AXIS2_PLACEMENT_3D, so OCCT leaves the transformation out"
        ]
    origin = item.MappingSource().MappingOrigin()
    if not isinstance(origin, StepGeom_Axis2Placement3d):
        return [
            f"the mapping origin is {_kind(origin)}, not an AXIS2_PLACEMENT_3D, so OCCT leaves "
            f"the transformation out"
        ]
    return []


def _placed_components(model: StepData_StepModel) -> dict[int, object]:
    """The product relations of ``model`` that a relationship OCCT reads places, by ``id``.

    A second relationship for the same component that OCCT does not resolve then changes
    nothing. The values keep the Python objects alive, as in :func:`_shape_placing_items`.
    """
    placed: dict[int, object] = {}
    for index in range(1, model.NbEntities() + 1):
        entity = model.Value(index)
        if isinstance(entity, StepShape_ContextDependentShapeRepresentation) and isinstance(
            entity.RepresentationRelation(),
            StepRepr_ShapeRepresentationRelationshipWithTransformation,
        ):
            relation = entity.RepresentedProductRelation()
            if relation is not None:
                placed[id(relation)] = relation
    return placed


def _component_problems(
    component: StepShape_ContextDependentShapeRepresentation, placed: dict[int, object]
) -> list[str]:
    """Why OCCT does not place a component of an assembly with its relationship (#1896).

    OCCT resolves the relationship only as a complex entity of exactly the parts
    ``REPRESENTATION_RELATIONSHIP``, ``REPRESENTATION_RELATIONSHIP_WITH_TRANSFORMATION`` and
    ``SHAPE_REPRESENTATION_RELATIONSHIP``. With another part, for example
    ``GEOMETRIC_REPRESENTATION_RELATIONSHIP``, it drops the component; from a simple
    ``REPRESENTATION_RELATIONSHIP_WITH_TRANSFORMATION`` it leaves the transformation out. A
    relationship that places no component does not change the shape and is not reported, and
    neither is one without a transformation. ``placed`` holds the components that another
    relationship places (:func:`_placed_components`): OCCT skips an unresolved relationship of
    such a component, but a simple one can replace the right placement.
    """
    relationship = component.RepresentationRelation()
    if relationship is None:
        if id(component.RepresentedProductRelation()) in placed:
            return []
        return [
            "the relationship that places the component is missing or OCCT does not resolve it "
            "(for example a complex entity with an extra part), so OCCT drops the component"
        ]
    if isinstance(
        relationship, StepRepr_RepresentationRelationshipWithTransformation
    ) and not isinstance(relationship, StepRepr_ShapeRepresentationRelationshipWithTransformation):
        return [
            "the relationship that places the component is a simple "
            "REPRESENTATION_RELATIONSHIP_WITH_TRANSFORMATION, not one that is also a "
            "SHAPE_REPRESENTATION_RELATIONSHIP, so OCCT leaves the transformation out"
        ]
    return []


def _relationship_problems(
    relationship: StepRepr_RepresentationRelationshipWithTransformation,
) -> list[str]:
    """What OCCT applies wrong in the transformation of an assembly placement (#1866)."""
    operator = relationship.TransformationOperator().Value()
    if isinstance(operator, StepGeom_CartesianTransformationOperator3d):
        return _operator_problems(operator)
    if isinstance(operator, StepRepr_ItemDefinedTransformation):
        return [
            f"item {number} of the transformation is {_kind(item)}, not an AXIS2_PLACEMENT_3D, "
            f"so OCCT leaves the transformation out"
            for number, item in ((1, operator.TransformItem1()), (2, operator.TransformItem2()))
            if not isinstance(item, StepGeom_Axis2Placement3d)
        ]
    return [f"the transformation is {_kind(operator)}, which OCCT leaves out"]


def _kind(entity: object) -> str:
    """What ``entity`` is, for a message; OCCT returns ``None`` for one it does not resolve."""
    if entity is None:
        return "missing or not resolved by OCCT"
    if isinstance(entity, StepData_UndefinedEntity):
        return "an entity OCCT does not know (for example one written as a complex entity)"
    return f"a {type(entity).__name__}"


def _operator_problems(operator: StepGeom_CartesianTransformationOperator3d) -> list[str]:
    """What OCCT applies wrong in a ``CARTESIAN_TRANSFORMATION_OPERATOR_3D`` (#1335, #1896).

    OCCT applies the inverse of a scale, to the translation too, and turns a mirror (axes that
    form a left-handed frame) into a rotation or drops it. When the ``local_origin`` does not
    have three coordinates, it leaves the whole transformation out.

    The scale counts as 1 within :data:`_OPERATOR_SCALE_RTOL`; an omitted scale is 1. The
    frame is left-handed when the determinant of its three axes is negative, an omitted axis
    taking its default from :data:`_DEFAULT_OPERATOR_AXES`. ISO 10303-42 (``base_axis``)
    builds the frame from axis3, then axis1, then axis2 by projection, and projection in that
    order keeps the sign of the determinant. A degenerate frame (determinant 0, for example
    two parallel axes) is not reported here. ISO takes (0,1,0) instead of (1,0,0) for an
    omitted axis1 when axis3 is along x; that case is not modeled and gives a determinant of
    0 here, and OCCT finds no transferable shape in such a file.
    """
    problems: list[str] = []
    origin = operator.LocalOrigin()
    if origin is None or origin.NbCoordinates() != 3:
        # OCCT counts 2 coordinates for a point that has none, one or two in the file.
        kind = _kind(None) if origin is None else "a point with fewer than 3 coordinates"
        problems.append(
            f"the origin of the transformation is {kind}, not a 3D point, so OCCT leaves the "
            f"transformation out"
        )
    if operator.HasScale() and not math.isclose(
        operator.Scale(), 1.0, rel_tol=_OPERATOR_SCALE_RTOL
    ):
        problems.append(
            f"the transformation scales by {operator.Scale()!r}, which OCCT applies inverted"
        )
    axes = (
        _operator_axis(operator.Axis1() if operator.HasAxis1() else None, 0),
        _operator_axis(operator.Axis2() if operator.HasAxis2() else None, 1),
        _operator_axis(operator.Axis3() if operator.HasAxis3() else None, 2),
    )
    if _determinant(*axes) < 0.0:
        problems.append(
            "the axes of the transformation form a left-handed frame (a mirror), which OCCT "
            "does not apply"
        )
    return problems


def _operator_axis(direction: StepGeom_Direction | None, position: int) -> tuple[float, ...]:
    """The direction ratios of an operator axis, or the default axis at ``position``.

    A direction without three ratios (a 2D direction in a 3D operator) counts as omitted.
    """
    if direction is None or direction.NbDirectionRatios() != 3:
        return _DEFAULT_OPERATOR_AXES[position]
    return tuple(direction.DirectionRatiosValue(number) for number in (1, 2, 3))


def _determinant(a: tuple[float, ...], b: tuple[float, ...], c: tuple[float, ...]) -> float:
    """The determinant of the 3x3 matrix with rows ``a``, ``b`` and ``c``."""
    return (
        a[0] * (b[1] * c[2] - b[2] * c[1])
        - a[1] * (b[0] * c[2] - b[2] * c[0])
        + a[2] * (b[0] * c[1] - b[1] * c[0])
    )
