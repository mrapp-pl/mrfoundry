"""Tests for the surface mesh readers: STL units, plausibility and watertightness checks."""

import codecs
from collections.abc import Callable
from pathlib import Path, PurePath

import numpy as np
import pytest
import trimesh

from mrfoundry.core.units import length_unit_scale_to_m
from mrfoundry.geometry.model_readers import (
    ModelImportError,
    ReaderRegistry,
    StlReader,
    SurfaceMeshReader,
    SurfaceMeshReadResult,
    UnsupportedFormatError,
    split_model_file_name,
)
from mrfoundry.geometry.surface_mesh import (
    PLAUSIBLE_DIAGONAL_RANGE_M,
    ImportWarningCode,
    SurfaceMesh,
    check_surface_mesh,
)

# A 120 mm x 80 mm x 40 mm block, offset from the origin so that scaling errors show.
EXTENT_M = np.array([0.12, 0.08, 0.04])
OFFSET_M = np.array([0.01, -0.02, 0.03])
# Binary STL stores float32 coordinates (about 7 significant digits).
STL_RTOL = 1e-6


def _block_m() -> trimesh.Trimesh:
    box = trimesh.creation.box(extents=EXTENT_M)
    vertices = np.asarray(box.vertices) + OFFSET_M + EXTENT_M / 2
    return trimesh.Trimesh(vertices, box.faces, process=False)


def _write_stl(mesh: trimesh.Trimesh, path: Path, scale_to_unit: float = 1.0) -> Path:
    scaled = trimesh.Trimesh(np.asarray(mesh.vertices) * scale_to_unit, mesh.faces, process=False)
    scaled.export(path, file_type="stl")
    return path


def _codes(result: SurfaceMeshReadResult) -> set[ImportWarningCode]:
    return {warning.code for warning in result.warnings}


@pytest.mark.parametrize("unit", ["mm", "cm", "m", "in"])
def test_stl_in_any_unit_imports_to_the_same_si_geometry(tmp_path: Path, unit: str) -> None:
    reference = _block_m()
    scale_to_m = length_unit_scale_to_m(unit)
    path = _write_stl(reference, tmp_path / f"block_{unit}.stl", 1.0 / scale_to_m)

    result = StlReader().read(path, unit)

    assert result.source_unit == unit
    assert result.scale_to_m == scale_to_m
    assert result.reader == "stl"
    assert result.warnings == ()
    np.testing.assert_allclose(result.mesh.bounds_m[0], OFFSET_M, rtol=STL_RTOL, atol=1e-9)
    np.testing.assert_allclose(result.mesh.extent_m, EXTENT_M, rtol=STL_RTOL)
    assert result.mesh.volume_m3 == pytest.approx(float(np.prod(EXTENT_M)), rel=1e-5)
    # STL repeats shared vertices; the reader merges them into a closed surface.
    assert len(result.mesh.vertices_m) == 8
    assert result.mesh.is_watertight


def test_ascii_stl_and_upper_case_suffix(tmp_path: Path) -> None:
    path = tmp_path / "BLOCK.STL"
    path.write_bytes(trimesh.exchange.stl.export_stl_ascii(_block_m()).encode("ascii"))
    result = ReaderRegistry([StlReader()]).read(path, "m")
    np.testing.assert_allclose(result.mesh.extent_m, EXTENT_M, rtol=STL_RTOL)


@pytest.mark.parametrize(
    ("written_in", "read_as"),
    [("mm", "m"), ("m", "mm")],
    ids=["mm-read-as-m-too-large", "m-read-as-mm-too-small"],
)
def test_wrong_unit_gives_implausible_size_warning(
    tmp_path: Path, written_in: str, read_as: str
) -> None:
    scale = length_unit_scale_to_m(written_in)
    path = _write_stl(_block_m(), tmp_path / "block.stl", 1.0 / scale)

    result = StlReader().read(path, read_as)

    assert _codes(result) == {ImportWarningCode.IMPLAUSIBLE_SIZE}
    assert not PLAUSIBLE_DIAGONAL_RANGE_M.contains(result.mesh.diagonal_m)
    assert f"when read in '{read_as}'" in result.warnings[0].message
    assert "length unit" in result.warnings[0].message


def test_non_watertight_stl_warns(tmp_path: Path) -> None:
    block = _block_m()
    open_block = trimesh.Trimesh(block.vertices, block.faces[:-1], process=False)
    path = _write_stl(open_block, tmp_path / "open.stl", 1000.0)

    result = StlReader().read(path, "mm")

    assert _codes(result) == {ImportWarningCode.NOT_WATERTIGHT}
    assert "3 edges" in result.warnings[0].message
    assert not result.mesh.is_watertight


def test_inverted_surface_warns() -> None:
    block = _block_m()
    mesh = SurfaceMesh.from_arrays(block.vertices, block.faces[:, ::-1])
    codes = {warning.code for warning in check_surface_mesh(mesh, source_unit="m")}
    assert codes == {ImportWarningCode.INVERTED}


def _stacked_bodies_mm() -> list[trimesh.Trimesh]:
    """A 100 mm cube and a 100 x 100 x 50 mm riser of the same footprint on top of it."""
    casting = trimesh.creation.box(bounds=[[0.0, 0.0, 0.0], [100.0, 100.0, 100.0]])
    riser = trimesh.creation.box(bounds=[[0.0, 0.0, 100.0], [100.0, 100.0, 150.0]])
    return [casting, riser]


@pytest.mark.parametrize("encoding", ["binary", "ascii-two-solids"])
def test_stl_of_touching_bodies_is_watertight(tmp_path: Path, encoding: str) -> None:
    # Issue #242, finding 1: the bodies share the rim of the riser's bottom face.
    bodies = _stacked_bodies_mm()
    path = tmp_path / "stack.stl"
    if encoding == "binary":
        path.write_bytes(trimesh.exchange.stl.export_stl(trimesh.util.concatenate(bodies)))
    else:
        path.write_text(
            "".join(trimesh.exchange.stl.export_stl_ascii(body) for body in bodies),
            encoding="ascii",
        )

    result = StlReader().read(path, "mm")

    assert result.warnings == ()
    assert result.mesh.is_watertight
    assert result.mesh.volume_m3 == pytest.approx(1.5e-3, rel=STL_RTOL)
    assert result.parameters["touching_body_edges_separated"] == 4
    assert result.parameters["collapsed_triangles_removed"] == 0


@pytest.mark.parametrize(
    "corners",
    [(0, 0, 1), (0, 0, 0)],
    ids=["two-equal-corners", "three-equal-corners"],
)
def test_stl_with_collapsed_facets_is_watertight(
    tmp_path: Path, corners: tuple[int, int, int]
) -> None:
    # Issue #242, finding 3: a facet along an existing edge, or one shrunk to a point.
    block = _block_m()
    edge = block.faces[0, :2]
    extra = np.asarray(block.vertices)[edge[list(corners)]][None]
    soup = np.concatenate([np.asarray(block.triangles), extra])
    path = tmp_path / "collapsed.stl"
    path.write_bytes(
        trimesh.exchange.stl.export_stl(
            trimesh.Trimesh(
                soup.reshape(-1, 3), np.arange(3 * len(soup)).reshape(-1, 3), process=False
            )
        )
    )

    result = StlReader().read(path, "m")

    assert result.warnings == ()
    assert result.mesh.is_watertight
    assert len(result.mesh.faces) == 12
    assert result.parameters["collapsed_triangles_removed"] == 1
    assert result.mesh.volume_m3 == pytest.approx(float(np.prod(EXTENT_M)), rel=1e-5)


# A 10 mm cube centered at (500, 500, 500) mm, written in millimeters (issue #1607).
_CUBE_CENTER_MM = 500.0
_CUBE_EDGE_MM = 10.0


def _cube_triangles_mm() -> np.ndarray:
    """The 12 triangles of the cube, shape ``(12, 3, 3)``, in millimeters."""
    half = _CUBE_EDGE_MM / 2
    cube = trimesh.creation.box(bounds=[[_CUBE_CENTER_MM - half] * 3, [_CUBE_CENTER_MM + half] * 3])
    return np.asarray(cube.triangles)


def _binary_stl(triangles: np.ndarray) -> bytes:
    """A binary STL of the given triangles: header, count and one 50-byte record each.

    Written by hand, so that a record may hold any corners, all zero included.
    """
    records = np.zeros(
        len(triangles),
        dtype=np.dtype([("normal", "<f4", 3), ("corners", "<f4", (3, 3)), ("attr", "<u2")]),
    )
    records["corners"] = triangles
    return bytes(80) + len(triangles).to_bytes(4, "little") + records.tobytes()


@pytest.mark.parametrize(
    "stray",
    [
        # An all-zero record: a facet collapsed to the origin.
        np.zeros((1, 3, 3)),
        # A facet with two equal corners, 20 m away from the cube.
        np.array([[[20_000.0, 0.0, 0.0], [20_000.0, 0.0, 0.0], [20_000.0, 1.0, 0.0]]]),
    ],
    ids=["zero-record-at-the-origin", "collapsed-facet-20-m-away"],
)
def test_isolated_collapsed_facet_leaves_no_stray_vertex(tmp_path: Path, stray: np.ndarray) -> None:
    # Issue #1607: the corners of a dropped facet stayed in the mesh and widened its bounds.
    cube_mm = _cube_triangles_mm()
    path = tmp_path / "cube_with_stray_facet.stl"
    path.write_bytes(_binary_stl(np.concatenate([cube_mm, stray])))
    clean = tmp_path / "cube.stl"
    clean.write_bytes(_binary_stl(cube_mm))

    result = StlReader().read(path, "mm")
    reference = StlReader().read(clean, "mm")

    assert result.parameters["collapsed_triangles_removed"] == 1
    assert ImportWarningCode.IMPLAUSIBLE_SIZE not in _codes(result)
    assert result.warnings == ()
    assert len(result.mesh.vertices_m) == 8
    np.testing.assert_array_equal(result.mesh.bounds_m, reference.mesh.bounds_m)
    np.testing.assert_array_equal(result.mesh.vertices_m, reference.mesh.vertices_m)
    np.testing.assert_array_equal(result.mesh.faces, reference.mesh.faces)
    assert result.mesh.diagonal_m == reference.mesh.diagonal_m
    assert result.mesh.is_watertight


def test_stl_with_a_separate_inverted_body_warns(tmp_path: Path) -> None:
    # Issue #242, finding 2: a 100 mm cube and a separate 80 mm cube with inward normals.
    # The signed volume of the surface is 1e-3 - 0.512e-3 m3; the bodies hold 1.512e-3 m3.
    cube = trimesh.creation.box(bounds=[[0.0, 0.0, 0.0], [100.0, 100.0, 100.0]])
    inverted = trimesh.creation.box(bounds=[[200.0, 0.0, 0.0], [280.0, 80.0, 80.0]])
    inverted = trimesh.Trimesh(inverted.vertices, inverted.faces[:, ::-1], process=False)
    path = tmp_path / "mixed.stl"
    path.write_bytes(trimesh.exchange.stl.export_stl(trimesh.util.concatenate([cube, inverted])))

    result = StlReader().read(path, "mm")

    assert _codes(result) == {ImportWarningCode.INVERTED}
    message = result.warnings[0].message
    assert "1 of the 2 bodies" in message
    assert "0.000488 m3" in message
    assert "0.001512 m3" in message


def test_stl_without_unit_is_rejected(tmp_path: Path) -> None:
    path = _write_stl(_block_m(), tmp_path / "block.stl")
    with pytest.raises(ModelImportError, match="carry no length unit"):
        StlReader().read(path, None)


def test_stl_with_unknown_unit_is_rejected(tmp_path: Path) -> None:
    path = _write_stl(_block_m(), tmp_path / "block.stl")
    with pytest.raises(ModelImportError, match="unknown length unit"):
        StlReader().read(path, "ft")


def test_garbage_stl_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "broken.stl"
    path.write_bytes(b"solid nothing\nendsolid nothing\n")
    with pytest.raises(ModelImportError):
        StlReader().read(path, "mm")


@pytest.mark.filterwarnings("error")
@pytest.mark.parametrize(
    "records",
    [
        # Records with every byte zero: each facet collapses to the origin.
        np.zeros((3, 3, 3)),
        # Facets with two equal corners, away from the origin.
        np.array(
            [
                [[10.0, 0.0, 0.0], [10.0, 0.0, 0.0], [10.0, 5.0, 0.0]],
                [[0.0, 7.0, 0.0], [0.0, 7.0, 3.0], [0.0, 7.0, 3.0]],
            ]
        ),
    ],
    ids=["all-zero-records", "facets-with-two-equal-corners"],
)
def test_stl_of_only_collapsed_facets_is_rejected(tmp_path: Path, records: np.ndarray) -> None:
    # Issue #1651: the import warned of a NumPy division and reported an implausible size
    # and an open surface instead of saying that the file holds no usable triangle.
    path = tmp_path / "collapsed_only.stl"
    path.write_bytes(_binary_stl(records))

    with pytest.raises(
        ModelImportError, match=rf"contains no triangles with an area: all {len(records)} facets"
    ):
        StlReader().read(path, "mm")


@pytest.mark.filterwarnings("error")
@pytest.mark.parametrize("zero_records", [11, 12, 13])
def test_stl_with_as_many_collapsed_facets_as_good_ones_imports(
    tmp_path: Path, zero_records: int
) -> None:
    # Issue #1651 review: the check for a file of only collapsed facets compared the count
    # removed with the triangles left, so a file whose facets were half collapsed was refused.
    cube_mm = _cube_triangles_mm()
    path = tmp_path / "cube_with_zero_records.stl"
    path.write_bytes(_binary_stl(np.concatenate([cube_mm, np.zeros((zero_records, 3, 3))])))

    result = StlReader().read(path, "mm")

    assert result.parameters["collapsed_triangles_removed"] == zero_records
    assert len(result.mesh.faces) == len(cube_mm)
    assert result.warnings == ()
    assert result.mesh.is_watertight


def _two_solid_ascii_mm() -> tuple[str, str]:
    """ASCII text of a 100 mm cube ('casting') and of a separate box ('riser')."""
    casting = trimesh.creation.box(bounds=[[0.0, 0.0, 0.0], [100.0, 100.0, 100.0]])
    riser = trimesh.creation.box(bounds=[[200.0, 0.0, 0.0], [260.0, 60.0, 80.0]])
    return (
        trimesh.exchange.stl.export_stl_ascii(casting).replace("solid ", "solid casting", 1),
        trimesh.exchange.stl.export_stl_ascii(riser).replace("solid ", "solid riser", 1),
    )


def test_complete_two_solid_ascii_stl_imports_both_solids(tmp_path: Path) -> None:
    casting, riser = _two_solid_ascii_mm()
    path = tmp_path / "two.stl"
    path.write_text(casting + riser, encoding="ascii")

    result = StlReader().read(path, "mm")

    assert result.warnings == ()
    assert len(result.mesh.faces) == 24
    assert result.mesh.volume_m3 == pytest.approx(1e-3 + 0.288e-3, rel=1e-9)


@pytest.mark.parametrize(
    "cut",
    ["second-solid-cut-mid-file", "second-solid-without-endsolid", "single-solid-cut"],
)
def test_truncated_ascii_stl_is_rejected(tmp_path: Path, cut: str) -> None:
    # Issue #242, finding 7: the riser was dropped without a warning, and a cut single
    # solid was reported as containing no triangles.
    casting, riser = _two_solid_ascii_mm()
    if cut == "second-solid-cut-mid-file":
        text = casting + riser[: len(riser) // 2]
    elif cut == "second-solid-without-endsolid":
        text = casting + riser.rstrip().rsplit("\n", 1)[0] + "\n"
    else:
        text = casting[: len(casting) // 2]
    path = tmp_path / "cut.stl"
    path.write_text(text, encoding="ascii")

    with pytest.raises(ModelImportError, match=r"truncated.*'solid'.*'endsolid'"):
        StlReader().read(path, "mm")


def test_ascii_stl_with_a_facet_that_was_not_read_is_rejected(tmp_path: Path) -> None:
    casting, _ = _two_solid_ascii_mm()
    empty_facet = "facet normal 0 0 1\nouter loop\nendloop\nendfacet\n"
    text = casting.replace("\nendsolid", "\n" + empty_facet + "endsolid", 1)
    path = tmp_path / "facets.stl"
    path.write_text(text, encoding="ascii")

    with pytest.raises(ModelImportError, match="13 'facet' lines but 12 triangles"):
        StlReader().read(path, "mm")


@pytest.mark.parametrize(
    "name",
    ["vertex_cube", "three VERTEX bracket", "vertex 1", "x endsolid y", "solid", "facet normal 1"],
)
def test_the_name_of_an_ascii_solid_is_free_text(tmp_path: Path, name: str) -> None:
    # The parser took keywords in a name for a part of the geometry (issue #2251).
    casting, riser = _two_solid_ascii_mm()
    path = tmp_path / "part.stl"
    path.write_text(casting + riser, encoding="ascii")
    expected = StlReader().read(path, "mm")

    lines = (casting + riser).splitlines()
    named = [
        f"{line.split()[0]} {name}" if line.startswith(("solid", "endsolid")) else line
        for line in lines
    ]
    assert named.count(f"solid {name}") == named.count(f"endsolid {name}") == 2
    path.write_text("\n".join(named), encoding="ascii")
    result = StlReader().read(path, "mm")

    np.testing.assert_array_equal(result.mesh.vertices_m, expected.mesh.vertices_m)
    np.testing.assert_array_equal(result.mesh.faces, expected.mesh.faces)
    assert result.warnings == expected.warnings


@pytest.mark.parametrize("last_line_end", ["", "\n"])
@pytest.mark.parametrize("joined", ["first", "last", "last-after-endsolid"])
def test_ascii_stl_with_a_solid_on_a_single_line_is_refused(
    tmp_path: Path, joined: str, last_line_end: str
) -> None:
    # Such a file lost line ends. The text after the keyword is not a name but the geometry of a
    # whole body, which must not be dropped without a word.
    casting, riser = (text.rstrip("\n") for text in _two_solid_ascii_mm())
    if joined == "first":
        opening, closing = casting.rsplit("\n", 1)
        text = f"{opening.replace(chr(10), ' ')}\n{closing}\n{riser}"
    else:
        opening, closing = riser.rsplit("\n", 1)
        between = "\n" if joined == "last" else " "
        text = f"{casting}{between}{opening.replace(chr(10), ' ')} {closing}"
    path = tmp_path / "joined.stl"
    path.write_text(text + last_line_end, encoding="ascii")
    with pytest.raises(ModelImportError):
        StlReader().read(path, "mm")


def test_ascii_stl_with_an_unreadable_body_on_the_solid_line_is_refused(tmp_path: Path) -> None:
    casting, riser = _two_solid_ascii_mm()
    corner = "vertex nan nan nan"
    line = f"solid a facet normal 0 0 1 outer loop {corner} {corner} {corner} endloop endfacet"
    path = tmp_path / "joined.stl"
    path.write_text(f"{line}\nendsolid a\n{casting}{riser}", encoding="ascii")
    with pytest.raises(ModelImportError):
        StlReader().read(path, "mm")


def test_binary_stl_with_a_corner_that_is_not_a_number_is_refused(tmp_path: Path) -> None:
    # Reading the other facets alone would import a part of the casting without notice.
    data = bytearray(_binary_block_stl())
    data[84 + 12 : 84 + 16] = np.float32(
        np.nan
    ).tobytes()  # x of the first corner, after the normal
    path = tmp_path / "bad_corner.stl"
    path.write_bytes(data)
    with pytest.raises(ModelImportError, match="finite"):
        StlReader().read(path, "m")


def test_stl_too_far_from_the_origin_is_refused_instead_of_losing_a_body(tmp_path: Path) -> None:
    # Issue #2253: only one of the two bodies was imported, with a wrong size in the warning.
    casting, riser = _two_solid_ascii_mm()
    path = tmp_path / "far.stl"
    path.write_text(casting + riser, encoding="ascii")
    mesh = StlReader().read(path, "mm").mesh
    trimesh.Trimesh(mesh.vertices_m * 1e13, mesh.faces, process=False).export(path)
    with pytest.raises(
        ModelImportError, match=r"far\.stl: a vertex has a coordinate of .* m, beyond"
    ):
        StlReader().read(path, "m")


@pytest.mark.parametrize(
    "corners",
    [[(1e30, 0.0, 0.0)] * 3, [(1e15, 0.0, 0.0), (1e15, 0.0, 0.0), (0.0, 0.0, 0.0)]],
    ids=["point", "line"],
)
def test_a_collapsed_facet_far_away_does_not_stop_the_import(
    tmp_path: Path, corners: list[tuple[float, float, float]]
) -> None:
    casting, _ = _two_solid_ascii_mm()
    lines = [f"vertex {x} {y} {z}" for x, y, z in corners]
    facet = "\n".join(["facet normal 0 0 0", "outer loop", *lines, "endloop", "endfacet"])
    path = tmp_path / "far-facet.stl"
    path.write_text(casting.replace("endsolid", f"{facet}\nendsolid", 1), encoding="ascii")
    result = StlReader().read(path, "mm")
    assert len(result.mesh.faces) == 12
    assert result.mesh.is_watertight
    assert result.parameters["collapsed_triangles_removed"] == 1
    assert result.warnings == ()


def _ascii_block_stl() -> bytes:
    return trimesh.exchange.stl.export_stl_ascii(_block_m()).encode("ascii")


@pytest.mark.parametrize(
    ("make", "ignored"),
    [
        (lambda d: codecs.BOM_UTF8 + d, 0),
        (lambda d: d + bytes(64), 64),
        (lambda d: d.replace(b"\n", b"\r\n"), 0),
        (lambda d: d.upper().replace(b"SOLID", b"SOLID ENDSOLID VERTEX", 1), 0),
    ],
    ids=["utf8-bom", "zero-padding", "crlf-line-ends", "upper-case-keywords"],
)
def test_complete_ascii_stl_variants_import(
    tmp_path: Path, make: Callable[[bytes], bytes], ignored: int
) -> None:
    # A byte order mark, zero padding, other line ends and upper-case keywords (also in the
    # name of a solid) must not make a complete ASCII file look truncated or binary.
    path = tmp_path / "block.stl"
    path.write_bytes(make(_ascii_block_stl()))

    result = StlReader().read(path, "m")

    assert result.warnings == ()
    assert len(result.mesh.faces) == 12
    assert result.mesh.is_watertight
    assert result.parameters["trailing_bytes_ignored"] == ignored


@pytest.mark.parametrize("separator", [b" ", b"\r"], ids=["one-line", "cr-line-ends"])
def test_unparsable_ascii_stl_reports_the_parse_error(tmp_path: Path, separator: bytes) -> None:
    # The parser cannot read these, and its error is more accurate than a claim that the
    # file is truncated, which the keyword count would make (no keyword starts a line).
    path = tmp_path / "unparsable.stl"
    path.write_bytes(_ascii_block_stl().replace(b"\n", separator))

    with pytest.raises(ModelImportError, match="cannot parse STL file"):
        StlReader().read(path, "m")


@pytest.mark.parametrize(
    "data",
    [b" " * 100, b"this is a text file, not a model\n" * 4],
    ids=["spaces", "prose"],
)
def test_text_that_is_not_an_stl_is_not_called_a_truncated_binary(
    tmp_path: Path, data: bytes
) -> None:
    path = tmp_path / "notes.stl"
    path.write_bytes(data)

    with pytest.raises(ModelImportError, match="is not an STL file") as info:
        StlReader().read(path, "m")
    assert "truncated" not in str(info.value)


def _binary_block_stl() -> bytes:
    """A valid binary STL of the 12-triangle block: an 84-byte header and 50 bytes each."""
    data = trimesh.exchange.stl.export_stl(_block_m())
    assert len(data) == 84 + 50 * 12
    return data


def _with_count(data: bytes, count: int) -> bytes:
    return data[:80] + count.to_bytes(4, "little") + data[84:]


@pytest.mark.parametrize(
    ("make", "match"),
    [
        (lambda d: _with_count(d, 13), r"truncated.*declares 13 triangles.*600 bytes follow"),
        (lambda d: d[:-10], r"truncated.*declares 12 triangles.*590 bytes follow"),
        (lambda d: _with_count(d, 11), r"triangle count.*declares 11 triangles.*600 bytes"),
        (lambda d: d + bytes(range(1, 51)), r"triangle count.*declares 12 triangles.*650 bytes"),
        (lambda d: d[:40], r"too short.*40 bytes"),
    ],
    ids=["count-too-high", "cut-by-10-bytes", "count-too-low", "extra-record", "no-header"],
)
def test_binary_stl_with_wrong_size_is_rejected(
    tmp_path: Path, make: Callable[[bytes], bytes], match: str
) -> None:
    # Issue #242, finding 7: all of these used to say 'contains no triangles'.
    path = tmp_path / "bad.stl"
    path.write_bytes(make(_binary_block_stl()))

    with pytest.raises(ModelImportError, match=match):
        StlReader().read(path, "m")


@pytest.mark.parametrize("header", [b"", b"solid block"], ids=["other-header", "header-says-solid"])
@pytest.mark.parametrize(
    "padding",
    [b"\n\x01\x02\x03\x04\x05\x06\x07", bytes(120)],
    ids=["8-bytes-shorter-than-a-triangle", "120-zero-bytes"],
)
def test_binary_stl_with_padding_imports_and_records_it(
    tmp_path: Path, padding: bytes, header: bytes
) -> None:
    # Padding that cannot hold a lost triangle (shorter than one record, or all zero) is
    # ignored and recorded in the reader parameters. The header is free text: it may start
    # like an ASCII STL.
    path = tmp_path / "padded.stl"
    path.write_bytes(header.ljust(80, b" ") + _binary_block_stl()[80:] + padding)

    result = StlReader().read(path, "m")

    assert result.warnings == ()
    assert len(result.mesh.faces) == 12
    assert result.mesh.is_watertight
    assert result.parameters["trailing_bytes_ignored"] == len(padding)


def test_registry_dispatches_by_suffix_and_reports_unsupported(tmp_path: Path) -> None:
    registry = ReaderRegistry([StlReader()])
    assert registry.suffixes == frozenset({".stl"})
    assert isinstance(registry.reader_for("part.Stl"), StlReader)
    with pytest.raises(UnsupportedFormatError, match=r"'\.step'.*supported: \.stl"):
        registry.reader_for(tmp_path / "part.step")
    with pytest.raises(FileNotFoundError):
        registry.read(tmp_path / "missing.stl", "mm")


@pytest.mark.parametrize(
    ("name", "wanted"),
    [
        ("part.OBJ", "'.obj' files"),  # a suffix that no reader handles
        ("part", "files without a suffix"),
        (".stl", "files without a suffix"),  # just the suffix is a name
        ("part.stl.", "files without a suffix"),
    ],
)
def test_the_no_reader_message_says_which_suffix_is_missing(name: str, wanted: str) -> None:
    with pytest.raises(UnsupportedFormatError) as caught:
        ReaderRegistry([StlReader()]).reader_for(Path("models", name))
    assert str(caught.value) == f"no reader for {wanted}; supported: .stl"


def _suffix_on_3_14(path: PurePath) -> str:
    """The suffix as Python 3.14 documents it: leading dots are ignored."""
    _, dot, last = path.name.lstrip(".").rpartition(".")
    return dot + last if dot else ""


@pytest.mark.parametrize("pathlib_rules", ["as installed", "as on 3.14"])
@pytest.mark.parametrize("name", ["..stl", "...stl", "..STL", ".a.stl", "a..stl"])
def test_a_name_with_leading_dots_has_a_reader_on_every_python_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str, pathlib_rules: str
) -> None:
    path = _write_stl(_block_m(), tmp_path / name)
    if pathlib_rules == "as on 3.14":
        monkeypatch.setattr(PurePath, "suffix", property(_suffix_on_3_14))
    registry = ReaderRegistry([StlReader()])

    assert registry.reader_for(path).name == "stl"
    assert registry.reader_for(str(path)).name == "stl"
    assert registry.read(path, "m").reader == "stl"


@pytest.mark.parametrize(
    ("name", "stem", "suffix"),
    [
        ("..stl", ".", ".stl"),
        ("...STL", "..", ".STL"),
        ("a.tar.gz", "a.tar", ".gz"),
        ("part.x", "part", ".x"),
        (".stl", ".stl", ""),
        ("stl", "stl", ""),
        ("a.", "a.", ""),
        ("..", "..", ""),
    ],
)
def test_split_model_file_name_follows_python_3_13(name: str, stem: str, suffix: str) -> None:
    assert split_model_file_name(Path("a.b", name)) == (stem, suffix)


def test_registry_refuses_duplicate_suffix_unless_replacing() -> None:
    registry = ReaderRegistry([StlReader()])
    with pytest.raises(ValueError, match=r"\.stl"):
        registry.register(StlReader())
    replacement = StlReader()
    registry.register(replacement, replace=True)
    assert registry.reader_for("a.stl") is replacement


def test_stl_reader_satisfies_the_protocol() -> None:
    assert isinstance(StlReader(), SurfaceMeshReader)
    assert not StlReader().declares_units


def test_surface_mesh_validates_and_is_read_only() -> None:
    mesh = SurfaceMesh.from_arrays([[0, 0, 0], [1, 0, 0], [0, 1, 0]], [[0, 1, 2]])
    with pytest.raises(ValueError, match="read-only"):
        mesh.vertices_m[0, 0] = 5.0
    with pytest.raises(ValueError, match="at least one triangle"):
        SurfaceMesh.from_arrays([[0, 0, 0]], np.empty((0, 3)))
    with pytest.raises(ValueError, match="existing vertices"):
        SurfaceMesh.from_arrays([[0, 0, 0], [1, 0, 0], [0, 1, 0]], [[0, 1, 3]])
    with pytest.raises(ValueError, match="finite"):
        SurfaceMesh.from_arrays(np.array([[0, 0, np.nan], [1, 0, 0], [0, 1, 0]]), [[0, 1, 2]])


def test_surface_mesh_carries_source_unit_and_triangles(tmp_path: Path) -> None:
    path = _write_stl(_block_m(), tmp_path / "block.stl", 1.0 / length_unit_scale_to_m("mm"))
    mesh = StlReader().read(path, "mm").mesh
    assert mesh.source_unit == "mm"
    assert mesh.provenance is None  # set by the workflow import, not by the reader
    assert mesh.triangles_m.shape == (len(mesh.faces), 3, 3)
    np.testing.assert_array_equal(mesh.triangles_m[0], mesh.vertices_m[mesh.faces[0]])


def test_readers_are_not_discovered_through_entry_points() -> None:
    from mrfoundry.geometry import model_readers

    # ADR 0008: the composition root registers readers; there is no run-time discovery.
    assert not hasattr(model_readers, "installed_reader_registry")
    assert not hasattr(model_readers, "metadata")
