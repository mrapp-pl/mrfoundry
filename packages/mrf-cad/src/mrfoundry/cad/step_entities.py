"""Names, mapped items and references of the entities in a STEP file.

Small helpers that the checks of a STEP file share. They work on one entity of a model that OCCT
parsed, or on the text of the file (:func:`_instance_references`), and decide nothing themselves.
"""

from __future__ import annotations

import re
from collections.abc import Iterator

from OCP.StepData import StepData_UndefinedEntity
from OCP.StepRepr import StepRepr_MappedItem, StepRepr_Representation

from mrfoundry.cad.step_sections import _without_optional_sections


def _step_name(entity: object) -> str:
    """The STEP type name of an entity OCCT has a class for: ``BLOCK`` for ``StepShape_Block``."""
    name = type(entity).__name__.partition("_")[2]
    return re.sub(r"(?<!^)(?=[A-Z])", "_", name).upper()


def _type_names(entity: StepData_UndefinedEntity) -> Iterator[str]:
    """The STEP type names of an entity OCCT does not resolve; several for a complex entity."""
    part: StepData_UndefinedEntity | None = entity
    while part is not None:
        yield part.StepType()
        part = part.Next()


def _entity_name(index: int, entity: object) -> str:
    """The OCCT class of an entity and its position in the file (1 for the first entity).

    The entity labels (``#23``) read back as 0 with the OCP build in uv.lock, as noted in
    :func:`~mrfoundry.cad.step_units._shape_contexts`, so the position is given instead.
    """
    return f"{type(entity).__name__} (entity {index} in the file)"


def _mapped_items(
    representation: StepRepr_Representation,
) -> Iterator[tuple[StepRepr_MappedItem, StepRepr_Representation | None]]:
    """The mapped items of ``representation``, each with the representation it maps."""
    for number in range(1, representation.NbItems() + 1):
        item = representation.ItemsValue(number)
        if isinstance(item, StepRepr_MappedItem):
            source = item.MappingSource()
            yield item, source.MappedRepresentation() if source is not None else None


# Part 21 tokens that matter for references (ISO 10303-21): a string (an apostrophe inside it
# is doubled), a comment, an instance name followed by ``=`` (the start of an entity
# instance), any other instance name (a reference), and the ``;`` that ends an instance.
_PART21_TOKEN = re.compile(rb"'(?:[^']|'')*'|/\*.*?\*/|#([0-9]+)\s*=|#([0-9]+)|;", re.DOTALL)


def _instance_references(data: bytes) -> dict[int, list[int]]:
    """The instance names each entity instance in Part 21 ``data`` references, in file order.

    Strings and comments are skipped, so a ``#`` inside them is not a reference. Header
    entities have no instance name and are not listed. The entries of a ``REFERENCE`` section are
    not listed either: they are no entities of the model OCCT parses (#2293).
    """
    references: dict[int, list[int]] = {}
    current: list[int] | None = None
    for match in _PART21_TOKEN.finditer(_without_optional_sections(data)):
        name, reference = match.group(1), match.group(2)
        if name is not None:
            current = references.setdefault(int(name), [])
        elif reference is not None:
            if current is not None:
                current.append(int(reference))
        elif match.group(0) == b";":
            current = None
    return references
