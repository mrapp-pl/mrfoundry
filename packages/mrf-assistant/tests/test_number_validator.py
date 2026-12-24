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
    (number,) = check("Raise the riser height: 139 mm.").rejected_numbers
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


TWO_PARTS = make_log(
    (
        "size_riser",
        {"zone": 1},
        {
            "riser_diameter_m": 0.12,
            "riser_height_m": 0.18,
            "neck_diameter_m": 0.046,
            "neck_length_m": 0.0155,
            "riser_modulus_m": 0.0279,
            "required_riser_modulus_m": 0.0277,
        },
    ),
    ("gating", {}, {"pour_time_s": 11.8, "poured_mass_kg": 45.2, "casting_mass_kg": 32.6}),
    (
        "zones",
        {},
        {"zones": [{"label": 1, "modulus_m": 0.0231}, {"label": 2, "modulus_m": 0.0084}]},
    ),
)


@pytest.mark.parametrize(
    ("right", "wrong"),
    [
        # A heading or a parent names the part, also one without such a quantity.
        ("### Riser\n\n- Height: 180 mm", "### Neck\n\n- Height: 180 mm"),
        ("- Riser\n  - Neck\n    - Length: 15.5 mm", "- Neck\n  - Riser\n    - Length: 15.5 mm"),
        ("- Riser\n  - Neck\n  - Diameter: 120 mm", "- Riser\n  - Neck\n  - Diameter: 46 mm"),
        ("### Zone 1\n\n- Next to zone 2\n- Modulus: 23.1 mm", "### Zone 1\n\n- Modulus: 8.4 mm"),
        # A heading, a lead-in or a title in a table changes the meaning.
        (
            "### Values\n\n- Riser modulus: 27.9 mm",
            "### Required values\n\n- Riser modulus: 27.9 mm",
        ),
        ("The values are:\n- Riser height: 180 mm", "Increase it by:\n- Riser height: 180 mm"),
        (
            "| Part | Required | Modulus |\n|---|---|---|\n| Riser | yes | 1 |".replace(
                "| Riser | yes | 1 |", "| Riser | | 27.9 mm |"
            ),
            "| Name | Kind | Value |\n|---|---|---|\n| Riser modulus | Required | 27.9 mm |",
        ),
        (
            "| Name | Value |\n|---|---|\n| Riser modulus | 27.9 mm |",
            "| Name | Value |\n|---|---|\n| Required | |\n| Riser modulus | 27.9 mm |",
        ),
        # The rest of the sentence.
        (
            "The riser modulus is 27.9 mm (chosen).",
            "The riser modulus is 27.9 mm (minimum required).",
        ),
        ("The poured mass is 45.2 kg.", "The poured mass is 45.2 kg, for each ingate."),
        ("Height: 180 mm (riser).", "Height: 180 mm (neck)."),
        (
            "Riser size: 120 x 180 mm (diameter x height).",
            "Riser size: 180 x 120 mm (diameter x height).",
        ),
        ("The riser is big. Its height is 180 mm.", "The neck is big. Its height is 180 mm."),
        # Two parts for two numbers, or a part that could be meant as well.
        (
            "The diameters of the riser and the neck are 120 mm and 46 mm.",
            "The diameters of the riser and the neck are 46 mm and 120 mm.",
        ),
        (
            "The riser is high. Its diameter is 120 mm.",
            "On the neck is the riser. Its diameter is 46 mm.",
        ),
        # A denial, and a distance to another value.
        ("The riser height is 180 mm.", "The riser height is not 180 mm."),
        (
            "The riser modulus is 27.9 mm, above the required 27.7 mm.",
            "The riser modulus is 27.7 mm above the required modulus.",
        ),
        # The poured metal is not the casting.
        ("The mass of the casting is 32.6 kg.", "The metal mass of the casting is 45.2 kg."),
        # A height that is a place.
        ("The riser has a height of 180 mm.", "The riser stands at a height of 180 mm."),
        # A number that names no part.
        ("The riser is for zone 1.", "Make zone 2 times wider."),
        # Struck out or not shown.
        ("The riser height is **180 mm**.", "The riser height is ~~180 mm~~."),
        ("The riser modulus is 27.9 mm.", "The riser modulus is <!-- required --> 27.9 mm."),
    ],
)
def test_the_words_around_a_number_count(right: str, wrong: str) -> None:
    result = check_answer(right, log=TWO_PARTS, language="en")
    assert result.is_accepted, result.explanation()
    assert not check_answer(wrong, log=TWO_PARTS, language="en").is_accepted


@pytest.mark.parametrize(
    ("question", "answer", "is_accepted"),
    [
        ("How high is the riser?", "The height is 180 mm.", True),
        ("How high is the neck?", "The height is 180 mm.", False),
        ("What is the riser modulus?", "It is 27.9 mm.", True),
        ("What is the required riser modulus?", "It is 27.9 mm.", False),
        ("What is the required riser modulus?", "It is 27.7 mm.", True),
        ("What is the solidification time?", "The time is 11.8 s.", False),
        ("What is the pour time?", "The time is 11.8 s.", True),
    ],
)
def test_the_question_names_what_the_answer_leaves_out(
    question: str, answer: str, is_accepted: bool
) -> None:
    result = check_answer(answer, log=TWO_PARTS, language="en", user_texts=[question])
    assert result.is_accepted is is_accepted, result.explanation()


@pytest.mark.parametrize(
    ("question", "answer", "is_accepted"),
    [
        ("My casting weighs 30 kg.", "You said the casting weighs 30 kg.", True),
        ("The wall is 12 mm.", "You gave a wall of 12 mm.", True),
        ("The wall is 12 mm.", "You gave a height of 12 mm.", False),
        ("The wall is 12 mm.", "With a wall of 12 mm.", True),
        ("I guess the wall is 12 mm. Is that right?", "The wall is 12 mm.", False),
        ("Does it solidify in 300 s?", "The solidification time is 300 s.", False),
        ("A yield of 60 %, please.", "Your yield of 0.60 is fine.", True),
        ("A yield of 60 %, please.", "Your margin of 0.60 is fine.", False),
        ("A yield of 60 %, please.", "Your yield of 0.60 % is fine.", False),
        ("POUR TIME 30 please", "POUR TIME 30", False),
    ],
)
def test_a_number_of_the_user_is_no_statement_of_fact(
    question: str, answer: str, is_accepted: bool
) -> None:
    result = check_answer(answer, log=CallLog(), language="en", user_texts=[question])
    assert result.is_accepted is is_accepted, result.explanation()


@pytest.mark.parametrize(
    ("answer", "is_accepted"),
    [
        ("There are 3 zones.", True),
        ("The number of zones is 3.", True),
        ("The zone count is 3.", True),
        ("The casting has 3 feeding zones.", True),
        ("There are more than 3 zones.", False),
        ("There are 3 zones per riser.", False),
        ("The riser feeds 3 zones.", False),
        ("You need 3 zone risers.", False),
        ("The number of zone risers is 3.", False),
        ("There are 3 risers.", False),
    ],
)
def test_counts(answer: str, is_accepted: bool) -> None:
    for output in ({"zone_count": 3}, {"zones": [{"label": i} for i in (1, 2, 3)]}):
        log = make_log(("find_feeding_zones", {}, output))
        result = check_answer(answer, log=log, language="en")
        assert result.is_accepted is is_accepted, result.explanation()


@pytest.mark.parametrize(
    ("answer", "is_accepted"),
    [
        ("The riser diameter is 91.1 mm.", True),
        ("With H/D = 1.0 the riser diameter is 91.1 mm.", True),
        ("With H/D = 1.5 the riser diameter is 91.1 mm.", False),
        ("The riser diameter is 82.2 mm.", False),
    ],
)
def test_the_last_run_of_a_tool_counts(answer: str, is_accepted: bool) -> None:
    log = make_log(
        ("size_riser", {"zone": 2, "height_to_diameter": 1.5}, {"riser_diameter_m": 0.0822}),
        ("size_riser", {"zone": 2, "height_to_diameter": 1.0}, {"riser_diameter_m": 0.0911}),
    )
    question = "Try H/D = 1.5 and then H/D = 1.0"
    result = check_answer(answer, log=log, language="en", user_texts=[question])
    assert result.is_accepted is is_accepted, result.explanation()


def test_a_run_for_another_part_replaces_nothing() -> None:
    log = make_log(
        ("size_riser", {"zone": 1}, {"riser_diameter_m": 0.0822}),
        ("size_riser", {"zone": 2}, {"riser_diameter_m": 0.0911}),
    )
    assert not check("The riser diameter is 91.1 mm.", log=log).is_accepted
    assert check("The diameter of the riser of zone 2 is 91.1 mm.", log=log).is_accepted
    log = make_log(
        ("size_riser", {"part": "left"}, {"riser_diameter_m": 0.0822}),
        ("size_riser", {"part": "right"}, {"riser_diameter_m": 0.0911}),
    )
    assert not check("The riser diameter is 91.1 mm.", log=log).is_accepted


@pytest.mark.parametrize(
    ("output", "right", "wrong"),
    [
        (
            {"modulus_extension_factor": 1.25},
            "The modulus extension factor is 1.25.",
            "The safety factor is 1.25.",
        ),
        (
            {"requested_spacing_m": 0.0021, "coarse_spacing_m": 0.0042},
            "The requested spacing is 2.1 mm.",
            "The coarse spacing is 2.1 mm.",
        ),
        ({"internal_area_m2": 0.0021}, "The internal area is 21 cm2.", "The area is 21 cm2."),
    ],
)
def test_a_word_that_only_the_log_has_names_a_value(
    output: Mapping[str, Any], right: str, wrong: str
) -> None:
    log = make_log(("tool", {}, output))
    result = check(right, log=log)
    assert result.is_accepted, result.explanation()
    assert not check(wrong, log=log).is_accepted


@pytest.mark.parametrize(
    ("told", "is_accepted"),
    [
        ("The margin is outside the validity range.", True),
        ("The tool warns that the margin is outside its range.", True),
        ("Warning: see [text A].", False),  # "see" is in no list
        ("Warning: [text A].", True),
        ("Warning: the voxel grid is too coarse for the thinnest wall.", True),
        ("Warning: the neck is thinner than the estimated wall.", True),
        ("The voxel grid is too coarse.", False),  # says nothing of a warning
        ("The warning is too old.", False),
        ("Any warnings? No.", False),
        ("Is the margin outside the range?", False),
        ("The warning is harmless.", False),
        ("The warning is outdated.", False),
        ("Warning: the margin is within the valid range.", False),
    ],
)
def test_a_warning_must_be_told_in_known_words(told: str, is_accepted: bool) -> None:
    log = make_log(RISER, warnings=[WARNING])
    assert check(f"The riser modulus is 18.5 mm. {told}", log=log).is_accepted is is_accepted


@pytest.mark.parametrize(
    ("answer", "has_warning", "is_accepted"),
    [
        ("The yield of 73.1 % is outside the validity range of the rule.", True, True),
        ("The yield of 73.1 % is outside the validity range of the rule.", False, False),
        ("The yield is 73.1 %, which is outside the validity range.", True, True),
        ("Warning: the yield of 73.1 % is within the validity range.", True, False),
        ("Warning: the yield of 73.1 % is within the validity range of 50 % to 70 %.", True, False),
        ("Warning: the yield of 73.1 % is above the valid maximum of 70 %.", True, True),
    ],
)
def test_a_statement_on_the_range_must_be_true(
    answer: str, has_warning: bool, is_accepted: bool
) -> None:
    warning = LoggedWarning(
        code="out_of_range",
        message="yield",
        quantity="yield_ratio",
        value=0.731,
        unit="1",
        valid_range=ValidityRange(min=0.5, max=0.7, unit="1"),
    )
    log = make_log(
        ("gating", {}, {"yield_ratio": 0.731}), warnings=[warning] if has_warning else []
    )
    assert check(answer, log=log).is_accepted is is_accepted


@pytest.mark.parametrize(
    ("answer", "is_accepted"),
    [
        ("The velocity at ingate 2 must be below the limit of 0.5 m/s.", True),
        ("The velocity at ingate 2 must be above the limit of 0.5 m/s.", False),
        ("The velocity at ingate 2 is above the 0.5 m/s limit.", False),
        ("The velocity of 0.41 m/s equals the limit of 0.5 m/s.", False),
    ],
)
def test_a_limit_is_compared_with_the_logged_values(answer: str, is_accepted: bool) -> None:
    assert check(answer).is_accepted is is_accepted


def test_the_rounding_ends_at_half_of_the_last_digit() -> None:
    log = make_log(("size", {}, {"height_m": 0.01545, "width_m": 0.015453, "depth_m": 1e-13}))
    assert check("The height is 15.4 mm.", log=log).is_accepted  # a tie may go either way
    assert not check("The width is 15.4 mm.", log=log).is_accepted
    assert check("The width is 15.5 mm.", log=log).is_accepted
    assert check("The depth is 0 mm.", log=log).is_accepted


def test_two_tools_with_the_same_quantity_are_no_rivals() -> None:
    log = make_log(
        ("mesh", {}, {"casting_volume_m3": 0.00100}), ("voxels", {}, {"casting_volume_m3": 0.00101})
    )
    assert check("The casting volume is 1.00 dm3.", log=log).is_accepted
    log = make_log(("mesh", {}, {"a": {"volume_m3": 0.00100}, "b": {"volume_m3": 0.00101}}))
    assert not check("The volume is 1.00 dm3.", log=log).is_accepted


def test_too_many_numbers_are_rejected_without_a_check() -> None:
    assert check("1 mm, " * 600).answer_reasons == (Reason.TOO_LONG,)


@pytest.mark.parametrize(
    "answer",
    [
        "The riser is a yard high.",
        "Use the meter-high riser.",
        "It solidifies in a handful of minutes.",
        "Pouring lasts for hours.",
    ],
)
def test_a_quantity_in_words_is_a_number(answer: str) -> None:
    assert not check(answer).is_accepted


@pytest.mark.parametrize(
    "answer", ["Metrowy nadlew wystarczy.", "Odlew krzepnie w kwadrans.", "Dwustrefowy odlew."]
)
def test_a_polish_quantity_in_words_is_a_number(answer: str) -> None:
    assert not check(answer, "pl").is_accepted


def test_a_list_of_warnings_of_a_zone_is_no_list_of_zones() -> None:
    zones = [{"label": 1, "zone_warnings": []}, {"label": 2, "zone_warnings": ["a", "b", "c"]}]
    log = make_log(("analysis", {}, {"feeding_zones": zones}))
    assert check("The casting has 2 feeding zones.", log=log).is_accepted
    assert not check("The casting has 3 feeding zones.", log=log).is_accepted


def test_a_tool_for_many_parts_returns_values_of_the_casting() -> None:
    log = make_log(("modulus_and_hot_spots", {}, {"thinnest_wall_m": 0.02}))
    assert check("The thinnest wall of the casting is 20 mm.", log=log).is_accepted
    log = make_log(("size_riser", {}, {"diameter_m": 0.02}))
    assert not check("The diameter of the casting is 20 mm.", log=log).is_accepted
