"""The riser test solids of ``tools/step_interop_freecad.py`` come from ``RiserSpec`` v1 records.

No FreeCAD needed: these tests build the models with OCP (``mrf-cad``) only. Dimensions are test
values without a source, not engineering values.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

import mrfoundry.cad.risers as cad_risers
from mrfoundry.cad import STEP_VERIFY_RTOL, shape_signature
from mrfoundry.core.risers import RiserNeck, RiserSpec

TOOL = Path(__file__).resolve().parents[1] / "step_interop_freecad.py"

MODEL_NAMES = {
    "box_with_cylinder",
    "t0_l_junction",
    "t0_cylinder",
    "t0_sphere",
    "casting_with_riser",
    "casting_with_two_risers",
    "riser_solids",
    "t1_placeholder",
    "t4_placeholder",
}


@pytest.fixture(scope="module")
def tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("step_interop_freecad", TOOL)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault(spec.name, module)
    spec.loader.exec_module(module)
    return sys.modules[spec.name]


@pytest.fixture(scope="module")
def models(tool: ModuleType) -> dict[str, Any]:
    return dict(tool._models())


def _measure(shape: Any) -> dict[str, Any]:
    sig = shape_signature(shape)
    return {"solids": sig.solids, "faces": sig.faces, "volume_m3": sig.volume_m3}


def test_riser_specs_are_one_riser_with_a_neck_and_one_without(tool: ModuleType) -> None:
    specs = tool.riser_specs()
    assert all(isinstance(spec, RiserSpec) and spec.spec_version == 1 for spec in specs)
    assert [spec.id for spec in specs] == ["with_neck", "without_neck"]
    with_neck, without_neck = specs
    assert with_neck.dimensions.body_d_m == 0.06
    assert with_neck.dimensions.body_h_m == 0.09
    assert with_neck.dimensions.neck == RiserNeck(d_m=0.04, h_m=0.015)
    assert with_neck.placement.base_m == (0.05, 0.075, 0.1)
    assert without_neck.dimensions.body_d_m == 0.05
    assert without_neck.dimensions.body_h_m == 0.08
    assert without_neck.dimensions.neck is None
    assert without_neck.placement.base_m == (0.15, 0.075, 0.1)
    assert all(spec.placement.axis == (0.0, 0.0, 1.0) for spec in specs)


def test_model_names_are_unchanged(models: dict[str, Any]) -> None:
    assert set(models) == MODEL_NAMES


def test_riser_models_are_built_through_the_riser_spec_functions(
    tool: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []
    build_risers = cad_risers.build_risers
    riser_solids_from_specs = cad_risers.riser_solids_from_specs

    def spy_build_risers(casting: Any, specs: Any) -> Any:
        calls.append("build_risers")
        assert tuple(specs) == tool.riser_specs()
        return build_risers(casting, specs)

    def spy_riser_solids_from_specs(specs: Any) -> Any:
        calls.append("riser_solids_from_specs")
        assert tuple(specs) == tool.riser_specs()
        return riser_solids_from_specs(specs)

    monkeypatch.setattr(cad_risers, "build_risers", spy_build_risers)
    monkeypatch.setattr(cad_risers, "riser_solids_from_specs", spy_riser_solids_from_specs)
    tool._models()
    assert sorted(calls) == ["build_risers", "riser_solids_from_specs"]


def test_casting_with_two_risers_is_one_solid(models: dict[str, Any]) -> None:
    measured = _measure(models["casting_with_two_risers"])
    assert (measured["solids"], measured["faces"]) == (1, 12)


def test_riser_solids_is_two_separate_solids(models: dict[str, Any]) -> None:
    measured = _measure(models["riser_solids"])
    assert (measured["solids"], measured["faces"]) == (2, 8)


def test_riser_spec_solids_match_the_direct_geometry_path(
    tool: ModuleType, models: dict[str, Any]
) -> None:
    """The spec path gives the same solids as the earlier ``CylinderRiserGeometry`` path, so the
    results of earlier FreeCAD runs stay comparable."""
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox

    up = (0.0, 0.0, 1.0)
    direct = (
        cad_risers.CylinderRiserGeometry(0.06, 0.09, 0.04, 0.015, (0.05, 0.075, 0.1), up),
        cad_risers.CylinderRiserGeometry(0.05, 0.08, 0.03, 0.0, (0.15, 0.075, 0.1), up),
    )
    casting = BRepPrimAPI_MakeBox(0.2, 0.15, 0.1).Shape()
    reference = {
        "casting_with_two_risers": cad_risers.casting_with_risers(casting, direct),
        "riser_solids": cad_risers.riser_solids(direct),
    }
    for name, shape in reference.items():
        problems = tool.compare_measurement(
            _measure(models[name]), _measure(shape), STEP_VERIFY_RTOL
        )
        assert problems == [], name
