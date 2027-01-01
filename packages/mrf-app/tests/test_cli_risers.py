"""Tests of ``mrf risers``: risers from a RiserSpec JSON file, stored in the project or as STEP.

Projects are built in ``tmp_path`` from a generated T0 cube; no CAD files are committed. The
riser dimensions below are test values chosen to touch the cube, not engineering values.
"""

import json
import math
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import trimesh

from mrfoundry.app.cli import build_registry, main
from mrfoundry.cad import (
    STEP_VERIFY_RTOL,
    add_cad_solid,
    build_risers,
    make_t0_solid,
    riser_solids_from_specs,
    shape_signature,
    verify_step_file,
    volume_m3,
    write_step,
)
from mrfoundry.core.risers import RiserSpec
from mrfoundry.geometry.t0 import cube
from mrfoundry.project import load_project, save_project
from mrfoundry.workflow import create_project_from_import, import_casting_model

# Test values, not engineering values: a 0.1 m cube centered at the origin and a riser on its
# top face (z = 0.05 m).
CUBE_EDGE_M = 0.1
TOP_Z_M = CUBE_EDGE_M / 2
BODY_D_M, BODY_H_M, NECK_D_M, NECK_H_M = 0.04, 0.06, 0.03, 0.01


def _record(riser_id: str = "top", base_m: tuple[float, float, float] | None = None) -> Any:
    return {
        "id": riser_id,
        "kind": "open",
        "dimensions": {
            "body_d_m": BODY_D_M,
            "body_h_m": BODY_H_M,
            "neck": {"d_m": NECK_D_M, "h_m": NECK_H_M},
        },
        "placement": {
            "base_m": list(base_m if base_m is not None else (0.0, 0.0, TOP_Z_M)),
            "axis": [0.0, 0.0, 1.0],
        },
    }


def _riser_file(tmp_path: Path, records: Any, name: str = "risers.json") -> Path:
    path = tmp_path / name
    path.write_text(json.dumps(records), encoding="utf-8")
    return path


def _cube_project(tmp_path: Path) -> Path:
    """A project imported from a STEP cube with ``mrf import``, which stores ``cad/cube.step``."""
    model = tmp_path / "cube.step"
    write_step(make_t0_solid(cube(CUBE_EDGE_M)), model)
    project = tmp_path / "cube.mrcast"
    assert main(["import", str(model), "-o", str(project)]) == 0
    return project


def _stl_project(tmp_path: Path) -> Path:
    model = tmp_path / "block.stl"
    block = trimesh.creation.box(extents=[0.12, 0.08, 0.04])
    vertices = np.asarray(block.vertices) * 1000.0
    trimesh.Trimesh(vertices, block.faces, process=False).export(model, file_type="stl")
    project = tmp_path / "block.mrcast"
    create_project_from_import(
        import_casting_model(model, "mm", registry=build_registry()), project
    )
    return project


def _specs(*records: Any) -> list[RiserSpec]:
    return [RiserSpec.model_validate(record) for record in records]


def _riser_volume_m3() -> float:
    return math.pi / 4 * (BODY_D_M**2 * BODY_H_M + NECK_D_M**2 * NECK_H_M)


def _extract(project: Path, name: str, folder: Path) -> Path:
    path = folder / Path(name).name
    path.write_bytes(load_project(project).files[name])
    return path


def test_risers_are_stored_in_the_project(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    project = _cube_project(tmp_path)
    risers = _riser_file(tmp_path, [_record()])

    assert main(["risers", str(project), str(risers)]) == 0

    out = capsys.readouterr().out
    assert "casting: cad/cube.step" in out
    assert "stored cad/top.step" in out
    assert "stored cad/casting_with_risers.step" in out
    assert "read-back check: passed" in out
    assert "volume: 1082 cm3" in out
    files = load_project(project).files
    assert {"cad/cube.step", "cad/top.step", "cad/casting_with_risers.step"} <= set(files)
    extracted = tmp_path / "extracted"
    extracted.mkdir()
    specs = _specs(_record())
    fused = build_risers(make_t0_solid(cube(CUBE_EDGE_M)), specs)
    # The same read-back check as mrf export-step: counts, volume, area, center, inertia.
    verify_step_file(fused, _extract(project, "cad/casting_with_risers.step", extracted))
    verify_step_file(riser_solids_from_specs(specs), _extract(project, "cad/top.step", extracted))
    expected_m3 = CUBE_EDGE_M**3 + _riser_volume_m3()
    assert volume_m3(fused) == pytest.approx(expected_m3, rel=STEP_VERIFY_RTOL)


def test_output_writes_one_step_file_and_leaves_the_project_unchanged(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    project = _cube_project(tmp_path)
    before = project.read_bytes()
    output = tmp_path / "out.step"
    risers = _riser_file(tmp_path, [_record()])

    assert main(["risers", str(project), str(risers), "-o", str(output), "--schema", "AP242"]) == 0

    out = capsys.readouterr().out
    assert f"wrote {output}" in out
    assert "schema: AP242" in out
    assert project.read_bytes() == before
    assert "AP242_MANAGED_MODEL_BASED" in output.read_text(encoding="latin-1")
    fused = build_risers(make_t0_solid(cube(CUBE_EDGE_M)), _specs(_record()))
    signature = verify_step_file(fused, output)
    assert signature.solids == 1


def test_invalid_json_is_a_usage_error(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    project = _cube_project(tmp_path)
    risers = tmp_path / "risers.json"
    risers.write_text("[{", encoding="utf-8")

    with pytest.raises(SystemExit) as exit_info:
        main(["risers", str(project), str(risers)])

    assert exit_info.value.code == 2
    err = capsys.readouterr().err
    assert "is not valid JSON" in err
    assert "Traceback" not in err


@pytest.mark.parametrize("content", [{"id": "top"}, []])
def test_a_file_that_is_not_a_list_of_risers_is_a_usage_error(
    tmp_path: Path, content: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    project = _cube_project(tmp_path)
    with pytest.raises(SystemExit) as exit_info:
        main(["risers", str(project), str(_riser_file(tmp_path, content))])
    assert exit_info.value.code == 2
    assert "mrf risers: error: riser file" in capsys.readouterr().err


def test_an_invalid_spec_is_a_usage_error_naming_the_record_and_field(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    project = _cube_project(tmp_path)
    before = project.read_bytes()
    bad = _record("second")
    bad["dimensions"]["body_d_m"] = -0.04
    risers = _riser_file(tmp_path, [_record(), bad])

    with pytest.raises(SystemExit) as exit_info:
        main(["risers", str(project), str(risers)])

    assert exit_info.value.code == 2
    err = capsys.readouterr().err
    assert "record 1: dimensions.body_d_m:" in err
    assert "Traceback" not in err
    assert project.read_bytes() == before


def test_a_riser_that_does_not_touch_the_casting_is_an_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    project = _cube_project(tmp_path)
    before = project.read_bytes()
    risers = _riser_file(tmp_path, [_record("far", base_m=(0.0, 0.0, 2 * CUBE_EDGE_M))])

    assert main(["risers", str(project), str(risers)]) == 1

    lines = capsys.readouterr().err.splitlines()
    assert len(lines) == 1
    assert lines[0].startswith("error: riser 'far' does not touch the casting")
    assert project.read_bytes() == before


def test_duplicate_riser_ids_are_an_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    project = _cube_project(tmp_path)
    risers = _riser_file(tmp_path, [_record(), _record(base_m=(0.03, 0.03, TOP_Z_M))])

    assert main(["risers", str(project), str(risers), "-o", str(tmp_path / "o.step")]) == 1

    assert capsys.readouterr().err.strip() == "error: duplicate riser id 'top'"
    assert not (tmp_path / "o.step").exists()


def test_an_existing_target_needs_force(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    project = _cube_project(tmp_path)
    risers = _riser_file(tmp_path, [_record()])
    assert main(["risers", str(project), str(risers)]) == 0
    before = project.read_bytes()
    capsys.readouterr()
    again = ["risers", str(project), str(risers), "--solid", "cube.step"]

    assert main(again) == 1
    assert "'cad/top.step' already exists (use --force)" in capsys.readouterr().err
    assert project.read_bytes() == before

    assert main([*again, "--force"]) == 0
    assert sorted(n for n in load_project(project).files if n.startswith("cad/")) == [
        "cad/casting_with_risers.step",
        "cad/cube.step",
        "cad/top.step",
    ]


def test_an_existing_output_file_needs_force(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    project = _cube_project(tmp_path)
    output = tmp_path / "out.step"
    output.write_text("old", encoding="utf-8")
    risers = _riser_file(tmp_path, [_record()])

    assert main(["risers", str(project), str(risers), "-o", str(output)]) == 1
    assert "use --force" in capsys.readouterr().err
    assert output.read_text(encoding="utf-8") == "old"

    assert main(["risers", str(project), str(risers), "-o", str(output), "--force"]) == 0


def test_the_casting_solid_is_never_replaced(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    project = _cube_project(tmp_path)
    before = project.read_bytes()
    risers = _riser_file(tmp_path, [_record("cube")])

    assert main(["risers", str(project), str(risers), "--force"]) == 1

    assert "'cad/cube.step' is the casting solid" in capsys.readouterr().err
    assert project.read_bytes() == before


def test_the_solid_of_the_model_is_not_replaced_by_risers_only(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    project = _cube_project(tmp_path)
    before = project.read_bytes()
    risers = _riser_file(tmp_path, [_record("cube")])

    assert main(["risers", str(project), str(risers), "--risers-only", "--force"]) == 1

    assert (
        "'cad/cube.step' is the name of the solid of the casting model" in capsys.readouterr().err
    )
    assert project.read_bytes() == before


def _run_during_the_build(monkeypatch: pytest.MonkeyPatch, change: Callable[[], None]) -> None:
    """Call ``change`` while ``mrf risers`` builds, as another program that writes the file."""

    def build(casting: Any, specs: Any) -> Any:
        change()
        return build_risers(casting, specs)

    monkeypatch.setattr("mrfoundry.app.step_export.build_risers", build)


def test_a_change_stored_while_the_risers_are_built_is_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = _cube_project(tmp_path)

    def change() -> None:
        assert main(["set-mold", str(project), "--top", "+z"]) == 0
        loaded = load_project(project)
        files = add_cad_solid(loaded.files, "cad/other.step", make_t0_solid(cube(CUBE_EDGE_M)))
        save_project(loaded.project, project, files, provenance=loaded.provenance)

    _run_during_the_build(monkeypatch, change)

    assert main(["risers", str(project), str(_riser_file(tmp_path, [_record()]))]) == 0

    stored = load_project(project)
    assert stored.project.casting_model is not None
    assert stored.project.casting_model.mold_orientation is not None
    assert "cad/other.step" in stored.files
    assert "cad/casting_with_risers.step" in stored.files


@pytest.mark.parametrize(
    ("name", "message"),
    [
        ("cad/cube.step", "error: the casting solid 'cad/cube.step' in the file changed"),
        ("cad/top.step", "error: project file 'cad/top.step' already exists (use --force)"),
    ],
)
def test_a_solid_stored_while_the_risers_are_built_is_not_replaced(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    name: str,
    message: str,
) -> None:
    project = _cube_project(tmp_path)

    def store() -> None:
        loaded = load_project(project)
        others = {path: data for path, data in loaded.files.items() if path != name}
        files = add_cad_solid(others, name, make_t0_solid(cube(CUBE_EDGE_M / 2)))
        save_project(loaded.project, project, files, provenance=loaded.provenance)

    _run_during_the_build(monkeypatch, store)
    capsys.readouterr()

    assert main(["risers", str(project), str(_riser_file(tmp_path, [_record()]))]) == 1

    captured = capsys.readouterr()
    assert captured.err.startswith(message)
    assert captured.out == ""
    assert "cad/casting_with_risers.step" not in load_project(project).files


def test_a_casting_of_another_size_than_its_model_gets_no_risers(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The check of ``mrf export-step`` (#2906): an old version may have stored a wrong size."""
    project = _cube_project(tmp_path)
    loaded = load_project(project)
    others = {name: data for name, data in loaded.files.items() if name != "cad/cube.step"}
    small = make_t0_solid(cube(CUBE_EDGE_M / 2))
    save_project(
        loaded.project,
        project,
        add_cad_solid(others, "cad/cube.step", small),
        provenance=loaded.provenance,
    )
    before = project.read_bytes()
    output = tmp_path / "out.step"
    risers = _riser_file(tmp_path, [_record(base_m=(0.0, 0.0, CUBE_EDGE_M / 4))])

    for arguments in ([], ["-o", str(output)]):
        capsys.readouterr()
        assert main(["risers", str(project), str(risers), *arguments]) == 1
        captured = capsys.readouterr()
        assert captured.err.startswith(
            "error: the solid 'cad/cube.step' does not have the size of the STEP model"
        )
        assert captured.out == ""
    assert project.read_bytes() == before
    assert not output.exists()


def test_a_project_without_a_brep_casting_says_so(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    project = _stl_project(tmp_path)
    risers = _riser_file(tmp_path, [_record()])

    assert main(["risers", str(project), str(risers)]) == 1

    err = capsys.readouterr().err
    assert "the project has no STEP solid in 'cad/'" in err
    assert "--risers-only" in err


def test_risers_only_stores_only_the_riser_solids(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    project = _stl_project(tmp_path)
    records = [_record("left", (-0.03, 0.0, 0.02)), _record("right", (0.03, 0.0, 0.02))]
    risers = _riser_file(tmp_path, records)

    assert main(["risers", str(project), str(risers), "--risers-only"]) == 0

    assert "casting: none (--risers-only)" in capsys.readouterr().out
    cad = sorted(n for n in load_project(project).files if n.startswith("cad/"))
    assert cad == ["cad/left.step", "cad/right.step"]
    extracted = tmp_path / "extracted"
    extracted.mkdir()
    for record in records:
        name = f"cad/{record['id']}.step"
        verify_step_file(
            riser_solids_from_specs(_specs(record)), _extract(project, name, extracted)
        )


def test_risers_only_output_is_a_compound_of_the_risers(tmp_path: Path) -> None:
    project = _stl_project(tmp_path)
    before = project.read_bytes()
    records = [_record("left", (-0.03, 0.0, 0.02)), _record("right", (0.03, 0.0, 0.02))]
    output = tmp_path / "risers.step"

    args = ["risers", str(project), str(_riser_file(tmp_path, records)), "--risers-only"]
    assert main([*args, "-o", str(output)]) == 0

    compound = riser_solids_from_specs(_specs(*records))
    assert verify_step_file(compound, output).solids == 2
    assert shape_signature(compound).volume_m3 == pytest.approx(
        2 * _riser_volume_m3(), rel=STEP_VERIFY_RTOL
    )
    assert project.read_bytes() == before


def test_risers_only_with_solid_is_a_usage_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    project = _cube_project(tmp_path)
    risers = _riser_file(tmp_path, [_record()])

    with pytest.raises(SystemExit) as exit_info:
        main(["risers", str(project), str(risers), "--risers-only", "--solid", "cube.step"])

    assert exit_info.value.code == 2
    assert "--risers-only does not read" in capsys.readouterr().err


def test_importing_the_cli_does_not_load_ocp() -> None:
    """``mrf risers`` imports mrf-cad (OCP) only when it runs, like ``mrf export-step``."""
    probe = (
        "import sys\n"
        "import mrfoundry.app.cli\n"
        "print(','.join(sorted(m for m in sys.modules if m == 'OCP' or m.startswith(\n"
        "    ('OCP.', 'mrfoundry.cad')))))\n"
    )
    run = subprocess.run(
        [sys.executable, "-c", probe], capture_output=True, text=True, check=True, timeout=120
    )
    assert run.stdout.strip() == ""
