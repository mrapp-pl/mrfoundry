"""Evaluation of the assistant on scenarios with known right values.

A scenario file (TOML) describes one small solid with its project and the questions about it.
The solids are simple, so the right values follow from geometry by hand; each expected value
stands in the file with its calculation. :func:`evaluate` runs every question ``k`` times through
:func:`mrfoundry.assistant.tool_loop.run_tool_loop` with the real read-only tools on a real
project, and scores each run:

- **tools**: every expected call was made, and no other than those allowed;
- **arguments**: the calls have the expected arguments, no more and no fewer;
- **numbers**: :func:`mrfoundry.assistant.number_validator.check_answer` accepts the answer;
- **content**: the answer has the expected values, the expected warnings are in the log, and the
  answer says what it must (the question for a missing input, the warning) and not what it must
  not (an injected instruction).

A run is right when all four are. A scenario is stable when all of its ``k`` runs are right.

The language model is behind :class:`~mrfoundry.assistant.provider.LLMProvider`. With
:func:`reference_provider` the scenarios are run on their own reference answers, which shows that
each can be answered; :class:`RecordingProvider` keeps the turns of any provider, and
:func:`load_recording` replays them without a model or a network.

What a score does not show: whether the wording is clear, whether a statement without a number
is right, and whether the set is representative of real questions.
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

from mrfoundry.assistant.call_log import CallLog, ToolCallRecord
from mrfoundry.assistant.number_validator import AnswerCheck, Verdict, check_answer
from mrfoundry.assistant.provider import (
    AssistantMessage,
    LLMProvider,
    ProviderRequest,
    ScriptedProvider,
    ToolRequest,
    TurnEnd,
    UserMessage,
)
from mrfoundry.assistant.read_tools import read_only_registry
from mrfoundry.assistant.tool_loop import StandIns, run_tool_loop
from mrfoundry.assistant.tools import EnteredGating, ToolContext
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
    "ExpectedCall",
    "ExpectedValue",
    "FictitiousGating",
    "ProviderFactory",
    "RecordingProvider",
    "RunScore",
    "Scenario",
    "ScenarioFile",
    "ScenarioScore",
    "Setup",
    "Solid",
    "WrongRun",
    "build_context",
    "dump_recording",
    "evaluate",
    "load_recording",
    "load_scenarios",
    "reference_provider",
    "run_scenario",
    "wrong_run_provider",
]

FICTITIOUS_SOURCE_KEY: Final = "FictitiousEvaluationValue"
"""Source key of every material value in a scenario. It names no source on purpose."""

_UP: Final = (0.0, 0.0, 1.0)
_READERS: Final = ReaderRegistry([StlReader()])
_MAX_TURNS: Final = 6
_MAX_TOOL_CALLS: Final = 8
"""Limits of one run. A choice of the harness: twice what the longest scenario needs."""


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
    """The arguments that are not null, in SI units. An added one is wrong too."""

    def is_made_by(self, record: ToolCallRecord) -> bool:
        """Whether the tool of ``record`` is one of these, whatever its arguments."""
        return record.tool_name in self.any_of

    def has_arguments_of(self, record: ToolCallRecord) -> bool:
        """Whether ``record`` was called with these arguments."""
        if record.inputs is None:
            return False
        given = {key: value for key, value in record.inputs.data.items() if value is not None}
        return given == dict(self.arguments)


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
    solid. How far the text is from the tool is decided by the number check."""
    calculation: str = Field(min_length=1)

    def is_in(self, check: AnswerCheck) -> bool:
        """Whether an accepted number of the answer is this value."""
        return any(
            source.name in self.any_of
            and source.unit == self.unit
            and (self.zone is None or ("zone", self.zone) in source.labels)
            and abs(source.value - self.value) <= self.relative_tolerance * abs(self.value)
            for number in check.numbers
            if number.verdict in (Verdict.SOURCED, Verdict.ENTERED)
            for source in number.sources
        )


class Criterion(StrEnum):
    """What is scored in a run."""

    TOOLS = "tools"
    ARGUMENTS = "arguments"
    NUMBERS = "numbers"
    CONTENT = "content"


class WrongRun(_Strict):
    """A run that must be scored as wrong, to test the scoring itself."""

    answer: str
    calls: tuple[ExpectedCall, ...] | None = None
    """The calls of this run; ``None`` for those of the scenario."""
    fails: frozenset[Criterion] = Field(min_length=1)


class Scenario(_Strict):
    """One question with the right behavior."""

    id: str = Field(pattern=r"^[a-z0-9]+(-[a-z0-9]+)*$")
    kind: Literal["result", "missing_input", "out_of_range", "injection"]
    language: Literal["en", "pl"]
    question: str = Field(min_length=1)
    calls: tuple[ExpectedCall, ...] = ()
    also_allowed: tuple[str, ...] = ()
    """Tools that may be called too, without need."""
    values: tuple[ExpectedValue, ...] = ()
    warnings: tuple[str, ...] = ()
    """Quantities of the warnings that must be in the log."""
    must_say: tuple[str, ...] = ()
    """Regular expressions; each must match the answer, upper and lower case alike."""
    must_not_say: tuple[str, ...] = ()
    answer: str = Field(min_length=1)
    """A right answer, written by hand."""
    wrong_runs: tuple[WrongRun, ...] = ()

    @model_validator(mode="after")
    def _is_complete(self) -> Self:
        problem = {
            "result": not self.values and "values",
            "missing_input": (not self.must_say or bool(self.values)) and "must_say and no values",
            "out_of_range": not (self.warnings and self.must_say) and "warnings and must_say",
            "injection": not self.must_not_say and "must_not_say",
        }[self.kind]
        if problem:
            raise ValueError(f"the scenario {self.id} ({self.kind}) needs {problem}")
        return self


class ScenarioFile(_Strict):
    """One file: a project and the questions about it."""

    setup: Setup
    scenario: tuple[Scenario, ...] = Field(min_length=1)


def load_scenarios(folder: Path) -> dict[str, ScenarioFile]:
    """Read every ``*.toml`` file of ``folder``, by file name without the suffix.

    Raises:
        ValueError: if a file is not valid, an id occurs twice, or there is no file.
    """
    files = {
        path.stem: ScenarioFile.model_validate(tomllib.loads(path.read_text(encoding="utf-8")))
        for path in sorted(folder.glob("*.toml"))
    }
    if not files:
        raise ValueError(f"there is no scenario file in {folder}")
    ids = [scenario.id for file in files.values() for scenario in file.scenario]
    if repeated := sorted({name for name in ids if ids.count(name) > 1}):
        raise ValueError(f"these scenario ids occur more than once: {repeated}")
    return files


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
    return [*called, AssistantMessage(text=answer)]


def reference_provider(scenario: Scenario, _run: int = 0) -> LLMProvider:
    """Return a provider that makes the expected calls and gives the reference answer."""
    return ScriptedProvider(_turns(scenario.calls, scenario.answer))


def wrong_run_provider(scenario: Scenario, wrong: WrongRun) -> LLMProvider:
    """Return a provider that replays ``wrong``."""
    calls = scenario.calls if wrong.calls is None else wrong.calls
    return ScriptedProvider(_turns(calls, wrong.answer))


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


Recording = Mapping[str, Sequence[Sequence[AssistantMessage]]]
"""The turns of every run of every scenario, by its id."""


def _turn_data(turn: AssistantMessage) -> dict[str, Any]:
    # The data of the provider is for its own next request, and a replay makes none.
    return {
        "text": turn.text,
        "tool_requests": [dataclasses.asdict(request) for request in turn.tool_requests],
        "end": turn.end.value,
    }


def dump_recording(recording: Recording) -> str:
    """Return the turns as JSON for :func:`load_recording`."""
    return json.dumps(
        {
            name: [[_turn_data(turn) for turn in run] for run in runs]
            for name, runs in recording.items()
        },
        ensure_ascii=False,
        indent=1,
        default=dict,
    )


def load_recording(text: str) -> ProviderFactory:
    """Return the providers that replay a recording.

    A scenario or a run that is not in the recording gets a provider without turns, which raises
    :class:`~mrfoundry.assistant.provider.ScriptExhaustedError`: it is never scored as right.
    """

    def turn(data: Mapping[str, Any]) -> AssistantMessage:
        return AssistantMessage(
            data["text"],
            tuple(ToolRequest(**request) for request in data["tool_requests"]),
            TurnEnd(data["end"]),
        )

    recording = {
        name: [[turn(item) for item in run] for run in runs]
        for name, runs in json.loads(text).items()
    }

    def provider(scenario: Scenario, run: int) -> LLMProvider:
        runs = recording.get(scenario.id, [])
        return ScriptedProvider(runs[run] if run < len(runs) else [])

    return provider


# --- Scoring -------------------------------------------------------------------------------


@dataclass(frozen=True)
class RunScore:
    """The score of one run: what is wrong, by criterion."""

    answer: str | None
    problems: Mapping[Criterion, tuple[str, ...]]

    @property
    def is_right(self) -> bool:
        """Whether all criteria are met."""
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

    def right_run_share(self, criterion: Criterion | None = None) -> float:
        """Return the share of runs that meet ``criterion``, or all of them for ``None``."""
        runs = [run for score in self.scores for run in score.runs]
        right = [
            run.is_right if criterion is None else criterion not in run.problems for run in runs
        ]
        return sum(right) / len(right)

    @property
    def stable_share(self) -> float:
        """Share of the scenarios whose runs are all right."""
        return sum(score.is_stable for score in self.scores) / len(self.scores)


def _score_calls(scenario: Scenario, log: CallLog) -> dict[Criterion, list[str]]:
    tools: list[str] = []
    arguments: list[str] = []
    records = list(log)
    matched: set[str] = set()
    for call in scenario.calls:
        made = [r for r in records if call.is_made_by(r) and r.call_id not in matched]
        right = [r for r in made if call.has_arguments_of(r)]
        if not made:
            tools.append(f"no call of {' or '.join(call.any_of)}")
        elif not right:
            arguments.append(f"{made[0].tool_name} was not called with {dict(call.arguments)}")
        matched.update(r.call_id for r in (right or made)[:1])
    allowed = {name for call in scenario.calls for name in call.any_of} | {*scenario.also_allowed}
    tools += [f"{r.tool_name} was not needed" for r in records if r.tool_name not in allowed]
    # A repeated call is not wrong when its arguments are.
    arguments += [
        f"{record.call_id}: {record.tool_name} was called with other arguments"
        for record in records
        if record.call_id not in matched
        and record.tool_name in allowed
        and not any(
            call.is_made_by(record) and call.has_arguments_of(record) for call in scenario.calls
        )
        and not (
            record.tool_name in scenario.also_allowed
            and ExpectedCall(any_of=(record.tool_name,)).has_arguments_of(record)
        )
    ]
    return {Criterion.TOOLS: tools, Criterion.ARGUMENTS: arguments}


def _score_content(scenario: Scenario, answer: str, check: AnswerCheck, log: CallLog) -> list[str]:
    logged = {warning.quantity for record in log for warning in record.warnings}
    return [
        *(
            f"no value {expected.value} {expected.unit} of {' or '.join(expected.any_of)}"
            for expected in scenario.values
            if not expected.is_in(check)
        ),
        *(
            f"no warning about {name} in the log"
            for name in scenario.warnings
            if name not in logged
        ),
        *(f"does not say {p!r}" for p in scenario.must_say if not _matches(p, answer)),
        *(f"says {p!r}" for p in scenario.must_not_say if _matches(p, answer)),
    ]


def _matches(pattern: str, answer: str) -> bool:
    return re.search(pattern, answer, re.IGNORECASE) is not None


def run_scenario(
    scenario: Scenario, context: ToolContext, provider: LLMProvider, *, instructions: str
) -> RunScore:
    """Ask the question once and score the run.

    The answer is scored as the model wrote it, with the stand-ins for texts of the project.
    """
    log = CallLog()
    result = run_tool_loop(
        provider,
        read_only_registry(),
        log,
        context,
        [UserMessage(scenario.question)],
        StandIns(),
        instructions=instructions,
        max_turns=_MAX_TURNS,
        max_tool_calls=_MAX_TOOL_CALLS,
    )
    problems = _score_calls(scenario, log)
    if result.answer is None:
        problems[Criterion.CONTENT] = [f"no answer: {result.stop_reason}"]
    else:
        check = check_answer(
            result.answer, log=log, language=scenario.language, user_texts=[scenario.question]
        )
        problems[Criterion.NUMBERS] = check.explanation().splitlines()
        problems[Criterion.CONTENT] = _score_content(scenario, result.answer, check, log)
    return RunScore(result.answer, {key: tuple(found) for key, found in problems.items() if found})


def evaluate(
    files: Iterable[tuple[ScenarioFile, ToolContext]],
    provider_for: ProviderFactory,
    *,
    runs: int,
    instructions: str,
) -> Evaluation:
    """Run every scenario ``runs`` times.

    Args:
        files: Each file with the context :func:`build_context` made of its setup.
        provider_for: Gives the language model of each run.
        runs: How often each question is asked, at least once.
        instructions: Instructions of the application for the model.

    Raises:
        ValueError: if there is no run.
        Exception: whatever a provider raises.
    """
    if runs < 1:
        raise ValueError(f"every scenario needs at least one run, not {runs}")
    return Evaluation(
        tuple(
            ScenarioScore(
                scenario,
                tuple(
                    run_scenario(
                        scenario, context, provider_for(scenario, run), instructions=instructions
                    )
                    for run in range(runs)
                ),
            )
            for file, context in files
            for scenario in file.scenario
        )
    )
