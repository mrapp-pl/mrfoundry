"""``mrf export-step`` stops when the STEP model of the project is refused today (#2305).

Until #2265 and #2275 the STEP reader left out a solid that OCCT does not translate, without a
message, so an older project can hold the full model in ``input/`` and an incomplete solid in
``cad/``. The projects here are built in ``tmp_path`` from generated STEP files, with the two
files an old version would have stored; no CAD files are committed.
"""

import math
import re
from pathlib import Path
from typing import Any

import pytest
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox

from mrfoundry.app import step_export
from mrfoundry.app.cli import main
from mrfoundry.cad import (
    StepError,
    StepReadTimeoutError,
    add_cad_solid,
    read_step,
    shape_from_step_bytes,
    volume_m3,
    write_step,
)
from mrfoundry.project import load_project, save_project

BOX_M = (0.06, 0.05, 0.08)
BOX_VOLUME_M3 = math.prod(BOX_M)
VOLUME_RTOL = 1e-6

# A BLOCK of 40 x 40 x 40 mm next to the box, as in test_step_untranslated_solids.py of mrf-cad.
_BLOCK = """\
#9000 = AXIS2_PLACEMENT_3D('',#9001,#9002,#9003);
#9001 = CARTESIAN_POINT('',(200.,0.,0.));
#9002 = DIRECTION('',(0.,0.,1.));
#9003 = DIRECTION('',(1.,0.,0.));
#9100 = BLOCK('',#9000,40.,40.,40.);
"""
_REASON = (
    r"STEP file has solids of a type OCCT does not translate \(1 found, first: BLOCK "
    r"\(entity \d+ in the file\)\); the geometry would be incomplete: input/block\.step"
)


def _box_model(tmp_path: Path) -> Path:
    model = tmp_path / "block.step"
    write_step(BRepPrimAPI_MakeBox(*BOX_M).Shape(), model)
    return model


def _with_block(text: str) -> str:
    """The STEP file ``text`` of the box with the ``BLOCK`` added to its representation."""
    text, count = re.subn(
        r"(ADVANCED_BREP_SHAPE_REPRESENTATION\('',\(#\d+,#\d+)\)", r"\1,#9100)", text, count=1
    )
    end = "ENDSEC;\nEND-ISO"
    assert count == 1
    assert text.count(end) == 1
    return text.replace(end, f"{_BLOCK}{end}")


def _import(model: Path) -> Path:
    project = model.with_suffix(".mrcast")
    assert main(["import", str(model), "-o", str(project)]) == 0
    return project


def _old_project(tmp_path: Path) -> Path:
    """A project with the box and the ``BLOCK`` in ``input/`` but only the box in ``cad/``."""
    project = _import(_box_model(tmp_path))
    loaded = load_project(project)
    files = dict(loaded.files)
    text = files["input/block.step"].decode("latin-1")
    files["input/block.step"] = _with_block(text).encode("latin-1")
    save_project(loaded.project, project, files, provenance=loaded.provenance)
    return project


def test_a_refused_model_stops_the_export_and_keeps_an_existing_output(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    project = _old_project(tmp_path)
    output = tmp_path / "out.step"
    capsys.readouterr()

    for force in ([], ["--force"]):
        if force:
            output.write_bytes(b"keep me")
        assert main(["export-step", str(project), "-o", str(output), *force]) == 1
        captured = capsys.readouterr()
        assert captured.out == ""
        assert re.fullmatch(
            r"error: cannot read the casting model 'input/block\.step', so the solid "
            rf"'cad/block\.step' made from it may be incomplete: {_REASON}; nothing was written; "
            r"export the model again from CAD and make a new project from it\n",
            captured.err,
        )
        assert output.exists() == bool(force)

    assert output.read_bytes() == b"keep me"
    names = sorted(path.name for path in tmp_path.iterdir())
    assert names == ["block.mrcast", "block.step", "out.step"]


def test_a_solid_that_was_not_made_from_the_model_is_exported(tmp_path: Path) -> None:
    project = _old_project(tmp_path)
    loaded = load_project(project)
    files = add_cad_solid(loaded.files, "cad/other.step", BRepPrimAPI_MakeBox(*BOX_M).Shape())
    save_project(loaded.project, project, files, provenance=loaded.provenance)
    output = tmp_path / "out.step"
    arguments = ["export-step", str(project), "-o", str(output), "--solid"]

    assert main([*arguments, "block.step"]) == 1
    assert not output.exists()
    assert main([*arguments, "other.step"]) == 0
    assert volume_m3(read_step(output)) == pytest.approx(BOX_VOLUME_M3, rel=VOLUME_RTOL)


def test_the_error_keeps_the_type_of_the_read_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = _import(_box_model(tmp_path))

    def fail(*_args: object, **_kwargs: object) -> object:
        raise StepReadTimeoutError("too slow")

    monkeypatch.setattr(step_export, "shape_from_step_bytes", fail)
    with pytest.raises(StepReadTimeoutError, match="may be incomplete: too slow; ") as caught:
        step_export.export_project_solid(project, tmp_path / "out.step")
    assert isinstance(caught.value, StepError)


def test_a_model_without_a_length_unit_imported_with_a_unit_is_exported(tmp_path: Path) -> None:
    model = _box_model(tmp_path)
    # Without LENGTH_UNIT() the entity is no length unit: the file declares none.
    declared = "( LENGTH_UNIT() NAMED_UNIT(*) SI_UNIT(.MILLI.,.METRE.) )"
    text = model.read_text(encoding="latin-1")
    assert text.count(declared) == 1
    undeclared = text.replace(declared, "( NAMED_UNIT(*) SI_UNIT(.MILLI.,.METRE.) )")
    model.write_text(undeclared, encoding="latin-1", newline="")
    project = tmp_path / "cm.mrcast"
    assert main(["import", str(model), "--unit", "cm", "-o", str(project)]) == 0
    output = tmp_path / "out.step"

    assert main(["export-step", str(project), "-o", str(output)]) == 0

    # Read in centimeters, so 10 times as large in each direction as in millimeters.
    expected_m3 = BOX_VOLUME_M3 * 10**3
    assert volume_m3(read_step(output)) == pytest.approx(expected_m3, rel=VOLUME_RTOL)


def test_the_unit_of_the_import_is_used_to_read_the_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = tmp_path / "block.mrcast"
    model = _box_model(tmp_path)
    assert main(["import", str(model), "-o", str(project)]) == 0
    calls: list[dict[str, object]] = []

    def record(content: bytes, **kwargs: Any) -> Any:
        calls.append(kwargs)
        return shape_from_step_bytes(content, **kwargs)

    monkeypatch.setattr(step_export, "shape_from_step_bytes", record)

    assert main(["export-step", str(project), "-o", str(tmp_path / "out.step")]) == 0

    assert calls == [{"assumed_unit": "mm", "source": "input/block.step"}]
