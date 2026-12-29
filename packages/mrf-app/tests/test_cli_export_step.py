"""Tests of ``mrf export-step``: a solid of the project's ``cad/`` folder to a STEP file.

Projects are built in ``tmp_path`` from a generated STEP model; no CAD files are committed.
"""

import math
from hashlib import sha256
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import trimesh
from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder

from mrfoundry.app import step_export
from mrfoundry.app.cli import build_registry, main
from mrfoundry.cad import (
    StepVerificationError,
    add_cad_solid,
    make_box_with_cylinder,
    read_step,
    step_io,
    volume_m3,
    write_step,
)
from mrfoundry.project import load_project, save_project
from mrfoundry.workflow import create_project_from_import, import_casting_model

REL_TOL = 1e-3
SOLID = make_box_with_cylinder()


def _smaller_solid() -> Any:
    """A valid solid with 1/8 of the volume and 1/4 of the area of SOLID."""
    return make_box_with_cylinder(
        box_size_m=(0.05, 0.04, 0.025), cylinder_d_m=0.02, cylinder_h_m=0.02
    )


def _step_project(tmp_path: Path) -> Path:
    """A project imported from a STEP file with ``mrf import``, which stores the solid."""
    model = tmp_path / "casting.step"
    write_step(SOLID, model)
    project = tmp_path / "casting.mrcast"
    assert main(["import", str(model), "-o", str(project)]) == 0
    return project


def _stl_project(tmp_path: Path) -> Path:
    model = tmp_path / "block.stl"
    block = trimesh.creation.box(extents=[0.12, 0.08, 0.04])
    vertices = (np.asarray(block.vertices) + np.array([0.06, 0.04, 0.02])) * 1000.0
    trimesh.Trimesh(vertices, block.faces, process=False).export(model, file_type="stl")
    project = tmp_path / "block.mrcast"
    create_project_from_import(
        import_casting_model(model, "mm", registry=build_registry()), project
    )
    return project


@pytest.mark.parametrize("schema", ["AP214", "AP242"])
def test_export_step_writes_a_valid_file_of_the_same_volume(
    tmp_path: Path, schema: str, capsys: pytest.CaptureFixture[str]
) -> None:
    project = _step_project(tmp_path)
    output = tmp_path / "out.step"

    assert main(["export-step", str(project), str(output), "--schema", schema]) == 0

    out = capsys.readouterr().out
    assert f"wrote {output}" in out
    assert "solid: cad/casting.step" in out
    assert f"schema: {schema}" in out
    assert "validity check: passed" in out
    assert "read-back check: passed" in out
    text = output.read_text(encoding="latin-1")
    assert text.startswith("ISO-10303-21;")
    assert ("AP242_MANAGED_MODEL_BASED" in text) == (schema == "AP242")
    assert ("AUTOMOTIVE_DESIGN" in text) == (schema == "AP214")
    assert math.isclose(volume_m3(read_step(output)), volume_m3(SOLID), rel_tol=REL_TOL)


def test_export_step_default_schema_is_ap214(tmp_path: Path) -> None:
    project = _step_project(tmp_path)
    output = tmp_path / "out.step"
    assert main(["export-step", str(project), str(output)]) == 0
    assert "AUTOMOTIVE_DESIGN" in output.read_text(encoding="latin-1")


def test_export_step_selects_a_solid_by_name(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    project = _step_project(tmp_path)
    loaded = load_project(project)
    save_project(
        loaded.project,
        project,
        add_cad_solid(loaded.files, "cad/second.step", SOLID, "AP242"),
        provenance=loaded.provenance,
    )
    output = tmp_path / "out.step"

    assert main(["export-step", str(project), str(output)]) == 1
    err = capsys.readouterr().err
    assert "several solids" in err
    assert "cad/casting.step" in err
    assert "cad/second.step" in err
    assert not output.exists()

    for name in ("second.step", "cad/second.step"):
        assert main(["export-step", str(project), str(output), "--solid", name, "--force"]) == 0
        assert "solid: cad/second.step" in capsys.readouterr().out
    assert main(["export-step", str(project), str(output), "--solid", "nope.step", "--force"]) == 1
    assert "no solid 'nope.step'" in capsys.readouterr().err


def test_export_step_of_a_project_without_a_solid_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    project = _stl_project(tmp_path)
    output = tmp_path / "out.step"

    assert main(["export-step", str(project), str(output)]) == 1

    err = capsys.readouterr().err
    assert err.startswith("error: the project has no STEP solid in 'cad/'")
    assert not output.exists()


def test_export_step_errors_on_a_missing_or_damaged_project(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    output = tmp_path / "out.step"
    assert main(["export-step", str(tmp_path / "missing.mrcast"), str(output)]) == 1
    assert "project file not found" in capsys.readouterr().err

    damaged = tmp_path / "damaged.mrcast"
    damaged.write_bytes(b"not a zip file")
    assert main(["export-step", str(damaged), str(output)]) == 1
    err = capsys.readouterr().err
    assert err.startswith("error: ")
    assert "unexpected" not in err.replace(str(tmp_path), "")
    assert not output.exists()


def test_export_step_refuses_to_overwrite_without_force(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    project = _step_project(tmp_path)
    output = tmp_path / "out.step"
    output.write_bytes(b"keep me")

    assert main(["export-step", str(project), str(output)]) == 1
    assert "STEP file already exists" in capsys.readouterr().err
    assert output.read_bytes() == b"keep me"

    assert main(["export-step", str(project), str(output), "--force"]) == 0
    assert output.read_bytes().startswith(b"ISO-10303-21;")


def test_export_step_never_overwrites_the_project(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    project = _step_project(tmp_path)
    before = project.read_bytes()
    assert main(["export-step", str(project), str(project), "--force"]) == 1
    assert "must differ from the project file" in capsys.readouterr().err
    assert project.read_bytes() == before


def test_export_step_refuses_a_solid_that_fails_the_validity_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    project = _step_project(tmp_path)
    output = tmp_path / "out.step"
    monkeypatch.setattr(step_export, "is_valid", lambda shape: False)

    assert main(["export-step", str(project), str(output)]) == 1

    assert "fails the OCCT validity check" in capsys.readouterr().err
    assert not output.exists()


def test_export_step_with_a_bad_schema_is_a_usage_error(tmp_path: Path) -> None:
    with pytest.raises(SystemExit) as exit_info:
        main(
            [
                "export-step",
                str(tmp_path / "p.mrcast"),
                str(tmp_path / "o.step"),
                "--schema",
                "AP203",
            ]
        )
    assert exit_info.value.code == 2


def test_info_lists_the_cad_file_with_the_hash_of_the_stored_bytes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    project = _step_project(tmp_path)
    stored = load_project(project).cad_files["cad/casting.step"]
    capsys.readouterr()

    assert main(["info", str(project)]) == 0

    digest = sha256(stored).hexdigest()
    expected = f"cad file: cad/casting.step ({len(stored)} bytes, SHA-256 {digest})"
    assert expected in capsys.readouterr().out


def test_info_of_an_stl_project_has_no_cad_lines(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    project = _stl_project(tmp_path)
    capsys.readouterr()

    assert main(["info", str(project)]) == 0

    assert "cad file" not in capsys.readouterr().out


def test_export_step_read_back_mismatch_is_an_error_and_keeps_the_target(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    project = _step_project(tmp_path)
    output = tmp_path / "out.step"
    output.write_bytes(b"keep me")
    # The file read back has 1/8 of the volume (and 1/4 of the area) of the solid written.
    monkeypatch.setattr(step_io, "read_step", lambda path: _smaller_solid())

    assert main(["export-step", str(project), str(output), "--force"]) == 1

    err = capsys.readouterr().err
    assert err.startswith("error: the STEP file written does not match the solid")
    assert "volume" in err
    assert output.read_bytes() == b"keep me"
    assert [p.name for p in tmp_path.iterdir() if p.suffix == ".tmp"] == []


def test_export_step_read_back_mismatch_creates_no_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = _step_project(tmp_path)
    output = tmp_path / "out.step"
    monkeypatch.setattr(step_io, "read_step", lambda path: _smaller_solid())
    with pytest.raises(StepVerificationError):
        step_export.export_project_solid(project, output, "AP242")
    assert not output.exists()


def _volume_line(text: str) -> str:
    (line,) = (line for line in text.splitlines() if line.startswith("volume: "))
    return line


@pytest.mark.parametrize(
    ("diameter_m", "height_m", "expected"),
    [
        (0.1, 0.1, "volume: 785.4 cm3"),
        (0.002, 0.001, "volume: 0.003142 cm3"),  # an exponent in m3: 3.142e-09
        (1.0, 1.0, "volume: 785398 cm3"),  # every digit before the decimal point
    ],
    ids=["ordinary", "tiny", "large"],
)
def test_export_step_prints_the_volume_of_the_exact_solid_in_cm3(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    diameter_m: float,
    height_m: float,
    expected: str,
) -> None:
    """The unit and digits of ``mrf import``, whose volume is that of the mesh, so smaller here."""
    model = tmp_path / "cylinder.step"
    write_step(BRepPrimAPI_MakeCylinder(diameter_m / 2.0, height_m).Shape(), model)
    project = tmp_path / "cylinder.mrcast"
    assert main(["import", str(model), "-o", str(project)]) == 0
    of_mesh = _volume_line(capsys.readouterr().out)

    assert main(["export-step", str(project), "-o", str(tmp_path / "out.step")]) == 0

    of_solid = _volume_line(capsys.readouterr().out)
    assert of_solid == expected
    assert of_mesh.endswith(" cm3")
    assert float(of_mesh.split()[1]) < float(of_solid.split()[1])
