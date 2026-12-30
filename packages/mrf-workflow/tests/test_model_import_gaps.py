"""Further tests for model import: units, errors, overwrite semantics and provenance."""

import errno
import hashlib
import inspect
import json
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from datetime import UTC, datetime
from importlib import metadata
from pathlib import Path

import numpy as np
import pytest
import trimesh

from mrfoundry.core.units import length_unit_scale_to_m
from mrfoundry.geometry.model_readers import (
    ModelImportError,
    ReaderRegistry,
    StlReader,
    SurfaceMeshReadResult,
)
from mrfoundry.project import CastingModelRef, Project, build_identity, load_project, save_project
from mrfoundry.project.build_identity import APP_VERSION_KEY, BUILD_COMMIT_KEY, UNKNOWN
from mrfoundry.workflow import (
    IMPORT_STEP_NAME,
    ImportResult,
    create_project_from_import,
    import_casting_model,
    import_casting_model_from_project,
    model_import,
)
from mrfoundry.workflow.model_import import tool_versions

EXTENT_M = np.array([0.2, 0.1, 0.05])
STL_RTOL = 1e-6  # binary STL stores float32 coordinates
NOW = datetime(2026, 12, 5, 9, 30, tzinfo=UTC)
STL_ONLY = ReaderRegistry([StlReader()])
UNITS = ["mm", "cm", "m", "in"]


def _write_block_stl(path: Path, unit: str) -> Path:
    block = trimesh.creation.box(extents=EXTENT_M)
    vertices = (np.asarray(block.vertices) + EXTENT_M / 2) / length_unit_scale_to_m(unit)
    trimesh.Trimesh(vertices, block.faces, process=False).export(path, file_type="stl")
    return path


def _import(tmp_path: Path, unit: str = "mm", name: str = "block.stl") -> ImportResult:
    return import_casting_model(
        _write_block_stl(tmp_path / name, unit), unit, registry=STL_ONLY, now=NOW
    )


def test_inch_is_exactly_25_4_mm() -> None:
    assert length_unit_scale_to_m("in") == 0.0254


@pytest.mark.parametrize("unit", UNITS)
def test_every_unit_gives_the_same_si_geometry(tmp_path: Path, unit: str) -> None:
    result = _import(tmp_path, unit)
    assert result.source_unit == unit
    assert result.scale_to_m == length_unit_scale_to_m(unit)
    assert result.warnings == ()
    np.testing.assert_allclose(result.mesh.extent_m, EXTENT_M, rtol=STL_RTOL)


def test_inch_stl_vertices_are_scaled_by_0_0254(tmp_path: Path) -> None:
    path = tmp_path / "one_inch.stl"
    trimesh.creation.box(extents=[1.0, 1.0, 1.0]).export(path, file_type="stl")  # 1 in cube
    result = import_casting_model(path, "in", registry=STL_ONLY, now=NOW)
    np.testing.assert_allclose(result.mesh.extent_m, [0.0254] * 3, rtol=STL_RTOL)
    assert result.scale_to_m == 0.0254


def test_unknown_unit_is_a_model_import_error(tmp_path: Path) -> None:
    path = _write_block_stl(tmp_path / "block.stl", "mm")
    with pytest.raises(ModelImportError):
        import_casting_model(path, "furlong", registry=STL_ONLY)


def test_missing_file_is_file_not_found(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError, match="not found"):
        import_casting_model(tmp_path / "nope.stl", "mm", registry=STL_ONLY)


def test_directory_is_not_a_model_file(tmp_path: Path) -> None:
    (tmp_path / "dir.stl").mkdir()
    with pytest.raises(IsADirectoryError):
        import_casting_model(tmp_path / "dir.stl", "mm", registry=STL_ONLY)


@pytest.mark.parametrize(
    "content", [b"", b"this is not an stl file at all\n", b"solid x\nendsolid"]
)
def test_corrupt_or_empty_stl_is_a_model_import_error(tmp_path: Path, content: bytes) -> None:
    path = tmp_path / "bad.stl"
    path.write_bytes(content)
    with pytest.raises(ModelImportError):
        import_casting_model(path, "mm", registry=STL_ONLY)


def test_suffix_match_is_case_insensitive(tmp_path: Path) -> None:
    path = _write_block_stl(tmp_path / "BLOCK.STL", "mm")
    result = import_casting_model(path, "mm", registry=STL_ONLY, now=NOW)
    assert result.reader == "stl"


def test_str_path_is_accepted(tmp_path: Path) -> None:
    path = _write_block_stl(tmp_path / "block.stl", "mm")
    result = import_casting_model(str(path), "mm", registry=STL_ONLY, now=NOW)
    assert result.source_path == path


def test_provenance_records_input_hash_and_settings(tmp_path: Path) -> None:
    source = _write_block_stl(tmp_path / "block.stl", "cm")
    result = import_casting_model(source, "cm", registry=STL_ONLY, now=NOW)
    parameters = result.provenance.parameters
    assert result.sha256 == hashlib.sha256(source.read_bytes()).hexdigest()
    assert parameters["source_sha256"] == result.sha256
    assert parameters["source_file"] == "block.stl"
    assert parameters["reader"] == "stl"
    assert parameters["requested_unit"] == "cm"
    assert parameters["scale_to_m"] == 0.01
    assert parameters["vertex_count"] == len(result.mesh.vertices_m)
    assert parameters["triangle_count"] == 12
    assert parameters["warnings"] == ""
    for axis, expected in zip("xyz", EXTENT_M, strict=True):
        assert parameters[f"extent_{axis}_m"] == pytest.approx(expected, rel=STL_RTOL)


def test_provenance_records_an_assumed_unit_only_when_told(tmp_path: Path) -> None:
    source = _write_block_stl(tmp_path / "block.stl", "mm")
    given = import_casting_model(source, "mm", registry=STL_ONLY, now=NOW)
    assumed = import_casting_model(source, "mm", registry=STL_ONLY, now=NOW, unit_assumed=True)
    assert "unit_assumed" not in given.provenance.parameters
    assert assumed.provenance.parameters == {**given.provenance.parameters, "unit_assumed": True}


def test_import_timestamp_defaults_to_current_utc_time(tmp_path: Path) -> None:
    path = _write_block_stl(tmp_path / "block.stl", "mm")
    before = datetime.now(UTC)
    result = import_casting_model(path, "mm", registry=STL_ONLY)
    assert before <= result.provenance.timestamp <= datetime.now(UTC)


def test_saved_provenance_has_tool_versions_and_step(tmp_path: Path) -> None:
    result = _import(tmp_path, "mm")
    project_path = tmp_path / "p.mrcast"
    create_project_from_import(result, project_path, now=NOW)
    loaded = load_project(project_path)
    versions = loaded.provenance.tool_versions
    for dist in ("mrf-core", "mrf-geometry", "mrf-project", "mrf-workflow", "trimesh"):
        assert versions[dist] == metadata.version(dist)
    (step,) = loaded.provenance.steps
    assert step.name == IMPORT_STEP_NAME
    assert step.timestamp == NOW
    assert step.parameters["source_sha256"] == result.sha256
    assert step.outputs == ["input/block.stl"]
    # the in-memory result keeps its own step without outputs
    assert result.provenance.outputs == []


def test_tool_versions_skips_missing_distributions() -> None:
    versions = tool_versions(["trimesh", "mrf-no-such-distribution"])
    assert set(versions) == {"trimesh", BUILD_COMMIT_KEY, APP_VERSION_KEY}
    assert set(tool_versions([])) == {BUILD_COMMIT_KEY, APP_VERSION_KEY}


STAMPED_COMMIT = "fedcba9876543210fedcba9876543210fedcba98"


def _saved_versions(tmp_path: Path) -> dict[str, str]:
    project_path = tmp_path / "p.mrcast"
    create_project_from_import(_import(tmp_path, "mm"), project_path, now=NOW)
    return load_project(project_path).provenance.tool_versions


def test_a_dev_checkout_records_the_git_commit_and_the_modified_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = Path(__file__).resolve().parents[3]
    if shutil.which("git") is None or not (root / ".git").exists():
        pytest.skip("not a git checkout with git installed")
    if build_identity.read_git_identity(root).commit is None:
        pytest.skip("git cannot read this checkout (e.g. dubious ownership)")
    monkeypatch.setattr(build_identity, "BUILD_STAMP_PATH", tmp_path / "no_stamp.json")
    head = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "HEAD"], capture_output=True, text=True, check=True
    ).stdout.strip()
    status = subprocess.run(
        ["git", "-C", str(root), "status", "--porcelain", "--untracked-files=no"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    versions = _saved_versions(tmp_path)
    assert versions[BUILD_COMMIT_KEY] == (f"{head} (modified)" if status else head)
    assert versions[APP_VERSION_KEY] == metadata.version("mrf-app")


def test_a_bundle_records_the_commit_of_its_build_stamp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stamp = tmp_path / "build_stamp.json"
    stamp.write_text(json.dumps({"commit": STAMPED_COMMIT, "modified": False}), encoding="utf-8")
    monkeypatch.setattr(build_identity, "BUILD_STAMP_PATH", stamp)
    monkeypatch.setattr("sys.frozen", True, raising=False)
    assert _saved_versions(tmp_path)[BUILD_COMMIT_KEY] == STAMPED_COMMIT


def test_a_build_without_git_or_stamp_records_unknown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(build_identity, "BUILD_STAMP_PATH", tmp_path / "no_stamp.json")
    monkeypatch.setattr("sys.frozen", True, raising=False)
    assert _saved_versions(tmp_path)[BUILD_COMMIT_KEY] == UNKNOWN


@pytest.mark.parametrize(
    ("file_name", "expected_name"),
    [("pump housing.stl", "pump housing"), ("a.b.stl", "a.b"), ("PART.STL", "PART")],
)
def test_project_name_defaults_to_the_file_stem(
    tmp_path: Path, file_name: str, expected_name: str
) -> None:
    result = _import(tmp_path, "mm", file_name)
    project = create_project_from_import(result, tmp_path / "p.mrcast", now=NOW)
    assert project.name == expected_name
    assert load_project(tmp_path / "p.mrcast").project.name == expected_name


# Windows refuses the C0 control characters in a file name, so those cases run only where the
# file system can hold them; ``test_name_from_stem_is_one_non_blank_line`` covers them on
# every platform without a file.
_POSIX_FILE_NAME = pytest.mark.skipif(
    sys.platform == "win32", reason="Windows file names cannot hold C0 control characters"
)
_STEM_NAMES = [
    ("line1\nline2", "line1 line2"),
    ("a\rb", "a b"),
    ("a\r\nb", "a b"),
    ("tab\there", "tab here"),
    ("x\x01", "x"),
    ("a\x7f\x85\u2028b", "a b"),
    ("\nlead and trail\t", "lead and trail"),
    (" ", "casting"),
    ("\n\t", "casting"),
    ("", "casting"),
    ("zero\u200bwidth", "zerowidth"),
    ("\ufeffbom", "bom"),
    ("part\u202egnp", "partgnp"),
    ("\u2066iso\u2069 \u200d", "iso"),
    ("a\u200b\nb", "a b"),
    ("a\n\u200b\nb", "a b"),
    ("\u200b\ufeff\u202e", "casting"),
    (" \u200b ", "casting"),
]


@pytest.mark.parametrize(("stem", "expected_name"), _STEM_NAMES)
def test_name_from_stem_is_one_non_blank_line(stem: str, expected_name: str) -> None:
    name = model_import._name_from_stem(stem)
    assert name == expected_name
    assert name.splitlines() == [name]


@pytest.mark.parametrize(
    ("file_name", "expected_name"),
    [
        pytest.param("line1\nline2.stl", "line1 line2", marks=_POSIX_FILE_NAME),
        pytest.param("a\rb.stl", "a b", marks=_POSIX_FILE_NAME),
        pytest.param("tab\there.stl", "tab here", marks=_POSIX_FILE_NAME),
        pytest.param("x\x01.stl", "x", marks=_POSIX_FILE_NAME),
        ("a\x7f\x85\u2028b.stl", "a b"),
        (" .stl", "casting"),
    ],
)
def test_project_name_from_the_file_stem_is_one_non_blank_line(
    tmp_path: Path, file_name: str, expected_name: str
) -> None:
    result = _import(tmp_path, "mm", file_name)
    project = create_project_from_import(result, tmp_path / "p.mrcast", now=NOW)
    assert project.name == expected_name
    assert load_project(tmp_path / "p.mrcast").project.name == expected_name


# Format characters are valid in file names on Windows too, but the issue asks for no such
# files there; ``test_name_from_stem_is_one_non_blank_line`` covers them on every platform.
_NOT_ON_WINDOWS = pytest.mark.skipif(
    sys.platform == "win32", reason="no files with format characters on Windows"
)


@pytest.mark.parametrize(
    ("file_name", "expected_name"),
    [
        pytest.param("zero\u200bwidth.stl", "zerowidth", marks=_NOT_ON_WINDOWS),
        pytest.param("\ufeffbom.stl", "bom", marks=_NOT_ON_WINDOWS),
        pytest.param("part\u202egnp.step.stl", "partgnp.step", marks=_NOT_ON_WINDOWS),
        pytest.param("\u200b\ufeff\u202e.stl", "casting", marks=_NOT_ON_WINDOWS),
    ],
)
def test_project_name_from_the_file_stem_drops_format_characters(
    tmp_path: Path, file_name: str, expected_name: str
) -> None:
    result = _import(tmp_path, "mm", file_name)
    project = create_project_from_import(result, tmp_path / "p.mrcast", now=NOW)
    assert project.name == expected_name
    assert load_project(tmp_path / "p.mrcast").project.name == expected_name


def test_explicit_project_name_is_not_cleaned(tmp_path: Path) -> None:
    result = _import(tmp_path, "mm", " .stl")
    project = create_project_from_import(result, tmp_path / "p.mrcast", name=" x\ty ", now=NOW)
    assert project.name == " x\ty "


def test_explicit_project_name_wins(tmp_path: Path) -> None:
    result = _import(tmp_path)
    project = create_project_from_import(result, tmp_path / "p.mrcast", name="Custom", now=NOW)
    assert project.name == "Custom"


def test_project_timestamps_are_the_given_time(tmp_path: Path) -> None:
    result = _import(tmp_path)
    project = create_project_from_import(result, tmp_path / "p.mrcast", now=NOW)
    assert project.created_at == project.modified_at == NOW


def test_project_timestamps_default_to_current_utc_time(tmp_path: Path) -> None:
    result = _import(tmp_path)
    before = datetime.now(UTC)
    project = create_project_from_import(result, tmp_path / "p.mrcast")
    assert before <= project.created_at <= datetime.now(UTC)
    assert project.created_at == project.modified_at


def test_unsafe_file_names_are_sanitized_inside_the_archive(tmp_path: Path) -> None:
    result = _import(tmp_path, "mm", "we!rd #name (1).stl")
    create_project_from_import(result, tmp_path / "p.mrcast", now=NOW)
    reference = load_project(tmp_path / "p.mrcast").project.casting_model
    assert reference is not None
    assert reference.path == "input/we_rd_name_1.stl"


def test_file_name_without_safe_characters_keeps_its_suffix(tmp_path: Path) -> None:
    # Regression: the whole name used to be stripped of leading "._", turning
    # "###.STL" into "STL", which has no suffix and so could never be re-imported.
    result = _import(tmp_path, "mm", "###.STL")
    project_path = tmp_path / "p.mrcast"
    create_project_from_import(result, project_path, now=NOW)
    loaded = load_project(project_path)
    reference = loaded.project.casting_model
    assert reference is not None
    assert reference.path == "input/casting_model.STL"
    again = import_casting_model_from_project(loaded, STL_ONLY)
    assert again.sha256 == result.sha256


def test_existing_project_is_untouched_without_overwrite(tmp_path: Path) -> None:
    result = _import(tmp_path)
    project_path = tmp_path / "p.mrcast"
    project_path.write_bytes(b"precious")
    with pytest.raises(FileExistsError, match="already exists"):
        create_project_from_import(result, project_path, now=NOW)
    assert project_path.read_bytes() == b"precious"


def test_overwrite_replaces_a_non_project_file(tmp_path: Path) -> None:
    result = _import(tmp_path)
    project_path = tmp_path / "p.mrcast"
    project_path.write_bytes(b"junk")
    create_project_from_import(result, project_path, now=NOW, overwrite=True)
    assert load_project(project_path).project.casting_model is not None


def test_overwrite_true_on_a_new_path_just_creates(tmp_path: Path) -> None:
    result = _import(tmp_path)
    create_project_from_import(result, tmp_path / "new.mrcast", now=NOW, overwrite=True)
    assert (tmp_path / "new.mrcast").is_file()


def test_changed_source_does_not_clobber_an_existing_project(tmp_path: Path) -> None:
    source = _write_block_stl(tmp_path / "a.stl", "mm")
    result = import_casting_model(source, "mm", registry=STL_ONLY, now=NOW)
    project_path = tmp_path / "p.mrcast"
    create_project_from_import(result, project_path, now=NOW)
    before = project_path.read_bytes()
    _write_block_stl(source, "cm")
    with pytest.raises(ModelImportError, match="changed after it was imported") as caught:
        create_project_from_import(result, project_path, now=NOW, overwrite=True)
    assert str(source) in str(caught.value)
    assert project_path.read_bytes() == before


def test_deleted_source_is_a_model_import_error(tmp_path: Path) -> None:
    # Issue #1223: a bare FileNotFoundError read as if the project file was missing.
    source = _write_block_stl(tmp_path / "a.stl", "mm")
    result = import_casting_model(source, "mm", registry=STL_ONLY, now=NOW)
    source.unlink()
    with pytest.raises(ModelImportError, match="cannot be read after it was imported") as caught:
        create_project_from_import(result, tmp_path / "p.mrcast", now=NOW)
    assert str(source) in str(caught.value)
    assert isinstance(caught.value.__cause__, FileNotFoundError)
    assert not (tmp_path / "p.mrcast").exists()


def test_unreadable_source_is_a_model_import_error(tmp_path: Path) -> None:
    # The model path now names a folder: reading it fails with an OSError on every system.
    source = _write_block_stl(tmp_path / "a.stl", "mm")
    result = import_casting_model(source, "mm", registry=STL_ONLY, now=NOW)
    source.unlink()
    source.mkdir()
    with pytest.raises(ModelImportError, match="cannot be read after it was imported") as caught:
        create_project_from_import(result, tmp_path / "p.mrcast", now=NOW)
    assert str(source) in str(caught.value)
    assert isinstance(caught.value.__cause__, OSError)
    assert not (tmp_path / "p.mrcast").exists()


def test_project_file_bytes_are_reproducible(tmp_path: Path) -> None:
    result = _import(tmp_path)
    create_project_from_import(result, tmp_path / "1.mrcast", now=NOW)
    create_project_from_import(result, tmp_path / "2.mrcast", now=NOW)
    assert (tmp_path / "1.mrcast").read_bytes() == (tmp_path / "2.mrcast").read_bytes()


def test_reimport_from_project_without_casting_model_is_a_value_error(tmp_path: Path) -> None:
    project = Project(name="empty", created_at=NOW, modified_at=NOW)
    save_project(project, tmp_path / "e.mrcast", {})
    loaded = load_project(tmp_path / "e.mrcast")
    with pytest.raises(ValueError, match="no casting model"):
        import_casting_model_from_project(loaded, STL_ONLY)


@pytest.mark.parametrize("unit", UNITS)
def test_reimport_from_project_uses_the_recorded_unit(tmp_path: Path, unit: str) -> None:
    result = _import(tmp_path, unit)
    create_project_from_import(result, tmp_path / "p.mrcast", now=NOW)
    again = import_casting_model_from_project(load_project(tmp_path / "p.mrcast"), STL_ONLY)
    assert again.source_unit == unit
    assert again.sha256 == result.sha256
    np.testing.assert_array_equal(again.mesh.vertices_m, result.mesh.vertices_m)


def test_reimport_from_project_with_empty_registry_fails_clearly(tmp_path: Path) -> None:
    result = _import(tmp_path)
    create_project_from_import(result, tmp_path / "p.mrcast", now=NOW)
    loaded = load_project(tmp_path / "p.mrcast")
    with pytest.raises(ModelImportError, match="no reader"):
        import_casting_model_from_project(loaded, ReaderRegistry())


TEMP_DIR_PREFIX = "mrfoundry-model-"


def _project_with_model(tmp_path: Path, member: str, content: bytes) -> Path:
    """A project whose casting model ``member`` holds ``content`` as given (in mm)."""
    project = Project(
        name="damaged",
        casting_model=CastingModelRef(
            path=member, original_units="mm", scale_to_m=length_unit_scale_to_m("mm")
        ),
        created_at=NOW,
        modified_at=NOW,
    )
    path = tmp_path / "damaged.mrcast"
    save_project(project, path, {member: content})
    return path


@pytest.mark.parametrize(
    "content",
    [
        b"solid x\nfacet normal 0 0 1\n" + b"\x00" * 90,  # ASCII without endsolid
        b"\x00" * 80 + (5).to_bytes(4, "little") + b"\x00" * 20,  # binary, too short
    ],
)
def test_damaged_stl_in_a_project_names_the_archive_member(tmp_path: Path, content: bytes) -> None:
    loaded = load_project(_project_with_model(tmp_path, "input/a.stl", content))
    with pytest.raises(ModelImportError, match="truncated") as raised:
        import_casting_model_from_project(loaded, STL_ONLY)
    message = str(raised.value)
    assert "input/a.stl" in message
    assert TEMP_DIR_PREFIX not in message
    assert tempfile.gettempdir() not in message


class _BadMeshError(ModelImportError):
    """A reader's own subclass of ModelImportError."""


@dataclass
class _PathCarryingReader:
    """A reader that fails with messages naming the path it was given, as OSError does."""

    name: str = "fake"
    suffixes: frozenset[str] = frozenset({".fake"})
    declares_units: bool = False
    seen: list[Path] = field(default_factory=list)

    def read(self, path: Path, source_unit: str | None) -> SurfaceMeshReadResult:
        self.seen.append(path)
        error = OSError(errno.EIO, "I/O error", str(path))
        raise _BadMeshError(f"cannot read {path}: {error}")


def test_reader_error_with_a_path_names_the_archive_member(tmp_path: Path) -> None:
    loaded = load_project(_project_with_model(tmp_path, "input/part.fake", b"anything"))
    reader = _PathCarryingReader()
    with pytest.raises(_BadMeshError) as raised:
        import_casting_model_from_project(loaded, ReaderRegistry([reader]))
    temp_path = reader.seen[0]
    assert TEMP_DIR_PREFIX in str(temp_path)
    assert (
        str(raised.value) == "cannot read input/part.fake: [Errno 5] I/O error: 'input/part.fake'"
    )
    assert str(temp_path.parent) not in str(raised.value)
    # The original error, with the temporary path, stays available for debugging.
    assert isinstance(raised.value.__cause__, _BadMeshError)
    assert str(temp_path) in str(raised.value.__cause__)


def test_every_public_function_and_class_of_the_module_is_in_all() -> None:
    # Other modules (distance_analysis) and tools/check_bundle_tool_versions.py use these
    # names as API, so a public name defined here must not be left out of __all__.
    defined = {
        name
        for name, obj in vars(model_import).items()
        if not name.startswith("_")
        and (inspect.isfunction(obj) or inspect.isclass(obj))
        and obj.__module__ == model_import.__name__
    }
    assert "tool_versions" in defined
    assert defined <= set(model_import.__all__)
