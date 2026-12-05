"""Smoke test: the mrfoundry.core package is importable."""

import importlib


def test_core_imports() -> None:
    module = importlib.import_module("mrfoundry.core")
    assert module.__doc__
