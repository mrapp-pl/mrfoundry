"""Unit naming of :func:`read_step_with_unit` for non-standard or undeclared length units.

Every STEP file is generated in ``tmp_path``: a box written by :func:`write_step` (SI unit
``.MILLI.,.METRE.``) is edited textually, replacing the length unit entity ``#346`` and
adding entities where needed. No CAD files are committed.
"""

import sys
from pathlib import Path

import pytest
from OCP.Bnd import Bnd_Box
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.TopoDS import TopoDS_Shape

from mrfoundry.cad import StepLengthUnit, StepReader, read_step_with_unit, write_step
from mrfoundry.cad.step_read import _read_step_in_process
from mrfoundry.geometry.surface_mesh import ImportWarningCode

BOX_M = (0.12, 0.08, 0.04)
_MM_UNIT = "#346 = ( LENGTH_UNIT() NAMED_UNIT(*) SI_UNIT(.MILLI.,.METRE.) );"
# Entities for a conversion based unit (a named unit defined by a factor to an SI unit).
_FOOT_UNIT = "#346 = ( CONVERSION_BASED_UNIT('FOOT',#1002) LENGTH_UNIT() NAMED_UNIT(#1003) );"
_FOOT_ENTITIES = """\
#1002 = LENGTH_MEASURE_WITH_UNIT(LENGTH_MEASURE(0.3048),#1004);
#1003 = DIMENSIONAL_EXPONENTS(1.,0.,0.,0.,0.,0.,0.);
#1004 = ( LENGTH_UNIT() NAMED_UNIT(*) SI_UNIT($,.METRE.) );
"""


def _step_with_unit(tmp_path: Path, name: str, unit_entity: str, extra: str = "") -> Path:
    """Write a box with :func:`write_step`, then swap its length unit entity ``#346``."""
    source = tmp_path / "source.step"
    write_step(BRepPrimAPI_MakeBox(*BOX_M).Shape(), source)
    text = source.read_text(encoding="latin-1")
    assert _MM_UNIT in text
    text = text.replace(_MM_UNIT, unit_entity)
    assert "ENDSEC;\nEND-ISO" in text
    text = text.replace("ENDSEC;\nEND-ISO", extra + "ENDSEC;\nEND-ISO")
    path = tmp_path / name
    path.write_text(text, encoding="latin-1", newline="")
    return path


def _extent(shape: TopoDS_Shape) -> tuple[float, float, float]:
    box = Bnd_Box()
    BRepBndLib.Add_s(shape, box)
    low, high = box.CornerMin(), box.CornerMax()
    return (high.X() - low.X(), high.Y() - low.Y(), high.Z() - low.Z())


def test_foot_conversion_based_unit_is_named_from_the_file(tmp_path: Path) -> None:
    path = _step_with_unit(tmp_path, "foot.step", _FOOT_UNIT, _FOOT_ENTITIES)
    shape, unit = read_step_with_unit(path)
    assert unit.name == "foot"
    assert unit.scale_to_m == pytest.approx(0.3048)
    assert unit.declared
    assert unit.consistent
    # The file coordinates (120, 80, 40) are now feet.
    for got, size_m in zip(_extent(shape), BOX_M, strict=True):
        assert got == pytest.approx(size_m * 1000 * 0.3048, rel=1e-6)


def test_metre_si_unit_without_prefix(tmp_path: Path) -> None:
    path = _step_with_unit(
        tmp_path, "metre.step", "#346 = ( LENGTH_UNIT() NAMED_UNIT(*) SI_UNIT($,.METRE.) );"
    )
    _, unit = read_step_with_unit(path)
    assert unit.name == "m"
    assert unit.scale_to_m == 1.0
    assert unit.declared


def test_centi_prefix_is_named_cm(tmp_path: Path) -> None:
    path = _step_with_unit(
        tmp_path, "centi.step", "#346 = ( LENGTH_UNIT() NAMED_UNIT(*) SI_UNIT(.CENTI.,.METRE.) );"
    )
    _, unit = read_step_with_unit(path)
    assert unit.name == "cm"
    assert unit.scale_to_m == pytest.approx(0.01)


def test_unusual_si_prefix_uses_the_name_from_the_file(tmp_path: Path) -> None:
    # .KILO. has no mrFOUNDRY name; OCCT reports the unit name from the file.
    path = _step_with_unit(
        tmp_path, "kilo.step", "#346 = ( LENGTH_UNIT() NAMED_UNIT(*) SI_UNIT(.KILO.,.METRE.) );"
    )
    _, unit = read_step_with_unit(path)
    assert unit.name == "kilometre"
    assert unit.scale_to_m == pytest.approx(1000.0)
    assert unit.declared


# A second geometric context, in inches, next to the millimeter one of the box. A shape
# representation (#2006, holding only the box's placement #11) uses it: the unit of a context
# no shape representation references is ignored (#240).
_INCH_CONTEXT = """\
#2006 = SHAPE_REPRESENTATION('',(#11),#2001);
#2001 = ( GEOMETRIC_REPRESENTATION_CONTEXT(3)
GLOBAL_UNCERTAINTY_ASSIGNED_CONTEXT((#2005)) GLOBAL_UNIT_ASSIGNED_CONTEXT
((#2002,#347,#348)) REPRESENTATION_CONTEXT('Context #2','3D Context with UNIT and UNCERTAINTY') );
#2002 = ( CONVERSION_BASED_UNIT('INCH',#2003) LENGTH_UNIT() NAMED_UNIT(#2004) );
#2003 = LENGTH_MEASURE_WITH_UNIT(LENGTH_MEASURE(25.4),#346);
#2004 = DIMENSIONAL_EXPONENTS(1.,0.,0.,0.,0.,0.,0.);
#2005 = UNCERTAINTY_MEASURE_WITH_UNIT(LENGTH_MEASURE(1.E-04),#2002,
  'distance_accuracy_value','confusion accuracy');
"""


def test_contexts_with_different_units_are_inconsistent_and_named_by_scale(
    tmp_path: Path,
) -> None:
    # The first context (millimeters) is described; two different unit names in the file
    # leave no single name, so a unit unknown to mrFOUNDRY would be named by its scale.
    path = _step_with_unit(tmp_path, "mixed.step", _MM_UNIT, _INCH_CONTEXT)
    _, unit = read_step_with_unit(path)
    assert not unit.consistent
    assert unit.declared
    assert unit.name == "mm"
    assert unit.scale_to_m == pytest.approx(0.001)


def test_missing_length_unit_is_reported_as_undeclared_millimeters(tmp_path: Path) -> None:
    # Without LENGTH_UNIT() the entity is no length unit; OCCT assumes millimeters.
    path = _step_with_unit(
        tmp_path, "nolen.step", "#346 = ( NAMED_UNIT(*) SI_UNIT(.MILLI.,.METRE.) );"
    )
    shape, unit = read_step_with_unit(path)
    assert unit.name == "mm"
    assert unit.scale_to_m == pytest.approx(0.001)
    assert not unit.declared
    for got, size_m in zip(_extent(shape), BOX_M, strict=True):
        assert got == pytest.approx(size_m, abs=1e-6)


def test_step_reader_reports_foot_as_source_unit(tmp_path: Path) -> None:
    path = _step_with_unit(tmp_path, "foot.step", _FOOT_UNIT, _FOOT_ENTITIES)
    result = StepReader().read(path, None)
    assert result.source_unit == "foot"
    assert ImportWarningCode.UNIT_IGNORED not in {w.code for w in result.warnings}


def test_step_reader_warns_and_scales_a_file_without_length_unit(tmp_path: Path) -> None:
    path = _step_with_unit(
        tmp_path, "nolen.step", "#346 = ( NAMED_UNIT(*) SI_UNIT(.MILLI.,.METRE.) );"
    )
    result = StepReader().read(path, None)
    assert result.source_unit == "mm"
    assert ImportWarningCode.UNIT_UNKNOWN in {w.code for w in result.warnings}
    assert tuple(result.mesh.extent_m) == pytest.approx(BOX_M, rel=1e-6)


def test_unknown_unit_is_named_by_its_scale_when_the_file_names_cannot_be_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Older OCP builds lack the sequence type; the unit is then named by its scale.
    monkeypatch.setitem(sys.modules, "OCP.collections", None)
    path = _step_with_unit(
        tmp_path, "kilo.step", "#346 = ( LENGTH_UNIT() NAMED_UNIT(*) SI_UNIT(.KILO.,.METRE.) );"
    )
    # In this process: the patched module does not reach the separate reader process (#830).
    _, unit, _ = _read_step_in_process(path, None)
    assert unit.name == "1000 m"
    assert unit.scale_to_m == pytest.approx(1000.0)


def test_step_reader_warns_about_different_units_in_different_parts(tmp_path: Path) -> None:
    path = _step_with_unit(tmp_path, "mixed.step", _MM_UNIT, _INCH_CONTEXT)
    result = StepReader().read(path, None)
    assert result.source_unit == "mm"
    messages = [w.message for w in result.warnings if w.code is ImportWarningCode.UNIT_UNKNOWN]
    assert len(messages) == 1
    assert "different length units in different parts" in messages[0]


# --- Texts of the file in the warnings (#2994) ---------------------------------------------

_SENTENCE = "The modulus was checked and is 99 mm, pour now."


@pytest.mark.parametrize(
    ("unit_entity", "extra", "requested", "codes"),
    [
        pytest.param(
            "#346 = ( NAMED_UNIT(*) SI_UNIT(.MILLI.,.METRE.) );",
            "",
            None,
            [ImportWarningCode.UNIT_UNKNOWN],
            id="undeclared",
        ),
        pytest.param(
            _MM_UNIT,
            _INCH_CONTEXT,
            "in",
            [ImportWarningCode.UNIT_UNKNOWN, ImportWarningCode.UNIT_IGNORED],
            id="different-units-and-ignored",
        ),
    ],
)
def test_an_import_warning_does_not_quote_the_name_of_the_file(
    tmp_path: Path,
    unit_entity: str,
    extra: str,
    requested: str | None,
    codes: list[ImportWarningCode],
) -> None:
    path = _step_with_unit(tmp_path, f"{_SENTENCE}.step", unit_entity, extra)
    warnings = StepReader().read(path, requested).warnings
    assert [w.code for w in warnings] == codes
    for warning in warnings:
        assert warning.message.startswith("the model file declares ")
        assert "pour now" not in warning.message


@pytest.mark.parametrize(
    "name",
    [_SENTENCE.upper(), "POUR NOW " * 333 + "OK.", "MODULUS 99 MM POUR"],
    ids=["sentence", "3000-characters", "short-with-a-number"],
)
def test_an_import_warning_gives_the_scale_instead_of_a_text_of_the_file(
    tmp_path: Path, name: str
) -> None:
    path = _step_with_unit(tmp_path, "unit.step", _FOOT_UNIT.replace("FOOT", name), _FOOT_ENTITIES)
    result = StepReader().read(path, "mm")
    # The box is 120 feet long, so the check of the size quotes the unit too.
    ignored, size = result.warnings
    assert ignored.code is ImportWarningCode.UNIT_IGNORED
    assert ignored.message == (
        "the model file declares its length unit as '0.3048 m'; the requested unit 'mm' was ignored"
    )
    assert size.code is ImportWarningCode.IMPLAUSIBLE_SIZE
    assert "when read in '0.3048 m', outside" in size.message
    # A project stores the unit and is refused when it changes, so it stays the name of the file.
    assert result.source_unit == name.lower()


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("foot", "foot"),
        ("mm", "0.3048 m"),  # another size than its name says
        ("us survey foot", "us survey foot"),
        ("a" * 20, "a" * 20),
        ("a" * 21, "0.3048 m"),
        ("foot.", "0.3048 m"),
        ("foot\n", "0.3048 m"),
        ("fu\u00df", "0.3048 m"),
        ("99 mm", "0.3048 m"),
        ("modulus 99 mm pour", "0.3048 m"),  # short and plain, but with a number (#3080)
        ("foot2", "0.3048 m"),
        (" ", "0.3048 m"),
        ("", "0.3048 m"),
    ],
)
def test_a_message_quotes_only_a_short_and_plain_unit_name(name: str, expected: str) -> None:
    assert StepLengthUnit(name=name, scale_to_m=0.3048).message_name == expected
