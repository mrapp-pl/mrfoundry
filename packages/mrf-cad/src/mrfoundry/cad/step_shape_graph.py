"""The graph from the products of a STEP file to their solids, read from the text of the file.

:class:`_ShapeGraph` finds the entities on that way that OCCT does not follow (#2277).
:mod:`mrfoundry.cad.step_missing_bodies` uses the graph for its own checks and puts the results
together; this module does not import it.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Literal

from OCP.StepBasic import StepBasic_ProductDefinition
from OCP.StepData import StepData_UndefinedEntity
from OCP.StepRepr import (
    StepRepr_MappedItem,
    StepRepr_NextAssemblyUsageOccurrence,
    StepRepr_Representation,
    StepRepr_RepresentationMap,
    StepRepr_RepresentationRelationshipWithTransformation,
    StepRepr_ShapeRepresentationRelationship,
)
from OCP.StepShape import StepShape_ShapeDefinitionRepresentation, StepShape_ShapeRepresentation

from mrfoundry.cad.step_dropped_solids import _SOLID_NAMES, _SOLID_TYPES
from mrfoundry.cad.step_entities import _checked_references, _step_name, _type_names

# The STEP names of representations that hold no part of a product, even when a
# ``SHAPE_REPRESENTATION_RELATIONSHIP`` ties them to its shape: drawings and construction geometry.
_AUXILIARY_REPRESENTATIONS = frozenset({"DRAUGHTING_MODEL", "CONSTRUCTIVE_GEOMETRY_REPRESENTATION"})


# The STEP types of the entities that give a product its representation, from the representation
# to the product; see :meth:`_ShapeGraph._shape_definitions`.
_DEFINITION_PATH = (
    "SHAPE_DEFINITION_REPRESENTATION",
    "PRODUCT_DEFINITION_SHAPE",
    "PRODUCT_DEFINITION",
)

_COMPONENT_USE = "NEXT_ASSEMBLY_USAGE_OCCURRENCE"

# A node of the graph in :meth:`_ShapeGraph._built_copies`: a kind and an entity.
type _Node = tuple[Literal["product", "shape", "items", "solid"], int]

# Numbers of copies stop growing here: with nested assemblies they can double at each level.
_MAX_COPIES = 2**62


class _ShapeGraph:
    """How the products of a STEP file lead to their solids, read from the text of the file (#2277).

    OCCT leaves out, without a message, everything behind an entity it does not resolve or does
    not follow, B-rep solids too. Its own entities do not show that way: they return ``None`` for
    what is not resolved. The references in the text do. Entities are named here by their
    position in the file (1 for the first one).

    A solid behind a second relationship in a row or a plain ``REPRESENTATION_RELATIONSHIP`` is
    found by :func:`~mrfoundry.cad.step_missing_bodies.distant_solids`. Not found, because the
    file does not say that the solid is a part of the product: one behind a plain
    ``PROPERTY_DEFINITION_REPRESENTATION``. OCCT leaves it out too.

    ``entities`` and ``built`` are the result of
    :func:`~mrfoundry.cad.step_dropped_solids._transfer_results`. No step searches the file or a
    list of items again for each entity, so the time grows with the size of the file.

    Raises:
        StepError: the text of the file does not have the entities of the model
            (:func:`~mrfoundry.cad.step_entities._checked_references`).
    """

    def __init__(self, entities: list[object], built: set[int], file_path: Path) -> None:
        self._entities = entities
        self._built = {index for index, entity in enumerate(entities, 1) if id(entity) in built}
        # The STEP names of the entities OCCT does not resolve.
        self._names = {
            index: frozenset(_type_names(entity))
            for index, entity in enumerate(entities, 1)
            if isinstance(entity, StepData_UndefinedEntity)
        }
        # The k-th entity instance in the file is entity k of the model.
        references = _checked_references(file_path, len(entities))
        position = {name: index for index, name in enumerate(references, 1)}
        self._references: list[list[int]] = [
            [],  # entities are counted from 1
            *(
                [position[name] for name in names if name in position]
                for names in references.values()
            ),
        ]
        self._representations = self._of_kind(StepRepr_Representation) | {
            index
            for index, names in self._names.items()
            if any(name.endswith("REPRESENTATION") for name in names)
        }
        self._items = self._of_kind(StepRepr_MappedItem, "MAPPED_ITEM")
        self._maps = self._of_kind(StepRepr_RepresentationMap, "REPRESENTATION_MAP")
        self._products = self._of_kind(StepBasic_ProductDefinition, "PRODUCT_DEFINITION")
        self._solids = self._of_kind(_SOLID_TYPES, *_SOLID_NAMES)
        self._with_solid = self._representations_with_solid()
        self._definitions = self._shape_definitions()
        self._related = self._relationships()

    def _of_kind(self, resolved: type | tuple[type, ...], *names: str) -> set[int]:
        """The entities of an OCCT class, and the unresolved ones with one of the STEP names."""
        found = {
            index for index, entity in enumerate(self._entities, 1) if isinstance(entity, resolved)
        }
        found.update(index for index, own in self._names.items() if not own.isdisjoint(names))
        return found

    def _targets(self, index: int, kind: set[int]) -> list[int]:
        """The entities of ``kind`` that entity ``index`` references."""
        return [target for target in self._references[index] if target in kind]

    def _mapped(self, item: int) -> list[int]:
        """The representation that a mapped item places."""
        return [
            representation
            for source in self._targets(item, self._maps)
            for representation in self._targets(source, self._representations)
        ]

    def _representations_with_solid(self) -> set[int]:
        """The representations that hold a solid of any type, also through mapped items."""
        direct: list[int] = []
        placed_in: dict[int, list[int]] = {}
        for representation in self._representations:
            if self._targets(representation, self._solids):
                direct.append(representation)
            for item in self._targets(representation, self._items):
                for mapped in self._mapped(item):
                    placed_in.setdefault(mapped, []).append(representation)
        return _closure(direct, placed_in)

    def _shape_definitions(self) -> list[tuple[tuple[int, int, int], int]]:
        """The representations that define the shape of a product.

        Each comes with the entities that tie it to the product: the
        ``SHAPE_DEFINITION_REPRESENTATION``, the ``PRODUCT_DEFINITION_SHAPE`` and the
        ``PRODUCT_DEFINITION``. The shape of a feature (``SHAPE_ASPECT``) or of a placement has
        no product there and is left out.
        """
        definitions = self._of_kind(
            StepShape_ShapeDefinitionRepresentation, "SHAPE_DEFINITION_REPRESENTATION"
        )
        return [
            ((definition, shape, product), representation)
            for definition in sorted(definitions)
            for representation in self._targets(definition, self._representations)
            if self._is_part(representation)
            for shape in self._references[definition]
            if shape != representation
            for product in self._targets(shape, self._products)
        ]

    def _relationships(self) -> dict[int, list[tuple[int, int]]]:
        """Each related representation: the relationship and the representation at its other end."""
        related: dict[int, list[tuple[int, int]]] = {}
        for relationship in self._of_kind(
            StepRepr_ShapeRepresentationRelationship, "SHAPE_REPRESENTATION_RELATIONSHIP"
        ):
            ends = self._targets(relationship, self._representations)
            if len(ends) == 2 and all(self._is_part(end) for end in ends):
                related.setdefault(ends[0], []).append((relationship, ends[1]))
                related.setdefault(ends[1], []).append((relationship, ends[0]))
        return related

    def _representation_ways(self) -> dict[int, list[tuple[int, int]]]:
        """The ways OCCT takes from each product to the representations it adds up.

        A way is a representation that defines the product and the one reached from it, which is
        the same one or one a relationship away. Two ways can lead to one representation.
        """
        ways: dict[int, list[tuple[int, int]]] = {}
        for path, definition in self._definitions:
            own = ways.setdefault(path[2], [])
            own.append((definition, definition))
            own.extend(
                (definition, other)
                for relationship, other in self._related.get(definition, ())
                if not self._with_transformation(relationship)
            )
        return ways

    def _is_part(self, representation: int) -> bool:
        """Whether a representation can be the shape of a part, not a drawing or an aid to one."""
        names = self._names.get(representation)
        if names is None:
            entity = self._entities[representation - 1]
            return (
                isinstance(entity, StepShape_ShapeRepresentation)
                or type(entity) is StepRepr_Representation
            )
        return names.isdisjoint(_AUXILIARY_REPRESENTATIONS) and any(
            "SHAPE_REPRESENTATION" in name for name in names
        )

    def _is_followed(self, representation: int) -> bool:
        """Whether OCCT builds a shape from a representation of this type."""
        return isinstance(self._entities[representation - 1], StepShape_ShapeRepresentation)

    def _with_transformation(self, relationship: int) -> bool:
        return isinstance(
            self._entities[relationship - 1],
            StepRepr_RepresentationRelationshipWithTransformation,
        ) or "REPRESENTATION_RELATIONSHIP_WITH_TRANSFORMATION" in self._names.get(relationship, ())

    def _lost_representations(self) -> dict[int, str]:
        """The lost entities on the way from a product to the representations with its solids.

        The way is the one OCCT takes: from the representations that define a product, through
        mapped items, and from each representation reached so for one step along its
        relationships. A second step is not taken, as in
        :func:`~mrfoundry.cad.step_dropped_solids._used_representations`;
        :func:`~mrfoundry.cad.step_missing_bodies.distant_solids` takes it. Entities
        that only lead to a representation OCCT built another way have lost nothing, except a
        mapped item: each one places a copy.
        """
        lost: dict[int, str] = {}
        defining = {representation for _path, representation in self._definitions}
        pending: list[tuple[int, bool]] = []  # a representation, and whether to follow relations
        for path, representation in self._definitions:
            unresolved = [
                (index, name)
                for index, name in zip(path, _DEFINITION_PATH, strict=True)
                if index in self._names
            ]
            if (
                unresolved
                and self._is_followed(representation)
                and self._is_left_out(representation)
            ):
                index, name = unresolved[0]
                lost[index] = self._description(index, name)
                continue
            pending.append((representation, True))
        seen: set[tuple[int, bool]] = set()
        while pending:
            representation, with_relations = pending.pop()
            if (representation, with_relations) in seen:
                continue
            seen.add((representation, with_relations))
            if not self._is_followed(representation):
                if representation in self._with_solid:
                    lost[representation] = self._description(
                        representation, self._representation_type(representation)
                    )
                continue
            for item in self._targets(representation, self._items):
                mapped = self._mapped(item)
                if item not in self._names:
                    pending.extend((target, True) for target in mapped)
                elif not self._with_solid.isdisjoint(mapped):
                    lost[item] = self._description(item, "MAPPED_ITEM")
            for relationship, other in (
                self._related.get(representation, ()) if with_relations else ()
            ):
                placed = self._with_transformation(relationship)
                if relationship not in self._names and not placed:
                    pending.append((other, False))
                # A representation of another product is a component, see _lost_components.
                elif self._is_left_out(other) and not (placed and other in defining):
                    lost[relationship] = self._description(
                        relationship, "SHAPE_REPRESENTATION_RELATIONSHIP"
                    )
        return lost

    def _is_left_out(self, representation: int) -> bool:
        """Whether a representation holds a solid and OCCT built no shape from it."""
        return representation in self._with_solid and representation not in self._built

    def _lost_components(self) -> dict[int, str]:
        """The uses of a component (``NEXT_ASSEMBLY_USAGE_OCCURRENCE``) whose solids are missing.

        OCCT places a component only with a ``CONTEXT_DEPENDENT_SHAPE_REPRESENTATION`` it resolves,
        and drops the use otherwise. The use can still be complete, as an entry of a parts list:
        the assembly can hold the solids itself, or place them with mapped items. So the number of
        copies of each solid that OCCT built is compared with the number the uses ask for.
        """
        uses = {
            use: (ends[0], ends[1])
            for use in sorted(self._of_kind(StepRepr_NextAssemblyUsageOccurrence, _COMPONENT_USE))
            if len(ends := self._targets(use, self._products)) == 2
        }
        if self._built.issuperset(uses):
            return {}
        built, order, graph = self._built_copies(uses)
        wanted = self._wanted_copies(uses)
        uses_of: dict[int, list[int]] = {}
        for use, (_assembly, component) in uses.items():
            uses_of.setdefault(component, []).append(use)
        # The copies OCCT built of the rarest solid behind each node.
        rarest: dict[_Node, float] = {}
        for node in reversed(order):
            behind = [
                rarest.get(target, math.inf)
                for target in graph.get(node, ())
                if target[0] != "product"
            ]
            rarest[node] = built[node] if node[0] == "solid" else min(behind, default=math.inf)
        short = [
            product
            for product, count in wanted.items()
            if product in uses_of and rarest.get(("product", product), math.inf) < max(count, 1)
        ]
        sharing = set(self._short_of_shared_solids(uses, wanted, built, graph)).difference(short)
        short.extend(sharing)
        lost: dict[int, str] = {}
        seen: set[int] = set()
        while short:
            product = short.pop()
            if product in seen:
                continue
            seen.add(product)
            unplaced: list[int] = []
            placed = 0
            for use in uses_of.get(product, ()):
                assembly = uses[use][0]
                copies = built.get(("product", assembly), 0)
                if copies < max(wanted.get(assembly, 0), 1):
                    short.append(assembly)  # its own uses are missing, and this one with them
                if use in self._built:
                    placed += copies
                elif copies and (wanted.get(assembly, 0) or not wanted.get(product, 0)):
                    unplaced.append(use)
            # Copies that came another way, for example with mapped items, stand for some uses.
            # With a shared solid they can be those of the other component.
            found = rarest.get(("product", product), math.inf)
            other = 0 if found == math.inf or product in sharing else int(found) - placed
            for use in unplaced[max(other, 0) :]:
                lost[use] = (
                    f"{self._description(use, _COMPONENT_USE)}, a component OCCT does not place"
                )
        return lost

    def _built_copies(
        self, uses: dict[int, tuple[int, int]]
    ) -> tuple[dict[_Node, int], list[_Node], dict[_Node, list[_Node]]]:
        """How often OCCT built each product, representation and solid, with the graph of them.

        A representation has two nodes: ``"shape"`` with the representations related to it, and
        ``"items"`` without, because OCCT takes only one step along the relationships.
        """
        graph: dict[_Node, list[_Node]] = {}
        nodes: set[_Node] = {("product", product) for product in self._products}
        for product, representation in {(path[2], shape) for path, shape in self._definitions}:
            graph.setdefault(("product", product), []).append(("shape", representation))
        for representation in self._representations:
            related = {
                other
                for relationship, other in self._related.get(representation, ())
                if not self._with_transformation(relationship)
            }
            graph["shape", representation] = [
                ("items", shape) for shape in sorted({representation} | related)
            ]
            graph["items", representation] = [
                *(("solid", solid) for solid in self._targets(representation, self._solids)),
                *(
                    ("shape", mapped)
                    for item in self._targets(representation, self._items)
                    for mapped in self._mapped(item)
                ),
            ]
        # OCCT starts from the products no use it resolves has as a component.
        components: set[int] = set()
        for use, (assembly, component) in uses.items():
            if use not in self._names:
                components.add(component)
            if use in self._built:
                graph.setdefault(("product", assembly), []).append(("product", component))
        nodes.update(graph)
        nodes.update(target for targets in graph.values() for target in targets)
        start: dict[_Node, int] = {
            ("product", product): 1 for product in self._products - components
        }
        counts, order = _path_counts(nodes, graph, start)
        return counts, order, graph

    def _wanted_copies(self, uses: dict[int, tuple[int, int]]) -> dict[int, int]:
        """How often each product of an assembly is asked for, through all levels of the assembly.

        An assembly that has no shape and places nothing, such as another view of one that does,
        asks for no copies of its own.
        """
        graph: dict[int, list[int]] = {}
        for assembly, component in uses.values():
            graph.setdefault(assembly, []).append(component)
        with_shape = {path[2] for path, _representation in self._definitions}
        with_shape.update(uses[use][0] for use in uses if use in self._built)
        components = {component for _assembly, component in uses.values()}
        start = dict.fromkeys(with_shape - components, 1)
        counts, order = _path_counts(components | set(graph), graph, start)
        return {product: counts[product] for product in order}

    def _short_of_shared_solids(
        self,
        uses: dict[int, tuple[int, int]],
        wanted: dict[int, int],
        built: dict[_Node, int],
        graph: dict[_Node, list[_Node]],
    ) -> list[int]:
        """The components that share a solid with another one, when OCCT built too few copies.

        Only components without components: a subassembly can repeat the solids of its parts.
        """
        assemblies = {assembly for assembly, _component in uses.values()}
        parts: list[_Node] = [("product", part) for part in wanted if part not in assemblies]
        asked: dict[_Node, int] = {part: max(wanted[part[1]], 1) for part in parts}
        layers = [parts]
        for _layer in ("shape", "items", "solid"):
            following: dict[_Node, None] = {}
            for node in layers[-1]:
                for target in graph.get(node, ()):
                    if target[0] == _layer:
                        asked[target] = asked.get(target, 0) + asked[node]
                        following[target] = None
            layers.append(list(following))
        short = {solid for solid in layers[-1] if built.get(solid, 0) < asked[solid]}
        for layer in reversed(layers[:-1]):
            short |= {node for node in layer if not short.isdisjoint(graph.get(node, ()))}
        return [
            part[1]
            for part in parts
            if part in short and built.get(part, 0) < max(wanted[part[1]], 1)
        ]

    def _representation_type(self, representation: int) -> str:
        """The STEP type of a representation; the most specific one of a complex entity."""
        names = self._names.get(representation)
        if names is None:
            return _step_name(self._entities[representation - 1])
        return max(sorted(name for name in names if "REPRESENTATION" in name), key=len)

    @staticmethod
    def _description(index: int, step_type: str) -> str:
        return f"{step_type} (entity {index} in the file)"


def _closure(start: list[int], following: dict[int, list[int]]) -> set[int]:
    """Everything that can be reached from ``start`` along ``following``, ``start`` included."""
    found = set(start)
    pending = list(found)
    while pending:
        for index in following.get(pending.pop(), ()):
            if index not in found:
                found.add(index)
                pending.append(index)
    return found


def _path_counts[Node](
    nodes: set[Node], graph: dict[Node, list[Node]], start: dict[Node, int]
) -> tuple[dict[Node, int], list[Node]]:
    """The number of paths from ``start`` to each node, and the nodes with each before its targets.

    Nodes on a cycle or behind one are not in the order, and their counts mean nothing.
    """
    counts = dict.fromkeys(nodes, 0)
    counts.update(start)
    open_edges = dict.fromkeys(nodes, 0)
    for targets in graph.values():
        for target in targets:
            open_edges[target] += 1
    order = [node for node, count in open_edges.items() if not count]
    for node in order:  # grows while it runs
        for target in graph.get(node, ()):
            counts[target] = min(counts[target] + counts[node], _MAX_COPIES)
            open_edges[target] -= 1
            if not open_edges[target]:
                order.append(target)
    return counts, order
