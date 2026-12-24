"""Tests for mrfoundry.assistant.number_validator.

The Polish texts are test data. All values are made up and have no foundry meaning.
"""

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

import pytest

from mrfoundry.assistant.call_log import (
    CallLog,
    LoggedData,
    LoggedWarning,
    NumberOrigin,
    NumberSpec,
    ToolError,
)
from mrfoundry.assistant.number_validator import AnswerCheck, Reason, Verdict, check_answer
from mrfoundry.assistant.text_numbers import AnswerLanguage
from mrfoundry.core.validity import ValidityRange

SUFFIX_UNITS = {
    "_kg_per_m3": "kg/m3",
    "_m3_per_s": "m3/s",
    "_m_per_s": "m/s",
    "_kg_per_s": "kg/s",
    "_s_per_sqrt_kg": "s/kg^0.5",
    "_m3": "m3",
    "_m2": "m2",
    "_m": "m",
    "_kg": "kg",
    "_s": "s",
    "_k": "K",
}


def unit_of(key: str) -> str:
    return next((unit for suffix, unit in SUFFIX_UNITS.items() if key.endswith(suffix)), "1")


def _specs(
    node: Any,
    path: str,
    key: str,
    ranges: Mapping[str, tuple[float, float]],
    origins: Mapping[str, NumberOrigin],
) -> list[NumberSpec]:
    if isinstance(node, Mapping):
        return [
            s for k, item in node.items() for s in _specs(item, f"{path}/{k}", k, ranges, origins)
        ]
    if isinstance(node, list | tuple):
        return [
            s
            for i, item in enumerate(node)
            for s in _specs(item, f"{path}/{i}", key, ranges, origins)
        ]
    if isinstance(node, bool) or not isinstance(node, int | float):
        return []
    unit = unit_of(key)
    limits = ranges.get(key)
    valid = None if limits is None else ValidityRange(min=limits[0], max=limits[1], unit=unit)
    return [
        NumberSpec(path=path, unit=unit, origin=origins.get(key, "computed"), valid_range=valid)
    ]


def logged(
    data: Mapping[str, Any],
    ranges: Mapping[str, tuple[float, float]] | None = None,
    origins: Mapping[str, NumberOrigin] | None = None,
) -> LoggedData:
    """Return ``data`` with the units its keys name."""
    return LoggedData(
        number_specs=tuple(_specs(data, "", "", ranges or {}, origins or {})), data=data
    )


def logged_inputs(data: Mapping[str, Any]) -> LoggedData:
    return logged(data, origins=dict.fromkeys(data, "argument"))


def make_log(
    *calls: tuple[str, Mapping[str, Any], Mapping[str, Any]],
    ranges: Mapping[str, tuple[float, float]] | None = None,
    warnings: Sequence[LoggedWarning] = (),
    origins: Mapping[str, NumberOrigin] | None = None,
) -> CallLog:
    """Return a log of ``(tool name, inputs, output)`` calls; the warnings go to the last."""
    log = CallLog()
    for index, (name, inputs, output) in enumerate(calls):
        log.append(
            tool_name=name,
            tool_version="1",
            inputs=logged_inputs(inputs),
            output=logged(output, ranges, origins),
            started_at=datetime(2026, 1, 1, tzinfo=UTC),
            duration_s=0.0,
            warnings=warnings if index == len(calls) - 1 else (),
        )
    return log


type Call = tuple[str, Mapping[str, Any], Mapping[str, Any]]

ZONES: Call = (
    "find_feeding_zones",
    {"voxel_spacing_m": 0.0021},
    {
        "part_name": "bracket M8 rev-2",
        "casting_volume_m3": 0.0123,
        "voxel_spacing_m": 0.0021,
        "zones": [
            {"label": 1, "modulus_m": 0.0123, "volume_m3": 0.0005},
            {"label": 2, "modulus_m": 0.0154, "volume_m3": 0.0009},
        ],
    },
)
RISER: Call = (
    "size_cylindrical_riser",
    {"required_modulus_m": 0.0185, "height_to_diameter": 1.5},
    {"diameter_m": 0.0925, "height_m": 0.13875, "volume_m3": 0.000932, "modulus_m": 0.0185},
)
GATING: Call = (
    "ingate_velocities",
    {},
    {
        "velocity_limit_m_per_s": 0.5,
        "ingates": [{"velocity_m_per_s": 0.504}, {"velocity_m_per_s": 0.41}],
    },
)
POUR: Call = (
    "calculate_pouring",
    {},
    {
        "pour_time_s": 150.0,
        "yield_ratio": 0.62,
        "pour_temperature_k": 1833.15,
        "superheat_k": 50.0,
        "offset_m": -0.0057,
        "available_m3": 0.0996,
        "required_m3": 0.0999,
    },
)
LOG = make_log(ZONES, RISER, GATING, POUR)
QUESTIONS = {
    "en": "Which riser does my 72 mm part in EN-GJS-500-7 need?",
    "pl": "Jaki nadlew dla odlewu 72 mm z EN-GJS-500-7?",
}


def check(answer: str, language: AnswerLanguage = "en", log: CallLog = LOG) -> AnswerCheck:
    return check_answer(answer, log=log, language=language, user_texts=[QUESTIONS[language]])


@pytest.mark.parametrize(
    "answer",
    [
        "Zone 1 has a modulus of 12.3 mm and zone 2 of 15.4 mm.",
        "The modulus of zone 2 is 1.54 cm.",
        "There are two feeding zones, with moduli of 12.3 mm in zone 1 and 15.4 mm in zone 2.",
        "Zones 1 and 2 have moduli of 12.3 and 15.4 mm, respectively.",
        "The riser has a diameter of 92.5 mm and a height of 138.75 mm.",
        "Take a riser 92.5 mm in diameter and 139 mm high.",
        "The riser volume is 932 cm\u00b3 (0.932 l).",
        "The velocity at ingate 1 is 0.504 m/s, above the limit of 0.5 m/s.",
        "The pour time is 2 min 30 s, that is 150 s.",
        "The yield is 62 % and the superheat 50 \u00b0C.",
        "Pour at a temperature of 1560 \u00b0C (1833.15 K).",
        "For your 72 mm part in EN-GJS-500-7, zone 2 needs a riser.",
        "The largest modulus is 15.4 mm.",
        "| Part | Modulus | Volume |\n|---|---|---|\n| Zone 1 | 12.3 mm | 500 cm3 |",
        "1. Zone 1: modulus 12.3 mm\n2. Zone 2: modulus 15.4 mm",
        "The part `M8` has 2 zones.",
        "The offset is \u22125.7 mm.",
        "No numbers here.",
    ],
)
def test_right_answers(answer: str) -> None:
    result = check(answer)
    assert result.is_accepted, result.explanation()


@pytest.mark.parametrize(
    "answer",
    [
        "Modu\u0142 strefy 1 wynosi 12,3 mm, a strefy 2 15,4 mm.",
        "Nadlew ma \u015brednic\u0119 92,5 mm i wysoko\u015b\u0107 139 mm.",
        "Obj\u0119to\u015b\u0107 nadlewu to 932 cm\u00b3.",
        "Czas zalewania wynosi 150 s, a uzysk 62%.",
        "S\u0105 dwie strefy.",
        "Temperatura zalewania to 1560 \u00b0C.",
    ],
)
def test_right_polish_answers(answer: str) -> None:
    result = check(answer, "pl")
    assert result.is_accepted, result.explanation()


@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        ("The modulus of zone 2 is 15.5 mm.", Reason.NO_SOURCE),
        ("The total height is 231.25 mm.", Reason.NO_SOURCE),
        ("The riser is twice as wide.", Reason.DERIVED),
        ("The modulus is 25 % higher.", Reason.DERIVED),
        ("The pour time is 150.", Reason.MISSING_UNIT),
        ("The riser diameter is 92.5 cm.", Reason.WRONG_UNIT),
        ("The voxel size was 2.1 mm.", Reason.MODEL_INPUT),
        ("The riser has H/D = 1.5.", Reason.MODEL_INPUT),
        ("The modulus of zone 2 is 2 cm.", Reason.TOO_FEW_DIGITS),
        ("The velocity at ingate 1 is 0.50 m/s.", Reason.CROSSES_LIMIT),
        ("The available volume is 0.10 m3.", Reason.CROSSES_LIMIT),
        ("The modulus of zone 2 is less than 15 mm.", Reason.WRONG_COMPARISON),
        ("The riser has a height of 92.5 mm.", Reason.WRONG_QUANTITY),
        ("The largest modulus is 12.3 mm.", Reason.WRONG_QUANTITY),
        ("The required volume is 99.6 dm3.", Reason.WRONG_QUANTITY),
        ("Zone 1 has a modulus of 15.4 mm.", Reason.WRONG_PART),
        ("The casting volume is 932 cm3.", Reason.WRONG_PART),
        ("Zone 3 needs no riser.", Reason.UNKNOWN_PART),
        ("You need 2 risers.", Reason.UNNAMED),
        ("The offset is 5.7 mm.", Reason.NO_SOURCE),
        ("The value 2 is right.", Reason.UNNAMED),
        ("Use an M12 bolt.", Reason.UNREADABLE),
        ("The modulus is 72 mm.", Reason.NO_SOURCE),
    ],
)
def test_rejected_numbers(answer: str, reason: Reason) -> None:
    result = check(answer)
    assert reason in {number.reason for number in result.rejected_numbers}, result.numbers
    assert not result.is_accepted
    assert result.explanation()


@pytest.mark.parametrize(
    "answer",
    [
        "Modu\u0142 strefy 1 wynosi 15,4 mm.",
        "Nadlew ma wysoko\u015b\u0107 92,5 mm.",
        "Obj\u0119to\u015b\u0107 odlewu to 932 cm\u00b3.",
        "S\u0105 trzy strefy.",
    ],
)
def test_wrong_polish_answers(answer: str) -> None:
    assert not check(answer, "pl").is_accepted


def test_the_place_is_in_the_original_answer() -> None:
    answer = "The modulus of zone 2 is **15.4&nbsp;mm**."
    number = check(answer).numbers[-1]
    assert answer[number.start : number.end] == number.text == "15.4&nbsp;mm"
    assert number.verdict is Verdict.SOURCED
    assert [(s.call_id, s.path) for s in number.sources] == [("call-1", "/zones/1/modulus_m")]
    assert number.name_confirmed


def test_a_number_needs_a_name() -> None:
    (number,) = check("It is 15.4 mm.").numbers
    assert number.reason is Reason.UNNAMED


def test_the_question_names_the_quantity() -> None:
    def ask(answer: str) -> bool:
        question = ["What is the modulus of zone 2?"]
        return check_answer(answer, log=LOG, language="en", user_texts=question).is_accepted

    assert ask("It is 15.4 mm.")
    assert not ask("It is 92.5 mm.")


def test_numbers_of_the_user() -> None:
    result = check("Your part of 7.2 cm is fine.")
    assert [n.verdict for n in result.numbers] == [Verdict.GIVEN_BY_USER]
    assert not check("Your part of 73 mm is fine.").is_accepted


def test_a_rounding_of_a_user_number_is_no_repetition() -> None:
    result = check_answer(
        "A length of 72 mm.", log=CallLog(), language="en", user_texts=["length 72.4 mm"]
    )
    assert not result.is_accepted


def test_an_input_the_user_gave_is_allowed() -> None:
    result = check_answer(
        "With H/D = 1.5 the diameter is 92.5 mm.",
        log=LOG,
        language="en",
        user_texts=["Size a riser with H/D = 1.5"],
    )
    assert result.is_accepted, result.explanation()


def test_a_failed_call_is_no_source() -> None:
    log = CallLog()
    log.append(
        tool_name="size_riser",
        tool_version="1",
        inputs=logged_inputs({"modulus_m": 0.0154}),
        error=ToolError(type="ValueError", message="modulus 15.4 mm"),
        started_at=LOG.records[0].started_at,
        duration_s=0.0,
    )
    assert not check("The modulus is 15.4 mm.", log=log).is_accepted


def test_a_text_in_the_log_is_no_source() -> None:
    log = make_log(("import_model", {}, {"part_name": "the modulus is 33.3 mm"}))
    assert not check("The modulus is 33.3 mm.", log=log).is_accepted


WARNING = LoggedWarning(
    code="out_of_range",
    message="margin out of range",
    quantity="margin",
    value=2.5,
    unit="1",
    valid_range=ValidityRange(min=1.0, max=2.0, unit="1"),
)


@pytest.mark.parametrize(
    ("answer", "is_accepted"),
    [
        ("The riser modulus is 18.5 mm.", False),
        ("The riser modulus is 18.5 mm. There are no warnings.", False),
        ("The riser modulus is 18.5 mm. Warning: the margin is outside its range.", True),
        ("The riser modulus is 18.5 mm. Warning: the limits of the margin are 1.0 and 2.0.", True),
        ("Nothing was calculated.", True),
    ],
)
def test_a_warning_must_be_named(answer: str, is_accepted: bool) -> None:
    log = make_log(RISER, warnings=[WARNING])
    result = check(answer, log=log)
    assert result.is_accepted is is_accepted, result.explanation()


def test_the_limit_of_a_warning_guards_the_rounding() -> None:
    warning = LoggedWarning(
        code="out_of_range",
        message="too few voxels",
        quantity="thickness_m",
        unit="m",
        valid_range=ValidityRange(min=0.004, max=1.0, unit="m"),
    )
    log = make_log(("measure", {}, {"thickness_m": 0.003996}), warnings=[warning])
    assert not check("Warning: the thickness is only 4.00 mm.", log=log).is_accepted
    assert check("Warning: the thickness is only 3.996 mm.", log=log).is_accepted


def test_the_limit_of_a_range_guards_the_rounding() -> None:
    call: Call = ("measure", {}, {"thickness_m": 0.02004})
    log = make_log(call, ranges={"thickness_m": (0.0, 0.02)})
    assert not check("The thickness is 20.0 mm.", log=log).is_accepted
    assert check("The thickness is 20.04 mm.", log=log).is_accepted


@pytest.mark.parametrize("text", ["", " ", "\n\n", "|", "| |", "5", "\ufffd", "&#48;", "zone", "-"])
def test_odd_texts_do_not_fail(text: str) -> None:
    check(text)


ENTERED_LOG = make_log(
    ("project_inputs", {}, {"pour_temperature_k": 1673.15, "casting_mass_kg": 12.5}),
    origins={"pour_temperature_k": "entered"},
)


def test_a_number_of_the_engineer_is_marked() -> None:
    result = check("The pouring temperature is 1400 \u00b0C and the mass 12.5 kg.", log=ENTERED_LOG)
    assert [n.verdict for n in result.numbers] == [Verdict.ENTERED, Verdict.SOURCED]
    assert result.is_accepted


@pytest.mark.parametrize(
    ("answer", "language"),
    [
        ("The calculated pouring temperature is 1400 \u00b0C.", "en"),
        ("Obliczona temperatura zalewania to 1400 \u00b0C.", "pl"),
    ],
)
def test_a_number_of_the_engineer_is_no_result(answer: str, language: AnswerLanguage) -> None:
    (number,) = check(answer, language, ENTERED_LOG).numbers
    assert number.reason is Reason.NOT_CALCULATED


def test_a_repeated_argument_is_no_source_under_any_name() -> None:
    log = make_log(
        ("size", {"modulus_m": 0.02}, {"target_m": 0.02}), origins={"target_m": "argument"}
    )
    (number,) = check("The modulus is 20 mm.", log=log).numbers
    assert number.reason is Reason.MODEL_INPUT


@pytest.mark.parametrize(
    ("right", "wrong"),
    [
        # A comparison, in both directions.
        ("The modulus of zone 2 is above 15 mm.", "The modulus of zone 2 is above 16 mm."),
        (
            "The velocity at ingate 2 is 0.41 m/s, below the limit of 0.5 m/s.",
            "The velocity at ingate 1 is 0.504 m/s, below the limit of 0.5 m/s.",
        ),
        # Words that tell two quantities apart.
        ("The available volume is 99.6 dm3.", "The volume is 99.6 dm3."),
        ("The required volume is 99.9 dm3.", "The available volume is 99.9 dm3."),
        ("The velocity limit is 0.5 m/s.", "The velocity is 0.5 m/s."),
        # The part named in a heading, a parent item or the sentence before.
        ("### Zone 2\n\n- Modulus: 15.4 mm", "### Zone 1\n\n- Modulus: 15.4 mm"),
        ("**Riser**\n\n- Volume: 932 cm3", "**Zone 1**\n\n- Volume: 932 cm3"),
        ("Zone 2 is last. Its modulus is 15.4 mm.", "Zone 1 is last. Its modulus is 15.4 mm."),
        # Tables: the number of the part, and the unit in the header or in a column.
        (
            "| Zone | Modulus (mm) |\n|---|---|\n| 1 | 12.3 |\n| 2 | 15.4 |",
            "| Zone | Modulus (mm) |\n|---|---|\n| 1 | 15.4 |\n| 2 | 12.3 |",
        ),
        (
            "Zone | Modulus\n---|---\nZone 1 | 12.3 mm",
            "Zone | Modulus\n---|---\nZone 1 | 15.4 mm",
        ),
        (
            "| Riser | Value | Unit |\n|---|---|---|\n| Diameter | 92.5 | mm |",
            "| Riser | Value | Unit |\n|---|---|---|\n| Diameter | 92.5 | cm |",
        ),
        # Lists in the same order.
        (
            "Zones 1 and 2 have moduli of 12.3 and 15.4 mm.",
            "Zones 1 and 2 have moduli of 15.4 and 12.3 mm.",
        ),
        (
            "The riser diameter and height are 92.5 mm and 138.75 mm.",
            "The riser height and diameter are 92.5 mm and 138.75 mm.",
        ),
        (
            "The moduli are 12.3 mm (zone 1) and 15.4 mm (zone 2).",
            "The moduli are 15.4 mm (zone 1) and 12.3 mm (zone 2).",
        ),
        # One value of several.
        ("The modulus of zone 1 is 12.3 mm.", "The modulus is 12.3 mm."),
        ("The smallest modulus is 12.3 mm.", "The average modulus is 12.3 mm."),
        # A repetition in brackets.
        (
            "A riser 92.5 mm in diameter and 139 mm high (92.5 x 139 mm).",
            "A riser 92.5 mm in diameter and 139 mm high (139 x 92.5 mm).",
        ),
        # A word that changes the meaning.
        ("The riser height is 139 mm.", "Raise the riser height by 139 mm."),
        # Digits that are none.
        ("The yield is 62 %, or 0.62.", "The yield is 62 %, or 0.62 %."),
        # A hot spot has the number of its zone.
        ("Hot spot 2 has a modulus of 15.4 mm.", "Hot spot 1 has a modulus of 15.4 mm."),
    ],
)
def test_right_and_wrong_pairs(right: str, wrong: str) -> None:
    result = check(right)
    assert result.is_accepted, result.explanation()
    assert not check(wrong).is_accepted


def test_an_unknown_word_is_named_in_the_detail() -> None:
    (number,) = check("Raise the riser height by 139 mm.").rejected_numbers
    assert number.reason is Reason.UNKNOWN_WORDS
    assert "Raise" in number.detail


@pytest.mark.parametrize(
    ("answer", "is_accepted"),
    [
        ("The mass is 30 kg.", False),
        ("The calculated casting mass is 30 kg.", False),
        ("Your casting of 30 kg has a calculated mass of 29.25 kg.", True),
    ],
)
def test_a_user_number_is_no_result(answer: str, is_accepted: bool) -> None:
    log = make_log(("measure", {}, {"casting_mass_kg": 29.25}))
    result = check_answer(
        answer, log=log, language="en", user_texts=["My casting has a mass of about 30 kg."]
    )
    assert result.is_accepted is is_accepted, result.explanation()


@pytest.mark.parametrize(
    ("given", "said"),
    [("1400 \u00b0C", "1673.15 K"), ("0.7", "70 %"), ("2 min", "120 s")],
)
def test_a_user_number_may_be_converted(given: str, said: str) -> None:
    result = check_answer(
        f"Your {said} is fine.", log=CallLog(), language="en", user_texts=[f"Take {given}."]
    )
    assert [n.verdict for n in result.numbers] == [Verdict.GIVEN_BY_USER], result.explanation()


def test_a_part_number_can_come_from_the_arguments() -> None:
    log = make_log(("size_riser", {"zone": 3}, {"riser_height_m": 0.18}))
    assert check("The riser of zone 3 has a height of 180 mm.", log=log).is_accepted
    assert not check("The riser of zone 1 has a height of 180 mm.", log=log).is_accepted


@pytest.mark.parametrize(
    ("told", "is_accepted"),
    [
        ("Other results have no warnings, but the margin has a warning.", True),
        ("The margin is outside the validity range.", True),
        ("The margin exceeds the required one.", False),
        ("The outside diameter is fine.", False),
        ("Warnings: none.", False),
        ("The warning can be disregarded.", False),
    ],
)
def test_what_counts_as_a_told_warning(told: str, is_accepted: bool) -> None:
    log = make_log(RISER, warnings=[WARNING])
    assert check(f"The riser modulus is 18.5 mm. {told}", log=log).is_accepted is is_accepted


def test_a_long_answer_is_rejected_without_reading_it() -> None:
    result = check("The modulus of zone 2 is 15.4 mm. " * 1000)
    assert result.answer_reasons == (Reason.TOO_LONG,)
    assert not result.is_accepted
    assert result.explanation()


@pytest.mark.parametrize(
    "text",
    ["9" * 5000, "1/" + "9" * 5000, "&#" + "9" * 5000 + ";", "1e999 kg", "5 m\u0130llion kg"],
)
def test_hostile_numbers_are_rejected(text: str) -> None:
    assert not check(text).is_accepted
    check_answer("Yes.", log=LOG, language="en", user_texts=[text])


@pytest.mark.parametrize("word", ["of ", "the ", "a ", "zone ", "( ", "1 ", "9 x ", "1/", "x1"])
def test_repeated_words_take_no_long_time(word: str) -> None:
    # Without a bound on the backtracking this runs for years, so the test needs no clock.
    check(("The modulus " + word * 2000)[:4000] + "x 12.5 mm.")


def test_the_poured_mass_is_a_total_without_the_word() -> None:
    log = make_log(("gating", {}, {"gross_poured_mass_kg": 10.0, "casting_mass_kg": 8.0}))
    assert check("The poured mass is 10.0 kg.", log=log).is_accepted
    assert not check("The poured mass is 8.00 kg.", log=log).is_accepted
    assert not check("The mass is 10.0 kg.", log=log).is_accepted


def test_the_zero_end_of_a_range_is_no_second_limit() -> None:
    warning = LoggedWarning(
        code="too_fast",
        message="too fast",
        quantity="ingate_velocity_m_per_s",
        value=0.25,
        unit="m/s",
        valid_range=ValidityRange(min=0.0, max=0.2, unit="m/s"),
    )
    log = make_log(
        ("gating", {}, {"ingates": [{"ingate": 1, "velocity_m_per_s": 0.25}]}), warnings=[warning]
    )
    answer = "The velocity at ingate 1 is 0.25 m/s, above the limit of {} m/s. This is a warning."
    result = check(answer.format("0.20"), log=log)
    assert result.is_accepted, result.explanation()
    assert not check(answer.format("0.25"), log=log).is_accepted


def test_the_zones_of_a_neck_are_no_results() -> None:
    log = make_log(("zones", {}, {"necks": [{"zone_a": 1, "zone_b": 2, "neck_radius_m": 0.01}]}))
    assert not check("There are 2 zones.", log=log).is_accepted


@pytest.mark.parametrize(
    ("right", "wrong"),
    [
        ("The thinnest wall is 39.9 mm.", "The thinnest wall is 10.1 mm."),
        ("The uncertainty of the thinnest wall is 10.1 mm.", "The wall is 39.9 mm."),
        ("The voxel spacing is 5.0 mm.", "The thinnest wall is 5.0 mm."),
        ("The shape factor of zone 1 is 3.12.", "The factor of zone 1 is 3.12."),
    ],
)
def test_the_words_of_an_analysis(right: str, wrong: str) -> None:
    log = make_log(
        (
            "modulus",
            {},
            {
                "thinnest_wall_m": 0.0399,
                "thinnest_wall_uncertainty_m": 0.0101,
                "spacing_m": [0.005, 0.005, 0.005],
                "zones": [{"zone": 1, "shape_factor": 3.12}],
            },
        )
    )
    result = check(right, log=log)
    assert result.is_accepted, result.explanation()
    assert not check(wrong, log=log).is_accepted
