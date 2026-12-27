"""Texts of the main window (:mod:`mrfoundry.app.main_window_texts`).

The texts themselves are tested with the features that show them, for example in
``test_job_elapsed_time.py`` and ``test_app_projects.py``; these tests check that the
``MainWindow`` members delegate to the module and that the module calls back through them.
"""

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow

pytestmark = pytest.mark.gui


@pytest.fixture
def window(
    qapp: "QApplication",
    tmp_path: Path,
    dispose_window: Callable[["QApplication", "MainWindow"], None],
) -> Iterator["MainWindow"]:
    from PySide6.QtCore import QSettings

    from mrfoundry.app.main import create_main_window

    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    created = create_main_window(qapp, settings, language="en", view_3d=False)
    qapp.processEvents()
    yield created
    dispose_window(qapp, created)


@pytest.mark.parametrize(
    ("method", "function", "args"),
    [
        ("window_title", "window_title", ()),
        ("stage_text", "stage_text", ("some stage",)),
        ("job_text", "job_text", ("some kind",)),
        ("job_canceled_text", "job_canceled_text", ("some kind",)),
        ("_job_message", "job_message", ()),
        ("status_text", "status_text", ()),
        ("_with_elapsed_time", "with_elapsed_time", ("Working...",)),
        ("legend_title", "legend_title", ()),
        ("view_unavailable_text", "view_unavailable_text", ()),
    ],
)
def test_every_text_method_delegates_to_the_module(
    window: "MainWindow",
    monkeypatch: pytest.MonkeyPatch,
    method: str,
    function: str,
    args: tuple[str, ...],
) -> None:
    from mrfoundry.app import main_window_texts

    calls: list[tuple[object, ...]] = []

    def record(*received: object) -> str:
        calls.append(received)
        return "the text"

    with monkeypatch.context() as patch:
        patch.setattr(main_window_texts, function, record)
        result = getattr(window, method)(*args)
    assert result == "the text"
    assert calls == [(window, *args)]


def test_the_status_text_of_a_job_is_built_through_the_window_members(
    window: "MainWindow", monkeypatch: pytest.MonkeyPatch
) -> None:
    from mrfoundry.app import main_window_texts
    from mrfoundry.app.main_window import (
        JOB_ANALYSIS,
        JOB_FEEDING_ROUTES,
        JOB_HOT_SPOT_CONVERGENCE,
        JOB_HOT_SPOTS,
        JOB_SAVE_PROJECT,
    )

    kinds = (JOB_ANALYSIS, JOB_HOT_SPOTS, JOB_HOT_SPOT_CONVERGENCE, JOB_FEEDING_ROUTES)

    with monkeypatch.context() as patch:
        patch.setattr(window, "stage_text", lambda stage: f"stage {stage}")
        patch.setattr(window, "job_text", lambda kind: f"job {kind}")
        patch.setattr(window, "_with_elapsed_time", lambda message: f"{message}, timed")
        patch.setattr(window, "_job_stage", "modulus")
        for kind in kinds:
            patch.setattr(window, "_job_status_kind", kind)
            assert main_window_texts.status_text(window) == "stage modulus, timed", kind
        patch.setattr(window, "_job_status_kind", JOB_SAVE_PROJECT)
        assert main_window_texts.status_text(window) == f"job {JOB_SAVE_PROJECT}, timed"
        patch.setattr(window, "_job_message", lambda: "message")
        assert main_window_texts.status_text(window) == "message, timed"
