"""Tests for the OCCT solids of the T0 reference solids (``mrfoundry.cad.t0_solids``).

All STEP files are generated in ``tmp_path``; no CAD files are committed.
"""

import dataclasses
import math
from collections.abc import Callable
from pathlib import Path

import numpy as np
import pytest
from OCP.Bnd import Bnd_Box
from OCP.BRepBndLib import BRepBndLib
from OCP.Precision import Precision

from mrfoundry.cad import (
    STEP_VERIFY_RTOL,
    T0_SOLID_NAMES,
    StepReader,
    area_m2,
    is_valid,
    make_t0_solid,
    shape_signature,
    t0_solids,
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
            parameters={"thickness_m": WALL_M, "length_m": 1e300, "width_m": SIZE_M},
        ),
    ],
    ids=["cube-huge", "plate-huge"],
)
def test_occt_failure_is_wrapped_as_runtime_error(solid: t0.T0Solid) -> None:
    # The values pass the parameter checks; OCCT refuses the box (Standard_DomainError).
    with pytest.raises(
        RuntimeError, match=f"OCCT failed to build a box of T0 {solid.name}"
    ) as info:
        make_t0_solid(solid)
    assert info.value.__cause__ is not None


@pytest.mark.parametrize(
    "build",
    [lambda: t0.cylinder(1e50, 1.0), lambda: t0.sphere(1e50)],
    ids=["cylinder-huge", "sphere-huge"],
)
def test_invalid_occt_primitive_is_refused(build: Callable[[], t0.T0Solid]) -> None:
    # OCCT builds the cylinder and the sphere of such a radius without an error, but
    # invalid (issue #1471); make_t0_solid must not return them.
    solid = build()
    with pytest.raises(RuntimeError, match=f"OCCT built an invalid solid for T0 {solid.name} "):
        make_t0_solid(solid)


# OCCT's confusion tolerance in meters (``Precision::Confusion``), read from OCCT as
# make_t0_solid reads it; lengths and gaps not larger than it are rejected.
OCCT_CONFUSION_M = Precision.Confusion_s()

# A length or gap below the OCCT tolerance: OCCT builds an invalid solid, or a valid one
# with the wrong volume, without an error (the cases of issue #1120).
TINY_M = 5e-8


@pytest.mark.parametrize(
    ("solid", "message"),
    [
        (t0.sphere(TINY_M), r"T0 sphere parameter radius_m is 5e\-08 m"),
        (t0.cylinder(TINY_M, 1.0), r"T0 cylinder parameter radius_m is 5e\-08 m"),
        (t0.cylinder(1.0, TINY_M), r"T0 cylinder parameter height_m is 5e\-08 m"),
        (
            t0.l_junction(0.01, 0.01 + TINY_M, 0.1),
            r"T0 l_junction: the distance 4\.99\d*e-08 m between the box faces at x = ",
        ),
        (
            t0.x_junction(0.01, 0.01 + 2 * TINY_M, 0.1),
            r"T0 x_junction: the distance 4\.99\d*e-08 m between the box faces at x = ",
        ),
        (t0.cube(TINY_M), r"T0 cube parameter edge_m is 5e\-08 m"),
    ],
    ids=["sphere", "cylinder-radius", "cylinder-height", "l_junction", "x_junction", "cube"],
)
def test_length_below_the_occt_tolerance_is_rejected(solid: t0.T0Solid, message: str) -> None:
    with pytest.raises(ValueError, match=message) as info:
        make_t0_solid(solid)
    assert "not larger than the OCCT confusion tolerance" in str(info.value)


@pytest.mark.parametrize(
    ("solid", "name"), PARAMETERS, ids=[f"{s.name}-{n}" for s, n in PARAMETERS]
)
def test_parameter_at_the_occt_tolerance_is_rejected_by_name(solid: t0.T0Solid, name: str) -> None:
    parameters = {**solid.parameters, name: OCCT_CONFUSION_M}
    with pytest.raises(ValueError, match=f"T0 {solid.name} parameter {name} is "):
        make_t0_solid(dataclasses.replace(solid, parameters=parameters))


@pytest.mark.parametrize(
    ("solid", "axis"),
    [
        (t0.l_junction(WALL_M, WALL_M + TINY_M, SIZE_M), "x"),
        (t0.t_junction(WALL_M, WALL_M + TINY_M, SIZE_M, SIZE_M), "x"),
        (t0.x_junction(WALL_M, WALL_M + 2 * TINY_M, SIZE_M), "x"),
    ],
    ids=["l_junction", "t_junction", "x_junction"],
)
def test_junction_gap_below_the_occt_tolerance_is_rejected(solid: t0.T0Solid, axis: str) -> None:
    with pytest.raises(ValueError, match=f"T0 {solid.name}: the distance .* box faces at {axis} ="):
        make_t0_solid(solid)


# Junctions whose lengths or gaps pass the pre-build check (larger than the OCCT tolerance)
# but are close enough to it that the OCCT union welds a step shut or loses parts without an
# error (issue #1417). Each row names the axis of the distance between
# box faces that make_t0_solid reports as the smallest.
NEAR_TOLERANCE = [
    (t0.l_junction(0.01, 0.01 + 1.5e-7, 0.05), "x", r"has 6 faces, expected 8 and has the volume"),
    (t0.l_junction(0.01, 0.01 + 4e-7, 0.05), "x", r"has 6 faces, expected 8 and has the volume"),
    # The overhang is 1e-7 m nominally; computed, the gap is 1.0000000000027e-07 m, so it
    # passes the pre-build check (gap <= tolerance) by rounding and reaches the union.
    (
        t0.t_junction(0.01, 0.01 + 2 * 1e-7, 0.05, 0.05),
        "x",
        r"has 8 faces, expected 10 and has the volume",
    ),
    (
        t0.t_junction(0.01, 0.01 + 2 * 3e-7, 0.05, 0.05),
        "x",
        r"has 8 faces, expected 10 and has the volume",
    ),
    (t0.t_junction(0.01, 0.1, 1.5e-7, 0.05), "y", r"has 0 solids, expected exactly 1"),
    (t0.t_junction(0.01, 0.1, 3e-7, 0.05), "y", r"has 0 solids, expected exactly 1"),
    (t0.x_junction(1.5e-7, 0.1, 0.05), "x", r"has 4 solids, expected exactly 1"),
    (t0.x_junction(5e-7, 0.1, 0.05), "x", r"has 4 solids, expected exactly 1"),
    (t0.l_junction(0.01, 0.05, 6.7e-7), "z", r"has 0 solids, expected exactly 1"),
    (
        t0.x_junction(1.69e-5, 8.04, 4.84e-7),
        "z",
        r"has 6 faces, expected 14 and has the volume",
    ),
]
NEAR_TOLERANCE_IDS = [
    "l_junction-gap-1.5e-7",
    "l_junction-gap-4e-7",
    "t_junction-overhang-1e-7",
    "t_junction-overhang-3e-7",
    "t_junction-web-1.5e-7",
    "t_junction-web-3e-7",
    "x_junction-thickness-1.5e-7",
    "x_junction-thickness-5e-7",
    "l_junction-depth-6.7e-7",
    "x_junction-depth-4.84e-7",
]


@pytest.mark.parametrize(("solid", "axis", "problem"), NEAR_TOLERANCE, ids=NEAR_TOLERANCE_IDS)
def test_junction_union_near_the_occt_tolerance_is_refused(
    solid: t0.T0Solid, axis: str, problem: str
) -> None:
    with pytest.raises(RuntimeError, match=f"^T0 {solid.name} {problem}") as info:
        make_t0_solid(solid)
    message = str(info.value)
    assert "the smallest distance between box faces is " in message
    assert f"(at {axis} = " in message
    assert f"OCCT confusion tolerance of {OCCT_CONFUSION_M!r} m" in message


# The same junctions a little further from the tolerance, where OCCT builds them correctly
# (issue #1417): the result check must not refuse them.
JUST_ABOVE = [
    t0.l_junction(0.01, 0.01 + 7e-7, 0.05),
    t0.t_junction(0.01, 0.01 + 2 * 5e-7, 0.05, 0.05),
    t0.t_junction(0.01, 0.1, 5e-7, 0.05),
    t0.x_junction(7e-7, 0.1, 0.05),
]
# Faces of the L, T and X junctions, counted on the shapes: the L has two L-shaped ends
# and six sides; the T has two T-shaped ends, the flange bottom, two flange top pieces, two
# flange ends, two web sides and the web top; the X has two cross-shaped ends and twelve
# sides.
JUNCTION_FACES = {"l_junction": 8, "t_junction": 10, "x_junction": 14}


@pytest.mark.parametrize(
    "solid",
    JUST_ABOVE + [s for s in SOLIDS if s.name in JUNCTION_FACES],
    ids=[
        "l_junction-gap-7e-7",
        "t_junction-overhang-5e-7",
        "t_junction-web-5e-7",
        "x_junction-thickness-7e-7",
        "l_junction",
        "t_junction",
        "x_junction",
    ],
)
def test_junction_has_the_faces_and_volume_of_its_box_union(solid: t0.T0Solid) -> None:
    shape = make_t0_solid(solid)
    assert is_valid(shape)
    assert shape_signature(shape).faces == JUNCTION_FACES[solid.name]
    assert volume_m3(shape) == pytest.approx(solid.volume_m3, rel=STEP_VERIFY_RTOL)


def test_an_invalid_junction_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    # No junction is known that OCCT builds invalid with the right faces and volume.
    monkeypatch.setattr(t0_solids, "is_valid", lambda _solid: False)

    with pytest.raises(
        RuntimeError,
        match=r"^T0 l_junction is not a valid solid: the smallest distance between box faces is ",
    ):
        make_t0_solid(t0.l_junction(WALL_M, SIZE_M, SIZE_M))
