"""STEP tool versions in the import provenance, and the scale check on re-import."""

import dataclasses
from datetime import UTC, datetime
from importlib import metadata
from pathlib import Path

import numpy as np
import pytest
import trimesh

from mrfoundry.geometry.model_readers import (
    ModelImportError,
    ReaderRegistry,
    StlReader,
    SurfaceMeshReadResult,
)
from mrfoundry.project import LoadedProject, load_project
from mrfoundry.workflow import (
    StoredModelScaleError,
    create_project_from_import,
    import_casting_model,
    import_casting_model_from_project,
)

NOW = datetime(2026, 12, 8, 9, 0, tzinfo=UTC)
STEP_ONLY_NAMES = ("mrf-cad", "cadquery-ocp-novtk")


class _FakeStepReader:
    """Stands in for the STEP reader of ``mrf-cad`` (workflow tests never import OCP).

    It reads the file as an STL drawn in millimeters but reports the STEP reader's name and
    its ``declares_units`` behavior, which is what the workflow layer looks at.
    """

    name = "step"
    suffixes = frozenset({".step"})
    declares_units = True

    def read(self, path: Path, source_unit: str | None) -> SurfaceMeshReadResult:
        return dataclasses.replace(StlReader().read(path, "mm"), reader=self.name)


def _write_stl(path: Path) -> Path:
    trimesh.creation.box(extents=[10.0, 20.0, 30.0]).export(path, file_type="stl")
    return path


@pytest.fixture(autouse=True)
def _fake_versions(monkeypatch: pytest.MonkeyPatch) -> None:
    # Make the test independent of what is installed in the environment.
    monkeypatch.setattr(metadata, "version", lambda name: "9.9.9")


def _project(tmp_path: Path, suffix: str, registry: ReaderRegistry) -> Path:
    source = _write_stl(tmp_path / f"part{suffix}")
    unit = None if suffix == ".step" else "mm"
    result = import_casting_model(source, unit, registry=registry, now=NOW)
    target = tmp_path / "part.mrcast"
    create_project_from_import(result, target, now=NOW)
    return target


def test_step_import_records_mrf_cad_and_ocp_versions(tmp_path: Path) -> None:
    registry = ReaderRegistry([StlReader(), _FakeStepReader()])
    versions = load_project(_project(tmp_path, ".step", registry)).provenance.tool_versions
    for name in STEP_ONLY_NAMES:
        assert versions[name] == "9.9.9"
    assert "mrf-workflow" in versions


def test_stl_import_does_not_record_them(tmp_path: Path) -> None:
    registry = ReaderRegistry([StlReader(), _FakeStepReader()])
    versions = load_project(_project(tmp_path, ".stl", registry)).provenance.tool_versions
    assert "mrf-workflow" in versions
    for name in STEP_ONLY_NAMES:
        assert name not in versions


def _with_stored_reference(loaded: LoadedProject, **changes: object) -> LoadedProject:
    reference = loaded.project.casting_model
    assert reference is not None
    project = loaded.project.model_copy(
        update={"casting_model": reference.model_copy(update=changes)}
    )
    return dataclasses.replace(loaded, project=project)


def test_stl_project_with_mm_and_inch_scale_is_not_computed_silently(tmp_path: Path) -> None:
    registry = ReaderRegistry([StlReader()])
    loaded = load_project(_project(tmp_path, ".stl", registry))
    broken = _with_stored_reference(loaded, original_units="mm", scale_to_m=0.0254)
    with pytest.raises(ModelImportError, match=r"'mm'.*0\.0254.*0\.001") as raised:
        import_casting_model_from_project(broken, registry, now=NOW)
    # An STL file has no unit that an earlier version could have read wrong.
    assert type(raised.value) is ModelImportError


@pytest.mark.parametrize("unit", ["in", "mm"])
def test_step_project_with_a_different_stored_scale_has_its_own_error(
    tmp_path: Path, unit: str
) -> None:
    registry = ReaderRegistry([_FakeStepReader()])
    loaded = load_project(_project(tmp_path, ".step", registry))
    broken = _with_stored_reference(loaded, original_units=unit, scale_to_m=0.0254)
    with pytest.raises(StoredModelScaleError, match=rf"'{unit}'.*0\.0254.*'mm'.*0\.001"):
        import_casting_model_from_project(broken, registry, now=NOW)


def test_step_project_with_only_another_unit_name_is_not_of_another_scale(tmp_path: Path) -> None:
    registry = ReaderRegistry([_FakeStepReader()])
    loaded = load_project(_project(tmp_path, ".step", registry))
    broken = _with_stored_reference(loaded, original_units="in")
    with pytest.raises(ModelImportError, match=r"'in'.*'mm'") as raised:
        import_casting_model_from_project(broken, registry, now=NOW)
    assert type(raised.value) is ModelImportError


def test_matching_unit_and_scale_re_import_as_before(tmp_path: Path) -> None:
    registry = ReaderRegistry([StlReader(), _FakeStepReader()])
    for suffix in (".stl", ".step"):
        folder = tmp_path / suffix.lstrip(".")
        folder.mkdir()
        loaded = load_project(_project(folder, suffix, registry))
        again = import_casting_model_from_project(loaded, registry, now=NOW)
        assert again.source_unit == "mm"
        np.testing.assert_allclose(again.mesh.extent_m, [0.01, 0.02, 0.03], rtol=1e-6)


class _RecordingStepReader(_FakeStepReader):
    """Keeps the unit it is asked for."""

    def __init__(self) -> None:
        self.requested: list[str | None] = []

    def read(self, path: Path, source_unit: str | None) -> SurfaceMeshReadResult:
        self.requested.append(source_unit)
        return super().read(path, source_unit)


def test_a_unit_that_nobody_requested_is_not_requested_when_the_model_is_read_again(
    tmp_path: Path,
) -> None:
    reader = _RecordingStepReader()
    registry = ReaderRegistry([reader])
    loaded = load_project(_project(tmp_path, ".step", registry))
    again = import_casting_model_from_project(loaded, registry, now=NOW)
    assert again.provenance.parameters["requested_unit"] is None
    (step,) = loaded.provenance.steps
    # The newest import step counts: the user confirmed the unit in it.
    newer = step.model_copy(update={"parameters": {**step.parameters, "requested_unit": "mm"}})
    loaded.provenance.steps.append(newer)
    import_casting_model_from_project(loaded, registry, now=NOW)
    # Not known: a step without the parameter, and no step at all.
    del newer.parameters["requested_unit"]
    import_casting_model_from_project(loaded, registry, now=NOW)
    loaded.provenance.steps.clear()
    import_casting_model_from_project(loaded, registry, now=NOW)
    assert reader.requested == [None, None, "mm", "mm", "mm"]


def test_a_stored_unit_other_than_millimeters_is_still_given_to_the_reader(tmp_path: Path) -> None:
    """Without it, a file that declares no unit would be read in another size."""
    reader = _RecordingStepReader()
    registry = ReaderRegistry([reader])
    loaded = load_project(_project(tmp_path, ".step", registry))
    other = _with_stored_reference(loaded, original_units="in", scale_to_m=0.0254)
    with pytest.raises(ModelImportError):  # the stand-in reads millimeters only
        import_casting_model_from_project(other, registry, now=NOW)
    assert reader.requested == [None, "in"]
