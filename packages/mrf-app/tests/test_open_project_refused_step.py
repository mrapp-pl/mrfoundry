"""Opening a project whose STEP model is refused today (#2165, #2792, #2820).

Before #1892 and #1930 the STEP reader applied some placements wrong without a message, and before
other checks it left out a part of the model or read it with a wrong size. An older project can
hold the analyses of such a shape. The dialog has to say so. The projects are built in
``tmp_path`` from a generated assembly, with the model file an old version would have stored; no
CAD files are committed.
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
from mrfoundry.workflow import StoredModelScaleError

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
_MAYBE_WRONG_SHAPE_TEXT = (
    "The STEP model in the project was refused, because the shape read from it could be wrong or "
    "incomplete. Earlier versions of mrFOUNDRY did not refuse such a model, so any results "
    "stored in the project may come from a wrong shape: do not use them. Export the model again "
    "from CAD, as STL if STEP does not work, and create a new project from it. See the details."
)
_OTHER_SCALE_TEXT = (
    "The STEP model in the project gives another length unit or scale today than the one stored "
    "in the project. An earlier version of mrFOUNDRY may have read the model in the wrong size, "
    "or another program may have changed the project file. Any results stored in the project may "
    "have been calculated in the wrong size: do not use them. Create a new project from the STEP "
    "file, check the size of the model there and run the analysis again. See the details."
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

    builder, compound = BRep_Builder(), TopoDS_Compound()
    builder.MakeCompound(compound)
    for x_m, width_m in ((0.5, 0.1), (5.0, 0.2)):
        box = BRepPrimAPI_MakeBox(width_m, 0.2, 0.3).Shape()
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


def _replaced(text: str, pattern: str, replacement: str) -> str:
    text, count = re.subn(pattern, replacement, text, count=1)
    assert count == 1, "write_step changed the layout this test edits"
    return text


def _with_entities(text: str, entities: str) -> str:
    """The STEP file ``text`` with ``entities`` at the end of its data."""
    end = "ENDSEC;\nEND-ISO"
    assert text.count(end) == 1
    return text.replace(end, f"{entities}\n{end}")


def _with_solid(text: str, solid: str) -> str:
    """The STEP file ``text`` with the entity ``solid`` added to the solids of the first box."""
    representation = r"(ADVANCED_BREP_SHAPE_REPRESENTATION\('',\()"
    return _replaced(text, representation, rf"\g<1>{solid},")


def _with_syntax_error(text: str) -> str:
    return _replaced(text, r"MANIFOLD_SOLID_BREP\('',#\d+\)", "MANIFOLD_SOLID_BREP('',NaN)")


def _with_solid_in_another_file(text: str) -> str:
    section = "REFERENCE;\n#9500=<other.step#body>;\nENDSEC;\n"
    return _replaced(_with_solid(text, "#9500"), r"\nDATA;\n", f"\n{section}DATA;\n")


def _with_far_vertex(text: str) -> str:
    vertex = re.search(r"VERTEX_POINT\('',(#\d+)\)", text)
    assert vertex is not None
    return _replaced(text, rf"({vertex[1]} = CARTESIAN_POINT\('',\()[^,]+,", r"\g<1>1.E110,")


def _with_block(text: str) -> str:
    block = (
        "#9000 = AXIS2_PLACEMENT_3D('',#9001,$,$);\n#9001 = CARTESIAN_POINT('',(200.,0.,0.));\n"
        "#9100 = BLOCK('',#9000,40.,40.,40.);"
    )
    return _with_entities(_with_solid(text, "#9100"), block)


def _without_a_placement(text: str) -> str:
    return _replaced(text, r"#\d+ = CONTEXT_DEPENDENT_SHAPE_REPRESENTATION\([^;]*;", "")


def _with_component_in_another_file(text: str) -> str:
    """The assembly with a third component that only names the file of its shape."""
    use = re.search(r"NEXT_ASSEMBLY_USAGE_OCCURRENCE\('[^']*','[^']*','[^']*',(#\d+),", text)
    product = re.search(r"= PRODUCT_DEFINITION\('[^']*','[^']*',(#\d+),(#\d+)\)", text)
    assert use is not None
    assert product is not None
    return _with_entities(
        text,
        f"#9500 = PRODUCT_DEFINITION('cover','',{product[1]},{product[2]});\n"
        f"#9501 = NEXT_ASSEMBLY_USAGE_OCCURRENCE('9','','',{use[1]},#9500,$);\n"
        "#9502 = APPLIED_DOCUMENT_REFERENCE(#9503,'',(#9500));\n"
        "#9503 = DOCUMENT_FILE('cover.stp','','',#9504,'',$);\n"
        "#9504 = DOCUMENT_TYPE('geometry');",
    )


def _with_faces_on_the_wrong_side(_text: str) -> str:
    """A mirrored ball with two holes on its seam, which no repair of the reader reads right."""
    import math
    import tempfile

    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder, BRepPrimAPI_MakeSphere
    from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt, gp_Trsf
    from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer

    origin = gp_Pnt(0.0, 0.0, 0.0)
    shape = BRepPrimAPI_MakeSphere(0.03).Shape()
    for elevation_deg in (20.0, -20.0):
        elevation = math.radians(elevation_deg)
        axes = gp_Ax2(origin, gp_Dir(math.cos(elevation), 0.0, math.sin(elevation)))
        shape = BRepAlgoAPI_Cut(shape, BRepPrimAPI_MakeCylinder(axes, 0.005, 0.06).Shape()).Shape()
    mirror = gp_Trsf()
    mirror.SetMirror(gp_Ax2(origin, gp_Dir(3.0, 5.0, 8.0)))
    # Written with OCCT itself: write_step reads the file back and would refuse it.
    writer = STEPControl_Writer()
    writer.Model().SetLocalLengthUnit(1000.0)
    writer.Transfer(BRepBuilderAPI_Transform(shape, mirror, True).Shape(), STEPControl_AsIs)
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "ball.step"
        writer.Write(str(path))
        return path.read_text(encoding="latin-1")


def _with_entity_zero(text: str) -> str:
    return _with_entities(text, "#0 = CARTESIAN_POINT('',(0.,0.,0.));")


def _with_swallowed_entity(text: str) -> str:
    # OCCT misses the end of a text in quotes before a comment and skips the next entity.
    return _with_entities(
        text,
        "#9300 = CARTESIAN_POINT('a'/* b */,(1.,2.,3.));\n#9301 = CARTESIAN_POINT('',(1.,2.,3.));",
    )


def _with_negative_unit(text: str) -> str:
    unit = r"= \( LENGTH_UNIT\(\) NAMED_UNIT\(\*\) SI_UNIT\(\.MILLI\.,\.METRE\.\) \);"
    text, count = re.subn(
        unit, "= ( CONVERSION_BASED_UNIT('BAD',#9002) LENGTH_UNIT() NAMED_UNIT(#9003) );", text
    )
    assert count, "write_step changed the layout this test edits"
    return _with_entities(
        text,
        "#9002 = LENGTH_MEASURE_WITH_UNIT(LENGTH_MEASURE(-25.4),#9004);\n"
        "#9003 = DIMENSIONAL_EXPONENTS(1.,0.,0.,0.,0.,0.,0.);\n"
        "#9004 = ( LENGTH_UNIT() NAMED_UNIT(*) SI_UNIT(.MILLI.,.METRE.) );",
    )


@pytest.mark.parametrize(
    ("edit", "reason"),
    [
        (_with_syntax_error, "STEP file has syntax errors"),
        (_with_solid_in_another_file, "STEP file needs entities from its REFERENCE section"),
        (_with_far_vertex, "STEP file has geometry OCCT could not transfer"),
        (_with_block, "STEP file has solids of a type OCCT does not translate"),
        (_without_a_placement, "STEP file has solids behind entities OCCT does not follow"),
        (
            _with_component_in_another_file,
            "STEP file has components whose shape is in another file",
        ),
        (
            _with_faces_on_the_wrong_side,
            "STEP file has faces that OCCT reads on the wrong side of their edges",
        ),
        (_with_entity_zero, "STEP file has entity names OCCT cannot use"),
        (_with_swallowed_entity, r"STEP file has \d+ entities, but OCCT read \d+;"),
        (
            _with_negative_unit,
            "the length unit of STEP file input/asm.step has an invalid conversion factor",
        ),
    ],
)
def test_the_dialog_says_that_the_stored_results_may_be_of_a_wrong_shape(
    window: "MainWindow",
    qapp: "QApplication",
    tmp_path: Path,
    dialogs: list[tuple[str, str, str]],
    edit: Callable[[str], str],
    reason: str,
) -> None:
    project = _project_with_model(tmp_path, edit)

    for language in ("en", "pl"):
        window.set_language(language)
        assert window.open_project(project)
        _finish_job(window, qapp)

    (title, english, details), (_, polish, _) = dialogs
    assert re.match(f"ModelImportError: {reason}", details), details
    assert title == "Cannot open project"
    assert english == f"The project old.mrcast could not be opened:\n{_MAYBE_WRONG_SHAPE_TEXT}"
    translation = _polish(_MAYBE_WRONG_SHAPE_TEXT)
    assert translation
    assert translation != _MAYBE_WRONG_SHAPE_TEXT
    assert polish.endswith(f":\n{translation}")


def test_another_refused_step_model_of_a_project_keeps_its_text(
    window: "MainWindow",
    qapp: "QApplication",
    tmp_path: Path,
    dialogs: list[tuple[str, str, str]],
) -> None:
    # Earlier versions read this file right: no shape uses the damaged vertex.
    def add_unused_vertex(text: str) -> str:
        return _with_entities(
            text, "#9001 = CARTESIAN_POINT('',(1.,2.));\n#9002 = VERTEX_POINT('',#9001);"
        )

    assert window.open_project(_project_with_model(tmp_path, add_unused_vertex))
    _finish_job(window, qapp)

    ((title, text, details),) = dialogs
    assert title == "Cannot open project"
    assert text == f"The project old.mrcast could not be opened:\n{_NEUTRAL_TEXT}"
    assert details.startswith("ModelImportError: STEP file has invalid geometry")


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
    for words in (_REFUSED, "STEP file has syntax errors "):
        error = ModelImportError(f"cannot parse STL file input/{words}.stl: damaged")

        assert describe_error(error, opening_project=True) == _NEUTRAL_TEXT


def test_the_other_reasons_keep_their_text_without_a_project(qapp: "QApplication") -> None:
    error = ModelImportError("STEP file has syntax errors (1 reported by the parser, first: ...)")

    assert describe_error(error) == _NEUTRAL_TEXT
    assert describe_error(error, opening_project=True) == _MAYBE_WRONG_SHAPE_TEXT


def _inch_project(tmp_path: Path, *, unit: str, scale_to_m: float) -> Path:
    """A project of a STEP file in inches without an uncertainty, stored with ``scale_to_m``.

    A version before #352 stored millimeters for that file. It also made the solid and the results
    1000 times too small; this project does not have those, because opening it does not read them.
    """
    model = _assembly(tmp_path)
    text = model.read_text(encoding="latin-1")
    text, uncertainties = re.subn(r"GLOBAL_UNCERTAINTY_ASSIGNED_CONTEXT\(\(#\d+\)\)", "", text)
    text, units = re.subn(
        r"= \( LENGTH_UNIT\(\) NAMED_UNIT\(\*\) SI_UNIT\(\.MILLI\.,\.METRE\.\) \);",
        "= ( CONVERSION_BASED_UNIT('INCH',#9002) LENGTH_UNIT() NAMED_UNIT(#9003) );",
        text,
    )
    assert uncertainties, "write_step changed the layout this test edits"
    assert units, "write_step changed the layout this test edits"
    text = _with_entities(
        text,
        "#9002 = LENGTH_MEASURE_WITH_UNIT(LENGTH_MEASURE(25.4),#9004);\n"
        "#9003 = DIMENSIONAL_EXPONENTS(1.,0.,0.,0.,0.,0.,0.);\n"
        "#9004 = ( LENGTH_UNIT() NAMED_UNIT(*) SI_UNIT(.MILLI.,.METRE.) );",
    )
    model.write_text(text, encoding="latin-1", newline="")
    project = tmp_path / "old.mrcast"
    assert main(["import", str(model), "-o", str(project)]) == 0
    loaded = load_project(project)
    reference = loaded.project.casting_model
    assert reference is not None
    assert (reference.original_units, reference.scale_to_m) == ("in", 0.0254)
    stored = reference.model_copy(update={"original_units": unit, "scale_to_m": scale_to_m})
    save_project(
        loaded.project.model_copy(update={"casting_model": stored}),
        project,
        loaded.files,
        provenance=loaded.provenance,
    )
    return project


def test_the_dialog_says_that_the_stored_results_may_be_of_the_wrong_size(
    window: "MainWindow",
    qapp: "QApplication",
    tmp_path: Path,
    dialogs: list[tuple[str, str, str]],
) -> None:
    project = _inch_project(tmp_path, unit="mm", scale_to_m=0.001)

    for language in ("en", "pl"):
        window.set_language(language)
        assert window.open_project(project)
        _finish_job(window, qapp)

    (title, english, details), (_, polish, polish_details) = dialogs
    assert title == "Cannot open project"
    assert english == f"The project old.mrcast could not be opened:\n{_OTHER_SCALE_TEXT}"
    translation = _polish(_OTHER_SCALE_TEXT)
    assert translation
    assert translation != _OTHER_SCALE_TEXT
    assert polish.endswith(f":\n{translation}")
    assert "as 'mm' (scale to meters 0.001)" in details
    assert "gives 'in' (scale to meters 0.0254)" in details
    assert polish_details == details


def test_a_stored_unit_of_the_same_scale_keeps_the_neutral_text(
    window: "MainWindow",
    qapp: "QApplication",
    tmp_path: Path,
    dialogs: list[tuple[str, str, str]],
) -> None:
    assert window.open_project(_inch_project(tmp_path, unit="mm", scale_to_m=0.0254))
    _finish_job(window, qapp)

    ((_, text, _),) = dialogs
    assert text.endswith(f":\n{_NEUTRAL_TEXT}")


def test_a_model_of_another_scale_keeps_the_neutral_text_when_no_project_is_opened(
    qapp: "QApplication",
) -> None:
    error = StoredModelScaleError("the project stores the casting model as ...")

    assert describe_error(error) == _NEUTRAL_TEXT
    assert describe_error(error, opening_project=True) == _OTHER_SCALE_TEXT
