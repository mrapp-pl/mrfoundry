"""STEP files with a component in another file or a solid behind a chain of relationships (#2301).

OCCT read such a file without the component or the solid and without a message. The assemblies
are written by ``STEPCAFControl_Writer``, which also writes assemblies with their components in
files of their own; the single parts by :func:`write_step`. Entities are then added to or changed
in the text, in ``tmp_path``. All parts are fictitious boxes. No CAD files are committed.
"""

import re
from pathlib import Path

import pytest
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.gp import gp_Trsf, gp_Vec
from OCP.Interface import Interface_Static
from OCP.STEPCAFControl import STEPCAFControl_Writer
from OCP.STEPControl import STEPControl_StepModelType
from OCP.TCollection import TCollection_ExtendedString
from OCP.TDataStd import TDataStd_Name
from OCP.TDocStd import TDocStd_Document
from OCP.TopLoc import TopLoc_Location
from OCP.XCAFApp import XCAFApp_Application
from OCP.XCAFDoc import XCAFDoc_DocumentTool

from mrfoundry.cad import StepError, StepReader, read_step, write_step
from mrfoundry.cad.solids import volume_m3
from mrfoundry.geometry.model_readers import ModelImportError

# Bound for volumes read back, as in test_step_roundtrip.py.
VOLUME_RTOL = 1e-6

BOX_M = (0.06, 0.05, 0.08)
BOX_VOLUME_M3 = BOX_M[0] * BOX_M[1] * BOX_M[2]
BOX_MM = (60.0, 50.0, 80.0)

BREP = "ADVANCED_BREP_SHAPE_REPRESENTATION"
SRR = "SHAPE_REPRESENTATION_RELATIONSHIP"
RR = "REPRESENTATION_RELATIONSHIP"

_AXES = """\
#9000 = AXIS2_PLACEMENT_3D('',#9001,#9002,#9003);
#9001 = CARTESIAN_POINT('',(200.,0.,0.));
#9002 = DIRECTION('',(0.,0.,1.));
#9003 = DIRECTION('',(1.,0.,0.));
#9004 = CARTESIAN_POINT('',(0.,0.,0.));
#9005 = AXIS2_PLACEMENT_3D('',#9004,#9002,#9003);
#9007 = ITEM_DEFINED_TRANSFORMATION('','',#9005,#9000);
"""


def _found(pattern: str, text: str) -> re.Match[str]:
    match = re.search(pattern, text)
    assert match is not None, "OCCT changed the layout this test edits"
    return match


def _replaced(text: str, pattern: str, replacement: str, count: int = 1) -> str:
    text, found = re.subn(pattern, replacement, text, count=count)
    assert found, "OCCT changed the layout this test edits"
    return text


def _with(text: str, *entities: str) -> str:
    end = "ENDSEC;\nEND-ISO"
    assert text.count(end) == 1
    return text.replace(end, "\n".join([*entities, end]))


def _saved(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "edited.step"
    path.write_text(text, encoding="latin-1")
    return path


def _assert_reads(tmp_path: Path, text: str, boxes: int) -> None:
    volume = volume_m3(read_step(_saved(tmp_path, text)))
    assert volume == pytest.approx(boxes * BOX_VOLUME_M3, rel=VOLUME_RTOL)


# A solid behind a chain of relationships.


class _Part:
    """A box, and #9200: a representation with a second solid. Nothing ties them yet."""

    def __init__(self, tmp_path: Path) -> None:
        source = tmp_path / "box.step"
        write_step(BRepPrimAPI_MakeBox(*BOX_M).Shape(), source)
        text = source.read_text(encoding="latin-1")
        found = _found(rf"(#\d+) = {BREP}\('',\([^)]*\),(#\d+)\)", text)
        self.box, self.context = found[1], found[2]
        self.solid = _found(r"(#\d+) = MANIFOLD_SOLID_BREP\(", text)[1]
        self.shape = _found(r"(#\d+) = PRODUCT_DEFINITION_SHAPE\(", text)[1]
        shell = _found(r"(#\d+) = CLOSED_SHELL\(", text)[1]
        self.text = _with(text, _AXES, f"#9100 = MANIFOLD_SOLID_BREP('',{shell});")
        self.add(self.representation(9200, BREP, "#9000,#9100"))

    def add(self, *entities: str) -> None:
        self.text = _with(self.text, *entities)

    def representation(self, number: int, kind: str, items: str) -> str:
        return f"#{number} = {kind}('',({items}),{self.context});"

    def chain(self, start: str, end: str, *kinds: str) -> None:
        """Tie two representations by relationships, with an empty representation at each joint."""
        joints = [f"#{9250 + step}" for step in range(1, len(kinds))]
        self.add(
            *(
                self.representation(int(name[1:]), "SHAPE_REPRESENTATION", "#9005")
                for name in joints
            )
        )
        ends = [start, *joints, end]
        for step, kind in enumerate(kinds):
            self.add(f"#{9300 + step} = {kind}('','',{ends[step]},{ends[step + 1]});")


@pytest.fixture
def part(tmp_path: Path) -> _Part:
    return _Part(tmp_path)


def _assert_relationship_rejected(tmp_path: Path, text: str, number: int, kind: str) -> None:
    path = _saved(tmp_path, text)
    position = re.findall(r"^#(\d+) ?=", text, re.MULTILINE).index(str(number)) + 1
    with pytest.raises(StepError) as caught:
        read_step(path)
    assert str(caught.value) == (
        "STEP file has solids behind entities OCCT does not follow (1 found, first: "
        f"{kind} (entity {position} in the file)); the geometry would be incomplete: {path}"
    )


_CHAINS = pytest.mark.parametrize(
    "kinds", [(SRR, SRR), (SRR, RR), (RR, SRR), (RR,), (SRR, SRR, SRR), (RR, RR, RR)]
)


@_CHAINS
@pytest.mark.parametrize("reverse", [False, True])
def test_a_solid_behind_a_chain_of_relationships_is_rejected(
    tmp_path: Path, part: _Part, kinds: tuple[str, ...], reverse: bool
) -> None:
    ends = ("#9200", part.box) if reverse else (part.box, "#9200")
    part.chain(*ends, *(reversed(kinds) if reverse else kinds))
    # The relationship next to the solid is named.
    number = 9300 if reverse else 9299 + len(kinds)
    _assert_relationship_rejected(tmp_path, part.text, number, kinds[-1])


@_CHAINS
def test_the_only_solid_behind_a_chain_of_relationships_is_rejected(
    tmp_path: Path, part: _Part, kinds: tuple[str, ...]
) -> None:
    # It was reported as "the STEP shape has an empty bounding box".
    part.text = _replaced(
        part.text, rf"(SHAPE_DEFINITION_REPRESENTATION\([^,]*),{part.box}\)", r"\1,#9240)"
    )
    part.add(part.representation(9240, "SHAPE_REPRESENTATION", "#9005"))
    part.chain("#9240", part.box, *kinds)
    _assert_relationship_rejected(tmp_path, part.text, 9299 + len(kinds), kinds[-1])


def test_a_chain_from_a_mapped_representation_is_rejected(tmp_path: Path, part: _Part) -> None:
    part.text = _replaced(part.text, rf"({part.box} = {BREP}\('',\()", r"\1#9400,")
    part.add(
        "#9400 = MAPPED_ITEM('',#9401,#9000);",
        "#9401 = REPRESENTATION_MAP(#9005,#9240);",
        part.representation(9240, "SHAPE_REPRESENTATION", "#9005"),
    )
    part.chain("#9240", "#9200", SRR, SRR)
    _assert_relationship_rejected(tmp_path, part.text, 9301, SRR)


def test_a_chain_that_ends_in_a_transformation_is_rejected(tmp_path: Path, part: _Part) -> None:
    part.add(
        part.representation(9251, "SHAPE_REPRESENTATION", "#9005"),
        f"#9300 = {SRR}('','',{part.box},#9251);",
        f"#9301 = ({RR}('','',#9200,#9251){RR}_WITH_TRANSFORMATION(#9007){SRR}());",
    )
    _assert_relationship_rejected(tmp_path, part.text, 9301, SRR)


@pytest.mark.parametrize("kind", [SRR, RR])
def test_a_chain_that_starts_with_a_transformation_is_rejected(
    tmp_path: Path, part: _Part, kind: str
) -> None:
    part.add(
        part.representation(9251, "SHAPE_REPRESENTATION", "#9005"),
        f"#9300 = ({RR}('','',#9251,{part.box}){RR}_WITH_TRANSFORMATION(#9007){SRR}());",
        f"#9301 = {kind}('','',#9251,#9200);",
    )
    _assert_relationship_rejected(tmp_path, part.text, 9301, kind)


def test_a_chain_to_a_solid_occt_builds_reads(tmp_path: Path, part: _Part) -> None:
    # The representation at the end repeats the solid of the box.
    part.add(part.representation(9210, BREP, f"#9005,{part.solid}"))
    part.chain(part.box, "#9210", SRR, SRR)
    _assert_reads(tmp_path, part.text, 1)


def test_a_chain_to_a_representation_without_a_solid_reads(tmp_path: Path, part: _Part) -> None:
    part.add(part.representation(9210, "SHAPE_REPRESENTATION", "#9000"))
    part.chain(part.box, "#9210", SRR, RR)
    _assert_reads(tmp_path, part.text, 1)


@pytest.mark.parametrize("kind", ["DRAUGHTING_MODEL", "CONSTRUCTIVE_GEOMETRY_REPRESENTATION"])
def test_a_drawing_or_construction_geometry_behind_a_plain_relationship_reads(
    tmp_path: Path, part: _Part, kind: str
) -> None:
    part.add(part.representation(9210, kind, "#9000,#9100"))
    part.chain(part.box, "#9210", RR)
    _assert_reads(tmp_path, part.text, 1)


def test_the_shape_of_a_feature_behind_a_plain_relationship_reads(
    tmp_path: Path, part: _Part
) -> None:
    # OCCT adds the feature to the part when it can build it, so its type is one OCCT cannot build.
    part.add(part.representation(9210, "ELEMENTARY_BREP_SHAPE_REPRESENTATION", "#9000,#9100"))
    part.chain(part.box, "#9210", RR)
    part.add(
        f"#9500 = SHAPE_ASPECT('','',{part.shape},.T.);",
        "#9501 = PROPERTY_DEFINITION('','',#9500);",
        "#9502 = SHAPE_DEFINITION_REPRESENTATION(#9501,#9210);",
    )
    _assert_reads(tmp_path, part.text, 1)


# Assemblies: a housing used twice, and a cover of twice its volume.

HOUSING, COVER = "housing", "cover"
ASSEMBLY_BOXES = 4


def _placed(x_mm: float) -> TopLoc_Location:
    move = gp_Trsf()
    move.SetTranslation(gp_Vec(x_mm, 0.0, 0.0))
    return TopLoc_Location(move)


def _assembly(
    folder: Path,
    *,
    external: bool = False,
    nested: bool = False,
    housing: str = HOUSING,
    schema: str | None = None,
) -> str:
    """The text of the assembly, with the components in files of their own when ``external``."""
    folder.mkdir()
    kind = TCollection_ExtendedString("MDTV-XCAF")
    document = TDocStd_Document(kind)
    XCAFApp_Application.GetApplication_s().NewDocument(kind, document)
    shapes = XCAFDoc_DocumentTool.ShapeTool_s(document.Main())

    def named(label: object, name: str) -> object:
        TDataStd_Name.Set_s(label, TCollection_ExtendedString(name))
        return label

    assembly = named(shapes.NewShape(), "assembly")
    width, *others = BOX_MM
    box = BRepPrimAPI_MakeBox(width, *others).Shape()
    first = named(shapes.AddShape(box, False), housing)
    second = named(shapes.AddShape(BRepPrimAPI_MakeBox(2 * width, *others).Shape(), False), COVER)
    for component, x_mm in ((first, 0.0), (first, 500.0), (second, 200.0)):
        shapes.AddComponent(assembly, component, _placed(x_mm))
    if nested:
        top = named(shapes.NewShape(), "top")
        for x_mm in (0.0, 1000.0):
            shapes.AddComponent(top, assembly, _placed(x_mm))
    shapes.UpdateAssemblies()
    writer = STEPCAFControl_Writer()
    previous = Interface_Static.CVal_s("write.step.schema")
    if schema is not None:
        assert Interface_Static.SetCVal_s("write.step.schema", schema)
    mode = STEPControl_StepModelType.STEPControl_AsIs
    # A prefix, here an empty one, makes OCCT write each part to a file of its own.
    assert writer.Transfer(document, mode, "") if external else writer.Transfer(document, mode)
    path = folder / "assembly.step"
    writer.Write(str(path))
    Interface_Static.SetCVal_s("write.step.schema", previous)
    return path.read_text(encoding="latin-1")


@pytest.fixture
def external(tmp_path: Path) -> str:
    return _assembly(tmp_path / "written", external=True)


@pytest.fixture
def complete(tmp_path: Path) -> str:
    return _assembly(tmp_path / "written")


def _product(text: str, name: str) -> str:
    """The instance name of the ``PRODUCT_DEFINITION`` of the product ``name``."""
    product = _found(rf"(#\d+) = PRODUCT\('{name}'", text)[1]
    formation = _found(rf"(#\d+) = PRODUCT_DEFINITION_FORMATION\('[^']*','[^']*',{product}\)", text)
    return _found(rf"(#\d+) = PRODUCT_DEFINITION\('[^']*','[^']*',{formation[1]},", text)[1]


def _file(number: int, name: str) -> str:
    return (
        f"#{number} = DOCUMENT_FILE('{name}','',$,#{number + 1},'',$);\n"
        f"#{number + 1} = DOCUMENT_TYPE('');"
    )


def _assert_external(tmp_path: Path, text: str, count: int, name: str, file: str) -> None:
    path = _saved(tmp_path, text)
    position = re.findall(r"^(#\d+) ?=", text, re.MULTILINE).index(_product(text, name)) + 1
    with pytest.raises(StepError) as caught:
        read_step(path)
    assert str(caught.value) == (
        f"STEP file has components whose shape is in another file ({count} found, first: "
        f"'{name}' in '{file}', PRODUCT_DEFINITION (entity {position} in the file)); their "
        f"geometry is not in this file, so export the assembly as one file: {path}"
    )


@pytest.mark.parametrize("nested", [False, True])
def test_components_in_other_files_are_rejected(tmp_path: Path, nested: bool) -> None:
    text = _assembly(tmp_path / "written", external=True, nested=nested)
    assert "MANIFOLD_SOLID_BREP" not in text
    _assert_external(tmp_path, text, 2, HOUSING, "housing.stp")


def test_components_in_other_files_are_rejected_in_ap203(tmp_path: Path) -> None:
    # With this schema OCCT writes a DOCUMENT of the type "cad_filename", not a DOCUMENT_FILE.
    text = _assembly(tmp_path / "written", external=True, schema="AP203")
    assert "DOCUMENT_FILE" not in text
    with pytest.raises(StepError, match=r"\(2 found, first: 'housing' in 'housing.stp', PROD"):
        read_step(_saved(tmp_path, text))


def _emptied(text: str, name: str) -> str:
    """The assembly with the solid of one component taken out of its representation."""
    shape = _found(rf"(#\d+) = PRODUCT_DEFINITION_SHAPE\('','',{_product(text, name)}\)", text)[1]
    representation = _found(rf"SHAPE_DEFINITION_REPRESENTATION\({shape},(#\d+)\)", text)[1]
    return _replaced(
        text,
        rf"{representation} = {BREP}\('',\((#\d+),#\d+\)",
        rf"{representation} = SHAPE_REPRESENTATION('',(\1)",
    )


def _with_file(text: str, component: str, name: str) -> str:
    return _with(
        text,
        _file(9500, name),
        f"#9502 = APPLIED_DOCUMENT_REFERENCE(#9500,'',({_product(text, component)}));",
    )


@pytest.mark.parametrize("file", ["cover.stp", "COVER.STEP", "cover.CATPart", "cover", "a.pdf.stp"])
def test_one_component_in_another_file_is_rejected(
    tmp_path: Path, complete: str, file: str
) -> None:
    text = _with_file(_emptied(complete, COVER), COVER, file)
    _assert_external(tmp_path, text, 1, COVER, file)


def test_a_component_that_is_the_document_itself_is_rejected(tmp_path: Path, complete: str) -> None:
    text = _emptied(complete, COVER)
    product = _product(text, COVER)
    changed = _replaced(
        text,
        rf"{product} = PRODUCT_DEFINITION\(([^;]*)\);",
        rf"{product} = PRODUCT_DEFINITION_WITH_ASSOCIATED_DOCUMENTS(\1,(#9500));",
    )
    with pytest.raises(StepError, match=r"\(1 found, first: 'cover' in 'cover.stp', PRODUCT_DEF"):
        read_step(_saved(tmp_path, _with(changed, _file(9500, "cover.stp"))))


def test_a_component_written_as_a_complex_entity_is_rejected(tmp_path: Path, complete: str) -> None:
    text = _with_file(_emptied(complete, COVER), COVER, "cover.stp")
    text = _replaced(
        text,
        rf"{_product(text, COVER)} = (PRODUCT_DEFINITION\([^;]*\));",
        rf"{_product(text, COVER)} = (CHARACTERIZED_OBJECT('','')\1);",
    )
    with pytest.raises(StepError, match=r"\(1 found, first: a component in 'cover.stp', PROD"):
        read_step(_saved(tmp_path, text))


@pytest.mark.parametrize("referred", ["formation", "product", "shape"])
def test_a_reference_from_another_entity_of_the_component_is_rejected(
    tmp_path: Path, complete: str, referred: str
) -> None:
    text = _emptied(complete, COVER)
    definition = _product(text, COVER)
    name = {
        "formation": _found(rf"{definition} = PRODUCT_DEFINITION\('[^']*','[^']*',(#\d+)", text)[1],
        "product": _found(rf"(#\d+) = PRODUCT\('{COVER}'", text)[1],
        "shape": _found(rf"(#\d+) = PRODUCT_DEFINITION_SHAPE\('','',{definition}\)", text)[1],
    }[referred]
    text = _with(
        text, _file(9500, "cover.stp"), f"#9502 = APPLIED_DOCUMENT_REFERENCE(#9500,'',({name}));"
    )
    _assert_external(tmp_path, text, 1, COVER, "cover.stp")


@pytest.mark.parametrize("item", ["#9004", "#9510", "#9511"])
def test_a_point_is_no_shape_of_a_component(tmp_path: Path, complete: str, item: str) -> None:
    text = _with_file(_with_own_item(complete, item), COVER, "cover.stp")
    _assert_external(tmp_path, text, 1, COVER, "cover.stp")


def _with_own_item(text: str, item: str) -> str:
    """The assembly whose cover holds ``item`` in place of its solid."""
    text = _emptied(text, COVER)
    shape = _found(rf"(#\d+) = PRODUCT_DEFINITION_SHAPE\('','',{_product(text, COVER)}\)", text)[1]
    representation = _found(rf"SHAPE_DEFINITION_REPRESENTATION\({shape},(#\d+)\)", text)[1]
    return _with(
        _replaced(text, rf"({representation} = SHAPE_REPRESENTATION\('',\()", rf"\g<1>{item},"),
        _AXES,
        "#9510 = GEOMETRIC_SET('',(#9004));",
        "#9511 = VERTEX_POINT('',#9004);",
        "#9512 = POLYLINE('',(#9001,#9004));",
        "#9513 = GEOMETRIC_CURVE_SET('',(#9512));",
    )


@pytest.mark.parametrize("kind", ["PROPERTY", "SHAPE"])
def test_a_component_shape_defined_by_a_file_is_rejected(
    tmp_path: Path, complete: str, kind: str
) -> None:
    text = _emptied(complete, COVER)
    shape = _found(rf"(#\d+) = PRODUCT_DEFINITION_SHAPE\('','',{_product(text, COVER)}\)", text)[1]
    representation = _found(rf"SHAPE_DEFINITION_REPRESENTATION\({shape},(#\d+)\)", text)[1]
    text = _with(
        text,
        _file(9500, "cover.stp"),
        "#9502 = PROPERTY_DEFINITION('external definition',$,#9500);",
        f"#9503 = {kind}_DEFINITION_REPRESENTATION(#9502,{representation});",
    )
    _assert_external(tmp_path, text, 1, COVER, "cover.stp")


def test_the_step_reader_reports_an_import_error(tmp_path: Path, external: str) -> None:
    with pytest.raises(ModelImportError, match="export the assembly as one file"):
        StepReader().read(_saved(tmp_path, external), None)


def test_a_component_name_that_is_not_ascii_is_reported(tmp_path: Path) -> None:
    text = _assembly(tmp_path / "written", external=True, housing="Geh\u00e4use")
    with pytest.raises(StepError, match=r"\(2 found, first: '[^']*' in '[^']*'"):
        read_step(_saved(tmp_path, text))


def test_a_component_name_with_bytes_that_are_no_text_is_reported(
    tmp_path: Path, external: str
) -> None:
    text = external.replace("'housing'", "'geh\xe4use'")
    with pytest.raises(StepError, match="components whose shape is in another file"):
        read_step(_saved(tmp_path, text))


# Sound assemblies.


@pytest.mark.parametrize("nested", [False, True])
def test_a_complete_assembly_reads(tmp_path: Path, nested: bool) -> None:
    text = _assembly(tmp_path / "written", nested=nested)
    _assert_reads(tmp_path, text, ASSEMBLY_BOXES * (2 if nested else 1))


def test_a_component_with_a_shape_may_refer_to_a_file(tmp_path: Path, complete: str) -> None:
    _assert_reads(tmp_path, _with_file(complete, COVER, "cover.stp"), ASSEMBLY_BOXES)


def test_an_assembly_node_may_refer_to_a_file(tmp_path: Path) -> None:
    text = _assembly(tmp_path / "written", nested=True)
    _assert_reads(tmp_path, _with_file(text, "assembly", "assembly.stp"), 2 * ASSEMBLY_BOXES)


@pytest.mark.parametrize(
    "file", [None, "adhesive.pdf", "ADHESIVE.PDF", "adhesive.dwg", "adhesive.pdf;1", "a.pdf?rev=2"]
)
def test_a_component_meant_to_have_no_shape_reads(
    tmp_path: Path, complete: str, file: str | None
) -> None:
    text = _emptied(complete, COVER)
    if file is not None:
        text = _with_file(text, COVER, file)
    _assert_reads(tmp_path, text, 2)


@pytest.mark.parametrize("item", ["#9512", "#9513"])
def test_a_component_with_curves_may_refer_to_a_file(
    tmp_path: Path, complete: str, item: str
) -> None:
    text = _with_file(_with_own_item(complete, item), COVER, "skeleton.CATPart")
    _assert_reads(tmp_path, text, 2)


def test_another_view_of_a_component_with_a_shape_reads(tmp_path: Path, complete: str) -> None:
    # The file belongs to the version of the cover, which has its shape in the first view.
    definition = _product(complete, COVER)
    attributes = _found(rf"{definition} = PRODUCT_DEFINITION\(([^;]*)\);", complete)[1]
    text = _with(
        complete,
        f"#9600 = PRODUCT_DEFINITION({attributes});",
        "#9601 = NEXT_ASSEMBLY_USAGE_OCCURRENCE('9','','',"
        f"{_product(complete, 'assembly')},#9600,$);",
        _file(9500, "cover.CATPart"),
        f"#9502 = APPLIED_DOCUMENT_REFERENCE(#9500,'',({attributes.split(',')[2]}));",
    )
    _assert_reads(tmp_path, text, ASSEMBLY_BOXES)


def test_a_parts_list_of_an_assembly_with_its_own_solids_reads(
    tmp_path: Path, complete: str
) -> None:
    # The assembly holds the solid of the cover, and the cover is an entry without a placement.
    solid = re.findall(r"(#\d+) = MANIFOLD_SOLID_BREP\(", complete)[-1]
    text = _emptied(complete, COVER)
    text = _replaced(text, r"( = SHAPE_REPRESENTATION\('',\()", rf"\g<1>{solid},")
    use = _found(
        rf"(#\d+) = NEXT_ASSEMBLY_USAGE_OCCURRENCE\([^;]*,{_product(text, COVER)},\$\)", text
    )[1]
    shape = _found(rf"(#\d+) = PRODUCT_DEFINITION_SHAPE\([^;]*,{use}\s*\)", text)[1]
    placement = rf"#\d+ = CONTEXT_DEPENDENT_SHAPE_REPRESENTATION\(#\d+,{shape}\);\n"
    text = _with_file(text, COVER, "cover.stp")
    _assert_reads(tmp_path, _replaced(text, placement, ""), ASSEMBLY_BOXES)


def _with_mapped_item(text: str, items: str) -> str:
    """The assembly whose cover holds only a mapped item of a representation with ``items``."""
    text = _with_own_item(text, "#9520")
    context = _found(r"SHAPE_REPRESENTATION\('',\(#9520,#\d+\),(#\d+)\)", text)[1]
    return _with(
        text,
        "#9520 = MAPPED_ITEM('',#9521,#9005);",
        "#9521 = REPRESENTATION_MAP(#9005,#9522);",
        f"#9522 = SHAPE_REPRESENTATION('',(#9005,{items}),{context});",
    )


@pytest.mark.parametrize("solid", [True, False])
def test_a_component_with_geometry_in_a_mapped_item_may_refer_to_a_file(
    tmp_path: Path, complete: str, solid: bool
) -> None:
    item = re.findall(r"(#\d+) = MANIFOLD_SOLID_BREP\(", complete)[-1] if solid else "#9513"
    text = _with_file(_with_mapped_item(complete, item), COVER, "cover.stp")
    _assert_reads(tmp_path, text, ASSEMBLY_BOXES if solid else 2)


def test_a_point_in_a_mapped_item_is_no_shape_of_a_component(tmp_path: Path, complete: str) -> None:
    text = _with_file(_with_mapped_item(complete, "#9004"), COVER, "cover.stp")
    _assert_external(tmp_path, text, 1, COVER, "cover.stp")
