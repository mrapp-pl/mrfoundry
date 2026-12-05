"""Smoke test: the mrfoundry.project package is importable."""

import importlib


def test_project_imports() -> None:
    module = importlib.import_module("mrfoundry.project")
    assert module.__doc__
