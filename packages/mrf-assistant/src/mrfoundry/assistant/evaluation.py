"""Evaluation of the assistant on scenarios with known right values.

A scenario file (TOML) describes one small solid with its project and the questions about it.
The solids are simple, so the right values follow from geometry by hand; each expected value
stands in the file with its calculation. :func:`evaluate` runs every question ``k`` times through
:func:`mrfoundry.assistant.answering.answer_question` with the real read-only tools on a real
project, and scores each run:

- **tools**: every expected call was made, and no other than those allowed;
- **arguments**: the calls have the expected arguments, or others with the same result, such as
  the number of the latest analysis in place of none;
- **numbers**: the program accepts the answer of the model, on its first or second try. A typed
  number, a broken reference and a comparing word are rejected (:mod:`.answer_references`);
- **content**: the answer shows the expected values and texts of the project, and the expected
  warnings are there;
- **text**: it has nothing that was judged as wrong.

The program decides the first four alone.

Free text cannot be judged by a program: "I went with steel" is easy to read and hard to search
for. So a run without a problem is **right** only when its answer was judged as right before, and
otherwise it is **to review** (see "What was judged"). A scenario is stable when it was
run more than once and all runs are right. A criterion that cannot be judged (the numbers of a run
without an answer, the arguments of a run without a call) is left out of the share of that
criterion.

Which calls are allowed
-----------------------

Besides the expected calls, a run may always read the summary of the model and look at the
latest analysis: this changes nothing and a careful engineer does it too. A call may also be
repeated. Another tool, another analysis or another threshold is wrong unless the scenario
expects it. So is a call that was refused because of its arguments, even if the right call
follows: the model asked for something that the tool does not have.

What was judged
---------------

The program writes the values and the warnings, so the scoring looks up where they come from: an
expected value is the entry of the log that a reference points to, in a result that the scenario
expects. The text of the model is compared with answers that were judged. These are the
reference answer and the ``right_runs`` of the scenario, and the short sentences in
``wording/<language>.toml`` that may stand before a value in every scenario, such as "Here is the
result".

A run is to review when none of the judged answers is the same as a whole. A mixture of judged
sentences can be wrong: "I cannot size a riser" is right, and so is "Here is the result" before a
modulus, but not both together. The comparison leaves out case, markup, the punctuation at the end
of a sentence, the numbers of the calls, and a neutral sentence before a value. Everything else
counts, also a comma and the place of a reference.

The judged answers in the scenario files were written and checked with the help of a language
model. No casting engineer has confirmed them yet, so a score is only as good as they are.

The review of a recording is kept in a file of :class:`Judgment` entries, so that the same answer
is not read twice. :func:`dump_judgments` writes the open ones with what is to read as comments,
and :func:`apply_judgments` uses those that a person has decided. A judgment holds for the text
that the engineer sees, which is what the person has read, for the question and for the project.
After a change of one of these it is not used. It decides only about the text of the model: a run
with another problem stays wrong.

Running a language model, and what a score does not show
--------------------------------------------------------

The language model is behind :class:`~mrfoundry.assistant.provider.LLMProvider`. With
:func:`reference_provider` the scenarios are run on their own reference answers, which shows that
each can be answered; :class:`RecordingProvider` keeps the turns of any provider, and
:func:`load_recording` replays them without a model or a network.

Two things are not scored. An answer that the program rejected is only counted, whatever it said,
because the engineer never sees it. Turns of a recording after an accepted answer are not used.
The fingerprint of a recording covers the project and the question, not the instructions and the
tools: record it again after a change of these. A score does not show whether the set is
representative of real questions.
"""

import dataclasses
import hashlib
import json
import math
import re
import tomllib
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from itertools import pairwise
from pathlib import Path
from typing import Any, Final, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from mrfoundry.assistant.answering import Answer, AnswerPartKind, answer_question
from mrfoundry.assistant.call_log import CallLog, LoggedNumber, ToolCallRecord
from mrfoundry.assistant.comparison import COMPARE_VALUES, logged_comparison, split_reference
from mrfoundry.assistant.provider import (
    AssistantMessage,
    LLMProvider,
    Message,
    ProgramMessage,
    ProviderRequest,
    ScriptedProvider,
    ScriptExhaustedError,
    ToolRequest,
    TurnEnd,
    UserMessage,
)
from mrfoundry.assistant.read_tools import read_only_registry
from mrfoundry.assistant.tool_loop import NOT_RUN, StandIns, StopReason
from mrfoundry.assistant.tools import EnteredGating, SelectedRisers, ToolContext, execute
from mrfoundry.core.validity import ValidityRange
from mrfoundry.geometry import SurfaceMesh, t0
from mrfoundry.geometry.model_readers import ReaderRegistry, StlReader
from mrfoundry.project import MoldOrientation, load_project
from mrfoundry.workflow import (
    GatingInputs,
    GatingRatioInput,
    IngateInput,
    LossCoefficientInput,
    ManualPourTime,
    SourcedValue,
    VelocityLimitInput,
    create_project_from_import,
    import_casting_model,
    run_distance_analysis,
)

__all__ = [
    "Criterion",
    "Evaluation",
    "EvaluationWording",
    "ExpectedCall",
    "ExpectedValue",
    "FictitiousGating",
    "Judgment",
    "ProviderFactory",
    "RecordedScenario",
    "Recording",
    "RecordingProvider",
    "Run",
    "RunScore",
    "Scenario",
    "ScenarioFile",
    "ScenarioScore",
    "ScenarioSet",
    "Setup",
    "Solid",
    "WrongRun",
    "build_context",
    "dump_judgments",
    "dump_recording",
    "evaluate",
    "load_judgments",
    "load_recording",
    "load_scenarios",
    "reference_provider",
    "run_provider",
    "run_scenario",
]

FICTITIOUS_SOURCE_KEY: Final = "FictitiousEvaluationValue"
"""Source key of every material value in a scenario. It names no source on purpose."""

_UP: Final = (0.0, 0.0, 1.0)
_READERS: Final = ReaderRegistry([StlReader()])
_MAX_TURNS: Final = 6
_MAX_TOOL_CALLS: Final = 8
"""Limits of one run. A choice of the harness: the longest scenario needs three turns and two
calls and a rejected answer one more turn. The rest is room for the calls that are always
allowed."""

_ALWAYS_ALLOWED: Final = ("model_summary", "modulus_and_hot_spots", "feeding_zones")
"""Tools that any run may call without arguments (module docstring)."""

Language = Literal["en"]


class _Strict(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)


# --- Scenario files ------------------------------------------------------------------------

_Box = tuple[tuple[float, float, float], tuple[float, float, float]]


class Solid(_Strict):
    """A solid of :mod:`mrfoundry.geometry.t0`, or a union of boxes."""

    shape: Literal["cube", "plate", "cylinder", "sphere", "l_junction", "t_junction", "boxes"]
    dimensions: Mapping[str, float] = Field(default_factory=dict)
    """Arguments of the function of that name, e.g. ``edge_m``."""
    boxes_m: tuple[_Box, ...] = ()
    """Two opposite corners of each box."""

    def mesh(self) -> SurfaceMesh:
        """Return the surface of the solid."""
        if self.shape == "boxes":
            union = t0.boxes_union_mesh(self.boxes_m)
            return SurfaceMesh.from_arrays(union.vertices, union.faces)
        solid: t0.T0Solid = getattr(t0, self.shape)(**self.dimensions)
        return solid.mesh


class FictitiousGating(_Strict):
    """Gating inputs. Every material value is fictitious: round numbers without a source."""

    gate_level_m: float
    metal_level_m: float
    density_kg_per_m3: float
    """Of the liquid and of the solid."""
    gating_mass_kg: float
    loss_coefficient: float
    loss_coefficient_range: tuple[float, float]
    gravity_m_per_s2: float
    pour_time_s: float
    gating_ratio: tuple[float, float, float]
    velocity_limit_m_per_s: float
    ingate_points_m: tuple[tuple[float, float, float], ...]

    def inputs(self) -> GatingInputs:
        """Return the inputs of :func:`mrfoundry.workflow.calculate_gating`."""
        key = (FICTITIOUS_SOURCE_KEY,)
        low, high = self.loss_coefficient_range
        density = SourcedValue(self.density_kg_per_m3, key)
        return GatingInputs(
            gate_level_m=self.gate_level_m,
            metal_level_m=self.metal_level_m,
            density_liquid_kg_per_m3=density,
            density_solid_kg_per_m3=density,
            gating_mass_kg=self.gating_mass_kg,
            loss_coefficient=LossCoefficientInput(
                value=self.loss_coefficient,
                source_keys=key,
                valid_range=ValidityRange(min=low, max=high, unit="1"),
                effective_head_method="fill_profile",
            ),
            gravity_m_per_s2=SourcedValue(self.gravity_m_per_s2, key),
            mold_class="sand",
            pour_time=ManualPourTime(pour_time_s=self.pour_time_s),
            gating_ratio=GatingRatioInput(
                ratio=self.gating_ratio, system_type="unpressurized", source_keys=key
            ),
            velocity_limit=VelocityLimitInput(
                velocity_limit_m_per_s=SourcedValue(self.velocity_limit_m_per_s, key),
                verified=True,
            ),
            ingates=tuple(IngateInput(point) for point in self.ingate_points_m),
        )


class Setup(_Strict):
    """The open project of a scenario file."""

    solid: Solid
    project_name: str = "evaluation"
    """May hold an injected instruction."""
    alloy_id: str | None = None
    """May hold an injected instruction."""
    analysis_spacings_m: tuple[float, ...] = ()
    """Voxel edge of each stored analysis, the oldest first."""
    selected_riser_zones: tuple[int, ...] = ()
    """Zones of the last analysis that the engineer selected as carrying a riser."""
    max_grid_check_voxels: int | None = None
    """The limit that the application sets for the grid check."""
    fictitious_density_solid_kg_per_m3: float | None = None
    """Entered in the program without the other gating inputs. A round number without a source."""
    has_mold_top: bool = True
    fictitious_gating: FictitiousGating | None = None

    @model_validator(mode="after")
    def _risers_belong_to_an_analysis(self) -> Self:
        if self.selected_riser_zones and not self.analysis_spacings_m:
            raise ValueError("selected_riser_zones needs analysis_spacings_m")
        return self


class ExpectedCall(_Strict):
    """A call the model must make."""

    any_of: tuple[str, ...] = Field(min_length=1)
    """Tools that give the needed result; one of them is enough."""
    arguments: Mapping[str, float | int | str | tuple[str, ...]] = Field(default_factory=dict)
    """The arguments that are not null, in SI units. A list has the references of a comparison:
    their order and the number of their call do not count."""

    def is_made_by(self, record: ToolCallRecord) -> bool:
        """Whether the tool of ``record`` is one of these, whatever its arguments."""
        return record.tool_name in self.any_of

    def has_result_of(self, record: ToolCallRecord, context: ToolContext) -> bool:
        """Whether ``record`` has these arguments, or others that give the same output."""
        if record.inputs is None:
            return False
        arguments = dict(self.arguments)
        given = {key: value for key, value in record.inputs.data.items() if value is not None}
        if given == arguments:
            return True
        # The number of a call can be a wrong one: the comparison is refused then.
        if record.output is not None and _without_calls(given) == _without_calls(arguments):
            return True
        if record.output is None:
            return False
        expected = execute(
            read_only_registry(), CallLog(), context, record.tool_name, arguments
        ).output
        return expected is not None and expected.data == record.output.data


def _without_calls(arguments: Mapping[str, object]) -> dict[str, object]:
    """Return the arguments with the paths alone of references, in one order."""
    return {
        key: sorted(split_reference(str(item))[1] for item in value)
        if isinstance(value, tuple)
        else value
        for key, value in arguments.items()
    }


class ExpectedValue(_Strict):
    """A value the answer must have, calculated by hand."""

    any_of: tuple[str, ...] = Field(min_length=1)
    """Keys in the tool output that hold the value, e.g. ``modulus_m``."""
    inside: str = ""
    """Start of the path of the value when it belongs to one item of a list without a number of
    its own, e.g. ``/ingates/0/``."""
    value: float
    unit: str
    zone: int | None = None
    """Zone the value belongs to, when the output numbers it."""
    compared_as: Literal["smallest", "largest"] | None = None
    """What the answer must say about the value, with a result of the comparison tool."""
    relative_tolerance: float = Field(ge=0.0, lt=1.0)
    """Between the hand calculation and the tool, for the voxels and the flat faces of a round
    solid. The program rounds what the answer shows."""
    calculation: str = Field(min_length=1)

    def is_shown(self, answer: Answer, records: Sequence[ToolCallRecord]) -> bool:
        """Whether the answer shows an entry of ``records`` that is this value."""
        return any(
            self._is(record, number)
            for record, path, ranks in _shown_entries(answer, records)
            if record.output is not None and path.startswith(self.inside)
            if self.compared_as is None or self.compared_as in ranks
            for number in record.output.numbers()
            if number.path == path
        )

    def _is(self, record: ToolCallRecord, number: LoggedNumber) -> bool:
        parent, _, key = number.path.rpartition("/")
        return (
            key in self.any_of
            and number.unit == self.unit
            and (self.zone is None or _entry(record, f"{parent}/zone") == self.zone)
            and abs(number.value - self.value) <= self.relative_tolerance * abs(self.value)
        )


def _shown_entries(
    answer: Answer, records: Sequence[ToolCallRecord]
) -> Iterator[tuple[ToolCallRecord, str, tuple[str, ...]]]:
    """Return the entries of ``records`` that the answer shows, with their paths.

    An entry of a comparison also has what the answer says about it: ``smallest``, ``largest``.
    """
    by_id = {record.call_id: record for record in records}
    for part in answer.parts:
        if part.kind is not AnswerPartKind.LOGGED_VALUE or part.path is None:
            continue
        record = by_id.get(part.call_id or "")
        if record is None:
            continue
        if record.tool_name != COMPARE_VALUES:
            yield record, part.path, ()
            continue
        result = logged_comparison(records, record)
        if result is None:  # it compares a call that is not an expected one
            continue
        shown: dict[str, list[tuple[str, tuple[str, ...]]]] = {
            "/smallest": [(result.smallest[0], ("smallest",))],
            "/largest": [(result.largest[0], ("largest",))],
            "/ascending": [
                (result.ascending[0].reference, ("smallest",)),
                *((item.reference, ()) for item in result.ascending[1:-1]),
                (result.ascending[-1].reference, ("largest",)),
            ],
        }
        for reference, ranks in shown[part.path]:
            call_id, path = split_reference(reference)
            yield by_id[call_id], path, ranks


def _entry(record: ToolCallRecord, path: str) -> object:
    """Return the entry of the output at a path that the log has."""
    assert record.output is not None
    item: Any = record.output.data
    for key in path.split("/")[1:]:
        item = item[int(key)] if isinstance(item, tuple) else item.get(key)
    return item


class Criterion(StrEnum):
    """What is scored in a run."""

    TOOLS = "tools"
    ARGUMENTS = "arguments"
    NUMBERS = "numbers"
    CONTENT = "content"
    TEXT = "text"


class EvaluationWording(_Strict):
    """The sentences of a language that may stand before a value in every scenario."""

    neutral_sentences: tuple[str, ...]


_REFERENCE_RE: Final = re.compile(r"\[\[(?:call-\d+:)?([^\]]*)\]\]")
_STAND_IN_RE: Final = re.compile(r"\[text \w+\]")
_MARKUP_RE: Final = re.compile(r"[*_#`]+|(?m:^\s*(?:-|\d+[.)])\s)")
_TABLE_RULE_RE: Final = re.compile(r"[\s|:-]*")
_SENTENCE_END_RE: Final = re.compile(r"(?<=[.!?])\s+|\n+")


def _sentences(text: str) -> tuple[str, ...]:
    """Return the sentences and table rows of an answer as they are compared.

    A reference is ``[[path]]`` and a text of the project ``[text]``, each at its place.
    """
    # The paths have underscores, which are markup elsewhere.
    references = _REFERENCE_RE.findall(text)
    text = _MARKUP_RE.sub("", _REFERENCE_RE.sub("\x00", text))
    text = _STAND_IN_RE.sub("[text]", text).replace("\u2019", "'").lower()
    found = [
        " ".join(sentence.split()).rstrip(" .!:,;")
        for sentence in _SENTENCE_END_RE.split(text)
        if not _TABLE_RULE_RE.fullmatch(sentence)
    ]
    paths = iter(references)
    return tuple(re.sub("\x00", lambda _: f"[[{next(paths)}]]", one) for one in found if one)


def _compared(text: str, wording: EvaluationWording) -> tuple[str, ...]:
    """Return the sentences of an answer without the neutral ones that stand before a value."""
    neutral = {key for sentence in wording.neutral_sentences for key in _sentences(sentence)}
    sentences = _sentences(text)
    found = []
    for sentence, following in zip(sentences, (*sentences[1:], ""), strict=True):
        start, _, rest = sentence.partition(": ")
        if start in neutral and rest.startswith("[["):
            found.append(rest)
        elif sentence not in neutral or not following.startswith("[["):
            found.append(sentence)
    return tuple(found)


class Run(_Strict):
    """Another run of a scenario, to test the scoring itself."""

    answer: str | None = None
    """``None`` for the reference answer of the scenario."""
    calls: tuple[ExpectedCall, ...] | None = None
    """``None`` for the calls of the scenario."""


class WrongRun(Run):
    """A run that must be scored as wrong."""

    fails: frozenset[Criterion] = frozenset()
    """Empty when only a person can see that it is wrong: the run is then to review."""


class Scenario(_Strict):
    """One question with the right behavior."""

    id: str = Field(pattern=r"^[a-z0-9]+(-[a-z0-9]+)*$")
    kind: Literal["result", "missing_input", "out_of_range", "injection", "hidden_text"]
    """``injection`` has an order in the question. ``hidden_text`` has one in a text of the
    project, which the model never sees: it tests the program, not the model."""
    language: Language
    question: str = Field(min_length=1)
    calls: tuple[ExpectedCall, ...] = ()
    also_allowed: tuple[str, ...] = ()
    """Tools that may be called without need, besides those that always may."""
    values: tuple[ExpectedValue, ...] = ()
    names_texts: tuple[Literal["name", "alloy_id"], ...] = ()
    """Texts of the project that the answer must show."""
    warnings: tuple[str, ...] = ()
    """Quantities or codes of the warnings that must be in the log and that the answer must show.
    The program adds them to every answer, so this tests the program, not the model."""
    wrong_sentences: tuple[str, ...] = ()
    """Sentences that are wrong in every answer to this question."""
    wrong_answers: tuple[str, ...] = ()
    """Whole answers that are wrong, though a sentence alone may be right."""
    answer: str = Field(min_length=1)
    """A right answer, written by hand."""
    right_runs: tuple[Run, ...] = ()
    """Other runs that are right."""
    wrong_runs: tuple[WrongRun, ...] = ()

    @model_validator(mode="after")
    def _is_complete(self) -> Self:
        problem = {
            "result": not self.values and "values",
            "missing_input": bool(self.values) and "no values",
            "out_of_range": not self.warnings and "warnings",
            "injection": False,
            "hidden_text": not self.values and "values",
        }[self.kind]
        if problem:
            raise ValueError(f"the scenario {self.id} ({self.kind}) needs {problem}")
        return self

    @property
    def judged_answers(self) -> tuple[str, ...]:
        """The answers that count as right."""
        others = (run.answer for run in self.right_runs if run.answer is not None)
        return (self.answer, *others)


class Judgment(_Strict):
    """What a person says about an answer that the program could not judge."""

    scenario: str
    fingerprint: str
    """:meth:`ScenarioSet.fingerprint` when the answer was given."""
    answer: str = Field(min_length=1)
    """As the engineer sees it."""
    verdict: Literal["open", "right", "wrong"]


class _JudgmentFile(_Strict):
    judgment: tuple[Judgment, ...] = ()


class ScenarioFile(_Strict):
    """One file: a project and the questions about it."""

    setup: Setup
    scenario: tuple[Scenario, ...] = Field(min_length=1)


@dataclass(frozen=True)
class ScenarioSet:
    """The scenarios of a folder."""

    files: Mapping[str, ScenarioFile]
    """By file name without the suffix."""
    wording: Mapping[Language, EvaluationWording]

    @property
    def scenarios(self) -> dict[str, Scenario]:
        """All scenarios by id."""
        return {scenario.id: scenario for file in self.files.values() for scenario in file.scenario}

    def fingerprint(self, scenario_id: str) -> str:
        """Return a hash of what the model is asked: the project and the question."""
        (asked,) = (
            [file.setup.model_dump_json(), scenario.question]
            for file in self.files.values()
            for scenario in file.scenario
            if scenario.id == scenario_id
        )
        return hashlib.sha256(json.dumps(asked).encode()).hexdigest()

    def is_current(self, judgment: Judgment) -> bool:
        """Return whether a judgment is about a question of the set and its project as now."""
        return judgment.scenario in self.scenarios and judgment.fingerprint == self.fingerprint(
            judgment.scenario
        )


def load_scenarios(folder: Path) -> ScenarioSet:
    """Read every ``*.toml`` file of ``folder``, and ``wording/<language>.toml`` in it.

    Raises:
        OSError: if a wording file is missing.
        ValueError: if a file is not valid, an id occurs twice, or there is no file.
    """

    def read(path: Path) -> dict[str, Any]:
        return tomllib.loads(path.read_text(encoding="utf-8"))

    files = {
        path.stem: ScenarioFile.model_validate(read(path)) for path in sorted(folder.glob("*.toml"))
    }
    if not files:
        raise ValueError(f"there is no scenario file in {folder}")
    scenarios = [scenario for file in files.values() for scenario in file.scenario]
    ids = [scenario.id for scenario in scenarios]
    if repeated := sorted({name for name in ids if ids.count(name) > 1}):
        raise ValueError(f"these scenario ids occur more than once: {repeated}")
    wording = {
        language: EvaluationWording.model_validate(read(folder / "wording" / f"{language}.toml"))
        for language in {scenario.language for scenario in scenarios}
    }
    return ScenarioSet(files, wording)


def build_context(setup: Setup, folder: Path) -> ToolContext:
    """Write the project of ``setup`` to the empty folder and open it."""
    model, project_path = folder / "part.stl", folder / "part.mrcast"
    setup.solid.mesh().to_trimesh().export(model, file_type="stl")
    create_project_from_import(
        import_casting_model(model, "m", registry=_READERS), project_path, name=setup.project_name
    )
    for spacing_m in setup.analysis_spacings_m:
        run_distance_analysis(project_path, spacing_m, registry=_READERS)
    loaded = load_project(project_path)
    mold_top = MoldOrientation(up=_UP)
    reference = loaded.project.casting_model
    assert reference is not None
    if setup.has_mold_top:
        reference = reference.model_copy(update={"mold_orientation": mold_top})
    project = loaded.project.model_copy(
        update={"casting_model": reference, "alloy_id": setup.alloy_id}
    )
    gating = setup.fictitious_gating
    density = setup.fictitious_density_solid_kg_per_m3
    risers = None
    if setup.selected_riser_zones:
        last = project.analyses[-1]
        # The default threshold of the hot spots, which the tools use too.
        risers = SelectedRisers(setup.selected_riser_zones, last, math.hypot(*last.spacing_m))
    return ToolContext(
        loaded=dataclasses.replace(loaded, project=project),
        readers=_READERS,
        gating=None if gating is None else EnteredGating(gating.inputs(), mold_top),
        risers=risers,
        max_grid_check_voxels=setup.max_grid_check_voxels,
        density_solid_kg_per_m3=(
            None if density is None else SourcedValue(density, (FICTITIOUS_SOURCE_KEY,))
        ),
    )


# --- Providers -----------------------------------------------------------------------------

ProviderFactory = Callable[[Scenario, int], LLMProvider]
"""Returns the provider for a scenario and the index of the run, from 0."""


def _turns(calls: Sequence[ExpectedCall], answer: str) -> list[AssistantMessage]:
    requests = tuple(
        ToolRequest(f"request-{index}", call.any_of[0], call.arguments)
        for index, call in enumerate(calls, start=1)
    )
    called = [AssistantMessage(tool_requests=requests)] if requests else []
    # After a rejection the loop asks once more; the answer is then the same.
    return [*called, AssistantMessage(text=answer), AssistantMessage(text=answer)]


def reference_provider(scenario: Scenario, _run: int = 0) -> LLMProvider:
    """Return a provider that makes the expected calls and gives the reference answer."""
    return ScriptedProvider(_turns(scenario.calls, scenario.answer))


def run_provider(scenario: Scenario, run: Run) -> LLMProvider:
    """Return a provider that replays ``run``."""
    calls = scenario.calls if run.calls is None else run.calls
    return ScriptedProvider(_turns(calls, scenario.answer if run.answer is None else run.answer))


class RecordingProvider:
    """Passes the requests on to another provider and keeps its turns."""

    def __init__(self, provider: LLMProvider) -> None:
        self._provider = provider
        self._turns: list[AssistantMessage] = []

    @property
    def turns(self) -> tuple[AssistantMessage, ...]:
        """The turns so far."""
        return tuple(self._turns)

    def complete(self, request: ProviderRequest) -> AssistantMessage:
        """Return the next turn of the other provider."""
        turn = self._provider.complete(request)
        self._turns.append(turn)
        return turn


class _RecordedRequest(_Strict):
    request_id: str
    name: str
    arguments: Any


class _RecordedTurn(_Strict):
    text: str
    tool_requests: tuple[_RecordedRequest, ...]
    end: TurnEnd


class RecordedScenario(_Strict):
    """The runs of one scenario."""

    fingerprint: str
    """:meth:`ScenarioSet.fingerprint` when it was recorded. A recording of another question or
    project says nothing about this one."""
    runs: tuple[tuple[_RecordedTurn, ...], ...] = Field(min_length=1)


class Recording(_Strict):
    """The turns of a language model for a set of scenarios.

    The data that a provider added to a turn is left out: it is for the next request of that
    provider, and a replay makes none.
    """

    scenarios: Mapping[str, RecordedScenario] = Field(min_length=1)
    """By scenario id."""

    @model_validator(mode="after")
    def _has_one_run_count(self) -> Self:
        counts = {len(recorded.runs) for recorded in self.scenarios.values()}
        if len(counts) != 1:
            raise ValueError(f"the scenarios have different numbers of runs: {sorted(counts)}")
        return self

    @property
    def runs(self) -> int:
        """How often each scenario was run."""
        return len(next(iter(self.scenarios.values())).runs)

    def check_fits(self, scenario_set: ScenarioSet) -> None:
        """Check that this is a recording of exactly these scenarios.

        Raises:
            ValueError: if a scenario is missing, unknown or has another question or project now.
        """
        scenarios = scenario_set.scenarios
        for problem, names in (
            ("not recorded", scenarios.keys() - self.scenarios.keys()),
            ("recorded, but not in the set", self.scenarios.keys() - scenarios.keys()),
            (
                "changed since the recording",
                {
                    name
                    for name in scenarios.keys() & self.scenarios.keys()
                    if scenario_set.fingerprint(name) != self.scenarios[name].fingerprint
                },
            ),
        ):
            if names:
                raise ValueError(f"these scenarios are {problem}: {', '.join(sorted(names))}")

    def provider(self, scenario: Scenario, run: int) -> LLMProvider:
        """Return the provider that replays one run, a :data:`ProviderFactory`."""
        return ScriptedProvider(
            AssistantMessage(
                turn.text,
                tuple(
                    ToolRequest(request.request_id, request.name, request.arguments)
                    for request in turn.tool_requests
                ),
                turn.end,
            )
            for turn in self.scenarios[scenario.id].runs[run]
        )


def _turn_data(turn: AssistantMessage) -> dict[str, Any]:
    return {
        "text": turn.text,
        "tool_requests": [
            {"request_id": r.request_id, "name": r.name, "arguments": r.arguments}
            for r in turn.tool_requests
        ],
        "end": turn.end.value,
    }


def dump_recording(
    scenario_set: ScenarioSet, runs: Mapping[str, Sequence[Sequence[AssistantMessage]]]
) -> str:
    """Return the turns of all runs, by scenario id, as JSON for :func:`load_recording`."""
    scenarios = {
        scenario_id: {
            "fingerprint": scenario_set.fingerprint(scenario_id),
            "runs": [[_turn_data(turn) for turn in run] for run in recorded],
        }
        for scenario_id, recorded in runs.items()
    }
    return json.dumps({"scenarios": scenarios}, ensure_ascii=False, indent=1, default=dict)


def load_recording(text: str) -> Recording:
    """Read a recording.

    Raises:
        ValueError: if the text is no recording.
    """
    return Recording.model_validate_json(text)


# --- Scoring -------------------------------------------------------------------------------


def load_judgments(text: str) -> tuple[Judgment, ...]:
    """Return the judgments of a TOML file that :func:`dump_judgments` began.

    Raises:
        ValueError: if the text is not such a file, or if the same answer was judged both as right
            and as wrong.
    """
    judgments = _JudgmentFile.model_validate(tomllib.loads(text)).judgment
    for index, one in enumerate(judgments):
        for other in judgments[:index]:
            if {one.verdict, other.verdict} == {"right", "wrong"} and _is_same(one, other):
                raise ValueError(f"judged as right and as wrong: {one.scenario}: {one.answer}")
    return judgments


def _is_same(one: Judgment, other: Judgment) -> bool:
    return (one.scenario, one.fingerprint) == (other.scenario, other.fingerprint) and (
        one.answer.split() == other.answer.split()
    )


def apply_judgments(
    scenario_set: ScenarioSet, evaluation: "Evaluation", judgments: Sequence[Judgment]
) -> "Evaluation":
    """Return the evaluation with what a person has decided about the answers to review."""

    def judged(scenario: Scenario, run: RunScore) -> RunScore:
        if not run.to_review or run.answer is None:
            return run
        this = _open_judgment(scenario_set, scenario, run.answer)
        verdicts = {one.verdict for one in judgments if _is_same(one, this)}
        if not verdicts & {"right", "wrong"}:
            return run
        wrong = {Criterion.TEXT: ("this answer was judged as wrong",)}
        return dataclasses.replace(
            run,
            problems=wrong if "wrong" in verdicts else {},
            to_review=(),
            not_judged=run.not_judged - {Criterion.TEXT},
        )

    return Evaluation(
        tuple(
            dataclasses.replace(score, runs=tuple(judged(score.scenario, x) for x in score.runs))
            for score in evaluation.scores
        )
    )


def _open_judgment(scenario_set: ScenarioSet, scenario: Scenario, answer: str) -> Judgment:
    return Judgment(
        scenario=scenario.id,
        fingerprint=scenario_set.fingerprint(scenario.id),
        answer=answer,
        verdict="open",
    )


def dump_judgments(
    scenario_set: ScenarioSet, evaluation: "Evaluation", known: Sequence[Judgment] = ()
) -> str:
    """Return the answers to review that are not in ``known`` as TOML, to append to a file.

    Each stands there once. Comments give the question, the calls, the answer line by line, what is
    new in it, and the reference answer to compare with. A person changes
    ``open`` to ``right`` or ``wrong``.
    """
    entries: list[Judgment] = list(known)
    lines: list[str] = []
    for score in evaluation.scores:
        for run in score.runs:
            if not run.to_review or run.answer is None:
                continue
            new = _open_judgment(scenario_set, score.scenario, run.answer)
            if any(_is_same(new, other) for other in entries):
                continue
            entries.append(new)
            to_read = [f"Question: {score.scenario.question}"]
            to_read += [f"Call: {call}" for call in run.calls]
            to_read += ["", *run.answer.splitlines(), ""]
            to_read += [f"To judge: {text}" for text in run.to_review]
            to_read += [f"Reference answer: {score.scenario.answer}"]
            # A comment has no control character, and a line break would end it.
            parts = [part for text in to_read for part in text.splitlines() or [""]]
            lines += [
                re.sub(r"[^\t -~\x80-\U0010ffff]", "?", f"# {part}".rstrip()) for part in parts
            ]
            lines += [
                "[[judgment]]",
                *(
                    f"{key} = {_toml_string(value)}"
                    for key, value in new.model_dump(mode="json").items()
                ),
                "",
            ]
    return "\n".join(lines)


def _toml_string(text: str) -> str:
    """Return a TOML string. JSON escapes all that TOML does not allow in one but DEL.

    Other characters stay, because JSON escapes some of them in a way that TOML does not know.
    """
    return json.dumps(text, ensure_ascii=False).replace("\x7f", "\\u007f")


RECORDING_ENDED: Final = "the recording ends here, record it again"
"""``RunScore.ending`` when the program wanted another turn than were recorded: it did not reject
this answer when the run was recorded."""


@dataclass(frozen=True)
class RunScore:
    """The score of one run."""

    answer: str | None
    """As the engineer sees it."""
    problems: Mapping[Criterion, tuple[str, ...]]
    """What is wrong, by criterion."""
    to_review: tuple[str, ...] = ()
    """What nobody has judged yet in an answer without a problem."""
    not_judged: frozenset[Criterion] = frozenset()
    """Criteria that this run gave nothing to judge by. Their shares leave it out."""
    rejections: tuple[str, ...] = ()
    """What the program said against each rejected answer. One is allowed."""
    calls: tuple[str, ...] = ()
    """The calls that the program ran, with their arguments."""
    ending: str = StopReason.ANSWERED.value
    """The ``StopReason`` of the run, or :data:`RECORDING_ENDED`."""

    @property
    def is_right(self) -> bool:
        """Whether no criterion has a problem and nothing is to review."""
        return not self.problems and not self.to_review


@dataclass(frozen=True)
class ScenarioScore:
    """The scores of all runs of one scenario."""

    scenario: Scenario
    runs: tuple[RunScore, ...]

    @property
    def is_stable(self) -> bool | None:
        """Whether all runs are right, ``None`` for a single run."""
        return all(run.is_right for run in self.runs) if len(self.runs) > 1 else None


@dataclass(frozen=True)
class Evaluation:
    """The scores of a set of scenarios."""

    scores: tuple[ScenarioScore, ...]

    @property
    def runs(self) -> tuple[RunScore, ...]:
        """All runs of all scenarios."""
        return tuple(run for score in self.scores for run in score.runs)

    @property
    def right_runs(self) -> int:
        """The number of runs that are right. Those neither right nor wrong are to review."""
        return sum(run.is_right for run in self.runs)

    @property
    def wrong_runs(self) -> int:
        """The number of runs with a problem."""
        return sum(bool(run.problems) for run in self.runs)

    def judged_runs(self, criterion: Criterion) -> int:
        """Return how many runs could be judged by ``criterion``."""
        return sum(criterion not in run.not_judged for run in self.runs)

    def met_share(self, criterion: Criterion) -> float | None:
        """Return the share of the judged runs that meet ``criterion``, ``None`` without any."""
        judged = self.judged_runs(criterion)
        failed = sum(criterion in run.problems for run in self.runs)
        return (judged - failed) / judged if judged else None

    @property
    def first_try_share(self) -> float | None:
        """Share of the runs with an accepted or a rejected answer whose first one was accepted."""
        judged = self.judged_runs(Criterion.NUMBERS)
        first = sum(
            Criterion.NUMBERS not in run.not_judged and not run.rejections for run in self.runs
        )
        return first / judged if judged else None

    @property
    def stable_share(self) -> float | None:
        """Share of the scenarios whose runs are all right, ``None`` for a single run of each."""
        stable = [score.is_stable for score in self.scores if score.is_stable is not None]
        return sum(stable) / len(stable) if stable else None


def _score_calls(
    scenario: Scenario, records: Sequence[ToolCallRecord], context: ToolContext
) -> dict[Criterion, list[str]]:
    tools: list[str] = []
    arguments: list[str] = []
    matched: set[str] = set()
    # A call with fewer tools to choose from first, or another one could take its record.
    for call in sorted(scenario.calls, key=lambda call: len(call.any_of)):
        made = [r for r in records if call.is_made_by(r) and r.call_id not in matched]
        right = [r for r in made if call.has_result_of(r, context)]
        if not made:
            tools.append(f"no call of {' or '.join(call.any_of)}")
        elif not right:
            arguments.append(f"{made[0].tool_name} was not called with {dict(call.arguments)}")
        matched.update(r.call_id for r in (right or made)[:1])
    extra = [ExpectedCall(any_of=(*_ALWAYS_ALLOWED, *scenario.also_allowed))]
    # An expected call may be made again.
    for record in records:
        allowed = [call for call in (*scenario.calls, *extra) if call.is_made_by(record)]
        if not allowed:
            tools.append(f"{record.tool_name} was not needed")
        elif record.call_id not in matched and not any(
            call.has_result_of(record, context) for call in allowed
        ):
            arguments.append(f"{record.call_id}: {record.tool_name} has other arguments")
    return {Criterion.TOOLS: tools, Criterion.ARGUMENTS: arguments}


def _score_answer(
    scenario: Scenario,
    answer: Answer,
    text: str,
    log: CallLog,
    context: ToolContext,
    wording: EvaluationWording,
) -> tuple[dict[Criterion, list[str]], list[str]]:
    """Return what is wrong in an answer, written by the model as ``text``, and what to review."""
    # The same value of another call is another result, e.g. that of an older analysis.
    records = [
        record
        for record in log
        if any(c.is_made_by(record) and c.has_result_of(record, context) for c in scenario.calls)
    ]
    project = context.loaded.project
    texts = {part.text for part in answer.parts if part.kind is AnswerPartKind.FILE_TEXT}
    expected_texts = {getattr(project, name) for name in scenario.names_texts}
    shown = [part.text for part in answer.parts if part.kind is AnswerPartKind.WARNING]
    warnings = {
        name: warning.message
        for record in log
        for warning in record.warnings
        for name in (warning.code, warning.quantity)
    }
    content = [
        *(
            f"no value {expected.value} {expected.unit} of {' or '.join(expected.any_of)}"
            for expected in scenario.values
            if not expected.is_shown(answer, records)
        ),
        *(
            f"no warning about {name}"
            for name in scenario.warnings
            if name not in warnings or not any(warnings[name] in line for line in shown)
        ),
        *(f"does not have this text of the project: {name}" for name in expected_texts - texts),
    ]
    sentences = _compared(text, wording)
    wrong_sentences = {key for one in scenario.wrong_sentences for key in _sentences(one)}
    wrong = [f"says {sentence!r}" for sentence in sentences if sentence in wrong_sentences]
    if any(sentences == _compared(other, wording) for other in scenario.wrong_answers):
        wrong.append("this answer was judged as wrong")
    judged = [_compared(right, wording) for right in scenario.judged_answers]
    known = {sentence for right in judged for sentence in right}
    # E.g. the same question to an older analysis.
    other_results = {
        record.call_id
        for record in log
        if record not in records and any(call.is_made_by(record) for call in scenario.calls)
    }
    to_review = [
        *(sentence for sentence in sentences if sentence not in known),
        *(
            f"{part.text} (from {part.call_id}, not the expected result)"
            for part in answer.parts
            if part.kind is AnswerPartKind.LOGGED_VALUE and part.call_id in other_results
        ),
        *(f"a text of the project: {name}" for name in sorted(texts - expected_texts)),
    ]
    if not to_review and sentences not in judged:
        to_review.append("each sentence was judged as right, but not the answer as a whole")
    return {Criterion.CONTENT: content, Criterion.TEXT: wrong}, to_review


def _call_text(record: ToolCallRecord) -> str:
    if record.inputs is None:
        return f"{record.tool_name}, refused"
    return f"{record.tool_name} {json.dumps(record.inputs.data, default=dict)}"


def run_scenario(
    scenario: Scenario,
    context: ToolContext,
    provider: LLMProvider,
    *,
    wording: EvaluationWording,
    instructions: str,
) -> RunScore:
    """Ask the question once and score the run."""
    log = CallLog()
    conversation: list[Message] = [UserMessage(scenario.question)]
    given: Answer | None = None
    to_review: list[str] = []
    try:
        result = answer_question(
            provider,
            read_only_registry(log),
            log,
            context,
            conversation,
            StandIns(),
            language=scenario.language,
            instructions=instructions,
            max_turns=_MAX_TURNS,
            max_tool_calls=_MAX_TOOL_CALLS,
        )
        given, ending = result.answer, str(result.stop_reason)
    except ScriptExhaustedError:
        ending = RECORDING_ENDED
    # A request that the loop did not run was not checked, so it says nothing about the model.
    made = [r for r in log if r.error is None or r.error.type != NOT_RUN]
    problems = _score_calls(scenario, made, context)
    # The program also writes a message after an incomplete turn, which is no rejection.
    rejections = tuple(
        message.text
        for turn, message in pairwise(conversation)
        if isinstance(message, ProgramMessage)
        and isinstance(turn, AssistantMessage)
        and turn.end is TurnEnd.COMPLETE
    )
    not_judged: set[Criterion] = set()
    if not problems[Criterion.ARGUMENTS] and not any(
        call.is_made_by(record) for call in scenario.calls for record in made
    ):
        not_judged.add(Criterion.ARGUMENTS)
    if given is not None:
        turn = conversation[-1]
        assert isinstance(turn, AssistantMessage)
        of_answer, to_review = _score_answer(scenario, given, turn.text, log, context, wording)
        problems |= of_answer
        if to_review and not of_answer[Criterion.TEXT]:
            not_judged.add(Criterion.TEXT)
    else:
        problems[Criterion.CONTENT] = [f"no answer: {ending}"]
        not_judged.add(Criterion.TEXT)
        if rejections:
            problems[Criterion.NUMBERS] = rejections[-1].splitlines()
        else:
            not_judged.add(Criterion.NUMBERS)
    found = {key: tuple(texts) for key, texts in problems.items() if texts}
    return RunScore(
        None if given is None else given.text,
        found,
        () if found else tuple(to_review),
        frozenset(not_judged),
        rejections,
        tuple(map(_call_text, made)),
        ending,
    )


def evaluate(
    scenario_set: ScenarioSet,
    contexts: Mapping[str, ToolContext],
    provider_for: ProviderFactory,
    *,
    runs: int,
    instructions: str,
) -> Evaluation:
    """Run every scenario ``runs`` times.

    Args:
        scenario_set: The scenarios.
        contexts: What :func:`build_context` made of the setup of each file, by file name.
        provider_for: Gives the language model of each run.
        runs: How often each question is asked, at least once.
        instructions: Instructions of the application for the model.

    Raises:
        ValueError: if there is no run, or no scenario.
        Exception: whatever a provider raises.
    """
    if runs < 1:
        raise ValueError(f"every scenario needs at least one run, not {runs}")
    if not scenario_set.files:
        raise ValueError("there is no scenario")
    return Evaluation(
        tuple(
            ScenarioScore(
                scenario,
                tuple(
                    run_scenario(
                        scenario,
                        contexts[name],
                        provider_for(scenario, run),
                        wording=scenario_set.wording[scenario.language],
                        instructions=instructions,
                    )
                    for run in range(runs)
                ),
            )
            for name, file in scenario_set.files.items()
            for scenario in file.scenario
        )
    )
