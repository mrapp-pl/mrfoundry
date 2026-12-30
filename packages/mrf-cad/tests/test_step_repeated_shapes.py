"""A part that a STEP file stores in two representations is read once, or with a warning (#2291).

Every file is a fictitious part written by OCCT, with entities added to its text in ``tmp_path``.
"""

import re
from pathlib import Path

import pytest
from OCP.BRep import BRep_Builder
from OCP.BRepGProp import BRepGProp
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.gp import gp_Ax1, gp_Dir, gp_Pnt, gp_Trsf, gp_Vec
from OCP.GProp import GProp_GProps
from OCP.STEPCAFControl import STEPCAFControl_Writer
from OCP.STEPControl import STEPControl_AsIs
from OCP.TCollection import TCollection_ExtendedString
from OCP.TDocStd import TDocStd_Document
from OCP.TopAbs import TopAbs_SOLID
from OCP.TopExp import TopExp_Explorer
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS_Compound, TopoDS_Shape
from OCP.XCAFDoc import XCAFDoc_DocumentTool

from mrfoundry.cad import StepError, StepReader, read_step, volume_m3, write_step
from mrfoundry.geometry.surface_mesh import ImportWarningCode

BOX_M3 = 0.06 * 0.05 * 0.08

# The box of the file again as triangles, in millimeters: the corners and two triangles a face.
_CORNERS = (
    "#9510=COORDINATES_LIST('',8,((0.,0.,0.),(60.,0.,0.),(60.,50.,0.),(0.,50.,0.),"
    "(0.,0.,80.),(60.,0.,80.),(60.,50.,80.),(0.,50.,80.)));"
)
_TRIANGLES = [
    ("0.,0.,-1.", "(1,3,2),(1,4,3)"),
    ("0.,0.,1.", "(5,6,7),(5,7,8)"),
    ("0.,-1.,0.", "(1,2,6),(1,6,5)"),
    ("0.,1.,0.", "(4,7,3),(4,8,7)"),
    ("-1.,0.,0.", "(1,5,8),(1,8,4)"),
    ("1.,0.,0.", "(2,3,7),(2,7,6)"),
]


def _names(text: str, entity: str) -> list[str]:
    """The instance names (``#12``) of the entities of a type, in file order."""
    return re.findall(rf"(#\d+)\s*=\s*{entity}\s*\(", text)


def _with_entities(path: Path, *entities: str) -> Path:
    """The file at ``path`` with ``entities`` added at the end of its data section."""
    head, end, tail = path.read_text().rpartition("ENDSEC;")
    path.write_text("\n".join([head, *entities, end + tail]))
    return path


def _tessellated(kind: str, link: str) -> list[str]:
    """Entity #9530, the triangles of the box, with a link to an exact shape or ``$``."""
    corners = ",".join(str(number) for number in range(1, 9))
    faces = [
        f"#{number}=TRIANGULATED_FACE('',#9510,8,(({normal})),$,({corners}),({triangles}));"
        for number, (normal, triangles) in enumerate(_TRIANGLES, 9520)
    ]
    names = ",".join(f"#{number}" for number in range(9520, 9520 + len(faces)))
    return [_CORNERS, *faces, f"#9530={kind}('',({names}),{link});"]


class _Part:
    """The text of a file and the names of what one of its B-rep parts is made of."""

    def __init__(self, path: Path, number: int = 0) -> None:
        text = path.read_text()
        self.representation = _names(text, "ADVANCED_BREP_SHAPE_REPRESENTATION")[number]
        match = re.search(rf"{self.representation} = \w+\('',\((#\d+),(#\d+)\),(#\d+)\);", text)
        assert match is not None, "write_step changed the layout this test edits"
        self.axis, self.solid, self.context = match.groups()
        self.shell = _names(text, "CLOSED_SHELL")[number]
        match = re.search(
            rf"= SHAPE_DEFINITION_REPRESENTATION\((#\d+),\s*{self.representation}\)", text
        )
        assert match is not None
        self.shape = match[1]

    def second(self, items: str, kind: str = "ADVANCED_BREP_SHAPE_REPRESENTATION") -> str:
        """Entity #9600, another representation with ``items``."""
        return f"#9600={kind}('',({self.axis},{items}),{self.context});"

    @property
    def defines(self) -> str:
        """The second representation defines the product too."""
        return f"#9601=SHAPE_DEFINITION_REPRESENTATION({self.shape},#9600);"

    @property
    def relates(self) -> str:
        """The second representation is related to the first one."""
        return f"#9602=SHAPE_REPRESENTATION_RELATIONSHIP('','',{self.representation},#9600);"


def _box_file(tmp_path: Path) -> tuple[Path, _Part]:
    path = tmp_path / "box.step"
    write_step(BRepPrimAPI_MakeBox(0.06, 0.05, 0.08).Shape(), path)
    return path, _Part(path)


def _exact_box(tmp_path: Path, corner_mm: tuple[float, float, float], *size_mm: float) -> list[str]:
    """The entities of another box, renumbered; its solid is #20015."""
    path = tmp_path / "other.step"
    corner = gp_Pnt(*(value * 1e-3 for value in corner_mm))
    write_step(BRepPrimAPI_MakeBox(corner, *(size * 1e-3 for size in size_mm)).Shape(), path)
    text = path.read_text()
    assert _names(text, "MANIFOLD_SOLID_BREP") == ["#15"]
    entities = dict(re.findall(r"^(#\d+) = (.*?;)$", text, re.MULTILINE | re.DOTALL))
    used: set[str] = set()
    pending = ["#15"]
    while pending:
        name = pending.pop()
        if name not in used:
            used.add(name)
            pending.extend(re.findall(r"#\d+", entities[name]))

    def renumbered(entity: str) -> str:
        return re.sub(r"#(\d+)", lambda match: f"#{20000 + int(match[1])}", entity)

    return [renumbered(f"{name}={entities[name]}") for name in used]


def _tess_items(part: _Part, kind: str, link: str) -> list[str]:
    return [
        *_tessellated(kind, link),
        part.second("#9530", "TESSELLATED_SHAPE_REPRESENTATION"),
    ]


def _repeated(form: str, part: _Part) -> list[str]:
    if form == "same solid":
        return [part.second(part.solid)]
    if form == "linked triangles":
        return _tess_items(part, "TESSELLATED_SOLID", part.solid)
    if form == "linked triangles of the shell":
        return _tess_items(part, "TESSELLATED_SHELL", part.shell)
    assert form == "no body"
    return [f"#9600=SHAPE_REPRESENTATION('',({part.axis}),{part.context});"]


@pytest.mark.parametrize("ways", ["defines", "relates", "both"])
@pytest.mark.parametrize(
    "form",
    ["same solid", "linked triangles", "linked triangles of the shell", "no body"],
)
def test_a_shape_the_file_repeats_is_read_once(tmp_path: Path, form: str, ways: str) -> None:
    path, part = _box_file(tmp_path)
    ties = {"defines": [part.defines], "relates": [part.relates]}
    ties["both"] = [part.defines, part.relates]
    _with_entities(path, *_repeated(form, part), *ties[ways])
    shape = read_step(path)
    assert shape.ShapeType() == TopAbs_SOLID  # a project stores only a single solid
    assert volume_m3(shape) == pytest.approx(BOX_M3)
    result = StepReader().read(path, None)
    assert result.mesh.volume_m3 == pytest.approx(BOX_M3)
    assert result.warnings == ()


def test_a_representation_defined_twice_is_read_once(tmp_path: Path) -> None:
    path, part = _box_file(tmp_path)
    _with_entities(path, part.defines.replace("#9600", part.representation))
    assert volume_m3(read_step(path)) == pytest.approx(BOX_M3)


@pytest.mark.parametrize("tie", ["defines", "relates"])
@pytest.mark.parametrize(
    ("form", "kind", "volume"),
    [
        ("unlinked triangles", "TESSELLATED_SHAPE_REPRESENTATION", 2 * BOX_M3),
        ("loose faces", "TESSELLATED_SHAPE_REPRESENTATION", 2 * BOX_M3),
        ("faceted", "FACETED_BREP_SHAPE_REPRESENTATION", 2 * BOX_M3),
        ("surface", "MANIFOLD_SURFACE_SHAPE_REPRESENTATION", 2 * BOX_M3),
        ("envelope", "ADVANCED_BREP_SHAPE_REPRESENTATION", BOX_M3 + 0.08 * 0.07 * 0.1),
    ],
)
def test_two_shapes_in_one_place_give_a_warning(
    tmp_path: Path, form: str, kind: str, volume: float, tie: str
) -> None:
    path, part = _box_file(tmp_path)
    entities = {
        "unlinked triangles": [*_tessellated("TESSELLATED_SOLID", "$"), part.second("#9530", kind)],
        "loose faces": [
            *_tessellated("TESSELLATED_SOLID", "$")[:-1],
            part.second(",".join(f"#{number}" for number in range(9520, 9526)), kind),
        ],
        "faceted": [f"#9540=FACETED_BREP('',{part.shell});", part.second("#9540", kind)],
        "surface": [
            f"#9540=SHELL_BASED_SURFACE_MODEL('',({part.shell}));",
            part.second("#9540", kind),
        ],
        "envelope": [
            *_exact_box(tmp_path, (-10.0, -10.0, -10.0), 80.0, 70.0, 100.0),
            part.second("#20015", kind),
        ],
    }[form]
    _with_entities(path, *entities, getattr(part, tie))
    assert volume_m3(read_step(path)) == pytest.approx(volume)
    warning = StepReader().read(path, None).warnings[0]
    assert warning.code is ImportWarningCode.SEVERAL_REPRESENTATIONS
    assert re.search(
        r"^the model file has a part with two shape representations in the same place "
        r"\(1 found, first: "
        rf"ADVANCED_BREP_SHAPE_REPRESENTATION \(entity \d+ in the file\) and {kind} "
        r"\(entity \d+ in the file\)\); .* export the part again with only one of them before",
        warning.message,
    )


@pytest.mark.parametrize("x_mm", [60.0, 100.0], ids=["touching", "apart"])
@pytest.mark.parametrize("with_first", [False, True], ids=["other", "both"])
def test_two_different_bodies_are_both_read(tmp_path: Path, x_mm: float, with_first: bool) -> None:
    """The second representation holds another body, alone or together with the first one."""
    path, part = _box_file(tmp_path)
    items = f"{part.solid},#20015" if with_first else "#20015"
    other = _exact_box(tmp_path, (x_mm, 0.0, 0.0), 30.0, 50.0, 80.0)
    _with_entities(path, *other, part.second(items), part.defines)
    assert volume_m3(read_step(path)) == pytest.approx(1.5 * BOX_M3)
    codes = [warning.code for warning in StepReader().read(path, None).warnings]
    assert ImportWarningCode.SEVERAL_REPRESENTATIONS not in codes


def test_an_envelope_beside_the_repeated_body_gives_a_warning(tmp_path: Path) -> None:
    path, part = _box_file(tmp_path)
    envelope = _exact_box(tmp_path, (-10.0, -10.0, -10.0), 80.0, 70.0, 100.0)
    _with_entities(path, *envelope, part.second(f"{part.solid},#20015"), part.defines)
    codes = [warning.code for warning in StepReader().read(path, None).warnings]
    assert codes[0] is ImportWarningCode.SEVERAL_REPRESENTATIONS


def _placed(shape: TopoDS_Shape, x_mm: float, angle_rad: float = 0.0) -> TopoDS_Shape:
    transformation = gp_Trsf()
    transformation.SetRotation(gp_Ax1(gp_Pnt(0.0, 0.0, 0.0), gp_Dir(0.0, 0.0, 1.0)), angle_rad)
    transformation.SetTranslationPart(gp_Vec(x_mm, 0.0, 0.0))
    return shape.Located(TopLoc_Location(transformation))


def _compound(*shapes: TopoDS_Shape) -> TopoDS_Compound:
    compound = TopoDS_Compound()
    builder = BRep_Builder()
    builder.MakeCompound(compound)
    for shape in shapes:
        builder.Add(compound, shape)
    return compound


def _assembly(tmp_path: Path, name: str, *, second_x_mm: float = 200.0) -> tuple[Path, _Part]:
    """An assembly placed twice, with one box placed twice in it: four copies of one part."""
    box = BRepPrimAPI_MakeBox(60.0, 50.0, 80.0).Shape()
    pair = _compound(_placed(box, 0.0), _placed(box, second_x_mm, 0.5 if second_x_mm else 0.0))
    document = TDocStd_Document(TCollection_ExtendedString("XCAF"))
    shapes = XCAFDoc_DocumentTool.ShapeTool_s(document.Main())
    shapes.AddShape(_compound(_placed(pair, 0.0), _placed(pair, 1000.0, 1.0)), True)
    writer = STEPCAFControl_Writer()
    writer.Transfer(document, STEPControl_AsIs)
    path = tmp_path / name
    writer.Write(str(path))
    assert len(_names(path.read_text(), "MANIFOLD_SOLID_BREP")) == 1
    return path, _Part(path)


def _center_m(shape: TopoDS_Shape) -> tuple[float, float, float]:
    properties = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, properties)
    center = properties.CentreOfMass()
    return center.X(), center.Y(), center.Z()


def _solid_count(shape: TopoDS_Shape) -> int:
    explorer = TopExp_Explorer(shape, TopAbs_SOLID)
    count = 0
    while explorer.More():
        count += 1
        explorer.Next()
    return count


def test_each_copy_of_a_component_is_read_once_in_its_place(tmp_path: Path) -> None:
    plain, _ = _assembly(tmp_path, "plain.step")
    path, part = _assembly(tmp_path, "repeated.step")
    _with_entities(path, part.second(part.solid), part.defines)
    shape = read_step(path)
    assert _solid_count(shape) == 4
    assert volume_m3(shape) == pytest.approx(4 * BOX_M3)
    assert _center_m(shape) == pytest.approx(_center_m(read_step(plain)))


def test_two_components_in_one_place_are_kept(tmp_path: Path) -> None:
    """Only what a product repeats is left out, not what an assembly places twice."""
    path, part = _assembly(tmp_path, "one-place.step", second_x_mm=0.0)
    assert _solid_count(read_step(path)) == 4
    _with_entities(path, part.second(part.solid), part.defines)
    assert _solid_count(read_step(path)) == 4


@pytest.mark.parametrize("missing", range(4))
def test_a_missing_copy_of_a_repeated_part_is_found(tmp_path: Path, missing: int) -> None:
    """The second representation of the part does not stand in for a copy OCCT does not place."""
    path, part = _assembly(tmp_path, "missing.step")
    text = path.read_text()
    placement = _names(text, "CONTEXT_DEPENDENT_SHAPE_REPRESENTATION")[missing]
    path.write_text(re.sub(rf"{placement} = CONTEXT_DEPENDENT[^;]*;", "", text))
    with pytest.raises(StepError, match="NEXT_ASSEMBLY_USAGE_OCCURRENCE"):
        read_step(path)
    _with_entities(path, part.second(part.solid), part.defines)
    with pytest.raises(StepError, match="NEXT_ASSEMBLY_USAGE_OCCURRENCE"):
        read_step(path)


def _hidden(path: Path) -> int:
    """The number of hidden bodies that the import of ``path`` warns about; 0 for no warning."""
    for warning in StepReader().read(path, None).warnings:
        if warning.code is ImportWarningCode.HIDDEN_BODIES:
            match = re.search(r"\((\d+) found\)", warning.message)
            assert match is not None
            return int(match[1])
    return 0


@pytest.mark.parametrize("tie", ["defines", "relates"])
@pytest.mark.parametrize("form", ["same solid", "linked triangles"])
def test_a_repeated_hidden_body_counts_once(tmp_path: Path, form: str, tie: str) -> None:
    path, part = _box_file(tmp_path)
    _with_entities(path, *_repeated(form, part), getattr(part, tie))
    assert _hidden(path) == 0
    _with_entities(path, f"#9700=STYLED_ITEM('',(),{part.solid});", "#9701=INVISIBILITY((#9700));")
    assert _hidden(path) == 1


def test_a_repeated_hidden_body_counts_once_for_each_copy(tmp_path: Path) -> None:
    path, part = _assembly(tmp_path, "hidden.step")
    _with_entities(
        path,
        part.second(part.solid),
        part.defines,
        f"#9700=STYLED_ITEM('',(),{part.solid});",
        "#9701=INVISIBILITY((#9700));",
    )
    assert _hidden(path) == 4


@pytest.mark.parametrize(("hidden", "count"), [("{first}", 0), ("#9600", 0), ("{first},#9600", 1)])
def test_a_body_is_visible_when_one_of_its_representations_is(
    tmp_path: Path, hidden: str, count: int
) -> None:
    path, part = _box_file(tmp_path)
    hidden = hidden.format(first=part.representation)
    _with_entities(path, part.second(part.solid), part.defines, f"#9700=INVISIBILITY(({hidden}));")
    assert _hidden(path) == count
