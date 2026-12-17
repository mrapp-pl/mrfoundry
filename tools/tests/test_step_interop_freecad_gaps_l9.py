"""Coverage gaps (round 3, L9) for ``tools/step_interop_freecad.py``: the CLI helpers and ``run``.

FreeCAD is replaced by a fake ``_run_freecad`` that returns a measurement; ``mrf`` is replaced by
a fake that only writes the files the next step expects. The STEP files of the models are real
(``write_step`` and ``shape_signature`` run on the OCP shapes from ``_models``).
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from mrfoundry.cad import STEP_VERIFY_RTOL

TOOL = Path(__file__).resolve().parents[1] / "step_interop_freecad.py"


@pytest.fixture(scope="module")
def tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("step_interop_freecad", TOOL)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault(spec.name, module)
    spec.loader.exec_module(module)
    return sys.modules[spec.name]


def _completed(
    returncode: int, stdout: str = "", stderr: str = ""
) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(args=[], returncode=returncode, stdout=stdout, stderr=stderr)


def test_mrf_returns_stdout_and_runs_the_cli_module(
    tool: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[list[str]] = []

    def fake_run(command: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        calls.append(command)
        return _completed(0, stdout="written\n")

    monkeypatch.setattr(tool.subprocess, "run", fake_run)
    assert tool._mrf("import", "a.step", "-o", "b.mrcast") == "written\n"
    assert calls == [
        [sys.executable, "-m", "mrfoundry.app.cli", "import", "a.step", "-o", "b.mrcast"]
    ]


def test_mrf_raises_with_the_failing_subcommand_and_exit_code(
    tool: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tool.subprocess, "run", lambda *a, **k: _completed(2, stderr="boom"))
    with pytest.raises(RuntimeError, match="mrf export-step failed with exit code 2"):
        tool._mrf("export-step", "p.mrcast", "-o", "out.step")


def test_run_freecad_passes_files_and_paths_in_the_environment(
    tool: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("QT_QPA_PLATFORM", raising=False)
    result = tmp_path / "result.json"
    seen: dict[str, Any] = {}

    def fake_run(
        command: list[str], env: dict[str, str], **_: Any
    ) -> subprocess.CompletedProcess[str]:
        seen["command"] = command
        seen["env"] = env
        result.write_text(json.dumps({"freecad_version": "1.0"}), encoding="utf-8")
        return _completed(0)

    monkeypatch.setattr(tool.subprocess, "run", fake_run)
    files = [tmp_path / "a.step", tmp_path / "b.step"]
    data = tool._run_freecad("freecadcmd-x", files, tmp_path / "out", result)

    assert data == {"freecad_version": "1.0"}
    assert seen["command"] == ["freecadcmd-x", str(tool.PROBE)]
    assert seen["env"]["STEP_INTEROP_FILES"] == f"{files[0]}{tool.os.pathsep}{files[1]}"
    assert seen["env"]["STEP_INTEROP_OUT_DIR"] == str(tmp_path / "out")
    assert seen["env"]["STEP_INTEROP_RESULT"] == str(result)
    assert seen["env"]["QT_QPA_PLATFORM"] == "offscreen"


def test_run_freecad_keeps_a_platform_set_by_the_caller(
    tool: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("QT_QPA_PLATFORM", "windows")
    result = tmp_path / "result.json"
    seen: dict[str, Any] = {}

    def fake_run(
        command: list[str], env: dict[str, str], **_: Any
    ) -> subprocess.CompletedProcess[str]:
        seen["platform"] = env["QT_QPA_PLATFORM"]
        result.write_text("{}", encoding="utf-8")
        return _completed(0)

    monkeypatch.setattr(tool.subprocess, "run", fake_run)
    tool._run_freecad("freecadcmd", [], tmp_path, result)
    assert seen["platform"] == "windows"


def test_run_freecad_fails_without_a_result_file(
    tool: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(tool.subprocess, "run", lambda *a, **k: _completed(0))
    with pytest.raises(RuntimeError, match="no result file"):
        tool._run_freecad("freecadcmd", [], tmp_path, tmp_path / "missing.json")


def test_run_freecad_fails_on_a_non_zero_exit_even_with_a_result_file(
    tool: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    result = tmp_path / "result.json"
    result.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(tool.subprocess, "run", lambda *a, **k: _completed(1))
    with pytest.raises(RuntimeError, match="exit code 1"):
        tool._run_freecad("freecadcmd", [], tmp_path, result)


def test_signature_reads_solids_faces_and_volume(tool: ModuleType, tmp_path: Path) -> None:
    from mrfoundry.cad import shape_signature, write_step

    shape = tool._models()["box_with_cylinder"]
    path = tmp_path / "box.step"
    write_step(shape, path, verify=True)
    expected = shape_signature(shape)
    read_back = tool._signature(path)
    assert read_back["solids"] == expected.solids
    assert read_back["faces"] == expected.faces
    # The volume comes back through the STEP file, so it is compared within the repository bound.
    assert read_back["volume_m3"] == pytest.approx(expected.volume_m3, rel=STEP_VERIFY_RTOL)


# --- run(): full control flow with fake mrf and FreeCAD -----------------------------------


@pytest.fixture
def fake_pipeline(
    tool: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> dict[str, Any]:
    """Patch ``_mrf``, ``_run_freecad`` and ``_signature``; FreeCAD reports the true values."""
    from mrfoundry.cad import shape_signature

    expected = {name: shape_signature(shape) for name, shape in tool._models().items()}
    state: dict[str, Any] = {
        "mrf_calls": [],
        "freecad_volume_scale": 1.0,
        "back_faces_offset": 0,
        "expected": expected,
    }

    def fake_mrf(*args: str) -> str:
        state["mrf_calls"].append(args)
        if args[0] == "import":
            Path(args[args.index("-o") + 1]).write_text("project", encoding="utf-8")
        elif args[0] == "export-step":
            Path(args[args.index("-o") + 1]).write_text("step", encoding="utf-8")
        return ""

    def fake_run_freecad(
        freecadcmd: str, files: list[Path], out_dir: Path, result: Path
    ) -> dict[str, Any]:
        records = []
        for file in files:
            sig = expected[file.name.split(".")[0]]
            records.append(
                {
                    "file": str(file),
                    "solids": sig.solids,
                    "faces": sig.faces,
                    "volume_m3": sig.volume_m3 * state["freecad_volume_scale"],
                    "written": str(out_dir / file.name),
                }
            )
        state["freecad_cmd"] = freecadcmd
        return {"freecad_version": "1.0", "freecad_build": "b1", "files": records}

    def fake_signature(path: Path) -> dict[str, Any]:
        sig = expected[path.name.split(".")[0]]
        return {
            "solids": sig.solids,
            "faces": sig.faces + state["back_faces_offset"],
            "volume_m3": sig.volume_m3,
        }

    monkeypatch.setattr(tool, "_mrf", fake_mrf)
    monkeypatch.setattr(tool, "_run_freecad", fake_run_freecad)
    monkeypatch.setattr(tool, "_signature", fake_signature)
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    return state


def test_run_passes_and_writes_both_reports(
    tool: ModuleType, fake_pipeline: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    work = tmp_path / "work"

    assert tool.run(work, "freecadcmd-x") == 0

    n_models = len(fake_pipeline["expected"])
    report = json.loads((work / "report.json").read_text(encoding="utf-8"))
    assert report["freecad"] == "1.0 (build b1)"
    assert report["rtol"] == STEP_VERIFY_RTOL
    # Forward (ours -> FreeCAD) and reverse (FreeCAD -> ours) rows, one per file and schema.
    checks = [row["check"] for row in report["rows"]]
    assert checks.count("ours -> FreeCAD") == 2 * n_models
    assert checks.count("FreeCAD -> ours") == 2 * n_models
    assert all(row["problems"] == [] for row in report["rows"])
    assert fake_pipeline["freecad_cmd"] == "freecadcmd-x"

    markdown = (work / "report.md").read_text(encoding="utf-8")
    assert markdown.startswith("## STEP interoperability with FreeCAD")
    assert "FreeCAD 1.0 (build b1)" in markdown
    assert "| FAIL" not in markdown
    assert summary.read_text(encoding="utf-8") == markdown


def test_run_asks_mrf_for_each_import_and_schema(
    tool: ModuleType, fake_pipeline: dict[str, Any], tmp_path: Path
) -> None:
    tool.run(tmp_path / "work", "freecad")
    calls = fake_pipeline["mrf_calls"]
    n_models = len(fake_pipeline["expected"])
    imports = [c for c in calls if c[0] == "import"]
    exports = [c for c in calls if c[0] == "export-step"]
    # Import: one per model (the STEP source) plus one per FreeCAD-written file (2 per model).
    assert len(imports) == 3 * n_models
    # Export: two schemas per model for "ours", then one reverse export per FreeCAD-written file.
    ours = [c for c in exports if "--schema" in c]
    reverse = [c for c in exports if "--schema" not in c]
    assert len(ours) == 2 * n_models
    assert len(reverse) == 2 * n_models
    assert sorted({c[c.index("--schema") + 1] for c in ours}) == ["AP214", "AP242"]
    # Every export names its STEP file with -o, not the older positional output.
    assert all(len(c) > 3 and c[2] == "-o" for c in exports)


def test_run_fails_when_freecad_volume_is_off(
    tool: ModuleType, fake_pipeline: dict[str, Any], tmp_path: Path
) -> None:
    fake_pipeline["freecad_volume_scale"] = 1.5
    work = tmp_path / "work"

    assert tool.run(work, "freecad") == 1

    report = json.loads((work / "report.json").read_text(encoding="utf-8"))
    failed = [row for row in report["rows"] if row["problems"]]
    # Only the forward check sees the FreeCAD measurement; every FreeCAD-measured file fails.
    assert len(failed) == 2 * len(fake_pipeline["expected"])
    assert {row["check"] for row in failed} == {"ours -> FreeCAD"}
    assert all(problem.startswith("volume:") for row in failed for problem in row["problems"])
    assert "FAIL: volume:" in (work / "report.md").read_text(encoding="utf-8")


def test_run_reverse_check_reports_a_face_count_mismatch(
    tool: ModuleType, fake_pipeline: dict[str, Any], tmp_path: Path
) -> None:
    fake_pipeline["back_faces_offset"] = 1
    work = tmp_path / "work"

    assert tool.run(work, "freecad") == 1

    report = json.loads((work / "report.json").read_text(encoding="utf-8"))
    failed = [row for row in report["rows"] if row["problems"]]
    assert len(failed) == 2 * len(fake_pipeline["expected"])
    assert {row["check"] for row in failed} == {"FreeCAD -> ours"}
    assert all(problem.startswith("faces:") for row in failed for problem in row["problems"])


def test_main_dispatches_the_run_command(
    tool: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    received: list[tuple[Path, str]] = []

    def fake_run(work: Path, freecadcmd: str) -> int:
        received.append((work, freecadcmd))
        return 7

    monkeypatch.setattr(tool, "run", fake_run)
    monkeypatch.setattr(tool.shutil, "which", lambda name: name)
    assert tool.main(["run", str(tmp_path / "w"), "--freecadcmd", "fc.exe"]) == 7
    assert received == [(tmp_path / "w", "fc.exe")]


def test_main_defaults_the_freecad_command(
    tool: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    received: list[str] = []

    def fake_run(work: Path, freecadcmd: str) -> int:
        received.append(freecadcmd)
        return 0

    monkeypatch.setattr(tool, "run", fake_run)
    monkeypatch.setattr(tool.shutil, "which", lambda name: name)
    assert tool.main(["run", str(tmp_path)]) == 0
    assert received == ["freecadcmd"]
