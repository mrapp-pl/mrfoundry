"""Smoke test: the mrfoundry.workflow package is importable."""

import importlib


def test_workflow_imports() -> None:
    module = importlib.import_module("mrfoundry.workflow")
    assert module.__doc__
