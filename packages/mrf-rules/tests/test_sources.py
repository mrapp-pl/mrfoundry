"""Tests for mrfoundry.rules.sources. The keys are made up, not real references."""

import math

import pytest

from mrfoundry.core.profile import profile_source_key
from mrfoundry.core.validity import WarningCode
from mrfoundry.rules.sources import check_finite, check_source_keys, missing_source_warning


def test_source_keys_pass_through_without_duplicates() -> None:
    keys = check_source_keys(("Fixture2000", "Fixture2001", "Fixture2000"), parameter="p")
    assert keys == ("Fixture2000", "Fixture2001")


def test_foundry_profile_source_keys_are_accepted() -> None:
    # ADR 0017 section 4: a profile value reaches a rule with this key, unchanged.
    key = profile_source_key("fictitious_foundry", 3, "fictitious_entry")
    assert check_source_keys((key, "Fixture2000"), parameter="mu") == (key, "Fixture2000")


def test_no_source_keys_is_allowed() -> None:
    assert check_source_keys((), parameter="p") == ()


def test_a_string_is_not_a_tuple_of_keys() -> None:
    with pytest.raises(TypeError, match="not a string"):
        check_source_keys("Fixture2000", parameter="p")  # type: ignore[arg-type]


def test_a_key_must_be_a_string() -> None:
    with pytest.raises(TypeError, match="not a string"):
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
