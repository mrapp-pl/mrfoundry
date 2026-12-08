"""Coverage gaps (round 3, L9) for ``mrfoundry.app.logging_setup``: thread hook edge cases and
replacing only the handlers this module added."""

import logging
import sys
import threading
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest

from mrfoundry.app import logging_setup
from mrfoundry.app.logging_setup import (
    ROOT_LOGGER_NAME,
    configure_file_logging,
    install_excepthooks,
)


@pytest.fixture(autouse=True)
def _restore_project_logger() -> Iterator[None]:
    logger = logging.getLogger(ROOT_LOGGER_NAME)
    handlers, level = list(logger.handlers), logger.level
    yield
    for handler in list(logger.handlers):
        if handler not in handlers:
            logger.removeHandler(handler)
            handler.close()
    logger.handlers[:] = handlers
    logger.setLevel(level)


def _flush() -> None:
    for handler in logging.getLogger(ROOT_LOGGER_NAME).handlers:
        handler.flush()


def _install_with_previous_thread_hook(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, calls: list[object]
) -> Path:
    monkeypatch.setattr(sys, "excepthook", lambda *exc_info: calls.append("main"))
    monkeypatch.setattr(threading, "excepthook", lambda args: calls.append(args))
    monkeypatch.setattr(logging_setup, "_hooks_installed", False)
    path = configure_file_logging(tmp_path)
    install_excepthooks()
    return path


def test_thread_hook_without_an_exception_only_calls_the_previous_hook(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[object] = []
    path = _install_with_previous_thread_hook(monkeypatch, tmp_path, calls)
    args = SimpleNamespace(exc_type=None, exc_value=None, exc_traceback=None, thread=None)

    threading.excepthook(args)  # type: ignore[arg-type]

    _flush()
    assert calls == [args]
    assert "uncaught exception" not in path.read_text(encoding="utf-8")


def test_thread_hook_names_a_thread_that_is_not_known(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[object] = []
    path = _install_with_previous_thread_hook(monkeypatch, tmp_path, calls)
    error = ValueError("orphan thread failed")
    args = SimpleNamespace(
        exc_type=ValueError, exc_value=error, exc_traceback=error.__traceback__, thread=None
    )

    threading.excepthook(args)  # type: ignore[arg-type]

    _flush()
    text = path.read_text(encoding="utf-8")
    assert "CRITICAL mrfoundry.uncaught: uncaught exception in thread unknown" in text
    assert "ValueError: orphan thread failed" in text
    assert calls == [args]


def test_repeated_setup_replaces_only_its_own_handlers(tmp_path: Path) -> None:
    logger = logging.getLogger(ROOT_LOGGER_NAME)
    foreign = logging.StreamHandler()
    logger.addHandler(foreign)

    configure_file_logging(tmp_path / "first")
    configure_file_logging(tmp_path / "second")

    owned = [h for h in logger.handlers if getattr(h, logging_setup._OWN_HANDLER_ATTRIBUTE, False)]
    assert len(owned) == 1
    assert foreign in logger.handlers
    assert logger.handlers.count(foreign) == 1
    logger.removeHandler(foreign)
