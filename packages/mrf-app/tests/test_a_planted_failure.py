"""Temporary: a planted failing test for #2819, reverted in the next commit."""


def test_planted_failure() -> None:
    assert 1 + 1 == 3, "planted for #2819"
