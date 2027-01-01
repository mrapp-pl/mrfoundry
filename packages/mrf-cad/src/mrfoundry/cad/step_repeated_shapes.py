"""Parts of a STEP file that are stored in two representations.

A product can have several shape representations: its B-rep and a tessellation of it, or an exact
and a simplified shape. OCCT adds all of them up, so the part is there twice (#2291).

When the file itself says that a shape is the same one, it is kept once
(:func:`without_repeated_shapes`): an item listed in two representations of a product, a
representation a product reaches in two ways, and a tessellated solid or shell with a link to its
exact form, for which OCCT returns the exact shape again. For other pairs the file does not say
whether the second representation repeats the first or adds another body, so both are kept, and
:func:`overlapping_representations` names those that take up the same space.

Read twice with that warning, although the file has a link: triangles linked face by face only or
to the shell of a void, two bodies on one shell, and a mapped item that puts a representation in its
own place.

Read twice without it: a simplified shape in the same representation as the exact one, and a shape
of an assembly, exact or simplified, that repeats its components.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator

from OCP.Bnd import Bnd_Box
from OCP.BRep import BRep_Builder
from OCP.BRepBndLib import BRepBndLib
from OCP.STEPControl import STEPControl_Reader
from OCP.StepRepr import StepRepr_NextAssemblyUsageOccurrence
from OCP.TopAbs import (
    TopAbs_COMPOUND,
    TopAbs_FACE,
    TopAbs_ShapeEnum,
    TopAbs_SHELL,
    TopAbs_SOLID,
)
from OCP.TopExp import TopExp_Explorer
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS_Compound, TopoDS_Iterator, TopoDS_Shape

from mrfoundry.cad.step_occt import _occt_messages_silenced
from mrfoundry.cad.step_shape_graph import _ShapeGraph

# Two bodies share space when their bounding boxes overlap in each direction by more than this
# fraction of the smaller box. A numerical tolerance: the boxes are slightly larger than the
# bodies, so those of bodies that only touch overlap a little too.
_MIN_OVERLAP = 0.01


class _Placed:
    """A shape as a key: equal to another one with the same geometry in the same place.

    ``==`` on the shapes themselves compares Python objects.
    """

    __slots__ = ("shape",)

    def __init__(self, shape: TopoDS_Shape) -> None:
        self.shape = shape

    def __hash__(self) -> int:
        return hash(self.shape)

    def __eq__(self, other: object) -> bool:
        return isinstance(other, _Placed) and self.shape.IsSame(other.shape)


type _Box = tuple[float, float, float, float, float, float]


def without_repeated_shapes(
    reader: STEPControl_Reader, graph: _ShapeGraph, shape: TopoDS_Shape
) -> TopoDS_Shape:
    """``shape`` with each shape that a product reaches in two ways kept once.

    ``shape`` is what ``reader`` built, before any change to it. It is returned as it is when
    nothing repeats.
    """
    pruned: dict[_Placed, TopoDS_Shape] = {}
    uses: dict[int, list[int]] | None = None
    for product, ways in graph._representation_ways().items():
        reached = [shape for _definition, shape in ways if shape in graph._built]
        if len(reached) < 2:
            continue
        whole = _shape_of(reader, graph, product)
        if whole is None or whole.ShapeType() != TopAbs_COMPOUND:
            continue
        if uses is None:
            uses = _uses_by_assembly(graph)
        components = _shapes_of(reader, graph, uses.get(product, []))
        single = _pruned(whole, _shapes_of(reader, graph, reached), components)
        if single is not None:
            pruned[_unplaced(whole)] = single
    return _with_replacements(shape, pruned, {}) if pruned else shape


def overlapping_representations(reader: STEPControl_Reader, graph: _ShapeGraph) -> tuple[str, ...]:
    """The pairs of representations of one product whose different bodies share space.

    Each text names both representations. The check compares the bounding boxes of the bodies, so
    it also finds two different bodies of which one stands in a recess of the other.
    """
    found: dict[tuple[int, int], str] = {}
    for ways in graph._representation_ways().values():
        reached = sorted({shape for _definition, shape in ways} & graph._built)
        if len(reached) < 2:
            continue
        bodies = {
            representation: _bodies(shape)
            for representation in reached
            if (shape := _shape_of(reader, graph, representation)) is not None
        }
        shells = {
            shell
            for own in bodies.values()
            for body in own
            if body.shape.ShapeType() == TopAbs_SOLID
            for shell in _explored(body.shape, TopAbs_SHELL)
        }
        # A body that several representations hold is the same one, and so is the shell of a solid.
        holders = Counter(body for own in bodies.values() for body in own)
        shared = {body for body, count in holders.items() if count > 1} | shells
        boxes = {representation: _boxes(own - shells) for representation, own in bodies.items()}
        # Only the bodies that no other representation holds.
        single = {representation: _boxes(own - shared) for representation, own in bodies.items()}
        for position, first in enumerate(reached):
            for second in reached[position + 1 :]:
                if first not in bodies or second not in bodies:
                    continue
                if _any_overlap(single[first], boxes[second]) or _any_overlap(
                    boxes[first], single[second]
                ):
                    found[first, second] = " and ".join(
                        graph._description(index, graph._representation_type(index))
                        for index in (first, second)
                    )
    return tuple(found[pair] for pair in sorted(found))


def _shape_of(reader: STEPControl_Reader, graph: _ShapeGraph, index: int) -> TopoDS_Shape | None:
    """The shape OCCT built from an entity; ``None`` when it built none.

    ``TransferOne`` returns the result of the finished transfer. It takes the position of the
    entity; the methods that take the entity itself find nothing with the OCP build in uv.lock.
    """
    if index not in graph._built:
        return None
    before = reader.NbShapes()
    with _occt_messages_silenced():
        reader.TransferOne(index)
    count = reader.NbShapes()
    return reader.Shape(count) if count > before else None


def _shapes_of(reader: STEPControl_Reader, graph: _ShapeGraph, indices: list[int]) -> set[_Placed]:
    shapes = (_shape_of(reader, graph, index) for index in indices)
    return {_Placed(shape) for shape in shapes if shape is not None}


def _uses_by_assembly(graph: _ShapeGraph) -> dict[int, list[int]]:
    """The components of each assembly, as the entities that place them."""
    uses: dict[int, list[int]] = {}
    for use in graph._of_kind(StepRepr_NextAssemblyUsageOccurrence) & graph._built:
        for assembly in graph._targets(use, graph._products)[:1]:
            uses.setdefault(assembly, []).append(use)
    return uses


def _pruned(
    whole: TopoDS_Shape, representations: set[_Placed], components: set[_Placed]
) -> TopoDS_Shape | None:
    """The shape of a product without repeated parts; ``None`` when it has none.

    ``components`` are the shapes of its components. They are kept, also when two of them are in
    the same place: that is how the assembly was made.
    """
    parts: list[TopoDS_Shape] = []
    pending = list(_children(whole))[::-1]
    while pending:
        part = pending.pop()
        # A representation with several items is a compound of its own.
        if (
            part.ShapeType() == TopAbs_COMPOUND
            and _Placed(part) in representations
            and _Placed(part) not in components
        ):
            pending.extend(list(_children(part))[::-1])
            continue
        parts.append(part)
    solids = [part for part in parts if part.ShapeType() == TopAbs_SOLID]
    seen = {shell for solid in solids for shell in _explored(solid, TopAbs_SHELL)}
    kept: list[TopoDS_Shape] = []
    for part in parts:
        key = _Placed(part)
        if key in components:
            kept.append(part)
        elif key not in seen:
            seen.add(key)
            kept.append(part)
    if len(kept) == len(parts):
        return None
    return kept[0] if len(kept) == 1 else _compound(kept)


def _with_replacements(
    shape: TopoDS_Shape,
    replacements: dict[_Placed, TopoDS_Shape],
    done: dict[_Placed, TopoDS_Shape],
) -> TopoDS_Shape:
    """``shape`` with the compounds in ``replacements`` replaced, at all levels and places.

    ``done`` holds the results so far, so that a part an assembly places often is changed once and
    stays shared.
    """
    if shape.ShapeType() != TopAbs_COMPOUND:
        return shape
    key = _unplaced(shape)
    if key not in done:
        new = replacements.get(key, key.shape)
        if new.ShapeType() == TopAbs_COMPOUND:
            children = list(_children(new))
            changed = [_with_replacements(child, replacements, done) for child in children]
            if any(not a.IsSame(b) for a, b in zip(children, changed, strict=True)):
                new = _compound(changed)
        done[key] = new
    return done[key].Moved(shape.Location())


def _children(shape: TopoDS_Shape) -> Iterator[TopoDS_Shape]:
    iterator = TopoDS_Iterator(shape)
    while iterator.More():
        yield iterator.Value()
        iterator.Next()


def _compound(shapes: list[TopoDS_Shape]) -> TopoDS_Compound:
    compound = TopoDS_Compound()
    builder = BRep_Builder()
    builder.MakeCompound(compound)
    for shape in shapes:
        builder.Add(compound, shape)
    return compound


def _unplaced(shape: TopoDS_Shape) -> _Placed:
    """``shape`` as a key: equal for the same geometry in any place."""
    return _Placed(shape.Located(TopLoc_Location()))


def _explored(
    shape: TopoDS_Shape, kind: TopAbs_ShapeEnum, outside: TopAbs_ShapeEnum | None = None
) -> Iterator[_Placed]:
    """The sub-shapes of a kind, without those inside a sub-shape of the kind ``outside``."""
    explorer = TopExp_Explorer()
    if outside is None:
        explorer.Init(shape, kind)
    else:
        explorer.Init(shape, kind, outside)
    while explorer.More():
        yield _Placed(explorer.Current())
        explorer.Next()


def _bodies(shape: TopoDS_Shape) -> set[_Placed]:
    """The solids of ``shape``, its shells outside them and its faces outside any shell."""
    return {
        *_explored(shape, TopAbs_SOLID),
        *_explored(shape, TopAbs_SHELL, TopAbs_SOLID),
        *_explored(shape, TopAbs_FACE, TopAbs_SHELL),
    }


def _boxes(bodies: set[_Placed]) -> list[_Box]:
    """The bounding boxes of ``bodies``; loose faces have one box together, as one surface."""
    faces = [body.shape for body in bodies if body.shape.ShapeType() == TopAbs_FACE]
    shapes = [body.shape for body in bodies if body.shape.ShapeType() != TopAbs_FACE]
    if faces:
        shapes.append(_compound(faces))
    return [box for shape in shapes if (box := _box(shape)) is not None]


def _box(shape: TopoDS_Shape) -> _Box | None:
    """The bounding box as the three lowest and the three highest coordinates."""
    box = Bnd_Box()
    BRepBndLib.Add_s(shape, box)
    if box.IsVoid():
        return None
    low, high = box.CornerMin(), box.CornerMax()
    return (*low.Coord(), *high.Coord())


def _any_overlap(first: list[_Box], second: list[_Box]) -> bool:
    """Whether a box of ``first`` shares space with one of ``second`` (:data:`_MIN_OVERLAP`)."""
    # Along the first axis, so that not every box is compared with every other one.
    ordered = sorted([*((box, 0) for box in first), *((box, 1) for box in second)])
    open_boxes: tuple[list[_Box], list[_Box]] = ([], [])
    for box, side in ordered:
        for boxes in open_boxes:
            boxes[:] = [other for other in boxes if other[3] > box[0]]
        if any(_overlap(box, other) for other in open_boxes[1 - side]):
            return True
        open_boxes[side].append(box)
    return False


def _overlap(a: _Box, b: _Box) -> bool:
    for axis in range(3):
        common = min(a[axis + 3], b[axis + 3]) - max(a[axis], b[axis])
        smaller = min(a[axis + 3] - a[axis], b[axis + 3] - b[axis])
        if common <= _MIN_OVERLAP * smaller:
            return False
    return True
