"""Smoke test: the mrfoundry.analysis package is importable."""

import importlib


def test_analysis_imports() -> None:
    module = importlib.import_module("mrfoundry.analysis")
    assert module.__doc__
