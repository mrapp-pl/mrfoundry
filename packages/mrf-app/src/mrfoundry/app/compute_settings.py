"""How many threads and how much memory computations may use, remembered in ``QSettings``.

:class:`ComputeSettings` holds what the user chose: the number of threads (or all available)
and the memory mode of :mod:`mrfoundry.app.compute_budget`. :func:`load_compute_settings` and
:func:`save_compute_settings` read and write it in a ``QSettings`` the caller gives, and
:func:`threads_to_use` turns the stored number into the threads to use on this computer. No
dialog and no analysis uses them yet.

Each field is stored as text under one key: a decimal number, or a word for "all available"
and for the maximum mode. Text reads back the same from an INI file and from the Windows
registry, whatever the size of the number. A stored value that is missing, damaged or out of
range (for example written by hand or by another version) reads as the default of its field;
the other field is not affected. A number of threads above what this computer has is not
damaged: it may come from a settings file moved from another computer, so it loads as it is
and :func:`threads_to_use` reduces it with a warning (AGENTS.md rule 11).

When a change cannot be written to the settings file (for example a read-only configuration
folder or a full disk), a warning names the file and the keys, and the function returns
normally, as in :mod:`mrfoundry.app.profile_setting`.

The module does not import Qt at import time: only :func:`save_compute_settings` imports it,
when called.
"""

from __future__ import annotations

import logging
import sys
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from mrfoundry.app.compute_budget import MAXIMUM, BudgetMode, CustomBudget

if TYPE_CHECKING:
    from PySide6.QtCore import QSettings

__all__ = [
    "MEMORY_SETTINGS_KEY",
    "THREADS_SETTINGS_KEY",
    "ComputeSettings",
    "ThreadChoice",
    "load_compute_settings",
    "save_compute_settings",
    "threads_to_use",
]

THREADS_SETTINGS_KEY: Final = "compute/threads"
"""QSettings key that stores the number of threads, or ``all``."""

MEMORY_SETTINGS_KEY: Final = "compute/memory_budget_bytes"
"""QSettings key that stores the custom memory budget in bytes, or ``maximum``."""

_ALL_THREADS: Final = "all"

_log = logging.getLogger(__name__)


@dataclass(frozen=True)
class ComputeSettings:
    """What the user chose for computations; the defaults are used until they choose.

    Raises:
        TypeError: ``threads`` or a custom budget is not an ``int`` (``bool`` included), or
            ``memory_mode`` is not a known mode.
        ValueError: ``threads`` or a custom budget is below 1 or above ``sys.maxsize``.
    """

    threads: int | None = None
    """The number of threads, or ``None`` for all available."""

    memory_mode: BudgetMode = MAXIMUM
    """:data:`~mrfoundry.app.compute_budget.MAXIMUM` or a custom budget in bytes."""

    def __post_init__(self) -> None:
        if self.threads is not None:
            _check_count("threads", self.threads)
        if isinstance(self.memory_mode, CustomBudget):
            _check_count("CustomBudget.requested_bytes", self.memory_mode.requested_bytes)
        elif self.memory_mode != MAXIMUM:
            raise TypeError(f"unknown memory budget mode: {self.memory_mode!r}")


@dataclass(frozen=True)
class ThreadChoice:
    """The result of :func:`threads_to_use`."""

    threads: int
    """The threads to use: at least 1 and at most the available count."""

    warning: str | None = None
    """Why fewer threads than chosen are used, in plain text, or ``None`` when they are not."""


def load_compute_settings(settings: QSettings) -> ComputeSettings:
    """Return the choice stored in ``settings``; never raises for a bad stored value.

    A field whose stored value is missing, damaged or out of range has its default.
    """
    requested_bytes = _stored_count(_read(settings, MEMORY_SETTINGS_KEY))
    return ComputeSettings(
        threads=_stored_count(_read(settings, THREADS_SETTINGS_KEY)),
        memory_mode=MAXIMUM if requested_bytes is None else CustomBudget(requested_bytes),
    )


def save_compute_settings(settings: QSettings, compute: ComputeSettings) -> None:
    """Store ``compute`` in ``settings`` so it is used on the next start.

    A failed write to the settings file logs a warning and returns normally.
    """
    threads = _ALL_THREADS if compute.threads is None else str(compute.threads)
    mode = compute.memory_mode
    memory = str(mode.requested_bytes) if isinstance(mode, CustomBudget) else MAXIMUM
    settings.setValue(THREADS_SETTINGS_KEY, threads)
    settings.setValue(MEMORY_SETTINGS_KEY, memory)
    _sync(settings, compute)


def threads_to_use(compute: ComputeSettings, *, available_threads: int) -> ThreadChoice:
    """Return the threads a computation uses when ``available_threads`` are available.

    All available threads when no number was chosen, else the chosen number, reduced to
    ``available_threads`` with a warning when it is larger.

    Raises:
        TypeError: ``available_threads`` is not an ``int`` (``bool`` included).
        ValueError: ``available_threads`` is below 1 or above ``sys.maxsize``.
    """
    _check_count("available_threads", available_threads)
    if compute.threads is None:
        return ThreadChoice(available_threads)
    if compute.threads > available_threads:
        return ThreadChoice(
            available_threads,
            warning=(
                f"the chosen number of threads ({compute.threads}) is above the number "
                f"available ({available_threads}); {available_threads} will be used"
            ),
        )
    return ThreadChoice(compute.threads)


def _read(settings: QSettings, key: str) -> object:
    """Return the value stored under ``key``, or ``None`` when it cannot be read.

    PySide raises ``RuntimeError`` for a damaged entry that holds a Python object. Qt reads
    the entries of a section together, so the error of one key can come up at the first read
    of another one, and only there: a second read gives the value of ``key`` itself.
    """
    try:
        return settings.value(key)
    except RuntimeError:
        try:
            return settings.value(key)
        except RuntimeError:
            return None


def _stored_count(value: object) -> int | None:
    """Return the stored ``value`` as a count, or ``None`` when it is not a valid one.

    ``None`` also stands for the two words of :func:`save_compute_settings`, because both mean
    the default. A plain ``int`` is accepted too (a number in the Windows registry).
    """
    if isinstance(value, str) and value.isascii() and value.isdigit():
        try:
            value = int(value)
        except ValueError:  # more digits than Python converts
            return None
    try:
        return _check_count("stored value", value)
    except (TypeError, ValueError):
        return None


def _check_count(name: str, value: object) -> int:
    """Return ``value`` when it is an ``int`` from 1 to ``sys.maxsize``, else raise.

    ``sys.maxsize`` is the largest size Python can address on this platform, so no real
    number of bytes or threads is above it.
    """
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be an int, not {type(value).__name__}")
    if not 1 <= value <= sys.maxsize:
        raise ValueError(f"{name} must be from 1 to {sys.maxsize}")
    return value


def _sync(settings: QSettings, compute: ComputeSettings) -> None:
    """Write ``settings`` to its file; log a warning when ``compute`` did not reach it.

    The same rule as ``profile_setting._sync``: the status of a ``QSettings`` object keeps its
    first error for the life of the object, so when it is not ``NoError``, fresh settings on the
    same file decide. For an INI file they try to write the changes still pending again when
    they are created, so their status tells whether this write reached the file; where nothing
    is shared (the Windows registry), reading the choice back does.
    """
    from PySide6.QtCore import QSettings

    settings.sync()
    if settings.status() == QSettings.Status.NoError:
        return
    check = QSettings(settings.fileName(), settings.format())
    status = check.status()
    if status == QSettings.Status.NoError and load_compute_settings(check) == compute:
        return
    if status == QSettings.Status.NoError:
        status = settings.status()
    _log.warning(
        "the settings file %s reports %s after saving the computation settings (%s, %s); "
        "the change may be lost at the next start",
        settings.fileName(),
        status.name,
        THREADS_SETTINGS_KEY,
        MEMORY_SETTINGS_KEY,
    )
