"""OCCT exceptions from the primitives and booleans of ``mrfoundry.cad.solids``.

OCP raises OCCT exceptions (``Standard_DomainError``, ``Standard_ConstructionError``, ...)
as classes that derive directly from ``Exception``. The builders document only
``ValueError`` and ``RuntimeError``, so an OCCT exception must come out as a
``RuntimeError`` with the original exception chained as ``__cause__``.

Where a real input makes OCCT raise (a box edge of ``1e300``), the test uses that input.
The cylinder primitive, the boolean union and the merge of coplanar faces raised for no
input tried that passes the builders' own checks, so those paths are simulated by
replacing the OCP class used by the module, as in ``test_cad_error_paths.py``. The inputs
that made OCCT raise there before (a box edge of ``1e-300``, a riser neck height of
``1e-300``) are now rejected before building, as not larger than the OCCT confusion
tolerance (#1416).
"""

from typing import Any

import pytest
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder
from OCP.gp import gp_Pnt
from OCP.Standard import Standard_ConstructionError, Standard_DomainError

from mrfoundry.cad import solids as solids_module
from mrfoundry.cad.solids import (
    fuse_solids,
    fuse_with_casting,
    make_box_with_cylinder,
    make_cylindrical_riser,
)

RISER_KWARGS: dict[str, Any] = {
    "d_m": 0.1,
    "h_m": 0.15,
    "neck_d_m": 0.06,
    "neck_h_m": 0.02,
    "position_m": (0.0, 0.0, 0.0),
    "axis": (0.0, 0.0, 1.0),
}
"""A valid riser; each test replaces one argument."""


def _box(size_m: float = 0.1) -> Any:
    return BRepPrimAPI_MakeBox(size_m, size_m, size_m).Shape()


@pytest.mark.parametrize(
    "box_size_m",
    [(1e300, 1.0, 1.0), (1.0, 1.0, 1e300)],
)
def test_box_that_occt_rejects_raises_runtime_error(box_size_m: tuple[float, ...]) -> None:
    with pytest.raises(RuntimeError, match=r"^OCCT failed to build the box: ") as caught:
        make_box_with_cylinder(box_size_m)  # type: ignore[arg-type]

    assert isinstance(caught.value.__cause__, Standard_DomainError)
    assert not str(caught.value).endswith(": ")


def test_box_edge_below_the_occt_tolerance_is_rejected_before_building() -> None:
    """A box edge of ``1e-300`` made OCCT raise; it is now a ``ValueError`` up front."""
    with pytest.raises(ValueError, match=r"^box x is 1e-300 m, not larger than the OCCT"):
        make_box_with_cylinder((1e-300, 1.0, 1.0))


def test_riser_neck_height_below_the_occt_tolerance_is_rejected_before_building() -> None:
    """A neck height of ``1e-300`` made merging the coplanar faces fail; now a ``ValueError``."""
    with pytest.raises(ValueError, match=r"^neck_h_m is 1e-300 m, not larger than the OCCT"):
        make_cylindrical_riser(**{**RISER_KWARGS, "neck_h_m": 1e-300})


def test_merge_of_coplanar_faces_exception_is_wrapped(monkeypatch: pytest.MonkeyPatch) -> None:
    class RaisingUnify:
        def __init__(self, *_args: object) -> None:
            raise Standard_ConstructionError("simulated merge failure")

    monkeypatch.setattr(solids_module, "ShapeUpgrade_UnifySameDomain", RaisingUnify)

    with pytest.raises(
        RuntimeError, match=r"^OCCT failed to merge the coplanar faces of riser: "
    ) as caught:
        make_cylindrical_riser(**RISER_KWARGS)

    assert isinstance(caught.value.__cause__, Standard_ConstructionError)


def _cylinder_raising_for_radius(radius_m: float | None) -> type:
    """A ``BRepPrimAPI_MakeCylinder`` that raises for ``radius_m`` (``None``: always)."""

    class RaisingCylinder:
        def __new__(cls, axis: Any, radius: float, height: float) -> Any:
            if radius_m is None or radius == radius_m:
                raise Standard_ConstructionError("simulated cylinder failure")
            return BRepPrimAPI_MakeCylinder(axis, radius, height)

    return RaisingCylinder


@pytest.mark.parametrize(
    ("build", "radius_m", "message"),
    [
        (lambda: make_box_with_cylinder(), None, "build the cylinder"),
        (
            lambda: make_cylindrical_riser(**{**RISER_KWARGS, "neck_h_m": 0.0}),
            None,
            "build the riser body",
        ),
        (
            lambda: make_cylindrical_riser(**RISER_KWARGS),
            RISER_KWARGS["neck_d_m"] / 2.0,
            "build the riser neck",
        ),
    ],
)
def test_cylinder_exception_is_wrapped(
    monkeypatch: pytest.MonkeyPatch, build: Any, radius_m: float | None, message: str
) -> None:
    monkeypatch.setattr(
        solids_module, "BRepPrimAPI_MakeCylinder", _cylinder_raising_for_radius(radius_m)
    )

    with pytest.raises(RuntimeError, match=rf"^OCCT failed to {message}: ") as caught:
        build()

    assert isinstance(caught.value.__cause__, Standard_ConstructionError)
    assert "simulated cylinder failure" in str(caught.value)


@pytest.mark.parametrize(
    ("fuse", "what"),
    [
        (lambda: fuse_solids(_box(), _box(0.05), "two boxes"), "two boxes"),
        (lambda: fuse_with_casting(_box(), _box(0.05)), "casting with riser"),
    ],
)
def test_boolean_union_exception_is_wrapped(
    monkeypatch: pytest.MonkeyPatch, fuse: Any, what: str
) -> None:
    class RaisingFuse:
        def __init__(self, *_args: object) -> None:
            raise Standard_DomainError("simulated fuse failure")

    monkeypatch.setattr(solids_module, "BRepAlgoAPI_Fuse", RaisingFuse)

    with pytest.raises(
        RuntimeError, match=rf"^OCCT failed to build the boolean union for {what}: "
    ) as caught:
        fuse()

    assert isinstance(caught.value.__cause__, Standard_DomainError)


def test_own_value_error_is_not_wrapped() -> None:
    """A union that is not one solid stays a ``ValueError``, not a ``RuntimeError``."""
    far_box = BRepPrimAPI_MakeBox(gp_Pnt(1.0, 1.0, 1.0), 0.1, 0.1, 0.1).Shape()

    with pytest.raises(ValueError, match=r"has 2 solids, expected exactly 1"):
        fuse_solids(_box(), far_box)
