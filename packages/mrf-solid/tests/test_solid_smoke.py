"""Smoke test: the mrfoundry.solid package is importable and exports its public names."""

import importlib


def test_solid_imports() -> None:
    module = importlib.import_module("mrfoundry.solid")
    assert module.__doc__
    for name in module.__all__:
        assert hasattr(module, name)
