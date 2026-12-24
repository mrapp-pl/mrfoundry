"""A STEP file with a solid behind an entity OCCT does not follow is rejected (#2277).

OCCT leaves out everything behind such an entity, for example an
``ELEMENTARY_BREP_SHAPE_REPRESENTATION``, without a message, so an ordinary B-rep solid went
missing from the shape. Every STEP file here is a fictitious part written by :func:`write_step`,
with entities added to or changed in its text in ``tmp_path``. No CAD files are committed.
"""

import re
from pathlib import Path

import pytest
from OCP.BRep import BRep_Builder
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.gp import gp_Trsf, gp_Vec
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS_Compound

from mrfoundry.cad import StepError, StepReader, read_step, write_step
from mrfoundry.cad.solids import volume_m3
from mrfoundry.geometry.model_readers import ModelImportError

# Bound for volumes read back, as in test_step_roundtrip.py.
VOLUME_RTOL = 1e-6

BOX_M = (0.06, 0.05, 0.08)
BOX_VOLUME_M3 = BOX_M[0] * BOX_M[1] * BOX_M[2]

BREP = "ADVANCED_BREP_SHAPE_REPRESENTATION"
ELEMENTARY = "ELEMENTARY_BREP_SHAPE_REPRESENTATION"
NOT_FOLLOWED = [ELEMENTARY, "REPRESENTATION"]
USE = "NEXT_ASSEMBLY_USAGE_OCCURRENCE"

# In the units of the file (millimeters): a placement at (200, 0, 0), another one at the origin
# and the way between the two.
_HELPERS = """\
#9000 = AXIS2_PLACEMENT_3D('',#9001,#9002,#9003);
#9001 = CARTESIAN_POINT('',(200.,0.,0.));
#9002 = DIRECTION('',(0.,0.,1.));
#9003 = DIRECTION('',(1.,0.,0.));
#9004 = CARTESIAN_POINT('',(0.,0.,0.));
#9005 = AXIS2_PLACEMENT_3D('',#9004,#9002,#9003);
#9006 = CIRCLE('',#9000,10.);
#9007 = ITEM_DEFINED_TRANSFORMATION('','',#9005,#9000);
"""


class _Text:
    """The text of a STEP file that a test changes, and the names of its entities."""

    def __init__(self, tmp_path: Path, text: str) -> None:
        self._path = tmp_path / "part.step"
        self._text = text
        self.box = self.name(BREP)
        self.solid = self.name("MANIFOLD_SOLID_BREP")
        self.shape = self.name("PRODUCT_DEFINITION_SHAPE")
        self.product = self.name("PRODUCT_DEFINITION")
        self.context = self.match(rf"{BREP}\('',\([^)]*\),(#\d+)\)")[1]

    def match(self, pattern: str) -> re.Match[str]:
        found = re.search(pattern, self._text)
        assert found is not None, "write_step changed the layout this test edits"
        return found

    def name(self, kind: str) -> str:
        """The instance name of the first ``kind`` entity."""
        return self.match(rf"(#\d+) = {kind}\(")[1]

    def replace(self, pattern: str, replacement: str, count: int = 1) -> None:
        self._text, found = re.subn(pattern, replacement, self._text, count=count)
        assert found, "write_step changed the layout this test edits"

    def add(self, *entities: str) -> None:
        end = "ENDSEC;\nEND-ISO"
        assert self._text.count(end) == 1
        self._text = self._text.replace(end, "\n".join([*entities, end]))

    def add_item(self, item: str) -> None:
        """Add ``item`` to the items of the first B-rep representation."""
        self.replace(rf"({BREP}\('',\([^)]*)\)", rf"\1,{item})")

    def representation(self, number: int, kind: str, items: str) -> str:
        return f"#{number} = {kind}('',({items}),{self.context});"

    def write(self) -> Path:
        self._path.write_text(self._text, encoding="latin-1")
        return self._path


@pytest.fixture
def part(tmp_path: Path) -> _Text:
    """One box, and #9100: a second solid that no representation holds yet."""
    source = tmp_path / "box.step"
    write_step(BRepPrimAPI_MakeBox(*BOX_M).Shape(), source)
    text = _Text(tmp_path, source.read_text(encoding="latin-1"))
    text.add(_HELPERS, f"#9100 = MANIFOLD_SOLID_BREP('',{text.name('CLOSED_SHELL')});")
    return text


@pytest.fixture
def assembly(tmp_path: Path) -> _Text:
    """Two components: a box and one of twice its volume."""
    builder, compound = BRep_Builder(), TopoDS_Compound()
    builder.MakeCompound(compound)
    for x_m, width_m in ((0.5, BOX_M[0]), (5.0, 2 * BOX_M[0])):
        move = gp_Trsf()
        move.SetTranslation(gp_Vec(x_m, 0.0, 0.0))
        box = BRepPrimAPI_MakeBox(width_m, *BOX_M[1:]).Shape()
        builder.Add(compound, box.Moved(TopLoc_Location(move)))
    source = tmp_path / "assembly.step"
    write_step(compound, source)
    text = _Text(tmp_path, source.read_text(encoding="latin-1"))
    text.add(_HELPERS)
    return text


def _related(first: str, second: str, *, number: int = 9300) -> str:
    return f"#{number} = SHAPE_REPRESENTATION_RELATIONSHIP('','',{first},{second});"


def _mapped(representation: str, number: int = 9400) -> str:
    """A mapped item that places ``representation``."""
    return (
        f"#{number} = MAPPED_ITEM('',#{number + 1},#9000);\n"
        f"#{number + 1} = REPRESENTATION_MAP(#9000,{representation});"
    )


def _complex_mapped(representation: str) -> str:
    return (
        "#9400 = (GEOMETRIC_REPRESENTATION_ITEM()MAPPED_ITEM(#9401,#9000)"
        f"REPRESENTATION_ITEM(''));\n#9401 = REPRESENTATION_MAP(#9000,{representation});"
    )


def _complex_representation(part: _Text) -> str:
    return (
        f"#9200 = ({BREP}()REPRESENTATION('',(#9000,#9100),{part.context})SHAPE_REPRESENTATION());"
    )


def _assert_rejected(text: _Text, kind: str, count: int = 1, note: str = "") -> None:
    path = text.write()
    with pytest.raises(StepError) as caught:
        read_step(path)
    pattern = (
        rf"STEP file has solids behind entities OCCT does not follow \({count} found, first: "
        rf"{kind} \(entity (\d+) in the file\){note}\); the geometry would be incomplete: "
    )
    found = re.match(pattern, str(caught.value))
    assert found is not None, str(caught.value)
    assert str(caught.value).endswith(str(path))
    # The position is that of an entity of this type.
    instances = re.findall(r"^#\d+ = ?([^;]*);", path.read_text(encoding="latin-1"), re.MULTILINE)
    assert re.search(rf"\b{kind}\(", instances[int(found[1]) - 1])


def _assert_component_rejected(text: _Text, count: int = 1) -> None:
    _assert_rejected(text, USE, count, ", a component OCCT does not place")


def _assert_reads(text: _Text, boxes: int) -> None:
    volume = volume_m3(read_step(text.write()))
    assert volume == pytest.approx(boxes * BOX_VOLUME_M3, rel=VOLUME_RTOL)


# A representation of a type OCCT does not build a shape from.


@pytest.mark.parametrize("kind", NOT_FOLLOWED)
@pytest.mark.parametrize("pair", ["{box},#9200", "#9200,{box}"])
def test_a_related_representation_is_rejected(part: _Text, kind: str, pair: str) -> None:
    pair = pair.format(box=part.box)
    part.add(part.representation(9200, kind, "#9000,#9100"), _related(*pair.split(",")))
    _assert_rejected(part, kind)


def test_a_repeated_solid_in_a_related_representation_is_rejected(part: _Text) -> None:
    # The file of the issue: the solid of the box itself. OCCT adds it again when it can.
    part.add(part.representation(9200, ELEMENTARY, part.solid), _related(part.box, "#9200"))
    _assert_rejected(part, ELEMENTARY)


@pytest.mark.parametrize("kind", NOT_FOLLOWED)
def test_a_mapped_representation_is_rejected(part: _Text, kind: str) -> None:
    part.add_item("#9400")
    part.add(part.representation(9200, kind, "#9000,#9100"), _mapped("#9200"))
    _assert_rejected(part, kind)


@pytest.mark.parametrize("kind", NOT_FOLLOWED)
def test_a_second_representation_of_the_product_is_rejected(part: _Text, kind: str) -> None:
    part.add(
        part.representation(9200, kind, "#9000,#9100"),
        f"#9500 = SHAPE_DEFINITION_REPRESENTATION({part.shape},#9200);",
    )
    _assert_rejected(part, kind)


def test_a_representation_that_places_the_solid_with_a_mapped_item_is_rejected(
    part: _Text,
) -> None:
    part.add(
        part.representation(9200, BREP, "#9000,#9100"),
        _mapped("#9200"),
        part.representation(9201, ELEMENTARY, "#9000,#9400"),
        _related(part.box, "#9201"),
    )
    _assert_rejected(part, ELEMENTARY)


def test_a_representation_related_to_a_mapped_one_is_rejected(part: _Text) -> None:
    part.add_item("#9400")
    part.add(
        part.representation(9200, ELEMENTARY, "#9000,#9100"),
        part.representation(9201, "SHAPE_REPRESENTATION", "#9000"),
        _mapped("#9201"),
        _related("#9201", "#9200"),
    )
    _assert_rejected(part, ELEMENTARY)


def test_the_only_representation_is_still_rejected_as_a_file_without_a_shape(part: _Text) -> None:
    part.replace(BREP, ELEMENTARY)
    with pytest.raises(StepError, match="contains no transferable shape"):
        read_step(part.write())


def test_a_solid_occt_does_not_translate_is_found_there_too(part: _Text) -> None:
    part.add(
        "#9101 = BLOCK('',#9000,40.,40.,40.);",
        part.representation(9200, ELEMENTARY, "#9000,#9101"),
        _related(part.box, "#9200"),
    )
    _assert_rejected(part, ELEMENTARY)


# Entities written in a complex form OCCT does not resolve.


def test_a_complex_shape_representation_is_rejected(part: _Text) -> None:
    part.add(_complex_representation(part), _related(part.box, "#9200"))
    _assert_rejected(part, BREP)


def test_a_mapped_complex_shape_representation_is_rejected(part: _Text) -> None:
    part.add_item("#9400")
    part.add(_complex_representation(part), _mapped("#9200"))
    _assert_rejected(part, BREP)


def test_a_complex_mapped_item_is_rejected(part: _Text) -> None:
    part.add_item("#9400")
    part.add(part.representation(9200, BREP, "#9000,#9100"), _complex_mapped("#9200"))
    _assert_rejected(part, "MAPPED_ITEM")


def test_a_complex_relationship_is_rejected(part: _Text) -> None:
    part.add(
        part.representation(9200, BREP, "#9000,#9100"),
        f"#9300 = (REPRESENTATION_RELATIONSHIP('','',{part.box},#9200)"
        "SHAPE_REPRESENTATION_RELATIONSHIP());",
    )
    _assert_rejected(part, "SHAPE_REPRESENTATION_RELATIONSHIP")


def test_a_complex_shape_definition_is_rejected(part: _Text) -> None:
    part.add(
        part.representation(9200, BREP, "#9000,#9100"),
        f"#9500 = (PROPERTY_DEFINITION_REPRESENTATION({part.shape},#9200)"
        "SHAPE_DEFINITION_REPRESENTATION());",
    )
    _assert_rejected(part, "SHAPE_DEFINITION_REPRESENTATION")


def test_a_relationship_with_a_transformation_and_no_component_is_rejected(part: _Text) -> None:
    part.add(
        part.representation(9200, BREP, "#9000,#9100"),
        f"#9300 = (REPRESENTATION_RELATIONSHIP('','',#9200,{part.box})"
        "REPRESENTATION_RELATIONSHIP_WITH_TRANSFORMATION(#9007)"
        "SHAPE_REPRESENTATION_RELATIONSHIP());",
    )
    _assert_rejected(part, "SHAPE_REPRESENTATION_RELATIONSHIP")


def test_each_lost_entity_is_counted_and_the_first_one_named(part: _Text) -> None:
    part.add_item("#9400")
    part.add(
        part.representation(9200, BREP, "#9000,#9100"),
        _complex_mapped("#9200"),
        part.representation(9201, ELEMENTARY, "#9000,#9100"),
        _related(part.box, "#9201"),
        _related("#9201", part.box, number=9301),
    )
    _assert_rejected(part, "MAPPED_ITEM", count=2)


def test_the_step_reader_reports_an_import_error(part: _Text) -> None:
    part.add(part.representation(9200, ELEMENTARY, "#9100"), _related(part.box, "#9200"))
    with pytest.raises(ModelImportError, match="behind entities OCCT does not follow"):
        StepReader().read(part.write(), None)


# Components of an assembly.

_PLACEMENT = r"#\d+ = CONTEXT_DEPENDENT_SHAPE_REPRESENTATION\([^;]*;\n"


def _subassembly(assembly: _Text) -> tuple[str, str]:
    """The products of the assembly and of its first component."""
    use = assembly.match(rf"{USE}\('[^']*','[^']*','[^']*',(#\d+),(#\d+)")
    return use[1], use[2]


@pytest.mark.parametrize("count", [1, 2])
def test_a_component_without_a_placement_is_rejected(assembly: _Text, count: int) -> None:
    assembly.replace(_PLACEMENT, "", count=count)
    _assert_component_rejected(assembly, count)


def test_a_component_with_a_complex_placement_is_rejected(assembly: _Text) -> None:
    assembly.replace(
        r"= (CONTEXT_DEPENDENT_SHAPE_REPRESENTATION\([^;]*\));", r"= (\1REPRESENTATION_ITEM(''));"
    )
    _assert_component_rejected(assembly)


def test_a_second_use_of_a_component_without_a_placement_is_rejected(assembly: _Text) -> None:
    top, component = _subassembly(assembly)
    assembly.add(f"#9600 = {USE}('3','','',{top},{component},$);")
    _assert_component_rejected(assembly)


def _product_like(assembly: _Text, number: int, product: str) -> str:
    """A new product definition with the attributes of ``product`` and no shape."""
    attributes = assembly.match(rf"{product} = PRODUCT_DEFINITION\(([^;]*)\);")[1]
    return f"#{number} = PRODUCT_DEFINITION({attributes});"


@pytest.mark.parametrize("with_shape", [False, True])
def test_a_subassembly_without_a_placement_is_named_itself(
    assembly: _Text, with_shape: bool
) -> None:
    # OCCT does not build its components either, but those have a placement.
    top, _component = _subassembly(assembly)
    assembly.add(_product_like(assembly, 9601, top), f"#9600 = {USE}('3','','',#9601,{top},$);")
    if with_shape:
        assembly.add(
            "#9602 = PRODUCT_DEFINITION_SHAPE('','',#9601);",
            assembly.representation(9603, "SHAPE_REPRESENTATION", "#9000"),
            "#9604 = SHAPE_DEFINITION_REPRESENTATION(#9602,#9603);",
        )
    path = assembly.write()
    names = re.findall(r"^(#\d+) = ", path.read_text("latin-1"), re.MULTILINE)
    position = names.index("#9600") + 1
    with pytest.raises(StepError, match=rf"\(1 found, first: {USE} \(entity {position} in"):
        read_step(path)


def _complex_use(number: str, assembly: str, component: str) -> str:
    return (
        f"{number} = (ASSEMBLY_COMPONENT_USAGE($){USE}()"
        f"PRODUCT_DEFINITION_RELATIONSHIP('3','','',{assembly},{component})"
        "PRODUCT_DEFINITION_USAGE());"
    )


def test_a_second_use_written_as_a_complex_entity_is_rejected(assembly: _Text) -> None:
    assembly.add(_complex_use("#9600", *_subassembly(assembly)))
    _assert_component_rejected(assembly)


def test_the_only_use_written_as_a_complex_entity_reads(assembly: _Text) -> None:
    # OCCT takes the component for a product of its own and builds it.
    use = assembly.name(USE)
    products = _subassembly(assembly)
    assembly.replace(rf"{use} = {USE}\([^;]*;", _complex_use(use, *products))
    _assert_reads(assembly, 3)


def _solids(assembly: _Text) -> str:
    return ",".join(
        re.findall(r"(#\d+) = MANIFOLD_SOLID_BREP\(", assembly.write().read_text("latin-1"))
    )


@pytest.mark.parametrize("way", ["items", "related", "mapped"])
def test_an_assembly_that_holds_the_solids_itself_reads(assembly: _Text, way: str) -> None:
    # The uses of the components are only a parts list.
    solids = _solids(assembly)
    top = assembly.name("SHAPE_REPRESENTATION")
    assembly.replace(_PLACEMENT, "", count=0)
    assembly.add(assembly.representation(9200, BREP, f"#9000,{solids}"))
    if way == "related":
        assembly.add(_related(top, "#9200"))
    else:
        item = solids if way == "items" else "#9400"
        assembly.replace(r" = SHAPE_REPRESENTATION\('',\(", rf"\g<0>{item},")
        assembly.add(_mapped("#9200"))
    _assert_reads(assembly, 3)


def test_a_component_mapped_through_a_group_reads(assembly: _Text) -> None:
    # Two uses of the first component: one mapped item in a group that is mapped twice.
    first = assembly.name(BREP)
    top, component = _subassembly(assembly)
    assembly.replace(_PLACEMENT, "")
    assembly.replace(r" = SHAPE_REPRESENTATION\('',\(", r"\g<0>#9402,#9404,")
    assembly.add(
        assembly.representation(9200, "SHAPE_REPRESENTATION", "#9000,#9400"),
        _mapped(first),
        _mapped("#9200", 9402),
        _mapped("#9200", 9404),
        f"#9600 = {USE}('3','','',{top},{component},$);",
    )
    _assert_reads(assembly, 4)


def test_another_view_of_the_assembly_without_a_shape_reads(assembly: _Text) -> None:
    top, component = _subassembly(assembly)
    assembly.add(
        _product_like(assembly, 9601, top), f"#9600 = {USE}('3','','',#9601,{component},$);"
    )
    _assert_reads(assembly, 3)


def test_a_component_that_shares_its_solid_with_a_placed_one_is_rejected(assembly: _Text) -> None:
    first = assembly.name(BREP)
    solids = _solids(assembly).split(",")
    assembly.replace(_PLACEMENT, "")
    assembly.replace(rf"({first} = {BREP}\('',\([^)]*){solids[0]}\)", rf"\g<1>{solids[1]})")
    _assert_component_rejected(assembly)


def test_a_component_of_a_type_not_followed_is_rejected_once(assembly: _Text) -> None:
    # The use of the component is lost too; the reason is the representation.
    assembly.replace(BREP, ELEMENTARY)
    _assert_rejected(assembly, ELEMENTARY)


def test_an_assembly_that_places_its_components_with_mapped_items_reads(assembly: _Text) -> None:
    first, second = re.findall(rf"(#\d+) = {BREP}\(", assembly.write().read_text("latin-1"))
    assembly.replace(_PLACEMENT, "", count=0)
    assembly.replace(r" = SHAPE_REPRESENTATION\('',\(", r"\g<0>#9400,#9402,")
    assembly.add(_mapped(first), _mapped(second, 9402))
    _assert_reads(assembly, 3)


def test_a_mapped_component_with_one_use_too_many_is_rejected(assembly: _Text) -> None:
    first, second = re.findall(rf"(#\d+) = {BREP}\(", assembly.write().read_text("latin-1"))
    top, component = _subassembly(assembly)
    assembly.replace(_PLACEMENT, "", count=0)
    assembly.replace(r" = SHAPE_REPRESENTATION\('',\(", r"\g<0>#9400,#9402,")
    assembly.add(
        _mapped(first), _mapped(second, 9402), f"#9600 = {USE}('3','','',{top},{component},$);"
    )
    _assert_component_rejected(assembly)


def test_a_component_without_geometry_needs_no_placement(assembly: _Text) -> None:
    top, component = _subassembly(assembly)
    assembly.add(
        _product_like(assembly, 9601, component), f"#9600 = {USE}('3','','',{top},#9601,$);"
    )
    _assert_reads(assembly, 3)


# Lost entities that take no solid of a product with them.


@pytest.mark.parametrize("kind", [BREP, ELEMENTARY, "REPRESENTATION"])
def test_a_representation_no_product_uses_does_not_reject_the_file(part: _Text, kind: str) -> None:
    part.add(part.representation(9200, kind, "#9000,#9100"))
    _assert_reads(part, 1)


@pytest.mark.parametrize("kind", ["DRAUGHTING_MODEL", "CONSTRUCTIVE_GEOMETRY_REPRESENTATION"])
def test_a_related_drawing_or_construction_geometry_does_not_reject_the_file(
    part: _Text, kind: str
) -> None:
    # Drawings place the part itself with a mapped item.
    part.add(
        part.representation(9200, kind, "#9000,#9400"),
        _mapped(part.box),
        _related(part.box, "#9200"),
    )
    _assert_reads(part, 1)


def test_a_complex_drawing_does_not_reject_the_file(part: _Text) -> None:
    part.add(
        "#9200 = (CHARACTERIZED_OBJECT('','')CHARACTERIZED_REPRESENTATION()DRAUGHTING_MODEL()"
        f"REPRESENTATION('',(#9000,#9400),{part.context})SHAPE_REPRESENTATION());",
        _mapped(part.box),
        _related(part.box, "#9200"),
    )
    _assert_reads(part, 1)


@pytest.mark.parametrize("kind", NOT_FOLLOWED)
@pytest.mark.parametrize("item", ["#9000", "#9006", "#9101"])
def test_a_lost_representation_without_a_solid_does_not_reject_the_file(
    part: _Text, kind: str, item: str
) -> None:
    part.add_item("#9400")
    part.add(
        "#9101 = GEOMETRIC_CURVE_SET('',(#9006));",
        part.representation(9200, kind, item),
        _related(part.box, "#9200"),
        _mapped("#9200"),
        f"#9500 = SHAPE_DEFINITION_REPRESENTATION({part.shape},#9200);",
    )
    _assert_reads(part, 1)


def test_a_complex_mapped_item_without_a_solid_does_not_reject_the_file(part: _Text) -> None:
    part.add_item("#9400")
    part.add(
        part.representation(9200, "SHAPE_REPRESENTATION", "#9000,#9006"), _complex_mapped("#9200")
    )
    _assert_reads(part, 1)


def test_the_shape_of_a_feature_does_not_reject_the_file(part: _Text) -> None:
    part.add(
        part.representation(9200, ELEMENTARY, "#9000,#9100"),
        f"#9500 = SHAPE_ASPECT('','',{part.shape},.T.);",
        "#9501 = PROPERTY_DEFINITION('','',#9500);",
        "#9502 = SHAPE_DEFINITION_REPRESENTATION(#9501,#9200);",
    )
    _assert_reads(part, 1)


def test_a_complex_relationship_between_shapes_occt_builds_does_not_reject_the_file(
    part: _Text,
) -> None:
    part.add(
        part.representation(9200, BREP, "#9000,#9100"),
        f"#9500 = SHAPE_DEFINITION_REPRESENTATION({part.shape},#9200);",
        f"#9300 = (REPRESENTATION_RELATIONSHIP('','',{part.box},#9200)"
        "SHAPE_REPRESENTATION_RELATIONSHIP());",
    )
    _assert_reads(part, 2)


@pytest.mark.parametrize("pair", ["{box},#9200", "#9200,{box}"])
def test_a_related_representation_occt_follows_is_read(part: _Text, pair: str) -> None:
    pair = pair.format(box=part.box)
    part.add(part.representation(9200, BREP, "#9000,#9100"), _related(*pair.split(",")))
    _assert_reads(part, 2)


def test_many_lost_entities_do_not_slow_the_read_down(part: _Text) -> None:
    names = [f"#{number}" for number in range(10000, 18000)]
    part.add_item(",".join(names))
    part.add(
        part.representation(9200, "SHAPE_REPRESENTATION", "#9000"),
        "#9401 = REPRESENTATION_MAP(#9000,#9200);",
        *(
            f"{name} = (GEOMETRIC_REPRESENTATION_ITEM()MAPPED_ITEM(#9401,#9000)"
            "REPRESENTATION_ITEM(''));"
            for name in names
        ),
    )
    volume = volume_m3(read_step(part.write(), timeout_s=20.0))
    assert volume == pytest.approx(BOX_VOLUME_M3, rel=VOLUME_RTOL)
