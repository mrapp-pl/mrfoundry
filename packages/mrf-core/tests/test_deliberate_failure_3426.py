"""Temporary (#3426): shows that a failing test in half 1 fails the Windows check."""

import pytest


def test_deliberate_failure() -> None:
    pytest.fail("deliberate failure in half 1")
