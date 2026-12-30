"""Tests for mrfoundry.rules.sources. The keys are made up, not real references."""

import math
import re
import sys
from collections.abc import Callable, Generator, Iterable, Iterator
from decimal import Decimal
from fractions import Fraction

import numpy as np
import pytest

from mrfoundry.core.profile import profile_source_key
from mrfoundry.core.validity import WarningCode
from mrfoundry.rules.riser import required_riser_modulus_m
from mrfoundry.rules.sources import (
    check_finite,
    check_source_keys,
    missing_source_warning,
    without_placeholder_keys,
)


def test_source_keys_pass_through_without_duplicates() -> None:
    keys = check_source_keys(("Fixture2000", "Fixture2001", "Fixture2000"), parameter="p")
    assert keys == ("Fixture2000", "Fixture2001")


def test_source_keys_keep_the_order_they_are_given_in() -> None:
    # The docstring promises the input order (first of two duplicates), not a sorted one.
    keys = check_source_keys(["Fixture2001", "Fixture2000", "Fixture2001"], parameter="p")
    assert keys == ("Fixture2001", "Fixture2000")


def _generator(keys: tuple[str, ...]) -> Iterator[str]:
    yield from keys


ITERABLE_KINDS: dict[str, Callable[[tuple[str, ...]], Iterable[str]]] = {
    "tuple": tuple,
    "list": list,
    "iterator": iter,
    "generator": _generator,
}


@pytest.mark.parametrize("kind", list(ITERABLE_KINDS))
def test_any_iterable_of_keys_is_read_once(kind: str) -> None:
    # A one-shot iterator or generator is materialized once before it is validated, so its
    # keys are returned like those of a list instead of being consumed by the validation.
    source_keys = ITERABLE_KINDS[kind](("Fixture2000", "Fixture2001", "Fixture2000"))
    keys = check_source_keys(source_keys, parameter="p")
    assert keys == ("Fixture2000", "Fixture2001")


def test_a_list_a_generator_and_a_tuple_give_the_same_keys() -> None:
    # Passed directly, without a type-ignore, so the type checker also checks that the
    # parameter accepts any iterable of keys, not only a tuple.
    keys = ("Fixture2000", "Fixture2001", "Fixture2000")
    from_tuple = check_source_keys(keys, parameter="p")
    from_list = check_source_keys(list(keys), parameter="p")
    from_generator = check_source_keys((key for key in keys), parameter="p")
    assert from_tuple == from_list == from_generator == ("Fixture2000", "Fixture2001")


@pytest.mark.parametrize("kind", list(ITERABLE_KINDS))
def test_an_empty_iterable_is_no_keys(kind: str) -> None:
    source_keys = ITERABLE_KINDS[kind](())
    assert check_source_keys(source_keys, parameter="p") == ()


@pytest.mark.parametrize("kind", list(ITERABLE_KINDS))
def test_an_invalid_key_in_any_iterable_is_rejected(kind: str) -> None:
    source_keys = ITERABLE_KINDS[kind](("Fixture2000", "Fixture 2001"))
    with pytest.raises(
        ValueError, match=r"^source key 'Fixture 2001' of p is not a valid BibTeX key$"
    ):
        check_source_keys(source_keys, parameter="p")


def test_foundry_profile_source_keys_are_accepted() -> None:
    # ADR 0017 section 4: a profile value reaches a rule with this key, unchanged.
    key = profile_source_key("fictitious_foundry", 3, "fictitious_entry")
    assert check_source_keys((key, "Fixture2000"), parameter="mu") == (key, "Fixture2000")


def test_no_source_keys_is_allowed() -> None:
    assert check_source_keys((), parameter="p") == ()


def test_a_string_is_not_a_tuple_of_keys() -> None:
    with pytest.raises(
        TypeError, match=r"^source keys of p must be a tuple of keys, not a string$"
    ):
        check_source_keys("Fixture2000", parameter="p")


BINARY_TYPES: dict[str, Callable[[bytes], object]] = {
    "bytes": bytes,
    "bytearray": bytearray,
    "memoryview": memoryview,
}


@pytest.mark.parametrize("content", [b"", b"ab"])
@pytest.mark.parametrize("kind", list(BINARY_TYPES))
def test_a_binary_sequence_is_not_a_tuple_of_keys(kind: str, content: bytes) -> None:
    # An empty one would otherwise pass as no keys, and b"ab" would be read as the keys 97
    # and 98; each one is rejected by its type, like a string.
    source_keys = BINARY_TYPES[kind](content)
    with pytest.raises(TypeError, match=rf"^source keys of p must be a tuple of keys, not {kind}$"):
        check_source_keys(source_keys, parameter="p")  # type: ignore[arg-type]


def test_a_key_must_be_a_string() -> None:
    with pytest.raises(TypeError, match=r"^source key 2000 of p is not a string$"):
        check_source_keys((2000,), parameter="p")  # type: ignore[arg-type]


@pytest.mark.parametrize("key", ["", " ", "Fixture 2000", "Fixture,2000", "Fixture{2000}"])
def test_invalid_keys_are_rejected(key: str) -> None:
    with pytest.raises(ValueError, match="not a valid BibTeX key"):
        check_source_keys((key,), parameter="p")


@pytest.mark.parametrize(
    ("key", "shown"),
    [
        ("x\x1b[31mRED", r"'x\x1b[31mRED'"),  # Cc: a terminal escape sequence
        ("a\x07b", r"'a\x07b'"),  # Cc: bell
        ("a\x00b", r"'a\x00b'"),  # Cc: null
        ("a\x9bb", r"'a\x9bb'"),  # Cc: the one-character form of "escape ["
        ("a\u202eb", r"'a\u202eb'"),  # Cf: right-to-left override
        ("\u200b", r"'\u200b'"),  # Cf: only a zero width space, which looks like no key
        ("Fixture2000\ufeff", r"'Fixture2000\ufeff'"),  # Cf: byte order mark, at the end
        ("a\udce9b", r"'a\udce9b'"),  # Cs: a command line byte that is not UTF-8
    ],
)
def test_control_format_and_surrogate_characters_are_rejected(key: str, shown: str) -> None:
    # The message shows the character escaped, so printing it cannot act on a terminal.
    message = f"source key {shown} of p is not a valid BibTeX key"
    with pytest.raises(ValueError, match=f"^{re.escape(message)}$"):
        check_source_keys(("Fixture2000", key), parameter="p")


@pytest.mark.parametrize(
    "key",
    [
        "\u017belazo2000",  # one code point for the letter Z with a dot above
        "Z\u0307elazo2000",  # the same letter as Z and a combining dot
        "\u9244:2000",
        "Fixture_2000-a/b.c+d",
    ],
)
def test_letters_of_any_script_and_punctuation_are_accepted(key: str) -> None:
    assert check_source_keys((key,), parameter="p") == (key,)


def test_todo_placeholder_is_not_a_key() -> None:
    with pytest.raises(ValueError, match="pass no key"):
        check_source_keys(("TODO(source)",), parameter="margin")


def test_missing_source_warning() -> None:
    warning = missing_source_warning(quantity="riser_modulus_margin", value=1.2)
    assert warning.code is WarningCode.MISSING_SOURCE
    assert warning.quantity == "riser_modulus_margin"
    assert warning.value == 1.2
    assert "TODO(source)" in warning.message
    assert "low confidence" in warning.message


def test_check_finite() -> None:
    assert check_finite(2, name="x") == 2.0
    assert isinstance(check_finite(2, name="x"), float)
    # 10**400 is a valid int that no float can hold: float() would raise OverflowError.
    for value in (math.nan, math.inf, -math.inf, 10**400):
        with pytest.raises(ValueError, match="finite"):
            check_finite(value, name="x")
    with pytest.raises(TypeError, match="number"):
        check_finite(True, name="x")
    with pytest.raises(TypeError, match="number"):
        check_finite("1.0", name="x")  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("value", "message"),
    [
        (math.nan, "x = nan is not a finite number"),
        (math.inf, "x = inf is not a finite number"),
        (-math.inf, "x = -inf is not a finite number"),
        pytest.param(10**400, f"x = {10**400} is not a finite number", id="int-too-large"),
        pytest.param(-(10**400), f"x = {-(10**400)} is not a finite number", id="negative-int"),
    ],
)
def test_check_finite_message_shows_the_value(value: float, message: str) -> None:
    with pytest.raises(ValueError, match=f"^{re.escape(message)}$"):
        check_finite(value, name="x")


def test_check_finite_message_formats_the_value_as_before() -> None:
    # The message formats the value with f"{value}", as it did before an int too large to
    # show was described, so a float subclass with its own __format__ keeps its message.
    class Formatted(float):
        def __format__(self, format_spec: str) -> str:
            return "formatted"

    with pytest.raises(ValueError, match=r"^x = formatted is not a finite number$"):
        check_finite(Formatted(math.nan), name="x")


@pytest.fixture
def default_int_max_str_digits() -> Generator[None]:
    """Run a test with Python's default int-to-str digit limit and restore the limit after.

    The limit is process-wide, and PYTHONINTMAXSTRDIGITS or another test could change it.
    """
    previous = sys.get_int_max_str_digits()
    sys.set_int_max_str_digits(sys.int_info.default_max_str_digits)
    try:
        yield
    finally:
        sys.set_int_max_str_digits(previous)


@pytest.mark.usefixtures("default_int_max_str_digits")
@pytest.mark.parametrize("value", [10**5000, -(10**5000)], ids=["positive", "negative"])
def test_check_finite_describes_an_int_too_large_to_show(value: int) -> None:
    # An int with more digits than Python turns into a str (4300 by default) is not
    # written into the message: formatting it would raise a ValueError of its own about
    # the digit limit instead of check_finite's error.
    with pytest.raises(ValueError, match=r"^x = an int too large to show is not a finite number$"):
        check_finite(value, name="x")


# numbers.Real, as mrf-core's Result and ValidityRange accept it: an int, a float, a NumPy
# scalar or a fraction, but not a bool (issue #1672). Built lazily, since NumPy is only a
# test dependency here (rule 5: the rules themselves never import it).
NUMPY_REALS: dict[str, object] = {
    "float16": np.float16(0.5),
    "float32": np.float32(1.2),
    "float64": np.float64(1.2),
    "int64": np.int64(2),
    "uint8": np.uint8(3),
}


@pytest.mark.parametrize("kind", list(NUMPY_REALS))
def test_check_finite_accepts_a_numpy_scalar_as_a_python_float(kind: str) -> None:
    value = NUMPY_REALS[kind]
    number = check_finite(value, name="x")  # type: ignore[arg-type]
    assert type(number) is float
    assert number == float(value)  # type: ignore[arg-type]


def test_check_finite_accepts_a_fraction() -> None:
    # The annotation says float, as a type checker cannot see numbers.Real registrations.
    number = check_finite(Fraction(1, 4), name="x")  # type: ignore[arg-type]
    assert type(number) is float
    assert number == 0.25


@pytest.mark.parametrize("value", [1.2, 0.1, -0.0, -3.5e-300, 5e-324, sys.float_info.max])
def test_check_finite_returns_a_valid_float_bit_for_bit(value: float) -> None:
    # Accepting more types must not change a float input: same bits, sign of zero included.
    number = check_finite(value, name="x")
    assert type(number) is float
    assert number.hex() == value.hex()


@pytest.mark.parametrize("kind", ["nan", "inf", "-inf"])
def test_check_finite_rejects_a_non_finite_numpy_float(kind: str) -> None:
    with pytest.raises(ValueError, match=rf"^x = {kind} is not a finite number$"):
        check_finite(np.float32(kind), name="x")  # type: ignore[arg-type]


def test_check_finite_rejects_a_fraction_beyond_the_float_range() -> None:
    # float() of it raises OverflowError, reported as the ValueError of an int that large.
    message = f"x = {Fraction(10**400)} is not a finite number"
    with pytest.raises(ValueError, match=f"^{re.escape(message)}$"):
        check_finite(Fraction(10**400), name="x")  # type: ignore[arg-type]


@pytest.mark.usefixtures("default_int_max_str_digits")
def test_check_finite_describes_a_fraction_too_large_to_show() -> None:
    with pytest.raises(
        ValueError, match=r"^x = a Fraction too large to show is not a finite number$"
    ):
        check_finite(Fraction(10**5000), name="x")  # type: ignore[arg-type]


def test_check_finite_rejects_a_numpy_bool() -> None:
    # numpy.bool is not a numbers.Real, and a bool is not a number to the rules either.
    for flag in (np.True_, np.False_):
        with pytest.raises(TypeError, match=r"^x must be a number, got bool$"):
            check_finite(flag, name="x")  # type: ignore[arg-type]


@pytest.mark.parametrize("value", [True, False, "1.0", Decimal("1.0"), None, 1j])
def test_check_finite_rejects_what_is_not_a_real_number(value: object) -> None:
    # Decimal and complex are not numbers.Real; mrf-core rejects them too.
    with pytest.raises(TypeError, match=rf"^x must be a number, got {type(value).__name__}$"):
        check_finite(value, name="x")  # type: ignore[arg-type]


# A fraction or a NumPy long double can be nonzero yet below the smallest subnormal float:
# float() rounds it to zero. That is the silent underflow the rules never return, so it is a
# ValueError, not a zero input (issue #1672 review).
@pytest.mark.parametrize(
    "value", [Fraction(1, 10**400), Fraction(-1, 10**400)], ids=["positive", "negative"]
)
def test_check_finite_rejects_a_nonzero_number_that_rounds_to_zero(value: Fraction) -> None:
    message = f"x = {value} is too small for a float: it rounds to zero"
    with pytest.raises(ValueError, match=f"^{re.escape(message)}$"):
        check_finite(value, name="x")  # type: ignore[arg-type]


# The message shows the value as given, not the float it rounds to: "x = 0.0 is too small"
# or "x = inf is not a finite number" would contradict itself.
@pytest.mark.parametrize("text", ["1e-4000", "-1e-4000"])
def test_check_finite_rejects_a_numpy_long_double_that_rounds_to_zero(text: str) -> None:
    value = np.longdouble(text)
    if value == 0:
        pytest.skip("this platform's long double has the range of a float")
    message = f"x = {text} is too small for a float: it rounds to zero"
    with pytest.raises(ValueError, match=f"^{re.escape(message)}$"):
        check_finite(value, name="x")  # type: ignore[arg-type]


@pytest.mark.parametrize("text", ["1e+4000", "-1e+4000"])
def test_check_finite_rejects_a_numpy_long_double_beyond_the_float_range(text: str) -> None:
    value = np.longdouble(text)
    if np.isinf(value):
        pytest.skip("this platform's long double has the range of a float")
    message = f"x = {text} is not a finite number"
    with pytest.raises(ValueError, match=f"^{re.escape(message)}$"):
        check_finite(value, name="x")  # type: ignore[arg-type]


@pytest.mark.usefixtures("default_int_max_str_digits")
def test_check_finite_describes_a_tiny_fraction_too_large_to_show() -> None:
    with pytest.raises(
        ValueError,
        match=r"^x = a Fraction too large to show is too small for a float: it rounds to zero$",
    ):
        check_finite(Fraction(1, 10**5000), name="x")  # type: ignore[arg-type]


def test_check_finite_keeps_a_zero_of_any_number_type() -> None:
    # Only a nonzero number that rounds to zero is rejected; a zero stays a zero, sign included.
    for zero in (0, Fraction(0), np.int64(0), np.float32(0.0), np.longdouble(0.0)):
        number = check_finite(zero, name="x")  # type: ignore[arg-type]
        assert type(number) is float
        assert number.hex() == "0x0.0p+0"
    assert check_finite(np.float32(-0.0), name="x").hex() == "-0x0.0p+0"  # type: ignore[arg-type]


def test_check_finite_rejects_a_numpy_timedelta_as_not_a_number() -> None:
    # numpy.timedelta64 registers as a numbers.Real, but float() refuses one with a unit: the
    # error is the TypeError of any other non-number, not float()'s own message.
    with pytest.raises(TypeError, match=r"^x must be a number, got timedelta64$"):
        check_finite(np.timedelta64(1, "s"), name="x")  # type: ignore[arg-type]


@pytest.mark.parametrize("key", ["TODO", "todo", "Unknown", "TBD", "?", "???", "-", "unknown?"])
def test_a_key_that_stands_for_no_source_is_left_out(key: str) -> None:
    # Issue #246: such a key switched off the missing_source warning.
    assert check_source_keys((key,), parameter="margin") == ()
    assert check_source_keys(("Smith2001", key), parameter="margin") == ("Smith2001",)


@pytest.mark.parametrize("key", ["unknown2020", "Todorov1999", "none", "x-y", "Müller2001"])
def test_a_key_that_only_contains_such_a_word_is_kept(key: str) -> None:
    assert check_source_keys((key,), parameter="margin") == (key,)


def test_a_riser_margin_with_a_placeholder_key_has_the_missing_source_warning() -> None:
    placeholder, none = (
        required_riser_modulus_m(0.02, margin=1.2, basis="modulus", source_keys=keys)
        for keys in (("TODO",), ())
    )
    assert placeholder == none
    assert [warning.code for warning in placeholder.warnings] == [WarningCode.MISSING_SOURCE]


@pytest.mark.parametrize("key", ["TODO,", "  ", "(?)", "?,?", "\u200b", "TODO(source)"])
def test_a_malformed_key_is_refused_and_not_left_out(key: str) -> None:
    assert without_placeholder_keys(("Smith2001", key, "TODO")) == ("Smith2001", key)
    with pytest.raises(ValueError, match="margin"):
        check_source_keys((key,), parameter="margin")
