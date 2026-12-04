"""Tests for the surface mesh readers: STL units, plausibility and watertightness checks."""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pytest
import trimesh

from mrfoundry.core.units import length_unit_scale_to_m
from mrfoundry.geometry.model_readers import (
    ModelImportError,
    ReaderRegistry,
    StlReader,
    SurfaceMeshReader,
    SurfaceMeshReadResult,
    UnsupportedFormatError,
    default_reader_registry,
    load_installed_readers,
)
from mrfoundry.geometry.surface_mesh import (
    PLAUSIBLE_DIAGONAL_RANGE_M,
    ImportWarningCode,
    SurfaceMesh,
    check_surface_mesh,
)

# A 120 mm x 80 mm x 40 mm block, offset from the origin so that scaling errors show.
EXTENT_M = np.array([0.12, 0.08, 0.04])
OFFSET_M = np.array([0.01, -0.02, 0.03])
# Binary STL stores float32 coordinates (about 7 significant digits).
STL_RTOL = 1e-6


def _block_m() -> trimesh.Trimesh:
    box = trimesh.creation.box(extents=EXTENT_M)
    vertices = np.asarray(box.vertices) + OFFSET_M + EXTENT_M / 2
    return trimesh.Trimesh(vertices, box.faces, process=False)


def _write_stl(mesh: trimesh.Trimesh, path: Path, scale_to_unit: float = 1.0) -> Path:
    scaled = trimesh.Trimesh(np.asarray(mesh.vertices) * scale_to_unit, mesh.faces, process=False)
    scaled.export(path, file_type="stl")
    return path


def _codes(result: SurfaceMeshReadResult) -> set[ImportWarningCode]:
    return {warning.code for warning in result.warnings}


@pytest.mark.parametrize("unit", ["mm", "cm", "m", "in"])
def test_stl_in_any_unit_imports_to_the_same_si_geometry(tmp_path: Path, unit: str) -> None:
    reference = _block_m()
    scale_to_m = length_unit_scale_to_m(unit)
    path = _write_stl(reference, tmp_path / f"block_{unit}.stl", 1.0 / scale_to_m)

    result = StlReader().read(path, unit)

    assert result.source_unit == unit
    assert result.scale_to_m == scale_to_m
    assert result.reader == "stl"
    assert result.warnings == ()
    np.testing.assert_allclose(result.mesh.bounds_m[0], OFFSET_M, rtol=STL_RTOL, atol=1e-9)
    np.testing.assert_allclose(result.mesh.extent_m, EXTENT_M, rtol=STL_RTOL)
    assert result.mesh.volume_m3 == pytest.approx(float(np.prod(EXTENT_M)), rel=1e-5)
    # STL repeats shared vertices; the reader merges them into a closed surface.
    assert len(result.mesh.vertices_m) == 8
    assert result.mesh.is_watertight


def test_ascii_stl_and_upper_case_suffix(tmp_path: Path) -> None:
    path = tmp_path / "BLOCK.STL"
    path.write_bytes(trimesh.exchange.stl.export_stl_ascii(_block_m()).encode("ascii"))
    result = default_reader_registry().read(path, "m")
    np.testing.assert_allclose(result.mesh.extent_m, EXTENT_M, rtol=STL_RTOL)


@pytest.mark.parametrize(
    ("written_in", "read_as"),
    [("mm", "m"), ("m", "mm")],
    ids=["mm-read-as-m-too-large", "m-read-as-mm-too-small"],
)
def test_wrong_unit_gives_implausible_size_warning(
    tmp_path: Path, written_in: str, read_as: str
) -> None:
    scale = length_unit_scale_to_m(written_in)
    path = _write_stl(_block_m(), tmp_path / "block.stl", 1.0 / scale)

    result = StlReader().read(path, read_as)

    assert _codes(result) == {ImportWarningCode.IMPLAUSIBLE_SIZE}
    assert not PLAUSIBLE_DIAGONAL_RANGE_M.contains(result.mesh.diagonal_m)
    assert "length unit" in result.warnings[0].message


def test_non_watertight_stl_warns(tmp_path: Path) -> None:
    block = _block_m()
    open_block = trimesh.Trimesh(block.vertices, block.faces[:-1], process=False)
    path = _write_stl(open_block, tmp_path / "open.stl", 1000.0)

    result = StlReader().read(path, "mm")

    assert _codes(result) == {ImportWarningCode.NOT_WATERTIGHT}
    assert "3 edges" in result.warnings[0].message
    assert not result.mesh.is_watertight


def test_inverted_surface_warns() -> None:
    block = _block_m()
    mesh = SurfaceMesh.from_arrays(block.vertices, block.faces[:, ::-1])
    codes = {warning.code for warning in check_surface_mesh(mesh, source_unit="m")}
    assert codes == {ImportWarningCode.INVERTED}


def test_stl_without_unit_is_rejected(tmp_path: Path) -> None:
    path = _write_stl(_block_m(), tmp_path / "block.stl")
    with pytest.raises(ModelImportError, match="carry no length unit"):
        StlReader().read(path, None)


def test_stl_with_unknown_unit_is_rejected(tmp_path: Path) -> None:
    path = _write_stl(_block_m(), tmp_path / "block.stl")
    with pytest.raises(ModelImportError, match="unknown length unit"):
        StlReader().read(path, "ft")


def test_garbage_stl_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "broken.stl"
    path.write_bytes(b"solid nothing\nendsolid nothing\n")
    with pytest.raises(ModelImportError):
        StlReader().read(path, "mm")


def test_registry_dispatches_by_suffix_and_reports_unsupported(tmp_path: Path) -> None:
    registry = default_reader_registry()
    assert registry.suffixes == frozenset({".stl"})
    assert isinstance(registry.reader_for("part.Stl"), StlReader)
    with pytest.raises(UnsupportedFormatError, match=r"'\.step'.*supported: \.stl"):
        registry.reader_for(tmp_path / "part.step")
    with pytest.raises(FileNotFoundError):
        registry.read(tmp_path / "missing.stl", "mm")


def test_registry_refuses_duplicate_suffix_unless_replacing() -> None:
    registry = ReaderRegistry([StlReader()])
    with pytest.raises(ValueError, match=r"\.stl"):
        registry.register(StlReader())
    replacement = StlReader()
    registry.register(replacement, replace=True)
    assert registry.reader_for("a.stl") is replacement


def test_stl_reader_satisfies_the_protocol() -> None:
    assert isinstance(StlReader(), SurfaceMeshReader)


def test_surface_mesh_validates_and_is_read_only() -> None:
    mesh = SurfaceMesh.from_arrays([[0, 0, 0], [1, 0, 0], [0, 1, 0]], [[0, 1, 2]])
    with pytest.raises(ValueError, match="read-only"):
        mesh.vertices_m[0, 0] = 5.0
    with pytest.raises(ValueError, match="at least one triangle"):
        SurfaceMesh.from_arrays([[0, 0, 0]], np.empty((0, 3)))
    with pytest.raises(ValueError, match="existing vertices"):
        SurfaceMesh.from_arrays([[0, 0, 0], [1, 0, 0], [0, 1, 0]], [[0, 1, 3]])
    with pytest.raises(ValueError, match="finite"):
        SurfaceMesh.from_arrays(np.array([[0, 0, np.nan], [1, 0, 0], [0, 1, 0]]), [[0, 1, 2]])


@dataclass
class _FakeEntryPoint:
    name: str
    target: Callable[[], object]
    value: str = "fake:Reader"

    def load(self) -> Callable[[], object]:
        return self.target


class _ObjReader(StlReader):
    name = "obj"
    suffixes = frozenset({".obj"})


def test_installed_readers_are_added_without_replacing_builtins(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plugins = [_FakeEntryPoint("stl-override", StlReader), _FakeEntryPoint("obj", _ObjReader)]
    monkeypatch.setattr(
        "mrfoundry.geometry.model_readers.metadata.entry_points", lambda group: plugins
    )
    registry = default_reader_registry()
    builtin = registry.reader_for("a.stl")

    assert load_installed_readers(registry) == ["obj"]
    assert registry.reader_for("a.stl") is builtin
    assert isinstance(registry.reader_for("a.obj"), _ObjReader)


def test_installed_reader_must_satisfy_the_protocol(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "mrfoundry.geometry.model_readers.metadata.entry_points",
        lambda group: [_FakeEntryPoint("broken", object)],
    )
    with pytest.raises(TypeError, match="broken"):
        load_installed_readers(default_reader_registry())
