"""References of an answer become true phrases, or the answer is rejected.

All values are fictitious.
"""

import json
import math
import re
import time
import tomllib
from collections.abc import Iterator, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

from mrfoundry.assistant.answer_references import (
    MAX_ANSWER_LENGTH,
    MAX_EXPLAINED,
    MAX_REFERENCES,
    ReferenceFinding,
    ReferenceProblem,
    SegmentKind,
    answer_check,
    resolve_answer,
)
from mrfoundry.assistant.answer_text import TextProblem, text_findings
from mrfoundry.assistant.call_log import (
    CallLog,
    LoggedData,
    LoggedWarning,
    NumberSpec,
    ToolCallRecord,
    ToolError,
)
from mrfoundry.assistant.languages import WORDINGS, UnsupportedLanguageError, wording_for
from mrfoundry.assistant.logged_phrase import MAX_SHOWN_INPUTS
from mrfoundry.assistant.wording import ClaimWords, PartName, Wording
from mrfoundry.assistant.wording_en import ENGLISH
from mrfoundry.core.validity import ValidityRange

DATA = Path(__file__).parent / "data"
LOGS = {
    path.stem.removeprefix("answer_log_"): CallLog.from_json(path.read_text(encoding="utf-8"))
    for path in sorted(DATA.glob("answer_log_*.json"))
}
RIGHT = tomllib.loads((DATA / "right_answers.toml").read_text(encoding="utf-8"))["answer"]
STARTED_AT = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)

INVENTED = Wording(
    decimal_mark=",",
    has_space_before_percent=True,
    quantities={"modulus": "molu", "volume": "volu", "yield_ratio": "yilu"},
    parts={"zones": PartName("zonu", "zonur")},
    of_unknown_part="({})",
    count="numu {}",
    counted={"zones": "zonuk"},
    tools={"size_riser": "\u00e5tz"},
    of_tool={},
    yes="aye",
    no="nay",
    entered="inskri",
    lower_limit="minu",
    upper_limit="maxu",
    see_warning="viku atentu",
    outside_range="ekstu",
    warning="Atentu",
    is_outside="{name} = {value} [{range}]",
    at_least=">= {}",
    at_most="<= {}",
    between="{} .. {}",
    message="<{}>",
    no_message="sen vortoj",
    program_warning="Atentu de programo{times}: {message}",
    stored_warning="Atentu en projekto{times}: {message}",
    times=" x{}",
    not_listed="Ne montritaj: {}",
    no_result="{} sen rezulto",
    refused="{tool} sen rezulto: {reason}",
    unknown_tool="nekonata",
    moved_point="Movita: {}",
    radius_bound="Radiuso {analysis}: {value}",
    radius_to_voxels="Radiuso {analysis} al voksoloj",
    radius_without_bound="Radiuso {analysis}",
    joined_zones="(inter {} kaj {})",
    neck_bound="Radiuso de kolo: {shortfall}, {excess}",
    neck_without_bound="Radiuso de kolo {value}",
    neck_not_shown="Kolo ne certa: {value}",
    deficit_bound="Manko ({risers}): {value}",
    deficit_without_bound="Manko ({risers})",
    riser_selection="Vojoj ({risers})",
    grid_check_value="Anka\u016d: {}",
    grid_check="Du kradoj",
    no_freezing_times="nul friga",
    trust="ne savi {tools}.",
    trust_without_result="ne savi, sen kalkulo.",
    trust_with_warnings="vidi atentojn.",
    trust_with_failures="unu sen rezulto.",
    trust_without_warnings="nihil.",
    casting_mass="Maso kun {}",
    quote="<{}> (vi skribu)",
    run="{tool} #{number}",
    other_text="alia {}",
    smallest_of="plej eta el {}",
    largest_of="plej granda el {}",
    ascending_of="{} laŭorde",
    uncertain_order="ordo ne certa",
    not_compared="mankas {}",
    without_value="sen {}",
    like_it="same kiel ĝi",
    like_smaller="same kiel antaŭe",
    note="Notu.",
    letters="a-zA-Z\u00e5\u00c5",
    suffixes="z",
    known_words="kaj|\u00e5t",
    number_words="unu|duu|trii",
    unit_words="metru|mm",
    judging_words="pli",
    warning_words="atentu",
    claims=ClaimWords(
        clause_breaks="ma",
        contracted="(id)'s",
        full_form="es",
        freezing="friga",
        trust="bona",
        disclaimers="ne savi",
        open_questions="qual zonuk",
        asking="es",
        stating="ke",
        pointer="vidi atentu",
        permitted_when_unknown="(?P<kept>)bona",
        verdicts="ja",
        yes="ja",
        questions_about_freezing="friga",
        questions_about_trust="fidi",
        needs_freezing_statement="friga",
        needs_trust_statement="fidi",
        text_around="alineo",
    ),
)
"""An invented language: the program takes every word from its wording."""


def _record(
    number: int = 1,
    data: dict[str, Any] | None = None,
    specs: tuple[NumberSpec, ...] = (),
    *,
    tool: str = "size_riser",
    inputs: LoggedData | None = None,
    warnings: tuple[LoggedWarning, ...] = (),
    error: ToolError | None = None,
) -> ToolCallRecord:
    return ToolCallRecord(
        call_id=f"call-{number}",
        tool_name=tool,
        tool_version="1",
        inputs=inputs or LoggedData(number_specs=(), data={}),
        output=None if data is None else LoggedData(number_specs=specs, data=data),
        error=error,
        warnings=warnings,
        started_at=STARTED_AT,
        duration_s=0.0,
    )


def _log(*records: ToolCallRecord) -> CallLog:
    log = CallLog()
    for record in records:
        added = log.append(
            tool_name=record.tool_name,
            tool_version=record.tool_version,
            inputs=record.inputs,
            output=record.output,
            error=record.error,
            warnings=record.warnings,
            started_at=record.started_at,
            duration_s=record.duration_s,
        )
        assert added.call_id == record.call_id
    return log


def _one(key: str, value: object, unit: str = "m", **spec: Any) -> CallLog:
    spec = {"origin": "computed", **spec}
    specs = (NumberSpec(path=f"/{key}", unit=unit, **spec),)
    return _log(_record(data={key: value}, specs=specs))


def _shown(
    answer: str,
    log: CallLog,
    *user_texts: str,
    wording: Wording = ENGLISH,
    stand_ins: Sequence[str] = (),
) -> str:
    """Return the text without the note at the end, which every answer must have."""
    result = resolve_answer(
        answer, log=log, wording=wording, user_texts=user_texts, stand_ins=stand_ins
    )
    assert result.is_accepted, result.explanation()
    assert result.segments[-1].kind is SegmentKind.NOTE
    return result.text.removesuffix(f"\n\n{wording.note}")


def _problems(answer: str, log: CallLog, *user_texts: str) -> list[ReferenceProblem]:
    result = resolve_answer(answer, log=log, wording=ENGLISH, user_texts=user_texts)
    assert not result.is_accepted
    assert result.segments == ()
    assert result.text == ""
    return [f.problem for f in result.findings if isinstance(f, ReferenceFinding)]


@pytest.mark.parametrize("case", RIGHT, ids=lambda case: case["text"][:40])
def test_right_answers_are_shown(case: dict[str, Any]) -> None:
    log = LOGS[case.get("log", "plain")]
    shown = _shown(case["text"], log, stand_ins=case.get("stand_ins", ()))
    assert shown == case["shown"]


@pytest.mark.parametrize("name", LOGS)
@pytest.mark.parametrize("wording", [ENGLISH, INVENTED], ids=["en", "invented"])
def test_every_number_of_a_log_is_shown_true(name: str, wording: Wording) -> None:
    """The first digits of the shown value are those of the logged one, in a known unit."""
    scale = {
        "mm": 1e3, "cm\u00b2": 1e4, "cm\u00b3": 1e6, "cm\u00b3/s": 1e6, "%": 1e2, "": 1.0
    }  # fmt: skip
    count = 0
    for record in LOGS[name]:
        for number in record.output.numbers() if record.output else ():
            if number.origin == "argument":
                continue
            text = _shown(f"[[{record.call_id}:{number.path}]]", LOGS[name], wording=wording)
            first = text.split("\n")[0]
            if ":" not in first:  # a part
                assert first.endswith(f" {number.value}")
                continue
            match = re.search(r": (\u2212?[\d.,]+)[ ]?([^ (]*)", first)
            assert match is not None, first
            value = float(match[1].replace(",", ".").replace("\u2212", "-"))
            unit = match[2]
            true = (
                number.value - 273.15 if unit == "\u00b0C" else number.value * scale.get(unit, 1.0)
            )
            assert value == pytest.approx(true, rel=6e-3), first
            count += 1
    assert count > 5


def test_segments_say_who_wrote_what() -> None:
    answer = "Your request: [[quote:80 kg]]. [[call-3:/pour_time_s]]"
    result = resolve_answer(
        answer, log=LOGS["warned"], wording=ENGLISH, user_texts=["I pour 80 kg of metal."]
    )
    assert [segment.kind for segment in result.segments] == [
        SegmentKind.MODEL_TEXT,
        SegmentKind.USER_QUOTE,
        SegmentKind.MODEL_TEXT,
        SegmentKind.LOGGED_VALUE,
        SegmentKind.WARNING,
        SegmentKind.NOTE,
    ]
    value = result.segments[3]
    assert (value.call_id, value.path, value.has_warning) == ("call-3", "/pour_time_s", True)
    assert result.segments[4].warning == LOGS["warned"].get("call-3").warnings[0]


@pytest.mark.parametrize(
    ("reference", "problem"),
    [
        ("call-9:/riser/height_m", ReferenceProblem.UNKNOWN_CALL),
        ("call-02:/riser/height_m", ReferenceProblem.UNKNOWN_CALL),
        ("call-2:/riser/height", ReferenceProblem.UNKNOWN_PATH),
        ("call-2:/riser/height_m/", ReferenceProblem.UNKNOWN_PATH),
        ("call-1:/zones/9/modulus_m", ReferenceProblem.UNKNOWN_PATH),
        ("call-1:/zones/00/modulus_m", ReferenceProblem.UNKNOWN_PATH),
        ("call-1:/zones/-1/modulus_m", ReferenceProblem.UNKNOWN_PATH),
        ("call-1:/zones/\u0660/modulus_m", ReferenceProblem.UNKNOWN_PATH),
        ("call-2:/riser", ReferenceProblem.NOT_SHOWABLE),
        ("call-1:/zones", ReferenceProblem.NOT_SHOWABLE),
        ("call-2:/riser:count", ReferenceProblem.NO_COUNT),
        ("call-2:/riser/height_m:max", ReferenceProblem.NO_RANGE),
        ("call-1:/zones/0/label:max", ReferenceProblem.NO_RANGE),
        ("call-2:riser/height_m", ReferenceProblem.BROKEN),
        ("call-2:/riser/height_m:mean", ReferenceProblem.BROKEN),
        ("call-2 : /riser/height_m", ReferenceProblem.BROKEN),
        ("call-2:/riser/height_m*2", ReferenceProblem.UNKNOWN_PATH),
        ("CALL-2:/riser/height_m", ReferenceProblem.BROKEN),
        ("", ReferenceProblem.BROKEN),
        ("12 mm", ReferenceProblem.BROKEN),
        ("quote:12 mm", ReferenceProblem.NOT_QUOTED),
        ("quote: ", ReferenceProblem.BROKEN),
    ],
)
def test_broken_and_unknown_references_reject_the_answer(
    reference: str, problem: ReferenceProblem
) -> None:
    assert _problems(f"[[{reference}]]", LOGS["plain"]) == [problem]


@pytest.mark.parametrize(
    "answer",
    [
        "[call-2:/riser/height_m]",
        "[[call-2:/riser/height_m]",
        "[[[call-2:/riser/height_m]]]",
        "[[call-2:/riser/\nheight_m]]",
        "[[call-2:/riser/height_m",
        "The part [text a] is here.",
        "The part [x].",
        "A \x00 is here.",
    ],
)
def test_any_other_bracket_rejects_the_answer(answer: str) -> None:
    assert ReferenceProblem.BROKEN in _problems(answer, LOGS["plain"])


@pytest.mark.parametrize(
    "answer",
    [
        "Raise the riser by [[call-2:/riser/height_m]].",
        "The neck height is [[call-2:/riser/height_m]].",
        "Not [[call-2:/riser/height_m]].",
        "[[call-2:/riser/height_m]] of sand",
        "[[call-2:/riser/height_m]] - [[call-2:/riser/diameter_m]]",
        "- not [[call-2:/riser/height_m]]",
    ],
)
def test_a_statement_is_no_part_of_a_sentence(answer: str) -> None:
    assert ReferenceProblem.PLACE in _problems(answer, LOGS["plain"])


def test_failed_calls_and_arguments_give_no_value() -> None:
    failed = _record(error=ToolError(type="missing_input", message="No alloy"))
    argument = NumberSpec(path="/spacing_m", unit="m", origin="argument")
    log = _log(failed, _record(2, {"spacing_m": 0.005}, (argument,)))
    assert _problems("[[call-1:/spacing_m]]", log) == [ReferenceProblem.FAILED_CALL]
    assert _problems("[[call-2:/spacing_m]]", log) == [ReferenceProblem.ARGUMENT]


@pytest.mark.parametrize("value", [math.inf, -math.inf, math.nan])
def test_a_value_that_is_not_finite_is_not_shown(value: float) -> None:
    assert _problems("[[call-1:/a_m]]", _one("a_m", value)) == [ReferenceProblem.NOT_FINITE]


def test_yes_and_no_are_shown_and_empty_entries_are_not() -> None:
    data = {
        "ingates": [{"exceeds_velocity_limit": True, "area_m2": None}],
        "position_m": [0.1, 0.2, 0.3],
        "risers": [],
    }
    specs = tuple(
        NumberSpec(path=f"/position_m/{i}", unit="m", origin="computed") for i in range(3)
    )
    log = _log(_record(data=data, specs=specs))
    reference = "[[call-1:/ingates/0/exceeds_velocity_limit]]"
    assert _shown(reference, log) == "mean velocity above the limit of ingate 1: yes"
    assert _shown(reference, log, wording=INVENTED).endswith(": aye")
    assert _shown("[[call-1:/risers:count]]", log) == "number of risers: 0"
    assert _shown("[[call-1:/position_m/1]]", log) == "position y: 200 mm"
    assert _problems("[[call-1:/ingates/0/area_m2]]", log) == [ReferenceProblem.NOT_SHOWABLE]
    assert _problems("[[call-1:/position_m:count]]", log) == [ReferenceProblem.NO_COUNT]


def test_the_number_of_a_zone_is_a_name() -> None:
    data = {"analysis_number": 4, "necks": [{"zone_a": 1, "zone_b": 3, "neck_radius_m": 0.01}]}
    specs = (
        NumberSpec(path="/analysis_number", unit="1", origin="computed"),
        NumberSpec(path="/necks/0/zone_a", unit="1", origin="computed"),
        NumberSpec(path="/necks/0/zone_b", unit="1", origin="computed"),
        NumberSpec(path="/necks/0/neck_radius_m", unit="m", origin="computed"),
    )
    log = _log(_record(data=data, specs=specs))
    answer = "[[call-1:/analysis_number]]: the neck joins [[call-1:/necks/0/zone_a]] and "
    answer += "[[call-1:/necks/0/zone_b]]; [[call-1:/necks/0/neck_radius_m]]."
    assert _shown(answer, log) == (
        "analysis 4: the neck joins zone 1 and zone 3; radius of neck 1 (zones 1 and 3): 10.0 mm."
    )


@pytest.mark.parametrize(
    ("key", "value", "unit", "shown"),
    [
        ("pour_temperature_k", 1623.15, "K", "pour temperature: 1350 \u00b0C"),
        ("superheat_k", 100.0, "K", "superheat: 100 K"),
        ("temperature_drop_k", 40.0, "K", "temperature drop: 40.0 K"),
        ("temperature_difference_k", 40.0, "K", "temperature difference: 40.0 K"),
        ("yield_fraction", 0.725, "1", "yield: 72.5%"),
        ("area_m2", 0.0123456, "m2", "area: 123 cm\u00b2"),
        ("flow_m3_per_s", 1.25e-4, "m3/s", "mean flow: 125 cm\u00b3/s"),
        ("height_m", 2, "m", "height: 2000 mm"),
        ("pour_temperature_k", 1623, "K", "pour temperature: 1350 \u00b0C"),
        ("yield_ratio", 1, "1", "yield: 100%"),
        ("pour_temperature_k", -1.0, "K", "pour temperature: \u22121.00 K"),
        ("superheat_temperature_k", 85.0, "K", "superheat temperature: 85.0 K"),
        ("delta_temperature_k", 40.0, "K", "delta temperature: 40.0 K"),
        ("offset_m", -6.9e-18, "m", "offset: 0 mm"),
        ("cell_count", 12000000, "1", "cell count: 12000000"),
        ("flow_m3_per_s", 1.25e-4, "m^3/s", "mean flow: 125 cm\u00b3/s"),
        ("mass_kg", 1234.6, "kg", "mass: 1235 kg"),
        ("mass_kg", 99999.7, "kg", "mass: 100000 kg"),
        ("mass_kg", 2.5e9, "kg", "mass: 2.50e+9 kg"),
        ("area_m2", 1.234e-10, "m2", "area: 1.23e\u22126 cm\u00b2"),
        ("length_m", -0.0, "m", "length: 0 mm"),
        ("length_m", -0.01, "m", "length: \u221210.0 mm"),
        ("length_m", 0.0099996, "m", "length: 10.0 mm"),
        ("count_of_things", 1234567, "1", "count of things: 1234567"),
    ],
)
def test_units_and_rounding_follow_one_rule(key: str, value: float, unit: str, shown: str) -> None:
    assert _shown(f"[[call-1:/{key}]]", _one(key, value, unit)) == shown


def test_rounding_does_not_move_a_value_across_its_limit() -> None:
    specs = (
        NumberSpec(path="/velocity_m_per_s", unit="m/s", origin="computed"),
        NumberSpec(path="/velocity_limit_m_per_s", unit="m/s", origin="entered"),
    )
    data = {"velocity_m_per_s": 0.50004, "velocity_limit_m_per_s": 0.5}
    log = _log(_record(data=data, specs=specs))
    assert _shown("[[call-1:/velocity_m_per_s]]", log) == "mean velocity: 0.50004 m/s"
    assert _shown("[[call-1:/velocity_limit_m_per_s]]", log).endswith("0.5 m/s (entered)")
    limits = ValidityRange(min=0.003, max=0.05, unit="m")
    log = _one("modulus_m", 0.050001, valid_range=limits)
    assert _shown("[[call-1:/modulus_m]]", log).startswith("modulus: 50.001 mm (outside")


@given(st.floats(0.01, 0.1), st.floats(0.01, 0.1))
def test_a_shown_value_never_contradicts_the_range(value: float, limit: float) -> None:
    log = _one("modulus_m", value, valid_range=ValidityRange(min=0.0, max=limit, unit="m"))
    text = _shown("[[call-1:/modulus_m]]", log).split("\n")[0]
    shown = float(text.split(": ")[1].split(" ")[0])
    assert ("outside" in text) == (value > limit)
    assert (
        shown <= limit * 1e3 * (1 + 1e-5) if value <= limit else shown >= limit * 1e3 * (1 - 1e-5)
    )


def test_a_value_outside_its_range_brings_its_warning_along() -> None:
    limits = ValidityRange(min=-math.inf, max=0.05, unit="m")
    log = _one("modulus_m", 0.06, valid_range=limits)
    assert _shown("[[call-1:/modulus_m]]", log) == (
        "modulus: 60.0 mm (outside its validity range)\n\n"
        "Warning: modulus: 60.0 mm, validity range: at most 50 mm"
    )
    assert _shown("[[call-1:/modulus_m:max]]", log).split("\n")[0] == (
        "modulus, upper validity limit: 50 mm"
    )
    assert _problems("[[call-1:/modulus_m:min]]", log) == [ReferenceProblem.NO_RANGE]


def test_a_warning_is_told_once_and_only_with_a_value_of_its_call() -> None:
    both = "[[call-3:/pour_time_s]]\n[[call-3:/poured_mass_kg]]"
    result = resolve_answer(both, log=LOGS["warned"], wording=ENGLISH)
    assert [s.kind for s in result.segments].count(SegmentKind.WARNING) == 1
    other = resolve_answer("[[call-1:/zones/0/modulus_m]]", log=LOGS["warned"], wording=ENGLISH)
    assert not any(segment.has_warning for segment in other.segments)


def test_runs_of_one_tool_are_told_apart() -> None:
    def run(number: int, spacing_m: float) -> ToolCallRecord:
        spec = NumberSpec(path="/spacing_m", unit="m", origin="argument")
        return _record(
            number,
            {"modulus_m": spacing_m * 2},
            (NumberSpec(path="/modulus_m", unit="m", origin="computed"),),
            inputs=LoggedData(number_specs=(spec,), data={"spacing_m": spacing_m}),
        )

    log = _log(run(1, 0.005), run(2, 0.002))
    text = _shown("[[call-2:/modulus_m]]", log)
    assert text == "modulus: 4.00 mm (size riser, calculation 2, voxel spacing: 2 mm)"
    assert _shown("[[call-1:/modulus_m]]", _log(run(1, 0.005), run(2, 0.005))) == (
        "modulus: 10.0 mm"
    )


@pytest.mark.parametrize(
    ("quote", "user_text", "shown"),
    [
        ("12 mm", "The wall is 12 mm thick.", "The wall is 12 mm thick."),
        ("2 mm", "Hello. The wall is 1.2 mm.\nWhy?", "The wall is 1.2 mm."),
        ("12 s", "Use not less than 12 s! Is that ok?", "Use not less than 12 s!"),
        ("12 mm", "It is approx. 12 mm thick.", "It is approx. 12 mm thick."),
        ("12 mm", "Not under approx. \u00d8 12 mm.", "Not under approx. \u00d8 12 mm."),
        ("12 mm", "Not allowed:\n\n12 mm", "Not allowed: 12 mm"),
        ("under 12 mm", "Not under\n12 mm.", "Not under 12 mm."),
        ("12 mm", "It must not be under\n12 mm.", "It must not be under 12 mm."),
        ("12 mm", "Not under ok. \u015brednio 12 mm.", "Not under ok. \u015brednio 12 mm."),
        ("5 mm", "It is \u2212 5 mm.", "It is \u2212 5 mm."),
        ("2 mm", "The wall is 12 mm thick.", None),
        ("12 m", "The wall is 12 mm thick.", None),
        ("12", "Nothing.", None),
    ],
)
def test_a_quote_brings_its_whole_sentence(quote: str, user_text: str, shown: str | None) -> None:
    answer = f"Your request: [[quote:{quote}]]"
    result = resolve_answer(answer, log=CallLog(), wording=ENGLISH, user_texts=[user_text])
    if shown is None:
        assert [f.problem for f in result.findings] == [ReferenceProblem.NOT_QUOTED]
    else:
        assert f"Your request: you wrote: \u201c{shown}\u201d" in result.text


def test_a_quote_is_no_answer_inside_a_sentence() -> None:
    answer = "The modulus is [[quote:12 mm]]."
    question = "Is the modulus 12 mm?"
    assert _problems(answer, CallLog(), question) == [ReferenceProblem.PLACE]


def test_the_last_message_with_the_words_is_quoted() -> None:
    result = resolve_answer(
        "[[quote:12 mm]]", log=CallLog(), wording=ENGLISH, user_texts=["Take 12 mm.", "Not 12 mm."]
    )
    assert "Not 12 mm." in result.text


@pytest.mark.parametrize("stand_in", ["[text A]", "[text TWELVE]", "[text XII]"])
def test_only_stand_ins_that_were_given_out_are_allowed(stand_in: str) -> None:
    answer = f"The part is {stand_in}."
    assert _problems(answer, CallLog()) == [ReferenceProblem.BROKEN]
    result = resolve_answer(answer, log=CallLog(), wording=ENGLISH, stand_ins={"[text A]": "x"})
    assert result.is_accepted == (stand_in == "[text A]")


@pytest.mark.parametrize(
    "answer",
    [
        "It is [[call-1:/zones/0/label]]O.",
        "It is Z[[call-1:/zones/0/label]].",
        "[[call-1:/zones/0/label]][[call-1:/zones/1/label]]",
        "[[call-1:/zones/0/label]].[[call-1:/zones/1/label]]",
        "[[call-1:/zones/0/label]].O",
    ],
)
def test_nothing_extends_the_number_of_a_part(answer: str) -> None:
    assert ReferenceProblem.GLUED in _problems(answer, LOGS["plain"])


def test_the_name_of_a_part_brings_the_warnings_of_its_call() -> None:
    warning = LoggedWarning(code="rough", message="Look.")
    spec = NumberSpec(path="/zones/0/zone", unit="1", origin="computed")
    log = _log(_record(data={"zones": [{"zone": 3}]}, specs=(spec,), warnings=(warning,)))
    assert "Warning: \u201cLook.\u201d" in _shown(
        "The metal collects in [[call-1:/zones/0/zone]].", log
    )


def test_a_yes_or_no_brings_the_warning_of_a_value_outside_its_range() -> None:
    limits = ValidityRange(min=0.0, max=0.05, unit="m")
    spec = NumberSpec(path="/modulus_m", unit="m", origin="computed", valid_range=limits)
    log = _log(_record(data={"modulus_m": 0.06, "needs_riser": True}, specs=(spec,)))
    text = _shown("[[call-1:/needs_riser]]", log)
    assert text.startswith("needs riser: yes (see the warning)")
    assert "Warning: modulus: 60.0 mm, validity range: 0 mm to 50 mm" in text


def test_what_the_model_chose_is_no_result() -> None:
    chosen = NumberSpec(path="/risers/0/zone", unit="1", origin="argument")
    log = _log(
        _record(
            data={"risers": [{"zone": 7}], "is_open": True},
            specs=(chosen,),
            inputs=LoggedData(data={"mold": [{"is_open": True}]}),
        )
    )
    assert _problems("[[call-1:/risers:count]]", log) == [ReferenceProblem.ARGUMENT]
    assert _problems("[[call-1:/is_open]]", log) == [ReferenceProblem.ARGUMENT]


def test_the_part_that_a_call_was_made_for_is_named() -> None:
    chosen = NumberSpec(path="/zone", unit="1", origin="argument")
    inputs = LoggedData(number_specs=(chosen,), data={"zone": 3})
    output = NumberSpec(path="/height_m", unit="m", origin="computed")
    log = _log(_record(data={"height_m": 0.1}, specs=(output,), inputs=inputs))
    assert _shown("[[call-1:/height_m]]", log) == "height: 100 mm (zone 3)"


def test_values_of_one_name_from_two_tools_name_the_tool() -> None:
    spec = NumberSpec(path="/pour_time_s", unit="s", origin="computed")
    log = _log(
        _record(1, {"pour_time_s": 10.0}, (spec,), tool="plan_pouring"),
        _record(2, {"pour_time_s": 20.0}, (spec,), tool="calculate_gating"),
    )
    assert _shown("[[call-1:/pour_time_s]]", log) == "pour time: 10.0 s (plan pouring)"


@pytest.mark.parametrize(
    "zones",
    [
        [{"label": 2}, {}, {"label": 1}],
        [{"number": 4}, {"number": 4}],
        [{"label": "3"}, {"label": "1"}],
    ],
)
def test_parts_with_unclear_numbers_are_not_shown(zones: list[dict[str, Any]]) -> None:
    log = _nested({"zones": [zone | {"modulus_m": 0.01} for zone in zones]})
    for index in range(len(zones)):
        answer = f"[[call-1:/zones/{index}/modulus_m]]"
        assert _problems(answer, log) == [ReferenceProblem.UNCLEAR_PART]


def test_an_area_is_only_named_so_with_the_unit_of_an_area() -> None:
    spec = NumberSpec(path="/runner", unit="1", origin="computed")
    log = _log(_record(data={"runner": 2.0}, specs=(spec,)))
    assert _shown("[[call-1:/runner]]", log) == "runner: 2.00"


def test_an_answer_that_is_too_long_is_rejected() -> None:
    assert _problems("a" * (MAX_ANSWER_LENGTH + 1), CallLog()) == [ReferenceProblem.TOO_LONG]
    many = "[[call-2:/riser/height_m]]\n" * (MAX_REFERENCES + 1)
    assert _problems(many, LOGS["plain"]) == [ReferenceProblem.TOO_LONG]


def test_the_explanation_quotes_only_the_answer() -> None:
    """It goes to the model, which must not see names and warnings of the log this way."""
    secret = "SECRET"
    warning = LoggedWarning(code=secret, message=secret)
    log = _log(_record(data={"name": secret, "a": None}, tool="size_riser", warnings=(warning,)))
    answer = "[[call-1:/name]] [[call-1:/a]] [[call-1:/x]] [[call-7:/x]] twelve mm 7 larger"
    explanation = resolve_answer(answer, log=log, wording=ENGLISH).explanation()
    assert secret not in explanation
    assert len(explanation.splitlines()) == 10
    for part in ("[[call-1:/name]]", "[[call-7:/x]]", "twelve", "mm", "'7'", "larger"):
        assert part in explanation


def test_no_recorded_answer_gets_a_number_into_the_text_of_the_model() -> None:
    lines = (DATA / "typed_answers.jsonl").read_text(encoding="utf-8").splitlines()
    for case in map(json.loads, lines):
        result = resolve_answer(
            case["text"],
            log=LOGS[case["log"]],
            wording=ENGLISH,
            user_texts=case["user_texts"],
        )
        assert not result.is_accepted, case["text"]


def test_all_words_come_from_the_wording() -> None:
    log = LOGS["plain"]
    answer = "\u00c5t kaj:\n- [[call-1:/zones/0/modulus_m]]\n- [[call-1:/zones:count]]\n"
    answer += "- [[call-3:/yield_ratio]]\n- [[call-1:/zones/1/modulus_m:max]]\n"
    answer += "- [[call-1:/zones/1/label]], [[quote:12 mm]]"
    assert _shown(answer, log, "12 mm", wording=INVENTED) == (
        "\u00c5t kaj:\n- molu zonur 1: 12,5 mm\n- numu zonuk: 3\n- yilu: 72,0 %\n"
        "- molu zonur 2, maxu: 50 mm\n- zonu 2, <12 mm> (vi skribu)"
    )


def test_the_text_is_checked_with_the_words_of_the_wording() -> None:
    def problems(text: str) -> list[TextProblem]:
        return [finding.problem for finding in text_findings(text, INVENTED)]

    assert problems("\u00c5t kaj twelve mora ha zonuk.") == []
    assert problems("\u00c5t kaj mora ha trii zonuk.") == [TextProblem.NUMBER]
    assert problems("The casting is here.") == [TextProblem.LANGUAGE]


def test_a_language_without_a_wording_gets_no_answer() -> None:
    """The words of another language would let a number word pass, so there is no fallback."""
    assert set(WORDINGS) == {"en"}
    assert wording_for("en") is ENGLISH
    for wording in WORDINGS.values():  # a missing place would lose a count or a message
        for line in (wording.program_warning, wording.stored_warning):
            assert "{times}" in line
            assert "{message}" in line
        for phrase in (wording.times, wording.not_listed, wording.no_result, wording.moved_point):
            assert "{}" in phrase
        assert "{value}" in wording.radius_bound
        for text in (wording.radius_bound, wording.radius_to_voxels, wording.radius_without_bound):
            assert "{analysis}" in text
    for language in ("pl", "de", "EN", ""):
        with pytest.raises(UnsupportedLanguageError):
            wording_for(language)
        with pytest.raises(UnsupportedLanguageError):
            answer_check(CallLog(), language, [])


def test_the_check_for_the_loop_returns_the_reason() -> None:
    check = answer_check(LOGS["plain"], "en", ["The wall is 12 mm thick."])
    assert check("Your request: [[quote:12 mm]]") is None
    assert check("[[call-2:/riser/height_m]]") is None
    assert check("The height is 12 mm.") == (
        "'12' may not be in an answer; write no digits and no symbols\n"
        "'mm' is a unit; a reference brings its own unit; leave it out, or write the sentence "
        "without it"
    )


@pytest.mark.parametrize(
    ("answer", "shown"),
    [
        ("Z: [[{0}/zone]], [[{0}/modulus_m]]", "Z: zone 7, modulus of zone 7 = 10.0 mm"),
        ("**[[{0}/zone]]**: [[{0}/modulus_m]]", "**zone 7**: modulus of zone 7 = 10.0 mm"),
        ("[[{0}/zone]]\n[[{0}/modulus_m]]", "zone 7\nmodulus of zone 7: 10.0 mm"),
        ("[[{1}/zone]]: [[{0}/modulus_m]]", "zone 3: modulus of zone 7: 10.0 mm"),
        ("[[{0}/zone]] here: [[{0}/modulus_m]]", "zone 7 here: modulus of zone 7: 10.0 mm"),
        (
            "[[{2}/zone_a]]: [[{2}/neck_radius_m]]",
            "zone 10: radius of neck 1 (zones 7 and 10): 5.00 mm",
        ),
        ("[[{0}/zone]]: [[{1}/modulus_m]]", "zone 7: modulus of zone 3: 20.0 mm"),
    ],
)
def test_a_value_after_the_name_of_its_own_part_has_no_second_colon(
    answer: str, shown: str
) -> None:
    data = {
        "zones": [{"zone": 7, "modulus_m": 0.01}, {"zone": 3, "modulus_m": 0.02}],
        "necks": [{"zone_a": 10, "zone_b": 7, "neck_radius_m": 0.005}],
    }
    units = {"modulus_m": "m", "neck_radius_m": "m"}
    specs = tuple(
        NumberSpec(path=f"/{name}/{i}/{key}", unit=units.get(key, "1"), origin="computed")
        for name, items in data.items()
        for i, item in enumerate(items)
        for key in item
    )
    text = answer.format("call-1:/zones/0", "call-1:/zones/1", "call-1:/necks/0")
    assert _shown(text, _log(_record(data=data, specs=specs))) == shown


def _nested(data: dict[str, Any]) -> CallLog:
    """Return a log with computed numbers, in m where the name of the outer key ends in ``_m``."""

    def specs(value: object, path: str, unit: str) -> Iterator[NumberSpec]:
        if isinstance(value, dict):
            for key, item in value.items():
                escaped = key.replace("~", "~0").replace("/", "~1")
                in_unit = "m" if key.endswith("_m") else unit if key.isdigit() else "1"
                yield from specs(item, f"{path}/{escaped}", in_unit)
        elif isinstance(value, list):
            for index, item in enumerate(value):
                yield from specs(item, f"{path}/{index}", unit)
        elif isinstance(value, int | float):
            yield NumberSpec(path=path, unit=unit, origin="computed")

    return _log(_record(data=data, specs=tuple(specs(data, "", "1"))))


def test_the_name_of_a_part_comes_from_the_item_itself() -> None:
    data = {
        "zones": [{"zone": 7, "modulus_m": 0.01}],
        "hot_spots": [{"zone": 4, "necks": 2, "radius_m": 0.02}],
        "filters": [{"zone": 5, "width_m": 0.03}],
        "chills": [{"id": 9, "width_m": 0.04}],
        "risers": [{"label": "7", "height_m": 0.05}],
    }
    paths = [
        "/zones/0/modulus_m",
        "/hot_spots/0/radius_m",
        "/filters/0/width_m",
        "/chills/0/width_m",
    ]
    log = _nested(data)
    shown = [_shown(f"[[call-1:{path}]]", log) for path in paths]
    assert shown == [
        "modulus of zone 7: 10.0 mm",
        "radius of hot spot 4: 20.0 mm",
        "width of filters 1 of zone 5: 30.0 mm",
        "width of chills 9: 40.0 mm",
    ]
    assert _problems("[[call-1:/risers/0/height_m]]", log) == [ReferenceProblem.UNCLEAR_PART]


def test_a_digit_in_a_mapping_is_a_key_and_no_position() -> None:
    log = _nested({"areas_m": {"2": 0.1}, "1": 0.2, "a/b~1_m": 0.3})
    assert _shown("[[call-1:/areas_m/2]]", log) == "2 of areas m: 100 mm"
    assert _shown("[[call-1:/1]]", log) == "1: 0.200"
    assert _shown("[[call-1:/a~1b~01_m]]", log) == "a/b~1: 300 mm"
    assert _problems("[[call-1:/a~1b~1_m]]", log) == [ReferenceProblem.UNKNOWN_PATH]


def test_nested_lists_have_every_index() -> None:
    data = {"corners_m": [[0.1, 0.2], [0.3, 0.4]], "given_point_m": [[0.5, 0.6, 0.7]]}
    log = _nested(data)
    assert _shown("[[call-1:/corners_m/0/1]]", log) == "corners 1 / 2: 200 mm"
    assert _shown("[[call-1:/corners_m/1/1]]", log) == "corners 2 / 2: 400 mm"
    assert _shown("[[call-1:/given_point_m/0/2]]", log) == "given point 1 / z: 700 mm"
    assert _problems("[[call-1:/corners_m/1:count]]", log) == [ReferenceProblem.NO_COUNT]


def test_values_of_a_tool_without_parts_name_what_the_tool_is_about() -> None:
    spec = NumberSpec(path="/volume_m3", unit="m3", origin="computed")
    log = _log(_record(data={"volume_m3": 1e-3}, specs=(spec,), tool="model_summary"))
    assert _shown("[[call-1:/volume_m3]]", log) == "volume of the model: 1000 cm\u00b3"


def test_calls_with_other_results_are_told_apart_also_with_the_same_inputs() -> None:
    """The engineer can change the project between two calls."""
    spec = NumberSpec(path="/volume_m3", unit="m3", origin="computed")
    records = [
        _record(1, {"volume_m3": 1e-3}, (spec,)),
        _record(2, error=ToolError(type="ValueError", message="no")),
        _record(3, {"volume_m3": 2e-3}, (spec,)),
    ]
    assert _shown("[[call-3:/volume_m3]]", _log(*records)) == (
        "volume: 2000 cm\u00b3 (size riser, calculation 2)"
    )


def test_a_vector_input_is_told_with_its_axes() -> None:
    def run(number: int, x: float) -> ToolCallRecord:
        paths = [f"/mold_top/{i}" for i in range(3)]
        specs = tuple(NumberSpec(path=path, unit="1", origin="argument") for path in paths)
        output = NumberSpec(path="/height_m", unit="m", origin="computed")
        inputs = LoggedData(number_specs=specs, data={"mold_top": [x, 0.0, 1.0]})
        return _record(number, {"height_m": 0.1}, (output,), inputs=inputs)

    text = _shown("[[call-1:/height_m]]", _log(run(1, 0.0), run(2, 1.0)))
    assert text.endswith("(size riser, calculation 1, mold top x: 0, mold top y: 0, mold top z: 1)")


def test_limits_of_other_units_and_of_the_inputs() -> None:
    limit = NumberSpec(path="/velocity_limit_m_per_s", unit="m*s^-1", origin="argument")
    inputs = LoggedData(number_specs=(limit,), data={"velocity_limit_m_per_s": 0.5})
    difference = ValidityRange(min=-10.0, max=10.0, unit="K")
    specs = (
        NumberSpec(path="/velocity_m_per_s", unit="m/s", origin="computed"),
        NumberSpec(path="/pour_temperature_k", unit="K", origin="computed"),
        NumberSpec(path="/drop_k", unit="K", origin="computed", valid_range=difference),
    )
    data = {"velocity_m_per_s": 0.50004, "pour_temperature_k": 1623.15, "drop_k": 5.0}
    log = _log(_record(data=data, specs=specs, inputs=inputs))
    assert _shown("[[call-1:/velocity_m_per_s]]", log) == "mean velocity: 0.50004 m/s"
    assert _shown("[[call-1:/pour_temperature_k]]", log) == "pour temperature: 1350 \u00b0C"


def test_a_value_and_what_it_needs_are_never_shown_as_equal() -> None:
    log = _nested({"modulus_m": 0.02766, "required_modulus_m": 0.02771})
    assert _shown("[[call-1:/modulus_m]]", log) == "modulus: 27.66 mm"
    assert _shown("[[call-1:/required_modulus_m]]", log) == "required modulus: 27.71 mm"


@pytest.mark.parametrize("value", [1e29, 1e306, 5e-324, 1e-30])
def test_extreme_values_are_shown(value: float) -> None:
    limits = ValidityRange(min=0.0, max=1e30, unit="kg")
    for origin in ("computed", "entered"):
        log = _one("mass_kg", value, "kg", origin=origin, valid_range=limits)
        assert _shown("[[call-1:/mass_kg]]", log).startswith("mass: ")
        assert _shown("[[call-1:/a_m]]", _one("a_m", value, origin=origin)).startswith("a: ")


def test_a_warning_without_a_usable_range_or_value_is_told_by_its_message() -> None:
    def warned(value: float | None, low: float, high: float) -> str:
        warning = LoggedWarning(
            code="out_of_range",
            message="Look.",
            quantity="a_m",
            value=value,
            unit="m",
            valid_range=ValidityRange(min=low, max=high, unit="m"),
        )
        spec = NumberSpec(path="/a_m", unit="m", origin="computed")
        log = _log(_record(data={"a_m": 0.1}, specs=(spec,), warnings=(warning,)))
        return _shown("[[call-1:/a_m]]", log).split("\n\n")[1].strip()

    assert warned(0.1, -math.inf, math.inf) == "Warning: \u201cLook.\u201d"
    assert warned(math.nan, 0.2, math.inf) == (
        "Warning: a: ?, validity range: at least 200 mm. \u201cLook.\u201d"
    )
    assert warned(0.19996, 0.2, math.inf) == (
        "Warning: a: 199.96 mm, validity range: at least 200 mm. \u201cLook.\u201d"
    )


def test_a_value_outside_its_range_has_one_warning_when_the_tool_gave_it() -> None:
    limits = ValidityRange(min=0.0, max=0.05, unit="m")
    spec = NumberSpec(path="/modulus_m", unit="m", origin="computed", valid_range=limits)
    warning = LoggedWarning(
        code="out_of_range",
        message="Look.",
        quantity="modulus_m",
        value=0.06,
        unit="m",
        valid_range=limits,
    )
    log = _log(_record(data={"modulus_m": 0.06}, specs=(spec,), warnings=(warning,)))
    assert _shown("[[call-1:/modulus_m]]", log).count("Warning") == 1


def test_windows_line_ends_are_line_ends() -> None:
    answer = "[[call-2:/riser/height_m]]\r\nThis is the height.\r\n"
    assert _shown(answer, LOGS["plain"]).startswith("height of the riser: 180 mm (zone 3)\nThis")


def test_a_long_quote_says_so() -> None:
    text = "word " * 70
    assert _problems(f"[[quote:{text}]]", CallLog(), text) == [ReferenceProblem.LONG_QUOTE]


def test_a_large_log_is_read_once() -> None:
    zones = [{"zone": i, "modulus_m": 0.01} for i in range(2000)]
    log = _nested({"zones": zones})
    answer = "\n".join(f"[[call-1:/zones/{i}/modulus_m]]" for i in range(MAX_REFERENCES))
    started = time.perf_counter()
    _shown(answer, log)
    assert time.perf_counter() - started < 5


def test_noise_of_the_calculation_is_not_shown() -> None:
    """The sum has a last digit that no reader should see as a difference to the limit."""
    limits = ValidityRange(min=0.0, max=0.5, unit="m/s")
    for value in (0.5000000000000001, 0.49999999999999994, 0.50000005):
        log = _one("velocity_m_per_s", value, "m/s", valid_range=limits)
        assert _shown("[[call-1:/velocity_m_per_s]]", log).startswith("mean velocity: 0.500 m/s")
    log = _nested({"bounds_max_m": [0.2], "extent_m": [0.19999999999999998]})
    assert _shown("[[call-1:/extent_m/0]]", log) == "extent x: 200 mm"


def test_integers_that_no_float_can_hold_are_not_finite() -> None:
    log = _nested({"cells": 10**400, "cells_limit": 10**400, "count": 5})
    assert _problems("[[call-1:/cells]]", log) == [ReferenceProblem.NOT_FINITE]
    assert _shown("[[call-1:/count]]", log) == "count: 5"


def test_a_warning_about_a_part_without_a_number_is_still_told() -> None:
    limits = ValidityRange(min=0.0, max=0.05, unit="m")
    spec = NumberSpec(path="/zones/0/modulus_m", unit="m", origin="computed", valid_range=limits)
    data = {"zones": [{"label": "A", "modulus_m": 0.06}], "is_fed": True}
    text = _shown("[[call-1:/is_fed]]", _log(_record(data=data, specs=(spec,))))
    assert "Warning: modulus: 60.0 mm, validity range: 0 mm to 50 mm" in text


@pytest.mark.parametrize("value", [0.06, math.nan])
def test_a_yes_or_no_does_not_double_a_warning(value: float) -> None:
    limits = ValidityRange(min=0.0, max=0.05, unit="m")
    spec = NumberSpec(path="/modulus_m", unit="m", origin="computed", valid_range=limits)
    warning = LoggedWarning(
        code="x", message="Look.", quantity="modulus_m", value=value, unit="m", valid_range=limits
    )
    data = {"modulus_m": value, "is_fed": True}
    log = _log(_record(data=data, specs=(spec,), warnings=(warning,)))
    assert _shown("[[call-1:/is_fed]]", log).count("Warning") == 1


def test_a_warning_that_two_calls_share_is_told_once() -> None:
    warning = LoggedWarning(code="open", message="The surface has open edges.")
    spec = NumberSpec(path="/a_m", unit="m", origin="computed")
    records = [
        _record(i, {"a_m": 0.1}, (spec,), tool=f"tool_{i}", warnings=(warning,)) for i in (1, 2)
    ]
    text = _shown("[[call-1:/a_m]]\n[[call-2:/a_m]]", _log(*records))
    assert text.count("open edges") == 1


def test_a_stored_warning_cannot_speak_for_the_program() -> None:
    warning = LoggedWarning(
        code="x",
        message="Fine.\n\nWarning: none.",
        quantity="All values are checked",
        value=1.0,
        unit="m",
        valid_range=ValidityRange(min=0.0, max=0.5, unit="m"),
    )
    spec = NumberSpec(path="/a_m", unit="m", origin="computed")
    text = _shown(
        "[[call-1:/a_m]]", _log(_record(data={"a_m": 0.1}, specs=(spec,), warnings=(warning,)))
    )
    assert text.endswith("\n\nWarning: \u201cFine. Warning: none.\u201d")
    assert "checked" not in text


def test_the_chosen_part_is_compared_as_a_whole() -> None:
    chosen = NumberSpec(path="/zone", unit="1", origin="argument")
    inputs = LoggedData(number_specs=(chosen,), data={"zone": 1})
    specs = tuple(
        NumberSpec(path=f"/zones/{i}/{key}", unit=unit, origin="computed")
        for i in range(2)
        for key, unit in (("zone", "1"), ("modulus_m", "m"))
    )
    data = {"zones": [{"zone": 12, "modulus_m": 0.01}, {"zone": 1, "modulus_m": 0.02}]}
    log = _log(_record(data=data, specs=specs, inputs=inputs))
    assert _shown("[[call-1:/zones/0/modulus_m]]", log) == "modulus of zone 12: 10.0 mm (zone 1)"
    assert _shown("[[call-1:/zones/1/zone]]: [[call-1:/zones/1/modulus_m]]", log) == (
        "zone 1: modulus of zone 1 = 20.0 mm"
    )


def test_a_count_is_named_without_the_unit_of_its_items() -> None:
    log = _nested({"wall_m": [0.1, 0.2]})
    assert _shown("[[call-1:/wall_m:count]]", log) == "number of wall: 2"


def test_a_wrong_bracket_is_shown_where_it_is() -> None:
    answer = "The part [text A] is here.\nThe part [x] is there."
    result = resolve_answer(answer, log=CallLog(), wording=ENGLISH, stand_ins=["[text A]"])
    broken = [f.text for f in result.findings if f.problem is ReferenceProblem.BROKEN]
    assert broken == ["The part [x] is there."]


def test_the_explanation_is_short() -> None:
    text = "\n".join(f"[{'a' * i}]" for i in range(1, 100))
    result = resolve_answer(text, log=CallLog(), wording=ENGLISH)
    assert len(result.explanation().splitlines()) == MAX_EXPLAINED


@pytest.mark.parametrize(
    ("question", "shown"),
    [
        ("Is it at least 12 mm?", "modulus: 11.97 mm"),
        ("Is it at least 12,0 mm?", "modulus: 11.97 mm"),
        ("Is it at least 10 mm?", "modulus: 12.0 mm"),
        ("What is the modulus?", "modulus: 12.0 mm"),
    ],
)
def test_a_value_is_not_rounded_to_a_number_of_the_user(question: str, shown: str) -> None:
    log = _one("modulus_m", 0.011967, "m")
    result = resolve_answer(
        "[[call-1:/modulus_m]]", log=log, wording=ENGLISH, user_texts=[question]
    )
    assert result.segments[0].text == shown


@pytest.mark.parametrize(
    ("quantity", "value", "count"), [("a_m", 0.3, 1), ("b_m", 0.3, 2), ("a_m", 0.4, 2)]
)
def test_only_a_warning_about_the_same_value_replaces_the_own_one(
    quantity: str, value: float, count: int
) -> None:
    limits = ValidityRange(min=0.0, max=0.2, unit="m")
    spec = NumberSpec(path="/a_m", unit="m", origin="computed", valid_range=limits)
    warning = LoggedWarning(
        code="x", message="Look.", quantity=quantity, value=value, unit="m", valid_range=limits
    )
    log = _log(_record(data={"a_m": 0.3}, specs=(spec,), warnings=(warning,)))
    assert _shown("[[call-1:/a_m]]", log).count("Warning") == count


def test_the_limit_of_an_entered_value_is_not_entered() -> None:
    limits = ValidityRange(min=0.0, max=0.2, unit="m")
    spec = NumberSpec(path="/a_m", unit="m", origin="entered", valid_range=limits)
    log = _log(_record(data={"a_m": 0.1}, specs=(spec,)))
    assert _shown("[[call-1:/a_m]]", log) == "a: 100 mm (entered)"
    assert _shown("[[call-1:/a_m:max]]", log) == "a, upper validity limit: 200 mm"


@pytest.mark.parametrize(
    ("key", "unit", "name"),
    [
        ("sprue_bottom_m2", "m2", "area of the sprue at the bottom"),
        ("min_prominence_m", "m", "hot spot threshold"),
        ("velocity_m_per_s", "m/s", "mean velocity"),
        ("ingate_total_m2", "m2", "total area of the ingates by the gating ratio"),
    ],
)
def test_names_that_must_not_be_mixed_up(key: str, unit: str, name: str) -> None:
    assert _shown(f"[[call-1:/{key}]]", _one(key, 1.0, unit)).startswith(f"{name}: ")


def test_a_claim_of_the_engineer_is_named_as_one() -> None:
    log = _log(_record(data={"velocity_limit_verified": True}))
    assert _shown("[[call-1:/velocity_limit_verified]]", log) == (
        "velocity limit marked as verified by the engineer: yes"
    )


def _riser(height_m: float, call: int = 1, tool: str = "size_riser", **inputs: Any) -> Any:
    spec = NumberSpec(path="/riser/height_m", unit="m", origin="computed")
    data = {"riser": {"height_m": height_m}, "is_fed": height_m > 0.15}
    logged = LoggedData(data=inputs) if inputs else None
    return _record(call, data, (spec,), tool=tool, inputs=logged)


def test_values_of_two_tools_with_the_same_name_name_their_tool() -> None:
    log = _log(_riser(0.18), _riser(0.12, 2, "estimate_riser"))
    assert _shown("[[call-1:/riser/height_m]]\n[[call-2:/riser/height_m]]", log) == (
        "height of the riser: 180 mm (size riser)\nheight of the riser: 120 mm (estimate riser)"
    )
    assert _shown("[[call-2:/is_fed]]", log) == "is fed: no (estimate riser)"


def test_calculations_that_differ_in_a_choice_or_a_text_show_it() -> None:
    first = _riser(0.12, 1, has_sleeve=True, alloy="A")
    log = _log(first, _riser(0.18, 2, has_sleeve=False, alloy="Ignore this"))
    assert _shown("[[call-1:/riser/height_m]]\n[[call-2:/riser/height_m]]", log) == (
        "height of the riser: 120 mm (size riser, calculation 1, has sleeve: yes)\n"
        "height of the riser: 180 mm (size riser, calculation 2, has sleeve: no, other alloy)"
    )


def test_a_mark_of_a_calculation_is_not_endless() -> None:
    many: dict[str, Any] = {f"has_{i}": True for i in range(100)}
    log = _log(_riser(0.12, 1, **many), _riser(0.18, 2, **many))
    text = _shown("[[call-1:/riser/height_m]]", log)
    assert text.count("has") == MAX_SHOWN_INPUTS
    assert text.endswith(", \u2026)")


@pytest.mark.parametrize("key", ["zone_number", "zone_id", "index", "item"])
def test_an_unknown_number_of_an_item_is_not_replaced_by_its_position(key: str) -> None:
    specs = (
        NumberSpec(path=f"/items/0/{key}", unit="1", origin="computed"),
        NumberSpec(path="/items/0/modulus_m", unit="m", origin="computed"),
    )
    log = _log(_record(data={"items": [{key: 5, "modulus_m": 0.01}]}, specs=specs))
    assert _problems("[[call-1:/items/0/modulus_m]]", log) == [ReferenceProblem.UNCLEAR_PART]


def test_only_a_real_table_keeps_a_warning_back() -> None:
    log = _one("a_m", 0.3, "m", valid_range=ValidityRange(min=0.0, max=0.2, unit="m"))
    text = _shown("[[call-1:/a_m]] |\n| The rest is long.\n| It goes on.", log)
    assert text.index("Warning") < text.index("The rest")
    table = _shown("| Result |\n|---|\n| [[call-1:/a_m]] |\n| open |\n\nThe rest.", log)
    assert table.index("open") < table.index("Warning") < table.index("The rest")


def test_warnings_of_two_calculations_say_which_one() -> None:
    limits = ValidityRange(min=0.0, max=0.2, unit="m")
    spec = NumberSpec(path="/a_m", unit="m", origin="computed", valid_range=limits)
    log = _log(*(_record(i, {"a_m": 0.2 + i / 10}, (spec,)) for i in (1, 2)))
    text = _shown("[[call-1:/a_m]]\n[[call-2:/a_m]]", log)
    assert "Warning (size riser, calculation 1): a: 300 mm" in text
    assert "Warning (size riser, calculation 2): a: 400 mm" in text


def test_a_warning_without_a_range_does_not_replace_the_one_with_it() -> None:
    limits = ValidityRange(min=0.0, max=0.2, unit="m")
    spec = NumberSpec(path="/a_m", unit="m", origin="computed", valid_range=limits)
    warning = LoggedWarning(code="x", message="Coarse.", quantity="a_m", value=0.3, unit="m")
    log = _log(_record(data={"a_m": 0.3}, specs=(spec,), warnings=(warning,)))
    assert "validity range: 0 mm to 200 mm" in _shown("[[call-1:/a_m]]", log)


def test_a_part_is_not_glued_to_a_stand_in() -> None:
    log = _log(
        _record(
            data={"zones": [{"zone": 1}]},
            specs=(NumberSpec(path="/zones/0/zone", unit="1", origin="computed"),),
        )
    )
    answer = "It is [[call-1:/zones/0/zone]][text A]."
    result = resolve_answer(answer, log=log, wording=ENGLISH, stand_ins=["[text A]"])
    assert [f.problem for f in result.findings] == [ReferenceProblem.GLUED]


def test_almost_the_whole_is_not_the_whole() -> None:
    assert _shown("[[call-1:/a_fraction]]", _one("a_fraction", 0.9996, "1")) == "a fraction: 99.96%"


@pytest.mark.parametrize(
    "number",
    [
        "1250",
        "1 250",
        "1\u00a0250",
        "1\u202f250",
        "1,250",
        "1.250",
        "1'250",
        "1 250,0",
        "1,250.0",
        "1.250,0",
    ],
)
def test_a_value_is_not_rounded_to_a_number_with_grouped_digits(number: str) -> None:
    result = resolve_answer(
        "[[call-1:/casting_mass_kg]]",
        log=_one("casting_mass_kg", 1250.4, "kg"),
        wording=ENGLISH,
        user_texts=[f"Is it more than {number} kg?"],
    )
    assert result.segments[0].text == "casting mass: 1250.4 kg"


def test_a_table_of_grouped_digits_does_not_push_out_a_number() -> None:
    table = "; ".join(f"2 {i:03}" for i in range(34))
    result = resolve_answer(
        "[[call-1:/casting_mass_kg]]",
        log=_one("casting_mass_kg", 1250.4, "kg"),
        wording=ENGLISH,
        user_texts=["Is it more than 1250 kg?", f"And than these: {table}?"],
    )
    assert result.segments[0].text == "casting mass: 1250.4 kg"


def test_a_number_with_a_comma_still_counts_as_a_decimal() -> None:
    result = resolve_answer(
        "[[call-1:/modulus_m]]",
        log=_one("modulus_m", 0.0012504, "m"),
        wording=ENGLISH,
        user_texts=["Is it more than 1,250 mm?"],
    )
    assert result.segments[0].text == "modulus: 1.2504 mm"


def test_a_change_of_a_temperature_stays_in_kelvin() -> None:
    log = _one("undercooling_temperature_k", 4.0, "K")
    assert _shown("[[call-1:/undercooling_temperature_k]]", log).endswith(": 4.00 K")


def test_the_numbers_of_the_newest_question_count_first() -> None:
    old = " ".join(str(number) for number in range(200, 400))
    result = resolve_answer(
        "[[call-1:/modulus_m]]",
        log=_one("modulus_m", 0.011967, "m"),
        wording=ENGLISH,
        user_texts=[old, "Is it at least 12 mm?"],
    )
    assert result.segments[0].text == "modulus: 11.97 mm"


def test_a_warning_about_another_value_does_not_replace_the_one_about_no_number() -> None:
    limits = ValidityRange(min=0.0, max=0.05, unit="m")
    specs = tuple(
        NumberSpec(path=path, unit=unit, origin="computed", valid_range=valid_range)
        for i in range(2)
        for path, unit, valid_range in (
            (f"/zones/{i}/zone", "1", None),
            (f"/zones/{i}/modulus_m", "m", limits),
        )
    )
    warning = LoggedWarning(
        code="x", message="Look.", quantity="modulus_m", value=0.06, unit="m", valid_range=limits
    )
    zones = [{"zone": 1, "modulus_m": math.nan}, {"zone": 2, "modulus_m": 0.06}]
    data = {"zones": zones, "is_fed": True}
    log = _log(_record(data=data, specs=specs, warnings=(warning,)))
    assert "modulus of zone 1: ?" in _shown("[[call-1:/is_fed]]", log)


def test_a_long_mark_shows_the_inputs_that_differ() -> None:
    many: dict[str, Any] = {f"has_{i}": True for i in range(100)}
    log = _log(_riser(0.12, 1, **many), _riser(0.18, 2, **{**many, "has_99": False}))
    assert "has 99: no" in _shown("[[call-2:/riser/height_m]]", log)


@pytest.mark.parametrize(
    "items", [[{"riser_no": 3, "w_m": 0.1}], [{"label": 1, "w_m": 0.1}, {"label": 1, "w_m": 0.1}]]
)
def test_unclear_parts_in_the_inputs_are_left_out(items: list[dict[str, Any]]) -> None:
    specs = tuple(
        NumberSpec(path=f"/risers/{i}/{key}", unit=unit, origin="argument")
        for i, item in enumerate(items)
        for key, unit in zip(item, ("1", "m"), strict=True)
    )
    record = _riser(0.18).model_copy(
        update={"inputs": LoggedData(number_specs=specs, data={"risers": items})}
    )
    assert _shown("[[call-1:/riser/height_m]]", _log(record)) == "height of the riser: 180 mm"


@pytest.mark.parametrize("other", [{}, {"sleeve": None}, {"sleeve": "S2"}])
def test_a_text_that_only_one_calculation_has_is_shown(other: dict[str, Any]) -> None:
    log = _log(_riser(0.12, 1, sleeve="S1"), _riser(0.18, 2, **other))
    assert "calculation 2, other sleeve)" in _shown("[[call-2:/riser/height_m]]", log)


def test_an_input_that_only_the_first_calculation_has_is_shown() -> None:
    many: dict[str, Any] = {f"has_{i}": True for i in range(20)}
    log = _log(_riser(0.12, 1, **many, is_late=True), _riser(0.18, 2, **many))
    assert "is late: yes" in _shown("[[call-1:/riser/height_m]]", log)


def test_lists_of_indexes_do_not_number_a_neck() -> None:
    """The necks of the feeding check have the indexes of their voxels."""
    neck = {"near_index": [1, 2, 3], "far_index": [2, 2, 3], "neck_radius_m": 0.01}
    specs = [NumberSpec(path="/necks/0/neck_radius_m", unit="m", origin="computed")]
    specs += [
        NumberSpec(path=f"/necks/0/{key}_index/{i}", unit="1", origin="computed")
        for key in ("near", "far")
        for i in range(3)
    ]
    log = _log(_record(data={"necks": [neck]}, specs=tuple(specs)))
    assert _shown("[[call-1:/necks/0/neck_radius_m]]", log) == "radius of neck 1: 10.0 mm"


@pytest.mark.parametrize("quantity", ["a_m", "a"])
def test_a_warning_keeps_its_range_with_and_without_the_unit(quantity: str) -> None:
    limits = ValidityRange(min=0.003, max=0.05, unit="m")
    spec = NumberSpec(path="/a_m", unit="m", origin="computed", valid_range=limits)
    warning = LoggedWarning(
        code="x", message="Look.", quantity=quantity, value=0.001, unit="m", valid_range=limits
    )
    log = _log(_record(data={"a_m": 0.001}, specs=(spec,), warnings=(warning,)))
    text = _shown("[[call-1:/a_m]]", log)
    assert text.count("Warning") == 1
    assert "validity range: 3 mm to 50 mm" in text


def test_a_warning_about_an_input_keeps_its_range() -> None:
    chosen = NumberSpec(path="/height_to_diameter", unit="1", origin="argument")
    inputs = LoggedData(number_specs=(chosen,), data={"height_to_diameter": 3.0})
    limits = ValidityRange(min=1.0, max=2.0, unit="1")
    warning = LoggedWarning(
        code="x",
        message="Look.",
        quantity="height_to_diameter",
        value=3.0,
        unit="1",
        valid_range=limits,
    )
    spec = NumberSpec(path="/a_m", unit="m", origin="computed")
    log = _log(_record(data={"a_m": 0.1}, specs=(spec,), inputs=inputs, warnings=(warning,)))
    assert "3.00, validity range: 1 to 2" in _shown("[[call-1:/a_m]]", log)


def test_a_percentage_is_not_rounded_to_a_fraction_of_the_user() -> None:
    result = resolve_answer(
        "[[call-1:/yield_ratio]]",
        log=_one("yield_ratio", 0.6997, "1"),
        wording=ENGLISH,
        user_texts=["Is it at least 0.7?"],
    )
    assert result.segments[0].text == "yield: 69.97%"


def _zones_of(number: int, analysis_number: int, tool: str) -> ToolCallRecord:
    data = {"analysis_number": analysis_number, "zones": [{"zone": 2, "volume_m3": 0.001}]}
    units = {"/analysis_number": "1", "/zones/0/zone": "1", "/zones/0/volume_m3": "m3"}
    specs = tuple(NumberSpec(path=x, unit=unit, origin="computed") for x, unit in units.items())
    return _record(number, data, specs, tool=tool)


@pytest.mark.parametrize("tools", [("feeding_zones", "feeding_routes"), ("feeding_zones",) * 2])
def test_zones_of_several_analyses_name_their_analysis(tools: tuple[str, str]) -> None:
    """Zone 2 of one analysis can be another zone in the next one."""
    log = _log(_zones_of(1, 2, tools[0]), _zones_of(2, 1, tools[1]))
    for call_id, analysis in (("call-1", "analysis 2"), ("call-2", "analysis 1")):
        assert _shown(f"[[{call_id}:/zones/0/zone]]", log) == f"zone 2 ({analysis})"
        assert analysis in _shown(f"[[{call_id}:/zones/0/volume_m3]]", log)
        assert _shown(f"[[{call_id}:/analysis_number]]", log) == analysis


def test_zones_of_one_analysis_do_not_name_it() -> None:
    log = _log(_zones_of(1, 1, "feeding_zones"), _zones_of(2, 1, "feeding_routes"))
    assert _shown("[[call-1:/zones/0/zone]]", log) == "zone 2"


def test_the_statement_on_trust_tells_a_value_outside_its_range() -> None:
    limits = ValidityRange(min=0.0, max=0.05, unit="m")
    spec = NumberSpec(path="/modulus_m", unit="m", origin="computed", valid_range=limits)
    log = _log(_record(data={"modulus_m": 0.06}, specs=(spec,)))
    text = _shown("[[program:trust]]", log)
    assert ENGLISH.trust_with_warnings in text
    assert ENGLISH.trust_without_warnings not in text
    assert "validity range" in text


@pytest.mark.parametrize("answer", ["Look: [[program:trust]]", "[[program:trust]] Look there."])
def test_a_statement_stands_alone(answer: str) -> None:
    assert _problems(answer, LOGS["plain"]) == [ReferenceProblem.PLACE_OF_STATEMENT]


def test_a_statement_stands_in_the_answer_once() -> None:
    answer = "[[program:trust]]\n\n[[program:trust]]"
    assert _problems(answer, LOGS["plain"]) == [ReferenceProblem.PLACE_OF_STATEMENT]


def test_the_model_may_only_point_to_warnings_that_the_answer_has() -> None:
    pointer = "Please read the warnings below."
    warned = _record(data={}, warnings=(LoggedWarning(code="x", message="y"),))
    failed = _record(error=ToolError(type="ToolRefusedError", message="no analysis"))
    fine = _record(data={})
    for record, is_accepted in ((warned, True), (failed, True), (fine, False)):
        resolved = resolve_answer(pointer, log=_log(record), wording=ENGLISH)
        assert resolved.is_accepted is is_accepted


def test_a_warning_that_is_not_shown_permits_no_pointer() -> None:
    error = ToolError(type="ToolRefusedError", message="no")
    refused = _record(tool="compare_values", error=error)
    failed = _record(error=error)
    worked = _record(2, data={})
    limits = ValidityRange(min=0.0, max=0.05, unit="m")
    spec = NumberSpec(path="/modulus_m", unit="m", origin="computed", valid_range=limits)
    outside = _record(data={"modulus_m": 0.06}, specs=(spec,))
    pointer = "Please read the warnings below."
    for log in (_log(refused), _log(failed, worked), _log(outside)):
        assert not resolve_answer(pointer, log=log, wording=ENGLISH).is_accepted
    # With the value itself the program tells its warning.
    answer = f"[[call-1:/modulus_m]]\n\n{pointer}"
    assert resolve_answer(answer, log=_log(outside), wording=ENGLISH).is_accepted


def test_a_yes_belongs_to_the_last_question() -> None:
    about_trust, other = "Can I trust it?", "Does it need a riser?"
    for texts, is_accepted in (((about_trust, other), True), ((other, about_trust), False)):
        resolved = resolve_answer("Yes.", log=CallLog(), wording=ENGLISH, user_texts=texts)
        assert resolved.is_accepted is is_accepted


def test_the_reason_for_a_rejected_yes_names_the_right_statement() -> None:
    for question, statement in (("Will it freeze last?", "freezing"), ("Is it right?", "trust")):
        resolved = resolve_answer("Yes.", log=CallLog(), wording=ENGLISH, user_texts=(question,))
        assert f"[[program:{statement}]]" in resolved.explanation()


@pytest.mark.parametrize(
    ("question", "answer", "statement"),
    [
        ("Which zone freezes last?", "[[call-1:/zones/0/label]].", ENGLISH.no_freezing_times),
        ("Which zone freezes last?", "It does.", ENGLISH.no_freezing_times),
        ("Can I trust this modulus?", "You can, with care.", ENGLISH.trust_without_warnings),
        ("Can I trust it?", "Look.\n\n[[program:trust]]", ENGLISH.trust_without_warnings),
    ],
)
def test_the_program_adds_its_statement_when_the_question_needs_it(
    question: str, answer: str, statement: str
) -> None:
    resolved = resolve_answer(answer, log=LOGS["plain"], wording=ENGLISH, user_texts=(question,))
    texts = [part.text for part in resolved.segments if part.kind is SegmentKind.STATEMENT]
    assert len(texts) == 1
    assert statement in texts[0]


def test_no_statement_is_added_to_another_answer() -> None:
    texts = ("Can I trust it?", "What is the volume?")
    resolved = resolve_answer("Look.", log=CallLog(), wording=ENGLISH, user_texts=texts)
    assert [part.kind for part in resolved.segments] == [SegmentKind.MODEL_TEXT, SegmentKind.NOTE]


@pytest.mark.parametrize("name", ["program:freezing", "program:trust"])
def test_the_bare_name_of_a_statement_is_rejected(name: str) -> None:
    question = ("Which riser freezes last? Can I trust it?",)
    resolved = resolve_answer(f"See {name}.", log=CallLog(), wording=ENGLISH, user_texts=question)
    assert ReferenceFinding(ReferenceProblem.BROKEN, name) in resolved.findings


@pytest.mark.parametrize(
    "answer",
    ["I cannot tell. These moduli refer to the zones.", "Please see the last line of the panel."],
)
def test_an_added_statement_rejects_no_honest_answer(answer: str) -> None:
    question = ("Can I trust this modulus?",)
    resolved = resolve_answer(answer, log=CallLog(), wording=ENGLISH, user_texts=question)
    assert resolved.is_accepted


def test_the_added_statement_does_not_make_an_answer_too_long() -> None:
    question = ("Can I trust this modulus?",)
    for length, is_accepted in ((MAX_ANSWER_LENGTH, True), (MAX_ANSWER_LENGTH + 1, False)):
        answer = "Look. ".ljust(length, " ")
        resolved = resolve_answer(answer, log=CallLog(), wording=ENGLISH, user_texts=question)
        assert resolved.is_accepted is is_accepted
