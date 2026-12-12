"""Tests for STEP solids in the ``cad/`` folder of a ``.mrcast`` project."""

import math
import re
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import pytest
from OCP.BRep import BRep_Builder
from OCP.BRepBuilderAPI import (
    BRepBuilderAPI_MakeFace,
    BRepBuilderAPI_MakeSolid,
    BRepBuilderAPI_Sewing,
    BRepBuilderAPI_Transform,
)
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.gp import gp_Dir, gp_Pln, gp_Pnt, gp_Trsf, gp_Vec
from OCP.TopAbs import TopAbs_FACE, TopAbs_SHELL
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS, TopoDS_Compound, TopoDS_Shape

from mrfoundry.cad import (
    NotClosedSolidError,
    StepError,
    StepSchema,
    add_cad_solid,
    area_m2,
    casting_model_to_cad,
    is_closed_solid,
    is_valid,
    make_box_with_cylinder,
    read_cad_solid,
    shape_from_step_bytes,
    shape_to_step_bytes,
    volume_m3,
    write_step,
)
from mrfoundry.project import (
    CastingModelRef,
    LoadedProject,
    Project,
    Provenance,
    UnsafeArchiveError,
    load_project,
    save_project,
)
from mrfoundry.project.paths import MAX_PATH_COMPONENT_BYTES

# Acceptance tolerance of the STEP round trip: volume within +-0.1 % (as in test_step_io.py).
REL_TOL = 1e-3

CREATED_AT = datetime(2027, 1, 15, 9, 30, tzinfo=UTC)
CAD_NAME = "cad/box_with_cylinder.step"


def _project(casting_model: CastingModelRef | None = None) -> Project:
    return Project(
        name="CAD solids",
        casting_model=casting_model,
        created_at=CREATED_AT,
        modified_at=CREATED_AT,
    )


def _step_file_name(content: bytes) -> str:
    """Return the file name of the FILE_NAME header of STEP ``content``.

    OCCT wraps long strings over several lines (Part 21 ignores the line breaks) and writes
    an apostrophe as ``''``; names with characters outside ASCII are not decoded.
    """
    found = re.search(r"FILE_NAME\(\s*'((?:[^']|'')*)'", content.decode("latin-1"))
    assert found is not None
    return found.group(1).replace("\r", "").replace("\n", "").replace("''", "'")


def _assert_same_solid(actual: TopoDS_Shape, expected: TopoDS_Shape) -> None:
    assert is_valid(actual)
    assert math.isclose(volume_m3(actual), volume_m3(expected), rel_tol=REL_TOL)
    assert math.isclose(area_m2(actual), area_m2(expected), rel_tol=REL_TOL)


@pytest.mark.parametrize("schema", ["AP214", "AP242"])
def test_step_bytes_round_trip(schema: StepSchema) -> None:
    solid = make_box_with_cylinder()
    content = shape_to_step_bytes(solid, schema)
    assert content.startswith(b"ISO-10303-21;")
    _assert_same_solid(shape_from_step_bytes(content), solid)


def test_cad_solid_round_trips_through_a_project_file(tmp_path: Path) -> None:
    solid = make_box_with_cylinder()
    files = add_cad_solid({}, CAD_NAME, solid)
    path = tmp_path / "solids.mrcast"
    save_project(_project(), path, files)

    loaded = load_project(path)

    assert loaded.cad_files == {CAD_NAME: files[CAD_NAME]}
    _assert_same_solid(read_cad_solid(loaded.files, CAD_NAME), solid)


def test_add_cad_solid_does_not_change_its_input() -> None:
    files = {"input/part.stl": b"solid\nendsolid\n"}
    updated = add_cad_solid(files, CAD_NAME, make_box_with_cylinder())
    assert set(files) == {"input/part.stl"}
    assert set(updated) == {"input/part.stl", CAD_NAME}


def test_add_cad_solid_refuses_to_replace_a_file() -> None:
    files = add_cad_solid({}, CAD_NAME, make_box_with_cylinder())
    with pytest.raises(ValueError, match="already exists"):
        add_cad_solid(files, CAD_NAME, make_box_with_cylinder())


@pytest.mark.parametrize(
    "name", ["input/a.step", "results/a.step", "cad/", "cad/a.stl", "a.step", "CAD/a.step"]
)
def test_cad_solid_name_must_be_a_step_file_under_cad(name: str) -> None:
    with pytest.raises(ValueError, match="must"):
        add_cad_solid({}, name, make_box_with_cylinder())


@pytest.mark.parametrize("name", ["cad/../a.step", "cad\\a.step", "/cad/a.step"])
def test_cad_solid_name_must_be_safe(name: str) -> None:
    with pytest.raises(UnsafeArchiveError):
        add_cad_solid({}, name, make_box_with_cylinder())


def test_read_cad_solid_reports_a_missing_file() -> None:
    with pytest.raises(KeyError, match="no CAD file"):
        read_cad_solid({}, CAD_NAME)


def test_read_cad_solid_reports_content_that_is_not_step() -> None:
    with pytest.raises(StepError) as raised:
        read_cad_solid({CAD_NAME: b"not a STEP file\n"}, CAD_NAME)
    assert type(raised.value) is StepError
    assert str(raised.value) == f"cannot parse STEP file: {CAD_NAME}"


def test_read_cad_solid_names_the_member_of_a_corrupted_step_file() -> None:
    content = shape_to_step_bytes(make_box_with_cylinder())
    corrupted = content[: len(content) // 2]
    with pytest.raises(StepError) as raised:
        read_cad_solid({CAD_NAME: corrupted}, CAD_NAME)
    assert type(raised.value) is StepError
    message = str(raised.value)
    assert message.endswith(f": {CAD_NAME}")
    assert "solid.step" not in message


def test_read_cad_solid_names_the_member_of_a_step_file_with_a_syntax_error() -> None:
    # A box vertex in millimeters, as in test_step_syntax_errors.py.
    point = "CARTESIAN_POINT('',(0.,0.,300.));"
    text = shape_to_step_bytes(BRepPrimAPI_MakeBox(0.1, 0.2, 0.3).Shape()).decode("latin-1")
    assert point in text
    broken = text.replace(point, "CARTESIAN_POINT('',(0.,0.,NaN));", 1).encode("latin-1")
    with pytest.raises(StepError, match="syntax errors") as raised:
        read_cad_solid({CAD_NAME: broken}, CAD_NAME)
    assert type(raised.value) is StepError
    assert str(raised.value).endswith(f": {CAD_NAME}")


def test_casting_model_export_names_the_member_of_a_corrupted_model() -> None:
    model = CastingModelRef(path="input/part.stp", original_units="mm", scale_to_m=1.0e-3)
    loaded = LoadedProject(_project(model), Provenance(), {model.path: b"not a STEP file\n"})
    with pytest.raises(StepError) as raised:
        casting_model_to_cad(loaded)
    assert type(raised.value) is StepError
    assert str(raised.value) == f"cannot parse STEP file: {model.path}"


def test_step_bytes_without_a_source_keep_the_temporary_path() -> None:
    with pytest.raises(StepError, match=r"solid\.step"):
        shape_from_step_bytes(b"not a STEP file\n")


def test_casting_model_solid_is_exported_into_cad(tmp_path: Path) -> None:
    solid = make_box_with_cylinder()
    model = CastingModelRef(path="input/part.stp", original_units="mm", scale_to_m=1.0e-3)
    path = tmp_path / "casting.mrcast"
    save_project(_project(model), path, {model.path: shape_to_step_bytes(solid)})

    name, files = casting_model_to_cad(load_project(path))
    save_project(_project(model), path, files)
    loaded = load_project(path)

    assert name == "cad/part.stp"
    assert list(loaded.cad_files) == [name]
    assert _step_file_name(loaded.files[name]) == "part.stp"
    _assert_same_solid(read_cad_solid(loaded.files, name), solid)


def test_casting_model_export_needs_a_step_model() -> None:
    model = CastingModelRef(path="input/part.stl", original_units="mm", scale_to_m=1.0e-3)
    loaded = LoadedProject(_project(model), Provenance(), {model.path: b"solid\nendsolid\n"})
    with pytest.raises(ValueError, match="not a STEP file"):
        casting_model_to_cad(loaded)


def test_casting_model_export_needs_a_casting_model() -> None:
    loaded = LoadedProject(_project(), Provenance(), {})
    with pytest.raises(ValueError, match="no casting model"):
        casting_model_to_cad(loaded)


def test_step_suffix_is_case_insensitive() -> None:
    files = add_cad_solid({}, "cad/a.STP", make_box_with_cylinder())
    assert list(files) == ["cad/a.STP"]


def test_step_export_is_reproducible() -> None:
    solid = make_box_with_cylinder()
    assert shape_to_step_bytes(solid) == shape_to_step_bytes(solid)


@pytest.mark.parametrize(
    ("name", "file_name"),
    [
        ("cad/casting.step", "casting.step"),
        ("cad/sub/Riser 1.STP", "Riser 1.STP"),
        ("cad/a'b.step", "a'b.step"),
    ],
)
def test_stored_cad_solid_header_names_the_member(
    tmp_path: Path, name: str, file_name: str
) -> None:
    path = tmp_path / "header.mrcast"
    save_project(_project(), path, add_cad_solid({}, name, make_box_with_cylinder()))

    assert _step_file_name(load_project(path).files[name]) == file_name


def test_step_bytes_header_names_the_given_file() -> None:
    solid = make_box_with_cylinder()
    content = shape_to_step_bytes(solid, file_name="casting.step")
    assert _step_file_name(content) == "casting.step"
    assert content == shape_to_step_bytes(solid, file_name="casting.step")
    assert content != shape_to_step_bytes(solid, file_name="riser.step")


@pytest.mark.parametrize("length", [250, MAX_PATH_COMPONENT_BYTES])
def test_a_long_member_name_is_stored_with_its_header(length: int) -> None:
    file_name = "x" * (length - len(".step")) + ".step"
    files = add_cad_solid({}, f"cad/{file_name}", make_box_with_cylinder())
    assert _step_file_name(files[f"cad/{file_name}"]) == file_name


@pytest.mark.parametrize("length", [MAX_PATH_COMPONENT_BYTES + 1, 1000])
def test_a_member_name_longer_than_a_file_name_is_rejected(length: int) -> None:
    # A file system could not extract it under its own name (issue #831).
    file_name = "x" * (length - len(".step")) + ".step"
    with pytest.raises(UnsafeArchiveError, match="bytes per component"):
        add_cad_solid({}, f"cad/{file_name}", make_box_with_cylinder())


@pytest.mark.parametrize("file_name", ["", ".", "..", "cad/a.step", "cad\\a.step"])
def test_step_bytes_file_name_must_be_a_plain_name(file_name: str) -> None:
    with pytest.raises(ValueError, match="plain file name"):
        shape_to_step_bytes(make_box_with_cylinder(), file_name=file_name)


def test_saving_a_project_with_a_cad_solid_twice_gives_identical_files(tmp_path: Path) -> None:
    solid = make_box_with_cylinder()
    first, second = tmp_path / "a.mrcast", tmp_path / "b.mrcast"
    save_project(_project(), first, add_cad_solid({}, CAD_NAME, solid))
    save_project(_project(), second, add_cad_solid({}, CAD_NAME, solid))
    assert first.read_bytes() == second.read_bytes()


def _loaded_with_step_model() -> LoadedProject:
    model = CastingModelRef(path="input/part.stp", original_units="mm", scale_to_m=1.0e-3)
    files = {model.path: shape_to_step_bytes(make_box_with_cylinder())}
    return LoadedProject(_project(model), Provenance(), files)


def test_casting_model_export_to_an_explicit_name() -> None:
    loaded = _loaded_with_step_model()
    name, files = casting_model_to_cad(loaded, name="cad/custom.step")
    assert name == "cad/custom.step"
    assert set(files) == {"input/part.stp", "cad/custom.step"}
    assert set(loaded.files) == {"input/part.stp"}


def test_casting_model_export_twice_to_the_same_name_fails() -> None:
    loaded = _loaded_with_step_model()
    _, files = casting_model_to_cad(loaded)
    again = LoadedProject(loaded.project, loaded.provenance, files)
    with pytest.raises(ValueError, match="already exists"):
        casting_model_to_cad(again)


def test_casting_model_export_rejects_an_unsafe_name() -> None:
    with pytest.raises(UnsafeArchiveError):
        casting_model_to_cad(_loaded_with_step_model(), name="cad/../a.step")


def _open_shell() -> TopoDS_Shape:
    """Five faces of a box sewn into one open shell (valid for ``BRepCheck_Analyzer``)."""
    box = BRepPrimAPI_MakeBox(0.12, 0.08, 0.04).Shape()
    sewing = BRepBuilderAPI_Sewing(1.0e-6)
    faces = TopExp_Explorer(box, TopAbs_FACE)
    faces.Next()  # leave the first face out
    while faces.More():
        sewing.Add(faces.Current())
        faces.Next()
    sewing.Perform()
    return sewing.SewedShape()


def test_open_shell_step_reads_back_as_a_valid_open_shell() -> None:
    # The premise of the closed-solid check: OCCT neither repairs nor rejects this file.
    shell = shape_from_step_bytes(shape_to_step_bytes(_open_shell()))

    assert is_valid(shell)
    assert shell.ShapeType() == TopAbs_SHELL
    assert not is_closed_solid(shell)


def test_is_closed_solid() -> None:
    assert is_closed_solid(make_box_with_cylinder())
    assert not is_closed_solid(_open_shell())
    assert not is_closed_solid(TopoDS_Shape())
    # Solid built on an open shell: every shell of a stored solid must be closed.
    open_solid = BRepBuilderAPI_MakeSolid(TopoDS.Shell(_open_shell())).Shape()
    assert not is_closed_solid(open_solid)


def test_casting_model_that_is_an_open_shell_is_not_stored(tmp_path: Path) -> None:
    model = CastingModelRef(path="input/part.stp", original_units="mm", scale_to_m=1.0e-3)
    path = tmp_path / "casting.mrcast"
    save_project(_project(model), path, {model.path: shape_to_step_bytes(_open_shell())})

    with pytest.raises(NotClosedSolidError, match="not a closed solid"):
        casting_model_to_cad(load_project(path))


def test_stored_solid_is_verified_by_reading_the_file_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from mrfoundry.cad import StepVerificationError, step_io

    smaller = make_box_with_cylinder(box_size_m=(0.05, 0.04, 0.025), cylinder_d_m=0.02)
    monkeypatch.setattr(step_io, "read_step", lambda path: smaller)

    with pytest.raises(StepVerificationError, match="volume"):
        shape_to_step_bytes(make_box_with_cylinder())
    with pytest.raises(StepVerificationError, match="volume"):
        add_cad_solid({}, CAD_NAME, make_box_with_cylinder())


def _fail_on_step_read(monkeypatch: pytest.MonkeyPatch) -> list[bytes]:
    """Record every read of STEP bytes in ``casting_model_to_cad`` and fail it."""
    from mrfoundry.cad import project_solids

    reads: list[bytes] = []

    def read(content: bytes, **_: object) -> TopoDS_Shape:
        reads.append(content)
        raise AssertionError("the casting model was read")

    monkeypatch.setattr(project_solids, "shape_from_step_bytes", read)
    return reads


@pytest.mark.parametrize(
    ("name", "message"),
    [
        ("cad/a.stl", r"CAD solid 'cad/a\.stl' must have one of the suffixes"),
        ("input/a.step", r"CAD file 'input/a\.step' must be a file under 'cad/'"),
        ("cad/part.stp", r"project file 'cad/part\.stp' already exists"),
    ],
)
def test_casting_model_export_checks_the_name_before_reading_the_model(
    monkeypatch: pytest.MonkeyPatch, name: str, message: str
) -> None:
    loaded = _loaded_with_step_model()
    taken = LoadedProject(loaded.project, loaded.provenance, {**loaded.files, "cad/part.stp": b""})
    reads = _fail_on_step_read(monkeypatch)

    with pytest.raises(ValueError, match=message):
        casting_model_to_cad(taken, name=name)
    assert reads == []


def test_casting_model_export_checks_an_unsafe_name_before_reading_the_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reads = _fail_on_step_read(monkeypatch)
    with pytest.raises(UnsafeArchiveError):
        casting_model_to_cad(_loaded_with_step_model(), name="cad/../a.step")
    assert reads == []


def test_casting_model_export_reports_a_taken_default_name_before_an_open_shell() -> None:
    # Without the early check this reported NotClosedSolidError, an error about the model.
    model = CastingModelRef(path="input/part.stp", original_units="mm", scale_to_m=1.0e-3)
    files = {model.path: shape_to_step_bytes(_open_shell()), "cad/part.stp": b""}
    loaded = LoadedProject(_project(model), Provenance(), files)

    with pytest.raises(ValueError, match=r"project file 'cad/part\.stp' already exists"):
        casting_model_to_cad(loaded)


def _box_with_loose(loose: TopoDS_Shape) -> TopoDS_Shape:
    """A compound of a closed box (in meters) and ``loose`` outside it."""
    compound = TopoDS_Compound()
    builder = BRep_Builder()
    builder.MakeCompound(compound)
    builder.Add(compound, BRepPrimAPI_MakeBox(0.01, 0.01, 0.01).Shape())
    builder.Add(compound, loose)
    return compound


def _free_face() -> TopoDS_Shape:
    """A planar face at z = 20 mm, above the 10 mm box of :func:`_box_with_loose`."""
    plane = gp_Pln(gp_Pnt(0.0, 0.0, 0.02), gp_Dir(0.0, 0.0, 1.0))
    return BRepBuilderAPI_MakeFace(plane, 0.0, 0.005, 0.0, 0.005).Face()


def _shifted_open_shell() -> TopoDS_Shape:
    """The open shell of :func:`_open_shell`, moved 0.5 m away from the box."""
    shift = gp_Trsf()
    shift.SetTranslation(gp_Vec(0.5, 0.0, 0.0))
    return BRepBuilderAPI_Transform(_open_shell(), shift, True).Shape()


def _unverified_step_bytes(shape: TopoDS_Shape, tmp_path: Path) -> bytes:
    """STEP bytes of ``shape``, written without the read-back check.

    The in-memory compound fails that check (shell count 2, expected 1), although the file
    itself is fine: read back, the loose face or shell no longer changes the shell count.
    """
    path = tmp_path / "model.step"
    write_step(shape, path, verify=False)
    return path.read_bytes()


@pytest.mark.parametrize(
    "loose", [_free_face, _shifted_open_shell], ids=["free_face", "open_shell"]
)
def test_casting_model_with_faces_outside_its_solid_is_not_stored(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, loose: Callable[[], TopoDS_Shape]
) -> None:
    from mrfoundry.cad import project_solids

    shape = _box_with_loose(loose())
    # The premise: the closed-solid check alone accepts this model.
    assert is_closed_solid(shape)
    model = CastingModelRef(path="input/part.stp", original_units="mm", scale_to_m=1.0e-3)
    files = {model.path: _unverified_step_bytes(shape, tmp_path)}
    loaded = LoadedProject(_project(model), Provenance(), files)
    writes: list[str] = []
    monkeypatch.setattr(
        project_solids, "add_cad_solid", lambda files, name, *_: writes.append(name)
    )

    with pytest.raises(NotClosedSolidError, match="faces or shells lie outside a closed solid"):
        casting_model_to_cad(loaded)
    assert writes == []
    assert set(loaded.files) == {model.path}


def test_casting_model_that_is_a_closed_solid_is_still_stored() -> None:
    name, files = casting_model_to_cad(_loaded_with_step_model())

    assert name == "cad/part.stp"
    assert is_closed_solid(read_cad_solid(files, name))
