"""Bodies of a STEP file that OCCT leaves out although it follows every entity it reaches (#2301).

Two kinds, both without a message from OCCT:

- a component of an assembly whose shape is in another file (:func:`external_components`);
- a solid that only a chain of relationships ties to its product (:func:`distant_solids`).

Both work on the :class:`~mrfoundry.cad.step_io._ShapeGraph` that ``step_io`` built for the file
and are a part of it kept in a module of its own. Entities are named by their position in the file
(1 for the first one), as there. The time grows with the size of the file.
"""

from __future__ import annotations

from pathlib import PurePosixPath
from typing import TYPE_CHECKING

from OCP.StepAP214 import (
    StepAP214_AppliedDocumentReference,
    StepAP214_AppliedExternalIdentificationAssignment,
)
from OCP.StepBasic import (
    StepBasic_DocumentFile,
    StepBasic_DocumentProductEquivalence,
    StepBasic_ProductDefinitionFormation,
    StepBasic_ProductDefinitionWithAssociatedDocuments,
)
from OCP.StepRepr import (
    StepRepr_NextAssemblyUsageOccurrence,
    StepRepr_PropertyDefinition,
    StepRepr_PropertyDefinitionRepresentation,
    StepRepr_RepresentationRelationship,
    StepRepr_RepresentationRelationshipWithTransformation,
    StepRepr_ShapeRepresentationRelationship,
    StepRepr_ShapeRepresentationRelationshipWithTransformation,
)
from OCP.StepShape import (
    StepShape_ContextDependentShapeRepresentation,
    StepShape_FaceBasedSurfaceModel,
    StepShape_GeometricCurveSet,
    StepShape_GeometricSet,
    StepShape_ShapeDefinitionRepresentation,
    StepShape_ShellBasedSurfaceModel,
    StepShape_TopologicalRepresentationItem,
)
from OCP.StepVisual import StepVisual_TessellatedItem
from OCP.TCollection import TCollection_HAsciiString

if TYPE_CHECKING:
    from mrfoundry.cad.step_io import _ShapeGraph

# The relationships that can tie two representations of one part. Their other subtypes, for
# example ``CONSTRUCTIVE_GEOMETRY_REPRESENTATION_RELATIONSHIP`` and
# ``MECHANICAL_DESIGN_AND_DRAUGHTING_RELATIONSHIP``, lead to construction geometry and drawings.
_RELATIONSHIP_TYPES = frozenset(
    {
        StepRepr_RepresentationRelationship,
        StepRepr_RepresentationRelationshipWithTransformation,
        StepRepr_ShapeRepresentationRelationship,
        StepRepr_ShapeRepresentationRelationshipWithTransformation,
    }
)
_RELATIONSHIP_NAMES = frozenset(
    {
        "REPRESENTATION_RELATIONSHIP",
        "REPRESENTATION_RELATIONSHIP_WITH_TRANSFORMATION",
        "SHAPE_REPRESENTATION_RELATIONSHIP",
    }
)

# Files that hold text, tables or pictures. A component without a shape that refers only to such
# files, for example an adhesive with its data sheet, has no body that could be missing.
_DOCUMENT_SUFFIXES = frozenset(
    {
        *(".pdf", ".txt", ".rtf", ".htm", ".html", ".md"),
        *(".doc", ".docx", ".odt", ".xls", ".xlsx", ".ods", ".csv", ".ppt", ".pptx", ".odp"),
        *(".bmp", ".gif", ".jpg", ".jpeg", ".png", ".svg", ".tif", ".tiff"),
    }
)


def distant_solids(graph: _ShapeGraph) -> dict[int, str]:
    """The relationships OCCT does not follow that lead from a product to a solid left out.

    OCCT takes one step along a ``SHAPE_REPRESENTATION_RELATIONSHIP`` and none along a plain
    ``REPRESENTATION_RELATIONSHIP``. Here both are followed to the end. The way stops at a
    representation that has a definition of its own: it is the shape of another product or of a
    feature. A representation that only repeats solids OCCT built has lost nothing.
    """
    related = _relationships(graph)
    defined = _defined_representations(graph)
    lost: dict[int, str] = {}
    pending = [representation for _path, representation in graph._definitions]
    seen = set(pending)
    while pending:
        representation = pending.pop()
        following = [
            mapped
            for item in graph._targets(representation, graph._items)
            for mapped in graph._mapped(item)
        ]
        for relationship, other in related.get(representation, ()):
            if other in defined:
                continue
            if _loses_a_solid(graph, other):
                lost[relationship] = graph._description(
                    relationship, _relationship_type(graph, relationship)
                )
            elif not graph._with_transformation(relationship):
                following.append(other)
        for other in following:
            if other not in seen:
                seen.add(other)
                pending.append(other)
    return lost


def _relationships(graph: _ShapeGraph) -> dict[int, list[tuple[int, int]]]:
    """Each related representation: the relationship and the representation at its other end."""
    related: dict[int, list[tuple[int, int]]] = {}
    for relationship, entity in enumerate(graph._entities, 1):
        names = graph._names.get(relationship)
        if names is None:
            if type(entity) not in _RELATIONSHIP_TYPES:
                continue
        elif "REPRESENTATION_RELATIONSHIP" not in names or not names <= _RELATIONSHIP_NAMES:
            continue
        ends = graph._targets(relationship, graph._representations)
        if len(ends) == 2 and all(graph._is_part(end) for end in ends):
            related.setdefault(ends[0], []).append((relationship, ends[1]))
            related.setdefault(ends[1], []).append((relationship, ends[0]))
    return related


def _defined_representations(graph: _ShapeGraph) -> set[int]:
    """The representations that are the shape of a product or of a feature."""
    definitions = graph._of_kind(
        StepShape_ShapeDefinitionRepresentation, "SHAPE_DEFINITION_REPRESENTATION"
    )
    return {
        representation
        for definition in definitions
        for representation in graph._targets(definition, graph._representations)
    }


def _loses_a_solid(graph: _ShapeGraph, representation: int) -> bool:
    if not graph._is_left_out(representation):
        return False
    # A mapped item places a copy, so it is lost even when the solid itself is there.
    return bool(graph._targets(representation, graph._items)) or not graph._built.issuperset(
        graph._targets(representation, graph._solids)
    )


def _relationship_type(graph: _ShapeGraph, relationship: int) -> str:
    names = graph._names.get(relationship)
    if names is None:
        shape = isinstance(
            graph._entities[relationship - 1], StepRepr_ShapeRepresentationRelationship
        )
    else:
        shape = "SHAPE_REPRESENTATION_RELATIONSHIP" in names
    return "SHAPE_REPRESENTATION_RELATIONSHIP" if shape else "REPRESENTATION_RELATIONSHIP"


def external_components(graph: _ShapeGraph) -> list[str]:
    """The components whose shape is in another file, in file order (#2301).

    A component counts when neither it nor a component below it has a shape in this file, and it
    refers to a file that is no text or picture (:data:`_DOCUMENT_SUFFIXES`). A component without
    a shape and without such a file is not reported: nothing in the file says that it has a body.
    Neither is an entry of a parts list, one that no ``CONTEXT_DEPENDENT_SHAPE_REPRESENTATION``
    places, when an assembly above it holds geometry itself.
    """
    files = _files_of_products(graph)
    if not files:
        return []
    uses = {
        use: (ends[0], ends[1])
        for use in graph._of_kind(
            StepRepr_NextAssemblyUsageOccurrence, "NEXT_ASSEMBLY_USAGE_OCCURRENCE"
        )
        if len(ends := graph._targets(use, graph._products)) == 2
    }
    assemblies_of: dict[int, list[int]] = {}
    components_of: dict[int, list[int]] = {}
    for assembly, component in uses.values():
        assemblies_of.setdefault(component, []).append(assembly)
        components_of.setdefault(assembly, []).append(component)
    with_geometry = _representations_with_geometry(graph)
    own_shape = [path[2] for path, shape in graph._definitions if shape in with_geometry]
    complete = _reached(own_shape, assemblies_of)
    in_parts_list = _reached(own_shape, components_of)
    placed = _placed_components(graph, uses)
    absent = {
        component
        for component in assemblies_of
        if component in files
        and component not in complete
        and (component in placed or component not in in_parts_list)
    }
    # An assembly is not named when a component below it is.
    above = _reached(
        [assembly for component in absent for assembly in assemblies_of[component]], assemblies_of
    )
    return [
        f"{_product_name(graph, component)}in {files[component]!r}, "
        f"{graph._description(component, 'PRODUCT_DEFINITION')}"
        for component in sorted(absent - above or absent)
    ]


def _files_of_products(graph: _ShapeGraph) -> dict[int, str]:
    """The products that refer to a file with geometry, each with the name of the first one.

    Four ways lead from a ``DOCUMENT_FILE`` to a product: an ``APPLIED_DOCUMENT_REFERENCE`` to
    the file; one to a ``DOCUMENT`` whose ``DOCUMENT_PRODUCT_EQUIVALENCE`` leads to the product
    that stands for the file (OCCT writes this one and reads both); the product is a
    ``PRODUCT_DEFINITION_WITH_ASSOCIATED_DOCUMENTS`` itself; and a property of the file is
    represented by the shape representation of the product.
    """
    names = _geometry_files(graph)
    if not names:
        return {}
    files = set(names)
    formations = graph._of_kind(StepBasic_ProductDefinitionFormation)
    products_of: dict[int, list[int]] = {}  # of a formation
    for product in sorted(graph._products):
        for formation in graph._targets(product, formations):
            products_of.setdefault(formation, []).append(product)

    found: dict[int, str] = {}
    # The file of each document: the file itself, or the one of the product it is equivalent to.
    file_of = {file: file for file in files}
    file_of_formation: dict[int, int] = {}
    for product in sorted(graph._of_kind(StepBasic_ProductDefinitionWithAssociatedDocuments)):
        for file in graph._targets(product, files):
            found.setdefault(product, names[file])
            for formation in graph._targets(product, formations):
                file_of_formation.setdefault(formation, file)
    for equivalence in sorted(graph._of_kind(StepBasic_DocumentProductEquivalence)):
        targets = graph._references[equivalence]
        linked = next((file_of_formation[t] for t in targets if t in file_of_formation), None)
        if linked is not None:
            for target in targets:
                if target not in file_of_formation:
                    file_of.setdefault(target, linked)

    for reference in sorted(graph._of_kind(StepAP214_AppliedDocumentReference)):
        targets = graph._references[reference]
        linked = next((file_of[target] for target in targets if target in file_of), None)
        if linked is None:
            continue
        for target in targets:
            for product in [target] if target in graph._products else products_of.get(target, ()):
                found.setdefault(product, names[linked])

    file_of_property = {
        definition: targets[0]
        for definition in graph._of_kind(StepRepr_PropertyDefinition)
        if (targets := graph._targets(definition, files))
    }
    products_with: dict[int, list[int]] = {}  # with a shape representation
    for path, representation in graph._definitions:
        products_with.setdefault(representation, []).append(path[2])
    for representing in sorted(graph._of_kind(StepRepr_PropertyDefinitionRepresentation)):
        targets = graph._references[representing]
        linked = next((file_of_property[t] for t in targets if t in file_of_property), None)
        if linked is not None:
            for target in targets:
                for product in products_with.get(target, ()):
                    found.setdefault(product, names[linked])
    return found


def _geometry_files(graph: _ShapeGraph) -> dict[int, str]:
    """The name of each ``DOCUMENT_FILE`` that is not known to hold only text or pictures."""
    files = graph._of_kind(StepBasic_DocumentFile)
    if not files:
        return {}
    names: dict[int, list[str]] = {file: [] for file in files}
    for assignment in sorted(graph._of_kind(StepAP214_AppliedExternalIdentificationAssignment)):
        entity = graph._entities[assignment - 1]
        for file in graph._targets(assignment, files):
            names[file].append(_text(entity.AssignedId()))  # type: ignore[attr-defined]
    found: dict[int, str] = {}
    for file, own in names.items():
        document = graph._entities[file - 1]
        own.extend([_text(document.Id()), _text(document.Name())])  # type: ignore[attr-defined]
        suffixes = {PurePosixPath(name.replace("\\", "/")).suffix.lower() for name in own}
        if suffixes.isdisjoint(_DOCUMENT_SUFFIXES):
            found[file] = next((name for name in own if name), "")
    return found


def _representations_with_geometry(graph: _ShapeGraph) -> set[int]:
    """The representations with a solid, face or surface, also a mapped or related one."""
    geometry = graph._solids | graph._of_kind(
        (
            StepShape_FaceBasedSurfaceModel,
            StepShape_GeometricSet,
            StepShape_ShellBasedSurfaceModel,
            StepShape_TopologicalRepresentationItem,
            StepVisual_TessellatedItem,
        )
    )
    geometry -= graph._of_kind(StepShape_GeometricCurveSet)
    # Of a complex entity or of a type OCCT has no class for.
    geometry.update(
        index
        for index, names in graph._names.items()
        if any(name.startswith("TESSELLATED_") for name in names)
    )
    leads_to: dict[int, list[int]] = {
        representation: [other for link, other in related if not graph._with_transformation(link)]
        for representation, related in _relationships(graph).items()
    }
    direct: list[int] = []
    for representation in graph._representations:
        if graph._targets(representation, geometry):
            direct.append(representation)
        for item in graph._targets(representation, graph._items):
            for mapped in graph._mapped(item):
                leads_to.setdefault(mapped, []).append(representation)
    return _reached(direct, leads_to)


def _placed_components(graph: _ShapeGraph, uses: dict[int, tuple[int, int]]) -> set[int]:
    """The components with a ``CONTEXT_DEPENDENT_SHAPE_REPRESENTATION`` for one of their uses."""
    return {
        uses[use][1]
        for placement in graph._of_kind(
            StepShape_ContextDependentShapeRepresentation, "CONTEXT_DEPENDENT_SHAPE_REPRESENTATION"
        )
        for shape in graph._references[placement]
        for use in graph._references[shape]
        if use in uses
    }


def _reached(start: list[int], following: dict[int, list[int]]) -> set[int]:
    """Everything that can be reached from ``start`` along ``following``, ``start`` included."""
    found = set(start)
    pending = list(found)
    while pending:
        for index in following.get(pending.pop(), ()):
            if index not in found:
                found.add(index)
                pending.append(index)
    return found


def _product_name(graph: _ShapeGraph, definition: int) -> str:
    """The quoted name of a product and a space, or nothing when the file gives no name."""
    formation = graph._entities[definition - 1].Formation()  # type: ignore[attr-defined]
    product = formation.OfProduct() if formation is not None else None
    name = _text(product.Name()) or _text(product.Id()) if product is not None else ""
    return f"{name!r} " if name else ""


def _text(string: TCollection_HAsciiString | None) -> str:
    """A string of the file; empty when it is missing or its bytes are not UTF-8."""
    if string is None:
        return ""
    try:
        return str(string.ToCString())
    except UnicodeDecodeError:
        return ""
