"""The remembered threads and memory mode (:mod:`mrfoundry.app.compute_settings`).

Tested on a temporary ``QSettings`` INI file.
"""

import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QByteArray, QSettings

from mrfoundry.app.compute_budget import MAXIMUM, CustomBudget
from mrfoundry.app.compute_settings import (
    MEMORY_SETTINGS_KEY,
    THREADS_SETTINGS_KEY,
    ComputeSettings,
    ThreadChoice,
    load_compute_settings,
    save_compute_settings,
    threads_to_use,
)

SUBPROCESS_TIMEOUT_S = 120

# Test inputs only: any number of threads and any size above 2**31 would do.
CUSTOM = ComputeSettings(threads=6, memory_mode=CustomBudget(48 * 1024**3))

BAD_VALUES: list[object] = [
    "",
    "   ",
    "many",
    "0",
    "-3",
    "4.0",
    "1e3",
    "²",
    "٣",  # a decimal digit for ``int()``, but nothing the app writes
    str(sys.maxsize + 1),
    "9" * 5000,  # more digits than ``int()`` converts
    0,
    -3,
    4.0,
    True,
    ["4", "5"],
    {"threads": 4},
    QByteArray(b"4"),
]
BAD_FILE_TEXTS = [
    "@Invalid()",
    "@Variant(garbage)",
    r"@Variant(\0\0\0\x7f)",
    r"@Variant(\0\0\0\x7f\0\0\0\x18PySide::PyObjectWrapper\0)",  # PySide raises RuntimeError
    "@ByteArray(4)",
    "@Rect(1 2 3 4)",
    "4, 5",
    "true",
]


def _settings(tmp_path: Path) -> QSettings:
    return QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)


def _write_file(tmp_path: Path, *, threads: str, memory: str) -> None:
    text = f"[compute]\nthreads={threads}\nmemory_budget_bytes={memory}\n"
    (tmp_path / "settings.ini").write_text(text, encoding="utf-8")


# ---------------------------------------------------------------------------
# The value object
# ---------------------------------------------------------------------------


def test_the_default_is_all_threads_and_the_maximum_mode() -> None:
    assert ComputeSettings() == ComputeSettings(threads=None, memory_mode=MAXIMUM)


@pytest.mark.parametrize("count", [0, -1, sys.maxsize + 1])
def test_a_count_out_of_range_is_rejected(count: int) -> None:
    with pytest.raises(ValueError, match="threads"):
        ComputeSettings(threads=count)
    with pytest.raises(ValueError, match="requested_bytes"):
        ComputeSettings(memory_mode=CustomBudget(count))


@pytest.mark.parametrize("count", [True, 4.0, "4"])
def test_a_count_of_a_wrong_type_is_rejected(count: Any) -> None:
    with pytest.raises(TypeError, match="threads"):
        ComputeSettings(threads=count)
    with pytest.raises(TypeError, match="requested_bytes"):
        ComputeSettings(memory_mode=CustomBudget(count))


@pytest.mark.parametrize("mode", ["custom", None, 4])
def test_an_unknown_memory_mode_is_rejected(mode: Any) -> None:
    with pytest.raises(TypeError, match="mode"):
        ComputeSettings(memory_mode=mode)


# ---------------------------------------------------------------------------
# Reading and writing
# ---------------------------------------------------------------------------


def test_nothing_stored_gives_the_defaults(tmp_path: Path) -> None:
    assert load_compute_settings(_settings(tmp_path)) == ComputeSettings()


@pytest.mark.parametrize(
    "compute",
    [
        ComputeSettings(),
        ComputeSettings(threads=1),
        ComputeSettings(memory_mode=CustomBudget(1)),
        ComputeSettings(threads=3, memory_mode=CustomBudget(2**31)),
        ComputeSettings(memory_mode=CustomBudget(2**32 + 1)),
        ComputeSettings(threads=sys.maxsize, memory_mode=CustomBudget(sys.maxsize)),
        CUSTOM,
    ],
)
def test_a_choice_survives_the_file(tmp_path: Path, compute: ComputeSettings) -> None:
    path = tmp_path / "settings.ini"
    save_compute_settings(_settings(tmp_path), compute)
    # QSettings objects on one path share their values in memory, so read a copy of the file.
    copy = tmp_path / "copy.ini"
    shutil.copyfile(path, copy)
    assert load_compute_settings(QSettings(str(copy), QSettings.Format.IniFormat)) == compute


def test_the_defaults_replace_an_earlier_choice(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    save_compute_settings(settings, CUSTOM)
    save_compute_settings(settings, ComputeSettings())
    assert load_compute_settings(settings) == ComputeSettings()


@pytest.mark.parametrize("value", BAD_VALUES, ids=lambda value: repr(value)[:20])
def test_a_bad_value_gives_the_default_of_its_field_only(tmp_path: Path, value: object) -> None:
    settings = _settings(tmp_path)
    save_compute_settings(settings, CUSTOM)
    settings.setValue(THREADS_SETTINGS_KEY, value)
    assert load_compute_settings(settings) == ComputeSettings(memory_mode=CUSTOM.memory_mode)

    save_compute_settings(settings, CUSTOM)
    settings.setValue(MEMORY_SETTINGS_KEY, value)
    assert load_compute_settings(settings) == ComputeSettings(threads=CUSTOM.threads)


@pytest.mark.parametrize("text", BAD_FILE_TEXTS)
def test_a_damaged_file_entry_gives_the_default_of_its_field_only(
    tmp_path: Path, text: str
) -> None:
    (tmp_path / "threads").mkdir()
    _write_file(tmp_path / "threads", threads=text, memory="5")
    assert load_compute_settings(_settings(tmp_path / "threads")) == ComputeSettings(
        memory_mode=CustomBudget(5)
    )
    (tmp_path / "memory").mkdir()
    _write_file(tmp_path / "memory", threads="5", memory=text)
    assert load_compute_settings(_settings(tmp_path / "memory")) == ComputeSettings(threads=5)


@pytest.mark.parametrize("text", BAD_FILE_TEXTS)
def test_two_damaged_file_entries_give_the_defaults(tmp_path: Path, text: str) -> None:
    _write_file(tmp_path, threads=text, memory=text)
    assert load_compute_settings(_settings(tmp_path)) == ComputeSettings()


def test_a_number_stored_as_an_integer_is_read(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    settings.setValue(THREADS_SETTINGS_KEY, 4)
    settings.setValue(MEMORY_SETTINGS_KEY, 2**33)
    assert load_compute_settings(settings) == ComputeSettings(4, CustomBudget(2**33))


def test_a_failed_write_logs_a_warning(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    # A regular file in place of the folder makes the write fail for every user, root included.
    folder = tmp_path / "config"
    folder.write_bytes(b"")
    settings = _settings(folder)
    with caplog.at_level("WARNING", logger="mrfoundry.app.compute_settings"):
        save_compute_settings(settings, CUSTOM)  # returns normally
    [record] = caplog.records
    message = record.getMessage()
    assert (folder / "settings.ini").as_posix() in message  # Qt names files with "/"
    assert THREADS_SETTINGS_KEY in message
    assert MEMORY_SETTINGS_KEY in message
    assert load_compute_settings(settings) == CUSTOM  # kept in memory for the session

    # The same object after the failure is over: it keeps its error, but the write works.
    folder.unlink()
    folder.mkdir()
    caplog.clear()
    with caplog.at_level("WARNING", logger="mrfoundry.app.compute_settings"):
        save_compute_settings(settings, ComputeSettings(threads=2))
    assert caplog.records == []
    assert "threads=2" in (folder / "settings.ini").read_text(encoding="utf-8")


def test_a_successful_write_logs_nothing(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level("WARNING", logger="mrfoundry.app.compute_settings"):
        save_compute_settings(_settings(tmp_path), CUSTOM)
    assert caplog.records == []


# ---------------------------------------------------------------------------
# The threads to use
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("chosen", "available", "used"), [(None, 1, 1), (None, 8, 8), (1, 8, 1), (7, 8, 7), (8, 8, 8)]
)
def test_a_choice_that_fits_is_used_without_a_warning(
    chosen: int | None, available: int, used: int
) -> None:
    choice = threads_to_use(ComputeSettings(threads=chosen), available_threads=available)
    assert choice == ThreadChoice(used, warning=None)


@pytest.mark.parametrize(("chosen", "available"), [(2, 1), (9, 8), (sys.maxsize, 8)])
def test_a_choice_above_the_available_count_is_reduced_with_a_warning(
    chosen: int, available: int
) -> None:
    choice = threads_to_use(ComputeSettings(threads=chosen), available_threads=available)
    assert choice.threads == available
    assert choice.warning is not None
    assert f"({chosen})" in choice.warning
    assert choice.warning.endswith(f"({available}); it is reduced to {available}")


def test_a_stored_number_above_the_available_count_is_reduced(tmp_path: Path) -> None:
    _write_file(tmp_path, threads="64", memory="maximum")
    choice = threads_to_use(load_compute_settings(_settings(tmp_path)), available_threads=4)
    assert choice.threads == 4
    assert choice.warning is not None


def test_an_invalid_available_count_is_rejected() -> None:
    with pytest.raises(ValueError, match="available_threads"):
        threads_to_use(ComputeSettings(), available_threads=0)
    wrong_type: Any = 4.0
    with pytest.raises(TypeError, match="available_threads"):
        threads_to_use(ComputeSettings(), available_threads=wrong_type)


# ---------------------------------------------------------------------------
# Imports
# ---------------------------------------------------------------------------


def test_the_module_imports_and_works_without_qt() -> None:
    code = (
        "import sys\n"
        "sys.modules['PySide6'] = None\n"  # any import of Qt now fails
        "from mrfoundry.app.compute_settings import ComputeSettings, threads_to_use\n"
        "print(threads_to_use(ComputeSettings(threads=2), available_threads=4).threads)\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=SUBPROCESS_TIMEOUT_S,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "2"
