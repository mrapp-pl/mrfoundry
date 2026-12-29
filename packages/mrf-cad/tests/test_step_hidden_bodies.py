"""Bodies that are hidden in CAD stay in the casting, and the import warns about them (#2292)."""

import re
from pathlib import Path

import pytest
from OCP.BRep import BRep_Builder
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.gp import gp_Pnt, gp_Trsf, gp_Vec
from OCP.Interface import Interface_Static
from OCP.STEPCAFControl import STEPCAFControl_Writer
from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer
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
    assert warning.message.startswith("the model file has bodies that are hidden in CAD (1 found);")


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


@pytest.mark.parametrize(("placement", "count"), [(0, 2), (3, 2)])
def test_a_subassembly_hidden_by_its_own_shape_counts_its_bodies(
    tmp_path: Path, placement: int, count: int
) -> None:
    """The style names the representation of the subassembly, for one of its two placements."""
    path = _assembly(tmp_path, nested=True)
    text = path.read_text()
    subassembly = _names(text, "SHAPE_REPRESENTATION")[1]
    context = _names(text, "CONTEXT_DEPENDENT_SHAPE_REPRESENTATION")[placement]
    _with_entities(
        path,
        f"#9600=STYLED_ITEM('',(),{subassembly});",
        f"#9601=CONTEXT_DEPENDENT_OVER_RIDING_STYLED_ITEM('',(),{subassembly},#9600,({context}));",
        "#9602=INVISIBILITY((#9601));",
    )
    assert _hidden(path) == count


def test_the_shell_of_a_body_hidden_in_one_placement_counts_once(tmp_path: Path) -> None:
    path = _assembly(tmp_path)
    text = path.read_text()
    (shell,) = _names(text, "CLOSED_SHELL")
    context = _names(text, "CONTEXT_DEPENDENT_SHAPE_REPRESENTATION")[1]
    _with_entities(
        path,
        f"#9600=STYLED_ITEM('',(),{shell});",
        f"#9601=CONTEXT_DEPENDENT_OVER_RIDING_STYLED_ITEM('',(),{shell},#9600,({context}));",
        "#9602=INVISIBILITY((#9601));",
    )
    assert _hidden(path) == 1


@pytest.mark.parametrize("in_context", [False, True])
def test_a_style_written_as_a_complex_entity_counts(tmp_path: Path, in_context: bool) -> None:
    """The types are in alphabetical order there, so the item comes last."""
    path = _assembly(tmp_path)
    text = path.read_text()
    (solid,) = _names(text, "MANIFOLD_SOLID_BREP")
    context = _names(text, "CONTEXT_DEPENDENT_SHAPE_REPRESENTATION")[1]
    first = f"CONTEXT_DEPENDENT_OVER_RIDING_STYLED_ITEM(({context}))" if in_context else ""
    _with_entities(
        path,
        f"#9600=STYLED_ITEM('',(),{solid});",
        f"#9601=({first}OVER_RIDING_STYLED_ITEM(#9600)REPRESENTATION_ITEM('')"
        f"STYLED_ITEM((),{solid}));",
        "#9602=INVISIBILITY((#9601));",
    )
    assert _hidden(path) == (1 if in_context else 2)


def test_a_component_hidden_deep_in_an_assembly_gives_a_warning(tmp_path: Path) -> None:
    """One of four copies is hidden; the count is too high, as the module documents."""
    path = _assembly(tmp_path, nested=True)
    text = path.read_text()
    (solid,) = _names(text, "MANIFOLD_SOLID_BREP")
    uses = dict(
        re.findall(r"(#\d+) = NEXT_ASSEMBLY_USAGE_OCCURRENCE\('[^']*','[^']*','',(#\d+)", text)
    )
    assemblies = list(uses.values())
    outer = next(use for use, top in uses.items() if top == assemblies[0])
    inner = next(use for use, top in uses.items() if top != assemblies[0])
    products = _names(text, "PRODUCT_DEFINITION")
    relationship = re.findall(r"= CONTEXT_DEPENDENT_SHAPE_REPRESENTATION\((#\d+),", text)[1]
    _with_entities(
        path,
        "#9500=SPECIFIED_HIGHER_USAGE_OCCURRENCE"
        f"('1','','',{products[0]},{products[2]},$,{outer},{inner});",
        "#9501=PRODUCT_DEFINITION_SHAPE('','',#9500);",
        f"#9502=CONTEXT_DEPENDENT_SHAPE_REPRESENTATION({relationship},#9501);",
        f"#9600=STYLED_ITEM('',(),{solid});",
        f"#9601=CONTEXT_DEPENDENT_OVER_RIDING_STYLED_ITEM('',(),{solid},#9600,(#9502));",
        "#9602=INVISIBILITY((#9601));",
    )
    assert _hidden(path) == 2


def test_the_shape_of_a_part_without_a_definition_counts(tmp_path: Path) -> None:
    """Only the placement leads to the shape: nothing ties it to the product of the component."""
    path, _solids = _two_boxes(tmp_path)
    text = path.read_text()
    part = _names(text, "ADVANCED_BREP_SHAPE_REPRESENTATION")[1]
    text, removed = re.subn(rf"#\d+ = SHAPE_DEFINITION_REPRESENTATION\(#\d+,\s*{part}\);", "", text)
    assert removed == 1
    path.write_text(text)
    _with_entities(path, f"#9600=INVISIBILITY(({part}));")
    assert volume_m3(read_step(path)) == pytest.approx(2 * BOX_M3)
    assert _hidden(path) == 1


@pytest.mark.parametrize(
    ("hidden", "count"),
    [
        pytest.param(["TESSELLATED_SOLID"], 0, id="triangles"),
        pytest.param(["TESSELLATED_SOLID", "MANIFOLD_SOLID_BREP"], 1, id="both forms"),
    ],
)
def test_the_triangles_of_a_body_are_not_a_second_body(
    tmp_path: Path, hidden: list[str], count: int
) -> None:
    """An AP242 file can hold a body with its exact faces and with triangles."""
    shape = _compound(_box(scale=1.0), _box(100.0, scale=1.0))
    BRepMesh_IncrementalMesh(shape, 1.0)
    settings = {"write.step.schema": "AP242DIS", "write.step.tessellated": "On"}
    before = {name: Interface_Static.CVal_s(name) for name in settings}
    path = tmp_path / "ap242.step"
    try:
        for name, value in settings.items():
            assert Interface_Static.SetCVal_s(name, value)
        writer = STEPControl_Writer()
        writer.Transfer(shape, STEPControl_AsIs)
        writer.Write(str(path))
    finally:
        for name, value in before.items():
            Interface_Static.SetCVal_s(name, value)
    items = [_names(path.read_text(), entity)[1] for entity in hidden]
    _with_entities(path, f"#99600=PRESENTATION_LAYER_ASSIGNMENT('a','',({','.join(items)}));")
    _with_entities(path, "#99601=INVISIBILITY((#99600));")
    assert volume_m3(read_step(path)) == pytest.approx(2 * BOX_M3)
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
