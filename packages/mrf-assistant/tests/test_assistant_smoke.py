"""Smoke test: the mrfoundry.assistant package is importable."""

import importlib


def test_assistant_imports() -> None:
    module = importlib.import_module("mrfoundry.assistant")
    assert module.__doc__
