"""Locating the bundle's third-party notices file (no display needed)."""

import sys
from pathlib import Path

import pytest

from mrfoundry.app.notices import NOTICES_FOLDER, NOTICES_NAME, notices_file


def test_source_checkout_has_no_notices_file() -> None:
    assert notices_file() is None


def test_bundle_with_notices_next_to_the_executable(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    (tmp_path / NOTICES_FOLDER).mkdir()
    expected = tmp_path / NOTICES_FOLDER / NOTICES_NAME
    expected.write_text("notices", encoding="utf-8")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "mrfoundry.exe"))
    assert notices_file() == expected.resolve()


def test_bundle_without_the_file_returns_none(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "mrfoundry.exe"))
    assert notices_file() is None
