"""``ProvenanceStep.outputs`` holds archive paths, so every entry must be a safe entry name.

The check is :func:`mrfoundry.project.paths.validate_member_name`, the same one that guards
the names of the archive members. A stored project with an unsafe output path is a damaged
file and loads with :class:`~mrfoundry.project.CorruptedProjectError`.
"""

import json
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from mrfoundry.project import (
    CURRENT_SCHEMA_VERSION,
    CorruptedProjectError,
    Provenance,
    ProvenanceStep,
    load_project,
)
from mrfoundry.project.errors import UnsafeArchiveError
from mrfoundry.project.paths import validate_member_name

TIMESTAMP = datetime(2027, 1, 15, 9, 30, tzinfo=UTC)
MODEL_PATH = "input/part.stl"

UNSAFE_OUTPUTS = [
    "",
    "../../etc/passwd",
    "results/../../evil.npz",
    "/etc/passwd",
    "C:/evil.stl",
    "input\\part.stl",
    "results/./field.npz",
    "results//field.npz",
    "input/D:evil.stl",
    "results/a\x00b.npz",
    "results/a\nb.npz",
    "results/NUL.npz",
]

# Every shape of output the workflow writes today: the imported model under ``input/``,
# analysis results under ``results/`` (also after a merge renames them), and CAD files.
VALID_OUTPUTS = [
    "input/part.stl",
    "input/Bracket v2.step",
    "results/analysis_001.npz",
    "results/analysis_002.npz",
    "cad/riser_1.step",
]


def _step(outputs: list[str]) -> ProvenanceStep:
    return ProvenanceStep(name="import", timestamp=TIMESTAMP, outputs=outputs)


@pytest.mark.parametrize("output", UNSAFE_OUTPUTS)
def test_the_unsafe_outputs_are_unsafe_member_names(output: str) -> None:
    # Guards the list above: each value is one the archive member check rejects.
    with pytest.raises(UnsafeArchiveError):
        validate_member_name(output)


@pytest.mark.parametrize("output", UNSAFE_OUTPUTS)
def test_step_rejects_an_unsafe_output(output: str) -> None:
    with pytest.raises(ValidationError, match=r"outputs\.0"):
        _step([output])


def test_step_rejects_the_reported_outputs() -> None:
    with pytest.raises(ValidationError) as caught:
        _step(["../../etc/passwd", ""])

    assert [error["loc"] for error in caught.value.errors()] == [("outputs", 0), ("outputs", 1)]


def test_step_rejects_an_unsafe_output_after_a_safe_one() -> None:
    with pytest.raises(ValidationError, match=r"outputs\.1"):
        _step([MODEL_PATH, "../evil.stl"])


def test_step_accepts_the_outputs_the_workflow_writes() -> None:
    assert _step(VALID_OUTPUTS).outputs == VALID_OUTPUTS
    assert _step([]).outputs == []
    assert ProvenanceStep(name="analysis", timestamp=TIMESTAMP).outputs == []


def test_provenance_round_trips_valid_outputs_through_json() -> None:
    provenance = Provenance(steps=[_step(VALID_OUTPUTS)])

    assert Provenance.model_validate_json(provenance.model_dump_json()) == provenance


def _write(path: Path, outputs: list[str]) -> Path:
    project = {
        "schema_version": CURRENT_SCHEMA_VERSION,
        "name": "Outputs",
        "units": "SI",
        "casting_model": {"path": MODEL_PATH, "original_units": "mm", "scale_to_m": 0.001},
        "alloy_id": None,
        "created_at": TIMESTAMP.isoformat(),
        "modified_at": TIMESTAMP.isoformat(),
        "analyses": [],
    }
    provenance: dict[str, Any] = {
        "tool_versions": {},
        "constants_hash": None,
        "steps": [
            {
                "name": "import",
                "timestamp": TIMESTAMP.isoformat(),
                "parameters": {},
                "outputs": outputs,
            }
        ],
    }
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("project.json", json.dumps(project))
        archive.writestr("provenance.json", json.dumps(provenance))
        archive.writestr(MODEL_PATH, b"solid\nendsolid\n")
    return path


def test_load_accepts_a_stored_safe_output(tmp_path: Path) -> None:
    # Guards the fixture: only the output under test makes it invalid.
    loaded = load_project(_write(tmp_path / "ok.mrcast", [MODEL_PATH]))

    assert loaded.provenance.steps[0].outputs == [MODEL_PATH]


@pytest.mark.parametrize("output", ["../../etc/passwd", "", "/etc/passwd"])
def test_load_rejects_a_stored_unsafe_output_as_a_damaged_project(
    tmp_path: Path, output: str
) -> None:
    path = _write(tmp_path / "unsafe.mrcast", [MODEL_PATH, output])

    with pytest.raises(
        CorruptedProjectError, match=r"provenance\.json does not match the expected schema"
    ) as caught:
        load_project(path)

    assert isinstance(caught.value.__cause__, ValidationError)
