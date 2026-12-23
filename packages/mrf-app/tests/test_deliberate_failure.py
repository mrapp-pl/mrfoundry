"""Temporary (#2065): shows that one failing part fails the required check."""


def test_deliberate_failure() -> None:
    raise AssertionError("deliberate failure for #2065")
