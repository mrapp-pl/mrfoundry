"""Tests for importing a casting model and storing it in a .mrcast project."""

from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pytest
import trimesh

from mrfoundry.core.units import length_unit_scale_to_m
from mrfoundry.geometry.model_readers import (
    ModelImportError,
    ReaderRegistry,
    StlReader,
    UnsupportedFormatError,
)
from mrfoundry.geometry.surface_mesh import ImportWarningCode
from mrfoundry.project import load_project
from mrfoundry.workflow import (
    IMPORT_STEP_NAME,
    create_project_from_import,
    import_casting_model,
    import_casting_model_from_project,
)

EXTENT_M = np.array([0.2, 0.1, 0.05])
STL_RTOL = 1e-6  # binary STL stores float32 coordinates
NOW = datetime(2026, 12, 4, 12, 0, tzinfo=UTC)
STL_ONLY = ReaderRegistry([StlReader()])
"""What a caller without CAD readers passes: the STL reader of mrf-geometry only."""


def _write_block_stl(path: Path, unit: str) -> Path:
    block = trimesh.creation.box(extents=EXTENT_M)
    vertices = (np.asarray(block.vertices) + EXTENT_M / 2) / length_unit_scale_to_m(unit)
    trimesh.Trimesh(vertices, block.faces, process=False).export(path, file_type="stl")
    return path


@pytest.mark.parametrize("unit", ["mm", "cm", "m"])
def test_stl_in_mm_cm_m_imports_to_the_same_si_geometry(tmp_path: Path, unit: str) -> None:
    path = _write_block_stl(tmp_path / f"block_{unit}.stl", unit)

    result = import_casting_model(path, unit, registry=STL_ONLY, now=NOW)

    assert result.source_unit == unit
    assert result.scale_to_m == length_unit_scale_to_m(unit)
    assert result.warnings == ()
    np.testing.assert_allclose(result.mesh.extent_m, EXTENT_M, rtol=STL_RTOL)
    np.testing.assert_allclose(result.mesh.bounds_m[0], 0.0, atol=1e-9)
    step = result.provenance
    assert step.name == IMPORT_STEP_NAME
    assert step.timestamp == NOW
    assert step.parameters["source_unit"] == unit
    assert step.parameters["source_sha256"] == result.sha256
    assert step.parameters["triangle_count"] == 12


def test_implausible_size_warning_reaches_the_import_result(tmp_path: Path) -> None:
    path = _write_block_stl(tmp_path / "block.stl", "mm")
    result = import_casting_model(path, "m", registry=STL_ONLY, now=NOW)
    assert [warning.code for warning in result.warnings] == [ImportWarningCode.IMPLAUSIBLE_SIZE]
    assert result.provenance.parameters["warnings"] == "implausible_size"


def test_stl_without_unit_is_an_error_in_the_api(tmp_path: Path) -> None:
    path = _write_block_stl(tmp_path / "block.stl", "mm")
    with pytest.raises(ModelImportError, match="no length unit"):
        import_casting_model(path, registry=STL_ONLY)


def test_step_needs_a_registry_with_the_step_reader(tmp_path: Path) -> None:
    path = tmp_path / "part.step"
    path.write_text("ISO-10303-21;\n", encoding="ascii")
    with pytest.raises(
        UnsupportedFormatError, match=r"no reader for '\.step' files; supported: \.stl"
    ):
        import_casting_model(path, registry=STL_ONLY)


@pytest.mark.parametrize("name", ["part.igs", "part"])
def test_import_fails_clearly_when_no_reader_handles_the_suffix(tmp_path: Path, name: str) -> None:
    path = tmp_path / name
    path.write_text("not a model\n", encoding="ascii")
    with pytest.raises(UnsupportedFormatError, match=r"no reader for .*; supported: none"):
        import_casting_model(path, "mm", registry=ReaderRegistry())


def test_the_registry_is_required() -> None:
    with pytest.raises(TypeError, match="registry"):
        import_casting_model("part.stl", "mm")  # type: ignore[call-arg]


def test_imported_mesh_carries_its_source_unit_and_provenance(tmp_path: Path) -> None:
    result = import_casting_model(
        _write_block_stl(tmp_path / "a.stl", "cm"), "cm", registry=STL_ONLY, now=NOW
    )
    assert result.mesh.source_unit == "cm"
    assert result.mesh.provenance == result.provenance


def test_project_created_and_reloaded(tmp_path: Path) -> None:
    source = _write_block_stl(tmp_path / "pump housing.stl", "cm")
    result = import_casting_model(source, "cm", registry=STL_ONLY, now=NOW)
    project_path = tmp_path / "pump.mrcast"

    project = create_project_from_import(result, project_path, now=NOW)

    loaded = load_project(project_path)
    assert loaded.project == project
    assert loaded.project.name == "pump housing"
    reference = loaded.project.casting_model
    assert reference is not None
    assert reference.path == "input/pump_housing.stl"
    assert reference.original_units == "cm"
    assert reference.scale_to_m == pytest.approx(0.01)
    assert loaded.files[reference.path] == source.read_bytes()
    assert [step.name for step in loaded.provenance.steps] == [IMPORT_STEP_NAME]
    assert loaded.provenance.steps[0].outputs == [reference.path]
    assert "mrf-workflow" in loaded.provenance.tool_versions

    again = import_casting_model_from_project(loaded, STL_ONLY, now=NOW)
    assert again.source_unit == "cm"
    assert again.sha256 == result.sha256
    np.testing.assert_array_equal(again.mesh.vertices_m, result.mesh.vertices_m)
    np.testing.assert_array_equal(again.mesh.faces, result.mesh.faces)


def test_create_project_refuses_to_overwrite(tmp_path: Path) -> None:
    result = import_casting_model(
        _write_block_stl(tmp_path / "a.stl", "mm"), "mm", registry=STL_ONLY, now=NOW
    )
    project_path = tmp_path / "a.mrcast"
    create_project_from_import(result, project_path, now=NOW)
    with pytest.raises(FileExistsError):
        create_project_from_import(result, project_path, now=NOW)
    create_project_from_import(result, project_path, now=NOW, name="renamed", overwrite=True)
    assert load_project(project_path).project.name == "renamed"


@pytest.mark.parametrize("overwrite", [False, True])
def test_create_project_refuses_a_link_to_the_model_file(tmp_path: Path, overwrite: bool) -> None:
    source = _write_block_stl(tmp_path / "x.stl", "mm")
    before = source.read_bytes()
    link = tmp_path / "x.mrcast"
    try:
        link.symlink_to(source)
    except (OSError, NotImplementedError):
        pytest.skip("this system cannot create symbolic links")
    result = import_casting_model(source, "mm", registry=STL_ONLY, now=NOW)
    with pytest.raises(ValueError, match="must differ from the casting model file"):
        create_project_from_import(result, link, now=NOW, overwrite=overwrite)
    assert source.read_bytes() == before
    assert link.is_symlink()


@pytest.mark.parametrize("overwrite", [False, True])
def test_create_project_refuses_the_model_file_itself(tmp_path: Path, overwrite: bool) -> None:
    source = _write_block_stl(tmp_path / "x.stl", "mm")
    before = source.read_bytes()
    result = import_casting_model(source, "mm", registry=STL_ONLY, now=NOW)
    with pytest.raises(ValueError, match="must differ from the casting model file"):
        create_project_from_import(result, source, now=NOW, overwrite=overwrite)
    assert source.read_bytes() == before


def test_create_project_detects_a_changed_source(tmp_path: Path) -> None:
    source = _write_block_stl(tmp_path / "a.stl", "mm")
    result = import_casting_model(source, "mm", registry=STL_ONLY, now=NOW)
    _write_block_stl(source, "cm")
    with pytest.raises(ModelImportError, match="changed after it was imported"):
        create_project_from_import(result, tmp_path / "a.mrcast", now=NOW)


@pytest.mark.parametrize(
    ("file_name", "stored"),
    [("CON.stl", "input/CON_.stl"), ("nul.stl", "input/nul_.stl"), ("com1.stl", "input/com1_.stl")],
)
def test_reserved_windows_device_names_get_a_suffix_end_to_end(
    tmp_path: Path, file_name: str, stored: str
) -> None:
    path = _write_block_stl(tmp_path / file_name, "mm")
    result = import_casting_model(path, "mm", registry=STL_ONLY, now=NOW)
    project_path = tmp_path / "reserved.mrcast"

    project = create_project_from_import(result, project_path, now=NOW)
    loaded = load_project(project_path)

    assert project.casting_model is not None
    assert project.casting_model.path == stored
    assert loaded.project.casting_model is not None
    assert loaded.project.casting_model.path == stored
    assert list(loaded.files) == [stored]
    again = import_casting_model_from_project(loaded, STL_ONLY, now=NOW)
    assert again.sha256 == result.sha256
