"""What the window of the simulation says where ``mrf solidify`` says the same, for the same files.

The notes on risers that were solid before the casting, the volume of the casting on the grid
beside that of its model, and what set the voxel size. The expected numbers are those that the
command prints. Every value is FICTITIOUS.
"""

from __future__ import annotations

import importlib
import shutil
import sys
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
import trimesh
from PySide6.QtWidgets import QApplication

from mrfoundry.app import cli
from mrfoundry.app.cli_solidify import _SPACING_SOURCE_TEXTS
from mrfoundry.app.languages import LanguageSwitcher, language_decimal_point
from mrfoundry.app.solidification_dialog_texts import outcome_lines, preview_lines
from mrfoundry.app.solidification_job import (
    SolidificationRequest,
    solidification_estimate_job,
    solidification_run_job,
)
from mrfoundry.app.solidification_preview import solidification_preview_job

_TESTS_DIRECTORY = str(Path(__file__).resolve().parent)
if _TESTS_DIRECTORY not in sys.path:
    sys.path.append(_TESTS_DIRECTORY)
helpers = importlib.import_module("solidification_dialog_helpers")
fake = helpers.fake

Shown = Callable[[str], list[str]]

_RISER = """
[[bodies]]
name = "{name}"
role = "riser"
file = "{name}.stl"
unit = "mm"
"""


@pytest.fixture(scope="module")
def made(tmp_path_factory: pytest.TempPathFactory) -> Any:
    return helpers.Bench(tmp_path_factory.mktemp("made") / "work").make()


@pytest.fixture
def bench(made: Any, tmp_path: Path) -> Any:
    return helpers.Bench(Path(shutil.copytree(made.folder, tmp_path / "work")))


@pytest.fixture
def switcher(qapp: QApplication) -> Iterator[LanguageSwitcher]:
    switcher = LanguageSwitcher(qapp)
    yield switcher
    switcher.set_language("en")


def _model(bench: Any, *solids: trimesh.Trimesh) -> None:
    """Make the project of the casting ``solids``."""
    model = bench.folder / "other.stl"
    trimesh.util.concatenate(solids).export(model)  # type: ignore[no-untyped-call]
    for args in (
        ("import", model, "-o", bench.project, "--unit", "mm", "--force"),
        ("set-alloy", bench.project, "--alloy", fake.ALLOY, "--profile", bench.profile),
    ):
        assert cli.main([str(arg) for arg in args]) == cli.EXIT_OK


def _risers(bench: Any, **bounds: tuple[tuple[float, ...], tuple[float, ...]]) -> str:
    """Write a model for each riser; return their part of the input file."""
    for name, box in bounds.items():
        trimesh.creation.box(bounds=box).export(bench.folder / f"{name}.stl")
    return "".join(_RISER.format(name=name) for name in bounds)


def _command(bench: Any, capsys: pytest.CaptureFixture[str], *options: str) -> list[str]:
    capsys.readouterr()
    args = ("solidify", bench.project, "--inputs", bench.inputs, "--profile", bench.profile)
    code = cli.main([str(arg) for arg in (*args, *options)])
    out, err = capsys.readouterr()
    assert code == cli.EXIT_OK, err
    return out.splitlines()


def _value(lines: list[str], label: str) -> str:
    (value,) = [line.removeprefix(label) for line in lines if line.startswith(label)]
    return value


def _estimate(bench: Any, switcher: LanguageSwitcher) -> Shown:
    """The lines of the estimate in a language."""
    request = SolidificationRequest(bench.project, bench.inputs, bench.profile)
    preview = solidification_preview_job(request)(lambda _stage: None)

    def shown(language: str) -> list[str]:
        switcher.set_language(language)
        return preview_lines(preview, language_decimal_point(language))

    return shown


def _shown_notes(lines: list[str]) -> list[str]:
    lines = [line.removeprefix("• ") for line in lines]
    return [line for line in lines if "it feeds nothing" in line or "nie zasila" in line]


# --- the result -----------------------------------------------------------------------------


@pytest.mark.parametrize("castings", [1, 2])
def test_the_result_names_the_risers_that_the_command_names(
    bench: Any, switcher: LanguageSwitcher, capsys: pytest.CaptureFixture[str], castings: int
) -> None:
    large = trimesh.creation.box(bounds=((0, 0, 0), (40, 40, 40)))
    small = trimesh.creation.box(bounds=((60, 0, 0), (80, 20, 20)))
    _model(bench, *(large, small)[:castings])
    text = fake.INPUTS + _risers(
        bench,
        small=((0, 0, 40), (10, 10, 50)),
        late=((-10, -10, -60), (50, 50, 0)),
        pin=((1, 30, 40), (2, 31, 41)),  # lies between the centers of the voxels
    )
    bench.write(text)
    # The voxels of the command and the window are the same, and so is every time.
    printed = _command(bench, capsys, "--no-file", "--yes")
    request = SolidificationRequest(bench.project, bench.inputs, bench.profile)
    estimate = solidification_estimate_job(request)(lambda _stage: None)

    for language in ("en", "pl"):
        switcher.set_language(language)
        job = solidification_run_job(
            estimate,
            bench.folder / f"{language}.h5",
            decimal_point=language_decimal_point(language),
        )
        found = _shown_notes(outcome_lines(job(lambda _stage: None)))

        assert found == helpers.notes_of(printed, language)
        assert len(found) == 1
        assert "(small)" in found[0]
        assert ("separate bodies" in found[0] or "oddzielne bryły" in found[0]) == (castings == 2)


# --- the estimate ---------------------------------------------------------------------------


def _both(bench: Any, switcher: LanguageSwitcher, label: str, polish: str) -> tuple[str, str]:
    """The value of a line of the estimate, in English and in Polish."""
    shown = _estimate(bench, switcher)
    return _value(shown("en"), f"• {label}: "), _value(shown("pl"), f"• {polish}: ")


@pytest.mark.parametrize(
    ("radius_mm", "height_mm", "spacing_m"),
    [
        (21.0, 33.0, 0.005),  # far enough from the model to tell which volume is the reference
        (143.0, 277.0, 0.03),  # a model volume of more than four digits, as mrf info writes it
    ],
)
def test_the_estimate_compares_the_volume_with_the_model_as_the_command_does(
    bench: Any,
    switcher: LanguageSwitcher,
    capsys: pytest.CaptureFixture[str],
    radius_mm: float,
    height_mm: float,
    spacing_m: float,
) -> None:
    _model(bench, trimesh.creation.cylinder(radius=radius_mm, height=height_mm, sections=64))
    bench.write(fake.INPUTS.replace("spacing_m = 0.005", f"spacing_m = {spacing_m}"))
    printed = _value(
        _command(bench, capsys, "--estimate-only"), "casting volume on the voxel grid: "
    )
    grid, text = printed.split(" cm3, ")
    text, counted = text.removesuffix(" cm3 of metal").split(" cm3; the run counts ")
    difference, model = text.split(" % from the model volume of ")

    english, polish = _both(
        bench, switcher, "Casting volume in voxels", "Objętość odlewu w wokselach"
    )

    assert english == (
        f"{grid} cm³, {difference} % from the model volume of {model} cm³; the run counts "
        f"{counted} cm³ of metal"
    )
    grid, difference, model, counted = (
        text.replace(".", ",") for text in (grid, difference, model, counted)
    )
    assert polish == (
        f"{grid} cm³, {difference} % względem objętości modelu {model} cm³; symulacja liczy "
        f"{counted} cm³ metalu"
    )


def test_the_estimate_says_that_the_volume_of_the_model_is_not_known(
    bench: Any, switcher: LanguageSwitcher, capsys: pytest.CaptureFixture[str]
) -> None:
    # Two blocks that overlap: the surface counts the common part twice.
    _model(
        bench,
        trimesh.creation.box(bounds=((0, 0, 0), (40, 40, 40))),
        trimesh.creation.box(bounds=((20, 0, 0), (60, 40, 40))),
    )
    bench.write(fake.INPUTS)
    printed = _value(
        _command(bench, capsys, "--estimate-only"), "casting volume on the voxel grid: "
    )
    assert printed == "96 cm3; volume of the model not available (see the warnings)"

    assert _both(bench, switcher, "Casting volume in voxels", "Objętość odlewu w wokselach") == (
        "96 cm³; the volume of the model is not known (see the warnings)",
        "96 cm³; objętość modelu nie jest znana (zobacz ostrzeżenia)",
    )


@pytest.mark.parametrize("model_m3", [None, 0.0, -1.0e-6])
def test_a_model_volume_that_mrf_info_withholds_is_not_compared(
    bench: Any, switcher: LanguageSwitcher, model_m3: float | None
) -> None:
    bench.write(fake.INPUTS)
    request = SolidificationRequest(bench.project, bench.inputs, bench.profile)
    preview = solidification_preview_job(request)(lambda _stage: None)
    assert preview.prepared is not None
    changed = replace(preview, prepared=replace(preview.prepared, model_volume_m3=model_m3))
    switcher.set_language("en")
    assert _value(preview_lines(changed, "."), "• Casting volume in voxels: ") == (
        "64 cm³; the volume of the model is not known (see the warnings)"
    )


def test_a_run_that_counts_every_voxel_as_full_says_so(
    bench: Any, switcher: LanguageSwitcher
) -> None:
    for switch, shown in (("", False), ("metal_contents = false\n", True)):
        bench.write(switch + fake.INPUTS)
        request = SolidificationRequest(bench.project, bench.inputs, bench.profile)
        preview = solidification_preview_job(request)(lambda _stage: None)
        for language, text in (
            ("en", "Every metal voxel counts as full."),
            ("pl", "Każdy woksel metalu liczy się jako pełny."),
        ):
            switcher.set_language(language)
            assert any(text in line for line in preview_lines(preview, ".")) is shown


@pytest.mark.parametrize(
    ("spacing", "source", "english", "polish"),
    [
        ("spacing_m = 0.005\n", "given", "", ""),
        ("", "cell_budget", " (from the cell budget)", " (z docelowej liczby komórek)"),
        (
            "thinnest_wall_m = 0.002\n",
            "thinnest_wall",
            " (from the thinnest wall)",
            " (z najcieńszej ścianki)",
        ),
    ],
)
def test_the_estimate_says_what_set_the_voxel_size_as_the_command_does(
    bench: Any,
    switcher: LanguageSwitcher,
    capsys: pytest.CaptureFixture[str],
    spacing: str,
    source: str,
    english: str,
    polish: str,
) -> None:
    bench.write(fake.INPUTS.replace("spacing_m = 0.005\n", spacing))
    printed = _value(_command(bench, capsys, "--estimate-only"), "voxel size: ")
    assert printed.endswith(f" mm{english}")
    assert ("(" in printed) == (source != "given")

    in_english, in_polish = _both(bench, switcher, "Voxel size", "Rozmiar woksela")

    assert in_english.endswith(f" mm{english}")
    assert in_polish == in_english.removesuffix(english).replace(".", ",") + polish


@pytest.mark.parametrize(
    ("preparation_s", "english", "polish"),
    [(7.6, "7.6 s", "7,6 s"), (72.0, "72 s (1.2 min)", "72 s (1,2 min)")],
)
def test_the_estimate_says_that_the_preparation_comes_on_top_of_the_duration(
    bench: Any,
    switcher: LanguageSwitcher,
    capsys: pytest.CaptureFixture[str],
    preparation_s: float,
    english: str,
    polish: str,
) -> None:
    bench.write(fake.INPUTS)
    request = SolidificationRequest(bench.project, bench.inputs, bench.profile)
    preview = solidification_preview_job(request)(lambda _stage: None)
    changed = replace(preview, preparation_s=preparation_s)

    for language, duration, text, memory in (
        (
            "en",
            "• Duration on this computer: ",
            "• Before the simulation, the model is prepared again. That comes on top of the "
            f"duration: about {english}, as for this estimate.",
            "more than 3 GB for 1.3 million triangles",
        ),
        (
            "pl",
            "• Czas obliczeń na tym komputerze: ",
            "• Przed symulacją model jest przygotowywany ponownie. Ten czas trzeba dodać do czasu "
            f"obliczeń: około {polish}, jak przy tym oszacowaniu.",
            "ponad 3 GB dla 1,3 miliona trójkątów",
        ),
    ):
        switcher.set_language(language)
        lines = preview_lines(changed, language_decimal_point(language))
        assert lines[lines.index(text) - 1].startswith(duration)  # next to it, and apart from it
        assert len([line for line in lines if memory in line]) == 1

    # The command prepares the model only once.
    assert not [line for line in _command(bench, capsys, "--estimate-only") if "again" in line]


def test_the_window_has_a_text_for_everything_that_can_set_the_voxel_size(
    bench: Any, switcher: LanguageSwitcher
) -> None:
    bench.write(fake.INPUTS)
    request = SolidificationRequest(bench.project, bench.inputs, bench.profile)
    preview = solidification_preview_job(request)(lambda _stage: None)
    assert preview.prepared is not None
    polish = set()
    for source, text in _SPACING_SOURCE_TEXTS.items():
        changed = replace(preview, prepared=replace(preview.prepared, spacing_source=source))
        switcher.set_language("en")
        assert _value(preview_lines(changed, "."), "• Voxel size: ") == f"5 x 5 x 5 mm{text}"
        switcher.set_language("pl")
        polish.add(_value(preview_lines(changed, ","), "• Rozmiar woksela: "))
    assert len(polish) == len(_SPACING_SOURCE_TEXTS)
    assert "5 x 5 x 5 mm (z limitu liczby komórek)" in polish
