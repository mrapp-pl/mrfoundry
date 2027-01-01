"""The modulus of overlapping bodies with walls that the grid loses (issues #1070 and #2528)."""

import pytest
from tools import lost_walls_study as study

from mrfoundry.analysis.modulus import MODULUS_UNRESOLVED_WALLS_QUANTITY
from mrfoundry.workflow import analyze_casting_model, analyze_hot_spots

RTOL = 1e-3
"""The volume where bodies overlap is estimated from samples. A numerical tolerance."""


@pytest.mark.parametrize("spacing_m", study.SPACINGS_M)
@pytest.mark.parametrize("name", study.CASTINGS)
def test_overlapping_bodies_have_the_modulus_of_the_one_body(name: str, spacing_m: float) -> None:
    drawn = [study.as_bodies(name), study.as_one_body(name)]
    analyses = [analyze_casting_model(model, spacing_m) for model in drawn]
    for analysis in analyses:
        off = study.errors(name, analysis.modulus)
        assert (off.volume, off.area, off.modulus) == pytest.approx((0.0, 0.0, 0.0), abs=RTOL)

    bodies, one = (
        analyze_hot_spots(analysis, model) for analysis, model in zip(analyses, drawn, strict=True)
    )
    assert [zone.modulus_m for zone in bodies.zones] == pytest.approx(
        [zone.modulus_m for zone in one.zones], rel=2.0 * RTOL
    )
    # Each names a modulus for a riser for the same zones, and nearly the same one.
    named = [
        {
            zone.region: warning.value
            for zone in result.moduli
            for warning in zone.warnings
            if warning.quantity == MODULUS_UNRESOLVED_WALLS_QUANTITY
        }
        for result in (bodies, one)
    ]
    assert named[0] == pytest.approx(named[1], rel=0.01)
    if name == study.BLOCK_AND_RISER:
        assert not named[0]


def test_the_table_has_a_line_for_every_grid(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(study, "CASTINGS", {study.BLOCK_AND_RISER: study.CASTINGS["block, 2 ribs"]})
    monkeypatch.setattr(study, "SPACINGS_M", (0.015,))
    lines = study.table().splitlines()
    assert len(lines) == 4
    assert lines[2].startswith("| block and riser | bodies | 15 | ")
