"""Tests for ``tools/measure_hot_spot_threshold.py`` (issue #1069): the rule and small runs."""

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

import numpy as np
import pytest

from mrfoundry.analysis.edt_field import DistanceReference

TOOL = Path(__file__).resolve().parents[1] / "measure_hot_spot_threshold.py"


@pytest.fixture(scope="module")
def tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("measure_hot_spot_threshold", TOOL)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # the dataclasses look their module up
    spec.loader.exec_module(module)
    return module


def test_the_rule(tool: ModuleType) -> None:
    record = {"real": ["highest", 0.45], "spurious": [0.3]}
    assert tool.judge(record, 0.4, 0.5) == tool.Verdict(2, 0, 0, True)
    assert tool.judge(record, 0.5, 0.85) == tool.Verdict(1, 1, 0, True)
    assert tool.judge(record, 1.0, 0.5) == tool.Verdict(1, 1, 0, False)
    assert tool.judge(record, 0.2, 0.5) == tool.Verdict(3, 0, 1, False)


def test_the_solids_have_the_hot_spots_they_claim(tool: ModuleType) -> None:
    """The true radii and prominences against the field of the analysis on a fine grid.

    A voxel center lies at most half a voxel diagonal from any point, so the largest value is
    below the radius by at most that much, and a prominence is off by at most that much.
    """
    edge = tool.WALL_M / 12
    half_diagonal = 0.5 * edge * np.sqrt(3)
    for name, solid in {**tool.solids(), "neck": tool.neck_pair(0.2)}.items():
        low = solid.vertices_m.min(axis=0)
        field = tool._field(solid.vertices_m, solid.faces, np.full(3, edge), low)
        radius = max(truth.radius_m for truth in solid.truths)
        largest = float(field.values_m.max())
        assert radius - half_diagonal <= largest <= radius * 1.004, name  # facets: 0.3 %
        record = tool.measure(solid, np.eye(3), np.full(3, edge), np.zeros(3), bare=False)
        assert record["reference"] == DistanceReference.SURFACE.value
        assert record["real"].count("highest") == 1, name
        found = [p * 2 * half_diagonal for p in record["real"] if p != "highest"]
        true = [t.prominence_m for t in solid.truths if t.prominence_m is not None]
        if name == "neck":  # two equal cubes: both have a prominence, one of them is the highest
            true = [0.2 * tool.WALL_M]
        assert len(found) == len(true), name
        np.testing.assert_allclose(found, true, rtol=0, atol=half_diagonal, err_msg=name)


def test_the_two_distance_fields_agree(tool: ModuleType) -> None:
    signs = np.array([(a, b, c) for a in (-1, 1) for b in (-1, 1) for c in (-1, 1)])
    size = np.array([0.02, 0.012, 0.006])
    spacing = np.array([0.001, 0.0008, 0.0011])
    own = tool.convex_field(signs * size / 2, spacing, np.array([0.0002, 0.0001, 0.0]))
    box = tool.t0.boxes_union_mesh(((tuple(-size / 2), tuple(size / 2)),))
    plane = np.array([0.0002, 0.0001, 0.0]) + spacing / 2
    other = tool._field(np.asarray(box.vertices), box.faces, spacing, plane)
    a, b = own.values_m[own.grid.mask], other.values_m[other.grid.mask]
    assert a.size == b.size
    np.testing.assert_allclose(np.sort(a), np.sort(b), rtol=1e-5)


def test_run_and_report(
    tool: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    necks, cases = tmp_path / "necks.jsonl", tmp_path / "cases.jsonl"
    assert tool.main(["run", "necks", "--part", "500/528", "--out", str(necks)]) == 0
    assert tool.main(["run", "cases", "--part", "1/3", "--out", str(cases)]) == 0
    (case,) = [json.loads(line) for line in cases.read_text("utf-8").splitlines()]
    assert case["worst"] == pytest.approx(0.407, abs=0.002)
    assert (case["hot spots"], case["warned"]) == (1, False)
    capsys.readouterr()
    assert tool.main(["report", str(necks), str(cases)]) == 0
    assert "necks 0.5, 0.85: " in capsys.readouterr().out


def test_a_bad_part_is_refused(tool: ModuleType, tmp_path: Path) -> None:
    with pytest.raises(SystemExit):
        tool.main(["run", "cases", "--part", "4/3", "--out", str(tmp_path / "x")])
