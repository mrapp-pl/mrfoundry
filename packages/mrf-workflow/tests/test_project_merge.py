"""Merging the analyses held in memory into the project file on disk keeps every analysis."""

import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pytest

from mrfoundry.geometry import t0
from mrfoundry.geometry.model_readers import ReaderRegistry, StlReader
from mrfoundry.project import (
    LoadedProject,
    MoldOrientation,
    MoldUpAxis,
    PartingPlane,
    load_project,
    save_project,
)
from mrfoundry.project.paths import RESULTS_DIR
from mrfoundry.workflow import (
    ANALYSIS_STEP_NAME,
    MODEL_IDENTITY_FIELDS,
    MoldSetting,
    ProjectMismatchError,
    ProjectSetting,
    SettingConflict,
    SettingConflictError,
    check_same_model,
    create_project_from_import,
    import_casting_model,
    load_distance_field,
    merge_stored_analyses,
    run_distance_analysis,
)
from mrfoundry.workflow.distance_analysis import next_results_file

STL_ONLY = ReaderRegistry([StlReader()])
NOW = datetime(2026, 12, 5, 9, 0, tzinfo=UTC)
LATER = NOW + timedelta(hours=1)
MM_PER_M = 1000.0
COARSE_SPACING_M = 0.004
FINER_SPACING_M = 0.003


def _project(tmp_path: Path, name: str, solid: t0.T0Solid) -> Path:
    stl = tmp_path / f"{name}.stl"
    mesh = solid.mesh.to_trimesh()
    mesh.vertices = mesh.vertices * MM_PER_M
    mesh.export(stl, file_type="stl")
    project = tmp_path / f"{name}.mrcast"
    create_project_from_import(
        import_casting_model(stl, "mm", registry=STL_ONLY, now=NOW), project, now=NOW
    )
    return project


def _analyze(project: Path, spacing_m: float, now: datetime) -> None:
    run_distance_analysis(project, spacing_m, registry=STL_ONLY, now=now)


@pytest.fixture
def plate_project(tmp_path: Path) -> Path:
    return _project(tmp_path, "plate", t0.plate(0.01, 0.06, 0.04))


def test_analyses_added_by_someone_else_are_kept(plate_project: Path) -> None:
    # The app holds the project after its own analysis; then "mrf analyze" runs twice.
    _analyze(plate_project, COARSE_SPACING_M, NOW)
    held = load_project(plate_project)
    _analyze(plate_project, COARSE_SPACING_M, LATER)
    _analyze(plate_project, FINER_SPACING_M, LATER + timedelta(minutes=1))
    on_disk = load_project(plate_project)

    merged = merge_stored_analyses(on_disk, held)

    assert merged.project.analyses == on_disk.project.analyses
    assert merged.files == on_disk.files
    assert merged.provenance == on_disk.provenance
    assert len(merged.project.analyses) == 3


def test_settings_changed_in_the_program_are_saved(plate_project: Path) -> None:
    # The user edits the project in the app while "mrf analyze" adds an analysis to the file.
    # A field outside MODEL_IDENTITY_FIELDS stands for any setting stored with the casting
    # model (such as a mold orientation): it must neither block the merge nor be dropped.
    loaded = load_project(plate_project)
    model = loaded.project.casting_model
    assert model is not None
    edited_model = model.model_copy(update={"user_setting": "edited"})
    held = LoadedProject(
        project=loaded.project.model_copy(
            update={"name": "renamed in the app", "casting_model": edited_model}
        ),
        provenance=loaded.provenance,
        files=loaded.files,
    )
    _analyze(plate_project, COARSE_SPACING_M, LATER)
    on_disk = load_project(plate_project)

    merged = merge_stored_analyses(on_disk, held)

    assert merged.project.name == "renamed in the app"
    assert merged.project.casting_model is edited_model
    assert merged.project.analyses == on_disk.project.analyses
    assert merged.files == on_disk.files


def test_the_model_is_identified_by_its_identity_fields() -> None:
    assert frozenset({"path", "original_units", "scale_to_m"}) == MODEL_IDENTITY_FIELDS


def test_an_analysis_missing_from_the_file_is_added_back_with_its_results(
    plate_project: Path, tmp_path: Path
) -> None:
    # Two copies of the same project, each with its own analysis in results/..._001.npz.
    copy = tmp_path / "copy.mrcast"
    shutil.copyfile(plate_project, copy)
    _analyze(plate_project, COARSE_SPACING_M, NOW)
    _analyze(copy, FINER_SPACING_M, LATER)
    held, on_disk = load_project(plate_project), load_project(copy)
    held_record, disk_record = held.project.analyses[0], on_disk.project.analyses[0]
    assert held_record.results_file == disk_record.results_file

    merged = merge_stored_analyses(on_disk, held)

    first, second = merged.project.analyses  # oldest first
    assert second == disk_record
    assert first.created_at == held_record.created_at
    assert first.spacing_m == held_record.spacing_m
    assert first.results_file is not None
    assert first.results_file != disk_record.results_file
    assert held_record.results_file is not None
    assert merged.files[first.results_file] == held.files[held_record.results_file]
    analysis_steps = [s for s in merged.provenance.steps if s.name == ANALYSIS_STEP_NAME]
    assert [s.outputs for s in analysis_steps] == [
        [first.results_file],
        [disk_record.results_file],
    ]
    assert merged.project.modified_at == on_disk.project.modified_at

    # The merged project is complete: it saves and every stored field reads back.
    save_project(merged.project, copy, merged.files, provenance=merged.provenance)
    reloaded = load_project(copy)
    assert reloaded.project == merged.project
    np.testing.assert_array_equal(
        load_distance_field(reloaded, first).values_m,
        load_distance_field(held, held_record).values_m,
    )


def test_two_analyses_with_the_same_results_keep_one_results_file(
    plate_project: Path, tmp_path: Path
) -> None:
    copy = tmp_path / "copy.mrcast"
    shutil.copyfile(plate_project, copy)
    _analyze(plate_project, COARSE_SPACING_M, NOW)
    _analyze(copy, COARSE_SPACING_M, LATER)
    held, on_disk = load_project(plate_project), load_project(copy)

    merged = merge_stored_analyses(on_disk, held)

    assert [record.created_at for record in merged.project.analyses] == [NOW, LATER]
    assert merged.project.analyses == [*held.project.analyses, *on_disk.project.analyses]
    assert merged.files == on_disk.files


def test_another_casting_model_is_not_merged(plate_project: Path, tmp_path: Path) -> None:
    other = _project(tmp_path, "cube", t0.cube(0.02))
    with pytest.raises(ProjectMismatchError, match="than the open project 'plate'"):
        merge_stored_analyses(load_project(other), load_project(plate_project))


def test_the_same_file_name_with_another_content_or_unit_is_another_model(
    plate_project: Path,
) -> None:
    held = load_project(plate_project)
    model = held.project.casting_model
    assert model is not None
    other_content = LoadedProject(
        project=held.project,
        provenance=held.provenance,
        files={**held.files, model.path: held.files[model.path] + b" "},
    )
    in_inches = model.model_copy(update={"original_units": "in", "scale_to_m": 0.0254})
    other_unit = LoadedProject(
        project=held.project.model_copy(update={"casting_model": in_inches}),
        provenance=held.provenance,
        files=held.files,
    )
    without_model = LoadedProject(
        project=held.project.model_copy(update={"casting_model": None}),
        provenance=held.provenance,
        files={},
    )
    for on_disk in (other_content, other_unit, without_model):
        with pytest.raises(ProjectMismatchError):
            merge_stored_analyses(on_disk, held)
        with pytest.raises(ProjectMismatchError):
            check_same_model(held, on_disk)


def test_projects_without_a_casting_model_are_merged(plate_project: Path) -> None:
    loaded = load_project(plate_project)
    base = LoadedProject(
        project=loaded.project.model_copy(update={"casting_model": None}),
        provenance=loaded.provenance,
        files={},
    )
    on_disk = LoadedProject(
        project=base.project.model_copy(update={"alloy_id": "alloy_a"}),
        provenance=base.provenance,
        files={},
    )
    assert merge_stored_analyses(on_disk, base, base).project == on_disk.project


def test_check_same_model_accepts_the_same_model_and_rejects_another(
    plate_project: Path, tmp_path: Path
) -> None:
    held = load_project(plate_project)
    _analyze(plate_project, COARSE_SPACING_M, LATER)
    check_same_model(load_project(plate_project), held)  # extra analyses are not a mismatch

    other = _project(tmp_path, "cube", t0.cube(0.02))
    with pytest.raises(ProjectMismatchError, match="than the open project 'plate'"):
        check_same_model(load_project(other), held)


def test_merging_the_same_held_project_twice_changes_nothing_more(
    plate_project: Path, tmp_path: Path
) -> None:
    # The first merge renames the held results file, because the file already uses its
    # name for other content. Merging the same held project again must not add it twice.
    copy = tmp_path / "copy.mrcast"
    shutil.copyfile(plate_project, copy)
    _analyze(plate_project, COARSE_SPACING_M, NOW)
    _analyze(copy, FINER_SPACING_M, LATER)
    held, on_disk = load_project(plate_project), load_project(copy)
    first_merge = merge_stored_analyses(on_disk, held)
    assert len(first_merge.project.analyses) == 2

    second_merge = merge_stored_analyses(first_merge, held)

    assert second_merge.project.analyses == first_merge.project.analyses
    assert second_merge.files == first_merge.files
    assert second_merge.provenance == first_merge.provenance


def test_analyses_without_a_results_file_are_merged_once(plate_project: Path) -> None:
    run_distance_analysis(
        plate_project, COARSE_SPACING_M, store_field=False, registry=STL_ONLY, now=NOW
    )
    on_disk = load_project(plate_project)
    run_distance_analysis(
        plate_project, FINER_SPACING_M, store_field=False, registry=STL_ONLY, now=LATER
    )
    held = load_project(plate_project)

    merged = merge_stored_analyses(on_disk, held)

    assert merged.project.analyses == held.project.analyses
    assert [record.spacing_m[0] for record in merged.project.analyses] == [
        COARSE_SPACING_M,
        FINER_SPACING_M,
    ]
    # The file is older than the project in memory, which says when it was last changed.
    assert merged.project.modified_at == LATER


def test_the_same_analysis_with_other_results_is_kept_next_to_the_stored_one(
    plate_project: Path,
) -> None:
    # Equal records do not make equal fields: the held bytes must not be taken as stored.
    _analyze(plate_project, COARSE_SPACING_M, NOW)
    held = load_project(plate_project)
    old_name = held.project.analyses[0].results_file
    assert old_name is not None
    new_name = next_results_file(held.files)
    stored = _stored_under(held, old_name, new_name)
    on_disk = LoadedProject(
        project=stored.project,
        provenance=stored.provenance,
        files={**stored.files, new_name: stored.files[new_name] + b" "},
    )

    merged = merge_stored_analyses(on_disk, held)

    names = {record.results_file for record in merged.project.analyses}
    assert names == {old_name, new_name}
    assert merged.files[old_name] == held.files[old_name]
    assert merged.files[new_name] == on_disk.files[new_name]


def test_a_results_file_stored_under_another_name_is_not_kept_under_its_old_name(
    plate_project: Path,
) -> None:
    # The file stores the held analysis under another results file name than the held
    # project, and no longer holds the old name (no flow of the programs writes such a file
    # today; another tool or a manual edit can). The merge must not add the held bytes again
    # under the old name, where no analysis refers to them.
    _analyze(plate_project, COARSE_SPACING_M, NOW)
    held = load_project(plate_project)
    (held_record,) = held.project.analyses
    old_name = held_record.results_file
    assert old_name is not None
    new_name = next_results_file(held.files)
    on_disk = _stored_under(held, old_name, new_name)

    merged = merge_stored_analyses(on_disk, held)

    assert merged.project.analyses == on_disk.project.analyses
    assert merged.files == on_disk.files
    assert old_name not in merged.files
    referenced = {record.results_file for record in merged.project.analyses}
    assert {name for name in merged.files if name.startswith(RESULTS_DIR)} == referenced
    # Merging the same held project into the merged one changes nothing more.
    assert merge_stored_analyses(merged, held).files == merged.files


def _stored_under(loaded: LoadedProject, old_name: str, new_name: str) -> LoadedProject:
    """Return ``loaded`` with the results file ``old_name`` stored as ``new_name``."""
    files = {(new_name if name == old_name else name): data for name, data in loaded.files.items()}
    analyses = [
        record.model_copy(update={"results_file": new_name})
        if record.results_file == old_name
        else record
        for record in loaded.project.analyses
    ]
    steps = [
        step.model_copy(
            update={"outputs": [new_name if o == old_name else o for o in step.outputs]}
        )
        for step in loaded.provenance.steps
    ]
    return LoadedProject(
        project=loaded.project.model_copy(update={"analyses": analyses}),
        provenance=loaded.provenance.model_copy(update={"steps": steps}),
        files=files,
    )


def _with_versions(loaded: LoadedProject, versions: dict[str, str]) -> LoadedProject:
    """Return ``loaded`` with its provenance ``tool_versions`` replaced by ``versions``."""
    provenance = loaded.provenance.model_copy(update={"tool_versions": versions})
    return LoadedProject(project=loaded.project, provenance=provenance, files=loaded.files)


def test_the_held_tool_versions_win_and_versions_on_one_side_are_kept(
    plate_project: Path,
) -> None:
    # The program re-analyzed the project with newer tools while the file on disk still
    # records older versions. The merged project must record the versions of the tools that
    # computed the held results, like recording a step does (newest versions win).
    _analyze(plate_project, COARSE_SPACING_M, NOW)
    loaded = load_project(plate_project)
    on_disk = _with_versions(loaded, {"mrf-analysis": "0.1.0", "only-on-disk": "1.0"})
    held = _with_versions(loaded, {"mrf-analysis": "0.2.0", "only-held": "2.0"})

    merged = merge_stored_analyses(on_disk, held)

    assert merged.provenance.tool_versions == {
        "mrf-analysis": "0.2.0",
        "only-on-disk": "1.0",
        "only-held": "2.0",
    }
    # Merging the same held project again changes nothing more.
    assert merge_stored_analyses(merged, held).provenance == merged.provenance


def _edited(
    loaded: LoadedProject,
    *,
    top: MoldUpAxis | None = None,
    plane_m: float | None = None,
    **fields: str,
) -> LoadedProject:
    """Return ``loaded`` with other project fields, and with another mold setting for ``top``."""
    model = loaded.project.casting_model
    assert model is not None
    if top is not None:
        model = model.model_copy(update=_mold(top, plane_m))
    project = loaded.project.model_copy(update={**fields, "casting_model": model})
    return LoadedProject(project=project, provenance=loaded.provenance, files=loaded.files)


def _mold(top: MoldUpAxis, plane_m: float | None) -> dict[str, object]:
    plane = PartingPlane(offset_m=plane_m) if plane_m is not None else None
    return {"mold_orientation": MoldOrientation.from_axis(top), "parting_plane": plane}


def test_settings_changed_only_in_the_file_are_kept(plate_project: Path) -> None:
    base = _edited(load_project(plate_project), top="+z", plane_m=0.01)
    on_disk = _edited(base, top="+x", plane_m=0.02, alloy_id="alloy_a", name="Bracket")

    assert merge_stored_analyses(on_disk, base, base).project == on_disk.project
    # Without ``base`` the held project wins, as before.
    assert merge_stored_analyses(on_disk, base).project == base.project


def test_settings_changed_only_in_the_program_or_alike_on_both_sides_are_saved(
    plate_project: Path,
) -> None:
    base = load_project(plate_project)
    held = _edited(base, top="+x", plane_m=0.02, alloy_id="alloy_a", name="Bracket")

    assert merge_stored_analyses(base, held, base).project == held.project
    assert merge_stored_analyses(held, held, base).project == held.project


def test_different_settings_changed_on_both_sides_are_joined(plate_project: Path) -> None:
    base = load_project(plate_project)
    on_disk = _edited(base, alloy_id="alloy_a")
    held = _edited(base, top="+x", plane_m=0.02)

    merged = merge_stored_analyses(on_disk, held, base).project

    assert merged.alloy_id == "alloy_a"
    assert merged.casting_model == held.project.casting_model


def test_a_setting_changed_to_different_values_needs_an_answer(plate_project: Path) -> None:
    # The file moved the mold top, the program only the plane: still one setting, as the
    # height of the program is measured along the old mold top.
    base = _edited(load_project(plate_project), top="+z", plane_m=0.01)
    on_disk = _edited(base, top="+x", plane_m=0.01, name="Bracket")
    held = _edited(base, top="+z", plane_m=0.02)

    with pytest.raises(SettingConflictError, match="mold") as raised:
        merge_stored_analyses(on_disk, held, base)

    up_x, up_z = MoldOrientation.from_axis("+x"), MoldOrientation.from_axis("+z")
    conflict = SettingConflict(
        ProjectSetting.MOLD,
        held=MoldSetting(up_z, PartingPlane(offset_m=0.02)),
        on_disk=MoldSetting(up_x, PartingPlane(offset_m=0.01)),
    )
    assert raised.value.conflicts == (conflict,)
    merged = merge_stored_analyses(on_disk, held, base, accepted=[conflict]).project
    assert merged.casting_model == held.project.casting_model
    assert merged.name == "Bracket"
    # The answer holds for these values only.
    moved_again = _edited(on_disk, top="+y")
    with pytest.raises(SettingConflictError):
        merge_stored_analyses(moved_again, held, base, accepted=[conflict])
