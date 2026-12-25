"""Opening a project whose STEP model has a placement that is refused today (#2165).

Before #1892 and #1930 the STEP reader applied such a placement wrong without a message, so an
older project holds the analyses of a wrong shape. The dialog has to say so. The projects are
built in ``tmp_path`` from a generated assembly, with the model file an old version would have
stored; no CAD files are committed.
"""

import re
import time
import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from mrfoundry.app import i18n
from mrfoundry.app.cli import main
from mrfoundry.app.error_texts import describe_error
from mrfoundry.geometry.model_readers import ModelImportError
from mrfoundry.project import load_project, save_project

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow

pytestmark = pytest.mark.gui

_WAIT_TIMEOUT_S = 120.0
_POLL_INTERVAL_S = 0.001
_NEUTRAL_TEXT = "The casting model could not be imported. See the details."
_WRONG_SHAPE_TEXT = (
    "The STEP model in the project places a shape with a transformation that earlier versions of "
    "mrFOUNDRY read incorrectly. Any results stored in the project were calculated from a wrong "
    "shape: do not use them. Export the model again from CAD as one part, or without scaled or "
    "mirrored placements, and create a new project from it. See the details."
)
_REFUSED = "STEP file places a shape with a transformation OCCT does not apply correctly (1 found, "

# Places a component with scale 2, as in test_step_mapped_item_transform.py of mrf-cad.
_SCALED_PLACEMENT = "CARTESIAN_TRANSFORMATION_OPERATOR_3D('','','',#9011,#9012,#9014,2.,#9013)"
_SCALED_PLACEMENT_DATA = """\
#9011 = DIRECTION('',(1.,0.,0.));
#9012 = DIRECTION('',(0.,1.,0.));
#9013 = DIRECTION('',(0.,0.,1.));
#9014 = CARTESIAN_POINT('',(500.,0.,0.));
"""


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
    _finish_job(created, qapp)
    created.set_language("en")
    dispose_window(qapp, created)


@pytest.fixture
def dialogs(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str, str]]:
    """Title, text and details of each error dialog."""
    from PySide6.QtWidgets import QMessageBox

    shown: list[tuple[str, str, str]] = []
    monkeypatch.setattr(
        QMessageBox,
        "exec",
        lambda box: shown.append((box.windowTitle(), box.text(), box.detailedText())),
    )
    return shown


def _finish_job(window: "MainWindow", qapp: "QApplication") -> None:
    deadline = time.monotonic() + _WAIT_TIMEOUT_S
    while window.is_busy:
        assert time.monotonic() < deadline, "the background job did not finish"
        qapp.processEvents()
        time.sleep(_POLL_INTERVAL_S)


def _assembly(tmp_path: Path) -> Path:
    """The STEP file of two boxes in an assembly."""
    from OCP.BRep import BRep_Builder
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
    from OCP.gp import gp_Trsf, gp_Vec
    from OCP.TopLoc import TopLoc_Location
    from OCP.TopoDS import TopoDS_Compound

    from mrfoundry.cad import write_step

    box = BRepPrimAPI_MakeBox(0.1, 0.2, 0.3).Shape()
    builder, compound = BRep_Builder(), TopoDS_Compound()
    builder.MakeCompound(compound)
    for x_m in (0.5, 5.0):
        placement = gp_Trsf()
        placement.SetTranslation(gp_Vec(x_m, 0.0, 0.0))
        builder.Add(compound, box.Moved(TopLoc_Location(placement)))
    model = tmp_path / "asm.step"
    write_step(compound, model)
    return model


def _with_scaled_placement(text: str) -> str:
    """The STEP file ``text`` with the first box placed with scale 2."""
    text, count = re.subn(
        r"= ITEM_DEFINED_TRANSFORMATION\([^;]*;", f"= {_SCALED_PLACEMENT};", text, count=1
    )
    end = "ENDSEC;\nEND-ISO"
    assert count == 1, "write_step changed the layout this test edits"
    assert text.count(end) == 1
    return text.replace(end, f"{_SCALED_PLACEMENT_DATA}{end}")


def _project_with_model(tmp_path: Path, edit: Callable[[str], str]) -> Path:
    """A project of the assembly whose stored model is then changed by ``edit``."""
    project = tmp_path / "old.mrcast"
    assert main(["import", str(_assembly(tmp_path)), "-o", str(project)]) == 0
    loaded = load_project(project)
    files = dict(loaded.files)
    files["input/asm.step"] = edit(files["input/asm.step"].decode("latin-1")).encode("latin-1")
    save_project(loaded.project, project, files, provenance=loaded.provenance)
    return project


def _polish(source: str) -> str:
    """The Polish translation of an error text, read from the ``.ts`` file."""
    root = ET.parse(Path(i18n.__path__[0]) / "mrfoundry_app_pl.ts").getroot()
    (translation,) = (
        message.findtext("translation", "")
        for context in root.iter("context")
        if context.findtext("name") == "ErrorTexts"
        for message in context.iter("message")
        if message.findtext("source") == source
    )
    return translation


def test_the_dialog_says_that_the_stored_results_are_of_a_wrong_shape(
    window: "MainWindow",
    qapp: "QApplication",
    tmp_path: Path,
    dialogs: list[tuple[str, str, str]],
) -> None:
    project = _project_with_model(tmp_path, _with_scaled_placement)

    for language in ("en", "pl"):
        window.set_language(language)
        assert window.open_project(project)
        _finish_job(window, qapp)

    (title, english, details), (_, polish, polish_details) = dialogs
    assert title == "Cannot open project"
    assert english == f"The project old.mrcast could not be opened:\n{_WRONG_SHAPE_TEXT}"
    translation = _polish(_WRONG_SHAPE_TEXT)
    assert translation
    assert translation != _WRONG_SHAPE_TEXT
    assert polish.endswith(f":\n{translation}")
    assert details.startswith(f"ModelImportError: {_REFUSED}")
    assert details.endswith("the geometry would be wrong: input/asm.step")
    assert polish_details == details


def test_another_refused_step_model_of_a_project_keeps_its_text(
    window: "MainWindow",
    qapp: "QApplication",
    tmp_path: Path,
    dialogs: list[tuple[str, str, str]],
) -> None:
    def damage(text: str) -> str:
        damaged, count = re.subn(r"CARTESIAN_POINT\('',\([^)]*\)", "CARTESIAN_POINT('',(NaN", text)
        assert count
        return damaged

    assert window.open_project(_project_with_model(tmp_path, damage))
    _finish_job(window, qapp)

    ((title, text, details),) = dialogs
    assert title == "Cannot open project"
    assert text == f"The project old.mrcast could not be opened:\n{_NEUTRAL_TEXT}"
    assert details.startswith("ModelImportError: STEP file has syntax errors")


def test_the_same_model_opened_without_a_project_keeps_its_text(
    window: "MainWindow",
    qapp: "QApplication",
    tmp_path: Path,
    dialogs: list[tuple[str, str, str]],
) -> None:
    # No results are stored anywhere, so the dialog must not speak of a project.
    model = _assembly(tmp_path)
    text = _with_scaled_placement(model.read_text(encoding="latin-1"))
    model.write_text(text, encoding="latin-1", newline="")

    assert window.load_model(model)
    _finish_job(window, qapp)
    assert window.create_project(model, None, tmp_path / "new.mrcast")
    _finish_job(window, qapp)

    assert [title for title, _, _ in dialogs] == ["Cannot open model"] * 2
    for _, shown, details in dialogs:
        assert shown.endswith(f":\n{_NEUTRAL_TEXT}")
        assert details.startswith(f"ModelImportError: {_REFUSED}")


def test_a_file_name_with_the_words_of_the_reason_does_not_change_the_text(
    qapp: "QApplication",
) -> None:
    error = ModelImportError(f"cannot parse STL file input/{_REFUSED}.stl: damaged")

    assert describe_error(error, opening_project=True) == _NEUTRAL_TEXT
