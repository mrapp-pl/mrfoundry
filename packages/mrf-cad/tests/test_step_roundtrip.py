"""STEP AP214/AP242 round trip of the T0 solids, and the error paths of STEP I/O (M1).

Every T0 solid is written to STEP in both schemas and read back. All files are generated in
``tmp_path``; no CAD files are committed.
"""

import os
from pathlib import Path

import pytest
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.TopoDS import TopoDS_Shape

from mrfoundry.cad import (
    T0_SOLID_NAMES,
    StepError,
    StepSchema,
    is_valid,
    make_t0_solid,
    read_step,
    shape_signature,
    write_step,
)
from mrfoundry.geometry import t0

SIZE_M = 0.1
WALL_M = 0.02

# Same numerical tolerance as PROPERTY_RTOL in test_t0_solids.py: OCCT integrates B-rep
# volumes and areas numerically, so values from two equal shapes agree to the integration
# tolerance, not bit for bit. Measured on this OCCT build, the round trip changes volume and
# area by at most 5e-14 relative (the file holds the geometry at full double precision, in
# millimeters); 1e-6 is the repository's existing, looser, justified bound.
ROUND_TRIP_RTOL = 1e-6

SOLIDS = {
    "cube": t0.cube(SIZE_M),
    "plate": t0.plate(WALL_M, SIZE_M, SIZE_M),
    "cylinder": t0.cylinder(SIZE_M / 2, SIZE_M),
    "sphere": t0.sphere(SIZE_M / 2),
    "l_junction": t0.l_junction(WALL_M, SIZE_M, SIZE_M),
    "t_junction": t0.t_junction(WALL_M, SIZE_M, SIZE_M - WALL_M, SIZE_M),
    "x_junction": t0.x_junction(WALL_M, SIZE_M, SIZE_M),
}

# Solids made only of planar faces are genus 0 with simple polygonal faces, so they satisfy
# Euler's formula V - E + F = 2.
POLYHEDRA = ("cube", "plate", "l_junction", "t_junction", "x_junction")


def test_every_t0_solid_is_covered() -> None:
    assert sorted(SOLIDS) == sorted(T0_SOLID_NAMES)


@pytest.mark.parametrize("schema", ["AP214", "AP242"])
@pytest.mark.parametrize("name", SOLIDS)
def test_t0_solid_round_trip_is_one_valid_solid_with_same_properties(
    name: str, schema: StepSchema, tmp_path: Path
) -> None:
    t0_solid = SOLIDS[name]
    original = shape_signature(make_t0_solid(t0_solid))
    path = tmp_path / f"{name}.step"

    write_step(make_t0_solid(t0_solid), path, schema)
    restored_shape = read_step(path)
    restored = shape_signature(restored_shape)

    assert is_valid(restored_shape)
    assert (restored.solids, restored.shells) == (1, 1)
    assert (restored.faces, restored.edges, restored.vertices) == (
        original.faces,
        original.edges,
        original.vertices,
    )
    assert restored.volume_m3 == pytest.approx(original.volume_m3, rel=ROUND_TRIP_RTOL)
    assert restored.area_m2 == pytest.approx(original.area_m2, rel=ROUND_TRIP_RTOL)
    # ... and still the analytic values of the T0 solid.
    assert restored.volume_m3 == pytest.approx(t0_solid.volume_m3, rel=ROUND_TRIP_RTOL)
    assert restored.area_m2 == pytest.approx(t0_solid.area_m2, rel=ROUND_TRIP_RTOL)


@pytest.mark.parametrize("name", POLYHEDRA)
def test_polyhedron_topology_satisfies_euler_after_round_trip(name: str, tmp_path: Path) -> None:
    path = tmp_path / f"{name}.step"
    write_step(make_t0_solid(SOLIDS[name]), path)
    sig = shape_signature(read_step(path))
    assert sig.vertices - sig.edges + sig.faces == 2


def _data_section(path: Path) -> str:
    text = path.read_text(encoding="latin-1")
    return text[text.index("DATA;") :]


def test_round_trip_twice_is_stable(tmp_path: Path) -> None:
    """Writing what was read gives the same data section: the export is a fixed point."""
    first, second = tmp_path / "first.step", tmp_path / "second.step"
    write_step(make_t0_solid(SOLIDS["t_junction"]), first, "AP242")
    write_step(read_step(first), second, "AP242")
    assert _data_section(first) == _data_section(second)


# --- error paths -------------------------------------------------------------------------


def test_write_step_into_missing_directory_raises_and_creates_nothing(tmp_path: Path) -> None:
    target = tmp_path / "missing" / "out.step"
    with pytest.raises(FileNotFoundError) as caught:
        write_step(make_t0_solid(SOLIDS["cube"]), target)
    assert caught.value.filename == str(target)
    assert list(tmp_path.iterdir()) == []


def test_write_step_to_a_directory_target_fails_and_removes_temp_file(tmp_path: Path) -> None:
    target = tmp_path / "out.step"
    target.mkdir()
    # Rejected before any temporary file exists, so the type is the same on Windows (#692).
    with pytest.raises(IsADirectoryError) as caught:
        write_step(make_t0_solid(SOLIDS["cube"]), target)
    assert caught.value.filename == str(target)
    assert [p.name for p in tmp_path.iterdir()] == ["out.step"]
    assert target.is_dir()


@pytest.mark.skipif(os.name == "nt", reason="POSIX directory permissions only")
@pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0, reason="root ignores modes")
def test_write_step_into_read_only_directory_raises(tmp_path: Path) -> None:
    directory = tmp_path / "ro"
    directory.mkdir()
    directory.chmod(0o500)
    try:
        with pytest.raises(PermissionError):
            write_step(make_t0_solid(SOLIDS["cube"]), directory / "out.step")
    finally:
        directory.chmod(0o700)


@pytest.mark.parametrize("bad", ["ap214", "AP242DIS", "AP214IS", ""])
def test_write_step_rejects_wrong_schema_name_and_creates_nothing(tmp_path: Path, bad: str) -> None:
    with pytest.raises(ValueError, match="unsupported STEP schema"):
        write_step(make_t0_solid(SOLIDS["cube"]), tmp_path / "x.step", bad)  # type: ignore[arg-type]
    assert list(tmp_path.iterdir()) == []


def test_write_step_rejects_empty_shape(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="empty shape"):
        write_step(TopoDS_Shape(), tmp_path / "x.step")
    assert list(tmp_path.iterdir()) == []


def test_is_valid_is_false_for_an_empty_shape() -> None:
    assert not is_valid(TopoDS_Shape())


@pytest.mark.parametrize(
    "content",
    [b"", b"\x00\xff\xfe garbage \x01", b"ISO-10303-21;\nHEADER;\n"],
    ids=["zero-bytes", "binary-garbage", "truncated-header"],
)
def test_read_step_rejects_empty_or_garbage_file(tmp_path: Path, content: bytes) -> None:
    path = tmp_path / "bad.step"
    path.write_bytes(content)
    with pytest.raises(StepError):
        read_step(path)


def test_read_step_rejects_valid_file_without_shapes(tmp_path: Path) -> None:
    """A well-formed Part 21 file whose DATA section holds no geometry."""
    path = tmp_path / "empty.step"
    path.write_text(
        "ISO-10303-21;\nHEADER;\n"
        "FILE_DESCRIPTION((''),'2;1');\n"
        "FILE_NAME('empty.step','1970-01-01T00:00:00',(''),(''),'','','');\n"
        "FILE_SCHEMA(('AUTOMOTIVE_DESIGN { 1 0 10303 214 1 1 1 1 }'));\n"
        "ENDSEC;\nDATA;\nENDSEC;\nEND-ISO-10303-21;\n",
        encoding="ascii",
    )
    with pytest.raises(StepError, match=r"no transferable shape|empty shape"):
        read_step(path)


def test_read_step_of_truncated_real_file_does_not_return_a_valid_solid(tmp_path: Path) -> None:
    good = tmp_path / "good.step"
    write_step(BRepPrimAPI_MakeBox(0.01, 0.02, 0.03).Shape(), good)
    data = good.read_bytes()
    bad = tmp_path / "truncated.step"
    bad.write_bytes(data[: len(data) // 2])
    try:
        shape = read_step(bad)
    except StepError:
        return
    # If OCCT recovers part of a truncated file, it must not pass as the whole solid.
    assert shape_signature(shape).solids == 0 or not is_valid(shape)
