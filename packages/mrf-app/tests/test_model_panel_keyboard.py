"""The texts of the model panel: selectable and copyable (#779), shown as plain text (#1001)."""

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QTextDocument
from PySide6.QtWidgets import QApplication, QLabel

from mrfoundry.app import mesh_numbers as mesh_numbers_module
from mrfoundry.app.model_panel import ModelPanel
from mrfoundry.app.touching_faces import TouchingFaces
from mrfoundry.geometry import ImportWarning, ImportWarningCode
from mrfoundry.project import ProvenanceStep
from mrfoundry.workflow import IMPORT_STEP_NAME

pytestmark = pytest.mark.gui


@pytest.fixture(autouse=True)
def _fake_meshes_are_one_body(monkeypatch: pytest.MonkeyPatch) -> None:
    """The fake meshes of these tests carry no triangles; they stand for a single body."""
    monkeypatch.setattr(
        mesh_numbers_module, "kept_touching_faces", lambda mesh: TouchingFaces.NOT_FOUND
    )


@pytest.fixture
def model_panel(qapp: QApplication) -> Iterator[ModelPanel]:
    panel = ModelPanel()
    yield panel
    panel.deleteLater()


@pytest.mark.parametrize("name", ["info_label", "warnings_label"])
def test_label_text_is_selectable_by_mouse_and_keyboard(model_panel: ModelPanel, name: str) -> None:
    label: QLabel = getattr(model_panel, name)
    flags = label.textInteractionFlags()
    assert flags & Qt.TextInteractionFlag.TextSelectableByMouse
    assert flags & Qt.TextInteractionFlag.TextSelectableByKeyboard
    # Qt gives a keyboard-selectable label only click focus; Tab must reach it too, while it
    # shows text (an empty label is no Tab stop, #1257).
    label.setText("Text")
    assert label.focusPolicy() & Qt.FocusPolicy.TabFocus


# -- a file name that looks like markup (issue #1001) -----------------------------------

_MARKUP_NAMES = ["block&lt;v2.stl", "a<b>c.stl"]


@dataclass(frozen=True)
class _UnknownCode:
    """A warning code the panel has no translated message for (hashable, like the enum)."""

    value: str


def _import_result(name: str, warnings: list[Any]) -> Any:
    """A stand-in with the attributes ``ModelPanel`` reads from an ``ImportResult``."""
    mesh = SimpleNamespace(
        is_watertight=True,
        volume_m3=1e-3,
        area_m2=0.01,
        extent_m=np.array([0.1, 0.08, 0.05]),
        faces=np.zeros((12, 3), dtype=int),
    )
    return SimpleNamespace(
        mesh=mesh,
        source_path=Path(name),
        reader="stl",
        source_unit="mm",
        warnings=warnings,
        provenance=ProvenanceStep(name=IMPORT_STEP_NAME, timestamp=datetime.now(UTC)),
    )


def _raw_warning(message: str) -> Any:
    """A warning the panel shows by its own text (no translated message for its code)."""
    return SimpleNamespace(code=_UnknownCode("no_such_import_warning"), message=message)


@pytest.mark.parametrize("name", ["info_label", "warnings_label"])
def test_label_text_is_plain_text(model_panel: ModelPanel, name: str) -> None:
    label: QLabel = getattr(model_panel, name)
    assert label.textFormat() == Qt.TextFormat.PlainText


@pytest.mark.parametrize("file_name", _MARKUP_NAMES)
def test_the_file_name_is_shown_literally_on_its_own_line(
    model_panel: ModelPanel, file_name: str
) -> None:
    model_panel.set_result(_import_result(file_name, []))
    label = model_panel.info_label
    lines = label.text().split("\n")
    assert len(lines) > 1
    assert f"File: {file_name}" in lines
    # A label read as rich text would join its lines into one.
    plain = QLabel(model_panel)
    plain.setTextFormat(Qt.TextFormat.PlainText)
    plain.setWordWrap(True)
    plain.setText("x")
    assert label.heightForWidth(2000) >= len(lines) * plain.heightForWidth(2000)


@pytest.mark.parametrize("file_name", _MARKUP_NAMES)
def test_a_warning_that_names_the_file_is_shown_literally(
    model_panel: ModelPanel, file_name: str
) -> None:
    raw = f"{file_name} declares no length unit"
    unknown = _raw_warning(raw)
    known = ImportWarning(ImportWarningCode.UNIT_UNKNOWN, raw)
    model_panel.set_result(_import_result(file_name, [unknown, known]))

    assert f"• {raw}" in model_panel.warnings_label.text().split("\n")
    # The tool tip is rich text by necessity; it must still read as the raw messages.
    document = QTextDocument()
    document.setHtml(model_panel.warnings_label.toolTip())
    assert document.toPlainText() == f"{raw}\n{raw}"


def test_a_long_warning_wraps_in_the_tool_tip(model_panel: ModelPanel) -> None:
    raw = " ".join(["word"] * 100)
    model_panel.set_result(_import_result("block.stl", [_raw_warning(raw)]))
    document = QTextDocument()
    document.setHtml(model_panel.warnings_label.toolTip())
    one_line = document.idealWidth()
    document.setTextWidth(one_line / 4)
    layout = document.firstBlock().layout()
    assert layout is not None
    assert layout.lineCount() > 1


def test_without_a_model_there_is_no_tool_tip(model_panel: ModelPanel) -> None:
    model_panel.set_result(None)
    assert model_panel.warnings_label.toolTip() == ""
