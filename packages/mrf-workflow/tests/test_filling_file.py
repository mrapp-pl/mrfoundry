"""The results file of the order of filling: what is written, read back and refused."""

import hashlib
import json
from collections.abc import Callable
from dataclasses import asdict, replace
from pathlib import Path

import h5py
import numpy as np
import pytest

from mrfoundry.analysis.fill_order import FillIngate
from mrfoundry.geometry import t0
from mrfoundry.geometry.surface_mesh import SurfaceMesh
from mrfoundry.solid import (
    CorruptedResultsFileError,
    NewerResultsVersionError,
    ResultsFileTooLargeError,
)
from mrfoundry.workflow import FillPreview, fill_results_bytes, load_fill_results, preview_filling
from mrfoundry.workflow.filling_file import MAX_STORED_PLACES

WARNING = {
    "code": "low_confidence",
    "message": "a",
    "quantity": "b",
    "value": None,
    "valid_range": None,
}
SHA = "0123456789abcdef" * 4


@pytest.fixture(scope="module")
def preview() -> FillPreview:
    """A flat L of 60 x 40 x 20 mm and a block beside it that no metal reaches."""
    solid = t0.boxes_union_mesh(
        [
            ((0.0, 0.0, 0.0), (0.060, 0.010, 0.020)),
            ((0.0, 0.0, 0.0), (0.010, 0.040, 0.020)),
            ((0.040, 0.030, 0.0), (0.050, 0.040, 0.010)),
        ]
    )
    return preview_filling(
        SurfaceMesh.from_arrays(solid.vertices, solid.faces),
        (0.0, 0.0, 1.0),
        1e-5,
        [FillIngate((0.0, 0.0, 0.018), 1e-4)],
        gravity_m_per_s2=9.81,
        spacing_m=0.005,
    )


@pytest.fixture
def path(preview: FillPreview, tmp_path: Path) -> Path:
    path = tmp_path / "fill.h5"
    path.write_bytes(fill_results_bytes(preview, model_sha256=SHA))
    return path


def test_everything_comes_back(preview: FillPreview, path: Path) -> None:
    results, order = load_fill_results(path), preview.order
    np.testing.assert_array_equal(results.metal, order.grid.mask)
    np.testing.assert_array_equal(results.fill_time_s, order.fill_time_s.astype(np.float32))
    assert not results.fill_time_s.flags.writeable
    assert results.origin_m == order.grid.origin_m
    assert results.spacing_m == order.grid.spacing_m
    summary = results.summary
    assert summary.model_dump(exclude={"warnings"}) == {
        "method": "level_pools",
        "method_version": "1",
        "approximate": True,
        "model_sha256": SHA,
        "up": (0.0, 0.0, 1.0),
        "flow_m3_per_s": 1e-5,
        "gravity_m_per_s2": 9.81,
        "ingates": (
            {
                "point_m": (0.0, 0.0, 0.018),
                "area_m2": 1e-4,
                "center_m": order.ingates[0].center_m,
                "flow_share": 1.0,
            },
        ),
        "end_time_s": order.end_time_s,
        "poured_volume_m3": order.poured_volume_m3,
        "largest_fall_m": order.largest_fall_m,
        "last_places_share": order.last_places_share,
        "last_place_count": len(order.last_places),
        "last_places": tuple(asdict(place) for place in order.last_places),
    }
    assert summary.ingates[0].center_m != summary.ingates[0].point_m
    assert summary.largest_fall_m is not None
    assert summary.largest_fall_m > 0
    # The flat casting has a limit without an upper bound, which must come back as infinity.
    assert summary.warnings == preview.warnings
    assert len(summary.warnings) >= 2
    # Metal that is not reached is known as metal without a time.
    assert (results.metal & np.isnan(results.fill_time_s)).sum() == 2 * 2 * 2


def test_the_file_is_as_documented_and_the_same_every_time(
    preview: FillPreview, path: Path
) -> None:
    assert fill_results_bytes(preview, model_sha256=SHA) == path.read_bytes()
    nx, ny, nz = preview.order.grid.shape
    with h5py.File(path) as file:
        assert dict(file.attrs) == {
            "format": b"mrfoundry-fill-order-results",
            "format_version": 1,
        }
        layout = {
            name: (data.dtype.str, data.shape, data.attrs["units"], data.attrs.get("axes"))
            for name, data in file.items()
            if name != "summary_json"
        }
        summary = json.loads(file["summary_json"][()])
    assert layout == {
        "metal": ("|u1", (nz, ny, nx), b"1", b"z y x"),
        "fill_time_s": ("<f4", (nz, ny, nx), b"s", b"z y x"),
        "origin_m": ("<f8", (3,), b"m", None),
        "spacing_m": ("<f8", (3,), b"m", None),
    }
    assert summary["approximate"] is True
    page = Path(__file__).parents[3] / "docs" / "filling-results-format.md"
    text = page.read_text(encoding="utf-8")
    assert [name for name in summary if f"`{name}`" not in text] == []


def test_no_time_is_after_the_end_however_it_is_rounded(
    preview: FillPreview, tmp_path: Path
) -> None:
    order, up_rounded = preview.order, 0
    for step in range(20):  # the last voxel at the very end, as on a very fine grid
        end_time_s = 1.0 + step / 7e6
        flow = order.poured_volume_m3 / end_time_s
        times = np.where(np.isnan(order.fill_time_s), np.nan, end_time_s)
        late = replace(preview, order=replace(order, flow_m3_per_s=flow, fill_time_s=times))
        (tmp_path / "late.h5").write_bytes(fill_results_bytes(late))
        results = load_fill_results(tmp_path / "late.h5")
        found = results.fill_time_s[np.isfinite(results.fill_time_s)].astype(np.float64)
        assert (found <= results.summary.end_time_s).all()
        up_rounded += float(np.float32(end_time_s)) > results.summary.end_time_s
    assert up_rounded > 0


def test_only_so_many_places_are_stored(preview: FillPreview, tmp_path: Path) -> None:
    places = preview.order.last_places[:1] * (MAX_STORED_PLACES + 5)
    many = replace(preview, order=replace(preview.order, last_places=places))
    (tmp_path / "many.h5").write_bytes(fill_results_bytes(many))
    summary = load_fill_results(tmp_path / "many.h5").summary
    assert summary.last_place_count == MAX_STORED_PLACES + 5
    assert len(summary.last_places) == MAX_STORED_PLACES
    assert summary.model_sha256 is None


def _replace(name: str, data: object, **attributes: object) -> Callable[[h5py.File], None]:
    def change(file: h5py.File) -> None:
        kept = dict(file[name].attrs) | attributes
        del file[name]
        dataset = file.create_dataset(name, data=data)
        content = np.asarray(data).tobytes()
        dataset.attrs.update({**kept, "sha256": np.bytes_(hashlib.sha256(content).hexdigest())})

    return change


def _edit_field(file: h5py.File, cell: tuple[int, int, int], value: float) -> None:
    times = file["fill_time_s"][()]
    times[cell] = value
    _replace("fill_time_s", times)(file)


def _edit_summary(name: str, value: object) -> Callable[[h5py.File], None]:
    def change(file: h5py.File) -> None:
        summary = json.loads(file["summary_json"][()])
        summary[name] = value
        text = json.dumps(summary).encode()
        _replace("summary_json", np.array(text, dtype=h5py.string_dtype("utf-8", len(text))))(file)

    return change


def _flip(file: h5py.File) -> None:
    file["metal"][0, 0, 0] ^= 1


def _link(file: h5py.File) -> None:
    del file["metal"]
    file["metal"] = h5py.ExternalLink("other.h5", "/metal")


def _compressed(file: h5py.File) -> None:
    data, attributes = file["metal"][()], dict(file["metal"].attrs)
    del file["metal"]
    file.create_dataset("metal", data=data, compression="gzip").attrs.update(attributes)


def _external(file: h5py.File) -> None:
    shape, attributes = file["metal"].shape, dict(file["metal"].attrs)
    del file["metal"]
    file.create_dataset("metal", shape, "u1", external=[("other.bin", 0, 10**6)]).attrs.update(
        attributes
    )


def _huge(file: h5py.File) -> None:
    for name in ("metal", "fill_time_s"):
        dtype, attributes = file[name].dtype, dict(file[name].attrs)
        del file[name]
        file.create_dataset(name, (2**20, 2**20, 2**10), dtype).attrs.update(attributes)


def _two_in_metal(file: h5py.File) -> None:
    metal = file["metal"][()]
    metal[1, 1, 1] = 2
    _replace("metal", metal)(file)


def _another_format(file: h5py.File) -> None:
    file.attrs["format"] = np.bytes_("mrfoundry-solidification-results")


def _another_dataset(file: h5py.File) -> None:
    file["more"] = 1


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (_another_format, "another format"),
        (_another_dataset, "datasets of the format"),
        (_flip, "SHA-256"),
        (_link, "is a link"),
        (_compressed, "one block"),
        (_replace("origin_m", np.zeros(4)), "three numbers"),
        (_replace("origin_m", np.zeros(3, dtype="<f4")), "data type"),
        (_replace("origin_m", np.zeros(3), units=np.bytes_("mm")), "unit"),
        (_replace("origin_m", np.full(3, np.inf)), "not finite"),
        (_replace("spacing_m", np.zeros(3)), "positive"),
        (_replace("metal", np.zeros((2, 2, 2), dtype=np.uint8)), "different shapes"),
        (lambda file: _edit_field(file, (-1, -1, -1), 1.0), "outside the metal"),
        (lambda file: _edit_field(file, (1, 1, 1), 1e6), "outside the pour"),
        (lambda file: _edit_field(file, (1, 1, 1), -1.0), "outside the pour"),
        (_two_in_metal, "0 or 1"),
        (_external, "one block"),
        (_huge, "more data than it has"),
        (_edit_summary("warnings", [1] * 100_000), "warnings.0"),
        (_edit_summary("warnings", [WARNING] * 1001), "at most 1000"),
        (_edit_summary("method", "x" * 5_000_000), "over 4194304"),
        (_edit_summary("end_time_s", 1e30), "end too early"),
        (_edit_summary("end_time_s", 1e300), "end_time_s"),
        (_edit_summary("end_time_s", "5"), "end_time_s"),
        (_edit_summary("up", [0.0, 0.0, 0.0]), "unit vector"),
        (_edit_summary("approximate", False), "approximate"),
        (_edit_summary("flow_m3_per_s", -1.0), "flow_m3_per_s"),
        (_edit_summary("end_time_s", None), "end_time_s"),
        (_edit_summary("last_place_count", 77), "last_place_count"),
        (_edit_summary("more", 1), "more"),
    ],
)
def test_a_changed_file_is_refused(
    path: Path, change: Callable[[h5py.File], None], message: str
) -> None:
    with h5py.File(path, "r+") as file:
        change(file)
    with pytest.raises(CorruptedResultsFileError, match=message):
        load_fill_results(path)


def test_a_newer_file_is_named_as_such(path: Path) -> None:
    with h5py.File(path, "r+") as file:
        file.attrs["format_version"] = 2
        file["more"] = 1
    with pytest.raises(NewerResultsVersionError, match="update mrFOUNDRY"):
        load_fill_results(path)


def test_other_files_are_refused(path: Path, tmp_path: Path) -> None:
    content = path.read_bytes()
    for wrong in (b"", b"no HDF5", content[:-100], content[:3000]):
        path.write_bytes(wrong)
        with pytest.raises(CorruptedResultsFileError):
            load_fill_results(path)
    with pytest.raises(CorruptedResultsFileError, match="not a file"):
        load_fill_results(tmp_path)
    with pytest.raises(FileNotFoundError):
        load_fill_results(tmp_path / "none.h5")


def test_a_file_over_the_limit_is_not_read(path: Path) -> None:
    size = path.stat().st_size
    assert load_fill_results(path, max_bytes=size).metal.any()
    with pytest.raises(ResultsFileTooLargeError):
        load_fill_results(path, max_bytes=size - 1)


def test_a_time_beyond_the_type_of_the_file_is_refused(preview: FillPreview) -> None:
    slow = replace(preview, order=replace(preview.order, flow_m3_per_s=1e-300))
    with pytest.raises(ValueError, match="too small to store"):
        fill_results_bytes(slow)
