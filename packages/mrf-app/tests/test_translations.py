"""The translation files are complete and in sync with the code (no display needed)."""

import re
import shutil
import string
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
from PySide6.QtCore import QSettings, QTranslator

from mrfoundry.app import languages
from mrfoundry.app.languages import (
    LANGUAGE_SETTINGS_KEY,
    SOURCE_LANGUAGE,
    SUPPORTED_LANGUAGES,
    ensure_translation_binary,
    load_language,
    save_language,
    translation_source,
)

TRANSLATED_LANGUAGES = [lang for lang in SUPPORTED_LANGUAGES if lang != SOURCE_LANGUAGE]
# Every module of the app package, so tr() strings added in a new module are checked too.
SOURCES_WITH_TR = sorted(Path(languages.__file__).resolve().parent.glob("*.py"))


def _format_fields(text: str) -> list[tuple[str, str | None, str]]:
    """Return the sorted ``(name, conversion, format spec)`` of every field in ``text``.

    The fields are read the way ``str.format`` reads them, so positional fields (``{}``,
    ``{0}``), names in any case and conversions count too. An unmatched brace raises
    ``ValueError``, as ``str.format`` would.
    """
    return sorted(
        (name, conversion, spec or "")
        for _literal, name, spec, conversion in string.Formatter().parse(text)
        if name is not None
    )


def _field_mismatch(source: str, translation: str) -> str | None:
    """Return why ``translation`` cannot be formatted like ``source``, or ``None`` if it can."""
    try:
        expected = _format_fields(source)
    except ValueError as error:
        return f"source {source!r} is not a valid format string: {error}"
    try:
        actual = _format_fields(translation)
    except ValueError as error:
        return f"translation {translation!r} is not a valid format string: {error}"
    if actual != expected:
        return f"translation {translation!r} has fields {actual}, source has {expected}"
    return None


def _messages(ts_path: Path) -> list[tuple[str, str, ET.Element]]:
    """Return ``(context, source, translation element)`` for every message in a .ts file."""
    root = ET.parse(ts_path).getroot()
    result = []
    for context in root.iter("context"):
        name = context.findtext("name", default="")
        for message in context.iter("message"):
            translation = message.find("translation")
            assert translation is not None
            result.append((name, message.findtext("source", default=""), translation))
    return result


@pytest.mark.parametrize("language", TRANSLATED_LANGUAGES)
def test_every_message_is_translated(language: str) -> None:
    messages = _messages(translation_source(language))
    assert messages
    for _context, source, translation in messages:
        assert translation.get("type") is None, f"not finished: {source!r}"
        assert translation.text, f"empty translation: {source!r}"


@pytest.mark.parametrize("language", TRANSLATED_LANGUAGES)
def test_translations_keep_the_placeholders(language: str) -> None:
    mismatches = [
        mismatch
        for _context, source, translation in _messages(translation_source(language))
        if (mismatch := _field_mismatch(source, translation.text or "")) is not None
    ]
    assert mismatches == []


@pytest.mark.parametrize(
    "translation",
    [
        "Stop projektu: {alloy} {0}",
        "Stop projektu: {alloy} {Alloy}",
        "Stop projektu: {alloy} {alloy2}",
        "Stop projektu: {alloy} }",
        "Stop projektu: {alloy} {}",
        "Stop projektu: {alloy!r}",
        "Stop projektu: {alloy:>10}",
        "Stop projektu:",
    ],
)
def test_a_translation_with_other_format_fields_is_reported(translation: str) -> None:
    assert _field_mismatch("Alloy of the project: {alloy}", translation) is not None


def test_a_source_that_is_not_a_format_string_is_reported() -> None:
    assert _field_mismatch("Stray brace }", "Zbłąkany nawias }") is not None


@pytest.mark.parametrize(
    ("source", "translation"),
    [
        ("Alloy of the project: {alloy}", "Stop projektu: {alloy}"),
        ("{count} of {total}", "{total}: {count}"),
        ("Open project", "Otwórz projekt"),
        ("Braces {{kept}}: {name}", "Nawiasy {{zostają}}: {name}"),
    ],
)
def test_a_translation_with_the_same_format_fields_passes(source: str, translation: str) -> None:
    assert _field_mismatch(source, translation) is None


def _accelerator_count(text: str) -> int:
    """Return how many keyboard accelerators (``&`` before a character) ``text`` has.

    Qt reads the text left to right: ``&&`` is a literal ampersand and is not counted,
    ``&`` before any other character marks that character as the accelerator, and a
    trailing ``&`` marks nothing.
    """
    return sum(1 for marked in re.findall(r"&(.)", text, flags=re.DOTALL) if marked != "&")


def _accelerator_mismatch(source: str, translation: str) -> str | None:
    """Return why ``translation`` has other accelerators than ``source``, or ``None``."""
    expected = _accelerator_count(source)
    actual = _accelerator_count(translation)
    if actual != expected:
        return (
            f"translation {translation!r} has {actual} accelerator(s),"
            f" source {source!r} has {expected}"
        )
    return None


@pytest.mark.parametrize("language", TRANSLATED_LANGUAGES)
def test_translations_keep_the_accelerator_count(language: str) -> None:
    mismatches = [
        mismatch
        for _context, source, translation in _messages(translation_source(language))
        if (mismatch := _accelerator_mismatch(source, translation.text or "")) is not None
    ]
    assert mismatches == []


@pytest.mark.parametrize(
    "translation",
    [
        "Podana grubość najcieńszej ścianki (mm):",
        "Podana &grubość &najcieńszej ścianki (mm):",
        "Podana grubość &&najcieńszej ścianki (mm):",
    ],
    ids=["dropped", "added", "doubled"],
)
def test_a_translation_with_another_accelerator_count_is_reported(translation: str) -> None:
    assert _accelerator_mismatch("Given &thinnest wall thickness (mm):", translation) is not None


@pytest.mark.parametrize(
    ("source", "translation"),
    [
        ("Given &thinnest wall thickness (mm):", "Podana grubość &najcieńszej ścianki (mm):"),
        ("Given &thinnest wall thickness (mm):", "&Podana grubość najcieńszej ścianki (mm):"),
        ("&Save && close", "&Zapisz && zamknij"),
        ("Open project", "Otwórz projekt"),
    ],
    ids=["same-letter", "other-letter", "literal-ampersand", "none"],
)
def test_a_translation_with_the_same_accelerator_count_passes(
    source: str, translation: str
) -> None:
    assert _accelerator_mismatch(source, translation) is None


@pytest.mark.parametrize(
    ("text", "count"),
    [("", 0), ("&File", 1), ("R&&D", 0), ("&&&File", 1), ("Trailing &", 0), ("&A&B", 2)],
)
def test_accelerator_count(text: str, count: int) -> None:
    assert _accelerator_count(text) == count


@pytest.mark.parametrize("language", TRANSLATED_LANGUAGES)
def test_compiled_file_matches_the_source_file(language: str) -> None:
    translator = QTranslator()
    assert translator.load(str(ensure_translation_binary(language)))
    for context, source, translation in _messages(translation_source(language)):
        assert translator.translate(context, source) == translation.text, source


def _lupdate() -> str | None:
    found = shutil.which("pyside6-lupdate")
    if found:
        return found
    for name in ("pyside6-lupdate", "pyside6-lupdate.exe"):
        candidate = Path(sys.executable).parent / name
        if candidate.exists():
            return str(candidate)
    return None


def _read_normalized(path: Path) -> str:
    return path.read_text(encoding="utf-8").replace("\r\n", "\n")


@pytest.mark.parametrize("language", TRANSLATED_LANGUAGES)
def test_source_file_is_up_to_date_with_the_code(language: str, tmp_path: Path) -> None:
    lupdate = _lupdate()
    if lupdate is None:
        pytest.skip("pyside6-lupdate is not available")
    committed = translation_source(language)
    regenerated = tmp_path / committed.name
    shutil.copyfile(committed, regenerated)
    subprocess.run(
        [
            lupdate,
            *(str(path) for path in SOURCES_WITH_TR),
            "-source-language",
            SOURCE_LANGUAGE,
            "-target-language",
            language,
            "-no-obsolete",
            "-locations",
            "none",
            "-ts",
            str(regenerated),
        ],
        check=True,
        capture_output=True,
    )
    assert _read_normalized(regenerated) == _read_normalized(committed), (
        "the .ts file is out of date; regenerate it (see mrfoundry.app.languages)"
    )


def test_polish_noun_does_not_follow_a_voxel_count() -> None:
    # Polish picks the noun form from the number: "3,50 woksela", "1 234 562 woksele",
    # "5 wokseli". The counts are decimals or arbitrary integers, so the genitive plural
    # "wokseli" right after a placeholder is wrong for many of them.
    after_placeholder = re.compile(r"\{[a-z_]+\} wokseli")
    wrong = [
        translation.text
        for _context, _source, translation in _messages(translation_source("pl"))
        if after_placeholder.search(translation.text or "")
    ]
    assert wrong == []


def test_language_choice_round_trips_through_settings(tmp_path: Path) -> None:
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    save_language(settings, "pl")
    reopened = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    assert load_language(reopened) == "pl"


def test_unknown_stored_language_falls_back_to_a_supported_one(tmp_path: Path) -> None:
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    settings.setValue(LANGUAGE_SETTINGS_KEY, "xx")
    assert load_language(settings) in SUPPORTED_LANGUAGES


def test_saving_an_unsupported_language_is_rejected(tmp_path: Path) -> None:
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    with pytest.raises(ValueError, match="unsupported language"):
        save_language(settings, "xx")
