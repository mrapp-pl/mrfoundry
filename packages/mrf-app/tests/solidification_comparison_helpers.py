"""Invented runs for the tests of the comparison of two results files.

Every value is FICTITIOUS (``fictitious_solidification.py``). A separate module, so that the tests
of the rows, of the window and of the main window share it.
"""

import dataclasses
import hashlib
import importlib
import json
import shutil
import sys
from pathlib import Path
from typing import Any

import h5py
import numpy as np
import trimesh

from mrfoundry.app.cli_profile import public_layer
from mrfoundry.app.model_readers import build_reader_registry
from mrfoundry.core.profile import ProfileResolver, load_profile
from mrfoundry.solid import (
    RunSettings,
    load_solidification_result,
    save_solidification_result,
)
from mrfoundry.workflow import (
    BodyRole,
    MoldAssemblyBody,
    SolidificationInputs,
    SolidificationRun,
    SourcedValue,
    run_solidification,
    save_solidification_run,
)

_TESTS_DIRECTORY = str(Path(__file__).resolve().parent)
if _TESTS_DIRECTORY not in sys.path:
    sys.path.append(_TESTS_DIRECTORY)
fake = importlib.import_module("fictitious_solidification")

POUR_K = 1000.0
_BOXES_MM = {
    "block": ((0, 0, 0), (40, 30, 20)),
    "longer block": ((0, 0, 0), (45, 30, 20)),
    "riser": ((0, 0, 20), (15, 15, 35)),
}


def make_run(
    folder: Path,
    *,
    casting: str = "block",
    riser: bool = True,
    pour_k: float = POUR_K,
    end_time_s: float = 1000.0,
    spacing_m: float = 0.005,
    stop: bool = False,
) -> SolidificationRun:
    """A block, with a riser of 15 mm on one corner if asked for."""
    folder.mkdir(parents=True, exist_ok=True)
    registry = build_reader_registry()
    meshes = {}
    for name in (casting, "riser"):
        path = folder / f"{name}.stl"
        trimesh.creation.box(bounds=_BOXES_MM[name]).export(path)
        meshes[name] = registry.read(path, "mm").mesh
    layer = public_layer()
    assert layer is not None
    profile = load_profile(
        fake.write_profile(folder / "profile"), public_materials_dir=layer.materials_dir
    )
    return run_solidification(
        meshes[casting],
        SolidificationInputs(
            settings=RunSettings(end_time_s=end_time_s, stop_when_solid=True),
            alloy_id=fake.ALLOY,
            sand_material=fake.SAND,
            pour_temperature_k=SourcedValue(pour_k, ()),
            mold_temperature_k=SourcedValue(300.0, ()),
            sand_thickness_m=0.02,
            spacing_m=spacing_m,
            bodies=(MoldAssemblyBody("top", BodyRole.RISER, meshes["riser"]),) if riser else (),
        ),
        resolver=ProfileResolver(profile),
        stop_requested=(lambda: True) if stop else None,
    )


def make_files(folder: Path) -> dict[str, Path]:
    """The files of the tests by name; no test changes one."""
    runs: dict[str, dict[str, Any]] = {
        "base": {},
        "no riser, hotter": {"riser": False, "pour_k": POUR_K + 50.0},
        "other casting": {"casting": "longer block"},
        "coarse": {"spacing_m": 0.0075},
        "unfinished": {"end_time_s": 2.0},
        "stopped": {"stop": True},
    }
    files = {}
    for number, (name, changes) in enumerate(runs.items()):
        files[name] = folder / f"{name}.h5"
        save_solidification_run(make_run(folder / f"run {number}", **changes), files[name])
    files["version 2"] = second_version(files["base"], folder / "version 2.h5")
    files["version 3"] = third_version(files["base"], folder / "version 3.h5")
    files["no record"] = folder / "no record.h5"
    result = load_solidification_result(files["base"])
    save_solidification_result(
        dataclasses.replace(result, workflow_provenance=None), files["no record"]
    )
    return files


def second_version(source: Path, target: Path) -> Path:
    """``source`` as format version 2 has it: without the record of the workflow."""
    result = dataclasses.replace(load_solidification_result(source), workflow_provenance=None)
    save_solidification_result(result, target)
    with h5py.File(target, "r+") as file:
        file.attrs.modify("format_version", np.int64(2))
    return target


def third_version(source: Path, target: Path) -> Path:
    """``source`` as format version 3 has it: the record of the workflow has no ``bodies``."""
    shutil.copyfile(source, target)
    with h5py.File(target, "r+") as file:
        document = json.loads(file["workflow_provenance_json"][()])
        del document["bodies"]
        data = json.dumps(document).encode()
        del file["workflow_provenance_json"]
        file["workflow_provenance_json"] = np.bytes_(data)
        file["workflow_provenance_json"].attrs["sha256"] = np.bytes_(
            hashlib.sha256(data).hexdigest()
        )
        file.attrs.modify("format_version", np.int64(3))
    return target
