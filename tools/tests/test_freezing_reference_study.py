"""Tests of the study of the freezing reference."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import numpy as np
import pytest

PATH = Path(__file__).parents[1] / "freezing_reference_study.py"
SPEC = importlib.util.spec_from_file_location("freezing_reference_study", PATH)
assert SPEC is not None
assert SPEC.loader is not None
study = importlib.util.module_from_spec(SPEC)
sys.modules["freezing_reference_study"] = study
SPEC.loader.exec_module(study)


@pytest.mark.parametrize("face_k", [300.0, None])
@pytest.mark.parametrize("range_k", [100.0, 10.0, 1.0])
def test_the_exact_profile_keeps_the_heat(range_k: float, face_k: float | None) -> None:
    case = study.Straight(range_k, start_k=1050.0, face_k=face_k)
    eta = np.linspace(0.0, 0.4, 400_001)
    at_k = case.at_k(eta)
    assert at_k[0] == pytest.approx(case.face_k)
    assert at_k[-1] == pytest.approx(1050.0)
    assert case.at_k(np.array([case.solidus_eta]))[0] == pytest.approx(900.0)
    points_k = [case.face_k, 900.0, 900.0 + range_k, 1050.0]
    c = 1e5
    gains = [c * (900.0 - case.face_k), c * range_k + 3e7, c * (150.0 - range_k)]
    enthalpy = np.cumsum([0.0, *gains])
    lost = np.trapezoid(enthalpy[-1] - np.interp(at_k, points_k, enthalpy), eta)
    # Two times the flux: what flows out through the face until t = 1 s.
    flux = 30.0 * (at_k[1] - at_k[0]) / eta[1]
    assert lost == pytest.approx(2.0 * flux, rel=1e-4)
    if face_k is None:
        assert flux == pytest.approx(np.sqrt(8.0 * c / np.pi) * (case.face_k - 300.0), rel=1e-4)


def test_the_errors_of_a_short_run() -> None:
    case = study.Straight(100.0, start_k=1050.0, face_k=300.0)
    rows = study.Errors(case, study.run(case, 20)).rows("100 K", 20)
    assert len(rows) == 3
    assert rows[0].startswith("| 100 K | solidus time | +2.9 | +0.98 | 1.5")


def test_a_short_run_of_the_smooth_alloy() -> None:
    case = study.Smooth()
    error = study.Errors(case, study.run(case, 12)).of["solidus time"]
    assert np.max(np.abs(error[8:12])) < 0.002


def test_the_exact_niyama_value_follows_from_the_profile() -> None:
    case = study.Straight(100.0, start_k=1050.0, face_k=300.0)
    # At t = 1 s: G = T'(eta) and R = T'(eta) * eta / 2, here where the metal has 950 K.
    eta = np.linspace(case.solidus_eta, case.liquidus_eta, 100_001)
    at_k = case.at_k(eta)
    middle = int(np.searchsorted(at_k, 950.0))
    slope = (at_k[middle + 1] - at_k[middle - 1]) / (eta[middle + 1] - eta[middle - 1])
    expected = slope / np.sqrt(slope * eta[middle] / 2.0)
    assert case.niyama(950.0) == pytest.approx(expected, rel=1e-4)


def test_an_unknown_part_is_refused(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        study.main(["cube"])
    assert "invalid choice" in capsys.readouterr().err
