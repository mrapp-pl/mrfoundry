"""Smoke test: the mrfoundry.app package is importable."""

import importlib


def test_app_imports() -> None:
    module = importlib.import_module("mrfoundry.app")
    assert module.__doc__
