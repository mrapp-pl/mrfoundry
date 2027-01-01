"""Tests for ``tools/radial_solidification.py``, the reference of the solver study.

Every material here is fictitious. The checks are hand calculations: fields whose heat balance
can be verified by differentiation, and a body so conductive that it has one temperature.
"""

from __future__ import annotations

import importlib.util
import math
import sys
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

import numpy as np
import pytest

TOOLS = Path(__file__).resolve().parents[1]


def _load_tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "radial_solidification", TOOLS / "radial_solidification.py"
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault(spec.name, module)
    spec.loader.exec_module(module)
    return sys.modules[spec.name]


tool = _load_tool()


def medium(density: float = 1000.0, conductivity: float = 10.0, **extra: Any) -> Any:
    """Constant properties from 200 to 1300 K, c_p = 100 J/(kg*K)."""
    ends = (200.0, 1300.0)
    return tool.Medium(density, ends, (100.0,) * 2, (conductivity,) * 2, **extra)


def test_shares_no_code_with_the_solver() -> None:
    source = (TOOLS / "radial_solidification.py").read_text(encoding="utf-8")
    lines = [line.strip() for line in source.splitlines()]
    imports = [line for line in lines if line.startswith(("import ", "from "))]
    assert imports
    assert not [line for line in imports if "mrfoundry" in line]


def test_enthalpy_table_by_hand() -> None:
    metal = tool.Medium(
        1000.0,
        (200.0, 700.0, 1300.0),
        (100.0, 200.0, 200.0),
        (10.0,) * 3,
        latent_heat_j_per_kg=50e3,
        solidus_k=800.0,
        liquidus_k=900.0,
    )
    at, enthalpy = metal.enthalpy_table()
    # 500 K at a mean of 150, then 200 J/(kg*K); half of the latent heat at 850 K.
    by_hand = {700.0: 75e3, 800.0: 95e3, 850.0: 105e3 + 25e3, 900.0: 115e3 + 50e3, 1000.0: 185e3}
    for temperature, per_kg in by_hand.items():
        assert np.interp(temperature, at, enthalpy) == pytest.approx(1000.0 * per_kg, rel=1e-6)


@pytest.mark.parametrize("shape", ["plate", "cylinder", "sphere"])
def test_heat_balance_of_a_known_field(shape: str) -> None:
    """cos(q r), J0(q r) and sin(q r)/(q r) satisfy ``k * laplacian(T) = -k * q**2 * T``."""
    from scipy.special import j0

    q = 40.0
    fields: dict[str, Callable[[Any], Any]] = {
        "plate": lambda r: np.cos(q * r),
        "cylinder": lambda r: j0(q * r),
        "sphere": lambda r: np.sinc(q * r / np.pi),
    }
    errors = []
    for cells in (50, 100):
        case = tool.RadialCase(shape, 0.02, 0.02, math.inf, 1000.0, 300.0)
        edges = (
            tool.graded_edges_m(0.02, 0.0, cells, 3.0)[::-1],
            tool.graded_edges_m(0.02, 0.04, cells, 3.0),
        )
        shells = tool._Shells(case, medium(), medium(), *edges)
        wave = 100.0 * fields[shape](shells.centers_m)
        rate = shells.rate(0.0, 1e5 * (700.0 + wave - 200.0))
        inner = slice(1, -1)  # heat passes the outer end of this field, but not of the program
        share = ((rate + 10.0 * q**2 * wave) / (10.0 * q**2 * 100.0))[inner]
        weights = shells.volume_factors[inner]
        errors.append(math.sqrt(float(np.average(share**2, weights=weights))))
    # The mean over the volume; at the innermost shells alone it stays, over a volume that vanishes.
    assert errors[0] < 1e-3
    assert errors[1] < errors[0] / 2.5


@pytest.mark.parametrize(("shape", "exponent"), [("plate", 0), ("cylinder", 1), ("sphere", 2)])
def test_freezing_of_a_body_of_one_temperature(shape: str, exponent: int) -> None:
    """Very conductive metal in a mold that stays cold: the time has a closed form."""
    half_m, h = 0.02, 200.0
    metal = medium(conductivity=1e4, latent_heat_j_per_kg=50e3, solidus_k=800.0, liquidus_k=900.0)
    # So heavy that it warms by about 0.1 K. With 1e10 kg/m3 the rounding of the heat stored in it
    # is as large as the limit of the heat error below.
    mold = medium(density=1e7, conductivity=1e4)
    case = tool.RadialCase(shape, half_m, 0.02, h, 1000.0, 300.0)
    solution = tool.solve(
        case,
        metal,
        mold,
        tool.uniform_edges_m(0.0, half_m, 20),
        tool.uniform_edges_m(half_m, half_m + 0.02, 20),
        end_time_s=1e4,
        probes_m=(0.0, 0.03),
        output_times_s=(0.2, 1e3),
    )
    # The metal is not quite of one temperature: h * half_m / (2 * k) = 2e-4 of the difference.
    # rho * V / (h * A) * (c * ln + (c + L / range) * ln) with V / A = half_m / (exponent + 1)
    lead = 1000.0 * half_m / ((exponent + 1) * h)
    liquid = 100.0 * math.log(700.0 / 600.0)
    freezing = (100.0 + 50e3 / 100.0) * math.log(600.0 / 500.0)
    assert solution.solidification_time_s == pytest.approx(lead * (liquid + freezing), rel=5e-4)
    assert abs(solution.heat_error) < 1e-9
    # The second output time lies after the end and is left out.
    assert solution.time_s.tolist() == [0.2]
    cooled = 300.0 + 700.0 * math.exp(-0.2 / (100.0 * lead))
    assert solution.temperature_k[0] == pytest.approx([cooled, 300.0], rel=1e-4)


def test_refuses_edges_that_do_not_fit_and_metal_that_stays_liquid() -> None:
    metal = medium(latent_heat_j_per_kg=50e3, solidus_k=800.0, liquidus_k=900.0)
    case = tool.RadialCase("plate", 0.02, 0.02, 200.0, 1000.0, 300.0)
    edges = tool.uniform_edges_m(0.0, 0.02, 4), tool.uniform_edges_m(0.02, 0.04, 4)
    with pytest.raises(ValueError, match="do not fit"):
        tool.solve(case, metal, medium(), edges[0], edges[0], end_time_s=1.0)
    with pytest.raises(ValueError, match="not solid"):
        tool.solve(case, metal, medium(), *edges, end_time_s=1.0)
