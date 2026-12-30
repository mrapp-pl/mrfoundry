"""Gaps of ``mrfoundry.app.main``: the smoke-test route and a missing translation."""

import logging
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from mrfoundry.app import languages
from mrfoundry.app import main as main_module

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow


def test_main_smoke_test_returns_its_exit_code_and_gets_the_log_path(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    calls: list[tuple[list[str], Path | None]] = []

    def fake(argv: list[str], log: Path | None) -> int:
        calls.append((argv, log))
        return 7

    monkeypatch.setattr(main_module, "run_smoke_test", fake)
    log = tmp_path / "smoke.log"

    status = main_module.main(["mrf-app", "--smoke-test", "--smoke-test-log", str(log), "-x"])

    assert status == 7
    assert calls == [(["mrf-app", "-x"], log)]


@pytest.mark.gui
def test_missing_translation_keeps_english_and_logs_a_warning(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    qapp: "QApplication",
    caplog: pytest.LogCaptureFixture,
    dispose_window: Callable[["QApplication", "MainWindow"], None],
) -> None:
    from PySide6.QtCore import QSettings

    def missing(self: object, language: str) -> None:
        raise FileNotFoundError("pl.qm")

    monkeypatch.setattr(languages.LanguageSwitcher, "set_language", missing)
    settings = QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat)

    with caplog.at_level(logging.WARNING, logger=main_module.__name__):
        window = main_module.create_main_window(qapp, settings, "pl", view_3d=False)
    try:
        assert "cannot use the language 'pl', staying in English: pl.qm" in caplog.text
    finally:
        dispose_window(qapp, window)


@pytest.mark.gui
def test_create_main_window_uses_the_default_settings_store(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    qapp: "QApplication",
    dispose_window: Callable[["QApplication", "MainWindow"], None],
) -> None:
    from PySide6.QtCore import QSettings

    QSettings.setPath(
        QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(tmp_path / "settings")
    )
    QSettings.setDefaultFormat(QSettings.Format.IniFormat)
    try:
        window = main_module.create_main_window(qapp, None, "en", view_3d=False)
        try:
            assert window.windowTitle() != ""
        finally:
            dispose_window(qapp, window)
    finally:
        QSettings.setDefaultFormat(QSettings.Format.NativeFormat)
