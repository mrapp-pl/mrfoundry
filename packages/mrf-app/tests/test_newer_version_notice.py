"""Results that a later version of the program stored are named as such (issue #2580).

The advice is to update the program. To run the analysis again here would replace them by the
result of an older method.
"""

import json
import zipfile
from pathlib import Path

import pytest
import trimesh

from mrfoundry.analysis.distance_analysis import ANALYSIS_VERSION
from mrfoundry.analysis.modulus import MODULUS_METHOD_VERSION
from mrfoundry.app import cli
from mrfoundry.app.analysis_version_text import (
    newer_analysis_version,
    newer_distance_analysis_warnings,
)
from mrfoundry.app.modulus_text import newer_modulus_version
from mrfoundry.app.report_export import render_loaded_report_html
from mrfoundry.project import load_project

NEWER_ANALYSIS = str(int(ANALYSIS_VERSION) + 1)
NEWER_MODULUS = str(int(MODULUS_METHOD_VERSION) + 1)
CLI_NOTES = [
    f"  analysis note: computed with a newer version of mrFOUNDRY (distance analysis "
    f"v{NEWER_ANALYSIS}, this program v{ANALYSIS_VERSION}); update mrFOUNDRY",
    f"  modulus note: computed with a newer version of mrFOUNDRY (modulus method "
    f"v{NEWER_MODULUS}, this program v{MODULUS_METHOD_VERSION}); update mrFOUNDRY",
]
STEP_6 = "workflow step 6 modulus_analysis: "


@pytest.fixture(scope="module")
def analyzed(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """An invented ball, analyzed by this program."""
    folder = tmp_path_factory.mktemp("ball")
    stl, project = folder / "ball.stl", folder / "ball.mrcast"
    trimesh.creation.icosphere(subdivisions=2, radius=30.0).export(stl)
    assert cli.main(["import", str(stl), "-o", str(project)]) == cli.EXIT_OK
    assert cli.main(["analyze", str(project), "--spacing-mm", "6"]) == cli.EXIT_OK
    return project


def _with_versions(source: Path, target: Path, analysis: str, modulus: str) -> Path:
    with zipfile.ZipFile(source) as old, zipfile.ZipFile(target, "w") as new:
        for name in old.namelist():
            content = old.read(name)
            if name == "project.json":
                data = json.loads(content)
                data["analyses"][0]["version"] = analysis
                data["analyses"][0]["modulus"]["version"] = modulus
                content = json.dumps(data).encode()
            new.writestr(name, content)
    return target


@pytest.fixture
def newer(analyzed: Path, tmp_path: Path) -> Path:
    return _with_versions(analyzed, tmp_path / "newer.mrcast", NEWER_ANALYSIS, NEWER_MODULUS)


def _info(project: Path, capsys: pytest.CaptureFixture[str]) -> list[str]:
    capsys.readouterr()
    assert cli.main(["info", str(project)]) == cli.EXIT_OK
    return capsys.readouterr().out.splitlines()


def _notes(lines: list[str]) -> list[str]:
    return [line for line in lines if " note: " in line]


def _report(project: Path) -> str:
    return render_loaded_report_html(load_project(project), "0" * 64, "html")


def test_the_helpers_report_a_newer_version_only(newer: Path, analyzed: Path) -> None:
    record = load_project(newer).project.analyses[0]
    assert newer_analysis_version(record) == NEWER_ANALYSIS
    assert newer_modulus_version(record.modulus) == NEWER_MODULUS
    assert len(newer_distance_analysis_warnings(record)) == 1

    current = load_project(analyzed).project.analyses[0]
    old = current.model_copy(update={"version": "4"})
    for fine in (current, old, None):
        assert newer_analysis_version(fine) is None
        assert newer_distance_analysis_warnings(fine) == ()
    assert current.modulus is not None
    for modulus in (current.modulus, current.modulus.model_copy(update={"version": "1"}), None):
        assert newer_modulus_version(modulus) is None


def test_info_advises_to_update_the_program(
    newer: Path, analyzed: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lines = _info(newer, capsys)
    assert _notes(lines) == CLI_NOTES
    assert lines[lines.index(CLI_NOTES[0]) - 1].startswith("  analysis: ")
    assert lines[lines.index(CLI_NOTES[1]) - 1].startswith("  modulus: ")
    assert f"{STEP_6}done" in lines
    assert not any("again" in line or "rerun" in line for line in lines)

    # Everything else reads as for the current version.
    versioned = ("  analysis: ", STEP_6)
    rest = [line for line in lines if line not in CLI_NOTES and not line.startswith(versioned)]
    current = [line for line in _info(analyzed, capsys) if not line.startswith(versioned)]
    assert rest == current


@pytest.mark.parametrize(
    ("analysis", "modulus", "notes"),
    [
        (NEWER_ANALYSIS, MODULUS_METHOD_VERSION, CLI_NOTES[:1]),
        (ANALYSIS_VERSION, NEWER_MODULUS, CLI_NOTES[1:]),
        (ANALYSIS_VERSION, MODULUS_METHOD_VERSION, []),
    ],
)
def test_each_version_has_its_own_note(
    analyzed: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    analysis: str,
    modulus: str,
    notes: list[str],
) -> None:
    project = _with_versions(analyzed, tmp_path / "p.mrcast", analysis, modulus)
    lines = _info(project, capsys)
    assert _notes(lines) == notes
    assert f"{STEP_6}done" in lines
    report = _report(project)
    assert report.count("computed with a newer version of mrFOUNDRY") == len(notes)


def test_the_report_advises_to_update_the_program(newer: Path) -> None:
    report = _report(newer)
    for name, method, stored, current in (
        ("Analysis", "distance analysis", NEWER_ANALYSIS, ANALYSIS_VERSION),
        ("Modulus", "modulus method", NEWER_MODULUS, MODULUS_METHOD_VERSION),
    ):
        assert (
            f"<th>{name} note</th><td>computed with a newer version of mrFOUNDRY ({method} "
            f"v{stored}, the program that made this report has v{current}); update mrFOUNDRY</td>"
        ) in report
    assert "run the analysis again" not in report
