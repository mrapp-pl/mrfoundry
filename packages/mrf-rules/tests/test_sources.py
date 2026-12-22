"""Tests for mrfoundry.rules.sources. The keys are made up, not real references."""

import math
import re
import sys
from collections.abc import Callable, Generator, Iterable, Iterator

import pytest

from mrfoundry.core.profile import profile_source_key
from mrfoundry.core.validity import WarningCode
from mrfoundry.rules.gating import RunnerType, check_series_runner_split
from mrfoundry.rules.sources import check_finite, check_source_keys, missing_source_warning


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


def test_numpy_scalars_are_accepted() -> None:
    # A NumPy scalar is a numbers.Real, as in mrfoundry.core: check_finite and the count
    # of the gating rules accept it and return a plain float or int, with the same value.
    np = pytest.importorskip("numpy")
    for value in (np.float16(0.5), np.float32(0.1), np.float64(2.5)):
        number = check_finite(value, name="x")
        assert type(number) is float
        assert number == float(value)
    assert check_finite(np.int64(2), name="x") == 2.0
    assert type(check_finite(np.int64(2), name="x")) is float
    # The count of ingates: a NumPy integer is an index, a float is not, and a bool is
    # rejected by name even though it is an int.
    result = check_series_runner_split(
        runner_type=RunnerType.SERIES_ONE_SIDE, ingate_count=np.int64(2)
    )
    assert result.value is True
    with pytest.raises(TypeError, match="must be an integer"):
        check_series_runner_split(
            runner_type=RunnerType.SERIES_ONE_SIDE,
            ingate_count=np.float32(2.0),
        )
    with pytest.raises(TypeError, match="must be an integer"):
        check_series_runner_split(runner_type=RunnerType.SERIES_ONE_SIDE, ingate_count=True)
    with pytest.raises(TypeError, match="number"):
        check_finite(True, name="x")
    with pytest.raises(TypeError, match="number"):
        check_finite(np.bool_(True), name="x")
