"""The steps of a command find the shells of one surface once, not each for itself (issue #2894)."""

import importlib
import pickle
from pathlib import Path

import numpy as np
import pytest
import trimesh

from mrfoundry.geometry import SurfaceMesh, check_surface_mesh
from mrfoundry.geometry.model_readers import ReaderRegistry, StlReader
from mrfoundry.workflow import analyze_casting_model
from mrfoundry.workflow.hot_spots import analyze_hot_spots
from mrfoundry.workflow.model_import import import_casting_model

shells_module = importlib.import_module("mrfoundry.geometry.shells")


def _boxes(*bounds: tuple[tuple[float, float, float], tuple[float, float, float]]) -> SurfaceMesh:
    parts = [trimesh.creation.box(bounds=box) for box in bounds]
    return SurfaceMesh.from_arrays(
        np.concatenate([part.vertices for part in parts]),
        np.concatenate([part.faces + 8 * k for k, part in enumerate(parts)]),
        merge_vertices=False,
    )


@pytest.fixture
def searched(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """The number of triangles of every surface whose shells are searched."""
    sizes: list[int] = []
    find = shells_module._find_shells

    def counted(mesh: SurfaceMesh) -> object:
        sizes.append(len(mesh.faces))
        return find(mesh)

    monkeypatch.setattr(shells_module, "_find_shells", counted)
    return sizes


@pytest.mark.parametrize("bodies", [1, 2])
def test_the_check_the_analysis_and_the_zones_find_the_shells_once(
    bodies: int, searched: list[int]
) -> None:
    # Two thick ends and a thin middle, so that the zones divide the casting; the second body
    # overlaps the first, so that they are not separate.
    bounds = [((0.0, 0.0, 0.0), (0.2, 0.05, 0.05)), ((0.15, -0.02, -0.02), (0.22, 0.07, 0.07))]
    mesh = _boxes(*bounds[:bodies])
    check_surface_mesh(mesh, source_unit="m")
    zones = analyze_hot_spots(analyze_casting_model(mesh, 0.005), mesh)
    assert zones.moduli
    assert searched == [12 * bodies]


def test_a_command_finds_the_shells_of_the_model_file_once(
    tmp_path: Path, searched: list[int]
) -> None:
    # The import checks the surface and then makes a mesh with the unit and the file in it.
    trimesh.creation.box((200.0, 50.0, 50.0)).export(tmp_path / "bar.stl")
    registry = ReaderRegistry([StlReader()])
    mesh = import_casting_model(tmp_path / "bar.stl", source_unit="mm", registry=registry).mesh
    assert mesh.provenance is not None
    analyze_hot_spots(analyze_casting_model(mesh, 0.005), mesh)
    assert searched == [12]


def test_a_mesh_sent_to_another_process_is_searched_once(searched: list[int]) -> None:
    # As the jobs of the app get theirs.
    mesh = pickle.loads(pickle.dumps(_boxes(((0.0, 0.0, 0.0), (0.2, 0.05, 0.05)))))
    analyze_hot_spots(analyze_casting_model(mesh, 0.005), mesh)
    assert searched == [12]


def test_only_the_parts_of_separate_bodies_are_searched_again(searched: list[int]) -> None:
    # Each separate body is a surface of its own, built where it is needed (BodyPart.surface).
    mesh = _boxes(((0.0, 0.0, 0.0), (0.05, 0.05, 0.05)), ((0.1, 0.0, 0.0), (0.18, 0.08, 0.08)))
    zones = analyze_hot_spots(analyze_casting_model(mesh, 0.005), mesh)
    assert len(zones.moduli) == 2
    assert searched.count(24) == 1
    assert set(searched) == {24, 12}
