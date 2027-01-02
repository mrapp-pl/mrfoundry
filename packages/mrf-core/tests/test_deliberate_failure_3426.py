"""Temporary (#3426): shows that a failing test in half 1 fails the Windows check."""


def test_deliberate_failure() -> None:
    assert False, "deliberate failure in half 1"  # noqa: B011
