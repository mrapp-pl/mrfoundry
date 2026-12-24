"""Checks of a STEP file before OCCT reads it: syntax errors and geometry OCCT crashes on.

:func:`_reject_damaged_files` parses the file into a model of its own and refuses it for a syntax
error in the file or in an entity a shape is built from, for a vertex OCCT crashes on, for a
reference cycle, and for a placement OCCT applies wrong (found by
:mod:`mrfoundry.cad.step_placements`).
"""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path

from OCP.STEPControl import STEPControl_Reader
from OCP.StepData import StepData_StepModel
from OCP.StepGeom import StepGeom_CartesianPoint, StepGeom_GeometricRepresentationItem
from OCP.StepRepr import (
    StepRepr_DefinitionalRepresentation,
    StepRepr_MappedItem,
    StepRepr_Representation,
    StepRepr_RepresentationMap,
)
from OCP.StepShape import (
    StepShape_Edge,
    StepShape_OrientedEdge,
    StepShape_TopologicalRepresentationItem,
    StepShape_VertexPoint,
)

from mrfoundry.cad.step_entities import _entity_name, _instance_references
from mrfoundry.cad.step_errors import StepError
from mrfoundry.cad.step_occt import _occt_messages_silenced, _read_by_name_or_stream
from mrfoundry.cad.step_placements import _placement_operator_problems

# The OCCT classes of the entities a shape is built from: points, curves, surfaces and solids
# (``GEOMETRIC_REPRESENTATION_ITEM``), vertices, edges, loops, faces and shells
# (``TOPOLOGICAL_REPRESENTATION_ITEM``), and the ``DEFINITIONAL_REPRESENTATION`` of a pcurve.
# A syntactic fail of one of them rejects the file before OCCT reads it; see
# :func:`_reject_damaged_files`. Shape representations are not in this list: OCCT records a
# fail for a context without a length unit, which the reader handles (undeclared unit).
_SHAPE_ITEM_TYPES = (
    StepGeom_GeometricRepresentationItem,
    StepShape_TopologicalRepresentationItem,
    StepRepr_DefinitionalRepresentation,
)

# The entities OCCT follows when it builds a shape: those above, every representation, and the
# mapped items and representation maps that place one representation in another. A reference
# cycle through one of them rejects the file.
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
      uv.lock cannot list the entities one entity references.

    The file is therefore parsed into a separate model first with the reader's work library
    (``IFSelect_WorkLibrary::ReadFile``), which runs the parser but not the semantic check.
    A file that does not parse, or has no entity, is left to ``ReadFile``, which reports it.

    The parser records syntax errors, unresolved references included, as fails in the
    model's global check (``Interface_InterfaceModel::GlobalCheck``), each with the line
    number. Some damage leaves the global check empty and is recorded only as a syntactic
    fail of one entity (``Interface_InterfaceModel::Check``); a damaged pcurve, for
    example, leaves only a fail on its ``DEFINITIONAL_REPRESENTATION``. Entity-level fails
    are used only for the entities the shape is built from (:data:`_SHAPE_ITEM_TYPES`):
    OCCT also sets them on entities that do not hold geometry, for example a unit context
    whose unit lacks ``LENGTH_UNIT()``, which the reader handles by reporting the unit as
    undeclared. A name written as ``$`` is not rejected either (:data:`_NAME_NOT_A_STRING`).

    Every entity of the file is checked, also one no shape uses. OCCT's parser itself can
    still crash on some damage (for example a cut list of B-spline control points); that
    happens before any check is possible, here and in ``ReadFile`` alike.
    """
    model = _parsed_model(reader, file_path)
    # A file with no entity at all holds nothing OCCT could crash on; ReadFile and the
    # transfer report it as a file without a transferable shape.
    if model is None or model.NbEntities() == 0:
        return
    check = model.GlobalCheck()
    messages = [check.CFail(number, True) for number in range(1, check.NbFails() + 1)]
    messages.extend(_shape_item_fails(model))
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


def _shape_item_fails(model: StepData_StepModel) -> list[str]:
    """Syntactic fails of the entities of ``model`` a shape is built from.

    A fail for a name that is not a quoted string (:data:`_NAME_NOT_A_STRING`) is left out.
    """
    messages: list[str] = []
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
                messages.append(f"{_entity_name(index, entity)}: {fail}")
    return messages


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
                kind = (
                    f"a CARTESIAN_POINT with {point.NbCoordinates()} coordinates"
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


def _shape_reference_cycle(file_path: Path, model: StepData_StepModel) -> str | None:
    """Describe a reference cycle through an entity of :data:`_SHAPE_GRAPH_TYPES`, if any.

    The k-th entity instance in the file is entity k of ``model``. When the counts differ
    (which the parser would normally report as a syntax error first), every cycle is
    reported, because the entity types are not known.
    """
    references = _instance_references(file_path.read_bytes())
    typed = len(references) == model.NbEntities()
    position = {name: index for index, name in enumerate(references, start=1)}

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
