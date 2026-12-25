"""Solids and faces that OCCT reached in a STEP file but did not translate.

Works on the result of the transfer: the messages OCCT recorded (:func:`_transfer_losses`), and
the items of the representations that have no result (:func:`_dropped_solids`). Also holds the
types that stand for a solid body. Solids that OCCT did not reach at all are found with
:mod:`mrfoundry.cad.step_shape_graph` and :mod:`mrfoundry.cad.step_missing_bodies`.
"""

from __future__ import annotations

from pathlib import Path

from OCP.StepBasic import StepBasic_ProductDefinition
from OCP.STEPControl import STEPControl_Reader
from OCP.StepData import StepData_UndefinedEntity
from OCP.StepRepr import (
    StepRepr_Representation,
    StepRepr_ShapeRepresentationRelationship,
    StepRepr_ShapeRepresentationRelationshipWithTransformation,
)
from OCP.StepShape import (
    StepShape_Block,
    StepShape_BooleanResult,
    StepShape_ConnectedFaceSet,
    StepShape_Face,
    StepShape_FaceBasedSurfaceModel,
    StepShape_HalfSpaceSolid,
    StepShape_ManifoldSolidBrep,
    StepShape_RightAngularWedge,
    StepShape_RightCircularCone,
    StepShape_RightCircularCylinder,
    StepShape_ShapeDefinitionRepresentation,
    StepShape_ShapeRepresentation,
    StepShape_ShellBasedSurfaceModel,
    StepShape_SolidModel,
    StepShape_Sphere,
    StepShape_Torus,
)

from mrfoundry.cad.step_entities import (
    _checked_references,
    _entity_name,
    _mapped_items,
    _step_name,
    _type_names,
)

# The OCCT classes of the entities that hold the faces of a B-rep: solids, surface models,
# shells and the faces themselves. A message of the transfer about one of them can mean that
# faces are missing from the shape; see :func:`_transfer_losses`. Geometric sets and
# tessellated items are not in this list.
_FACE_HOLDER_TYPES = (
    StepShape_SolidModel,
    StepShape_ShellBasedSurfaceModel,
    StepShape_FaceBasedSurfaceModel,
    StepShape_ConnectedFaceSet,
    StepShape_Face,
)

# What OCCT writes when it leaves a part out of the shape, for example "a Face from Shell not
# mapped to TopoDS" or "OuterShell from ManifoldSolidBrep not mapped to TopoDS".
_NOT_MAPPED = "not mapped"

# The OCCT classes of the items of a representation that stand for a solid body. OCCT 8.0
# translates only ``MANIFOLD_SOLID_BREP`` and its subtypes ``FACETED_BREP`` and
# ``BREP_WITH_VOIDS``. It leaves the others out without a message: swept solids, ``CSG_SOLID``,
# ``SOLID_REPLICA``, half spaces, Boolean results and the CSG primitives (#2267).
_SOLID_TYPES = (
    StepShape_SolidModel,
    StepShape_HalfSpaceSolid,
    StepShape_BooleanResult,
    StepShape_Block,
    StepShape_RightAngularWedge,
    StepShape_RightCircularCone,
    StepShape_RightCircularCylinder,
    StepShape_Sphere,
    StepShape_Torus,
)

# The STEP names of the entities that stand for a solid body, for an entity OCCT does not
# resolve: a type it has no class for, or a complex entity of an unregistered combination.
# A complex B-rep solid is in the list, because OCCT does not translate it in that form.
# These are ``solid_model`` and ``half_space_solid`` with their subtypes, ``boolean_result``
# and the CSG primitives in the AP242 schema (ISO 10303-242,
# ``ap242_managed_model_based_3d_engineering_mim_lf``), without the 2D ones.
_SOLID_NAMES = frozenset(
    {
        "BLOCK",
        "BOOLEAN_RESULT",
        "BOXED_HALF_SPACE",
        "BREP_WITH_VOIDS",
        "COMPLEX_SHELLED_SOLID",
        "CONVEX_HEXAHEDRON",
        "CSG_SOLID",
        "CYCLIDE_SEGMENT_SOLID",
        "DOUBLE_OFFSET_SHELLED_SOLID",
        "ECCENTRIC_CONE",
        "EDGE_BLENDED_SOLID",
        "ELLIPSOID",
        "EXTRUDED_AREA_SOLID",
        "EXTRUDED_FACE_SOLID",
        "EXTRUDED_FACE_SOLID_WITH_DRAFT_ANGLE",
        "EXTRUDED_FACE_SOLID_WITH_MULTIPLE_DRAFT_ANGLES",
        "EXTRUDED_FACE_SOLID_WITH_TRIM_CONDITIONS",
        "FACETED_BREP",
        "FACETED_PRIMITIVE",
        "HALF_SPACE_SOLID",
        "MANIFOLD_SOLID_BREP",
        "MODIFIED_SOLID",
        "MODIFIED_SOLID_WITH_PLACED_CONFIGURATION",
        "RECTANGULAR_PYRAMID",
        "REVOLVED_AREA_SOLID",
        "REVOLVED_FACE_SOLID",
        "REVOLVED_FACE_SOLID_WITH_TRIM_CONDITIONS",
        "RIGHT_ANGULAR_WEDGE",
        "RIGHT_CIRCULAR_CONE",
        "RIGHT_CIRCULAR_CYLINDER",
        "RULED_SURFACE_SWEPT_AREA_SOLID",
        "SCULPTURED_SOLID",
        "SHELLED_SOLID",
        "SOLID_MODEL",
        "SOLID_REPLICA",
        "SOLID_WITH_ANGLE_BASED_CHAMFER",
        "SOLID_WITH_CHAMFERED_EDGES",
        "SOLID_WITH_CIRCULAR_PATTERN",
        "SOLID_WITH_CIRCULAR_POCKET",
        "SOLID_WITH_CIRCULAR_PROTRUSION",
        "SOLID_WITH_CONICAL_BOTTOM_ROUND_HOLE",
        "SOLID_WITH_CONSTANT_RADIUS_EDGE_BLEND",
        "SOLID_WITH_CURVED_SLOT",
        "SOLID_WITH_DEPRESSION",
        "SOLID_WITH_DOUBLE_OFFSET_CHAMFER",
        "SOLID_WITH_FLAT_BOTTOM_ROUND_HOLE",
        "SOLID_WITH_GENERAL_POCKET",
        "SOLID_WITH_GENERAL_PROTRUSION",
        "SOLID_WITH_GROOVE",
        "SOLID_WITH_HOLE",
        "SOLID_WITH_INCOMPLETE_CIRCULAR_PATTERN",
        "SOLID_WITH_INCOMPLETE_RECTANGULAR_PATTERN",
        "SOLID_WITH_POCKET",
        "SOLID_WITH_PROTRUSION",
        "SOLID_WITH_RECTANGULAR_PATTERN",
        "SOLID_WITH_RECTANGULAR_POCKET",
        "SOLID_WITH_RECTANGULAR_PROTRUSION",
        "SOLID_WITH_SHAPE_ELEMENT_PATTERN",
        "SOLID_WITH_SINGLE_OFFSET_CHAMFER",
        "SOLID_WITH_SLOT",
        "SOLID_WITH_SPHERICAL_BOTTOM_ROUND_HOLE",
        "SOLID_WITH_STEPPED_ROUND_HOLE",
        "SOLID_WITH_STEPPED_ROUND_HOLE_AND_CONICAL_TRANSITIONS",
        "SOLID_WITH_STRAIGHT_SLOT",
        "SOLID_WITH_TEE_SECTION_SLOT",
        "SOLID_WITH_THROUGH_DEPRESSION",
        "SOLID_WITH_TRAPEZOIDAL_SECTION_SLOT",
        "SOLID_WITH_VARIABLE_RADIUS_EDGE_BLEND",
        "SPHERE",
        "SURFACE_CURVE_SWEPT_AREA_SOLID",
        "SWEPT_AREA_SOLID",
        "SWEPT_DISK_SOLID",
        "SWEPT_FACE_SOLID",
        "TETRAHEDRON",
        "THICKENED_FACE_SOLID",
        "TORUS",
        "TRACK_BLENDED_SOLID",
        "TRACK_BLENDED_SOLID_WITH_END_CONDITIONS",
    }
)


def _transfer_losses(reader: STEPControl_Reader) -> list[str]:
    """The solids and faces OCCT reports as left out of the shape, one text per message.

    ``TransferRoots`` counts a root as transferred even when a solid or a face of it is
    missing, and reports it only in the check list of the transfer (#2259). A fail alone is no
    sign of a loss: OCCT also records a fail for an edge of zero length, which it repairs, and
    warnings for a missing length uncertainty or a wire it corrected. An entry is a loss when
    it is on an entity that holds faces (:data:`_FACE_HOLDER_TYPES`) and is a fail (a solid
    whose translation raised an exception) or says that a part was not mapped
    (:data:`_NOT_MAPPED`; OCCT records a face it drops from a shell only as a warning).

    Not reported here: an edge OCCT could not build (its face stays in the shape but can lose
    its boundary, and the solid can fall apart into open shells), a surface of a geometric set,
    and a solid of a type OCCT does not translate, such as an ``EXTRUDED_AREA_SOLID``, for
    which the check list can be empty (:func:`_dropped_solids` finds it).
    """
    session = reader.WS()
    model = session.Model()
    checks = session.TransferReader().TransientProcess().CheckList(False)
    losses: list[str] = []
    checks.Start()
    while checks.More():
        # The number of the entity in the model; 0 for a check of the whole transfer.
        check, index = checks.Value(), checks.Number()
        checks.Next()
        if not 1 <= index <= model.NbEntities():
            continue
        entity = model.Value(index)
        if not isinstance(entity, _FACE_HOLDER_TYPES):
            continue
        messages = [check.CFail(number, True) for number in range(1, check.NbFails() + 1)]
        warnings = [check.CWarning(number, True) for number in range(1, check.NbWarnings() + 1)]
        messages.extend(warning for warning in warnings if _NOT_MAPPED in warning)
        losses.extend(f"{_entity_name(index, entity)}: {text.strip()}" for text in messages)
    return losses


def _transfer_results(reader: STEPControl_Reader) -> tuple[list[object], set[int]]:
    """The entities of the file in file order, and the ``id`` of each one OCCT built a shape from.

    Compared by ``id``: OCP returns the same Python object for the same OCCT entity while it is
    alive, and the list keeps all of them alive. Looking an entity up in the transfer (``Find``)
    or in the model (``Number``) finds nothing with the OCP build in uv.lock.
    """
    model = reader.StepModel()
    entities = [model.Value(index) for index in range(1, model.NbEntities() + 1)]
    process = reader.WS().TransferReader().TransientProcess()
    built: set[int] = set()
    for number in range(1, process.NbMapped() + 1):
        binder = process.MapItem(number)
        if binder is not None and binder.HasResult():
            built.add(id(process.Mapped(number)))
    return entities, built


def _dropped_solids(entities: list[object], built: set[int], file_path: Path) -> list[str]:
    """The solids a product of the file asks for and OCCT left without a result (#2267).

    OCCT records nothing at all for an item of a type it does not translate, so the items of
    the representations are compared with the results of the transfer. An item counts when it
    is of a type that stands for a solid (:data:`_SOLID_TYPES`, or :data:`_SOLID_NAMES` for one
    OCCT does not resolve). Curves, points, axes, annotations, surfaces and tessellated items
    are not compared, and neither is a B-rep solid, a type OCCT does translate
    (:func:`_transfer_losses` covers one it fails to build). A solid that only defines another
    one, such as the ``BLOCK`` in a ``CSG_SOLID``, is not an item itself.

    The representations are those OCCT built a shape from and those that define the shape of a
    product, with everything they place or relate to (:func:`_used_representations`). OCCT adds
    up all representations of a product. When one of them only repeats the part in another form
    (a CSG model next to its B-rep), the file is still rejected, because that is not visible in
    the file.

    Not found: a solid behind an entity OCCT does not resolve or does not follow, B-rep solids
    included. :class:`~mrfoundry.cad.step_shape_graph._ShapeGraph` looks for those. ``entities``
    and ``built`` are the result of :func:`_transfer_results`.
    """
    position = {id(entity): index for index, entity in enumerate(entities, start=1)}
    dropped: dict[int, str] = {}
    unresolved: set[int] = set()
    for representation in _used_representations(entities, built):
        for number in range(1, representation.NbItems() + 1):
            item = representation.ItemsValue(number)
            if item is None:
                unresolved.add(position[id(representation)])
            elif (
                isinstance(item, _SOLID_TYPES)
                and not isinstance(item, StepShape_ManifoldSolidBrep)
                and id(item) not in built
            ):
                index = position[id(item)]
                dropped[index] = f"{_step_name(item)} (entity {index} in the file)"
    if unresolved:
        dropped.update(_unresolved_solids(entities, unresolved, file_path))
    return [dropped[index] for index in sorted(dropped)]


def _used_representations(entities: list[object], built: set[int]) -> list[StepRepr_Representation]:
    """The representations the shape of a product is made of.

    These are the shape representations OCCT built (their ``id`` is in ``built``), those a
    ``SHAPE_DEFINITION_REPRESENTATION`` gives to a product, and those a
    ``SHAPE_REPRESENTATION_RELATIONSHIP`` ties directly to one of the latter, in either
    direction, together with everything they place with mapped items. The ones of a product are
    needed because OCCT records nothing for a representation that holds only solids it does not
    translate. As in OCCT, a relationship is followed for one step only, and one with a
    transformation is not followed: it places a component, which is a product itself. A
    representation of a drawing, of construction geometry or of a feature (``SHAPE_ASPECT``) is
    not reached unless OCCT built a shape from it.
    """
    pending: list[StepRepr_Representation] = []
    defining: list[StepRepr_Representation] = []
    related: dict[int, list[StepRepr_Representation]] = {}
    for entity in entities:
        if isinstance(entity, StepShape_ShapeRepresentation) and id(entity) in built:
            pending.append(entity)
        elif isinstance(entity, StepShape_ShapeDefinitionRepresentation):
            used = entity.UsedRepresentation()
            definition = entity.Definition().PropertyDefinition()
            if (
                isinstance(used, StepShape_ShapeRepresentation)
                and definition is not None
                and isinstance(definition.Definition().Value(), StepBasic_ProductDefinition)
            ):
                defining.append(used)
        elif isinstance(entity, StepRepr_ShapeRepresentationRelationship) and not isinstance(
            entity, StepRepr_ShapeRepresentationRelationshipWithTransformation
        ):
            first, second = entity.Rep1(), entity.Rep2()
            if isinstance(first, StepShape_ShapeRepresentation) and isinstance(
                second, StepShape_ShapeRepresentation
            ):
                related.setdefault(id(first), []).append(second)
                related.setdefault(id(second), []).append(first)
    for used in defining:
        pending.extend([used, *related.get(id(used), [])])
    found: dict[int, StepRepr_Representation] = {}
    while pending:
        representation = pending.pop()
        if id(representation) in found:
            continue
        found[id(representation)] = representation
        pending.extend(
            mapped for _item, mapped in _mapped_items(representation) if mapped is not None
        )
    return list(found.values())


def _unresolved_solids(
    entities: list[object], representations: set[int], file_path: Path
) -> dict[int, str]:
    """The solids OCCT does not resolve among the items of ``representations``, by position.

    OCCT returns ``None`` for such an item, so its position is read from the text of the file:
    the k-th entity instance in the file is entity k of the model. ``representations`` holds
    positions too. A file whose text has other entities than the model is refused
    (:func:`~mrfoundry.cad.step_entities._checked_references`).
    """
    references = _checked_references(file_path, len(entities))
    names = list(references)
    position = {name: index for index, name in enumerate(names, start=1)}
    solids: dict[int, str] = {}
    for representation in representations:
        for name in references[names[representation - 1]]:
            index = position.get(name)
            entity = entities[index - 1] if index is not None else None
            if index is None or not isinstance(entity, StepData_UndefinedEntity):
                continue
            solid = next((part for part in _type_names(entity) if part in _SOLID_NAMES), None)
            if solid is not None:
                solids[index] = f"{solid} (entity {index} in the file)"
    return solids
