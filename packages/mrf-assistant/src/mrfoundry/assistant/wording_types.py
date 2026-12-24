"""What the program needs to know about a language to write and to check an answer."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

type AnswerLanguage = Literal["en", "pl"]


@dataclass(frozen=True, slots=True)
class PartName:
    """A part of a casting, e.g. a feeding zone."""

    name: str
    of: str
    """The part after a quantity: ``of zone`` in "modulus of zone 1"."""


@dataclass(frozen=True, slots=True)
class Wording:
    """The words of one language.

    The ``str`` fields ending in ``_words`` are regular expressions of alternatives, for
    whole words in lower case.
    """

    decimal_mark: str
    quantities: Mapping[str, str]
    """The names of the keys of a tool output, without the unit suffix. A missing one is shown
    as the words of the key, so it can look odd but is never wrong."""
    parts: Mapping[str, PartName]
    """The parts by the key of their list or mapping."""
    of_unknown_part: str
    """Any other part after a quantity, with ``{}`` for the words of its key."""
    count: str
    """The name of the length of a list: ``number of {}``."""
    counted: Mapping[str, str]
    """The lists that can be counted, by their keys, as they follow :attr:`count`."""
    of_tool: Mapping[str, str]
    """What the values of a tool belong to when they stand in no part."""
    yes: str
    no: str
    entered: str
    """The mark of a value that a person entered in the application."""
    lower_limit: str
    upper_limit: str
    see_warning: str
    outside_range: str
    warning: str
    is_outside: str
    """The sentence on a value outside its range: ``{name}: {value}, valid {range}``."""
    at_least: str
    at_most: str
    between: str
    from_question: str
    run: str
    """The mark of one of several calls of a tool: its number and its own inputs."""
    number_words: str
    unit_words: str
    warning_words: str
    """Words on warnings, which the program writes itself."""
    shared_words: str
    """Words of this language that mean something else in a list of the other one."""
    judging_words: str
    """Words that compare, limit or calculate: only a tool may do that."""
