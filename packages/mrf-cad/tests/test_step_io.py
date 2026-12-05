"""Tests for STEP import/export and the meter/millimeter conversion at the boundary."""

from pathlib import Path

import pytest
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.IFSelect import IFSelect_RetDone
from OCP.Interface import Interface_Static
from OCP.STEPControl import STEPControl_AsIs, STEPControl_Reader, STEPControl_Writer

from mrfoundry.cad import (
    StepSchema,
    fuse_with_casting,
    is_valid,
    make_box_with_cylinder,
    make_cylindrical_riser,
    read_step,
    volume_m3,
    write_step,
)

# Acceptance tolerance of the STEP round trip: volume within +-0.1 %.
REL_TOL = 1e-3

# Markers of the FILE_SCHEMA header line written by OCCT for each protocol.
SCHEMA_MARKERS: dict[str, str] = {
    "AP214": "AUTOMOTIVE_DESIGN",
    "AP242": "AP242_MANAGED_MODEL_BASED_3D_ENGINEERING",
}


def _file_schema(path: Path) -> str:
    """Return the FILE_SCHEMA header entity (it may span several lines)."""
    text = path.read_text(encoding="ascii", errors="replace")
    start = text.find("FILE_SCHEMA")
    assert start >= 0, f"no FILE_SCHEMA entity in {path}"
    return text[start : text.index(";", start)]


@pytest.mark.parametrize("schema", ["AP214", "AP242"])
def test_step_round_trip_keeps_volume(tmp_path: Path, schema: StepSchema) -> None:
    solid = make_box_with_cylinder()
    path = tmp_path / f"demo_{schema}.step"

    write_step(solid, path, schema)
    shape = read_step(path)

    assert SCHEMA_MARKERS[schema] in _file_schema(path)
    assert is_valid(shape)
    assert volume_m3(shape) == pytest.approx(volume_m3(solid), rel=REL_TOL)


def test_write_step_restores_global_writer_settings(tmp_path: Path) -> None:
    before = (
        Interface_Static.CVal_s("write.step.schema"),
        Interface_Static.CVal_s("write.step.unit"),
    )
    write_step(make_box_with_cylinder(), tmp_path / "demo.step", "AP242")
    after = Interface_Static.CVal_s("write.step.schema"), Interface_Static.CVal_s("write.step.unit")
    assert after == before


def test_written_file_is_in_millimeters(tmp_path: Path) -> None:
    box_m = BRepPrimAPI_MakeBox(0.01, 0.02, 0.03).Shape()
    path = tmp_path / "box.step"

    write_step(box_m, path)

    text = path.read_text(encoding="ascii", errors="replace")
    assert "SI_UNIT(.MILLI.,.METRE.)" in text
    # A plain OCCT reader works in millimeters: 10 x 20 x 30 mm = 6000 mm^3.
    reader = STEPControl_Reader()
    assert reader.ReadFile(str(path)) == IFSelect_RetDone
    reader.TransferRoots()
    assert volume_m3(reader.OneShape()) == pytest.approx(6000.0, rel=1e-9)


@pytest.mark.parametrize(("file_unit", "unit_in_mm"), [("MM", 1.0), ("M", 1000.0)])
def test_read_step_converts_file_units_to_meters(
    tmp_path: Path, file_unit: str, unit_in_mm: float
) -> None:
    # Box of 10 x 20 x 30 mm built in millimeters, written in the given file unit
    # with OCCT directly (not through write_step).
    path = tmp_path / f"box_{file_unit}.step"
    writer = STEPControl_Writer()
    saved_unit = Interface_Static.CVal_s("write.step.unit")
    try:
        Interface_Static.SetCVal_s("write.step.unit", file_unit)
        writer.Transfer(BRepPrimAPI_MakeBox(10.0, 20.0, 30.0).Shape(), STEPControl_AsIs)
        assert writer.Write(str(path)) == IFSelect_RetDone
    finally:
        Interface_Static.SetCVal_s("write.step.unit", saved_unit)
    if unit_in_mm != 1.0:
        assert "SI_UNIT(.MILLI.,.METRE.)" not in path.read_text(encoding="ascii")

    shape = read_step(path)

    assert volume_m3(shape) == pytest.approx(0.01 * 0.02 * 0.03, rel=1e-9)


def test_riser_fused_with_casting_from_step(tmp_path: Path) -> None:
    # Casting arrives as a STEP file (generated here, no CAD files in the repo).
    casting_path = tmp_path / "casting.step"
    write_step(BRepPrimAPI_MakeBox(0.3, 0.2, 0.1).Shape(), casting_path)
    casting = read_step(casting_path)
    riser = make_cylindrical_riser(0.08, 0.12, 0.05, 0.02, (0.15, 0.1, 0.1), (0.0, 0.0, 1.0))

    fused = fuse_with_casting(casting, riser)
    assert is_valid(fused)
    expected = volume_m3(casting) + volume_m3(riser)
    assert volume_m3(fused) == pytest.approx(expected, rel=REL_TOL)

    out_path = tmp_path / "casting_with_riser.step"
    write_step(fused, out_path, "AP242")
    reread = read_step(out_path)
    assert is_valid(reread)
    assert volume_m3(reread) == pytest.approx(expected, rel=REL_TOL)


def test_read_step_missing_file(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        read_step(tmp_path / "missing.step")


def test_read_step_rejects_garbage(tmp_path: Path) -> None:
    from mrfoundry.cad import StepError

    path = tmp_path / "garbage.step"
    path.write_text("not a STEP file\n", encoding="ascii")
    with pytest.raises(StepError):
        read_step(path)


def test_write_step_rejects_unknown_schema(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="unsupported STEP schema"):
        write_step(make_box_with_cylinder(), tmp_path / "x.step", "AP203")  # type: ignore[arg-type]
