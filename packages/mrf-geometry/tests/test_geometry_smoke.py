"""Smoke test: the mrfoundry.geometry package is importable."""

import importlib


def test_geometry_imports() -> None:
    module = importlib.import_module("mrfoundry.geometry")
    assert module.__doc__
