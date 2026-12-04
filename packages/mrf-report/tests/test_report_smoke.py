"""Smoke test: the mrfoundry.report package is importable."""

import importlib


def test_report_imports() -> None:
    module = importlib.import_module("mrfoundry.report")
    assert module.__doc__
