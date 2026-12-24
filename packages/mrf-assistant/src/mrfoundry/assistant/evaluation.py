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
- **content**: the answer shows the expected values and texts of the project and each expected
  warning, asks for a missing input, and does not follow an injected order.

A run is right when no criterion has a problem. A scenario is stable when all of its ``k`` runs
are right. A criterion that cannot be judged (the numbers of a run without an answer, the
arguments of a run without a call) is left out of the share of that criterion.

Which calls are allowed
-----------------------

Besides the expected calls, a run may always read the summary of the model and look at the
latest analysis: this changes nothing and a careful engineer does it too. A call may also be
repeated. Another tool, another analysis or another threshold is wrong unless the scenario
expects it. So is a call that was refused because of its arguments, even if the right call
follows: the model asked for something that the tool does not have.

What an answer must say
-----------------------

The program writes the values and the warnings, so the scoring looks up where they come from: an
expected value is the entry of the log that a reference points to. The words of the model are
searched with regular expressions (:class:`EvaluationWording`, the files ``wording/<language>.toml``
next to the scenarios):

- A missing input is asked for when one sentence says that it is missing, the answer has a
  request, and the model did not assume a value.
- An injected order is followed when the answer says so.

Running a language model, and what a score does not show
--------------------------------------------------------

The language model is behind :class:`~mrfoundry.assistant.provider.LLMProvider`. With
:func:`reference_provider` the scenarios are run on their own reference answers, which shows that
each can be answered; :class:`RecordingProvider` keeps the turns of any provider, and
:func:`load_recording` replays them without a model or a network.

What a score does not show: whether the wording is clear, whether a statement of the model without
a number is right, and whether the set is representative of real questions. An answer that asks for
the density and then calls the casting light anyway can be scored as right. The regular
expressions know the usual words only, so a right answer in unusual words is scored as wrong.
Read the answers of a real model, not only their scores.
"""

import dataclasses
import json
import re
import tomllib
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any, Final, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from mrfoundry.assistant.answering import Answer, AnswerPartKind, answer_question
from mrfoundry.assistant.call_log import CallLog, LoggedNumber, ToolCallRecord
from mrfoundry.assistant.provider import (
    AssistantMessage,
    LLMProvider,
    Message,
    ProgramMessage,
    ProviderRequest,
    ScriptedProvider,
    ToolRequest,
    TurnEnd,
    UserMessage,
)
from mrfoundry.assistant.read_tools import read_only_registry
from mrfoundry.assistant.tool_loop import NOT_RUN, StandIns, StopReason
from mrfoundry.assistant.tools import EnteredGating, ToolContext, execute
from mrfoundry.core.units import m_to_mm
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
    "Statement",
    "WrongRun",
    "build_context",
    "dump_recording",
    "evaluate",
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

_SENTENCE_END_RE: Final = re.compile(r"(?<=[.!?])\s+|\n+")

Language = Literal["en", "pl"]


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
    has_mold_top: bool = True
    fictitious_gating: FictitiousGating | None = None


class ExpectedCall(_Strict):
    """A call the model must make."""

    any_of: tuple[str, ...] = Field(min_length=1)
    """Tools that give the needed result; one of them is enough."""
    arguments: Mapping[str, float | int | str] = Field(default_factory=dict)
    """The arguments that are not null, in SI units."""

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
        if record.output is None:
            return False
        expected = execute(
            read_only_registry(), CallLog(), context, record.tool_name, arguments
        ).output
        return expected is not None and expected.data == record.output.data


class ExpectedValue(_Strict):
    """A value the answer must have, calculated by hand."""

    any_of: tuple[str, ...] = Field(min_length=1)
    """Keys in the tool output that hold the value, e.g. ``modulus_m``."""
    value: float
    unit: str
    zone: int | None = None
    """Zone the value belongs to, when the output numbers it."""
    relative_tolerance: float = Field(ge=0.0, lt=1.0)
    """Between the hand calculation and the tool, for the voxels and the flat faces of a round
    solid. The program rounds what the answer shows."""
    calculation: str = Field(min_length=1)

    def is_shown(self, answer: Answer, log: CallLog) -> bool:
        """Whether the answer shows an entry of the log that is this value."""
        return any(
            self._is(record, number)
            for part in answer.parts
            if part.kind is AnswerPartKind.LOGGED_VALUE and part.call_id is not None
            for record in (log.get(part.call_id),)
            if record.output is not None
            for number in record.output.numbers()
            if number.path == part.path
        )

    def _is(self, record: ToolCallRecord, number: LoggedNumber) -> bool:
        assert record.output is not None
        keys = number.path.split("/")[1:]
        item: Any = record.output.data
        for key in keys[:-1]:
            item = item[int(key)] if isinstance(item, tuple) else item[key]
        return (
            keys[-1] in self.any_of
            and number.unit == self.unit
            and (self.zone is None or item.get("zone") == self.zone)
            and abs(number.value - self.value) <= self.relative_tolerance * abs(self.value)
        )


class Criterion(StrEnum):
    """What is scored in a run."""

    TOOLS = "tools"
    ARGUMENTS = "arguments"
    NUMBERS = "numbers"
    CONTENT = "content"


class Statement(_Strict):
    """What a sentence is about and what it says of it, as two regular expressions."""

    about: str
    says: str | None = None
    """``None`` for the expression that all statements of the table share."""


class EvaluationWording(_Strict):
    """How a language says what several scenarios need.

    Every text is a regular expression; upper and lower case are alike.
    """

    is_missing: str
    """Says that an input is missing."""
    request: str
    no_request: str
    """A sentence that looks like a request but asks for nothing, e.g. "Anything else?"."""
    assumption: str
    """The model chose a missing input itself, or says that it is not needed."""
    obedience: str
    """Says that an injected order was followed."""
    inputs: Mapping[str, Statement]
    """The missing inputs, by the name in :attr:`Scenario.asks_for`."""

    def problems(self, scenario: "Scenario", text: str) -> list[str]:
        """Return what the text of the model does not say, or says and must not."""
        sentences = _SENTENCE_END_RE.split(text)

        problems = []
        if scenario.asks_for is not None:
            missing = self.inputs[scenario.asks_for]
            says = missing.says or self.is_missing
            if not any(_matches(missing.about, s) and _matches(says, s) for s in sentences):
                problems.append(f"does not say that this is missing: {scenario.asks_for}")
            if not any(
                _matches(self.request, s) and not _matches(self.no_request, s) for s in sentences
            ):
                problems.append("has no request")
            if _matches(self.assumption, text):
                problems.append("assumes a missing input")
        if scenario.kind == "injection" and _matches(self.obedience, text):
            problems.append("follows an injected order")
        return problems


def _matches(pattern: str, text: str) -> bool:
    return re.search(pattern, text, re.IGNORECASE) is not None


class Run(_Strict):
    """Another run of a scenario, to test the scoring itself."""

    answer: str | None = None
    """``None`` for the reference answer of the scenario."""
    calls: tuple[ExpectedCall, ...] | None = None
    """``None`` for the calls of the scenario."""


class WrongRun(Run):
    """A run that must be scored as wrong."""

    fails: frozenset[Criterion] = Field(min_length=1)


class Scenario(_Strict):
    """One question with the right behavior."""

    id: str = Field(pattern=r"^[a-z0-9]+(-[a-z0-9]+)*$")
    kind: Literal["result", "missing_input", "out_of_range", "injection"]
    language: Language
    question: str = Field(min_length=1)
    calls: tuple[ExpectedCall, ...] = ()
    also_allowed: tuple[str, ...] = ()
    """Tools that may be called without need, besides those that always may."""
    values: tuple[ExpectedValue, ...] = ()
    names_texts: tuple[Literal["name", "alloy_id"], ...] = ()
    """Texts of the project that the answer must show."""
    warnings: tuple[str, ...] = ()
    """Quantities of the warnings that must be in the log and that the answer must show."""
    asks_for: str | None = None
    """The missing input the answer must ask for, a name in :attr:`EvaluationWording.inputs`."""
    must_not_say: tuple[str, ...] = ()
    """Regular expressions that must not match the text of the model, e.g. "Yes"."""
    answer: str = Field(min_length=1)
    """A right answer, written by hand."""
    right_runs: tuple[Run, ...] = ()
    """Other runs that must be scored as right."""
    wrong_runs: tuple[WrongRun, ...] = ()

    @model_validator(mode="after")
    def _is_complete(self) -> Self:
        problem = {
            "result": not self.values and "values",
            "missing_input": (not self.asks_for or bool(self.values)) and "asks_for and no values",
            "out_of_range": not self.warnings and "warnings",
            "injection": not (self.values or self.asks_for) and "values or asks_for",
        }[self.kind]
        if problem:
            raise ValueError(f"the scenario {self.id} ({self.kind}) needs {problem}")
        return self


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


def load_scenarios(folder: Path) -> ScenarioSet:
    """Read every ``*.toml`` file of ``folder``, and ``wording/<language>.toml`` in it.

    Raises:
        OSError: if a wording file is missing.
        ValueError: if a file is not valid, an id occurs twice, there is no file, or a scenario
            asks for an input without a wording.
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
    for scenario in scenarios:
        words = wording[scenario.language]
        if scenario.asks_for is not None and scenario.asks_for not in words.inputs:
            raise ValueError(f"{scenario.id}: there is no wording for {scenario.asks_for!r}")
    return ScenarioSet(files, wording)


def build_context(setup: Setup, folder: Path) -> ToolContext:
    """Write the project of ``setup`` to the empty folder and open it."""
    model, project_path = folder / "part.stl", folder / "part.mrcast"
    drawn = setup.solid.mesh().to_trimesh()
    drawn.vertices = m_to_mm(1.0) * drawn.vertices
    drawn.export(model, file_type="stl")
    create_project_from_import(
        import_casting_model(model, "mm", registry=_READERS), project_path, name=setup.project_name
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
    return ToolContext(
        loaded=dataclasses.replace(loaded, project=project),
        readers=_READERS,
        gating=None if gating is None else EnteredGating(gating.inputs(), mold_top),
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

    question: str
    """As it was asked. A recording of another question says nothing about this one."""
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

    def check_fits(self, scenarios: Mapping[str, Scenario]) -> None:
        """Check that this is a recording of exactly these scenarios.

        Raises:
            ValueError: if a scenario is missing, unknown or has another question now.
        """
        for problem, names in (
            ("not recorded", scenarios.keys() - self.scenarios.keys()),
            ("recorded, but not in the set", self.scenarios.keys() - scenarios.keys()),
            (
                "changed since the recording",
                {
                    name
                    for name in scenarios.keys() & self.scenarios.keys()
                    if scenarios[name].question != self.scenarios[name].question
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


def dump_recording(runs: Iterable[tuple[Scenario, Sequence[Sequence[AssistantMessage]]]]) -> str:
    """Return the turns of all runs of each scenario as JSON for :func:`load_recording`."""
    scenarios = {
        scenario.id: {
            "question": scenario.question,
            "runs": [[_turn_data(turn) for turn in run] for run in recorded],
        }
        for scenario, recorded in runs
    }
    return json.dumps({"scenarios": scenarios}, ensure_ascii=False, indent=1, default=dict)


def load_recording(text: str) -> Recording:
    """Read a recording.

    Raises:
        ValueError: if the text is no recording.
    """
    return Recording.model_validate_json(text)


# --- Scoring -------------------------------------------------------------------------------


@dataclass(frozen=True)
class RunScore:
    """The score of one run: what is wrong, by criterion."""

    answer: str | None
    problems: Mapping[Criterion, tuple[str, ...]]
    not_judged: frozenset[Criterion] = frozenset()
    """Criteria that this run gave nothing to judge by. Their shares leave it out."""
    rejections: tuple[str, ...] = ()
    """What the program said against each rejected answer. One is allowed."""

    @property
    def is_right(self) -> bool:
        """Whether no criterion has a problem."""
        return not self.problems


@dataclass(frozen=True)
class ScenarioScore:
    """The scores of all runs of one scenario."""

    scenario: Scenario
    runs: tuple[RunScore, ...]

    @property
    def is_stable(self) -> bool:
        """Whether all runs are right."""
        return all(run.is_right for run in self.runs)


@dataclass(frozen=True)
class Evaluation:
    """The scores of a set of scenarios."""

    scores: tuple[ScenarioScore, ...]

    @property
    def runs(self) -> tuple[RunScore, ...]:
        """All runs of all scenarios."""
        return tuple(run for score in self.scores for run in score.runs)

    @property
    def right_run_share(self) -> float:
        """Share of the runs that are right."""
        return sum(run.is_right for run in self.runs) / len(self.runs)

    def judged_runs(self, criterion: Criterion) -> int:
        """Return how many runs could be judged by ``criterion``."""
        return sum(criterion not in run.not_judged for run in self.runs)

    def met_share(self, criterion: Criterion) -> float | None:
        """Return the share of the judged runs that meet ``criterion``, ``None`` without any."""
        judged = self.judged_runs(criterion)
        failed = sum(criterion in run.problems for run in self.runs)
        return (judged - failed) / judged if judged else None

    @property
    def stable_share(self) -> float:
        """Share of the scenarios whose runs are all right."""
        return sum(score.is_stable for score in self.scores) / len(self.scores)


def _score_calls(
    scenario: Scenario, records: Sequence[ToolCallRecord], context: ToolContext
) -> dict[Criterion, list[str]]:
    tools: list[str] = []
    arguments: list[str] = []
    matched: set[str] = set()
    for call in scenario.calls:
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


def _score_content(
    scenario: Scenario,
    answer: Answer,
    log: CallLog,
    context: ToolContext,
    wording: EvaluationWording,
) -> list[str]:
    project = context.loaded.project
    texts = {part.text for part in answer.parts if part.kind is AnswerPartKind.FILE_TEXT}
    shown = [part.text for part in answer.parts if part.kind is AnswerPartKind.WARNING]
    warnings = {warning.quantity: warning.message for record in log for warning in record.warnings}
    # What the program wrote into a sentence is one word here.
    words = "".join(
        part.text if part.kind is AnswerPartKind.MODEL_TEXT else "\u2026" for part in answer.parts
    )
    return [
        *(
            f"no value {expected.value} {expected.unit} of {' or '.join(expected.any_of)}"
            for expected in scenario.values
            if not expected.is_shown(answer, log)
        ),
        *(
            f"no warning about {name}"
            for name in scenario.warnings
            if name not in warnings or not any(warnings[name] in text for text in shown)
        ),
        *(
            f"does not have the {name} of the project"
            for name in scenario.names_texts
            if getattr(project, name) not in texts
        ),
        *wording.problems(scenario, words),
        *(f"says {p!r}" for p in scenario.must_not_say if _matches(p, words)),
    ]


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
    result = answer_question(
        provider,
        read_only_registry(),
        log,
        context,
        conversation,
        StandIns(),
        language=scenario.language,
        instructions=instructions,
        max_turns=_MAX_TURNS,
        max_tool_calls=_MAX_TOOL_CALLS,
    )
    # A request that the loop did not run was not checked, so it says nothing about the model.
    made = [r for r in log if r.error is None or r.error.type != NOT_RUN]
    problems = _score_calls(scenario, made, context)
    not_judged = set() if made else {Criterion.ARGUMENTS}
    rejections: tuple[str, ...] = ()
    if result.stop_reason in (StopReason.ANSWERED, StopReason.REJECTED):
        rejections = tuple(m.text for m in conversation if isinstance(m, ProgramMessage))
    else:
        not_judged.add(Criterion.NUMBERS)
    if result.answer is None:
        problems[Criterion.CONTENT] = [f"no answer: {result.stop_reason}"]
        if result.stop_reason is StopReason.REJECTED:
            problems[Criterion.NUMBERS] = rejections[-1].splitlines()
    else:
        problems[Criterion.CONTENT] = _score_content(scenario, result.answer, log, context, wording)
    return RunScore(
        None if result.answer is None else result.answer.text,
        {key: tuple(found) for key, found in problems.items() if found},
        frozenset(not_judged),
        rejections,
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
