"""Tests for the PLACEHOLDER T1 and T4 solids (``mrfoundry.cad.placeholder_parts``).

STEP files are generated in ``tmp_path``; no CAD files are committed.
"""

from pathlib import Path

import pytest
from OCP.TopoDS import TopoDS_Solid

from mrfoundry.cad import (
    STEP_VERIFY_RTOL,
    is_closed_solid,
    is_valid,
    read_step,
    volume_m3,
    write_step,
)
from mrfoundry.cad.placeholder_parts import (
    PLACEHOLDER_NAMES,
    make_placeholder_solid,
    t1_placeholder_volume_m3,
    t4_placeholder_volume_m3,
)

EXPECTED_VOLUME = {"t1": t1_placeholder_volume_m3, "t4": t4_placeholder_volume_m3}


def test_every_placeholder_name_has_a_volume_formula() -> None:
    assert sorted(PLACEHOLDER_NAMES) == sorted(EXPECTED_VOLUME)


@pytest.mark.parametrize("name", PLACEHOLDER_NAMES)
def test_placeholder_is_a_valid_closed_solid_with_the_formula_volume(name: str) -> None:
    shape = make_placeholder_solid(name)
    assert isinstance(shape, TopoDS_Solid)
    assert is_valid(shape)
    assert is_closed_solid(shape)
    assert volume_m3(shape) == pytest.approx(EXPECTED_VOLUME[name](), rel=STEP_VERIFY_RTOL)


@pytest.mark.parametrize("name", PLACEHOLDER_NAMES)
def test_step_round_trip_keeps_the_volume(name: str, tmp_path: Path) -> None:
    shape = make_placeholder_solid(name)
    path = tmp_path / f"{name}.step"
    write_step(shape, path, "AP214", verify=True)
    assert volume_m3(read_step(path)) == pytest.approx(volume_m3(shape), rel=STEP_VERIFY_RTOL)


def test_unknown_name_is_rejected() -> None:
    with pytest.raises(ValueError, match="unknown placeholder part"):
        make_placeholder_solid("t9")
