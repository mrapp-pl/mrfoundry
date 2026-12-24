"""Bodies of a STEP file that are switched off (hidden) in CAD.

OCCT reads a hidden body like any other one, so it becomes part of the casting (#2292). It stays
there, because hiding a body does not always mean that it is not material;
:func:`hidden_body_count` counts such bodies, so that the import can say so.

An ``INVISIBILITY`` entity lists what is hidden: a ``STYLED_ITEM``, which names a body, a
``PRESENTATION_LAYER_ASSIGNMENT``, which lists the content of a layer, or a representation.
A ``CONTEXT_DEPENDENT_OVER_RIDING_STYLED_ITEM`` hides its item in some components of an assembly
only.

Not counted: a ``CONTEXT_DEPENDENT_INVISIBILITY``, which hides something in one view only; a
context of an over-riding style that is not the placement of a component; and the surfaces of a
``GEOMETRIC_SET``.

The count can be too high in two rare cases, where a body is hidden in a part of its places only:
one component deep in a nested assembly (``SPECIFIED_HIGHER_USAGE_OCCURRENCE``) counts in every copy
of its subassembly, and one of several mapped items, hidden in one placement of a component, counts
as if the whole component were hidden there.

A body also counts when only its exact form is hidden and linked triangles in another representation
are not.
"""

from __future__ import annotations

from OCP.StepRepr import (
    StepRepr_NextAssemblyUsageOccurrence,
    StepRepr_ProductDefinitionShape,
    StepRepr_SpecifiedHigherUsageOccurrence,
)
from OCP.StepShape import (
    StepShape_ConnectedFaceSet,
    StepShape_ContextDependentShapeRepresentation,
    StepShape_Face,
    StepShape_FaceBasedSurfaceModel,
    StepShape_ShellBasedSurfaceModel,
)
from OCP.StepVisual import (
    StepVisual_ContextDependentInvisibility,
    StepVisual_ContextDependentOverRidingStyledItem,
    StepVisual_Invisibility,
    StepVisual_PresentationLayerAssignment,
    StepVisual_StyledItem,
    StepVisual_TessellatedShell,
    StepVisual_TessellatedSolid,
)

from mrfoundry.cad.step_shape_graph import _COMPONENT_USE, _path_counts, _ShapeGraph

# Items of a representation, besides solids, that stand for a body.
_SURFACE_BODY_TYPES = (StepShape_ShellBasedSurfaceModel, StepShape_FaceBasedSurfaceModel)
_TESSELLATED_BODY_TYPES = (StepVisual_TessellatedShell, StepVisual_TessellatedSolid)

_CONTEXT_STYLE = "CONTEXT_DEPENDENT_OVER_RIDING_STYLED_ITEM"

# A node on the way from a product to a body: a kind and an entity. The kinds are ``"product"``,
# ``"body"``, ``"shape"`` and ``"items"`` for a representation, as in
# :meth:`~mrfoundry.cad.step_shape_graph._ShapeGraph._built_copies`, and one more for a
# representation as a part of one product; see :func:`_parents`.
type _Node = tuple[str, int]


def hidden_body_count(graph: _ShapeGraph) -> int:
    """The number of bodies in the shape OCCT built that the file marks as hidden.

    A body is a solid or a surface model. Each copy counts: a hidden body of a part that an
    assembly places twice is two hidden bodies. Hidden curves, axes, annotations and empty layers
    are not bodies and do not count.
    """
    hidden, hidden_in = _hidden_entities(graph)
    if not hidden and not hidden_in:
        return 0
    faces = graph._of_kind(StepShape_Face)
    shells = graph._of_kind(StepShape_ConnectedFaceSet)
    exact = graph._solids | graph._of_kind(_SURFACE_BODY_TYPES)
    # Triangles that refer to an exact body or shell are only another form of it.
    tessellated = {
        body
        for body in graph._of_kind(_TESSELLATED_BODY_TYPES)
        if exact.isdisjoint(graph._references[body]) and shells.isdisjoint(graph._references[body])
    }
    bodies = graph._built & (exact | tessellated)
    # A shell or a body is hidden too when everything it is made of is hidden.
    for wholes, parts in ((shells, faces), (bodies, faces | shells)):
        for whole in wholes:
            own = graph._targets(whole, parts)
            if own and hidden.issuperset(own):
                hidden.add(whole)
            elif own and all(part in hidden_in for part in own):
                uses = set.intersection(*(hidden_in[part] for part in own))
                hidden_in[whole] = hidden_in.get(whole, set()) | uses
    # Hiding the shape of an assembly, which holds only the places of its components, hides them.
    shown = {path[2] for path, shape in graph._definitions if shape not in hidden}
    hidden |= {path[2] for path, shape in graph._definitions if shape in hidden} - shown
    for path, shape in graph._definitions:
        if shape in hidden_in:
            hidden_in[path[2]] = hidden_in.get(path[2], set()) | hidden_in[shape]
    parents = _parents(graph, bodies, hidden | hidden_in.keys())
    # Bodies in the same places are hidden alike, so each such group is counted once.
    groups: dict[object, list[int]] = {}
    for body in bodies:
        places = frozenset(parents.get(("body", body), ()))
        key = (places, body in hidden, frozenset(hidden_in.get(body, ())))
        groups.setdefault(key, []).append(body)
    components = {
        graph._targets(use, graph._products)[-1]
        for use in graph._of_kind(StepRepr_NextAssemblyUsageOccurrence)
        if graph._targets(use, graph._products)
    }
    # OCCT starts from the products that are not a component.
    tops = graph._products - components
    return sum(
        len(group) * _hidden_copies(group[0], parents, tops, hidden, hidden_in)
        for group in groups.values()
    )


def _hidden_entities(graph: _ShapeGraph) -> tuple[set[int], dict[int, set[int]]]:
    """What is hidden everywhere, and what is hidden only in some uses of a component.

    The second result gives for an entity the ``NEXT_ASSEMBLY_USAGE_OCCURRENCE`` entities it is
    hidden in.
    """
    styles = graph._of_kind(
        StepVisual_StyledItem, "STYLED_ITEM", "OVER_RIDING_STYLED_ITEM", _CONTEXT_STYLE
    )
    in_context = graph._of_kind(StepVisual_ContextDependentOverRidingStyledItem, _CONTEXT_STYLE)
    layers = graph._of_kind(StepVisual_PresentationLayerAssignment, "PRESENTATION_LAYER_ASSIGNMENT")
    invisibilities = graph._of_kind(StepVisual_Invisibility, "INVISIBILITY") - graph._of_kind(
        StepVisual_ContextDependentInvisibility, "CONTEXT_DEPENDENT_INVISIBILITY"
    )
    listed = {item for entity in invisibilities for item in graph._references[entity]}
    listed |= {item for layer in listed & layers for item in graph._references[layer]}
    hidden = listed - styles - layers
    hidden_in: dict[int, set[int]] = {}
    placed_uses = _placed_uses(graph)
    for style in listed & styles:
        references = graph._references[style]
        # The attributes are the styles, the item, the style that is replaced (another
        # ``STYLED_ITEM``) and the contexts; a plain ``STYLED_ITEM`` ends with the item.
        end = next((i for i, target in enumerate(references) if target in styles), len(references))
        contexts = references[end + 1 :]
        if not end or len(graph._names.get(style, ())) > 1:
            # A complex entity lists its types in alphabetical order, so the item is the last one.
            end, contexts = len(references), references[:-1]
        if not references:
            continue
        item = references[end - 1]
        if style in in_context:
            for context in contexts:
                hidden_in.setdefault(item, set()).update(placed_uses.get(context, ()))
        else:
            hidden.add(item)
    return hidden, hidden_in


def _placed_uses(graph: _ShapeGraph) -> dict[int, set[int]]:
    """The uses of a component that each ``CONTEXT_DEPENDENT_SHAPE_REPRESENTATION`` places."""
    shapes = graph._of_kind(StepRepr_ProductDefinitionShape, "PRODUCT_DEFINITION_SHAPE")
    uses = graph._of_kind(StepRepr_NextAssemblyUsageOccurrence, _COMPONENT_USE)
    higher_uses = graph._of_kind(
        StepRepr_SpecifiedHigherUsageOccurrence, "SPECIFIED_HIGHER_USAGE_OCCURRENCE"
    )
    return {
        placement: {
            use
            for shape in graph._targets(placement, shapes)
            for use in graph._targets(shape, uses)
            + [
                # The attributes end with the use of the subassembly and the use inside it.
                graph._targets(higher, uses)[-1]
                for higher in graph._targets(shape, higher_uses)
                if graph._targets(higher, uses)
            ]
        }
        for placement in graph._of_kind(
            StepShape_ContextDependentShapeRepresentation, "CONTEXT_DEPENDENT_SHAPE_REPRESENTATION"
        )
    }


def _parents(
    graph: _ShapeGraph, bodies: set[int], maybe_hidden: set[int]
) -> dict[_Node, list[tuple[_Node, int | None]]]:
    """The nodes that lead to each node, each with the entity that places the copy, if any.

    That entity is a ``MAPPED_ITEM`` or a ``NEXT_ASSEMBLY_USAGE_OCCURRENCE``, or the representation
    that defines a product and leads to another one. The ways are those OCCT takes, as in
    :meth:`~mrfoundry.cad.step_shape_graph._ShapeGraph._built_copies`. A body that a product
    reaches in several ways is in the shape once
    (:mod:`mrfoundry.cad.step_repeated_shapes`), so only one way is kept: one that
    is not in ``maybe_hidden``, if there is one.
    """
    parents: dict[_Node, list[tuple[_Node, int | None]]] = {}

    def add(parent: _Node, child: _Node, placed_by: int | None = None) -> None:
        parents.setdefault(child, []).append((parent, placed_by))

    for product, ways in graph._representation_ways().items():
        reached: set[int] = set()
        listed: set[int] = set()  # the items of these representations
        for definition, representation in sorted(
            ways, key=lambda way: not maybe_hidden.isdisjoint(way)
        ):
            if representation in reached:
                continue
            own: _Node = (f"items of product {product}", representation)
            add(("product", product), own, definition)
            for body in set(graph._targets(representation, bodies)) - listed:
                add(own, ("body", body))
            for item in set(graph._targets(representation, graph._items)) - listed:
                for mapped in graph._mapped(item):
                    add(own, ("shape", mapped), item)
            reached.add(representation)
            listed.update(graph._references[representation])
    for representation in graph._representations:
        related = {
            other
            for relationship, other in graph._related.get(representation, ())
            if not graph._with_transformation(relationship)
        }
        for shape in {representation} | related:
            add(("shape", representation), ("items", shape))
        for body in graph._targets(representation, bodies):
            add(("items", representation), ("body", body))
        for item in graph._targets(representation, graph._items):
            for mapped in graph._mapped(item):
                add(("items", representation), ("shape", mapped), item)
    for use in graph._of_kind(StepRepr_NextAssemblyUsageOccurrence) & graph._built:
        ends = graph._targets(use, graph._products)
        if len(ends) == 2:
            add(("product", ends[0]), ("product", ends[1]), use)
    return parents


def _hidden_copies(
    body: int,
    parents: dict[_Node, list[tuple[_Node, int | None]]],
    tops: set[int],
    hidden: set[int],
    hidden_in: dict[int, set[int]],
) -> int:
    """How many copies of ``body`` are hidden: all copies without those that stay visible."""
    target: _Node = ("body", body)
    above = {target}  # the body and everything that leads to it
    entities: set[int] = set()
    pending = [target]
    while pending:
        node = pending.pop()
        entities.add(node[1])
        for parent, placed_by in parents.get(node, ()):
            if placed_by is not None:
                entities.add(placed_by)
            if parent not in above:
                above.add(parent)
                pending.append(parent)
    off = {use for entity in entities & hidden_in.keys() for use in hidden_in[entity]}
    off = (off & entities) | (hidden & entities)
    if not off:
        return 0

    def copies(skipped: set[int]) -> int:
        children: dict[_Node, list[_Node]] = {}
        for node in above:
            for parent, placed_by in parents.get(node, ()):
                if node[1] not in skipped and placed_by not in skipped:
                    children.setdefault(parent, []).append(node)
        start = {node: 1 for node in above if node[1] in tops and node[1] not in skipped}
        return _path_counts(above, children, start)[0][target]

    every = copies(set())
    # OCCT also builds a representation without a product; the graph has no way to its bodies.
    return every - copies(off) if every else 1
