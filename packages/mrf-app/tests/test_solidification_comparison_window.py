"""The window that compares two results files. The runs use FICTITIOUS materials."""

from __future__ import annotations

import importlib
import logging
import os
import shutil
import sys
import threading
import time
from collections.abc import Callable, Iterator
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

import h5py
import numpy as np
import pytest

from mrfoundry.app.languages import LanguageSwitcher, language_decimal_point
from mrfoundry.app.solidification_comparison import (
    Cell,
    InputKind,
    InputRow,
    Note,
    NoteKind,
    ResultKind,
    ResultRow,
    Word,
    load_run_record,
)
from mrfoundry.mesh import MaterialCategory
from mrfoundry.solid import RESULTS_FORMAT_VERSION, ResultsFileTooLargeError

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication, QTableWidget, QWidget

    from mrfoundry.app.solidification_comparison_window import SolidificationComparisonWindow

pytestmark = pytest.mark.gui

_TESTS_DIRECTORY = str(Path(__file__).resolve().parent)
if _TESTS_DIRECTORY not in sys.path:
    sys.path.append(_TESTS_DIRECTORY)
helpers = importlib.import_module("solidification_comparison_helpers")

_READ_TIMEOUT_S = 60.0
_RECORD = "mrfoundry.app.solidification_comparison_window.load_run_record"


@pytest.fixture(scope="module")
def files(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    made: dict[str, Path] = helpers.make_files(tmp_path_factory.mktemp("comparison"))
    return made


@pytest.fixture
def switcher(qapp: QApplication) -> Iterator[LanguageSwitcher]:
    switcher = LanguageSwitcher(qapp)
    yield switcher
    switcher.set_language("en")


@pytest.fixture
def window(
    qapp: QApplication,
    switcher: LanguageSwitcher,
    dispose_window: Callable[[QApplication, QWidget], None],
) -> Iterator[SolidificationComparisonWindow]:
    from mrfoundry.app.solidification_comparison_window import SolidificationComparisonWindow

    created = SolidificationComparisonWindow(
        decimal_point=lambda: language_decimal_point(switcher.language)
    )
    created.show()
    yield created
    _wait(qapp, lambda: not created.is_busy)
    dispose_window(qapp, created)


def _wait(qapp: QApplication, done: Callable[[], bool]) -> None:
    deadline = time.monotonic() + _READ_TIMEOUT_S
    while not done():
        assert time.monotonic() < deadline
        qapp.processEvents()
        time.sleep(0.001)


def _open(
    qapp: QApplication, window: SolidificationComparisonWindow, number: int, path: Path
) -> None:
    assert window.open_file(number, path)
    _wait(qapp, lambda: not window.is_busy)


def _texts(table: QTableWidget) -> list[tuple[str, ...]]:
    rows = []
    for row in range(table.rowCount()):
        items = [table.item(row, column) for column in range(table.columnCount())]
        rows.append(tuple("" if item is None else item.text() for item in items))
    return rows


def test_the_window_shows_two_runs_side_by_side(
    qapp: QApplication, window: SolidificationComparisonWindow, files: dict[str, Path]
) -> None:
    assert window.notes_label.full_text() == "Open two results files to compare them."
    first, second = files["base"], files["no riser, hotter"]
    _open(qapp, window, 0, first)
    assert window.comparison is None
    assert window.results_table.rowCount() == 0
    _open(qapp, window, 1, second)

    assert window.paths == (first, second)
    for label, path in zip(window.file_labels, (first, second), strict=True):
        written = datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S")
        assert label.full_text() == f"{path.name}, written {written}"
    results = {title: cells for title, *cells in _texts(window.results_table)}
    assert list(results) == [
        "All metal solid after",
        "Casting solid after",
        "Riser (top) solid after",
        "Metal not solid at the end",
        "End of the run",
        "Voxel size",
        "Version of the solver",
    ]
    for number, path in enumerate((first, second)):
        with h5py.File(path, "r") as file:
            time_s = float(np.nanmax(file["solidification_time_s"][()]))
        assert results["All metal solid after"][number] == f"{time_s:.4g} s"
    assert results["Riser (top) solid after"][1:] == ["not in this run", "—", "—"]
    assert results["Metal not solid at the end"][:2] == ["none", "none"]
    assert _texts(window.inputs_table) == [
        ("Body: top", "Riser, fictitious_alloy, 3.375 cm³", "not in this run"),
        ("Pouring temperature", "726.85 °C", "776.85 °C"),
    ]
    assert window.inputs_label.text().startswith("Inputs that differ or are not known (2).")
    note = "Simulation of the heat flow, not compared with measured castings."
    assert window.notes_label.full_text() == note


def test_equal_inputs_are_not_listed(
    qapp: QApplication, window: SolidificationComparisonWindow, files: dict[str, Path]
) -> None:
    for number in (0, 1):
        _open(qapp, window, number, files["base"])
    assert window.inputs_label.text() == "No input that the files hold differs."
    assert window.inputs_table.isHidden()
    differences = {cells[3:] for cells in _texts(window.results_table)}
    assert differences == {("0", "0"), ("—", "—")}


def test_the_warnings_of_both_files_are_there(
    qapp: QApplication, window: SolidificationComparisonWindow, files: dict[str, Path]
) -> None:
    names = ("base", "coarse")
    for number, name in enumerate(names):
        _open(qapp, window, number, files[name])
        warnings = load_run_record(files[name]).warnings
        assert warnings
        text = window.warnings_texts[number].toPlainText()
        assert text.splitlines() == [f"• {warning}" for warning in warnings]
        heading = f"{'AB'[number]}: warnings in the file, in English ({len(warnings)}):"
        assert window.warnings_labels[number].text() == heading
    window.tabs.setCurrentIndex(1)
    qapp.processEvents()
    assert all(text.isVisible() for text in window.warnings_texts)


def test_the_notes_say_what_stands_against_a_comparison(
    qapp: QApplication, window: SolidificationComparisonWindow, files: dict[str, Path]
) -> None:
    _open(qapp, window, 0, files["base"])
    expected = {
        "other casting": ["The casting is not the same in both runs."],
        "coarse": [
            "The voxel size differs (A: 5 mm, B: 6.667; 7.5; 6.667 mm). That alone changes the "
            "times."
        ],
        "unfinished": ["Run B ended at 2 s, before all metal was solid."],
        "version 2": [
            "File B does not say which casting it is for: it may not be the same.",
            "File B does not hold the times of the single bodies.",
            "File B does not say how its run was prepared, so warnings of the run can be missing.",
        ],
        "version 3": ["File B does not hold the times of the single bodies."],
    }
    for name, notes in expected.items():
        _open(qapp, window, 1, files[name])
        assert window.message_text() == ""
        assert window.notes_label.full_text().splitlines()[1:] == notes, name


# -- files that cannot be read -------------------------------------------------------------


def _damaged(source: Path, folder: Path) -> Path:
    path = folder / "damaged.h5"
    data = bytearray(source.read_bytes())
    with h5py.File(source, "r") as file:
        place = file["temperature_k"].id.get_offset()
    data[place + 100] ^= 0xFF
    path.write_bytes(data)
    return path


def _newer(source: Path, folder: Path) -> Path:
    path = Path(shutil.copy(source, folder / "newer.h5"))
    with h5py.File(path, "r+") as file:
        file.attrs.modify("format_version", np.int64(RESULTS_FORMAT_VERSION + 1))
    return path


@pytest.mark.parametrize(
    ("make", "reason"),
    [
        (lambda _source, folder: folder / "missing.h5", "The file was not found."),
        (_damaged, "It is damaged or is not a results file of a solidification run."),
        (_newer, "It was made by a newer version of mrFOUNDRY. Update mrFOUNDRY to open it."),
    ],
    ids=["missing", "damaged", "newer"],
)
def test_a_file_that_cannot_be_read_leaves_both_runs(
    qapp: QApplication,
    window: SolidificationComparisonWindow,
    files: dict[str, Path],
    tmp_path: Path,
    make: Callable[[Path, Path], Path],
    reason: str,
) -> None:
    path = make(files["base"], tmp_path)
    # Also as the first file of the window.
    _open(qapp, window, 1, path)
    assert window.message_label.full_text() == f"{path.name} was not opened. {reason}"
    assert not any(window.paths)

    _open(qapp, window, 0, files["base"])
    assert window.message_label.isHidden()
    _open(qapp, window, 1, files["coarse"])
    shown = _texts(window.results_table)
    _open(qapp, window, 1, path)
    assert window.message_label.full_text() == f"{path.name} was not opened. {reason}"
    assert not window.message_label.isHidden()
    assert window.paths == (files["base"], files["coarse"])
    assert _texts(window.results_table) == shown
    assert all(button.isEnabled() for button in window.open_buttons)


def test_a_file_that_is_replaced_while_it_is_read_is_refused(
    qapp: QApplication,
    window: SolidificationComparisonWindow,
    files: dict[str, Path],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _open(qapp, window, 0, files["base"])
    path = Path(shutil.copy(files["base"], tmp_path / "run.h5"))

    def replaced(asked: Path) -> object:
        record = load_run_record(asked)
        shutil.copy(files["no riser, hotter"], asked)
        return record

    monkeypatch.setattr(_RECORD, replaced)
    _open(qapp, window, 1, path)
    reason = "It was changed while it was being read. Open it again."
    assert window.message_text() == f"run.h5 was not opened. {reason}"
    assert window.paths == (files["base"], None)


@pytest.mark.parametrize("gone", [True, False])
def test_a_shown_file_that_was_replaced_since_is_named(
    qapp: QApplication,
    window: SolidificationComparisonWindow,
    files: dict[str, Path],
    tmp_path: Path,
    gone: bool,
) -> None:
    path = Path(shutil.copy(files["base"], tmp_path / "run.h5"))
    _open(qapp, window, 0, path)
    if gone:
        path.unlink()
    else:
        shutil.copy(files["no riser, hotter"], path)
        os.utime(path, (1.0, 1.0))
    _open(qapp, window, 1, files["base"])

    message = "File A was changed or removed after it was read."
    assert window.message_text().startswith(message)
    # The run that was read is still shown and compared.
    assert window.comparison is not None
    assert window.comparison.inputs == ()
    if not gone:
        _open(qapp, window, 0, path)
        assert window.message_text() == ""
        assert window.inputs_table.rowCount() == 2


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (
            ResultsFileTooLargeError("FICTITIOUS", size_bytes=9_000_000, limit_bytes=8_000_000),
            "It holds 9.0 MB of data, more than the 8.0 MB that can be read.",
        ),
        (MemoryError(), "There is not enough memory to read it. Close other programs."),
        (
            ImportError("FICTITIOUS"),
            "This installation cannot read results files, because it has no h5py component.",
        ),
    ],
    ids=["too large", "memory", "h5py"],
)
def test_every_failure_has_a_reason_and_is_logged_once(
    qapp: QApplication,
    window: SolidificationComparisonWindow,
    files: dict[str, Path],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    error: Exception,
    reason: str,
) -> None:
    def fail(_path: Path) -> object:
        raise error

    monkeypatch.setattr(_RECORD, fail)
    with caplog.at_level(logging.WARNING, "mrfoundry.app"):
        _open(qapp, window, 0, files["base"])
    assert window.message_text() == f"base.h5 was not opened. {reason}"
    assert len(caplog.records) == 1


def test_the_window_works_while_a_file_is_read(
    qapp: QApplication,
    window: SolidificationComparisonWindow,
    files: dict[str, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    release, threads = threading.Event(), []

    def held(path: Path) -> object:
        threads.append(threading.current_thread())
        assert release.wait(_READ_TIMEOUT_S)
        return load_run_record(path)

    monkeypatch.setattr(_RECORD, held)
    try:
        assert window.open_file(0, files["base"])
        _wait(qapp, lambda: bool(threads))
        assert threads != [threading.main_thread()]
        assert window.message_text() == "Reading base.h5..."
        assert not window.open_file(1, files["base"])
        assert not window.close()
        assert window.isVisible()
        text = "base.h5 is still being read. Close the window when it has been read."
        assert window.message_text() == text
    finally:
        release.set()
    _wait(qapp, lambda: not window.is_busy)
    assert window.message_text() == ""
    assert window.close()


# -- texts ---------------------------------------------------------------------------------


def test_the_texts_follow_the_language(
    qapp: QApplication,
    window: SolidificationComparisonWindow,
    files: dict[str, Path],
    switcher: LanguageSwitcher,
) -> None:
    _open(qapp, window, 0, files["base"])
    _open(qapp, window, 1, files["no riser, hotter"])
    english = _texts(window.results_table)
    switcher.set_language("pl")
    qapp.processEvents()
    assert window.windowTitle() == "Porównanie wyników symulacji krzepnięcia"
    assert _texts(window.inputs_table) == [
        ("Bryła: top", "Nadlew, fictitious_alloy, 3,375 cm³", "brak w tej symulacji"),
        ("Temperatura zalewania", "726,85 °C", "776,85 °C"),
    ]
    polish = _texts(window.results_table)
    assert polish[0][1:] == tuple(text.replace(".", ",") for text in english[0][1:])
    switcher.set_language("en")
    qapp.processEvents()
    assert _texts(window.results_table) == english


@pytest.mark.parametrize("language", ["en", "pl"])
def test_every_kind_of_row_cell_and_note_has_a_text(
    window: SolidificationComparisonWindow, switcher: LanguageSwitcher, language: str
) -> None:
    from mrfoundry.app.solidification_rows import time_cell

    switcher.set_language(language)
    name = "x {run} <b>"  # a name is neither a format nor markup
    for word in Word:
        for category in (None, *MaterialCategory):
            cell = Cell(word, "1", "2", 3, category, time_cell(90.0))
            text = window.cell_text(cell)
            assert text
            assert "{" not in text
    cell = Cell(Word.UNKNOWN)
    for kind in InputKind:
        title, *_cells = window.input_texts(InputRow(kind, cell, cell, name, "enthalpy_j_per_kg"))
        assert title.replace(name, "")
        assert "{" not in title.replace(name, "")
    for result in ResultKind:
        assert window.result_texts(ResultRow(result, cell, cell, name=name))[0]
    for note in NoteKind:
        for runs in ((0, 1), (1,)):
            text = window._note_text(Note(note, runs, ("1", "2"), time_cell(90.0)))
            assert text
            assert "{" not in text


def test_the_window_is_not_too_large_for_a_small_screen(
    qapp: QApplication, window: SolidificationComparisonWindow, files: dict[str, Path]
) -> None:
    """With the most notes that two files gave here, at a width of 1280 px."""
    _open(qapp, window, 0, files["coarse"])
    _open(qapp, window, 1, files["version 2"])
    window.resize(1200, 100)
    qapp.processEvents()
    assert window.height() == window.minimumHeight()
    assert window.height() < 640
    for label in (window.notes_label, *window.file_labels):
        assert label.height() >= label.heightForWidth(label.width())


def test_a_long_file_name_does_not_make_the_window_wider(
    qapp: QApplication,
    window: SolidificationComparisonWindow,
    files: dict[str, Path],
    tmp_path: Path,
) -> None:
    before = window.minimumSizeHint().width()
    path = Path(shutil.copy(files["base"], tmp_path / f"{'long_name_' * 15}.h5"))
    _open(qapp, window, 0, path)
    qapp.processEvents()
    assert window.minimumSizeHint().width() == before


def test_no_shortcut_letter_is_used_twice(
    window: SolidificationComparisonWindow, switcher: LanguageSwitcher
) -> None:
    for language in ("en", "pl"):
        switcher.set_language(language)
        texts: list[Any] = [button.text() for button in window.open_buttons]
        assert [text[text.index("&") + 1] for text in texts] == ["A", "B"]


def test_two_files_from_outside_take_the_place_of_those_shown(
    qapp: QApplication, window: SolidificationComparisonWindow, files: dict[str, Path]
) -> None:
    first, second, third = files["base"], files["coarse"], files["unfinished"]
    _open(qapp, window, 0, third)
    _open(qapp, window, 1, third)
    assert window.open_files(first, second)
    assert not window.open_files(second, first)  # one file is being read
    _wait(qapp, lambda: not window.is_busy)
    assert window.paths == (first, second)
    assert window.comparison is not None


def test_a_first_file_from_outside_that_cannot_be_read_is_named(
    qapp: QApplication,
    window: SolidificationComparisonWindow,
    files: dict[str, Path],
    tmp_path: Path,
) -> None:
    _open(qapp, window, 0, files["base"])
    _open(qapp, window, 1, files["coarse"])
    assert window.open_files(tmp_path / "gone.h5", files["base"])
    _wait(qapp, lambda: not window.is_busy)
    assert window.paths == (None, None)  # no run of before beside the message
    assert "gone.h5 was not opened" in window.message_text()
