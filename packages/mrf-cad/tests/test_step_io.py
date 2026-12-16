"""Tests for STEP import/export and the meter/millimeter conversion at the boundary."""

import os
import re
import stat
import time
from collections.abc import Callable
from pathlib import Path

import pytest
from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt, gp_Trsf, gp_Vec
from OCP.IFSelect import IFSelect_RetDone, IFSelect_RetFail
from OCP.Interface import Interface_Static
from OCP.ShapeBuild import ShapeBuild_ReShape
from OCP.STEPControl import STEPControl_AsIs, STEPControl_Reader, STEPControl_Writer
from OCP.TopAbs import TopAbs_FACE, TopAbs_SHELL
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS_Shape

from mrfoundry.cad import (
    InvalidShapeError,
    StepError,
    StepSchema,
    fuse_with_casting,
    is_valid,
    make_box_with_cylinder,
    make_cylindrical_riser,
    read_step,
    volume_m3,
    write_step,
)
from mrfoundry.cad.step_io import _normalize_product_index, _renumber_products

# Acceptance tolerance of the STEP round trip: volume within +-0.1 %.
REL_TOL = 1e-3

# The FILE_SCHEMA schema identifier written by OCCT for each protocol (observed with OCCT).
SCHEMA_IDENTIFIERS: dict[str, str] = {
    "AP214": "AUTOMOTIVE_DESIGN { 1 0 10303 214 1 1 1 1 }",
    "AP242": "AP242_MANAGED_MODEL_BASED_3D_ENGINEERING_MIM_LF {1 0 10303 442 1 1 4 }",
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

    header = _file_schema(path)
    assert re.findall(r"'([^']*)'", header) == [SCHEMA_IDENTIFIERS[schema]]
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


def _invalid_solid() -> TopoDS_Shape:
    """A box whose shell is missing one face, so it is no longer closed."""
    box = BRepPrimAPI_MakeBox(0.01, 0.02, 0.03).Shape()
    face = next(iter(_faces(box)))
    reshape = ShapeBuild_ReShape()
    reshape.Remove(face)
    return reshape.Apply(box)


def _faces(shape: TopoDS_Shape) -> list[TopoDS_Shape]:
    explorer = TopExp_Explorer(shape, TopAbs_FACE)
    faces = []
    while explorer.More():
        faces.append(explorer.Current())
        explorer.Next()
    return faces


def test_write_step_rejects_invalid_shape_and_creates_no_file(tmp_path: Path) -> None:
    shape = _invalid_solid()
    assert not is_valid(shape)
    path = tmp_path / "invalid.step"

    with pytest.raises(InvalidShapeError, match="invalid shape"):
        write_step(shape, path)

    assert list(tmp_path.iterdir()) == []


def test_write_step_failure_keeps_existing_target_and_removes_temp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "keep.step"
    path.write_text("previous content", encoding="ascii")

    def fail_write(self: STEPControl_Writer, name: str) -> int:
        Path(name).write_text("partial", encoding="ascii")
        return int(IFSelect_RetFail)

    monkeypatch.setattr(STEPControl_Writer, "Write", fail_write, raising=False)
    with pytest.raises(StepError, match="cannot write STEP file"):
        write_step(make_box_with_cylinder(), path)

    assert path.read_text(encoding="ascii") == "previous content"
    assert [p.name for p in tmp_path.iterdir()] == ["keep.step"]


def test_write_step_replaces_existing_target(tmp_path: Path) -> None:
    path = tmp_path / "out.step"
    path.write_text("old", encoding="ascii")
    write_step(make_box_with_cylinder(), path)
    assert "ISO-10303-21" in path.read_text(encoding="ascii", errors="replace")
    assert [p.name for p in tmp_path.iterdir()] == ["out.step"]


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes only")
def test_write_step_file_mode_follows_the_umask(tmp_path: Path) -> None:
    path = tmp_path / "out.step"
    write_step(make_box_with_cylinder(), path)

    mask = os.umask(0)
    os.umask(mask)
    assert stat.S_IMODE(path.stat().st_mode) == 0o666 & ~mask


def test_write_step_never_touches_the_process_umask(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def forbidden(_mask: int) -> int:
        raise AssertionError("os.umask is process-wide; writing STEP must not call it")

    monkeypatch.setattr(os, "umask", forbidden)
    path = tmp_path / "out.step"
    write_step(make_box_with_cylinder(), path)
    assert path.is_file()


def _requested_value(name: str) -> str:
    """The value ``write_step(..., "AP242")`` asks OCCT to set for ``name``."""
    return {"write.step.schema": "AP242DIS", "write.step.unit": "MM"}[name]


def _other_valid_value(name: str) -> str:
    """A value OCCT accepts for ``name`` that differs from :func:`_requested_value`."""
    return {"write.step.schema": "AP214IS", "write.step.unit": "M"}[name]


@pytest.mark.parametrize("name", ["write.step.schema", "write.step.unit"])
@pytest.mark.parametrize("mode", ["refused", "ignored"])
def test_write_step_fails_when_occt_does_not_take_the_setting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str, mode: str
) -> None:
    # OCCT registers the STEP statics when the first writer is created; before that
    # CVal_s returns '' and write_step's own writer would change the value under the test.
    STEPControl_Writer()
    real_set = Interface_Static.SetCVal_s
    original = Interface_Static.CVal_s(name)
    try:
        if mode == "ignored":
            # An ignored setting is only visible when the current value differs from the
            # requested one, so move it away from the requested value first.
            other = _other_valid_value(name)
            assert other != _requested_value(name)
            assert real_set(name, other)
            assert Interface_Static.CVal_s(name) == other
        before = Interface_Static.CVal_s(name)

        def fake_set(param: str, value: str) -> bool:
            if param != name:
                return bool(real_set(param, value))
            # "ignored" claims success but leaves the old value
            return mode != "refused"

        monkeypatch.setattr(Interface_Static, "SetCVal_s", staticmethod(fake_set), raising=False)
        path = tmp_path / "out.step"
        with pytest.raises(StepError, match=name):
            write_step(make_box_with_cylinder(), path, "AP242")

        monkeypatch.undo()
        assert list(tmp_path.iterdir()) == []
        assert Interface_Static.CVal_s(name) == before
    finally:
        monkeypatch.undo()
        real_set(name, original)


def _file_name_entity(path: Path) -> str:
    text = path.read_text(encoding="ascii")
    start = text.index("FILE_NAME")
    return " ".join(text[start : text.index(";", start)].split())


def test_write_step_twice_is_byte_identical(tmp_path: Path) -> None:
    shape = make_box_with_cylinder()
    first, second = tmp_path / "a" / "out.step", tmp_path / "b" / "out.step"
    first.parent.mkdir()
    second.parent.mkdir()
    write_step(shape, first)
    time.sleep(1.1)  # OCCT's own time stamp has a resolution of one second
    write_step(shape, second)
    assert first.read_bytes() == second.read_bytes()


@pytest.mark.parametrize("schema", ["AP214", "AP242"])
def test_write_step_header_has_time_stamp_and_final_file_name(
    tmp_path: Path, schema: StepSchema
) -> None:
    path = tmp_path / "part.step"
    write_step(make_box_with_cylinder(), path, schema)
    entity = _file_name_entity(path)
    assert entity.startswith("FILE_NAME('part.step','1970-01-01T00:00:00',")
    assert ".tmp" not in entity
    write_step(make_box_with_cylinder(), path, schema, timestamp="2026-01-02T03:04:05")
    assert "'2026-01-02T03:04:05'" in _file_name_entity(path)


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "2026-01-02",
        "2026-01-02 03:04:05",
        "2026-01-02T03:04:05Z",
        "\u0662\u0660\u0662\u0666-01-02T03:04:05",  # Arabic-Indic digits for the year
    ],
)
def test_write_step_rejects_malformed_timestamp(tmp_path: Path, bad: str) -> None:
    with pytest.raises(ValueError, match="timestamp"):
        write_step(make_box_with_cylinder(), tmp_path / "out.step", timestamp=bad)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    "bad",
    [
        "9999-99-99T99:99:99",  # every field out of range
        "0000-01-02T03:04:05",  # year 0
        "2026-00-02T03:04:05",  # month 0
        "2026-13-02T03:04:05",  # month 13
        "2026-01-00T03:04:05",  # day 0
        "2026-01-32T03:04:05",  # day 32
        "2026-04-31T03:04:05",  # April has 30 days
        "2026-02-29T03:04:05",  # not a leap year
        "2026-01-02T24:04:05",  # hour 24
        "2026-01-02T03:60:05",  # minute 60
        "2026-01-02T03:04:60",  # second 60
    ],
)
def test_write_step_rejects_timestamp_that_is_not_a_real_date_and_time(
    tmp_path: Path, bad: str
) -> None:
    with pytest.raises(ValueError, match="not a valid date and time"):
        write_step(make_box_with_cylinder(), tmp_path / "out.step", timestamp=bad)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    "good", ["0001-01-01T00:00:00", "2024-02-29T23:59:59", "9999-12-31T23:59:59"]
)
def test_write_step_accepts_boundary_timestamps(tmp_path: Path, good: str) -> None:
    path = tmp_path / "out.step"
    write_step(make_box_with_cylinder(), path, timestamp=good)
    assert f"'{good}'" in _file_name_entity(path)


def test_renumber_products_numbers_distinct_counters_in_order_of_appearance() -> None:
    base = "Open CASCADE STEP translator 8.0"

    def entities(*counters: str) -> str:
        return "".join(f"PRODUCT('{base} {c}','{base} {c}','');\n" for c in counters)

    text = entities("41", "41.1", "57", "57.2") + "PRODUCT('Other 99','Other 99','');\n"
    expected = entities("1", "1.1", "2", "2.2") + "PRODUCT('Other 99','Other 99','');\n"
    assert _renumber_products(text, base) == expected


def test_normalize_product_index_keeps_non_ascii_bytes(tmp_path: Path) -> None:
    base = Interface_Static.CVal_s("write.step.product.name")
    path = tmp_path / "x.step"
    original = f"PRODUCT('{base} 5','caf\xe9 \xff','');".encode("latin-1")
    path.write_bytes(original)
    _normalize_product_index(path)
    assert path.read_bytes() == original.replace(f"{base} 5".encode(), f"{base} 1".encode())


def test_write_step_verify_accepts_a_faithful_file_in_both_schemas(tmp_path: Path) -> None:
    schemas: tuple[StepSchema, ...] = ("AP214", "AP242")
    for schema in schemas:
        path = tmp_path / f"{schema}.step"
        write_step(make_box_with_cylinder(), path, schema, verify=True)
        assert path.is_file()


def test_write_step_verify_failure_raises_and_leaves_the_target_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mrfoundry.cad import StepVerificationError, step_io

    target = tmp_path / "out.step"
    target.write_bytes(b"keep me")
    smaller = make_box_with_cylinder(box_size_m=(0.05, 0.04, 0.025), cylinder_d_m=0.02)
    monkeypatch.setattr(step_io, "read_step", lambda path: smaller)

    with pytest.raises(StepVerificationError, match="volume"):
        write_step(make_box_with_cylinder(), target, verify=True)

    assert target.read_bytes() == b"keep me"
    assert [p.name for p in tmp_path.iterdir()] == ["out.step"]


def test_verify_step_file_reports_unreadable_file(tmp_path: Path) -> None:
    from mrfoundry.cad import StepVerificationError, verify_step_file

    path = tmp_path / "bad.step"
    path.write_text("not a step file")
    with pytest.raises(StepVerificationError, match="cannot be read back"):
        verify_step_file(make_box_with_cylinder(), path)


def _transformed(shape: TopoDS_Shape, trsf: gp_Trsf) -> TopoDS_Shape:
    return BRepBuilderAPI_Transform(shape, trsf, True).Shape()


def _first_shell(shape: TopoDS_Shape) -> TopoDS_Shape:
    explorer = TopExp_Explorer(shape, TopAbs_SHELL)
    assert explorer.More()
    return explorer.Current()


def _moved_1_m() -> TopoDS_Shape:
    trsf = gp_Trsf()
    trsf.SetTranslation(gp_Vec(1.0, 0.0, 0.0))
    return _transformed(make_box_with_cylinder(), trsf)


def _mirrored_in_yz_plane() -> TopoDS_Shape:
    trsf = gp_Trsf()
    trsf.SetMirror(gp_Ax2(gp_Pnt(0.0, 0.0, 0.0), gp_Dir(1.0, 0.0, 0.0)))
    return _transformed(make_box_with_cylinder(), trsf)


def _mirrored_through_own_center() -> TopoDS_Shape:
    """Mirror image through a tilted plane (normal x + z) through the center of mass.

    Same volume, area and center of mass as the original; only the inertia matrix differs."""
    from mrfoundry.cad.step_io import _mass_properties

    center = _mass_properties(make_box_with_cylinder())[0]
    trsf = gp_Trsf()
    trsf.SetMirror(gp_Ax2(gp_Pnt(*center), gp_Dir(1.0, 0.0, 1.0)))
    return _transformed(make_box_with_cylinder(), trsf)


@pytest.mark.parametrize(
    ("make_result", "expected"),
    [
        (_moved_1_m, "center of mass moved"),
        (_mirrored_in_yz_plane, "center of mass moved"),
        (_mirrored_through_own_center, "inertia matrix differs"),
        (lambda: _first_shell(make_box_with_cylinder()), "solid count 0, expected 1"),
    ],
    ids=["moved", "mirrored", "mirrored-through-center", "bare-shell"],
)
def test_verify_step_file_rejects_moved_mirrored_and_shell_only_results(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    make_result: Callable[[], TopoDS_Shape],
    expected: str,
) -> None:
    from mrfoundry.cad import StepVerificationError, step_io, verify_step_file

    path = tmp_path / "part.step"
    write_step(make_box_with_cylinder(), path)
    result = make_result()
    monkeypatch.setattr(step_io, "read_step", lambda _path: result)

    with pytest.raises(StepVerificationError, match=expected):
        verify_step_file(make_box_with_cylinder(), path)


def test_verify_step_file_missing_file_raises_file_not_found(tmp_path: Path) -> None:
    from mrfoundry.cad import verify_step_file

    with pytest.raises(FileNotFoundError):
        verify_step_file(make_box_with_cylinder(), tmp_path / "missing.step")


def test_write_step_real_read_back_failure_keeps_target_and_leaves_no_temp_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The file is really read by OCCT; a zero tolerance makes the 1e-14 round-trip noise fail."""
    from mrfoundry.cad import StepVerificationError, step_io

    target = tmp_path / "out.step"
    target.write_bytes(b"keep me")
    monkeypatch.setattr(step_io, "STEP_VERIFY_RTOL", 0.0)

    with pytest.raises(StepVerificationError):
        write_step(make_box_with_cylinder(), target, verify=True)

    assert target.read_bytes() == b"keep me"
    assert [p.name for p in tmp_path.iterdir()] == ["out.step"]


def test_verification_message_shows_the_relative_difference(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mrfoundry.cad import StepVerificationError, step_io

    smaller = make_box_with_cylinder(box_size_m=(0.05, 0.04, 0.025), cylinder_d_m=0.02)
    monkeypatch.setattr(step_io, "read_step", lambda path: smaller)

    with pytest.raises(StepVerificationError, match=r"volume .*\(relative difference 0\.\d+\)"):
        write_step(make_box_with_cylinder(), tmp_path / "out.step", verify=True)


def test_verification_messages_never_use_exponent_notation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Volumes of a small part (m3), areas, shifts and tolerances are small numbers in SI."""
    from mrfoundry.cad import StepVerificationError, step_io

    smaller = make_box_with_cylinder(box_size_m=(0.05, 0.04, 0.025), cylinder_d_m=0.02)
    monkeypatch.setattr(step_io, "read_step", lambda path: smaller)

    with pytest.raises(StepVerificationError) as volume_error:
        write_step(make_box_with_cylinder(), tmp_path / "out.step", verify=True)

    message = str(volume_error.value)
    assert re.search(r"volume 0\.0000\d+ m3, expected 0\.000\d+ m3", message)
    assert "(relative tolerance 0.000001)" in message
    assert not re.search(r"\de[+-]?\d", message)

    path = tmp_path / "part.step"
    write_step(make_box_with_cylinder(), path)
    moved = _moved_1_m()
    monkeypatch.setattr(step_io, "read_step", lambda _path: moved)
    with pytest.raises(StepVerificationError) as moved_error:
        step_io.verify_step_file(make_box_with_cylinder(), path)
    moved_message = str(moved_error.value)
    assert re.search(r"center of mass moved by 1 m \(tolerance 0\.0000\d+ m\)", moved_message)
    assert not re.search(r"\de[+-]?\d", moved_message)
