"""How merge_stored_analyses treats ``cad/`` files that the held project changed in memory.

These tests pin today's behavior (review issue #243). The docstring of
:func:`~mrfoundry.workflow.merge_stored_analyses` says that files only the held project has
are added and that the files of the project on disk are kept. So for a ``cad/`` file that
both projects hold, the content on disk is saved, even when the program changed it in
memory. Nothing in the app changes ``cad/`` files in memory today.
"""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from mrfoundry.geometry import t0
from mrfoundry.geometry.model_readers import ReaderRegistry, StlReader
from mrfoundry.project import CAD_DIR, LoadedProject, load_project, save_project
from mrfoundry.workflow import (
    create_project_from_import,
    import_casting_model,
    merge_stored_analyses,
    run_distance_analysis,
)

STL_ONLY = ReaderRegistry([StlReader()])
NOW = datetime(2026, 12, 5, 9, 0, tzinfo=UTC)
LATER = NOW + timedelta(hours=1)
MM_PER_M = 1000.0
SPACING_M = 0.004
CAD_FILE = f"{CAD_DIR}plate.step"
# Placeholder bytes, not valid STEP: the merge and save_project treat cad/ files as bytes.
STORED_CAD = b"ISO-10303-21; stored solid"
EDITED_CAD = b"ISO-10303-21; solid edited in memory"


@pytest.fixture
def plate_project(tmp_path: Path) -> Path:
    """A plate project whose file also holds the ``cad/`` file :data:`CAD_FILE`."""
    stl = tmp_path / "plate.stl"
    mesh = t0.plate(0.01, 0.06, 0.04).mesh.to_trimesh()
    mesh.vertices = mesh.vertices * MM_PER_M
    mesh.export(stl, file_type="stl")
    path = tmp_path / "plate.mrcast"
    create_project_from_import(
        import_casting_model(stl, "mm", registry=STL_ONLY, now=NOW), path, now=NOW
    )
    loaded = load_project(path)
    files = {**loaded.files, CAD_FILE: STORED_CAD}
    save_project(loaded.project, path, files, provenance=loaded.provenance)
    return path


def _with_files(loaded: LoadedProject, files: dict[str, bytes]) -> LoadedProject:
    return LoadedProject(project=loaded.project, provenance=loaded.provenance, files=files)


def _add_analysis_on_disk(project: Path) -> None:
    # "mrf analyze" stores an analysis while the program holds the project.
    run_distance_analysis(project, SPACING_M, registry=STL_ONLY, now=LATER)


def test_an_unchanged_cad_file_is_kept(plate_project: Path) -> None:
    held = load_project(plate_project)
    _add_analysis_on_disk(plate_project)
    on_disk = load_project(plate_project)

    merged = merge_stored_analyses(on_disk, held)

    assert merged.files[CAD_FILE] == STORED_CAD
    assert merged.cad_files == {CAD_FILE: STORED_CAD}
    assert merged.files == on_disk.files
    assert merged.project.analyses == on_disk.project.analyses


def test_a_cad_file_changed_only_in_memory_keeps_the_content_on_disk(
    plate_project: Path,
) -> None:
    loaded = load_project(plate_project)
    held = _with_files(loaded, {**loaded.files, CAD_FILE: EDITED_CAD})
    _add_analysis_on_disk(plate_project)
    on_disk = load_project(plate_project)

    merged = merge_stored_analyses(on_disk, held)

    assert merged.files[CAD_FILE] == STORED_CAD
    assert merged.files == on_disk.files
    assert merged.project.analyses == on_disk.project.analyses

    # Saving the merged project writes the content on disk, not the edit made in memory.
    save_project(merged.project, plate_project, merged.files, provenance=merged.provenance)
    assert load_project(plate_project).cad_files == {CAD_FILE: STORED_CAD}


def test_a_cad_file_changed_in_memory_keeps_the_content_on_disk_without_new_analyses(
    plate_project: Path,
) -> None:
    # Nobody else wrote the file: the edit in memory is still not merged.
    on_disk = load_project(plate_project)
    held = _with_files(on_disk, {**on_disk.files, CAD_FILE: EDITED_CAD})

    merged = merge_stored_analyses(on_disk, held)

    assert merged.files[CAD_FILE] == STORED_CAD


def test_a_cad_file_added_only_in_memory_is_added(plate_project: Path) -> None:
    loaded = load_project(plate_project)
    added = f"{CAD_DIR}core.step"
    held = _with_files(loaded, {**loaded.files, added: EDITED_CAD})
    _add_analysis_on_disk(plate_project)
    on_disk = load_project(plate_project)

    merged = merge_stored_analyses(on_disk, held)

    assert merged.cad_files == {added: EDITED_CAD, CAD_FILE: STORED_CAD}


def test_a_cad_file_removed_only_in_memory_is_kept(plate_project: Path) -> None:
    loaded = load_project(plate_project)
    held = _with_files(loaded, {k: v for k, v in loaded.files.items() if k != CAD_FILE})
    _add_analysis_on_disk(plate_project)
    on_disk = load_project(plate_project)

    merged = merge_stored_analyses(on_disk, held)

    assert merged.cad_files == {CAD_FILE: STORED_CAD}
