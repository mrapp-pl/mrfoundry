"""Tests for the OCCT solids of the T0 reference solids (``mrfoundry.cad.t0_solids``).

All STEP files are generated in ``tmp_path``; no CAD files are committed.
"""

import dataclasses
import math
from pathlib import Path

import numpy as np
import pytest
from OCP.Bnd import Bnd_Box
from OCP.BRepBndLib import BRepBndLib

from mrfoundry.cad import (
    T0_SOLID_NAMES,
    StepReader,
    area_m2,
    is_valid,
    make_t0_solid,
    volume_m3,
    write_step,
)
from mrfoundry.geometry import t0

SIZE_M = 0.1
WALL_M = 0.02

# B-rep volumes and areas are computed by numerical integration in OCCT; the box-built
# solids are exact to rounding, the cylinder and the sphere to the integration tolerance.
# A numerical tolerance, not a physical constant.
PROPERTY_RTOL = 1e-6

# OCCT pads bounding boxes by the shape tolerance: measured 1e-7 m on every T0 solid and
# 1.5e-7 m on the fused X junction, against the bounds of the surface mesh. A numerical
# tolerance, not a physical constant.
BOUNDS_ATOL_M = 1e-6

SOLIDS = [
    t0.cube(SIZE_M),
    t0.plate(WALL_M, SIZE_M, SIZE_M),
    t0.cylinder(SIZE_M / 2, SIZE_M),
    t0.sphere(SIZE_M / 2),
    t0.l_junction(WALL_M, SIZE_M, SIZE_M),
    t0.t_junction(WALL_M, SIZE_M, SIZE_M - WALL_M, SIZE_M),
    t0.x_junction(WALL_M, SIZE_M, SIZE_M),
]


def _bounds_m(solid: t0.T0Solid) -> np.ndarray:
    box = Bnd_Box()
    BRepBndLib.Add_s(make_t0_solid(solid), box)
    return np.array([box.CornerMin().Coord(), box.CornerMax().Coord()])


def test_every_t0_solid_name_is_covered() -> None:
    assert sorted(T0_SOLID_NAMES) == sorted(s.name for s in SOLIDS)


@pytest.mark.parametrize("solid", SOLIDS, ids=lambda s: s.name)
def test_t0_solid_has_the_analytic_volume_and_area(solid: t0.T0Solid) -> None:
    shape = make_t0_solid(solid)
    assert is_valid(shape)
    assert volume_m3(shape) == pytest.approx(solid.volume_m3, rel=PROPERTY_RTOL)
    assert area_m2(shape) == pytest.approx(solid.area_m2, rel=PROPERTY_RTOL)


@pytest.mark.parametrize("solid", SOLIDS, ids=lambda s: s.name)
def test_t0_solid_is_placed_as_its_surface_mesh(solid: t0.T0Solid) -> None:
    # The faceted cylinder (256 sides) and the icosphere have vertices on the extreme
    # points of each axis, so their mesh bounds equal the exact ones (no facet sagitta);
    # every solid is compared within the bounding-box padding of OCCT alone.
    np.testing.assert_allclose(_bounds_m(solid), solid.mesh.bounds_m, atol=BOUNDS_ATOL_M)


@pytest.mark.parametrize("solid", SOLIDS, ids=lambda s: s.name)
def test_t0_step_file_reads_back_as_a_closed_mesh(tmp_path: Path, solid: t0.T0Solid) -> None:
    path = tmp_path / f"{solid.name}.step"
    write_step(make_t0_solid(solid), path)
    result = StepReader().read(path, None)
    assert result.source_unit == "mm"
    assert result.warnings == ()
    assert result.mesh.is_watertight
    # The tessellation lies within the linear deflection d of the exact surface.
    deflection_m = float(result.parameters["linear_deflection_m"])  # type: ignore[arg-type]
    assert abs(result.mesh.volume_m3 - solid.volume_m3) <= solid.area_m2 * deflection_m


def test_sphere_poles_do_not_open_the_step_mesh(tmp_path: Path) -> None:
    """OCCT puts several nodes on a sphere pole; the triangles there collapse when merged."""
    path = tmp_path / "sphere.step"
    write_step(make_t0_solid(t0.sphere(SIZE_M / 2)), path)
    result = StepReader().read(path, None)
    assert int(result.parameters["collapsed_triangles_removed"]) >= 1  # type: ignore[arg-type]
    faces = result.mesh.faces
    assert np.all((faces[:, 0] != faces[:, 1]) & (faces[:, 1] != faces[:, 2]))
    assert result.mesh.is_watertight


def test_unknown_t0_solid_is_rejected() -> None:
    solid = t0.cube(SIZE_M)
    renamed = t0.T0Solid(
        name="cone",
        mesh=solid.mesh,
        volume_m3=solid.volume_m3,
        area_m2=solid.area_m2,
        inscribed_radius_m=None,
    )
    with pytest.raises(ValueError, match="unknown T0 solid"):
        make_t0_solid(renamed)


PARAMETERS = [(solid, name) for solid in SOLIDS for name in solid.parameters]


@pytest.mark.parametrize(
    ("solid", "name"), PARAMETERS, ids=[f"{s.name}-{n}" for s, n in PARAMETERS]
)
def test_missing_parameter_is_rejected_by_name(solid: t0.T0Solid, name: str) -> None:
    parameters = {key: value for key, value in solid.parameters.items() if key != name}
    with pytest.raises(ValueError, match=f"T0 {solid.name} is missing the parameter '{name}'"):
        make_t0_solid(dataclasses.replace(solid, parameters=parameters))


@pytest.mark.parametrize("value", [0.0, -1.0, -SIZE_M, math.nan, math.inf, -math.inf, True, 5e-324])
@pytest.mark.parametrize(
    ("solid", "name"), PARAMETERS, ids=[f"{s.name}-{n}" for s, n in PARAMETERS]
)
def test_parameter_that_is_not_finite_positive_is_rejected_by_name(
    solid: t0.T0Solid, name: str, value: float
) -> None:
    parameters = {**solid.parameters, name: value}
    with pytest.raises(ValueError, match=f"T0 {solid.name} parameter {name} "):
        make_t0_solid(dataclasses.replace(solid, parameters=parameters))


def test_empty_parameters_are_rejected() -> None:
    with pytest.raises(ValueError, match="T0 cube is missing the parameter 'edge_m'"):
        make_t0_solid(dataclasses.replace(t0.cube(SIZE_M), parameters={}))


@pytest.mark.parametrize(
    "solid",
    [
        dataclasses.replace(t0.cube(SIZE_M), parameters={"edge_m": 1e300}),
        dataclasses.replace(
            t0.plate(WALL_M, SIZE_M, SIZE_M),
            parameters={"thickness_m": 1e-9, "length_m": SIZE_M, "width_m": SIZE_M},
        ),
        dataclasses.replace(
            t0.l_junction(WALL_M, SIZE_M, SIZE_M),
            parameters={"thickness_m": WALL_M, "leg_m": SIZE_M, "depth_m": 1e-9},
        ),
    ],
    ids=["cube-huge", "plate-thin", "l_junction-thin"],
)
def test_occt_failure_is_wrapped_as_runtime_error(solid: t0.T0Solid) -> None:
    # The values pass the parameter check; OCCT refuses the box (Standard_DomainError).
    with pytest.raises(
        RuntimeError, match=f"OCCT failed to build a box of T0 {solid.name}"
    ) as info:
        make_t0_solid(solid)
    assert info.value.__cause__ is not None
