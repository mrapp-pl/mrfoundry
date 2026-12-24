"""Bodies that are hidden in CAD stay in the casting, and the import warns about them (#2292)."""

import re
from pathlib import Path

import pytest
from OCP.BRep import BRep_Builder
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.gp import gp_Pnt, gp_Trsf, gp_Vec
from OCP.STEPCAFControl import STEPCAFControl_Writer
from OCP.STEPControl import STEPControl_AsIs
from OCP.TCollection import TCollection_ExtendedString
from OCP.TDocStd import TDocStd_Document
from OCP.TopAbs import TopAbs_SHELL
from OCP.TopExp import TopExp_Explorer
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS_Compound, TopoDS_Shape
from OCP.XCAFDoc import XCAFDoc_DocumentTool

from mrfoundry.cad import StepReader, read_step, volume_m3, write_step
from mrfoundry.geometry.surface_mesh import ImportWarning, ImportWarningCode

BOX_M3 = 0.06 * 0.05 * 0.08


def _box(x: float = 0.0, scale: float = 1e-3) -> TopoDS_Shape:
    """A box of 60 x 50 x 80 mm at ``x`` (in mm); ``scale`` is the length of 1 mm."""
    corner = gp_Pnt(x * scale, 0.0, 0.0)
    return BRepPrimAPI_MakeBox(corner, 60 * scale, 50 * scale, 80 * scale).Shape()


def _compound(*shapes: TopoDS_Shape) -> TopoDS_Compound:
    compound = TopoDS_Compound()
    builder = BRep_Builder()
    builder.MakeCompound(compound)
    for shape in shapes:
        builder.Add(compound, shape)
    return compound


def _moved(shape: TopoDS_Shape, x: float) -> TopoDS_Shape:
    transformation = gp_Trsf()
    transformation.SetTranslation(gp_Vec(x, 0.0, 0.0))
    return shape.Located(TopLoc_Location(transformation))


def _names(text: str, entity: str) -> list[str]:
    """The instance names (``#12``) of the entities of a type, in file order."""
    return re.findall(rf"(#\d+)\s*=\s*{entity}\s*\(", text)


def _with_entities(path: Path, *entities: str) -> Path:
    """The file at ``path`` with ``entities`` added at the end of its data section."""
    head, end, tail = path.read_text().rpartition("ENDSEC;")
    path.write_text("\n".join([head, *entities, end + tail]))
    return path


def _two_boxes(tmp_path: Path) -> tuple[Path, list[str]]:
    """Two boxes 40 mm apart, two components of one assembly, and the names of their solids."""
    path = tmp_path / "two.step"
    write_step(_compound(_box(), _box(100.0)), path)
    solids = _names(path.read_text(), "MANIFOLD_SOLID_BREP")
    assert len(solids) == 2
    return path, solids


def _document() -> TDocStd_Document:
    return TDocStd_Document(TCollection_ExtendedString("XCAF"))


def _save(document: TDocStd_Document, path: Path) -> Path:
    writer = STEPCAFControl_Writer()
    writer.SetLayerMode(True)
    writer.Transfer(document, STEPControl_AsIs)
    writer.Write(str(path))
    return path


def _assembly(tmp_path: Path, *, nested: bool = False) -> Path:
    """One box placed twice by an assembly; ``nested`` places that assembly twice again."""
    box = _box(scale=1.0)
    shape = _compound(_moved(box, 0.0), _moved(box, 100.0))
    if nested:
        shape = _compound(_moved(shape, 0.0), _moved(shape, 500.0))
    document = _document()
    XCAFDoc_DocumentTool.ShapeTool_s(document.Main()).AddShape(shape, True)
    path = _save(document, tmp_path / "assembly.step")
    assert len(_names(path.read_text(), "MANIFOLD_SOLID_BREP")) == 1
    return path


def _hidden_warnings(path: Path) -> list[ImportWarning]:
    result = StepReader().read(path, None)
    return [w for w in result.warnings if w.code == "hidden_bodies"]


def _hidden(path: Path) -> int:
    """The number of hidden bodies that the import of ``path`` warns about; 0 for no warning."""
    warnings = _hidden_warnings(path)
    if not warnings:
        return 0
    (warning,) = warnings
    match = re.search(r"\((\d+) found\)", warning.message)
    assert match is not None
    return int(match.group(1))


def test_a_hidden_body_stays_in_the_casting_with_a_warning(tmp_path: Path) -> None:
    path, solids = _two_boxes(tmp_path)
    _with_entities(path, f"#9600=STYLED_ITEM('',(),{solids[1]});", "#9601=INVISIBILITY((#9600));")
    assert volume_m3(read_step(path)) == pytest.approx(2 * BOX_M3)
    result = StepReader().read(path, None)
    assert result.mesh.volume_m3 == pytest.approx(2 * BOX_M3)
    (warning,) = result.warnings
    assert warning.code is ImportWarningCode.HIDDEN_BODIES
    assert warning.message.startswith("two.step has bodies that are hidden in CAD (1 found);")


@pytest.mark.parametrize(
    ("entities", "count"),
    [
        pytest.param(
            [
                "#9600=STYLED_ITEM('',(),{0});",
                "#9601=STYLED_ITEM('',(),{1});",
                "#9602=INVISIBILITY((#9600,#9601));",
            ],
            2,
            id="both",
        ),
        pytest.param(
            [
                "#9600=STYLED_ITEM('',(),{1});",
                "#9601=INVISIBILITY((#9600));",
                "#9602=PRESENTATION_LAYER_ASSIGNMENT('a','',({1}));",
                "#9603=INVISIBILITY((#9602));",
            ],
            1,
            id="the same body twice",
        ),
        pytest.param(
            ["#9600=PRESENTATION_LAYER_ASSIGNMENT('a','',({1}));", "#9601=INVISIBILITY((#9600));"],
            1,
            id="layer",
        ),
        pytest.param(
            [
                "#9600=STYLED_ITEM('',(),{1});",
                "#9601=PRESENTATION_LAYER_ASSIGNMENT('a','',(#9600));",
                "#9602=INVISIBILITY((#9601));",
            ],
            1,
            id="layer of a style",
        ),
        pytest.param(
            [
                "#9600=STYLED_ITEM('',(),{0});",
                "#9601=OVER_RIDING_STYLED_ITEM('',(),{1},#9600);",
                "#9602=INVISIBILITY((#9601));",
            ],
            1,
            id="over-riding style",
        ),
        pytest.param(["#9600=INVISIBILITY(({part}));"], 1, id="shape of one part"),
        pytest.param(["#9600=INVISIBILITY(({assembly}));"], 2, id="shape of the assembly"),
        pytest.param(
            ["#9600=STYLED_ITEM('',(),{shell});", "#9601=INVISIBILITY((#9600));"],
            1,
            id="shell of a body",
        ),
        # Nothing of the casting is hidden.
        pytest.param(["#9600=STYLED_ITEM('',(),{1});"], 0, id="style only"),
        pytest.param(["#9600=PRESENTATION_LAYER_ASSIGNMENT('a','',({1}));"], 0, id="visible layer"),
        pytest.param(
            [
                "#9600=PRESENTATION_LAYER_ASSIGNMENT('a','',({axis}));",
                "#9601=INVISIBILITY((#9600));",
            ],
            0,
            id="layer without a body",
        ),
        pytest.param(
            ["#9600=STYLED_ITEM('',(),{axis});", "#9601=INVISIBILITY((#9600));"], 0, id="axis"
        ),
        pytest.param(
            ["#9600=STYLED_ITEM('',(),{curve});", "#9601=INVISIBILITY((#9600));"], 0, id="curve"
        ),
        pytest.param(
            ["#9600=STYLED_ITEM('',(),{face});", "#9601=INVISIBILITY((#9600));"],
            0,
            id="one face of a body",
        ),
        pytest.param(
            ["#9600=ANNOTATION_TEXT_OCCURRENCE('',(),{axis});", "#9601=INVISIBILITY((#9600));"],
            0,
            id="annotation",
        ),
        pytest.param(
            [
                "#9600=STYLED_ITEM('',(),{1});",
                "#9601=PRESENTATION_SET();",
                "#9602=CONTEXT_DEPENDENT_INVISIBILITY((#9600),#9601);",
            ],
            0,
            id="hidden in one view",
        ),
    ],
)
def test_the_warning_counts_the_hidden_bodies(
    tmp_path: Path, entities: list[str], count: int
) -> None:
    path, solids = _two_boxes(tmp_path)
    text = path.read_text()
    names = {
        "assembly": _names(text, "SHAPE_REPRESENTATION")[0],
        "part": _names(text, "ADVANCED_BREP_SHAPE_REPRESENTATION")[0],
        "shell": _names(text, "CLOSED_SHELL")[1],
        "face": _names(text, "ADVANCED_FACE")[0],
        "axis": _names(text, "AXIS2_PLACEMENT_3D")[0],
        "curve": _names(text, "LINE")[0],
    }
    _with_entities(path, *(entity.format(*solids, **names) for entity in entities))
    assert _hidden(path) == count


def test_a_hidden_surface_body_counts(tmp_path: Path) -> None:
    shell = TopExp_Explorer(_box(100.0), TopAbs_SHELL).Current()
    path = tmp_path / "shell.step"
    write_step(_compound(_box(), shell), path)
    (surface,) = _names(path.read_text(), "SHELL_BASED_SURFACE_MODEL")
    assert _hidden(path) == 0
    _with_entities(path, f"#9600=STYLED_ITEM('',(),{surface});", "#9601=INVISIBILITY((#9600));")
    assert _hidden(path) == 1


def test_a_hidden_part_counts_once_for_each_copy(tmp_path: Path) -> None:
    path = _assembly(tmp_path)
    (solid,) = _names(path.read_text(), "MANIFOLD_SOLID_BREP")
    assert _hidden(path) == 0
    _with_entities(path, f"#9600=STYLED_ITEM('',(),{solid});", "#9601=INVISIBILITY((#9600));")
    assert volume_m3(read_step(path)) == pytest.approx(2 * BOX_M3)
    assert _hidden(path) == 2


def test_a_hidden_mapped_item_counts_its_own_copy_only(tmp_path: Path) -> None:
    """A part that places the box of another representation twice, with two mapped items."""
    path = tmp_path / "mapped.step"
    write_step(_box(), path)
    text = path.read_text()
    (part,) = _names(text, "ADVANCED_BREP_SHAPE_REPRESENTATION")
    (solid,) = _names(text, "MANIFOLD_SOLID_BREP")
    axis = _names(text, "AXIS2_PLACEMENT_3D")[0]
    match = re.search(rf"{part} = ADVANCED_BREP_SHAPE_REPRESENTATION\('',\([^)]*\),(#\d+)\);", text)
    assert match is not None
    path.write_text(
        text.replace(
            match.group(0),
            f"{part} = SHAPE_REPRESENTATION('',({axis},#9500,#9501),{match.group(1)});",
        )
    )
    _with_entities(
        path,
        f"#9400=ADVANCED_BREP_SHAPE_REPRESENTATION('',({axis},{solid}),{match.group(1)});",
        f"#9401=REPRESENTATION_MAP({axis},#9400);",
        "#9402=CARTESIAN_POINT('',(100.,0.,0.));",
        "#9403=AXIS2_PLACEMENT_3D('',#9402,$,$);",
        f"#9500=MAPPED_ITEM('',#9401,{axis});",
        "#9501=MAPPED_ITEM('',#9401,#9403);",
    )
    assert volume_m3(read_step(path)) == pytest.approx(2 * BOX_M3)
    assert _hidden(path) == 0
    _with_entities(path, "#9600=STYLED_ITEM('',(),#9501);", "#9601=INVISIBILITY((#9600));")
    assert _hidden(path) == 1
    _with_entities(path, f"#9602=STYLED_ITEM('',(),{solid});", "#9603=INVISIBILITY((#9602));")
    assert _hidden(path) == 2


@pytest.mark.parametrize(
    ("nested", "placement", "count"),
    [(False, 0, 1), (False, 1, 1), (True, 0, 2), (True, 1, 2)],
)
def test_a_hidden_component_counts_its_own_copies_only(
    tmp_path: Path, nested: bool, placement: int, count: int
) -> None:
    """The style of the solid is replaced for one placement; the other copies stay visible.

    In the nested file every placement holds two of the four copies.
    """
    path = _assembly(tmp_path, nested=nested)
    text = path.read_text()
    (solid,) = _names(text, "MANIFOLD_SOLID_BREP")
    context = _names(text, "CONTEXT_DEPENDENT_SHAPE_REPRESENTATION")[placement]
    _with_entities(
        path,
        f"#9600=STYLED_ITEM('',(),{solid});",
        f"#9601=CONTEXT_DEPENDENT_OVER_RIDING_STYLED_ITEM('',(),{solid},#9600,({context}));",
        "#9602=INVISIBILITY((#9601));",
    )
    assert volume_m3(read_step(path)) == pytest.approx((4 if nested else 2) * BOX_M3)
    assert _hidden(path) == count


@pytest.mark.parametrize("by_layer", [False, True], ids=["body", "layer"])
def test_a_body_hidden_with_occt_gives_the_warning(tmp_path: Path, by_layer: bool) -> None:
    """One of two bodies, switched off with the entities that OCCT's own writer makes."""
    document = _document()
    shapes = XCAFDoc_DocumentTool.ShapeTool_s(document.Main())
    other = _box(100.0, scale=1.0)
    shapes.AddShape(_compound(_box(scale=1.0), other), True)
    label = shapes.FindShape(other, False)
    if by_layer:
        layers = XCAFDoc_DocumentTool.LayerTool_s(document.Main())
        name = TCollection_ExtendedString("tools")
        layers.SetLayer(label, name)
        layers.SetVisibility(layers.FindLayer(name), False)
    else:
        XCAFDoc_DocumentTool.ColorTool_s(document.Main()).SetVisibility(label, False)
    path = _save(document, tmp_path / "occt.step")
    text = path.read_text()
    assert len(_names(text, "INVISIBILITY")) == 1
    assert len(_names(text, "PRESENTATION_LAYER_ASSIGNMENT")) == int(by_layer)
    assert volume_m3(read_step(path)) == pytest.approx(2 * BOX_M3)
    assert _hidden(path) == 1
