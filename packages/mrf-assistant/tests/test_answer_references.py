"""References of an answer become true phrases, or the answer is rejected.

All values are fictitious.
"""

import json
import math
import re
import tomllib
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

from mrfoundry.assistant.answer_references import (
    MAX_ANSWER_LENGTH,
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
from mrfoundry.assistant.wording import PartName, Wording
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
    from_question="vi skribu",
    run="{tool} #{number}",
    note="Notu.",
    letters="a-zA-Z\u00e5\u00c5",
    suffixes="z",
    known_words="kaj|\u00e5t",
    number_words="unu|duu|trii",
    unit_words="metru|mm",
    judging_words="pli",
    warning_words="atentu",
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


def _shown(answer: str, log: CallLog, *user_texts: str, wording: Wording = ENGLISH) -> str:
    """Return the text without the note at the end, which every answer must have."""
    result = resolve_answer(answer, log=log, wording=wording, user_texts=user_texts)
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
    shown = _shown(case["text"], log, *case.get("user_texts", ()))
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
    answer = "You wrote [[quote:80 kg]]. [[call-3:/pour_time_s]]"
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
        ("call-2:/riser:count", ReferenceProblem.NOT_SHOWABLE),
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
    assert _problems("[[call-1:/a_m]]", _one("a_m", value)) == [ReferenceProblem.NOT_SHOWABLE]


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
    assert _shown(reference, log) == "velocity above its limit of ingate 1: yes"
    assert _shown(reference, log, wording=INVENTED).endswith(": aye")
    assert _shown("[[call-1:/risers:count]]", log) == "number of risers: 0"
    assert _shown("[[call-1:/position_m/1]]", log) == "position y: 200 mm"
    assert _problems("[[call-1:/ingates/0/area_m2]]", log) == [ReferenceProblem.NOT_SHOWABLE]
    assert _problems("[[call-1:/position_m:count]]", log) == [ReferenceProblem.NOT_SHOWABLE]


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
        "analysis 4: the neck joins zone 1 and zone 3; radius of neck 1: 10.0 mm."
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
        ("flow_m3_per_s", 1.25e-4, "m3/s", "flow: 125 cm\u00b3/s"),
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
    assert _shown("[[call-1:/velocity_m_per_s]]", log) == "velocity: 0.50004 m/s"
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
    assert _shown("[[call-1:/modulus_m:max]]", log).startswith("modulus, upper validity limit: 50")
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
    assert text == "modulus: 4.00 mm (size riser, calculation 2, spacing: 2 mm)"
    assert _shown("[[call-1:/modulus_m]]", _log(run(1, 0.005), run(2, 0.005))) == (
        "modulus: 10.0 mm"
    )


@pytest.mark.parametrize(
    ("quote", "user_text", "is_quoted"),
    [
        ("12 mm", "The wall is 12 mm thick.", True),
        ("12 mm", "The wall is 12 mm.", True),
        ("2 mm", "The wall is 12 mm thick.", False),
        ("2 mm", "The wall is 1.2 mm thick.", False),
        ("2 mm", "The wall is 1,2 mm thick.", False),
        ("12", "The wall is 12.5 mm thick.", False),
        ("12 m", "The wall is 12 mm thick.", False),
        ("5 mm", "It is -5 mm.", False),
        ("002 mm", "It is 1 002 mm.", False),
        ("10", "It is 10 000 mm.", False),
        ("10", "It is 10^3 mm.", False),
        ("12 mm", "Nothing.", False),
    ],
)
def test_a_quote_is_a_whole_part_of_a_message(quote: str, user_text: str, is_quoted: bool) -> None:
    answer = f"You wrote [[quote:{quote}]] here."
    result = resolve_answer(answer, log=CallLog(), wording=ENGLISH, user_texts=[user_text])
    assert result.is_accepted == is_quoted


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
    assert len(explanation.splitlines()) == 9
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
        "- molu zonur 2, maxu: 50 mm\n- zonu 2, \u201c12 mm\u201d (vi skribu)"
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
    for language in ("pl", "de", "EN", ""):
        with pytest.raises(UnsupportedLanguageError):
            wording_for(language)
        with pytest.raises(UnsupportedLanguageError):
            answer_check(CallLog(), language, [])


def test_the_check_for_the_loop_returns_the_reason() -> None:
    check = answer_check(LOGS["plain"], "en", ["The wall is 12 mm thick."])
    assert check("You wrote [[quote:12 mm]] here.") is None
    assert check("[[call-2:/riser/height_m]]") is None
    assert check("The height is 12 mm.") == (
        "'12' is a character that an answer may not have; write no digits\n"
        "'mm' is a unit; a reference brings its own unit"
    )


@pytest.mark.parametrize(
    ("answer", "shown"),
    [
        ("Z: [[{0}/zone]], [[{0}/modulus_m]]", "Z: zone 7, modulus 10.0 mm"),
        ("**[[{0}/zone]]**: [[{0}/modulus_m]]", "**zone 7**: modulus 10.0 mm"),
        ("[[{0}/zone]]\n[[{0}/modulus_m]]", "zone 7\nmodulus of zone 7: 10.0 mm"),
        ("[[{1}/zone]]: [[{0}/modulus_m]]", "zone 3: modulus of zone 7: 10.0 mm"),
        ("[[{0}/zone]] here: [[{0}/modulus_m]]", "zone 7 here: modulus of zone 7: 10.0 mm"),
        ("[[{2}/zone_a]]: [[{2}/neck_radius_m]]", "zone 3: radius of neck 1: 5.00 mm"),
        ("[[{0}/zone]]: [[{1}/modulus_m]]", "zone 7: modulus of zone 3: 20.0 mm"),
    ],
)
def test_a_value_after_the_name_of_its_own_part_leaves_the_part_out(
    answer: str, shown: str
) -> None:
    data = {
        "zones": [{"zone": 7, "modulus_m": 0.01}, {"zone": 3, "modulus_m": 0.02}],
        "necks": [{"zone_a": 3, "zone_b": 7, "neck_radius_m": 0.005}],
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
