"""``probe_opengl`` verdicts for every kind of context Qt can hand out, with a faked context."""

import pytest
from PySide6.QtGui import QGuiApplication, QSurfaceFormat
from PySide6.QtWidgets import QApplication

from mrfoundry.app import opengl

CORE = QSurfaceFormat.OpenGLContextProfile.CoreProfile
COMPAT = QSurfaceFormat.OpenGLContextProfile.CompatibilityProfile


class _Functions:
    def glGetString(self, _name: int) -> str:
        return "fake"


class _Surface:
    valid = True

    def setFormat(self, _fmt: object) -> None:
        pass

    def create(self) -> None:
        pass

    def isValid(self) -> bool:
        return self.valid

    def destroy(self) -> None:
        pass


def _fake_context(
    *,
    creates: bool = True,
    current: bool = True,
    version: tuple[int, int] = (3, 3),
    profile: QSurfaceFormat.OpenGLContextProfile = CORE,
    es: bool = False,
) -> type:
    class _Context:
        def setFormat(self, _fmt: object) -> None:
            pass

        def create(self) -> bool:
            return creates

        def format(self) -> QSurfaceFormat:
            fmt = QSurfaceFormat()
            fmt.setVersion(*version)
            fmt.setProfile(profile)
            return fmt

        def makeCurrent(self, _surface: object) -> bool:
            return current

        def doneCurrent(self) -> None:
            pass

        def functions(self) -> _Functions:
            return _Functions()

        def isOpenGLES(self) -> bool:
            return es

    return _Context


def _probe(monkeypatch: pytest.MonkeyPatch, **kwargs: object) -> opengl.OpenGLStatus:
    monkeypatch.delenv(opengl.DISABLE_3D_VIEW_ENV, raising=False)
    monkeypatch.setattr(opengl, "QOpenGLContext", _fake_context(**kwargs))  # type: ignore[arg-type]
    monkeypatch.setattr(opengl, "QOffscreenSurface", _Surface)
    return opengl.probe_opengl()


def test_probe_without_a_qt_application_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(opengl.DISABLE_3D_VIEW_ENV, raising=False)
    monkeypatch.setattr(QGuiApplication, "instance", staticmethod(lambda: None))
    with pytest.raises(RuntimeError, match="QGuiApplication"):
        opengl.probe_opengl()


@pytest.mark.gui
def test_a_context_that_cannot_be_created_is_unavailable(
    monkeypatch: pytest.MonkeyPatch, qapp: QApplication
) -> None:
    status = _probe(monkeypatch, creates=False)
    assert not status.available
    assert "cannot create" in status.reason


@pytest.mark.gui
def test_a_context_that_cannot_become_current_is_unavailable(
    monkeypatch: pytest.MonkeyPatch,
    qapp: QApplication,
) -> None:
    status = _probe(monkeypatch, current=False)
    assert not status.available
    assert "cannot make" in status.reason


@pytest.mark.gui
def test_opengl_es_is_unavailable(monkeypatch: pytest.MonkeyPatch, qapp: QApplication) -> None:
    status = _probe(monkeypatch, es=True)
    assert not status.available
    assert "only OpenGL ES" in status.reason


@pytest.mark.gui
def test_an_old_version_is_unavailable(monkeypatch: pytest.MonkeyPatch, qapp: QApplication) -> None:
    status = _probe(monkeypatch, version=(1, 1))
    assert not status.available
    assert "OpenGL 1.1" in status.reason


@pytest.mark.gui
def test_a_compatibility_profile_is_unavailable(
    monkeypatch: pytest.MonkeyPatch, qapp: QApplication
) -> None:
    status = _probe(monkeypatch, profile=COMPAT)
    assert not status.available
    assert "no OpenGL core profile" in status.reason


@pytest.mark.gui
def test_a_core_context_of_the_required_version_is_available(
    monkeypatch: pytest.MonkeyPatch,
    qapp: QApplication,
) -> None:
    status = _probe(monkeypatch)
    assert status.available
    assert status.reason.startswith("OpenGL 3.3 (fake, fake, fake)")
