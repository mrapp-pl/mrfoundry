"""Checks of a STEP file before OCCT reads it: syntax errors and geometry OCCT crashes on.

:func:`_reject_damaged_files` parses the file into a model of its own and refuses it for a syntax
error in the file or in an entity a shape is built from, for data that needs an entity of another
file, for a vertex OCCT crashes on, for a reference cycle, and for a placement OCCT applies wrong
(found by :mod:`mrfoundry.cad.step_placements`).
"""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path

from OCP.STEPControl import STEPControl_Reader
from OCP.StepData import StepData_StepModel, StepData_UndefinedEntity
from OCP.StepGeom import StepGeom_CartesianPoint, StepGeom_GeometricRepresentationItem
from OCP.StepRepr import (
    StepRepr_DefinitionalRepresentation,
    StepRepr_MappedItem,
    StepRepr_PropertyDefinitionRepresentation,
    StepRepr_Representation,
    StepRepr_RepresentationMap,
    StepRepr_RepresentationRelationshipWithTransformation,
)
from OCP.StepShape import (
    StepShape_Edge,
    StepShape_EdgeBasedWireframeModel,
    StepShape_GeometricSet,
    StepShape_OrientedEdge,
    StepShape_ShapeRepresentation,
    StepShape_TopologicalRepresentationItem,
    StepShape_VertexPoint,
)
from OCP.StepVisual import (
    StepVisual_TessellatedFace,
    StepVisual_TessellatedItem,
    StepVisual_TessellatedShell,
    StepVisual_TessellatedSolid,
)

from mrfoundry.cad.step_dropped_solids import _FACE_HOLDER_TYPES, _SOLID_TYPES
from mrfoundry.cad.step_entities import _entity_name, _instance_references, _type_names
from mrfoundry.cad.step_errors import StepError
from mrfoundry.cad.step_occt import _occt_messages_silenced, _read_by_name_or_stream
from mrfoundry.cad.step_placements import _placement_operator_problems
from mrfoundry.cad.step_sections import _outside_references

# The OCCT classes of the entities a shape can be built from: points, curves, surfaces and solids
# (``GEOMETRIC_REPRESENTATION_ITEM``), vertices, edges, loops, faces and shells
# (``TOPOLOGICAL_REPRESENTATION_ITEM``), and the ``DEFINITIONAL_REPRESENTATION`` of a pcurve.
# A syntactic fail of one of them rejects the file before OCCT reads it, if the model is built
# from that entity (:func:`_model_entities`); drawings and annotations use the same classes, and
# OCCT derives callouts, texts and fill areas from the first one (#2289). Shape representations
# are not in this list: OCCT records a fail for a context without a length unit, which the reader
# handles (undeclared unit).
_SHAPE_ITEM_TYPES = (
    StepGeom_GeometricRepresentationItem,
    StepShape_TopologicalRepresentationItem,
    StepRepr_DefinitionalRepresentation,
)

# The bodies of the model: solids of every kind, surface models, shells and faces, wherever they
# are in the file. Everything they refer to is part of the model.
_BODY_TYPES = (
    *_SOLID_TYPES,
    *_FACE_HOLDER_TYPES,
    StepVisual_TessellatedSolid,
    StepVisual_TessellatedShell,
    StepVisual_TessellatedFace,
)

# The items of a ``SHAPE_REPRESENTATION`` that OCCT translates besides the bodies. It does not
# translate them in other representations, for example in a ``DRAUGHTING_MODEL`` or a
# ``CONSTRUCTIVE_GEOMETRY_REPRESENTATION``. In a shape representation OCCT 8.0 crashes on
# damaged geometry below them (seen with a ``VECTOR`` without a direction and a triangulated
# surface set without coordinates), and a ``GEOMETRIC_SET`` or a surface set becomes faces.
_TRANSLATED_ITEM_TYPES = (
    StepShape_GeometricSet,
    StepShape_EdgeBasedWireframeModel,
    StepVisual_TessellatedItem,
    StepRepr_MappedItem,
)

# The relationship that places a component of an assembly. It refers to the placements, also
# through an ``ITEM_DEFINED_TRANSFORMATION``. A damaged placement puts a sound body in the wrong
# position.
_PLACING_TYPES = (StepRepr_RepresentationRelationshipWithTransformation,)

# The entities OCCT follows when it builds a shape: those above, every representation, and the
# mapped items and representation maps that place one representation in another. A reference
# cycle through one of them rejects the file, except a property that lists itself
# (:func:`_self_listed_properties`).
_SHAPE_GRAPH_TYPES = (
    *_SHAPE_ITEM_TYPES,
    StepRepr_Representation,
    StepRepr_MappedItem,
    StepRepr_RepresentationMap,
)

# A syntactic fail OCCT records for an entity name written as ``$`` (or another non-string)
# instead of a quoted string. The parser reads the name as an empty string and the geometry
# is complete, so such a fail does not reject the file (#705).
_NAME_NOT_A_STRING = re.compile(r"\((?:[a-z_]+\.)?name\) not a quoted String")

# Status of ``IFSelect_WorkLibrary::ReadFile`` for a file that was read ("0 is for
# Execution OK" in the OCCT documentation of the method).
_WORK_LIBRARY_READ_OK = 0


def _reject_damaged_files(reader: STEPControl_Reader, file_path: Path) -> None:
    """Reject a file with syntax errors or with geometry OCCT crashes on, before ``ReadFile``.

    A file with a placement (a mapped item or an assembly placement) that OCCT applies wrong is
    rejected here too: OCCT reads it without a warning but with the wrong geometry
    (:func:`_placement_operator_problems`).

    ``ReadFile`` returns ``IFSelect_RetDone`` even when an entity has a syntax error (for
    example ``NaN`` as a coordinate); OCCT then drops the entity and the shape comes out
    wrong without a warning (#240). Worse, OCCT can crash the interpreter on a damaged file
    (#705), so the file is checked before the real read:

    - ``TransferRoots`` segfaults when an edge keeps an unresolved reference (a damaged
      ``CARTESIAN_POINT('',...)`` swallowed the next entity), when a ``VECTOR`` has the wrong
      number of parameters or a direction of the wrong type, and when a ``VERTEX_POINT``
      has a point that is not a 3D ``CARTESIAN_POINT``
      (``StepToTopoDS_TranslateVertex::Init``).
    - ``ReadFile`` itself segfaults in the semantic check it runs after parsing
      (``IFSelect_WorkSession::ComputeCheck`` calls ``StepShape_VertexPoint::VertexGeometry``)
      when an edge ends in a ``VERTEX`` that is not a ``VERTEX_POINT``, for example
      ``VERTEX('',#58)`` damaged from ``VERTEX_POINT('',#58)``.
    - OCCT recurses without end, until the stack overflows, on a reference cycle: an
      ``ORIENTED_EDGE`` that is its own edge element (``StepShape_OrientedEdge::EdgeStart``)
      or a ``SURFACE_CURVE`` that is its own 3D curve (``StepToGeom::MakeCurve``); a
      ``MAPPED_ITEM`` that maps its own representation crashes ``TransferRoots``. Cycles are
      found in the text of the file (:func:`_reference_cycle`), because the OCP build in
      uv.lock cannot list the entities one entity references. The representation of a property
      that lists itself as its own item is no such cycle (:func:`_self_listed_properties`).

    The file is therefore parsed into a separate model first with the reader's work library
    (``IFSelect_WorkLibrary::ReadFile``), which runs the parser but not the semantic check.
    A file that does not parse, or has no entity, is left to ``ReadFile``, which reports it.

    The parser records syntax errors, unresolved references included, as fails in the
    model's global check (``Interface_InterfaceModel::GlobalCheck``), each with the line
    number. Some damage leaves the global check empty and is recorded only as a syntactic
    fail of one entity (``Interface_InterfaceModel::Check``); a damaged pcurve, for
    example, leaves only a fail on its ``DEFINITIONAL_REPRESENTATION``. Entity-level fails
    are used only for the entities the shape is built from (:data:`_SHAPE_ITEM_TYPES` and
    :func:`_model_entities`): OCCT also sets them on entities that do not hold geometry, for
    example a unit context whose unit lacks ``LENGTH_UNIT()``, which the reader handles by
    reporting the unit as undeclared, and on annotations and drawing texts that refer to a
    type OCCT has no class for (#2289). A name written as ``$`` is not rejected either
    (:data:`_NAME_NOT_A_STRING`).

    The other checks look at every entity of the file, also one no shape uses. OCCT's parser
    itself can still crash on some damage (for example a cut list of B-spline control
    points); that happens before any check is possible, here and in ``ReadFile`` alike.

    A file whose data refers to an entry of its ``REFERENCE`` section is rejected first, whatever
    the entity that refers to it: the parser would report the reference as a syntax error, but the
    file is not damaged (#2293).
    """
    outside = _outside_references(file_path.read_bytes())
    if outside:
        raise StepError(
            f"STEP file needs entities from its REFERENCE section ({len(outside)} found, first: "
            f"{outside[0]}); the reader does not follow such references, which usually point to "
            f"another file, so export the model as one file: {file_path}"
        )
    model = _parsed_model(reader, file_path)
    # A file with no entity at all holds nothing OCCT could crash on; ReadFile and the
    # transfer report it as a file without a transferable shape.
    if model is None or model.NbEntities() == 0:
        return
    check = model.GlobalCheck()
    messages = [check.CFail(number, True) for number in range(1, check.NbFails() + 1)]
    messages.extend(_shape_item_fails(model, file_path))
    if messages:
        raise StepError(
            f"STEP file has syntax errors ({len(messages)} reported by the parser, "
            f"first: {messages[0]}); the geometry would be incomplete: {file_path}"
        )
    problems = _vertex_problems(model)
    cycle = _shape_reference_cycle(file_path, model)
    if cycle:
        problems.append(cycle)
    if problems:
        raise StepError(
            f"STEP file has invalid geometry ({len(problems)} found, first: {problems[0]}); "
            f"OCCT cannot read it: {file_path}"
        )
    transformations = _placement_operator_problems(model)
    if transformations:
        raise StepError(
            f"STEP file places a shape with a transformation OCCT does not apply correctly "
            f"({len(transformations)} found, first: {transformations[0]}); the geometry "
            f"would be wrong: {file_path}"
        )


def _parsed_model(reader: STEPControl_Reader, file_path: Path) -> StepData_StepModel | None:
    """Parse ``file_path`` into a new model without OCCT's semantic check; None if it fails.

    ``IFSelect_WorkLibrary::ReadFile`` runs the parser only; ``ReadFile`` of the reader also
    runs the semantic check, which can crash (see :func:`_reject_damaged_files`).
    """
    model = StepData_StepModel()
    workspace = reader.WS()
    library, protocol = workspace.WorkLibrary(), workspace.Protocol()
    with _occt_messages_silenced():
        status = _read_by_name_or_stream(
            file_path,
            lambda name: library.ReadFile(name, model, protocol),
            lambda name, stream: library.ReadStream(name, stream, model, protocol),
        )
    return model if status == _WORK_LIBRARY_READ_OK else None


def _shape_item_fails(model: StepData_StepModel, file_path: Path) -> list[str]:
    """Syntactic fails of the entities of ``model`` a shape is built from.

    A fail for a name that is not a quoted string (:data:`_NAME_NOT_A_STRING`) is left out, and
    so is a fail of an entity the model is not built from (:func:`_model_entities`).
    """
    fails: dict[int, list[str]] = {}
    for index in range(1, model.NbEntities() + 1):
        if not model.IsErrorEntity(index):
            continue
        entity = model.Value(index)
        if not isinstance(entity, _SHAPE_ITEM_TYPES):
            continue
        check = model.Check(index, True)
        for number in range(1, check.NbFails() + 1):
            fail = check.CFail(number, True)
            if _NAME_NOT_A_STRING.search(fail) is None:
                fails.setdefault(index, []).append(f"{_entity_name(index, entity)}: {fail}")
    if not fails:
        return []
    used = _model_entities(model, file_path)
    return [
        message
        for index, messages in fails.items()
        if used is None or index in used
        for message in messages
    ]


def _model_entities(model: StepData_StepModel, file_path: Path) -> set[int] | None:
    """The positions of the entities the solids, shells and faces of ``model`` are built from.

    Follows the references in the text of the file, because OCCT returns no entity where it
    recorded a fail. The search starts at the bodies (:data:`_BODY_TYPES`), at the placements of
    components (:data:`_PLACING_TYPES`) and at the shape representations. Of a shape
    representation it takes only the items OCCT translates, and it does not enter any other
    representation (:func:`_is_other_representation`), so that it does not reach annotations.
    A solid of a type OCCT does not resolve is no start: :mod:`mrfoundry.cad.step_read` rejects
    a file that has one in its model anyway.

    None if the entities in the text do not match those of ``model``; then no entity can be
    ruled out.
    """
    references = _instance_references(file_path.read_bytes())
    if len(references) != model.NbEntities():
        return None
    position = {name: index for index, name in enumerate(references, start=1)}
    targets = [
        [position[name] for name in names if name in position] for names in references.values()
    ]
    pending = [index for index in range(1, len(targets) + 1) if _starts_model(model.Value(index))]
    found = set(pending)
    while pending:
        index = pending.pop()
        entity = model.Value(index)
        following = targets[index - 1]
        if isinstance(entity, StepShape_ShapeRepresentation):
            following = [
                item for item in following if isinstance(model.Value(item), _TRANSLATED_ITEM_TYPES)
            ]
        elif _is_other_representation(entity):
            continue
        new = set(following) - found
        found |= new
        pending.extend(new)
    return found


def _starts_model(entity: object) -> bool:
    """Whether :func:`_model_entities` starts its search at ``entity``."""
    return isinstance(entity, (*_BODY_TYPES, *_PLACING_TYPES, StepShape_ShapeRepresentation))


def _is_other_representation(entity: object) -> bool:
    """Whether ``entity`` is a representation whose items are not geometry of the model.

    True for every representation but a shape representation and the
    ``DEFINITIONAL_REPRESENTATION`` of a pcurve. OCCT does not translate a representation of a
    type it does not resolve, for example a ``SYMBOL_REPRESENTATION`` of a drawing.
    """
    if isinstance(entity, StepData_UndefinedEntity):
        names = set(_type_names(entity))
        return "DEFINITIONAL_REPRESENTATION" not in names and any(
            name == "REPRESENTATION" or name.endswith("_REPRESENTATION") for name in names
        )
    return isinstance(entity, StepRepr_Representation) and not isinstance(
        entity, (StepShape_ShapeRepresentation, StepRepr_DefinitionalRepresentation)
    )


def _vertex_problems(model: StepData_StepModel) -> list[str]:
    """Vertices of ``model`` that OCCT crashes on (see :func:`_reject_damaged_files`).

    An edge must end in ``VERTEX_POINT`` entities, and the point of each ``VERTEX_POINT``
    must be a ``CARTESIAN_POINT`` with three coordinates.
    """
    problems: list[str] = []
    for index in range(1, model.NbEntities() + 1):
        entity = model.Value(index)
        # An ORIENTED_EDGE takes its vertices from its edge element, which is checked itself;
        # asking it for them would dereference a missing edge element.
        if isinstance(entity, StepShape_Edge) and not isinstance(entity, StepShape_OrientedEdge):
            for end, vertex in (("start", entity.EdgeStart()), ("end", entity.EdgeEnd())):
                if not isinstance(vertex, StepShape_VertexPoint):
                    problems.append(
                        f"{_entity_name(index, entity)}: the {end} vertex is a "
                        f"{type(vertex).__name__}, not a VERTEX_POINT"
                    )
        elif isinstance(entity, StepShape_VertexPoint):
            point = entity.VertexGeometry()
            if not isinstance(point, StepGeom_CartesianPoint) or point.NbCoordinates() != 3:
                # OCCT counts 2 coordinates for a point that has none, one or two in the file.
                kind = (
                    "a CARTESIAN_POINT with fewer than 3 coordinates"
                    if isinstance(point, StepGeom_CartesianPoint)
                    else f"a {type(point).__name__}"
                )
                problems.append(
                    f"{_entity_name(index, entity)}: the point is {kind}, not a 3D CARTESIAN_POINT"
                )
    return problems


def _reference_cycle(
    references: dict[int, list[int]], wanted: Callable[[list[int]], bool]
) -> list[int] | None:
    """A cycle of instance names in ``references`` (first name repeated at the end), or None.

    An iterative depth-first search, so a long chain of references cannot exhaust Python's
    recursion limit. Each reference back to an instance on the current path closes a cycle;
    the first such cycle for which ``wanted`` is true is returned.
    """
    on_path: dict[int, int] = {}  # instance name -> position on the current path
    done: set[int] = set()
    for root in references:
        if root in done:
            continue
        path = [root]
        on_path[root] = 0
        pending = [iter(references[root])]
        while pending:
            child = next(pending[-1], None)
            if child is None:
                pending.pop()
                done.add(path[-1])
                del on_path[path.pop()]
                continue
            if child in on_path:
                cycle = [*path[on_path[child] :], child]
                if wanted(cycle):
                    return cycle
                continue
            if child in done or child not in references:
                continue
            on_path[child] = len(path)
            path.append(child)
            pending.append(iter(references[child]))
    return None


def _self_listed_properties(
    references: dict[int, list[int]], position: dict[int, int], model: StepData_StepModel
) -> set[int]:
    """The instance names of properties that list themselves as an item, which OCCT reads.

    The file of #3089, written by a CAD converter, gives the density of a part as
    ``#1=REPRESENTATION('density',(#1),#2)``. An item must be a
    ``REPRESENTATION_ITEM``, so the parser of OCCT leaves this one out, and the reference does not
    exist in the model OCCT builds the shape from.

    Only an entity that is exactly a ``REPRESENTATION``, not a shape representation or another
    subtype, counts, and only if nothing but a ``PROPERTY_DEFINITION_REPRESENTATION`` refers to
    it, so that no shape is built from it. The last reference in its text, normally its context,
    must be another entity; a property without a context (``$``) can therefore stay refused.
    ``position`` gives the number of each instance in ``model``.
    """
    found = {
        name
        for name, targets in references.items()
        if name in targets
        and targets[-1] != name
        and type(model.Value(position[name])) is StepRepr_Representation
    }
    if not found:
        return found
    for name, targets in references.items():
        used = found.intersection(targets) - {name}
        if used and (
            type(model.Value(position[name])) is not StepRepr_PropertyDefinitionRepresentation
        ):
            found -= used
    return found


def _shape_reference_cycle(file_path: Path, model: StepData_StepModel) -> str | None:
    """Describe a reference cycle through an entity of :data:`_SHAPE_GRAPH_TYPES`, if any.

    The k-th entity instance in the file is entity k of ``model``. When the counts differ
    (which the parser would normally report as a syntax error first), every cycle is
    reported, because the entity types are not known.

    The reference of a property to itself (:func:`_self_listed_properties`) is left out before
    the search, so every other cycle is still found, also one through the same entity.
    """
    references = _instance_references(file_path.read_bytes())
    typed = len(references) == model.NbEntities()
    position = {name: index for index, name in enumerate(references, start=1)}
    if typed:
        for name in _self_listed_properties(references, position, model):
            references[name] = [target for target in references[name] if target != name]

    def through_shape_item(cycle: list[int]) -> bool:
        return not typed or any(
            isinstance(model.Value(position[name]), _SHAPE_GRAPH_TYPES) for name in cycle
        )

    cycle = _reference_cycle(references, through_shape_item)
    if cycle is None:
        return None
    labels = [
        f"#{name} ({type(model.Value(position[name])).__name__})" if typed else f"#{name}"
        for name in cycle
    ]
    return "reference cycle " + " -> ".join(labels)
