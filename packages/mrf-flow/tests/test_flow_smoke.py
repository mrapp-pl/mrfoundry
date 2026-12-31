"""Smoke test: the mrfoundry.flow package is importable and exports its public names."""

import importlib


def test_flow_imports() -> None:
    module = importlib.import_module("mrfoundry.flow")
    assert module.__doc__
    for name in module.__all__:
        assert hasattr(module, name)
