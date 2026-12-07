"""Language switcher: failure paths, stored language and decimal separators."""

from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from PySide6.QtCore import QSettings

from mrfoundry.app import languages
from mrfoundry.app.languages import (
    LANGUAGE_SETTINGS_KEY,
    LanguageSwitcher,
    language_decimal_point,
    load_language,
    save_language,
)

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

pytestmark = pytest.mark.gui


@pytest.fixture
def switcher(qapp: "QApplication") -> Iterator[LanguageSwitcher]:
    instance = LanguageSwitcher(qapp)
    yield instance
    instance.set_language("en")


def test_missing_translation_file_raises_and_keeps_the_language(
    switcher: LanguageSwitcher, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(languages, "translation_binary", lambda _language: tmp_path / "no.qm")
    with pytest.raises(FileNotFoundError, match=r"no\.qm"):
        switcher.set_language("pl")
    assert switcher.language == "en"


def test_unsupported_language_is_refused(switcher: LanguageSwitcher) -> None:
    with pytest.raises(ValueError, match="unsupported language 'de'"):
        switcher.set_language("de")
    with pytest.raises(ValueError, match="unsupported language"):
        language_decimal_point("de")
    assert switcher.language == "en"


def test_decimal_points_of_the_supported_languages() -> None:
    assert language_decimal_point("en") == "."
    assert language_decimal_point("pl") == ","


def test_stored_language_round_trips_and_bad_values_fall_back(tmp_path: Path) -> None:
    settings = QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat)
    save_language(settings, "pl")
    assert load_language(settings) == "pl"
    settings.setValue(LANGUAGE_SETTINGS_KEY, "xx")
    assert load_language(settings) in languages.SUPPORTED_LANGUAGES
    with pytest.raises(ValueError, match="unsupported language"):
        save_language(settings, "xx")
    assert settings.value(LANGUAGE_SETTINGS_KEY) == "xx"  # the refused value was not stored
