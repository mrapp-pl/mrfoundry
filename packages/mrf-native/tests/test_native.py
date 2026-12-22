"""Tests of the nanobind extension mrfoundry.native."""

import pytest

import mrfoundry.native
from mrfoundry.native import _native, add, cpp_standard

# The value of __cplusplus that the C++20 standard defines (ISO/IEC 14882:2020, [cpp.predefined]).
CPP20_STANDARD = 202002

INT32_MIN = -(2**31)
INT32_MAX = 2**31 - 1


def test_the_package_re_exports_the_compiled_module() -> None:
    assert mrfoundry.native.add is _native.add
    assert mrfoundry.native.__all__ == ["add", "cpp_standard"]


def test_the_extension_is_a_compiled_module() -> None:
    assert _native.__file__ is not None
    assert not _native.__file__.endswith(".py")


def test_the_module_was_compiled_as_cpp20_or_later() -> None:
    assert isinstance(cpp_standard, int)
    assert cpp_standard >= CPP20_STANDARD


@pytest.mark.parametrize(
    ("a", "b", "expected"),
    [
        (0, 0, 0),
        (2, 3, 5),
        (-7, 4, -3),
        (INT32_MAX, INT32_MAX, 2 * INT32_MAX),
        (INT32_MIN, INT32_MIN, 2 * INT32_MIN),
    ],
)
def test_add_returns_the_exact_sum(a: int, b: int, expected: int) -> None:
    assert add(a, b) == expected


def test_add_takes_keyword_arguments() -> None:
    assert add(a=1, b=2) == 3


@pytest.mark.parametrize("too_big", [INT32_MAX + 1, INT32_MIN - 1])
def test_add_rejects_an_argument_outside_int32(too_big: int) -> None:
    with pytest.raises(TypeError):
        add(too_big, 0)


def test_add_rejects_a_float() -> None:
    with pytest.raises(TypeError):
        add(1.5, 0)  # type: ignore[arg-type]
