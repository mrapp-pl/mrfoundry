"""Bodies of a STEP file that OCCT leaves out without a message.

:func:`lost_solids` lists the solids behind entities OCCT does not follow: those that
:class:`~mrfoundry.cad.step_shape_graph._ShapeGraph` finds, else those found here. Two kinds are
found here, bodies left out although OCCT follows every entity it reaches (#2301):

- a component of an assembly whose shape is in another file (:func:`external_components`);
- a solid that only a chain of relationships ties to its product (:func:`distant_solids`).

Both work on the graph that :mod:`mrfoundry.cad.step_read` built for the file. Entities are named
by their position in the file (1 for the first one), as there. The time grows with the size of the
file.
"""

from __future__ import annotations

import re
from pathlib import PurePosixPath

from OCP.StepAP214 import StepAP214_AppliedExternalIdentificationAssignment
from OCP.StepBasic import (
    StepBasic_Document,
    StepBasic_DocumentFile,
    StepBasic_DocumentProductEquivalence,
    StepBasic_DocumentReference,
    StepBasic_Product,
    StepBasic_ProductDefinition,
    StepBasic_ProductDefinitionFormation,
    StepBasic_ProductDefinitionWithAssociatedDocuments,
)
from OCP.StepGeom import (
    StepGeom_GeometricRepresentationItem,
    StepGeom_Placement,
    StepGeom_Point,
    StepGeom_Vector,
)
from OCP.StepRepr import (
    StepRepr_NextAssemblyUsageOccurrence,
    StepRepr_ProductDefinitionShape,
    StepRepr_PropertyDefinition,
    StepRepr_PropertyDefinitionRepresentation,
    StepRepr_RepresentationRelationship,
    StepRepr_RepresentationRelationshipWithTransformation,
    StepRepr_ShapeRepresentationRelationship,
    StepRepr_ShapeRepresentationRelationshipWithTransformation,
)
from OCP.StepShape import (
    StepShape_ContextDependentShapeRepresentation,
    StepShape_GeometricSet,
    StepShape_ShapeDefinitionRepresentation,
    StepShape_TopologicalRepresentationItem,
    StepShape_Vertex,
)
from OCP.StepVisual import StepVisual_TessellatedItem
from OCP.TCollection import TCollection_HAsciiString

from mrfoundry.cad.step_shape_graph import _ShapeGraph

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

# Files that hold text, tables, pictures or drawings. A component without a shape that refers only
# to such files, for example an adhesive with its data sheet, has no body that could be missing.
_DOCUMENT_SUFFIXES = frozenset(
    {
        *(".pdf", ".txt", ".rtf", ".htm", ".html", ".md", ".json"),
        *(".doc", ".docx", ".docm", ".odt", ".xls", ".xlsx", ".xlsm", ".ods", ".csv"),
        *(".ppt", ".pptx", ".odp", ".dwg", ".dxf"),
        *(".bmp", ".gif", ".jpg", ".jpeg", ".png", ".svg", ".tif", ".tiff", ".webp"),
    }
)
# One of these names tells that a file is a model, also when another name looks like a document.
_STEP_SUFFIXES = frozenset({".stp", ".step", ".p21", ".stpz"})

# The ``DOCUMENT_TYPE`` of a ``DOCUMENT`` that stands for a CAD file: OCCT writes a component in
# another file so with the AP203 schema.
_CAD_FILE_TYPE = "cad_filename"


def lost_solids(graph: _ShapeGraph) -> list[str]:
    """The entities that OCCT does not follow and that have a solid of a product behind them.

    In file order, each with its position. When a component is left out because of an entity
    inside it, only that entity is reported, not the component.
    """
    lost = graph._lost_representations() or graph._lost_components() or distant_solids(graph)
    return [lost[index] for index in sorted(lost)]


def distant_solids(graph: _ShapeGraph) -> dict[int, str]:
    """The relationships OCCT does not follow that lead from a product to a solid left out.

    OCCT takes one step along a ``SHAPE_REPRESENTATION_RELATIONSHIP`` and none along a plain
    ``REPRESENTATION_RELATIONSHIP``. Here both are followed to the end. The way stops at a
    representation that has a definition of its own: it is the shape of another product or of a
    feature. A representation that only repeats solids OCCT built has lost nothing.

    Only solids are looked for: a surface model with a closed shell at the end of such a chain is
    still left out without a message.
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
            else:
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
    An assembly node without components here counts like a part: they can be in its file.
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
    # Two definitions of one version of a product, for example two views of it, share its shape.
    definitions_of = _definitions_of_formations(graph)
    siblings = {one: own for own in definitions_of.values() for one in own}
    own_shape = [
        sibling
        for path, shape in graph._definitions
        if shape in with_geometry
        for sibling in siblings.get(path[2], [path[2]])
    ]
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
        f"{_component_name(graph, component, files[component])}"
        f"{graph._description(component, 'PRODUCT_DEFINITION')}"
        for component in sorted(absent - above or absent)
    ]


def _files_of_products(graph: _ShapeGraph) -> dict[int, str]:
    """The products that refer to a file with geometry, each with the name of the first one.

    Four ways lead from a file (:func:`_geometry_files`) to a product: a document reference to
    the file; one to a ``DOCUMENT`` whose ``DOCUMENT_PRODUCT_EQUIVALENCE`` leads to the product
    that stands for the file (OCCT writes this one and reads both); the product is a
    ``PRODUCT_DEFINITION_WITH_ASSOCIATED_DOCUMENTS`` itself; and a property of the file is
    represented by the shape representation of the product.
    """
    names = _geometry_files(graph)
    if not names:
        return {}
    files = set(names)
    # A reference can name the definition, its version, its shape or the product itself.
    products_of = {product: [product] for product in graph._products}
    products_of.update(_definitions_of_formations(graph))
    formations = graph._of_kind(StepBasic_ProductDefinitionFormation)
    names_of_product = graph._of_kind(StepBasic_Product)
    for formation in sorted(formations):
        for product in graph._targets(formation, names_of_product):
            products_of.setdefault(product, []).extend(products_of.get(formation, ()))
    for shape in graph._of_kind(StepRepr_ProductDefinitionShape):
        products_of[shape] = graph._targets(shape, graph._products)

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

    for reference in sorted(graph._of_kind(StepBasic_DocumentReference)):
        targets = graph._references[reference]
        linked = next((file_of[target] for target in targets if target in file_of), None)
        if linked is None:
            continue
        for target in targets:
            for product in products_of.get(target, ()):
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


def _definitions_of_formations(graph: _ShapeGraph) -> dict[int, list[int]]:
    """The product definitions of each version of a product (``PRODUCT_DEFINITION_FORMATION``)."""
    formations = graph._of_kind(StepBasic_ProductDefinitionFormation)
    found: dict[int, list[int]] = {}
    for product in sorted(graph._products):
        for formation in graph._targets(product, formations):
            found.setdefault(formation, []).append(product)
    return found


def _geometry_files(graph: _ShapeGraph) -> dict[int, str]:
    """The name of each file that is not known to hold only text, pictures or drawings.

    A complex entity has no attributes here, so it is not looked at.
    """
    files = {
        index
        for index in graph._of_kind(StepBasic_Document)
        if _is_file(graph._entities[index - 1])
    }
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
        suffixes = {_suffix(name) for name in own}
        if suffixes.isdisjoint(_DOCUMENT_SUFFIXES) or not suffixes.isdisjoint(_STEP_SUFFIXES):
            found[file] = next((name for name in own if name), "")
    return found


def _is_file(entity: object) -> bool:
    """Whether a document is a file: by its class, its type or a name like that of a STEP file."""
    if isinstance(entity, StepBasic_DocumentFile):
        return True
    if not isinstance(entity, StepBasic_Document):
        return False
    kind = entity.Kind()
    return (kind is not None and _text(kind.ProductDataType()) == _CAD_FILE_TYPE) or any(
        _suffix(_text(name)) in _STEP_SUFFIXES for name in (entity.Id(), entity.Name())
    )


def _suffix(name: str) -> str:
    """The suffix of a file name, also of one with a version (``;1``) or of a URL with a query."""
    return PurePosixPath(re.split("[?#;]", name.replace("\\", "/"))[0].strip()).suffix.lower()


def _representations_with_geometry(graph: _ShapeGraph) -> set[int]:
    """The representations with a shape, also a mapped or related one.

    Curves count too: the component has its shape in this file, even if it is no body. Points and
    placements do not: a component in another file has them as well.
    """
    geometry = graph._solids | graph._of_kind(
        (
            StepGeom_GeometricRepresentationItem,
            StepShape_TopologicalRepresentationItem,
            StepVisual_TessellatedItem,
        )
    )
    geometry -= graph._of_kind(
        (StepGeom_Placement, StepGeom_Point, StepGeom_Vector, StepShape_Vertex)
    )
    geometry -= {
        points
        for points in graph._of_kind(StepShape_GeometricSet)
        if not graph._targets(points, geometry)
    }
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


def _component_name(graph: _ShapeGraph, definition: int, file: str) -> str:
    """The names of a component and its file, as far as the file gives them."""
    entity = graph._entities[definition - 1]
    # A complex entity has no attributes here.
    formation = entity.Formation() if isinstance(entity, StepBasic_ProductDefinition) else None
    product = formation.OfProduct() if formation is not None else None
    name = _text(product.Name()) or _text(product.Id()) if product is not None else ""
    words = [repr(name) if name else "a component", *([f"in {file!r}"] if file else [])]
    return f"{' '.join(words)}, "


def _text(string: TCollection_HAsciiString | None) -> str:
    """A string of the file; empty when it is missing or its bytes are not UTF-8."""
    if string is None:
        return ""
    try:
        return str(string.ToCString())
    except UnicodeDecodeError:
        return ""
