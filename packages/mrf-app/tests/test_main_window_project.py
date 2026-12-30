"""Loading, creating, opening and saving (:mod:`mrfoundry.app.main_window_project`).

What the operations do is tested with their features, for example in ``test_app_projects.py``
and ``test_background_jobs.py``; these tests check that the ``MainWindow`` members delegate to
the module, that the module starts its jobs and handles
their results through the window members, in the same order as before.
"""

from collections.abc import Callable, Iterator
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow

pytestmark = pytest.mark.gui

_MODEL = Path("model.stl")
_PROJECT = Path("casting.mrcast")
_ERROR = OSError("disk full")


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


def _then() -> None:
    """Stand for the work that goes on after a save."""


@pytest.mark.parametrize(
    ("method", "function", "args", "kwargs"),
    [
        ("load_model", "load_model", (_MODEL, "mm"), {}),
        ("_on_model_imported", "on_model_imported", ("a result",), {}),
        ("create_project", "create_project", (_MODEL, "mm", _PROJECT), {"overwrite": True}),
        ("_on_project_created", "on_project_created", ("a project",), {}),
        (
            "_on_create_project_failed",
            "on_create_project_failed",
            (_MODEL, _PROJECT, _ERROR),
            {},
        ),
        ("open_project", "open_project", (_PROJECT,), {}),
        ("_on_open_project_read", "on_open_project_read", (True, "a project"), {}),
        ("_on_project_opened", "on_project_opened", ("a project",), {}),
        ("save_current_project", "save_current_project", (_then,), {}),
        ("_on_project_saved", "on_project_saved", (_PROJECT, "a project"), {}),
        ("_refresh_project", "refresh_project", ("a project",), {}),
    ],
)
def test_every_project_method_delegates_to_the_module(
    window: "MainWindow",
    monkeypatch: pytest.MonkeyPatch,
    method: str,
    function: str,
    args: tuple[object, ...],
    kwargs: dict[str, object],
) -> None:
    from mrfoundry.app import main_window_project

    calls: list[tuple[tuple[object, ...], dict[str, object]]] = []

    def record(*received: object, **named: object) -> bool:
        calls.append((received, named))
        return True

    with monkeypatch.context() as patch:
        patch.setattr(main_window_project, function, record)
        result = getattr(window, method)(*args, **kwargs)
    assert calls == [((window, *args), kwargs)]
    # The handlers of a job return nothing; the operations return whether the job started.
    assert result is (None if method.startswith("_") else True)


def _handler(handler: Any) -> tuple[object, ...]:
    """Return the function of a job handler, its bound arguments and its keywords."""
    if isinstance(handler, partial):
        return handler.func, handler.args, handler.keywords
    return handler, (), {}


@pytest.mark.parametrize(
    (
        "start",
        "kind",
        "job",
        "job_args",
        "job_kwargs",
        "success",
        "success_args",
        "failure",
        "failure_args",
    ),
    [
        (
            lambda window: window.load_model(_MODEL, "mm"),
            "import",
            "import_model",
            (_MODEL, "mm"),
            {},
            "_on_model_imported",
            (),
            "_show_import_error",
            (_MODEL,),
        ),
        (
            lambda window: window.create_project(_MODEL, "mm", _PROJECT, overwrite=True),
            "create_project",
            "create_project",
            (_MODEL, "mm", _PROJECT),
            {"overwrite": True},
            "_on_project_created",
            (),
            "_on_create_project_failed",
            (_MODEL, _PROJECT),
        ),
        (
            # The confirmation was given for the name without the suffix, so it is dropped.
            lambda window: window.create_project(_MODEL, "mm", Path("casting"), overwrite=True),
            "create_project",
            "create_project",
            (_MODEL, "mm", _PROJECT),
            {"overwrite": False},
            "_on_project_created",
            (),
            "_on_create_project_failed",
            (_MODEL, _PROJECT),
        ),
        (
            lambda window: window.open_project(_PROJECT),
            "open_project",
            "open_project",
            (_PROJECT,),
            {},
            "_on_open_project_read",
            (True,),
            "_on_open_project_failed",
            (_PROJECT,),
        ),
    ],
    ids=["load", "create", "create-without-suffix", "open"],
)
def test_an_operation_starts_its_background_job_through_the_window(
    window: "MainWindow",
    monkeypatch: pytest.MonkeyPatch,
    start: Callable[["MainWindow"], bool],
    kind: str,
    job: str,
    job_args: tuple[object, ...],
    job_kwargs: dict[str, object],
    success: str,
    success_args: tuple[object, ...],
    failure: str,
    failure_args: tuple[object, ...],
) -> None:
    from mrfoundry.app import background_jobs

    started: list[tuple[str, Any, object, object]] = []

    def start_job(kind: str, job: object, *, on_success: object, on_failure: object) -> bool:
        started.append((kind, job, on_success, on_failure))
        return True

    with monkeypatch.context() as patch:
        patch.setattr(window, "_start_job", start_job)
        assert start(window)
    [(started_kind, started_job, on_success, on_failure)] = started
    assert started_kind == kind
    assert started_job.func is getattr(background_jobs, job)
    assert started_job.args == (*job_args, window._reader_registry)
    assert started_job.keywords == job_kwargs
    assert _handler(on_success) == (getattr(window, success), success_args, {})
    assert _handler(on_failure) == (getattr(window, failure), failure_args, {})


@pytest.mark.parametrize("starts", [True, False])
def test_a_save_keeps_the_work_after_it_only_when_its_job_starts(
    window: "MainWindow", monkeypatch: pytest.MonkeyPatch, starts: bool
) -> None:
    from mrfoundry.app import background_jobs, main_window_project
    from mrfoundry.app.main_window import JOB_SAVE_PROJECT

    committed, saved = object(), object()
    started: list[tuple[str, Any, object, object]] = []

    def start_job(kind: str, job: object, *, on_success: object, on_failure: object) -> bool:
        started.append((kind, job, on_success, on_failure))
        return starts

    assert not window.save_current_project(_then)  # no project is open
    with monkeypatch.context() as patch:
        patch.setattr(window, "_start_job", start_job)
        patch.setattr(window, "_loaded_project", object())
        patch.setattr(window, "_saved_project", saved)
        patch.setattr(window, "_project_path", _PROJECT)
        patch.setattr(window, "_after_save", None)
        # A typed but not yet accepted offset changes the held project before it is read.
        patch.setattr(
            window.parting_plane_panel,
            "commit_pending_input",
            lambda: setattr(window, "_loaded_project", committed),
        )
        assert window.save_current_project(_then) is starts
        assert window._after_save is (_then if starts else None)
    [(kind, job, on_success, on_failure)] = started
    assert kind == JOB_SAVE_PROJECT
    assert job.func is background_jobs.save_project
    assert job.args == (_PROJECT, committed)
    assert job.keywords == {"base": saved, "accepted": ()}
    assert _handler(on_success) == (window._on_project_saved, (_PROJECT,), {})
    assert _handler(on_failure) == (
        main_window_project._on_save_failed,
        (window, _PROJECT, _then),
        {},
    )
    shown: list[tuple[object, ...]] = []
    with monkeypatch.context() as patch:
        patch.setattr(
            window, "_show_project_error", lambda *args, saving: shown.append((*args, saving))
        )
        _handler(on_failure)[0](window, _PROJECT, _then, _ERROR)  # type: ignore[operator]
    assert shown == [(_PROJECT, _ERROR, True)]


def test_no_operation_starts_while_a_job_runs(
    window: "MainWindow", monkeypatch: pytest.MonkeyPatch
) -> None:
    from mrfoundry.app.main_window import MainWindow

    started: list[object] = []
    with monkeypatch.context() as patch:
        patch.setattr(MainWindow, "is_busy", property(lambda _window: True))
        patch.setattr(window, "_start_job", lambda *args, **_handlers: started.append(args))
        patch.setattr(window, "_loaded_project", object())
        patch.setattr(window, "_project_path", _PROJECT)
        assert window.load_model(_MODEL, "mm") is False
        assert window.create_project(_MODEL, "mm", _PROJECT) is False
        assert window.open_project(_PROJECT) is False
        assert window.save_current_project() is False
    assert started == []


def test_an_opened_project_is_held_then_shown_then_remembered(
    window: "MainWindow", monkeypatch: pytest.MonkeyPatch
) -> None:
    from mrfoundry.app import background_jobs

    calls: list[tuple[object, ...]] = []
    opened = SimpleNamespace(path=_PROJECT, loaded="loaded", result="result", solid_not_stored=None)
    with monkeypatch.context() as patch:
        patch.setattr(background_jobs, "OpenedProject", SimpleNamespace)
        patch.setattr(window, "_set_project", lambda *args: calls.append(("set", *args)))
        patch.setattr(window, "_show_import", lambda *args: calls.append(("show", *args)))
        patch.setattr(window, "_remember_project", lambda *args: calls.append(("recent", *args)))
        window._on_project_created(opened)  # a created project is opened the same way
    assert calls == [("set", _PROJECT, "loaded"), ("show", "result"), ("recent", _PROJECT)]


def test_a_created_project_without_its_solid_is_opened_then_explained(
    window: "MainWindow", monkeypatch: pytest.MonkeyPatch
) -> None:
    from mrfoundry.app import background_jobs, main_window_project

    calls: list[tuple[object, ...]] = []
    opened = SimpleNamespace(path=_PROJECT, solid_not_stored=SimpleNamespace(error=_ERROR))
    with monkeypatch.context() as patch:
        patch.setattr(background_jobs, "OpenedProject", SimpleNamespace)
        patch.setattr(window, "_on_project_opened", lambda *args: calls.append(("open", *args)))
        patch.setattr(
            main_window_project, "show_error_dialog", lambda *args: calls.append(("dialog", *args))
        )
        window._on_project_created(opened)
    [first, (name, parent, title, text, error)] = calls
    assert first == ("open", opened)
    assert (name, parent, title, error) == ("dialog", window, "Solid not stored", _ERROR)
    assert isinstance(text, str)
    assert "casting.mrcast was created, but the solid" in text


def test_an_imported_model_closes_the_project_before_it_is_shown(
    window: "MainWindow", monkeypatch: pytest.MonkeyPatch
) -> None:
    from mrfoundry.app import main_window_project

    calls: list[tuple[object, ...]] = []
    result = SimpleNamespace()
    with monkeypatch.context() as patch:
        patch.setattr(main_window_project, "ImportResult", SimpleNamespace)
        patch.setattr(window, "_set_project", lambda *args: calls.append(("set", *args)))
        patch.setattr(window, "_show_import", lambda *args: calls.append(("show", *args)))
        window._on_model_imported(result)
    assert calls == [("set", None, None), ("show", result)]


def test_a_saved_project_is_refreshed_then_unmodified_then_remembered(
    window: "MainWindow", monkeypatch: pytest.MonkeyPatch
) -> None:
    from mrfoundry.app import main_window_project

    calls: list[tuple[object, ...]] = []
    loaded = SimpleNamespace()
    with monkeypatch.context() as patch:
        patch.setattr(main_window_project, "LoadedProject", SimpleNamespace)
        patch.setattr(window, "_refresh_project", lambda *args: calls.append(("refresh", *args)))
        patch.setattr(window, "_set_modified", lambda *args: calls.append(("modified", *args)))
        patch.setattr(window, "_remember_project", lambda *args: calls.append(("recent", *args)))
        patch.setattr(window, "_job_done_message", None)
        window._on_project_saved(_PROJECT, loaded)
        assert window._job_done_message == "Project saved: casting.mrcast"
    assert calls == [("refresh", loaded), ("modified", False), ("recent", _PROJECT)]


@pytest.mark.parametrize(
    ("shown", "index"),
    [(None, None), ("second", 1), ("gone", None)],
    ids=["nothing-shown", "still-stored", "no-longer-stored"],
)
def test_a_refresh_updates_the_panels_and_keeps_the_selection_silently(
    window: "MainWindow", monkeypatch: pytest.MonkeyPatch, shown: str | None, index: int | None
) -> None:
    calls: list[tuple[object, ...]] = []
    project = SimpleNamespace(casting_model=None, analyses=("first", "second"))
    loaded: Any = SimpleNamespace(project=project)
    with monkeypatch.context() as patch:
        patch.setattr(window, "_loaded_project", None)
        patch.setattr(window, "_saved_project", None)
        patch.setattr(window, "_project_path", _PROJECT)
        analysis = SimpleNamespace(record=shown, overwritten=False)
        patch.setattr(window, "_shown", None if shown is None else analysis)
        panel, steps = window.project_panel, window.workflow_steps_panel
        patch.setattr(panel, "set_project", lambda *args: calls.append(("panel", *args)))
        patch.setattr(steps, "set_project", lambda *args: calls.append(("steps", *args)))
        patch.setattr(
            window.model_panel, "set_project", lambda *args: calls.append(("model", *args))
        )
        patch.setattr(panel, "select", lambda row, *, notify: calls.append(("select", row, notify)))
        window._refresh_project(loaded)
        assert window._loaded_project is loaded
        assert window._saved_project is loaded
    assert calls == [
        ("panel", project, _PROJECT),
        ("steps", loaded),
        ("model", loaded),
        ("select", index, False),
    ]


def test_a_failed_creation_shows_the_error_of_the_step_that_failed(
    window: "MainWindow", monkeypatch: pytest.MonkeyPatch
) -> None:
    from mrfoundry.app import background_jobs

    shown: list[tuple[object, ...]] = []

    def project_error(path: Path, error: BaseException, *, saving: bool = False) -> None:
        shown.append(("project", path, error, saving))

    def import_error(path: Path, error: BaseException) -> None:
        shown.append(("import", path, error))

    with monkeypatch.context() as patch:
        patch.setattr(window, "_show_project_error", project_error)
        patch.setattr(window, "_show_import_error", import_error)
        patch.setattr(window, "_job_stage", None)
        window._on_create_project_failed(_MODEL, _PROJECT, _ERROR)
        patch.setattr(window, "_job_stage", background_jobs.STAGE_PROJECT_FILE)
        window._on_create_project_failed(_MODEL, _PROJECT, _ERROR)
    assert shown == [("import", _MODEL, _ERROR), ("project", _PROJECT, _ERROR, True)]
