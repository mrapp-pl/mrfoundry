"""Gap of ``background_jobs._store_solid``: the solid is optional, the failure is returned."""

import logging
from pathlib import Path

import pytest

from mrfoundry.app.background_jobs import SolidNotStored, _store_solid


def test_store_solid_failure_is_returned_and_logged(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    boom = RuntimeError("not a closed solid")

    def fail(project: Path) -> None:
        raise boom

    monkeypatch.setattr("mrfoundry.app.step_export.store_casting_solid", fail)

    with caplog.at_level(logging.WARNING):
        result = _store_solid(Path("part.mrcast"))

    assert isinstance(result, SolidNotStored)
    assert result.error is boom
    assert "Solid of part.mrcast not stored: RuntimeError: not a closed solid" in caplog.text
