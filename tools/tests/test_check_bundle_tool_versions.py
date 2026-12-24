"""Tests for ``tools/check_bundle_tool_versions.py``."""

import importlib.util
import re
import sys
from pathlib import Path
from types import ModuleType

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOL = REPO_ROOT / "tools" / "check_bundle_tool_versions.py"
WORKFLOW_SRC = REPO_ROOT / "packages" / "mrf-workflow" / "src" / "mrfoundry" / "workflow"


@pytest.fixture(scope="module")
def tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("check_bundle_tool_versions", TOOL)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _bundle(tmp_path: Path, entries: list[str]) -> Path:
    """Make a bundle with one folder per entry; a ``*.dist-info`` folder gets a METADATA."""
    internal = tmp_path / "mrfoundry" / "_internal"
    internal.mkdir(parents=True)
    for entry in entries:
        (internal / entry).mkdir()
        if entry.endswith(".dist-info"):
            name = entry.split("-", 1)[0]
            (internal / entry / "METADATA").write_text(
                f"Metadata-Version: 2.1\nName: {name}\nVersion: 1.0\n", "utf-8"
            )
    return tmp_path / "mrfoundry"


def _all_dist_infos(tool: ModuleType) -> list[str]:
    return [f"{d.replace('-', '_')}-1.0.dist-info" for d in tool.TRACKED_DISTRIBUTIONS]


def _names_in_code(module: str, variable: str) -> set[str]:
    text = (WORKFLOW_SRC / module).read_text(encoding="utf-8")
    match = re.search(rf"^{variable} = \(([^)]*)\)", text, re.MULTILINE)
    assert match is not None, (module, variable)
    names = set(re.findall(r'"([^"]+)"', match.group(1)))
    assert names, (module, variable)
    return names


@pytest.mark.parametrize(
    ("module", "variable"),
    [
        ("model_import.py", "_TRACKED_DISTRIBUTIONS"),
        ("model_import.py", "_STEP_DISTRIBUTIONS"),
        ("distance_analysis.py", "_TRACKED_DISTRIBUTIONS"),
        ("solidification.py", "_TRACKED_DISTRIBUTIONS"),
    ],
)
def test_every_tracked_name_of_the_code_is_listed(
    tool: ModuleType, module: str, variable: str
) -> None:
    assert _names_in_code(module, variable) <= set(tool.TRACKED_DISTRIBUTIONS)


def test_no_name_is_listed_that_the_code_does_not_record(tool: ModuleType) -> None:
    names = (
        _names_in_code("model_import.py", "_TRACKED_DISTRIBUTIONS")
        | _names_in_code("model_import.py", "_STEP_DISTRIBUTIONS")
        | _names_in_code("distance_analysis.py", "_TRACKED_DISTRIBUTIONS")
        | _names_in_code("solidification.py", "_TRACKED_DISTRIBUTIONS")
    )
    assert set(tool.TRACKED_DISTRIBUTIONS) == names


def test_a_bundle_with_every_dist_info_passes(
    tool: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bundle = _bundle(tmp_path, _all_dist_infos(tool))
    assert tool.main([str(bundle)]) == 0
    out = capsys.readouterr().out
    assert "14 of 14 tracked distributions have a dist-info with METADATA, missing: none" in out


def test_the_bundle_of_run_47970751142_fails(
    tool: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    present = [
        "attrs-26.1.0.dist-info",
        "mrf_app-0.0.0.dist-info",
        "mrf_mesh-0.0.0.dist-info",
        "mrf_report-0.0.0.dist-info",
        "numpy-2.5.5.dist-info",
        "pydantic-2.14.4.dist-info",
        "pyvistaqt-0.14.1.dist-info",
        "trimesh-5.2.2.dist-info",
    ]
    bundle = _bundle(tmp_path, present)
    assert tool.main([str(bundle)]) == 1
    err = capsys.readouterr().err
    assert (
        "no *.dist-info/METADATA in _internal for: cadquery-ocp-novtk, edt, mrf-analysis, mrf-cad, "
        "mrf-core, mrf-geometry, mrf-native, mrf-project, mrf-solid, mrf-workflow, scipy"
    ) in err


def test_one_missing_name_is_reported(tool: ModuleType, tmp_path: Path) -> None:
    entries = [e for e in _all_dist_infos(tool) if not e.startswith("scipy")]
    assert tool.check_bundle(_bundle(tmp_path, entries)) == [
        "no *.dist-info/METADATA in _internal for: scipy"
    ]


def test_a_folder_without_a_version_does_not_count(tool: ModuleType, tmp_path: Path) -> None:
    entries = [e for e in _all_dist_infos(tool) if not e.startswith("edt")] + ["edt.dist-info"]
    assert tool.check_bundle(_bundle(tmp_path, entries)) == [
        "no *.dist-info/METADATA in _internal for: edt"
    ]


def test_a_missing_internal_folder_is_one_problem(tool: ModuleType, tmp_path: Path) -> None:
    assert tool.check_bundle(tmp_path) == [f"{tmp_path / '_internal'} does not exist"]


def test_an_empty_dist_info_folder_does_not_count(
    tool: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Issue #1016: ``importlib.metadata.version`` returns None for a folder without METADATA."""
    bundle = _bundle(tmp_path, _all_dist_infos(tool))
    (bundle / "_internal" / "scipy-1.0.dist-info" / "METADATA").unlink()
    assert tool.main([str(bundle)]) == 1
    captured = capsys.readouterr()
    assert "13 of 14 tracked distributions have a dist-info with METADATA, missing: scipy" in (
        captured.out
    )
    assert "error: no *.dist-info/METADATA in _internal for: scipy" in captured.err


def test_every_dist_info_folder_empty_fails(tool: ModuleType, tmp_path: Path) -> None:
    """The evidence of issue #1016: twelve empty folders passed with exit code 0."""
    bundle = _bundle(tmp_path, [])
    for entry in _all_dist_infos(tool):
        (bundle / "_internal" / entry).mkdir()
    assert tool.main([str(bundle)]) == 1


def test_a_plain_file_named_like_a_dist_info_does_not_count(
    tool: ModuleType, tmp_path: Path
) -> None:
    entries = [e for e in _all_dist_infos(tool) if not e.startswith("numpy")]
    bundle = _bundle(tmp_path, entries)
    (bundle / "_internal" / "numpy-1.0.dist-info").write_text("", "utf-8")
    assert tool.check_bundle(bundle) == ["no *.dist-info/METADATA in _internal for: numpy"]


def test_a_metadata_folder_does_not_count(tool: ModuleType, tmp_path: Path) -> None:
    bundle = _bundle(tmp_path, _all_dist_infos(tool))
    metadata = bundle / "_internal" / "edt-1.0.dist-info" / "METADATA"
    metadata.unlink()
    metadata.mkdir()
    assert tool.check_bundle(bundle) == ["no *.dist-info/METADATA in _internal for: edt"]


def test_missing_distributions_reads_the_metadata_of_each_path(
    tool: ModuleType, tmp_path: Path
) -> None:
    bundle = _bundle(tmp_path, _all_dist_infos(tool))
    internal = bundle / "_internal"
    (internal / "trimesh-1.0.dist-info" / "METADATA").unlink()
    assert tool.missing_distributions(internal.iterdir()) == ["trimesh"]


@pytest.mark.parametrize(
    "text",
    ["", "Metadata-Version: 2.1\nName: scipy\n", "Metadata-Version: 2.1\nVersion: \n"],
    ids=["empty", "no-version", "blank-version"],
)
def test_a_metadata_without_a_version_does_not_count(
    tool: ModuleType, tmp_path: Path, text: str
) -> None:
    bundle = _bundle(tmp_path, _all_dist_infos(tool))
    (bundle / "_internal" / "scipy-1.0.dist-info" / "METADATA").write_text(text, "utf-8")
    assert tool.check_bundle(bundle) == ["no *.dist-info/METADATA in _internal for: scipy"]


def test_an_unreadable_metadata_does_not_count(tool: ModuleType, tmp_path: Path) -> None:
    bundle = _bundle(tmp_path, _all_dist_infos(tool))
    (bundle / "_internal" / "edt-1.0.dist-info" / "METADATA").write_bytes(b"Version: \xff\xfe\n")
    assert tool.check_bundle(bundle) == ["no *.dist-info/METADATA in _internal for: edt"]
