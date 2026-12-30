"""The model panel does not show the mesh area when faces of the mesh lie inside the metal.

That is so when separate bodies touch or overlap, or when one body runs through itself.

The faces where two bodies touch, or the faces of a body inside another, are surface of
the mesh but not of the casting (the modulus leaves them out of its cooling area), so the
panel withholds the area with a note instead of showing the larger mesh area. The model
files are generated in ``tmp_path`` (no CAD files are committed).
"""

import importlib
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import trimesh
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication
from scipy.spatial.transform import Rotation

from mrfoundry.app import touching_faces as touching_faces_module
from mrfoundry.app.model_panel import ModelPanel
from mrfoundry.app.model_readers import build_reader_registry
from mrfoundry.app.touching_faces import TouchingFaces, check_touching_faces
from mrfoundry.geometry import ImportWarningCode, SurfaceMesh
from mrfoundry.workflow import ImportResult, import_casting_model

_TESTS_DIRECTORY = str(Path(__file__).resolve().parent)
if _TESTS_DIRECTORY not in sys.path:
    sys.path.append(_TESTS_DIRECTORY)
models = importlib.import_module("self_crossing_models")

_BOX_MM = (10.0, 20.0, 30.0)
_WITHHELD = "Surface area: not available (separate bodies touch or overlap)"
_SELF_CROSSING = "Surface area: not available (the surface runs through itself)"
_NOT_CHECKED = "Surface area: not available (could not check whether separate bodies touch)"


def _answer(touching: bool) -> TouchingFaces:
    """The answer of a search that ended."""
    return TouchingFaces.FOUND if touching else TouchingFaces.NOT_FOUND


@pytest.fixture
def panel(qapp: QApplication) -> Iterator[ModelPanel]:
    model_panel = ModelPanel()
    yield model_panel
    model_panel.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def _import(path: Path, mesh: trimesh.Trimesh) -> ImportResult:
    mesh.export(path, file_type="stl")
    return import_casting_model(path, "mm", registry=build_reader_registry())


def _two_boxes(tmp_path: Path, shift_mm: float) -> ImportResult:
    """Two 10 x 20 x 30 mm boxes, the second shifted along x by ``shift_mm``."""
    second = trimesh.creation.box(extents=_BOX_MM)
    second.apply_translation((shift_mm, 0.0, 0.0))
    both = trimesh.util.concatenate([trimesh.creation.box(extents=_BOX_MM), second])
    assert isinstance(both, trimesh.Trimesh)
    return _import(tmp_path / f"boxes_{shift_mm:g}.stl", both)


@pytest.mark.parametrize("shift_mm", [10.0, 5.0], ids=["touching", "overlapping"])
def test_touching_or_overlapping_bodies_withhold_the_area(
    panel: ModelPanel, tmp_path: Path, shift_mm: float
) -> None:
    result = _two_boxes(tmp_path, shift_mm)
    # The mesh area counts the faces inside the material: 4400 mm2 for both models.
    assert result.mesh.area_m2 == pytest.approx(4400e-6)
    panel.set_result(result)
    text = panel.info_text()
    assert _WITHHELD in text
    assert "44 cm²" not in text


def test_separate_bodies_apart_keep_the_area(panel: ModelPanel, tmp_path: Path) -> None:
    result = _two_boxes(tmp_path, 15.0)  # a 5 mm gap between the boxes
    panel.set_result(result)
    assert "Surface area: 44 cm²" in panel.info_text()


def test_a_single_body_keeps_the_area(panel: ModelPanel, tmp_path: Path) -> None:
    result = _import(tmp_path / "box.stl", trimesh.creation.box(extents=_BOX_MM))
    panel.set_result(result)
    assert "Surface area: 22 cm²" in panel.info_text()


def test_a_body_with_a_void_keeps_the_area(panel: ModelPanel, tmp_path: Path) -> None:
    void = trimesh.creation.box(extents=(4.0, 8.0, 12.0))
    void.invert()  # the surface of a void faces into it, away from the material
    body = trimesh.util.concatenate([trimesh.creation.box(extents=_BOX_MM), void])
    assert isinstance(body, trimesh.Trimesh)
    result = _import(tmp_path / "hollow.stl", body)
    assert not result.warnings
    panel.set_result(result)
    # 2200 mm2 outside plus 2 * (4 * 8 + 4 * 12 + 8 * 12) = 352 mm2 of the void.
    assert "Surface area: 25.52 cm²" in panel.info_text()


def _stop_at_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """Lower the work limit of the touching-face search to nothing."""
    monkeypatch.setattr(touching_faces_module, "_BASE_WORK_LIMIT", 0)
    monkeypatch.setattr(touching_faces_module, "_WORK_PER_TRIANGLE", 0)


@pytest.mark.parametrize(
    ("case", "note"),
    [
        ("touching", "(oddzielne bryły stykają się lub nachodzą na siebie)"),
        ("not checked", "(nie udało się sprawdzić, czy oddzielne bryły się stykają)"),
        ("through itself", "(powierzchnia przecina samą siebie)"),
    ],
)
def test_the_polish_note_is_translated(
    panel: ModelPanel, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str, note: str
) -> None:
    from PySide6.QtCore import QTranslator

    from mrfoundry.app.languages import translation_binary

    if case == "not checked":
        _stop_at_once(monkeypatch)
    if case == "through itself":
        panel.set_result(_model(tmp_path, "loop", _bar_through_itself()))
    else:
        panel.set_result(_two_boxes(tmp_path, 10.0))
    translator = QTranslator()
    assert translator.load(str(translation_binary("pl")))
    assert QCoreApplication.installTranslator(translator)
    try:
        QCoreApplication.processEvents()
        assert f"Pole powierzchni: niedostępne {note}" in panel.info_label.full_text()
    finally:
        QCoreApplication.removeTranslator(translator)
        QCoreApplication.processEvents()


def _box(extents_mm: tuple[float, float, float], at_mm: tuple[float, float, float]) -> Any:
    """A box with these extents whose center is at ``at_mm``."""
    box = trimesh.creation.box(extents=extents_mm)
    box.apply_translation(at_mm)
    return box


def _model(tmp_path: Path, name: str, *parts: trimesh.Trimesh) -> ImportResult:
    joined = trimesh.util.concatenate(list(parts))
    assert isinstance(joined, trimesh.Trimesh)
    return _import(tmp_path / f"{name}.stl", joined)


def _void(extents_mm: tuple[float, float, float], at_mm: tuple[float, float, float]) -> Any:
    void = _box(extents_mm, at_mm)
    void.invert()  # the surface of a void faces into it, away from the material
    return void


# Pairs of bodies, each with whether some of their faces touch. The partial contacts are
# smaller than a face triangle and miss its centroid and corners.
_TOUCHING_CASES = {
    "boxes side by side": (
        (_box(_BOX_MM, (0, 0, 0)), _box(_BOX_MM, (10, 0, 0))),
        True,
    ),
    "boxes apart": ((_box(_BOX_MM, (0, 0, 0)), _box(_BOX_MM, (15, 0, 0))), False),
    "boxes along an edge": ((_box(_BOX_MM, (0, 0, 0)), _box(_BOX_MM, (10, 20, 0))), False),
    "boxes on a small patch": (
        (_box(_BOX_MM, (0, 0, 0)), _box(_BOX_MM, (10, 18, 28))),
        True,
    ),
    "stacked bars across": (
        (_box((100, 10, 10), (0, 0, 0)), _box((10, 100, 10), (0, 0, 10))),
        True,
    ),
    "plates on a corner": (
        (_box((100, 100, 10), (0, 0, 0)), _box((100, 100, 10), (90, 90, 10))),
        True,
    ),
    "riser off center on a block": (
        (_box((100, 100, 20), (0, 0, 0)), _box((20, 20, 10), (25, -30, 15))),
        True,
    ),
    "block with a void": ((_box((100, 100, 20), (0, 0, 0)), _void((40, 40, 10), (0, 0, 0))), False),
    "core on the floor of a void": (
        (
            _box((100, 100, 40), (0, 0, 0)),
            _void((60, 60, 20), (0, 0, 0)),
            _box((20, 20, 10), (10, 5, -5)),
        ),
        True,
    ),
}


@pytest.mark.parametrize("case", list(_TOUCHING_CASES))
def test_check_touching_faces(tmp_path: Path, case: str) -> None:
    parts, touching = _TOUCHING_CASES[case]
    result = _model(tmp_path, case.replace(" ", "_"), *parts)
    assert result.mesh.is_watertight
    assert not result.warnings
    assert check_touching_faces(result.mesh) is _answer(touching)


def test_bodies_that_touch_on_a_small_patch_withhold_the_area(
    panel: ModelPanel, tmp_path: Path
) -> None:
    parts, _ = _TOUCHING_CASES["stacked bars across"]
    panel.set_result(_model(tmp_path, "stacked", *parts))
    assert _WITHHELD in panel.info_text()


def test_crossing_bodies_withhold_the_area(panel: ModelPanel, tmp_path: Path) -> None:
    # The bars cross half way: no face touches another, but the bodies overlap.
    result = _model(
        tmp_path, "crossing", _box((100, 10, 10), (0, 0, 0)), _box((10, 100, 10), (0, 0, 5))
    )
    assert ImportWarningCode.OVERLAPPING_SHELLS in [w.code for w in result.warnings]
    assert check_touching_faces(result.mesh) is TouchingFaces.NOT_FOUND
    panel.set_result(result)
    assert _WITHHELD in panel.info_text()


@pytest.mark.parametrize("gap_mm", [0.0, 0.1])
def test_touching_faces_far_from_the_origin(gap_mm: float) -> None:
    # Meters away, the rounding of the STL file parts the faces by more than 1e-6 of the model
    # (issue #2825).
    side_mm = 60.0
    first, second = _box((side_mm,) * 3, (0, 0, 0)), _box((side_mm,) * 3, (side_mm + gap_mm, 0, 0))
    faces = np.vstack([first.faces, second.faces + len(first.vertices)])
    axis = np.array([1.0, 2.0, 3.0]) / np.sqrt(14.0)
    found = []
    for angle_deg in range(0, 90, 10):
        turn = Rotation.from_rotvec(np.radians(angle_deg) * axis).as_matrix()
        turned = np.vstack([first.vertices, second.vertices]) @ turn.T
        stored = (turned + 1e4 * np.array([1.0, -0.7, 0.3])).astype(np.float32)
        mesh = SurfaceMesh.from_arrays(
            stored.astype(np.float64) / 1000.0, faces, merge_vertices=False
        )
        found.append(check_touching_faces(mesh) is TouchingFaces.FOUND)

    assert found == [gap_mm == 0.0] * len(found)


def _bar_through_itself() -> Any:
    """The bar of issue #2563: one closed body, 20 x 20 mm, whose last arm crosses the first."""
    return models.square_bar(models.LOOP_MM)


def test_a_body_that_runs_through_itself_withholds_the_area(
    panel: ModelPanel, tmp_path: Path
) -> None:
    result = _model(tmp_path, "loop", _bar_through_itself())
    assert [w.code for w in result.warnings] == [ImportWarningCode.SELF_CROSSING]
    # 580 mm x 80 mm and two ends of 400 mm2. The outer surface is 24 cm2 smaller: six faces of
    # the cube that both arms share lie inside the metal or are drawn twice.
    assert result.mesh.area_m2 == pytest.approx(472e-4)
    panel.set_result(result)
    text = panel.info_text()
    assert _SELF_CROSSING in text
    assert "bodies" not in text
    assert "472" not in text


@pytest.mark.parametrize(
    ("block_at_mm", "note"),
    [
        ((-20, 0, 0), _WITHHELD),  # around the start of the bar
        ((-40, 0, 0), _SELF_CROSSING),  # against its flat start
        ((-20, 200, 0), _SELF_CROSSING),  # clear of it
    ],
    ids=["overlapping", "touching", "apart"],
)
def test_two_bodies_of_which_one_runs_through_itself_give_one_reason(
    panel: ModelPanel, tmp_path: Path, block_at_mm: tuple[float, float, float], note: str
) -> None:
    result = _model(tmp_path, "both", _bar_through_itself(), _box((80, 100, 100), block_at_mm))
    codes = [w.code for w in result.warnings]
    assert ImportWarningCode.SELF_CROSSING in codes
    assert (ImportWarningCode.OVERLAPPING_SHELLS in codes) is (note == _WITHHELD)
    panel.set_result(result)
    lines = [line for line in panel.info_text().splitlines() if line.startswith("Surface area")]
    assert lines == [note]


def test_the_touching_check_does_not_run_for_a_body_through_itself(
    panel: ModelPanel, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The warning settles the area, so neither the import job nor the panel does the search."""
    result = _model(tmp_path, "loop", _bar_through_itself())

    def fail(mesh: SurfaceMesh) -> TouchingFaces:
        raise AssertionError("the search ran")

    monkeypatch.setattr(touching_faces_module, "check_touching_faces", fail)
    touching_faces_module.precompute_touching_faces(result)
    panel.set_result(result)
    assert _SELF_CROSSING in panel.info_text()


def _fine_plate(at_mm: tuple[float, float, float]) -> Any:
    """A 100 x 100 x 10 mm plate of 12288 triangles."""
    plate = _box((100, 100, 10), at_mm)
    for _ in range(5):
        plate = plate.subdivide()
    return plate


def _disc_in_ring(disc_radius_mm: float) -> tuple[Any, Any]:
    """A ring with a 50 mm hole radius, and a disc whose bottom lies in the plane of its top."""
    ring = trimesh.creation.annulus(r_min=50, r_max=80, height=10, sections=2000)
    disc = trimesh.creation.cylinder(radius=disc_radius_mm, height=10, sections=2000)
    disc.apply_translation((0, 0, 10))
    return ring, disc


# Models with thousands of triangles in one plane that face opposite ways.
_LARGE_CASES: dict[str, tuple[Callable[[], tuple[Any, Any]], bool]] = {
    "plates apart": (lambda: (_fine_plate((0, 0, 0)), _fine_plate((120, 0, 10))), False),
    "plates along an edge": (lambda: (_fine_plate((0, 0, 0)), _fine_plate((100, 0, 10))), False),
    "plates that touch": (lambda: (_fine_plate((0, 0, 0)), _fine_plate((99, 0, 10))), True),
    # The bounding boxes of the long triangles overlap; only their outlines are apart.
    "disc inside a ring": (lambda: _disc_in_ring(49.9), False),
    "disc on a ring": (lambda: _disc_in_ring(50.5), True),
}


@pytest.mark.parametrize("angle_rad", [0.0, 0.6], ids=["straight", "turned"])
@pytest.mark.parametrize("case", list(_LARGE_CASES))
def test_the_touching_test_does_not_compare_every_pair(
    monkeypatch: pytest.MonkeyPatch, case: str, angle_rad: float
) -> None:
    """The work stays in proportion to the triangles, not to the square of their number.

    The work limit pins this without a clock: a search that compared every pair would pass
    the limit and answer ``STOPPED`` for the bodies apart. For the bodies that touch, the spy
    checks that a real overlap was found, not the limit.
    """
    build, touching = _LARGE_CASES[case]
    joined = trimesh.util.concatenate(list(build()))
    assert isinstance(joined, trimesh.Trimesh)
    turn = trimesh.transformations.rotation_matrix(angle_rad, (0, 0, 1))  # type: ignore[no-untyped-call]
    joined.apply_transform(turn)
    mesh = SurfaceMesh(vertices_m=joined.vertices * 1e-3, faces=joined.faces)
    assert len(mesh.faces) ** 2 / 100 > touching_faces_module._BASE_WORK_LIMIT
    found: list[bool] = []
    compare = touching_faces_module._Outlines.any_pair_overlaps

    def spy(self: Any, a: Any, b: Any, tolerance: float) -> bool:
        found.append(compare(self, a, b, tolerance))
        return found[-1]

    monkeypatch.setattr(touching_faces_module._Outlines, "any_pair_overlaps", spy)
    assert check_touching_faces(mesh) is _answer(touching)
    assert any(found) is touching


def test_a_stopped_check_withholds_the_area_with_its_own_note(
    panel: ModelPanel, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The panel must not say that bodies touch when the search stopped before it knew."""
    result = _model(tmp_path, "limit", _box((50, 50, 10), (0, 0, 0)), _box((9, 9, 10), (60, 0, 10)))
    assert check_touching_faces(result.mesh) is TouchingFaces.NOT_FOUND
    _stop_at_once(monkeypatch)
    assert check_touching_faces(result.mesh) is TouchingFaces.STOPPED
    panel.set_result(result)
    text = panel.info_text()
    assert _NOT_CHECKED in text
    numbers = panel._mesh_numbers()
    assert numbers is not None
    assert numbers.area_m2 is None
    assert _WITHHELD not in text
    assert "cm²" not in text.partition("Volume:")[0]


def test_an_overlap_warning_keeps_its_note_when_the_check_would_stop(
    panel: ModelPanel, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    result = _model(
        tmp_path,
        "overlap",
        _box((50, 50, 10), (0, 0, 0)),
        _box((50, 50, 10), (25, 0, 0)),
        _box((9, 9, 10), (90, 0, 10)),
    )
    assert ImportWarningCode.OVERLAPPING_SHELLS in [w.code for w in result.warnings]
    _stop_at_once(monkeypatch)
    assert check_touching_faces(result.mesh) is TouchingFaces.STOPPED
    panel.set_result(result)
    assert _WITHHELD in panel.info_text()


_BLOCK = _box((120, 80, 40), (60, 40, 20))
_RISER_ON_TOP = _box((60, 60, 80), (60, 40, 80))
_RISER_FROM_THE_BOTTOM = _box((60, 60, 120), (60, 40, 60))
_VOID_IN_THE_BLOCK = _void((40, 20, 20), (60, 40, 20))
_BLOCK_IN_THE_BLOCK = _box((40, 20, 20), (60, 40, 20))
_RISER_BESIDE = _box((60, 60, 80), (155, 40, 40))  # 5 mm from the block
# The block cut in two along a diagonal of its top, and a cube apart from it in the cut-off half.
_WEDGE = trimesh.convex.convex_hull(
    np.array([(x, y, z) for x, y in ((0, 0), (120, 0), (0, 80)) for z in (0, 40)], dtype=float)
)
_CUBE_BESIDE_THE_WEDGE = _box((20, 20, 20), (105, 65, 20))
# Two equal triangles back to back: a closed shell that encloses nothing.
_SHEET_BESIDE_THE_BLOCK = trimesh.Trimesh(
    [(200, 20, 40), (220, 20, 40), (200, 40, 40)], [(0, 1, 2), (0, 2, 1)], process=False
)

_SHEET_BESIDE_THE_WEDGE = trimesh.Trimesh(
    [(95, 55, 20), (115, 55, 20), (95, 75, 20)], [(0, 1, 2), (0, 2, 1)], process=False
)


def _with_wrong_normals(
    tmp_path: Path, parts: tuple[Any, ...], turned: slice, code: ImportWarningCode
) -> ImportResult:
    """``parts`` as one model with the ``turned`` triangles reversed (the first 12: the block)."""
    joined = trimesh.util.concatenate(list(parts))
    assert isinstance(joined, trimesh.Trimesh)
    faces = np.array(joined.faces)
    faces[turned] = faces[turned, ::-1]
    result = _import(
        tmp_path / "turned.stl", trimesh.Trimesh(joined.vertices, faces, process=False)
    )
    assert result.mesh.is_watertight
    assert [w.code for w in result.warnings] == [code]
    return result


@pytest.mark.parametrize(
    ("parts", "turned", "code"),
    [
        pytest.param(
            (_BLOCK, _RISER_FROM_THE_BOTTOM),
            slice(6),
            ImportWarningCode.INCONSISTENT_WINDING,
            id="overlapping, half of the block turned",
        ),
        pytest.param(
            (_BLOCK, _RISER_ON_TOP),
            slice(6),
            ImportWarningCode.INCONSISTENT_WINDING,
            id="touching, half of the block turned",
        ),
        pytest.param(
            (_BLOCK, _RISER_ON_TOP),
            slice(12),
            ImportWarningCode.INVERTED,
            id="touching, block inside out",
        ),
        # Without a consistent orientation nothing tells the void from a second body.
        pytest.param(
            (_BLOCK, _VOID_IN_THE_BLOCK),
            slice(6),
            ImportWarningCode.INCONSISTENT_WINDING,
            id="hollow, half of the block turned",
        ),
        pytest.param(
            (_BLOCK, _BLOCK_IN_THE_BLOCK),
            slice(6),
            ImportWarningCode.INCONSISTENT_WINDING,
            id="one inside another, half of the block turned",
        ),
        # Apart, but only the bounding boxes are compared, and those overlap.
        pytest.param(
            (_CUBE_BESIDE_THE_WEDGE, _WEDGE),
            slice(6),
            ImportWarningCode.INCONSISTENT_WINDING,
            id="apart in overlapping boxes, half of one turned",
        ),
        pytest.param(
            (_CUBE_BESIDE_THE_WEDGE, _WEDGE),
            slice(12),
            ImportWarningCode.INVERTED,
            id="apart in overlapping boxes, one inside out",
        ),
        # The third body is apart from the two that touch.
        pytest.param(
            (_BLOCK, _RISER_BESIDE, _RISER_ON_TOP),
            slice(12),
            ImportWarningCode.INVERTED,
            id="two of three touch, block inside out",
        ),
        # The void reaches the outside of its body, so 4 cm2 of each lie on each other.
        pytest.param(
            (_RISER_BESIDE, _BLOCK, _void((40, 20, 20), (20, 40, 20))),
            slice(12),
            ImportWarningCode.INVERTED,
            id="void at the wall of a block, separate riser inside out",
        ),
        pytest.param(
            (_RISER_BESIDE, _BLOCK, _VOID_IN_THE_BLOCK),
            slice(12),
            ImportWarningCode.INVERTED,
            id="hollow block, separate riser inside out",
        ),
    ],
)
def test_several_bodies_with_wrong_normals_withhold_the_area(
    panel: ModelPanel,
    tmp_path: Path,
    parts: tuple[Any, ...],
    turned: slice,
    code: ImportWarningCode,
) -> None:
    """The search for contacts means nothing for such normals, so nobody knows of a contact."""
    panel.set_result(_with_wrong_normals(tmp_path, parts, turned, code))
    lines = [line for line in panel.info_text().splitlines() if line.startswith("Surface area")]
    assert lines == [_NOT_CHECKED]


@pytest.mark.parametrize(
    ("parts", "turned", "code", "area"),
    [
        pytest.param(
            (_BLOCK,), slice(6), ImportWarningCode.INCONSISTENT_WINDING, "352", id="half turned"
        ),
        pytest.param((_BLOCK,), slice(12), ImportWarningCode.INVERTED, "352", id="inside out"),
        # 352 cm2 outside and 2 * (4 * 2 + 4 * 2 + 2 * 2) = 40 cm2 of the void.
        pytest.param(
            (_BLOCK, _VOID_IN_THE_BLOCK),
            slice(24),
            ImportWarningCode.INVERTED,
            "392",
            id="hollow, inside out",
        ),
        # A flat sheet is no second body. Both its sides count: 4 cm2.
        pytest.param(
            (_BLOCK, _SHEET_BESIDE_THE_BLOCK),
            slice(0),
            ImportWarningCode.INVERTED,
            "356",
            id="flat sheet beside it",
        ),
    ],
)
def test_a_single_body_with_wrong_normals_keeps_the_area(
    panel: ModelPanel,
    tmp_path: Path,
    parts: tuple[Any, ...],
    turned: slice,
    code: ImportWarningCode,
    area: str,
) -> None:
    panel.set_result(_with_wrong_normals(tmp_path, parts, turned, code))
    assert f"Surface area: {area} cm²" in panel.info_text()


@pytest.mark.parametrize(
    ("parts", "turned", "code", "area"),
    [
        # 352 cm2 of the block and 2 * (36 + 48 + 48) = 264 cm2 of the riser.
        pytest.param(
            (_BLOCK, _RISER_BESIDE),
            slice(6),
            ImportWarningCode.INCONSISTENT_WINDING,
            "616",
            id="half of the block turned",
        ),
        pytest.param(
            (_BLOCK, _RISER_BESIDE),
            slice(12),
            ImportWarningCode.INVERTED,
            "616",
            id="block inside out",
        ),
        pytest.param(
            (_BLOCK, _RISER_BESIDE),
            slice(None),
            ImportWarningCode.INVERTED,
            "616",
            id="both inside out",
        ),
        # 264 cm2 of the riser, 2 * 48 + (12 + 8 + 14.42) * 4 = 233.7 cm2 of the wedge, and 4 cm2 of
        # both sides of the flat sheet, which is no body and may lie in the box of one.
        pytest.param(
            (_RISER_BESIDE, _WEDGE, _SHEET_BESIDE_THE_WEDGE),
            slice(12),
            ImportWarningCode.INVERTED,
            "501.7",
            id="flat sheet in the box of a wedge",
        ),
    ],
)
def test_bodies_clearly_apart_with_wrong_normals_keep_the_area(
    panel: ModelPanel,
    tmp_path: Path,
    parts: tuple[Any, ...],
    turned: slice,
    code: ImportWarningCode,
    area: str,
) -> None:
    """Bodies whose bounding boxes are apart cannot touch, whatever their normals."""
    panel.set_result(_with_wrong_normals(tmp_path, parts, turned, code))
    assert f"Surface area: {area} cm²" in panel.info_text()


@pytest.mark.parametrize("axis", range(3))
@pytest.mark.parametrize("side", [-1, 1])
@pytest.mark.parametrize(("tolerances", "withheld"), [(0.5, True), (2.0, False)])
def test_the_boxes_must_be_apart_by_more_than_the_contact_tolerance(
    axis: int, side: int, tolerances: float, withheld: bool
) -> None:
    first = trimesh.creation.box(extents=(0.1, 0.1, 0.1))
    first.invert()

    def beside(gap_m: float) -> SurfaceMesh:
        second = trimesh.creation.box(extents=(0.1, 0.1, 0.1))
        shift = np.zeros(3)
        shift[axis] = side * (0.1 + gap_m)
        second.apply_translation(shift)
        both = trimesh.util.concatenate([first, second])
        assert isinstance(both, trimesh.Trimesh)
        return SurfaceMesh(np.asarray(both.vertices), np.asarray(both.faces))

    mesh = beside(tolerances * beside(0.0).contact_tolerance_m)
    assert touching_faces_module._bodies_may_meet(mesh) is withheld


def test_the_import_job_keeps_the_answer_about_wrong_normals(
    panel: ModelPanel, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The boxes of a large model take long too, so the panel must not compare them again."""
    result = _with_wrong_normals(
        tmp_path, (_BLOCK, _RISER_BESIDE), slice(12), ImportWarningCode.INVERTED
    )
    touching_faces_module.precompute_touching_faces(result)

    def fail(mesh: SurfaceMesh) -> bool:
        raise AssertionError("the bodies were compared again")

    monkeypatch.setattr(touching_faces_module, "_bodies_may_meet", fail)
    panel.set_result(result)
    assert "Surface area: 616 cm²" in panel.info_text()


def test_the_import_job_finds_the_shells_that_the_panel_needs(
    panel: ModelPanel, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The shells of a large model take long, so the panel must not search them again."""
    result = _with_wrong_normals(
        tmp_path, (_BLOCK, _RISER_ON_TOP), slice(6), ImportWarningCode.INCONSISTENT_WINDING
    )
    touching_faces_module.precompute_touching_faces(result)

    def fail(mesh: SurfaceMesh) -> None:
        raise AssertionError("the shells were searched again")

    monkeypatch.setattr("mrfoundry.geometry.shells._find_shells", fail)
    panel.set_result(result)
    assert _NOT_CHECKED in panel.info_text()


def _turned_plates_apart() -> tuple[Any, Any]:
    """Two bodies apart, with triangles in one plane whose bounding boxes overlap."""
    turn = trimesh.transformations.rotation_matrix(np.pi / 4, (0, 0, 1))  # type: ignore[no-untyped-call]
    lower, upper = _box((50, 50, 10), (0, 0, 0)), _box((50, 50, 10), (52, 0, 10))
    lower.apply_transform(turn)
    upper.apply_transform(turn)
    return lower, upper


def test_a_check_that_stops_before_comparing_pairs_says_so(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The limit is also tested after the pairs are counted, not only at the start."""
    result = _model(tmp_path, "pairs", *_turned_plates_apart())
    _stop_at_once(monkeypatch)
    counted: list[bool] = []
    count = touching_faces_module._kind_counts

    def spy(is_first: Any, region: Any, regions: int) -> Any:
        counted.append(True)
        return count(is_first, region, regions)

    monkeypatch.setattr(touching_faces_module, "_kind_counts", spy)
    # Room for the triangles of the first round, but not for their pairs.
    monkeypatch.setattr(touching_faces_module, "_WORK_PER_TRIANGLE", 1)
    assert check_touching_faces(result.mesh) is TouchingFaces.STOPPED
    assert len(counted) == 1


def test_a_stopped_check_is_kept_for_the_panel(
    panel: ModelPanel, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    result = _two_boxes(tmp_path, 10.0)
    with monkeypatch.context() as lowered:
        _stop_at_once(lowered)
        touching_faces_module.precompute_touching_faces(result)
    panel.set_result(result)  # the limit is back; only the kept answer says that it stopped
    assert _NOT_CHECKED in panel.info_text()


def test_triangles_that_meet_at_one_point_do_not_touch() -> None:
    """100 thin spikes around one point, every other one upside down, with gaps between.

    Halving through the common point leaves one side long and the other one ever smaller; the
    search must not go on cutting the small side until the work limit.
    """
    count = 100
    step = 2 * np.pi / count
    vertices = []
    for k in range(count):
        start, end = k * step, (k + 0.6) * step
        middle, up = (start + end) / 2, 1 if k % 2 else -1
        vertices += [
            (0.0, 0.0, 0.0),
            (0.1 * np.cos(start), 0.1 * np.sin(start), 0.0),
            (0.1 * np.cos(end), 0.1 * np.sin(end), 0.0),
            (0.06 * np.cos(middle), 0.06 * np.sin(middle), up * 0.005),
        ]
    outward = np.array([[0, 2, 1], [0, 1, 3], [1, 2, 3], [2, 0, 3]])
    faces = np.concatenate([4 * k + (outward if k % 2 else outward[:, ::-1]) for k in range(count)])
    mesh = SurfaceMesh(vertices_m=np.array(vertices), faces=faces)
    assert check_touching_faces(mesh) is TouchingFaces.NOT_FOUND
