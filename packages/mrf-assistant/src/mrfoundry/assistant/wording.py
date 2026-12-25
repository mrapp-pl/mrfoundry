"""What the program needs to know about a language to write and to check an answer.

A :class:`Wording` is the only place with words of a language. The rest of the package gets it
as an argument. :func:`wording_for` gives the wording of a language that has one; an answer in
any other language would be checked with the wrong words, so there is none.
"""

from collections.abc import Mapping
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class PartName:
    """A part of a casting, e.g. a feeding zone."""

    name: str
    """Before its number: ``zone``."""
    of: str
    """The part after a quantity: ``of zone`` in "modulus of zone 1". Empty for a part that is
    not worth a name."""


@dataclass(frozen=True, slots=True)
class ClaimWords:
    """The words that tell a claim about freezing or trust from an honest sentence.

    Each field is a regular expression of alternatives, read without regard to case, for one
    clause (:mod:`mrfoundry.assistant.answer_claims`).
    """

    clause_breaks: str
    """What starts a new clause besides a comma and the marks at the end of a sentence."""
    contracted: str
    """A short form of a verb with its subject as the first group: ``it's``."""
    full_form: str
    """The verb of :attr:`contracted`, whichever person: ``is``."""
    freezing: str
    """Says when something freezes, or what is liquid or solid by then."""
    trust: str
    """Says that a result or a model is right, wrong or good to use."""
    disclaimers: str
    """Says that the program, a tool or the assistant does not know or tell something."""
    open_questions: str
    """Only names a question: ``which riser freezes``, ``whether it is right``."""
    asking: str
    """The first word of a question that the assistant asks: "Is that fine?" claims nothing."""
    stating: str
    """With one of these a question claims something: "shall I size the riser that ..."."""
    pointers: str
    """Points to a warning or repeats what it says: ``see the warning``."""
    negations: str
    """With one of these a clause points to no warning: ``no warnings``, ``ignore it``."""
    dismissals: str
    """Makes a warning in the same sentence small: ``harmless``."""
    permitted_when_unknown: str
    """The words of the other lists that a disclaimer may have, such as ``correct``."""
    permitted_when_pointing: str
    """The words of the other lists that a pointer may have, such as ``warnings``."""
    verdicts: str
    """The start of an answer that is a verdict by itself: ``yes``, ``go ahead``."""
    yes: str
    """A verdict also inside a sentence: "in principle, yes"."""
    questions_about_freezing: str
    """What makes a question of the engineer one that a "yes" would answer with a claim."""
    questions_about_trust: str
    needs_freezing_statement: str
    """In a question of the engineer: the program adds its statement on freezing to the answer."""
    needs_trust_statement: str
    text_around: str
    """Speaks about another part of the answer, so it could turn a statement of the program."""


@dataclass(frozen=True, slots=True, eq=False)
class Wording:
    """The words of one language. Two of them are equal only when they are the same object."""

    # Phrases that the program writes. A missing quantity, part, count or tool is shown by its key.
    decimal_mark: str
    has_space_before_percent: bool
    quantities: Mapping[str, str]
    """The names of the keys of a tool output, without the unit suffix."""
    parts: Mapping[str, PartName]
    """The parts by the key of their list or mapping."""
    of_unknown_part: str
    """Any other part after a quantity, with ``{}`` for the words of its key."""
    count: str
    """The name of the length of a list: ``number of {}``."""
    counted: Mapping[str, str]
    """The lists by their keys, as they follow :attr:`count`."""
    tools: Mapping[str, str]
    """The names of the tools, by their names in the log."""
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
    """On a value outside its range, with ``{name}``, ``{value}`` and ``{range}``."""
    at_least: str
    at_most: str
    between: str
    message: str
    """The message of a warning, with ``{}`` for it: in quotes, as it can hold any sentence."""
    no_message: str
    """Stands in the place of :attr:`message` when a warning has no text."""
    program_warning: str
    """A warning of the program, with ``{times}`` and a ``{message}``: :attr:`message`,
    :attr:`no_message` or :attr:`no_result`."""
    stored_warning: str
    """A warning from the project, with ``{times}`` and a ``{message}``: :attr:`message` or
    :attr:`no_message`."""
    times: str
    """How often a warning came, with ``{}`` for the number. It follows the word before
    ``{times}`` directly, so it starts with its own space or comma. Empty for once."""
    not_listed: str
    """The line about warnings from the project that are left out, with ``{}`` for how many."""
    no_result: str
    """The message about a tool that only failed, with ``{}`` for its name in the log or
    :attr:`unknown_tool`."""
    refused: str
    """As :attr:`no_result`, with the ``{reason}`` that the program gave in English after the
    ``{tool}``."""
    unknown_tool: str
    """Stands in :attr:`no_result` in the place of the name of a tool that does not exist."""
    moved_point: str
    """How far the entered point of an ingate was moved, with ``{}`` for the value and its name,
    e.g. ``snap distance of ingate 2: 500 mm``."""
    radius_bound: str
    """An inscribed radius was measured from a voxel center, so the true one can be larger, but
    apart from rounding not smaller. ``{analysis}`` stands for the number of the analysis and
    ``{value}`` for the bound and its name, e.g. ``inscribed radius of a hot spot too small by at
    most: 4.00 mm``."""
    radius_to_voxels: str
    """An inscribed radius was measured from a voxel center to the voxels outside the casting. It
    can be too large or too small, and no bound for that is known. ``{analysis}`` stands for the
    number of the analysis."""
    radius_without_bound: str
    """As :attr:`radius_to_voxels`, when the log does not say what was measured to."""
    joined_zones: str
    """The two zones that a neck joins, after its number, e.g. ``(zones 1 and 3)``."""
    neck_bound: str
    """The radius of a neck was taken from the voxel grid. It can be too small by at most the
    ``{shortfall}`` and too large by at most the ``{excess}``; both have their names."""
    neck_without_bound: str
    """The radius of a neck was taken from the voxel grid. It can be too small or too large, and
    no bound for that is known. ``{value}`` is the radius with its name."""
    neck_not_shown: str
    """The voxel grid does not show that metal connects the two zones of a neck at all.
    ``{value}`` names the neck, e.g. ``radius of neck 1 (zones 1 and 3): 2.00 mm``."""
    deficit_bound: str
    """A deficit of radius on a feeding route was taken from the voxel grid. It can be too large,
    with no bound given, or too small by at most the ``{value}``, which has its name. A finer grid
    can give another route, for which the bound does not hold. ``{risers}`` stands for the numbers
    of the zones selected as having a riser."""
    deficit_without_bound: str
    """As :attr:`deficit_bound`, when no bound is known in either direction."""
    riser_selection: str
    """The zones that were selected as having a riser, ``{risers}``, for feeding routes."""
    grid_check_value: str
    """Another value of a grid check that belongs to one in the answer, with ``{}`` for the value
    and its name: the answer would say more than the check without it."""
    grid_check: str
    """After every result of a grid check: the change between two grids shows how much a value
    depends on the grid and not its error against the real casting, no change is no proof, no
    bound for the error of the radii and deficits is given, and the result is not stored in the
    project."""
    no_freezing_times: str
    """That the program has no freezing times: ``[[program:freezing]]``."""
    trust: str
    """That the program cannot say whether the results of ``{tools}`` are right:
    ``[[program:trust]]``. One or two of the next three follow."""
    trust_without_result: str
    """The same when no tool gave a result for the question."""
    trust_with_warnings: str
    trust_with_failures: str
    """When a tool for the same question gave no result."""
    trust_without_warnings: str
    """When there is neither a warning nor a failure. It must not sound like a yes."""

    casting_mass: str
    """After a mass of the casting: it is that of the whole model as imported,
    with risers and gating in it, a model cut at a plane of symmetry counts only as far as it was
    imported, and no contraction is taken into account. ``{}`` is the density with its name."""
    quote: str
    """The user's own words, with ``{}`` for them."""
    run: str
    """The mark of one of several calls of a ``{tool}``, with the ``{number}`` of the call."""
    other_text: str
    """An input text that is not that of the first calculation, with ``{}`` for its name."""
    smallest_of: str
    """The result of a comparison, with ``{}`` for the number of values compared."""
    largest_of: str
    ascending_of: str
    uncertain_order: str
    """The mark of a comparison of values whose error is not known."""
    not_compared: str
    """The mark of a comparison that left out ``{}`` values of the list."""
    without_value: str
    """The mark of a comparison of a list where ``{}`` items have no value."""
    like_it: str
    """Before a value that is not distinguishable from the smallest or largest one."""
    like_smaller: str
    """Before a value that is not distinguishable from one before it in the order."""
    note: str
    """The last line of every answer: what was checked and what was not."""

    # The check of the text of the model. Each ``_words`` field is a regular expression of
    # alternatives, for whole words in lower case.
    letters: str
    """The letters of the language, as a range for a regular expression."""
    suffixes: str
    """What an apostrophe can add to a word and is no word of its own, e.g. ``s``."""
    known_words: str
    """Frequent words that hardly any other language has. Text without them is foreign."""
    number_words: str
    unit_words: str
    judging_words: str
    """Words that compare, limit or calculate: only a tool may do that."""
    warning_words: str
    """Words on warnings, which the program writes itself."""
    claims: ClaimWords
