"""``mrf size-riser``: the printed numbers are those of the rules, and the option checks.

Every number here is made up for the tests; none is a recommended value. The expected texts come
from direct calls of :mod:`mrfoundry.rules.riser`, so the command cannot have its own formula.
"""

from __future__ import annotations

import io
import math
import re
import shlex
import sys
from pathlib import Path
from typing import Any

import pytest

from mrfoundry.app import cli, cli_size_riser
from mrfoundry.core.units import format_significant
from mrfoundry.core.validity import Result, RuleWarning, WarningCode
from mrfoundry.rules.riser import (
    MarginBasis,
    required_riser_modulus_m,
    riser_feed_volume_check,
    size_cylindrical_riser,
)

CLI_DOC = Path(__file__).resolve().parents[3] / "docs" / "cli.md"

SIZING = {
    "--zone-modulus-mm": "17",
    "--margin": "1.3",
    "--margin-basis": "modulus",
    "--height-to-diameter": "1.7",
    "--cooling-faces": "top",
}
CHECK = {"--fed-volume-cm3": "900", "--feed-efficiency": "0.23", "--shrinkage": "0.04"}
SOURCES = {
    "--margin-source": "key_margin",
    "--height-to-diameter-source": "key_ratio",
    "--feed-efficiency-source": "key_efficiency",
    "--shrinkage-source": "key_shrinkage",
}


def _argv(*options: dict[str, str]) -> list[str]:
    merged = {name: value for group in options for name, value in group.items()}
    return ["size-riser", *(part for item in merged.items() for part in item)]


def _without(options: dict[str, str], *names: str) -> dict[str, str]:
    return {name: value for name, value in options.items() if name not in names}


def _main(argv: list[str]) -> int:
    """The exit code of ``mrf``, also when argparse ends the command."""
    try:
        return cli.main(argv)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else cli.EXIT_ERROR


def _values(text: str) -> dict[str, str]:
    return dict(line.split(": ", 1) for line in text.splitlines())


_WITHOUT_SOURCE = {
    "riser_modulus_margin": "margin (--margin-source)",
    "riser_time_margin": "margin (--margin-source)",
    "chvorinov_exponent": "Chvorinov exponent (--chvorinov-exponent-source)",
    "riser_height_to_diameter": "height-to-diameter ratio (--height-to-diameter-source)",
    "riser_feed_efficiency": "feed efficiency (--feed-efficiency-source)",
    "shrinkage": "shrinkage (--shrinkage-source)",
}


def _warning_lines(*groups: tuple[RuleWarning, ...]) -> list[str]:
    """The printed lines: the values without a source share one, where the first of them was."""
    warnings = [warning for group in groups for warning in group]
    missing = [w for w in warnings if w.code is WarningCode.MISSING_SOURCE]
    names = ", ".join(_WITHOUT_SOURCE[warning.quantity] for warning in missing)
    given = "this value was" if len(missing) == 1 else f"these {len(missing)} values were"
    line = (
        f"warning: {given} given without a source, so the result has low confidence: {names}; "
        "give the BibTeX key of the source with the option in parentheses"
    )
    return [
        line if warning in missing else f"warning: {warning.message}"
        for warning in warnings
        if warning not in missing[1:]
    ]


def _mm(length_m: float) -> str:
    return f"{format_significant(length_m * 1e3)} mm"


def _cm3(volume_m3: float) -> str:
    return f"{format_significant(volume_m3 * 1e6)} cm3"


@pytest.mark.parametrize(
    ("faces", "top", "bottom"),
    [
        ("none", False, False),
        ("top", True, False),
        ("bottom", False, True),
        ("both", True, True),
    ],
)
@pytest.mark.parametrize(("basis", "exponent"), [("modulus", None), ("time", 1.9)])
def test_the_dimensions_are_those_of_the_rules(
    faces: str,
    top: bool,
    bottom: bool,
    basis: MarginBasis,
    exponent: float | None,
    capsys: pytest.CaptureFixture[str],
) -> None:
    options = {**SIZING, "--cooling-faces": faces, "--margin-basis": basis}
    if exponent is not None:
        options["--chvorinov-exponent"] = str(exponent)
    code = cli.main(_argv(options))
    captured = capsys.readouterr()

    required = required_riser_modulus_m(
        0.017, margin=1.3, basis=basis, source_keys=(), chvorinov_exponent=exponent
    )
    sized = size_cylindrical_riser(
        required.value,
        height_to_diameter=1.7,
        height_to_diameter_source_keys=(),
        top_cools=top,
        bottom_cools=bottom,
    )
    assert code == cli.EXIT_OK
    exponent_line = (
        {} if exponent is None else {"input Chvorinov exponent": "1.9, source keys: (no key given)"}
    )
    assert _values(captured.out) == {
        "input zone modulus": "17 mm",
        "input margin": "1.3, source keys: (no key given)",
        "input margin basis": basis,
        **exponent_line,
        "input height-to-diameter ratio": "1.7, source keys: (no key given)",
        "input cooling end faces": faces,
        "required riser modulus": _mm(required.value),
        "riser diameter": _mm(sized.value.diameter_m),
        "riser height": _mm(sized.value.height_m),
        "riser modulus": _mm(sized.value.modulus_m),
        "riser volume": _cm3(sized.value.volume_m3),
        "feed volume check": "not run (needs --fed-volume-cm3, --feed-efficiency, --shrinkage)",
        "source keys": "(no key given)",
    }
    assert captured.err.splitlines() == _warning_lines(required.warnings, sized.warnings)


def test_top_and_bottom_reach_their_own_argument(monkeypatch: pytest.MonkeyPatch) -> None:
    """One cooling end face gives the same numbers at the top and at the bottom."""
    seen: list[tuple[bool, bool]] = []

    def record(required_m: float, **kwargs: object) -> object:
        seen.append((bool(kwargs["top_cools"]), bool(kwargs["bottom_cools"])))
        raise ValueError("stop here")

    monkeypatch.setattr(cli_size_riser, "size_cylindrical_riser", record)
    for faces in ("top", "bottom"):
        assert cli.main(_argv(SIZING, {"--cooling-faces": faces})) == cli.EXIT_ERROR
    assert seen == [(True, False), (False, True)]


@pytest.mark.parametrize(
    ("fed_cm3", "efficiency", "shrinkage", "verdict"),
    [
        (900.0, 0.23, 0.04, "sufficient"),
        (90000.0, 0.23, 0.04, "not sufficient"),
        (900.0, 0.03, 0.04, "not sufficient"),
        (900.0, 0.23, 0.0, "sufficient"),
    ],
    ids=["enough", "too small", "no volume is enough", "no shrinkage"],
)
def test_the_feed_volume_check_is_that_of_the_rule(
    fed_cm3: float,
    efficiency: float,
    shrinkage: float,
    verdict: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    check_options = {
        "--fed-volume-cm3": str(fed_cm3),
        "--feed-efficiency": str(efficiency),
        "--shrinkage": str(shrinkage),
    }
    code = cli.main(_argv(SIZING, check_options))
    captured = capsys.readouterr()

    required = required_riser_modulus_m(0.017, margin=1.3, basis="modulus", source_keys=())
    sized = size_cylindrical_riser(
        required.value,
        height_to_diameter=1.7,
        height_to_diameter_source_keys=(),
        top_cools=True,
        bottom_cools=False,
    )
    check = riser_feed_volume_check(
        sized.value.volume_m3,
        fed_cm3 / 1e6,
        feed_efficiency=efficiency,
        feed_efficiency_source_keys=(),
        shrinkage=shrinkage,
        shrinkage_source_keys=(),
    )
    minimum = check.value.minimum_riser_volume_m3
    values = _values(captured.out)
    assert code == cli.EXIT_OK  # a riser that is too small is a warning, not an error
    assert check.value.sufficient is (verdict == "sufficient")
    assert values["feed volume check"] == verdict
    assert values["feed volume available"] == _cm3(check.value.available_m3)
    assert values["feed volume required"] == _cm3(check.value.required_m3)
    assert values["minimum riser volume"] == (
        "none (no riser volume is enough)" if minimum is None else _cm3(minimum)
    )
    assert captured.err.splitlines() == _warning_lines(
        required.warnings, sized.warnings, check.warnings
    )


def test_a_negative_zero_shrinkage_is_printed_as_zero(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main([*_argv(SIZING, _without(CHECK, "--shrinkage")), "--shrinkage=-0.0"]) == 0
    captured = capsys.readouterr()
    assert _values(captured.out)["feed volume required"] == "0 cm3"
    assert "-0" not in captured.out + captured.err


def test_with_every_source_no_warning_is_printed_and_the_keys_are_listed(
    capsys: pytest.CaptureFixture[str],
) -> None:
    argv = [*_argv(SIZING, CHECK, SOURCES), "--margin-source", "key_second"]
    argv += ["--shrinkage-source", "key_margin"]  # listed once
    assert cli.main(argv) == cli.EXIT_OK
    captured = capsys.readouterr()
    assert captured.err == ""
    assert _values(captured.out)["source keys"] == (
        "key_margin, key_second, key_ratio, key_efficiency, key_shrinkage"
    )


def _input_lines(text: str) -> list[str]:
    return [line for line in text.splitlines() if line.startswith("input ")]


def test_every_input_is_shown_with_its_unit_and_its_own_source_keys(
    capsys: pytest.CaptureFixture[str],
) -> None:
    basis = {"--margin-basis": "time", "--chvorinov-exponent": "1.9"}
    sources = {**SOURCES, "--chvorinov-exponent-source": "key_exponent"}
    argv = _argv(SIZING, basis, CHECK, sources)
    argv += ["--margin-source", "key_second", "--margin-source", "key_margin"]  # listed once
    assert cli.main(argv) == cli.EXIT_OK
    assert _input_lines(capsys.readouterr().out) == [
        "input zone modulus: 17 mm",
        "input margin: 1.3, source keys: key_margin, key_second",
        "input margin basis: time",
        "input Chvorinov exponent: 1.9, source keys: key_exponent",
        "input height-to-diameter ratio: 1.7, source keys: key_ratio",
        "input cooling end faces: top",
        "input fed volume: 900 cm3",
        "input feed efficiency: 0.23, source keys: key_efficiency",
        "input shrinkage: 0.04, source keys: key_shrinkage",
    ]


def test_the_inputs_shown_are_those_the_rules_got(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The last of two values counts, and an input has more digits than a result."""
    seen: list[float] = []

    def required(zone_modulus_m: float, **kwargs: Any) -> Result[float]:
        seen.extend((zone_modulus_m, kwargs["margin"]))
        return required_riser_modulus_m(zone_modulus_m, **kwargs)

    monkeypatch.setattr(cli_size_riser, "required_riser_modulus_m", required)
    options = {"--zone-modulus-mm": "17.0012345"}
    assert cli.main([*_argv(SIZING, options), "--margin", "12"]) == cli.EXIT_OK
    values = _values(capsys.readouterr().out)
    assert seen == [pytest.approx(0.0170012345, rel=1e-12), 12.0]
    assert values["input zone modulus"] == "17.0012345 mm"
    assert values["input margin"].startswith("12, ")


def test_every_input_has_up_to_12_significant_digits(capsys: pytest.CaptureFixture[str]) -> None:
    given = {
        "--zone-modulus-mm": "17.0123456789",
        "--margin": "1.30123456789",
        "--margin-basis": "time",
        "--chvorinov-exponent": "1.90123456789",
        "--height-to-diameter": "1.70123456789",
        "--fed-volume-cm3": "900.123456789",
        "--feed-efficiency": "0.230123456789",
        "--shrinkage": "0.0401234567891",
    }
    assert cli.main(_argv(SIZING, given)) == cli.EXIT_OK
    lines = _input_lines(capsys.readouterr().out)
    shown = [re.split("[ ,]", line.split(": ")[1])[0] for line in lines]
    assert shown == [*list(given.values())[:5], "top", *list(given.values())[5:]]


def test_a_key_named_none_differs_from_no_key(capsys: pytest.CaptureFixture[str]) -> None:
    """``none`` has the form of a BibTeX key, so the rules accept it."""
    named = {"--margin-source": "none", "--height-to-diameter-source": "none"}
    shown = []
    for sources in ({}, named):
        assert cli.main(_argv(SIZING, sources)) == cli.EXIT_OK
        shown.append(_values(capsys.readouterr().out))
    for label in ("input margin", "input height-to-diameter ratio", "source keys"):
        assert shown[0][label].endswith("(no key given)")
        assert shown[1][label].endswith("none")


def test_a_key_that_stands_for_no_source_is_no_key(capsys: pytest.CaptureFixture[str]) -> None:
    printed = []
    for sources in ({}, {"--margin-source": "TODO", "--height-to-diameter-source": "?"}):
        assert cli.main(_argv(SIZING, sources)) == cli.EXIT_OK
        printed.append(tuple(capsys.readouterr()))
    assert printed[0] == printed[1]


@pytest.mark.parametrize(
    ("source", "name"),
    [
        ("--margin-source", "margin"),
        ("--chvorinov-exponent-source", "Chvorinov exponent"),
        ("--height-to-diameter-source", "height-to-diameter ratio"),
        ("--feed-efficiency-source", "feed efficiency"),
        ("--shrinkage-source", "shrinkage"),
    ],
)
def test_each_source_option_belongs_to_its_own_value(
    source: str, name: str, capsys: pytest.CaptureFixture[str]
) -> None:
    basis = {"--margin-basis": "time", "--chvorinov-exponent": "1.9"}
    sources = {**SOURCES, "--chvorinov-exponent-source": "key_exponent"}
    assert cli.main(_argv(SIZING, basis, CHECK, _without(sources, source))) == cli.EXIT_OK
    captured = capsys.readouterr()
    (warning,) = captured.err.splitlines()
    assert warning.startswith("warning: this value was given without a source")
    assert f": {name} ({source}); " in warning
    assert f"input {name}: " in captured.out
    assert sources[source] not in captured.out


def test_a_margin_below_1_prints_the_warning_of_the_rule(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert cli.main(_argv(SIZING, SOURCES, CHECK, {"--margin": "0.9"})) == cli.EXIT_OK
    assert "solidifies before the zone it should feed" in capsys.readouterr().err


@pytest.mark.parametrize(
    "mistyped",
    [{"--chvorinov-exponent": "0.19"}, {"--height-to-diameter": "17"}, {"--margin": "130"}],
    ids=lambda options: next(iter(options)),
)
def test_a_value_without_a_validity_range_changes_the_riser_without_a_warning(
    mistyped: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    """The help and docs/cli.md say so: change them when a rule gets a range for the value."""
    options = {**SIZING, "--margin-basis": "time", "--chvorinov-exponent": "1.9", **SOURCES}
    options = _without(options, "--feed-efficiency-source", "--shrinkage-source")
    options["--chvorinov-exponent-source"] = "key_exponent"
    diameters = []
    for argv in (_argv(options), _argv(options, mistyped)):
        assert cli.main(argv) == cli.EXIT_OK
        captured = capsys.readouterr()
        assert captured.err == ""
        diameters.append(_values(captured.out)["riser diameter"])
    assert diameters[0] != diameters[1]


def test_the_help_and_the_docs_say_that_the_base_around_a_neck_cools(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert _main(["size-riser", "--help"]) == cli.EXIT_OK
    assert "the ring around a neck does" in " ".join(capsys.readouterr().out.split())
    section = CLI_DOC.read_text(encoding="utf-8").split("### `mrf size-riser`")[1]
    prose = " ".join(section.split("```")[2].split())  # the text after the block of the help
    assert "the ring of the base around the contact cools too" in prose
    assert "the real margin is smaller than the one entered" in prose


def test_the_docs_give_the_right_modulus_of_a_cube_under_a_riser() -> None:
    side_mm, contact_diameter_mm = 100.0, 80.0
    cooling_mm2 = 6 * side_mm**2 - math.pi * contact_diameter_mm**2 / 4
    alone, with_riser = side_mm / 6, side_mm**3 / cooling_mm2
    text = " ".join(CLI_DOC.read_text(encoding="utf-8").split())
    assert f"A cube of 100 mm has {alone:.2f} mm, and {with_riser:.2f} mm with a riser" in text


@pytest.mark.parametrize("option", list(SIZING))
def test_a_missing_required_option_is_a_usage_error_that_names_it(
    option: str, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _main(_argv(_without(SIZING, option))) == cli.EXIT_USAGE
    captured = capsys.readouterr()
    assert captured.err.splitlines()[-1].endswith(f"arguments are required: {option}")
    assert captured.out == ""


@pytest.mark.parametrize(
    "given",
    [
        ("--fed-volume-cm3",),
        ("--feed-efficiency",),
        ("--shrinkage",),
        ("--fed-volume-cm3", "--feed-efficiency"),
        ("--fed-volume-cm3", "--shrinkage"),
        ("--feed-efficiency", "--shrinkage"),
    ],
    ids=" ".join,
)
def test_part_of_the_check_inputs_is_a_usage_error_that_names_the_missing_ones(
    given: tuple[str, ...], capsys: pytest.CaptureFixture[str]
) -> None:
    assert _main(_argv(SIZING, {name: CHECK[name] for name in given})) == cli.EXIT_USAGE
    captured = capsys.readouterr()
    assert captured.out == ""
    (line,) = captured.err.splitlines()
    assert line.startswith("error: ")
    assert line.split("missing: ")[1].split(", ") == [name for name in CHECK if name not in given]


@pytest.mark.parametrize(
    ("options", "message"),
    [
        ({"--margin-basis": "time"}, "--margin-basis time needs --chvorinov-exponent"),
        ({"--chvorinov-exponent": "1.9"}, "--chvorinov-exponent is used only with"),
        ({"--chvorinov-exponent-source": "key"}, "given without --chvorinov-exponent"),
        ({"--feed-efficiency-source": "key"}, "given without --feed-efficiency"),
        ({"--shrinkage-source": "key"}, "given without --shrinkage"),
    ],
)
def test_options_that_do_not_fit_together_are_a_usage_error(
    options: dict[str, str], message: str, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _main(_argv(SIZING, options)) == cli.EXIT_USAGE
    captured = capsys.readouterr()
    assert captured.out == ""
    (line,) = captured.err.splitlines()
    assert line.startswith("error: ")
    assert message in line


_NUMBERS = [
    "--zone-modulus-mm",
    "--margin",
    "--chvorinov-exponent",
    "--height-to-diameter",
    *CHECK,
]


@pytest.mark.parametrize(
    ("option", "value"),
    [
        (option, value)
        for option in _NUMBERS
        for value in ("0", "-1", "nan", "inf", "-inf", "many", "1e-310")
        if (option, value) != ("--shrinkage", "0")  # no shrinkage is a valid input of the rule
    ],
)
def test_an_invalid_number_is_an_error_line_that_names_the_option(
    option: str, value: str, capsys: pytest.CaptureFixture[str]
) -> None:
    basis = {"--margin-basis": "time", "--chvorinov-exponent": "1.9"}
    argv = [*_argv(_without({**SIZING, **basis, **CHECK}, option)), f"{option}={value}"]
    assert _main(argv) == cli.EXIT_USAGE
    captured = capsys.readouterr()
    assert captured.out == ""
    assert f"error: argument {option}: " in captured.err.splitlines()[-1]


@pytest.mark.parametrize(
    ("options", "message"),
    [
        ({"--feed-efficiency": "1.5"}, "feed_efficiency = 1.5 is above 1"),
        ({"--shrinkage": "1"}, "shrinkage = 1.0 must be below 1"),
        ({"--zone-modulus-mm": "1e-306"}, "must be a normal float"),
        ({"--zone-modulus-mm": "1e200"}, "outside the normal floating-point range"),
        ({"--zone-modulus-mm": "1e104"}, "too large to show"),
        ({"--margin-source": "two words"}, "not a valid BibTeX key"),
        ({"--margin-source": "TODO(source)"}, "pass no key instead"),
    ],
)
def test_a_value_the_rules_reject_is_one_error_line(
    options: dict[str, str], message: str, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _main(_argv(SIZING, CHECK, options)) == cli.EXIT_ERROR
    captured = capsys.readouterr()
    assert captured.out == ""
    (line,) = captured.err.splitlines()
    assert line.startswith("error: ")
    assert "unexpected" not in line
    assert message in line


def _help(argv: list[str], monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setenv("COLUMNS", "80")
    out = io.StringIO()
    with monkeypatch.context() as patch:
        patch.setattr(sys, "stdout", out)
        with pytest.raises(SystemExit):
            cli._parser().parse_args(argv)
    return out.getvalue()


def test_docs_show_the_help_of_the_command(monkeypatch: pytest.MonkeyPatch) -> None:
    help_text = _help(["size-riser", "--help"], monkeypatch)
    assert f"$ mrf size-riser --help\n{help_text}```" in CLI_DOC.read_text(encoding="utf-8")


def test_the_help_suggests_no_value(monkeypatch: pytest.MonkeyPatch) -> None:
    help_text = " ".join(_help(["size-riser", "--help"], monkeypatch).split())
    assert "(default" not in help_text
    assert "e.g." not in help_text


def test_the_help_and_the_docs_say_which_values_have_no_validity_range(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    help_text = " ".join(_help(["size-riser", "--help"], monkeypatch).split())
    help_text = help_text.replace("- ", "-")  # argparse also breaks a line after a hyphen
    assert (
        "The exponent, the height-to-diameter ratio and a margin above 1 have no validity range: "
        "a mistyped one gives a wrong riser without a warning about it."
    ) in help_text
    section = CLI_DOC.read_text(encoding="utf-8").split("### `mrf size-riser`")[1]
    prose = " ".join(section.split("\n### ")[0].split("```")[2].split())
    assert "A margin below 1 gives a `warning:`" in prose
    assert (
        "The exponent of Chvorinov's rule, the height-to-diameter ratio and a margin above 1 have "
        "no validity range"
    ) in prose


def test_docs_examples_print_what_the_command_prints(capsys: pytest.CaptureFixture[str]) -> None:
    section = CLI_DOC.read_text(encoding="utf-8").split("### `mrf size-riser`")[1]
    section = section.split("\n### ")[0].replace("\\\n", " ")
    examples = [
        block.split("\n", 1)
        for block in section.split("```text\n$ ")[1:]
        if not block.startswith("mrf size-riser --help")
    ]
    assert len(examples) == 3
    for command, rest in examples:
        shown = rest.split("```")[0]
        code = _main(shlex.split(command)[1:])
        captured = capsys.readouterr()
        expected = captured.out + captured.err
        if code != cli.EXIT_OK:
            expected += f"(exit {code})\n"
        assert shown == expected


def test_a_missing_input_of_the_check_is_named_before_a_source_without_its_value(
    capsys: pytest.CaptureFixture[str],
) -> None:
    more = {"--chvorinov-exponent-source": "key", "--fed-volume-cm3": "500"}
    assert _main(_argv(SIZING, more)) == cli.EXIT_USAGE
    assert "missing: --feed-efficiency, --shrinkage" in capsys.readouterr().err
