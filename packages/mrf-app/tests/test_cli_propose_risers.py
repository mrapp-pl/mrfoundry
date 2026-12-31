"""``mrf propose-risers``: the printed risers are those of ``propose_risers``, and the checks.

Every number here is made up for the tests; none is a recommended value. The sizes themselves are
checked against hand calculations in ``mrf-workflow/tests/test_riser_proposals.py``.
"""

from __future__ import annotations

import dataclasses
import io
import math
import shlex
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from mrfoundry import workflow
from mrfoundry.analysis.modulus import MODULUS_FOR_RISER_UNKNOWN_QUANTITY
from mrfoundry.app import cli
from mrfoundry.app.cli_propose_risers import (
    NO_MOLD_TOP,
    _blocked_text,
    _place_lines,
    _size_lines,
    _unfed_lines,
)
from mrfoundry.app.cli_risers import load_riser_specs
from mrfoundry.app.model_readers import build_reader_registry
from mrfoundry.app.riser_file import read_riser_file
from mrfoundry.core.units import format_significant
from mrfoundry.core.validity import WarningCode
from mrfoundry.geometry.surface_mesh import ImportWarning, ImportWarningCode
from mrfoundry.geometry.t0 import boxes_union_mesh
from mrfoundry.project import AnalysisWarning, MoldOrientation, load_project, save_project
from mrfoundry.workflow import (
    FEEDING_DISTANCE_NOTE,
    TOO_COARSE_GRID_REASON,
    NeckModuli,
    NoRiserPlace,
    NoRiserSize,
    RiserInputs,
    RiserPlace,
    SourcedValue,
    analyze_hot_spots,
    import_casting_model_from_project,
    load_distance_field,
    place_risers,
    propose_risers,
)

CLI_DOC = Path(__file__).resolve().parents[3] / "docs" / "cli.md"

VALUES = {
    "--margin": "1.2",
    "--margin-basis": "modulus",
    "--height-to-diameter": "1.5",
    "--cooling-faces": "top",
    "--feed-efficiency": "0.2",
    "--shrinkage": "0.05",
}
SOURCES = {
    "--margin-source": "key_margin",
    "--height-to-diameter-source": "key_ratio",
    "--feed-efficiency-source": "key_efficiency",
    "--shrinkage-source": "key_shrinkage",
}
INPUTS = RiserInputs(
    margin=SourcedValue(1.2, ("key_margin",)),
    margin_basis="modulus",
    chvorinov_exponent=None,
    height_to_diameter=SourcedValue(1.5, ("key_ratio",)),
    top_cools=True,
    bottom_cools=False,
    feed_efficiency=SourcedValue(0.2, ("key_efficiency",)),
    shrinkage=SourcedValue(0.05, ("key_shrinkage",)),
)


@pytest.fixture(scope="module")
def dumbbell(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The casting of the example in docs/cli.md: two cubes joined by a thin bar."""
    folder = tmp_path_factory.mktemp("risers")
    boxes = [
        ((0.0, 0.0, 0.0), (0.1, 0.1, 0.1)),
        ((0.1, 0.04, 0.04), (0.2, 0.06, 0.06)),
        ((0.2, 0.02, 0.02), (0.26, 0.08, 0.08)),
    ]
    boxes_union_mesh(boxes).export(folder / "dumbbell.stl")
    project = folder / "dumbbell.mrcast"
    model = str(folder / "dumbbell.stl")
    assert cli.main(["import", model, "--unit", "m", "-o", str(project)]) == cli.EXIT_OK
    assert cli.main(["set-mold", str(project), "--top", "+z"]) == cli.EXIT_OK
    assert cli.main(["analyze", str(project), "--spacing-mm", "2.5"]) == cli.EXIT_OK
    return project


def _argv(project: Path, *options: dict[str, str]) -> list[str]:
    merged = {name: value for group in options for name, value in group.items()}
    return ["propose-risers", str(project), *(part for item in merged.items() for part in item)]


def _main(argv: list[str]) -> int:
    """The exit code of ``mrf``, also when argparse ends the command."""
    try:
        return cli.main(argv)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else cli.EXIT_ERROR


def test_the_printed_risers_are_those_of_the_function(
    dumbbell: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    before = dumbbell.read_bytes()
    assert _main(_argv(dumbbell, VALUES, SOURCES)) == cli.EXIT_OK
    captured = capsys.readouterr()

    loaded = load_project(dumbbell)
    mesh = import_casting_model_from_project(loaded, build_reader_registry()).mesh
    field = load_distance_field(loaded, loaded.project.analyses[0])
    risers = propose_risers(analyze_hot_spots(field, mesh), INPUTS).risers
    assert len(risers) == 2
    blocks = captured.out.split("\nriser on zone ")[1:]
    assert len(blocks) == 2
    for block, riser in zip(blocks, risers, strict=True):
        lines = block.splitlines()
        size, with_riser_m = riser.riser, riser.carrier_modulus_with_riser_m
        assert size is not None
        assert with_riser_m is not None
        assert lines[0].startswith(f"{riser.zone}: hot spot at (")
        for line in (
            f"  feeds zones: {riser.zone}",
            f"  modulus of zone {riser.zone} without the riser: "
            f"{format_significant(riser.carrier_modulus_m * 1e3)} mm",
            f"  modulus of zone {riser.zone} with the riser on it: "
            f"{format_significant(with_riser_m * 1e3)} mm",
            f"  zone modulus: {format_significant(riser.zone_modulus_m * 1e3)} mm "
            f"(zone {riser.sizing_zone})",
            f"  fed volume: {format_significant(riser.fed_volume_m3 * 1e6)} cm3",
            f"  riser diameter: {format_significant(size.diameter_m * 1e3)} mm",
            f"  riser height: {format_significant(size.height_m * 1e3)} mm",
            f"  riser modulus: {format_significant(size.modulus_m * 1e3)} mm",
            f"  riser volume: {format_significant(size.volume_m3 * 1e6)} cm3",
            "  size decided by: modulus",
            "  feed volume check: sufficient",
        ):
            assert line in lines
    assert "zones without feed: none\n" in captured.out
    assert captured.out.count("  needed because of: neck between zones 1 and 2, modulus as a") == 1
    assert captured.out.count(f"note: {FEEDING_DISTANCE_NOTE}") == 1
    assert captured.err == ""
    assert dumbbell.read_bytes() == before


def test_the_texts_about_the_contact(dumbbell: Path, capsys: pytest.CaptureFixture[str]) -> None:
    def lines(changes: dict[str, str]) -> list[str]:
        assert _main(_argv(dumbbell, VALUES, SOURCES, changes)) == cli.EXIT_OK
        captured = capsys.readouterr()
        assert captured.err == ""
        return [line.strip() for line in captured.out.splitlines()]

    printed = lines({"--cooling-faces": "both"})
    assert (
        "modulus of zone 1 without the riser: 16.0377 mm; not corrected for the contact, because "
        "the bottom of the riser cools"
    ) in printed
    printed = lines({"--margin": "2"})
    assert (
        "no size: with any diameter, a base that lies on zone 1 as a whole takes so much of its "
        "cooling surface that the riser does not keep the margin over it"
    ) in printed
    assert (
        "risers: 2 (zones chosen by the program); no size found for the riser on zone 1, 2"
    ) in printed
    assert "modulus of zone 1 without the riser: 16.0377 mm" in printed
    assert not any(line.startswith("riser diameter") for line in printed)


@pytest.mark.parametrize(
    ("decided_by", "text"), [("feed volume", "the feed volume"), ("modulus", "another zone")]
)
def test_the_reason_for_too_wide_a_base(decided_by: Any, text: str) -> None:
    riser: Any = SimpleNamespace(
        zone=2,
        riser=None,
        feed_volume=None,
        decided_by=decided_by,
        no_size=NoRiserSize(needed_diameter_m=0.09, largest_diameter_m=0.08),
    )
    assert _size_lines(riser) == [
        f"no size: {text} asks for a diameter of 90 mm, but above 80 mm a base that lies on zone 2 "
        "as a whole takes so much of its cooling surface that the riser does not keep the margin "
        "over it"
    ]


def test_the_values_without_a_source_have_one_warning(
    dumbbell: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _main(_argv(dumbbell, VALUES)) == cli.EXIT_OK
    (line,) = capsys.readouterr().err.splitlines()
    assert "these 4 values were given without a source" in line


def test_given_riser_zones(dumbbell: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert _main(_argv(dumbbell, VALUES, SOURCES, {"--riser-zone": "2"})) == cli.EXIT_OK
    captured = capsys.readouterr()
    assert "risers: 1 (zones chosen by --riser-zone)\n" in captured.out
    assert "zones without feed: 1 (no riser is sized for them)\n" in captured.out
    assert "\n  zone 1 is not fed: neck between zones 2 and 1," in captured.out
    assert "warning: zone 1 has no riser of its own" in captured.err

    assert _main(_argv(dumbbell, VALUES, {"--riser-zone": "3"})) == cli.EXIT_USAGE
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "riser zone 3 is not a zone label of the analysis (1 to 2)" in captured.err


@pytest.mark.parametrize("name", list(VALUES))
def test_no_value_has_a_default(
    dumbbell: Path, name: str, capsys: pytest.CaptureFixture[str]
) -> None:
    values = {option: value for option, value in VALUES.items() if option != name}
    assert _main(_argv(dumbbell, values)) == cli.EXIT_USAGE
    captured = capsys.readouterr()
    assert captured.out == ""
    assert name in captured.err


@pytest.mark.parametrize(
    ("options", "message"),
    [
        ({"--margin-basis": "time"}, "--margin-basis time needs --chvorinov-exponent"),
        ({"--chvorinov-exponent": "2"}, "is used only with --margin-basis time"),
        ({"--chvorinov-exponent-source": "key"}, "is given without --chvorinov-exponent"),
    ],
)
def test_the_exponent_goes_with_the_time_basis(
    dumbbell: Path,
    options: dict[str, str],
    message: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert _main(_argv(dumbbell, VALUES, options)) == cli.EXIT_USAGE
    captured = capsys.readouterr()
    assert captured.out == ""
    assert message in captured.err


def test_an_analysis_of_an_older_method_is_refused(
    dumbbell: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    loaded = load_project(dumbbell)
    record = loaded.project.analyses[0]
    old = record.model_copy(update={"version": "4"})
    project = loaded.project.model_copy(update={"analyses": [record, old]})
    path = tmp_path / "two.mrcast"
    save_project(project, path, files=loaded.files)

    assert _main(_argv(path, VALUES, {"--analysis": "2"})) == cli.EXIT_ERROR
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "analysis 2 is not one that has a distance field and was made from" in captured.err

    assert _main(_argv(path, VALUES)) == cli.EXIT_OK  # the last current one
    captured = capsys.readouterr()
    assert "(analysis 1, geometric method)" in captured.out
    assert (
        "note: analysis 2, the last one, has no distance field or is not current, "
        "so analysis 1 is used\n"
    ) in captured.err

    assert _main(_argv(path, VALUES, {"--analysis": "3"})) == cli.EXIT_ERROR
    assert "the project has 2 analyses, no analysis 3" in capsys.readouterr().err

    save_project(loaded.project.model_copy(update={"analyses": [old]}), path, files=loaded.files)
    assert _main(_argv(path, VALUES)) == cli.EXIT_ERROR
    assert "run 'mrf analyze' first" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"version": "99"}, "update mrFOUNDRY"),
        ({"results_file": None}, "run 'mrf analyze' first"),
        ({"modulus": None}, "run 'mrf analyze' first"),
        ({"other_model": True}, "run 'mrf analyze' first"),
        ({"other_model": True, "version": "99"}, "run 'mrf analyze' first"),
    ],
)
def test_an_analysis_that_is_not_current_is_refused(
    dumbbell: Path,
    tmp_path: Path,
    changes: dict[str, Any],
    message: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    loaded = load_project(dumbbell)
    record = loaded.project.analyses[0]
    changes = dict(changes)
    if changes.pop("other_model", False):
        changes["input_model"] = record.input_model.model_copy(update={"sha256": "0" * 64})
    project = loaded.project.model_copy(update={"analyses": [record.model_copy(update=changes)]})
    save_project(project, tmp_path / "p.mrcast", loaded.files)

    assert _main(_argv(tmp_path / "p.mrcast", VALUES)) == cli.EXIT_ERROR
    captured = capsys.readouterr()
    assert captured.out == ""
    assert message in captured.err


@pytest.mark.parametrize(
    "check",
    [
        "predates_grid_checks",
        "analyzed_in_another_size",
        "surface_turned_since_stored",
        "old_distance_analysis_warnings",
    ],
)
def test_every_notice_about_the_analysis_refuses_it(
    dumbbell: Path, check: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    found = f"mrfoundry.app.analysis_version_text.{check}"
    monkeypatch.setattr(found, lambda *args: (object(),))
    assert _main(_argv(dumbbell, VALUES)) == cli.EXIT_ERROR
    assert "run 'mrf analyze' first" in capsys.readouterr().err


def test_the_stored_warnings_are_printed_and_the_last_analysis_is_used(
    dumbbell: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    loaded = load_project(dumbbell)
    record = loaded.project.analyses[0]
    warned = record.model_copy(
        update={"warnings": [AnalysisWarning(code="out_of_range", message="a stored warning")]}
    )
    project = loaded.project.model_copy(update={"analyses": [record, warned]})
    save_project(project, tmp_path / "p.mrcast", loaded.files)

    assert _main(_argv(tmp_path / "p.mrcast", VALUES, SOURCES)) == cli.EXIT_OK
    captured = capsys.readouterr()
    assert "(analysis 2, geometric method)" in captured.out
    assert captured.err == "warning: a stored warning\n"

    assert _main(_argv(tmp_path / "p.mrcast", VALUES, SOURCES, {"--analysis": "1"})) == cli.EXIT_OK
    captured = capsys.readouterr()
    assert "(analysis 1, geometric method)" in captured.out
    assert captured.err == ""


@pytest.mark.parametrize("step", ["import_casting_model_from_project", "analyze_hot_spots"])
def test_the_warnings_of_the_import_and_of_the_zones_are_printed(
    dumbbell: Path, step: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    original = getattr(workflow, step)

    def with_a_warning(*args: Any, **kwargs: Any) -> Any:
        text = "a warning of this step"
        warning = (
            ImportWarning(code=ImportWarningCode.IMPLAUSIBLE_SIZE, message=text)
            if step.startswith("import")
            else AnalysisWarning(code="out_of_range", message=text)
        )
        return dataclasses.replace(original(*args, **kwargs), warnings=(warning,))

    monkeypatch.setattr(workflow, step, with_a_warning)
    assert _main(_argv(dumbbell, VALUES, SOURCES)) == cli.EXIT_OK
    assert capsys.readouterr().err == "warning: a warning of this step\n"


def test_a_gap_on_the_route_is_named(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Cubes of 80 mm and a bar of 40 mm that ends 0.2 mm before the second cube."""
    boxes = [
        ((0.0, 0.0, 0.0), (0.08, 0.08, 0.08)),
        ((0.08, 0.02, 0.02), (0.14, 0.06, 0.06)),
        ((0.1402, 0.0, 0.0), (0.2202, 0.08, 0.08)),
    ]
    boxes_union_mesh(boxes).export(tmp_path / "gap.stl")
    path = tmp_path / "gap.mrcast"
    model = str(tmp_path / "gap.stl")
    assert cli.main(["import", model, "--unit", "m", "-o", str(path)]) == cli.EXIT_OK
    assert cli.main(["analyze", str(path), "--spacing-mm", "2"]) == cli.EXIT_OK
    capsys.readouterr()
    assert _main(_argv(path, VALUES, SOURCES, {"--riser-zone": "1"})) == cli.EXIT_OK
    assert "  zone 2 is not fed: a gap between bodies on its route\n" in capsys.readouterr().out


def test_the_places(dumbbell: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert _main(_argv(dumbbell, VALUES, SOURCES)) == cli.EXIT_OK
    out = capsys.readouterr().out
    loaded = load_project(dumbbell)
    mesh = import_casting_model_from_project(loaded, build_reader_registry()).mesh
    zones = analyze_hot_spots(load_distance_field(loaded, loaded.project.analyses[0]), mesh)
    top = MoldOrientation.from_axis("+z")
    place = place_risers(zones, mesh, propose_risers(zones, INPUTS), top)[2]
    assert isinstance(place, RiserPlace)
    base = ", ".join(f"{value * 1e3:.1f}" for value in place.placement.base_m)
    assert f"  place: center of the base at ({base}) mm, axis (0, 0, 1), " in out
    assert NO_MOLD_TOP not in out

    assert _main(_argv(dumbbell, VALUES, SOURCES, {"--cooling-faces": "both"})) == cli.EXIT_OK
    out = capsys.readouterr().out
    assert out.count("  no place: the riser stands on a neck, whose size is not known\n") == 2


def test_the_file_holds_the_placed_risers(
    dumbbell: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "risers.json"
    argv = _argv(dumbbell, VALUES, SOURCES, {"-o": str(path), "--kind": "blind"})
    before = dumbbell.read_bytes()
    assert _main(argv) == cli.EXIT_OK
    printed = capsys.readouterr()
    (spec,) = load_riser_specs(path)
    assert read_riser_file(path) == (spec,)
    assert (spec.id, spec.kind) == ("zone_2", "blind")
    base = ", ".join(f"{value * 1e3:.1f}" for value in spec.placement.base_m)
    assert f"  place: center of the base at ({base}) mm, " in printed.out
    assert f"  riser diameter: {format_significant(spec.dimensions.body_d_m * 1e3)} mm" in (
        printed.out
    )
    assert printed.out.endswith(f"risers written to {path}: 1\n")
    missing = f"warning: not in {path}, because it has no place: the riser on zone 1\n"
    assert printed.err.endswith(missing)
    assert dumbbell.read_bytes() == before

    assert _main(argv) == cli.EXIT_ERROR
    assert "already exists" in capsys.readouterr().err
    assert _main([*argv, "--force"]) == cli.EXIT_OK


def test_no_file_without_a_placed_riser(
    dumbbell: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "risers.json"
    options = {"-o": str(path), "--kind": "open"}
    on_necks = _argv(dumbbell, VALUES, SOURCES, options, {"--cooling-faces": "both"})
    assert _main(on_necks) == cli.EXIT_ERROR
    printed = capsys.readouterr()
    assert printed.out.count("  no place: ") == 2
    assert printed.err.endswith(f"error: no riser has a place, so {path} was not written\n")
    assert _main(_argv(_without_mold_top(dumbbell, tmp_path), VALUES, SOURCES, options)) == (
        cli.EXIT_ERROR
    )
    assert "the project has no mold top" in capsys.readouterr().err
    assert not path.exists()

    path.write_text("old", encoding="utf-8")
    assert _main([*on_necks, "--force"]) == cli.EXIT_ERROR
    assert "was not written; the file that is there was not changed\n" in capsys.readouterr().err
    assert path.read_text(encoding="utf-8") == "old"


@pytest.mark.parametrize("options", [{"-o": "risers.json"}, {"--kind": "open"}])
def test_the_file_and_the_kind_go_together(
    dumbbell: Path, options: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    assert _main(_argv(dumbbell, VALUES, SOURCES, options)) == cli.EXIT_USAGE
    assert "-o and --kind go together" in capsys.readouterr().err


def test_the_file_goes_into_mrf_risers(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    from mrfoundry.cad import make_t0_solid, write_step
    from mrfoundry.geometry.t0 import cube

    write_step(make_t0_solid(cube(0.1)), tmp_path / "cube.step")
    project, risers = tmp_path / "cube.mrcast", tmp_path / "risers.json"
    assert cli.main(["import", str(tmp_path / "cube.step"), "-o", str(project)]) == cli.EXIT_OK
    assert cli.main(["set-mold", str(project), "--top", "+z"]) == cli.EXIT_OK
    assert cli.main(["analyze", str(project), "--spacing-mm", "4"]) == cli.EXIT_OK
    # A margin of 1, so that the base has room on the cube.
    options = {"--margin": "1.0", "-o": str(risers), "--kind": "open"}
    assert _main(_argv(project, VALUES, SOURCES, options)) == cli.EXIT_OK
    (spec,) = load_riser_specs(risers)
    solid = tmp_path / "with_riser.step"
    capsys.readouterr()
    assert cli.main(["risers", str(project), str(risers), "-o", str(solid)]) == cli.EXIT_OK
    size = spec.dimensions
    volume_cm3 = 1e6 * (0.1**3 + math.pi * size.body_d_m**2 / 4.0 * size.body_h_m)
    assert f"volume: {format_significant(volume_cm3, 4)} cm3" in capsys.readouterr().out


@pytest.mark.parametrize("kind", ["open", "blind"])
def test_an_open_riser_that_ends_too_low_has_a_warning(
    dumbbell: Path,
    tmp_path: Path,
    kind: str,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(workflow, "risers_below_the_top", lambda *_: (2,))
    options = {"-o": str(tmp_path / "risers.json"), "--kind": kind}
    assert _main(_argv(dumbbell, VALUES, SOURCES, options)) == cli.EXIT_OK
    text = "warning: the riser on zone 2 ends below the highest point of the casting, "
    assert (text in capsys.readouterr().err) == (kind == "open")


def test_an_overlap_has_a_warning(
    dumbbell: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(workflow, "overlapping_risers", lambda *_: ((1, 2),))
    assert _main(_argv(dumbbell, VALUES, SOURCES)) == cli.EXIT_OK
    assert "warning: the risers on zones 1 and 2 overlap at their places; " in (
        capsys.readouterr().err
    )


def _without_mold_top(dumbbell: Path, folder: Path) -> Path:
    loaded = load_project(dumbbell)
    casting = loaded.project.casting_model
    assert casting is not None
    without = casting.model_copy(update={"mold_orientation": None})
    path = folder / "no_top.mrcast"
    save_project(
        loaded.project.model_copy(update={"casting_model": without}), path, files=loaded.files
    )
    return path


def test_no_places_without_a_mold_top(
    dumbbell: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = _without_mold_top(dumbbell, tmp_path)
    assert _main(_argv(path, VALUES, SOURCES)) == cli.EXIT_OK
    out = capsys.readouterr().out
    assert out.count(f"{NO_MOLD_TOP}\n") == 1
    assert "  place: " not in out
    assert "  no place: " not in out


@pytest.mark.parametrize(
    ("place", "lines"),
    [
        (NoRiserPlace("no size"), []),
        (
            NoRiserPlace("no flat face"),
            [
                "no place: zone 3 has no flat face that points to the mold top with free space "
                "above it"
            ],
        ),
        (
            NoRiserPlace("too wide", 0.04),
            [
                "no place: the base is too wide for the flat faces of zone 3 that point to the "
                "mold top; the largest that fits has a diameter of 40.0 mm"
            ],
        ),
    ],
)
def test_the_reason_for_no_place(place: NoRiserPlace, lines: list[str]) -> None:
    assert _place_lines(3, place) == lines


def test_a_grid_without_a_modulus_for_the_riser_is_named(
    dumbbell: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    analyze = workflow.analyze_hot_spots

    def with_lost_walls(*args: Any, **kwargs: Any) -> Any:
        analysis = analyze(*args, **kwargs)
        lost = AnalysisWarning(
            code=WarningCode.OUT_OF_RANGE,
            quantity=MODULUS_FOR_RISER_UNKNOWN_QUANTITY,
            value=0.4,
            message="lost",
        )
        first = dataclasses.replace(analysis.zones[0], warnings=(lost,))
        return dataclasses.replace(analysis, zones=(first, *analysis.zones[1:]))

    monkeypatch.setattr(workflow, "analyze_hot_spots", with_lost_walls)
    assert _main(_argv(dumbbell, VALUES, SOURCES)) == cli.EXIT_OK
    out = capsys.readouterr().out
    assert "zones without feed: 1 (no riser is sized for them)\n" in out
    assert f"  zone 1 is not fed: {TOO_COARSE_GRID_REASON}\n" in out

    assert _main(_argv(dumbbell, VALUES, SOURCES, {"--riser-zone": "1"})) == cli.EXIT_ERROR
    assert TOO_COARSE_GRID_REASON in capsys.readouterr().err


def test_a_zone_behind_one_without_a_modulus_has_a_reason() -> None:
    route = SimpleNamespace(gaps=(), zones=(3, 2, 1))
    proposals: Any = SimpleNamespace(
        unfed_zones=(2, 3),
        blocked_by={},
        zones_on_too_coarse_a_grid=(2,),
        routes=SimpleNamespace(route=lambda zone: route),
    )
    assert _unfed_lines(proposals)[1:] == [
        f"  zone 2 is not fed: {TOO_COARSE_GRID_REASON}",
        "  zone 3 is not fed: its route leads through zone 2, for which the voxel grid gives no "
        "modulus for a riser",
    ]


def test_a_neck_with_an_unknown_error_is_not_shown_as_0() -> None:
    neck = NeckModuli(
        near_zone=1,
        far_zone=2,
        neck_modulus_m=0.018,
        zone=2,
        zone_modulus_m=0.016,
        bound_known=False,
    )
    assert _blocked_text(neck) == (
        "neck between zones 1 and 2, modulus as a round bar 18 mm by its measured radius, against "
        "16 mm of zone 2; not counted, because the error of the grid is not known"
    )


def test_a_large_prominence_leaves_one_zone(
    dumbbell: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _main(_argv(dumbbell, VALUES, {"--min-prominence-mm": "40"})) == cli.EXIT_OK
    assert "\nzones: 1\nrisers: 1 " in capsys.readouterr().out


def test_a_fed_zone_names_its_neck(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    boxes = [
        ((0.0, 0.0, 0.0), (0.12, 0.12, 0.12)),
        ((0.12, 0.024, 0.024), (0.18, 0.096, 0.096)),
        ((0.18, 0.02, 0.02), (0.26, 0.1, 0.1)),
    ]
    boxes_union_mesh(boxes).export(tmp_path / "bar.stl")
    path = tmp_path / "bar.mrcast"
    model = str(tmp_path / "bar.stl")
    assert cli.main(["import", model, "--unit", "m", "-o", str(path)]) == cli.EXIT_OK
    assert cli.main(["analyze", str(path), "--spacing-mm", "2"]) == cli.EXIT_OK
    capsys.readouterr()
    assert _main(_argv(path, VALUES, SOURCES)) == cli.EXIT_OK
    captured = capsys.readouterr()
    assert (
        "  feeds zones: 1, 2\n  zone 2 is fed through: neck between zones 1 and 2," in captured.out
    )
    assert "needed because of" not in captured.out
    assert "warning: zone 2 has no riser of its own" in captured.err


def _section() -> str:
    section = CLI_DOC.read_text(encoding="utf-8").split("### `mrf propose-risers`")[1]
    return section.split("\n### ")[0]


def test_docs_show_the_help_of_the_command(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("COLUMNS", "80")
    out = io.StringIO()
    with monkeypatch.context() as patch:
        patch.setattr(sys, "stdout", out)
        with pytest.raises(SystemExit):
            cli._parser().parse_args(["propose-risers", "--help"])
    assert f"$ mrf propose-risers --help\n{out.getvalue()}```" in _section()


def test_the_docs_example_prints_what_the_command_prints(
    dumbbell: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(dumbbell.parent)
    example = _section().replace("\\\n", " ").split("$ mrf propose-risers dumbbell")[1]
    command, rest = f"mrf propose-risers dumbbell{example}".split("\n", 1)
    assert _main(shlex.split(command)[1:]) == cli.EXIT_OK
    captured = capsys.readouterr()
    assert rest.split("```")[0] == captured.out + captured.err
