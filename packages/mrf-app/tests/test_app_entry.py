"""The program ``mrf-app`` starts the application of :mod:`mrfoundry.app.main`."""

from importlib import metadata

import pytest

from mrfoundry.app import main


def test_mrf_app_runs_the_application_and_returns_its_exit_code(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(main, "main", lambda: 7)
    (entry,) = (e for e in metadata.entry_points(group="console_scripts") if e.name == "mrf-app")

    assert entry.load()() == 7
