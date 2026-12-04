"""Smoke test: the mrfoundry.rules package is importable."""

import importlib


def test_rules_imports() -> None:
    module = importlib.import_module("mrfoundry.rules")
    assert module.__doc__
