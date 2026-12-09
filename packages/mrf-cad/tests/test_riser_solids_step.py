"""Reproducibility of a ``riser_solids`` compound: rebuild and STEP round trip (M1).

Same checks as ``test_reproducibility.py`` (solid, shell, face, edge and vertex counts,
volume and area), for a compound of several separate risers, as built for projects
without a B-rep casting.
"""

from pathlib import Path

import pytest
from OCP.TopoDS import TopoDS_Shape

from mrfoundry.cad import ShapeSignature, StepSchema, read_step, shape_signature, write_step
from mrfoundry.cad.risers import CylinderRiserGeometry, riser_solids

# Same tolerances as test_reproducibility.py.
REL_TOL = 1e-3
REBUILD_REL_TOL = 1e-9

UP = (0.0, 0.0, 1.0)
# Three separate risers: two upright (one with a neck, one without) and one lying along +x,
# so that the compound also holds a riser whose axis is not the z axis. The signature does
# not depend on position or orientation, so these tests do not check placement.
RISERS = (
    CylinderRiserGeometry(0.06, 0.09, 0.04, 0.015, (0.05, 0.075, 0.1), UP),
    CylinderRiserGeometry(0.05, 0.08, 0.03, 0.0, (0.15, 0.075, 0.1), UP),
    CylinderRiserGeometry(0.04, 0.06, 0.03, 0.01, (0.3, 0.075, 0.05), (1.0, 0.0, 0.0)),
)


def _riser_solids() -> TopoDS_Shape:
    return riser_solids(RISERS)


def _counts(signature: ShapeSignature) -> tuple[int, int, int, int, int]:
    return (
        signature.solids,
        signature.shells,
        signature.faces,
        signature.edges,
        signature.vertices,
    )


def test_compound_holds_one_solid_per_riser() -> None:
    """Guard for the tests below: they compare a multi-solid compound, not one solid."""
    signature = shape_signature(_riser_solids())

    assert signature.solids == len(RISERS)
    assert signature.shells == len(RISERS)


def test_building_twice_gives_same_signature() -> None:
    first = shape_signature(_riser_solids())
    second = shape_signature(_riser_solids())

    assert _counts(first) == _counts(second)
    assert second.volume_m3 == pytest.approx(first.volume_m3, rel=REBUILD_REL_TOL)
    assert second.area_m2 == pytest.approx(first.area_m2, rel=REBUILD_REL_TOL)


@pytest.mark.parametrize("schema", ["AP214", "AP242"])
def test_step_round_trip_preserves_signature(schema: StepSchema, tmp_path: Path) -> None:
    original = shape_signature(_riser_solids())
    path = tmp_path / "riser_solids.step"

    write_step(_riser_solids(), path, schema)
    restored = shape_signature(read_step(path))

    assert _counts(restored) == _counts(original)
    assert restored.volume_m3 == pytest.approx(original.volume_m3, rel=REL_TOL)
    assert restored.area_m2 == pytest.approx(original.area_m2, rel=REL_TOL)
