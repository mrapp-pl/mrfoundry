"""STEP import to HTML report, end to end: every number of the report against ``project.json``.

The solid is written by our own ``write_step`` into a folder with a Polish name, imported with
``mrf import``, analyzed with ``mrf analyze`` (coarse spacing, to keep the run short) and
rendered with ``mrf report``. The report is then parsed (not grepped) and each number it shows
is compared with the value stored in the raw ``project.json`` inside the ``.mrcast`` archive,
formatted the way the report formats it (``format_significant`` and the unit converters of
``mrfoundry.core.units``). The shown millimeter, cm2 and cm3 values are also checked against the
stored SI value with an explicit tolerance, and every hash against a SHA-256 computed here from
the archive bytes, so the test does not only repeat the formatting code of the report.

The solid is the same box with a cylinder as in ``test_cli_import_step.py``; the coarse
spacing leaves it with an estimated thinnest wall, so the uncertainty and the warning block are
part of the page too. No CAD file is committed.
"""

import hashlib
import json
import zipfile
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, NamedTuple

import pytest

from mrfoundry.app.cli import main
from mrfoundry.app.wall_text import format_with_uncertainty_mm
from mrfoundry.cad import make_box_with_cylinder, write_step
from mrfoundry.core.units import format_significant, m2_to_cm2, m3_to_cm3, m_to_mm

SPACING_MM = 7.5
"""At this spacing the estimate has an uncertainty and one warning (a hidden section)."""
# format_significant keeps 6 significant digits, so a shown value is this close to the exact one.
DISPLAY_REL_TOL = 1e-5
MODEL_NAME = "odlew żeliwny.step"


class _Span(NamedTuple):
    si: str | None
    title: str | None
    text: str


class _Cell(NamedTuple):
    text: str  # whitespace-normalized text of the whole cell
    spans: list[_Span]


class _Page(HTMLParser):
    """Label/value rows of the report tables, by section, plus the other text the test needs.

    ``<h2>`` starts a section. A row with a ``<th>`` and a ``<td>`` is a label/value row; the
    other rows (the Assumptions and Sources tables, the workflow steps) are not needed here.
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: dict[str, dict[str, _Cell]] = {}
        self.pre: list[str] = []
        self.h3: list[str] = []
        self.items: list[str] = []
        self.title = ""
        self._section = ""
        self._buffer: list[str] | None = None
        self._kind = ""
        self._cell_kind: str | None = None
        self._cells: list[tuple[str, _Cell]] = []
        self._spans: list[_Span] = []
        self._span_attrs: dict[str, str | None] | None = None
        self._span_text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("h2", "h3", "pre", "li", "title"):
            self._kind, self._buffer = tag, []
        elif tag in ("th", "td"):
            self._cell_kind, self._buffer, self._spans = tag, [], []
        elif tag == "tr":
            self._cells = []
        elif tag == "span" and self._cell_kind is not None:
            self._span_attrs, self._span_text = dict(attrs), []
        elif tag == "br" and self._buffer is not None:
            self._buffer.append(" ")

    def handle_endtag(self, tag: str) -> None:
        if tag == "span" and self._span_attrs is not None:
            self._spans.append(
                _Span(
                    self._span_attrs.get("data-si"),
                    self._span_attrs.get("title"),
                    "".join(self._span_text),
                )
            )
            self._span_attrs = None
        elif tag in ("th", "td") and self._buffer is not None:
            text = " ".join("".join(self._buffer).split())
            self._cells.append((tag, _Cell(text, self._spans)))
            self._buffer = None
            self._cell_kind = None
        elif tag == "tr":
            if [kind for kind, _ in self._cells] == ["th", "td"]:
                self.rows.setdefault(self._section, {})[self._cells[0][1].text] = self._cells[1][1]
        elif tag == self._kind and self._buffer is not None:
            text = "".join(self._buffer)
            if tag == "h2":
                self._section = " ".join(text.split())
            elif tag == "h3":
                self.h3.append(" ".join(text.split()))
            elif tag == "pre":
                self.pre.append(text)
            elif tag == "li":
                self.items.append(" ".join(text.split()))
            elif tag == "title":
                self.title = text
            self._buffer, self._kind = None, ""

    def handle_data(self, data: str) -> None:
        if self._buffer is not None:
            self._buffer.append(data)
        if self._span_attrs is not None:
            self._span_text.append(data)

    def section(self, prefix: str) -> dict[str, _Cell]:
        found = [rows for name, rows in self.rows.items() if name.startswith(prefix)]
        assert len(found) == 1, f"sections starting with {prefix!r}: {list(self.rows)}"
        return found[0]


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    root = tmp_path_factory.mktemp("e2e") / "modele odlewów"
    root.mkdir()
    model = root / MODEL_NAME
    write_step(make_box_with_cylinder(), model)
    project = root / "projekt.mrcast"
    report = root / "raport.html"
    assert main(["import", str(model), "-o", str(project)]) == 0
    assert main(["analyze", str(project), "--spacing-mm", str(SPACING_MM)]) == 0
    assert main(["report", str(project), "-o", str(report)]) == 0
    with zipfile.ZipFile(project) as archive:
        stored = json.loads(archive.read("project.json"))
        files = {name: archive.read(name) for name in archive.namelist()}
    page = _Page()
    page.feed(report.read_text(encoding="utf-8"))
    return {
        "stored": stored,
        "files": files,
        "page": page,
        "model_sha": hashlib.sha256(model.read_bytes()).hexdigest(),
        "project_sha": hashlib.sha256(project.read_bytes()).hexdigest(),
    }


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _check_converted(cell: _Cell, span: _Span, stored_si: float, unit: str, shown: float) -> None:
    """A converted value: exact SI in ``data-si``/tooltip, shown text as the report formats it."""
    assert span.si == span.title == f"{stored_si!r} {unit}"
    display_unit = {"m": "mm", "m2": "cm2", "m3": "cm3"}[unit]
    assert span.text == f"{format_significant(shown)} {display_unit}"
    # Independent of the formatting code: the shown number is the stored one, converted.
    factor = {"m": 1e3, "m2": 1e4, "m3": 1e6}[unit]
    assert float(span.text.split(" ")[0]) == pytest.approx(stored_si * factor, rel=DISPLAY_REL_TOL)
    assert span in cell.spans


def _mm(cell: _Cell, stored_m: float, index: int = 0) -> None:
    _check_converted(cell, cell.spans[index], stored_m, "m", m_to_mm(stored_m))


def _grid_rows(value: Any, path: str = "") -> list[tuple[str, Any]]:
    """``(row label, stored value)`` of the grid provenance table, from the raw JSON."""
    if isinstance(value, dict) and value:
        return [
            row
            for key in sorted(value)
            for row in _grid_rows(value[key], f"{path}.{key}" if path else key)
        ]
    if isinstance(value, list) and any(isinstance(item, dict | list) for item in value):
        return [row for i, item in enumerate(value) for row in _grid_rows(item, f"{path}[{i}]")]
    return [(path, value)]


def test_report_numbers_equal_project_json(built: dict[str, Any]) -> None:
    page: _Page = built["page"]
    stored = built["stored"]
    (record,) = stored["analyses"]
    files: dict[str, bytes] = built["files"]
    modulus = record["modulus"]

    assert page.title == f"{stored['name']} - mrFOUNDRY report"
    assert stored["name"] == Path(MODEL_NAME).stem  # named after the model, Polish letters kept

    # --- Project summary
    summary = page.section("Project")
    assert summary["Project name"].text == stored["name"]
    assert summary["Schema version"].text == str(stored["schema_version"])
    assert summary["Internal units"].text == stored["units"] == "SI"
    assert summary["Created"].text == stored["created_at"].replace("Z", "+00:00")
    assert summary["Modified"].text == stored["modified_at"].replace("Z", "+00:00")
    assert summary["Alloy"].text == "not set"
    assert stored["alloy_id"] is None
    assert summary["Stored analyses"].text == str(len(stored["analyses"])) == "1"
    assert summary["Warnings in all analyses"].text == str(len(record["warnings"]))

    # --- Model import: unit, scale, hashes of the stored files
    reference = stored["casting_model"]
    imported = page.section("Model import")
    # The archive keeps a sanitized file name (Polish letters and spaces are replaced).
    assert reference["path"] == "input/odlew_eliwny.step"
    assert imported["Model file"].text == reference["path"]
    assert imported["Model file SHA-256"].text == _sha(files[reference["path"]])
    assert imported["Model file SHA-256"].text == built["model_sha"]  # the file written to disk
    assert imported["Original length unit"].text == reference["original_units"] == "mm"
    assert imported["Scale to meters"].text == (
        f"{format_significant(reference['scale_to_m'], 12)} m per original unit"
    )
    assert reference["scale_to_m"] == 0.001
    cad_names = [name for name in files if name.startswith("cad/")]
    assert cad_names == ["cad/odlew_eliwny.step"]
    assert imported["CAD solid"].text == f"{cad_names[0]} SHA-256 {_sha(files[cad_names[0]])}"

    # --- The analysis
    rows = page.section("Analysis 1: ")
    assert rows["Analysis"].text == f"{record['name']} v{record['version']}"
    assert rows["Run at (UTC)"].text == record["created_at"].replace("Z", "+00:00")
    assert rows["Input model"].text == record["input_model"]["path"] == reference["path"]
    assert rows["Input model SHA-256"].text == record["input_model"]["sha256"]
    assert record["input_model"]["sha256"] == built["model_sha"]  # hash of the imported model
    assert rows["Input length unit"].text == (
        f"{record['input_model']['source_unit']} (scale to meters "
        f"{format_significant(record['input_model']['scale_to_m'], 12)} m per original unit)"
    )

    shape = record["grid"]["shape"]
    assert rows["Grid"].text == f"{' x '.join(str(n) for n in shape)} voxels"
    spacing = rows["Voxel spacing (x, y, z)"]
    assert len(spacing.spans) == 3
    for index, value in enumerate(record["spacing_m"]):
        _mm(spacing, value, index)
    assert spacing.text == " x ".join(span.text for span in spacing.spans)
    assert record["spacing_m"] == record["grid"]["spacing_m"]

    wall_m, wall_uncertainty_m = record["thinnest_wall_m"], record["thinnest_wall_uncertainty_m"]
    assert record["thinnest_wall_source"] == "estimated"
    assert wall_m is not None
    assert wall_uncertainty_m is not None
    wall = rows["Thinnest wall"]
    # Rounded to the uncertainty, as in the command; the exact values stay in ``data-si``.
    shown = format_with_uncertainty_mm(wall_m, wall_uncertainty_m)
    for span, number, stored_m in zip(
        wall.spans, shown, (wall_m, wall_uncertainty_m), strict=False
    ):
        assert span.si == span.title == f"{stored_m!r} m"
        assert span.text == f"{number} mm"
    assert wall.text == (
        f"{wall.spans[0].text} ± {wall.spans[1].text} (estimated, "
        f"{format_significant(record['voxels_across_thinnest_wall'], 3)} voxels across)"
    )

    _mm(rows["Largest distance"], record["max_distance_m"])
    _mm(rows["Largest distance"], record["sampled_max_distance_m"], 1)
    # The largest sphere touches the bottom and the edge where the cylinder of radius R meets the
    # box of height H: r^2 = R^2 + (H - r)^2. The triangles of the cylinder cut into it a little.
    radius_m = (0.02**2 + 0.05**2) / (2 * 0.05)
    assert radius_m * 0.998 < record["max_distance_m"] < radius_m
    assert record["max_distance_m"] - SPACING_MM * 1e-3 < record["sampled_max_distance_m"]
    assert record["sampled_max_distance_m"] < record["max_distance_m"]

    # --- Modulus: V, A and the reference volume
    _mm(rows["Solidification modulus"], modulus["modulus_m"])
    assert modulus["modulus_m"] == pytest.approx(
        modulus["volume_m3"] / modulus["cooling_area_m2"], rel=1e-9
    )
    assert rows["Modulus method"].text == (
        f"{modulus['method']} v{modulus['version']}, {modulus['region']}"
    )
    for label, key, unit, convert in (
        ("Modulus volume V", "volume_m3", "m3", m3_to_cm3),
        ("Modulus cooling area A", "cooling_area_m2", "m2", m2_to_cm2),
        ("Modulus contact area", "contact_area_m2", "m2", m2_to_cm2),
        ("Modulus unattributed area", "unattributed_area_m2", "m2", m2_to_cm2),
        ("Model volume (reference)", "reference_volume_m3", "m3", m3_to_cm3),
    ):
        cell = rows[label]
        _check_converted(cell, cell.spans[0], modulus[key], unit, convert(modulus[key]))

    assert rows["Voxels required across the wall"].text == format_significant(
        record["min_voxels_across_wall"]
    )
    assert rows["Timings"].text == ", ".join(
        f"{stage} {seconds:.3f} s" for stage, seconds in record["timings_s"].items()
    )
    results = record["results_file"]
    assert results in files
    assert rows["Results file"].text == f"{results} SHA-256 {_sha(files[results])}"

    # --- The stored grid provenance: a row per stored value, every number exact in data-si
    assert page.pre == []
    grid_rows = _grid_rows(record["grid"])
    assert grid_rows
    for path, value in grid_rows:
        cell = rows[path]
        values = value if isinstance(value, list) else [value]
        numbers = [v for v in values if isinstance(v, int | float) and not isinstance(v, bool)]
        assert [(span.si or "").split(" ")[0] for span in cell.spans] == [
            repr(v) for v in numbers
        ], path
        if not isinstance(value, int | float | list) or isinstance(value, bool):
            assert cell.text == (value if isinstance(value, str) else json.dumps(value)), path
    timings = rows["Timings"].spans
    assert [span.si for span in timings] == [f"{s!r} s" for s in record["timings_s"].values()]

    # --- Warnings of the analysis: count, code, quantity, value and valid range
    (warning,) = record["warnings"]
    assert "Warnings (1)" in page.h3
    unit = f" {warning['unit']}"
    assert (
        f"{warning['code']}: {warning['message']} quantity {warning['quantity']}; "
        f"value {format_significant(warning['value'])}{unit}; "
        f"valid range [{format_significant(warning['valid_min'])}, +inf]{unit}"
    ) in page.items

    # --- Hashes: the project file and every stored file
    hashes = page.section("Hashes")
    assert hashes["Project file (.mrcast) SHA-256"].text == built["project_sha"]
    # Listed: every stored file but the two metadata files.
    stored_files = sorted(name for name in files if name.startswith(("input/", "cad/", "results/")))
    for name in stored_files:
        assert hashes[f"File {name} SHA-256"].text == _sha(files[name])
    assert len([label for label in hashes if label.startswith("File ")]) == len(stored_files)
