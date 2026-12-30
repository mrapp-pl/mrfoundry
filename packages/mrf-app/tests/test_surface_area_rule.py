"""The window and the assistant withhold the surface area of the same models.

The rule is written twice: in ``mrfoundry.app.mesh_numbers`` and ``mrfoundry.app.touching_faces``
for the window and ``mrf info``, and in ``mrfoundry.geometry.surface_area`` and
``mrfoundry.geometry.touching_faces`` for the assistant, which cannot import ``mrf-app``. These
tests fail when the two differ. They can go when ``mrf-app`` uses the rule of ``mrf-geometry``.
"""

import ast
import dataclasses
import importlib
import inspect
import sys
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import trimesh

from mrfoundry.app import touching_faces as app_search
from mrfoundry.app.mesh_numbers import MeshNumbers
from mrfoundry.app.model_readers import build_reader_registry
from mrfoundry.geometry import SurfaceMesh, check_surface_mesh
from mrfoundry.geometry import touching_faces as geometry_search
from mrfoundry.geometry.surface_area import SurfaceAreaProblem, surface_area_problem
from mrfoundry.workflow import ImportResult, import_casting_model

_TESTS_DIRECTORY = str(Path(__file__).resolve().parent)
if _TESTS_DIRECTORY not in sys.path:
    sys.path.append(_TESTS_DIRECTORY)
models = importlib.import_module("self_crossing_models")

_WITHHELD = {SurfaceAreaProblem.BODIES_OVERLAP, SurfaceAreaProblem.BODIES_TOUCH}


def _box(low_mm: tuple[float, ...], high_mm: tuple[float, ...]) -> Any:
    return trimesh.creation.box(bounds=[low_mm, high_mm])


def _import(tmp_path: Path, *parts: Any, turned: slice = slice(0)) -> ImportResult:
    """The parts as one STL file, with the ``turned`` triangles facing the wrong way."""
    joined = trimesh.util.concatenate(list(parts))
    assert isinstance(joined, trimesh.Trimesh)
    faces = np.array(joined.faces)
    faces[turned] = faces[turned, ::-1]
    path = tmp_path / "model.stl"
    trimesh.Trimesh(joined.vertices, faces, process=False).export(path, file_type="stl")
    return import_casting_model(path, "mm", registry=build_reader_registry())


def _compared(result: ImportResult) -> SurfaceAreaProblem | None:
    """The answer of ``mrf-geometry``, after a check that ``mrf-app`` says the same."""
    numbers = MeshNumbers.of(result)
    problem = surface_area_problem(result.mesh, result.warnings)
    assert (numbers.area_m2 is None) is (problem is not None)
    assert numbers.touching_check_stopped is (problem is SurfaceAreaProblem.NOT_CHECKED)
    assert numbers.runs_through_itself is (problem is SurfaceAreaProblem.RUNS_THROUGH_ITSELF)
    return problem


_BLOCK = _box((0, 0, 0), (120, 80, 40))
_ON_TOP = _box((30, 10, 40), (90, 70, 120))
_FROM_THE_BOTTOM = _box((30, 10, 0), (90, 70, 120))
_BESIDE = _box((125, 10, 0), (185, 70, 80))
_VOID = _box((40, 30, 10), (80, 50, 30))
_VOID.invert()
_SECOND_VOID = _box((80, 30, 10), (100, 50, 30))
_SECOND_VOID.invert()
_FAR = _box((200, 0, 0), (260, 60, 60))
_HALF_MM_AWAY = _box((120.5, 10, 0), (180, 70, 80))


@pytest.mark.parametrize(
    ("parts", "turned", "problem"),
    [
        ((_BLOCK,), slice(0), None),
        ((_BLOCK, _VOID), slice(0), None),
        ((_BLOCK, _BESIDE), slice(0), None),
        ((_BLOCK, _ON_TOP), slice(0), SurfaceAreaProblem.BODIES_TOUCH),
        ((_BLOCK, _FROM_THE_BOTTOM), slice(0), SurfaceAreaProblem.BODIES_OVERLAP),
        ((models.square_bar(models.LOOP_MM),), slice(0), SurfaceAreaProblem.RUNS_THROUGH_ITSELF),
        ((_BLOCK,), slice(6), None),
        ((_BLOCK, _BESIDE), slice(6), None),
        ((_BLOCK, _BESIDE), slice(12), None),
        ((_BLOCK, _ON_TOP), slice(6), SurfaceAreaProblem.NOT_CHECKED),
        ((_BLOCK, _ON_TOP), slice(12), SurfaceAreaProblem.NOT_CHECKED),
        ((_BLOCK, _VOID, _FAR), slice(24, 36), SurfaceAreaProblem.NOT_CHECKED),
        ((_BLOCK, _HALF_MM_AWAY), slice(12), None),
        ((_BLOCK, _VOID, _SECOND_VOID), slice(0), SurfaceAreaProblem.BODIES_TOUCH),
        # The import takes the reversed void for a body in the block.
        ((_BLOCK, _VOID, _BESIDE), slice(24), SurfaceAreaProblem.BODIES_OVERLAP),
    ],
    ids=[
        "one body",
        "hollow",
        "apart",
        "touching",
        "overlapping",
        "through itself",
        "half turned",
        "apart, half of one turned",
        "apart, one inside out",
        "touching, half of one turned",
        "touching, one inside out",
        "hollow, beside one inside out",
        "half a millimeter apart, one inside out",
        "voids that touch",
        "hollow and inside out, beside another",
    ],
)
def test_both_rules_give_the_same_answer(
    tmp_path: Path, parts: tuple[Any, ...], turned: slice, problem: SurfaceAreaProblem | None
) -> None:
    assert _compared(_import(tmp_path, *parts, turned=turned)) is problem


def test_both_rules_agree_for_an_open_surface(tmp_path: Path) -> None:
    joined = trimesh.util.concatenate([_BLOCK, _ON_TOP])
    assert isinstance(joined, trimesh.Trimesh)
    result = _import(tmp_path, trimesh.Trimesh(joined.vertices, joined.faces[1:], process=False))
    assert not result.mesh.is_watertight
    assert _compared(result) is None


def test_both_rules_agree_for_boxes_at_random_places(tmp_path: Path) -> None:
    """Three boxes with corners on a coarse grid touch, overlap and lie apart about equally often.

    Every fourth model has some triangles turned. Turned models are not read from a file, because
    the import would turn single triangles back.
    """
    rng = np.random.default_rng(3234)
    any_result = _import(tmp_path, _BLOCK)
    found = []
    for number in range(120):
        low = rng.integers(0, 6, (3, 3)) * 10.0
        high = low + rng.integers(1, 3, (3, 3)) * 10.0
        parts = [_box(tuple(a), tuple(b)) for a, b in zip(low, high, strict=True)]
        joined = trimesh.util.concatenate(parts)
        assert isinstance(joined, trimesh.Trimesh)
        faces = np.array(joined.faces)
        if number % 4 == 3:
            count = 12 if number % 8 == 3 else 6
            faces[:count] = faces[:count, ::-1]
        mesh = SurfaceMesh.from_arrays(joined.vertices * 1e-3, faces, merge_vertices=False)
        found.append(
            _compared(
                dataclasses.replace(
                    any_result,
                    mesh=mesh,
                    warnings=tuple(check_surface_mesh(mesh, source_unit="mm")),
                )
            )
        )
    counts = {problem: found.count(problem) for problem in set(found)}
    assert set(counts) == {None, *_WITHHELD, SurfaceAreaProblem.NOT_CHECKED}
    assert min(counts.values()) >= 5, counts


def test_both_searches_have_the_same_limits_and_tolerances() -> None:
    def constants(module: Any) -> dict[str, object]:
        return {
            name: value
            for name, value in vars(module).items()
            if name.strip("_").isupper() and isinstance(value, int | float)
        }

    assert len(constants(app_search)) >= 7
    assert constants(app_search) == constants(geometry_search)


def _code(function: Any) -> str:
    """The code of a function or class without docstrings, comments and local imports."""
    (tree,) = ast.parse(inspect.getsource(function)).body
    assert isinstance(tree, ast.FunctionDef | ast.ClassDef)
    tree.name = tree.name.lstrip("_")
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef | ast.ClassDef):
            node.body = [
                line
                for line in node.body
                if not isinstance(line, ast.ImportFrom)
                and not (isinstance(line, ast.Expr) and isinstance(line.value, ast.Constant))
            ]
    return ast.unparse(tree)


@pytest.mark.parametrize(
    "name",
    [
        "check_touching_faces",
        "_ranges",
        "_Outlines",
        "_find_overlap",
        "_kind_counts",
        "_any_pair_in_regions",
        "_bodies_may_meet",
    ],
)
def test_both_searches_have_the_same_code(name: str) -> None:
    """Few models tell apart two searches that differ in a tolerance or a rounding, so the code
    is compared. After a change of one of them: change the other one too, or let ``mrf-app`` import
    the functions of ``mrfoundry.geometry.touching_faces``."""
    in_geometry = "bodies_may_meet" if name == "_bodies_may_meet" else name
    assert _code(getattr(app_search, name)) == _code(getattr(geometry_search, in_geometry))
