"""Smoke test: the mrfoundry.mesh package is importable."""

import importlib


def test_mesh_imports() -> None:
    module = importlib.import_module("mrfoundry.mesh")
    assert module.__doc__
