"""Compiling the translations: build module, on-the-fly compilation and its fallback."""

import logging
import os
import shutil
import stat
import sys
from pathlib import Path

import pytest
from PySide6.QtCore import QCoreApplication, QTranslator

from mrfoundry.app import languages, translation_build
from mrfoundry.app.languages import LanguageSwitcher, ensure_translation_binary


@pytest.fixture
def i18n_copy(tmp_path: Path) -> Path:
    """A copy of the app's ``.ts`` files, without any ``.qm`` file."""
    target = tmp_path / "i18n"
    target.mkdir()
    for source in translation_build.TRANSLATIONS_DIR.glob("*.ts"):
        shutil.copyfile(source, target / source.name)
    return target


def _age(path: Path, seconds: float) -> None:
    stat = path.stat()
    os.utime(path, (stat.st_atime - seconds, stat.st_mtime - seconds))


def test_compile_directory_builds_loadable_files(i18n_copy: Path) -> None:
    built = translation_build.compile_directory(i18n_copy)
    assert [path.name for path in built] == ["mrfoundry_app_pl.qm"]
    translator = QTranslator()
    assert translator.load(str(built[0]))
    assert not list(i18n_copy.glob(".*"))  # no temporary file left behind


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes only")
@pytest.mark.parametrize(
    ("umask", "expected_mode"),
    [(0o022, 0o644), (0o002, 0o664), (0o077, 0o600)],
    ids=["umask-022", "umask-002", "umask-077"],
)
def test_compiled_file_mode_follows_the_umask(
    i18n_copy: Path, umask: int, expected_mode: int
) -> None:
    # Several umasks with different results, so neither the 0o600 of mkstemp nor any other
    # fixed mode can pass every case.
    mask = os.umask(umask)
    try:
        (binary,) = translation_build.compile_directory(i18n_copy)
    finally:
        os.umask(mask)
    assert stat.S_IMODE(binary.stat().st_mode) == expected_mode


def test_only_stale_keeps_an_up_to_date_file(i18n_copy: Path) -> None:
    (binary,) = translation_build.compile_directory(i18n_copy)
    binary.write_bytes(b"kept")
    translation_build.compile_directory(i18n_copy, only_stale=True)
    assert binary.read_bytes() == b"kept"
    _age(binary, 60)  # now older than the .ts file
    assert translation_build.is_stale(binary.with_suffix(".ts"), binary)
    translation_build.compile_directory(i18n_copy, only_stale=True)
    assert binary.read_bytes() != b"kept"


def test_a_directory_without_sources_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError, match=r"no \.ts files"):
        translation_build.compile_directory(tmp_path)


def test_main_compiles_the_given_directory(
    i18n_copy: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert translation_build.main([str(i18n_copy)]) == 0
    assert "mrfoundry_app_pl.qm" in capsys.readouterr().out
    assert (i18n_copy / "mrfoundry_app_pl.qm").exists()


def test_lrelease_missing_is_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(translation_build, "find_qt_tool", lambda _name: None)
    with pytest.raises(FileNotFoundError, match="uv sync"):
        translation_build.lrelease()


def test_qt_tool_next_to_the_interpreter_wins(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = tmp_path / "pyside6-lrelease"
    fake.write_text("", encoding="ascii")
    monkeypatch.setattr(sys, "executable", str(tmp_path / "python"))
    assert translation_build.find_qt_tool("pyside6-lrelease") == str(fake)
    monkeypatch.setattr(shutil, "which", lambda _name: None)
    assert translation_build.find_qt_tool("pyside6-nothing") is None


def test_a_missing_binary_is_compiled_on_the_fly(
    i18n_copy: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    binary = i18n_copy / "mrfoundry_app_pl.qm"
    monkeypatch.setattr(languages, "translation_binary", lambda _language: binary)
    assert ensure_translation_binary("pl") == binary
    assert QTranslator().load(str(binary))


def test_without_lrelease_a_missing_binary_stays_missing(
    i18n_copy: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    binary = i18n_copy / "mrfoundry_app_pl.qm"
    monkeypatch.setattr(languages, "translation_binary", lambda _language: binary)
    monkeypatch.setattr(translation_build, "find_qt_tool", lambda _name: None)
    with caplog.at_level(logging.WARNING):
        assert ensure_translation_binary("pl") == binary
    assert not binary.exists()
    assert any("cannot compile" in record.getMessage() for record in caplog.records)


@pytest.mark.gui
def test_switcher_still_refuses_a_language_it_cannot_compile(
    qapp: QCoreApplication, i18n_copy: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    binary = i18n_copy / "mrfoundry_app_pl.qm"
    monkeypatch.setattr(languages, "translation_binary", lambda _language: binary)
    monkeypatch.setattr(translation_build, "find_qt_tool", lambda _name: None)
    switcher = LanguageSwitcher(qapp)
    with pytest.raises(FileNotFoundError, match="mrfoundry_app_pl"):
        switcher.set_language("pl")
    assert switcher.language == "en"
