"""Names, mapped items and references of the entities in a STEP file.

Small helpers that the checks of a STEP file share. They work on one entity of a model that OCCT
parsed, or on the text of the file (:func:`_instance_references`), and decide nothing themselves.
Only :func:`_checked_references` refuses a file: one whose text does not match the model of OCCT.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path

from OCP.StepData import StepData_UndefinedEntity
from OCP.StepRepr import StepRepr_MappedItem, StepRepr_Representation

from mrfoundry.cad.step_errors import StepError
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


# Part 21 tokens that matter for references (ISO 10303-21): a string, a comment, the end of the
# file, an instance name followed by ``=`` (the start of an entity instance), any other instance
# name (a reference), and the ``;`` that ends an instance. A string and the end of the file are
# matched as OCCT's parser takes them, not as the standard says. A string ends at an apostrophe
# before a ``,`` or a ``)``, so one in the middle that is not doubled (``'it's'``) does no harm.
# The end of the file is ``END-ISO`` with any digits and hyphens; what follows it is not read.
_PART21_TOKEN = re.compile(
    rb"(?P<string>'(?:[^']++|'(?![ \r\n]*+[),]))*+'?)|/\*(?>.*?\*/|.*)|(?P<end>END-ISO[0-9-]*+;)"
    rb"|#(?P<name>[0-9]+)\s*=|#(?P<reference>[0-9]+)|;",
    re.DOTALL | re.IGNORECASE,
)

# A whole string as the standard says: every apostrophe inside it is doubled.
_PART21_STRING = re.compile(rb"'(?:[^']++|'')*+'")
# The start of an instance, also with a comment before the ``=``.
_INSTANCE_START = re.compile(rb"#[0-9]++\s*+(?:=|/\*)")

# OCCT keeps an instance name in a signed 32-bit integer. A larger number becomes another name: it
# wraps on Linux, and Windows does not read it the same way.
_LARGEST_NAME = 2**31 - 1


def _instance_references(data: bytes) -> dict[int, list[int]]:
    """The instance names each entity instance in Part 21 ``data`` references, in file order.

    Strings and comments are skipped, so a ``#`` inside them is not a reference. Header
    entities have no instance name and are not listed. The entries of a ``REFERENCE`` section are
    not listed either: they are no entities of the model OCCT parses (#2293). The list ends where
    OCCT stops, at the ``END-ISO-10303-21;`` of the file (#2731).

    When a comment or a tab follows a string, OCCT misses the end of the string and takes the
    text up to a later one as its content, without a message. The instances in that text are
    listed last, as -1, -2 and so on, so the list is longer than the model of OCCT.
    """
    references: dict[int, list[int]] = {}
    current: list[int] | None = None
    swallowed = 0
    for match in _PART21_TOKEN.finditer(_without_optional_sections(data)):
        name, reference, string = match["name"], match["reference"], match["string"]
        if name is not None:
            current = references.setdefault(int(name), [])
        elif reference is not None:
            if current is not None:
                current.append(int(reference))
        elif string is not None:
            if _PART21_STRING.fullmatch(string) is None:
                after_instance = string.partition(b";")[2]
                swallowed += len(_INSTANCE_START.findall(after_instance))
        elif match["end"] is not None:
            break
        elif match[0] == b";":
            current = None
    references.update((-number, []) for number in range(1, swallowed + 1))
    return references


def _checked_references(file_path: Path, entity_count: int) -> dict[int, list[int]]:
    """:func:`_instance_references` of a file OCCT read as ``entity_count`` entities.

    The k-th instance in the result is entity k of the model.

    Raises:
        StepError: the text and the model do not have the same entities, so a solid OCCT left out
            could not be found (#2731). OCCT does not count an entity ``#0`` and damages the one
            before it, both without a message, and takes ``#4294967301`` for ``#5`` on Linux.
    """
    references = _instance_references(file_path.read_bytes())
    unusable = [
        name
        for instance, names in references.items()
        for name in (instance, *names)
        if name == 0 or name > _LARGEST_NAME
    ]
    if unusable:
        raise StepError(
            f"STEP file has entity names OCCT cannot use ({len(unusable)} found, first: "
            f"#{unusable[0]}); names go from #1 to #{_LARGEST_NAME}, and the geometry could be "
            f"incomplete, so export the model again from CAD: {file_path}"
        )
    if len(references) != entity_count:
        raise StepError(
            f"STEP file has {len(references)} entities, but OCCT read {entity_count}; the "
            f"geometry could be incomplete, so export the model again from CAD: {file_path}"
        )
    return references
