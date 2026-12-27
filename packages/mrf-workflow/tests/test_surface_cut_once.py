"""An analysis cuts the surface where bodies meet once, not in each of its steps (issue #2601)."""

import importlib

import numpy as np
import pytest
import trimesh

from mrfoundry.geometry import SurfaceMesh
from mrfoundry.workflow import analyze_casting_model
from mrfoundry.workflow.hot_spots import analyze_hot_spots

material_surface_module = importlib.import_module("mrfoundry.geometry.material_surface")


def test_the_analysis_and_the_zones_cut_the_surface_once(monkeypatch: pytest.MonkeyPatch) -> None:
    parts = [
        trimesh.creation.box(bounds=[(0.0, 0.0, 0.0), (0.1, 0.1, 0.04)]),
        trimesh.creation.box(bounds=[(0.03, 0.03, 0.02), (0.07, 0.07, 0.09)]),
    ]
    mesh = SurfaceMesh.from_arrays(
        np.concatenate([part.vertices for part in parts]),
        np.concatenate([part.faces + 8 * k for k, part in enumerate(parts)]),
        merge_vertices=False,
    )
    calls = []
    cut = material_surface_module._cut_surface

    def counted(*args: object) -> object:
        calls.append(args)
        return cut(*args)

    monkeypatch.setattr(material_surface_module, "_cut_surface", counted)
    analysis = analyze_casting_model(mesh, 0.005)
    zones = analyze_hot_spots(analysis, mesh)
    assert len(calls) == 1
    area_m2 = sum(zone.cooling_area_m2 for zone in zones.moduli)
    assert analysis.modulus.cooling_area_m2 == pytest.approx(0.036 + 4 * 0.04 * 0.05, rel=1e-9)
    assert area_m2 == pytest.approx(analysis.modulus.cooling_area_m2, rel=1e-9)
