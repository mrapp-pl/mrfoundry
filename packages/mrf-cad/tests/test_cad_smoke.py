"""Smoke test: the mrfoundry.cad package is importable."""

import importlib


def test_cad_imports() -> None:
    module = importlib.import_module("mrfoundry.cad")
    assert module.__doc__
