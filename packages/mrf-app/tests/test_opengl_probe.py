"""``probe_opengl``: the switch that turns the 3D view off, and the result shape without a GPU."""

import pytest
from PySide6.QtGui import QGuiApplication, QSurfaceFormat
from PySide6.QtWidgets import QApplication

from mrfoundry.app.opengl import (
    DISABLE_3D_VIEW_ENV,
    REQUIRED_OPENGL_VERSION,
    probe_opengl,
    required_surface_format,
)


def test_the_environment_switch_disables_the_3d_view_without_touching_qt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(DISABLE_3D_VIEW_ENV, "1")
    status = probe_opengl()  # needs no QGuiApplication when disabled
    assert not status.available
    assert DISABLE_3D_VIEW_ENV in status.reason


def test_the_switch_only_reacts_to_the_value_one(monkeypatch: pytest.MonkeyPatch) -> None:
    QApplication.instance() or QApplication([])
    monkeypatch.setenv(DISABLE_3D_VIEW_ENV, "0")
    assert DISABLE_3D_VIEW_ENV not in probe_opengl().reason


def test_the_required_format_is_desktop_opengl_core_profile() -> None:
    fmt = required_surface_format()
    assert (fmt.majorVersion(), fmt.minorVersion()) == tuple(
        int(part) for part in REQUIRED_OPENGL_VERSION.split(".")
    )
    assert fmt.profile() == QSurfaceFormat.OpenGLContextProfile.CoreProfile
    assert fmt.renderableType() == QSurfaceFormat.RenderableType.OpenGL


def test_probe_returns_a_reason_whatever_the_machine_offers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    QApplication.instance() or QApplication([])
    assert QGuiApplication.instance() is not None
    monkeypatch.delenv(DISABLE_3D_VIEW_ENV, raising=False)
    status = probe_opengl()
    assert status.reason  # always says why not, or which implementation was found
    if status.available:
        assert status.reason.startswith("OpenGL ")
