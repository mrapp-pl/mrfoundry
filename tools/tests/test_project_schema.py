"""Tests for ``tools/export_project_schema.py`` and the committed JSON Schema files."""

import importlib.util
import json
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType
from typing import Any

import jsonschema
import pytest

from mrfoundry.project import (
    CorruptedProjectError,
    UnsupportedSchemaVersionError,
    load_project,
    save_project,
)
from mrfoundry.project.models import (
    CURRENT_SCHEMA_VERSION,
    CastingModelRef,
    Project,
    Provenance,
    ProvenanceStep,
)

TOOL = Path(__file__).resolve().parents[1] / "export_project_schema.py"


def _load_tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("export_project_schema", TOOL)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


tool = _load_tool()


def test_committed_schemas_are_current() -> None:
    assert tool.stale_files() == [], "run: uv run python tools/export_project_schema.py"


def test_output_is_deterministic_lf_and_sorted() -> None:
    first = tool.render_all()
    assert first == tool.render_all()
    for name, text in first.items():
        assert "\r" not in text, name
        assert text == json.dumps(json.loads(text), indent=2, sort_keys=True) + "\n", name


def test_schema_records_current_schema_version() -> None:
    for text in tool.render_all().values():
        assert json.loads(text)["x-mrcast-schema-version"] == CURRENT_SCHEMA_VERSION


def test_every_model_has_a_schema_file() -> None:
    assert sorted(tool.MODELS) == ["project.schema.json", "provenance.schema.json"]
    for name in tool.MODELS:
        assert (tool.SCHEMA_DIR / name).is_file()


def test_stale_file_is_detected_when_a_model_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tool.write_all(tmp_path)
    assert tool.stale_files(tmp_path) == []
    original = tool.build_schema

    def changed(model: type) -> dict[str, Any]:
        schema: dict[str, Any] = original(model)
        schema["properties"]["added_by_test"] = {"type": "string"}
        return schema

    monkeypatch.setattr(tool, "build_schema", changed)
    assert tool.stale_files(tmp_path) == sorted(tool.MODELS)


def _saved_documents(tmp_path: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    """Save a project with provenance via ``save_project`` and read both JSON files back."""
    created = datetime(2026, 12, 7, 10, 0, tzinfo=UTC)
    project = Project(
        name="Bracket T0",
        casting_model=CastingModelRef(
            path="input/bracket.stl", original_units="mm", scale_to_m=1.0e-3
        ),
        alloy_id="placeholder-alloy",
        created_at=created,
        modified_at=created,
    )
    provenance = Provenance(
        tool_versions={"mrfoundry": "0.0.0"},
        steps=[
            ProvenanceStep(
                name="import",
                timestamp=created,
                parameters={"original_units": "mm", "scale_to_m": 1.0e-3},
                outputs=["input/bracket.stl"],
            )
        ],
    )
    path = tmp_path / "sample.mrcast"
    save_project(project, path, {"input/bracket.stl": b"solid"}, provenance=provenance)
    with zipfile.ZipFile(path) as archive:
        return (
            json.loads(archive.read("project.json")),
            json.loads(archive.read("provenance.json")),
        )


def _committed(name: str) -> dict[str, Any]:
    schema: dict[str, Any] = json.loads((tool.SCHEMA_DIR / name).read_text(encoding="utf-8"))
    return schema


def test_saved_documents_validate_against_the_committed_schemas(tmp_path: Path) -> None:
    project_doc, provenance_doc = _saved_documents(tmp_path)
    for name, document in (
        ("project.schema.json", project_doc),
        ("provenance.schema.json", provenance_doc),
    ):
        schema = _committed(name)
        jsonschema.Draft202012Validator.check_schema(schema)
        jsonschema.validate(document, schema, cls=jsonschema.Draft202012Validator)


def test_invalid_documents_fail_validation(tmp_path: Path) -> None:
    project_doc, provenance_doc = _saved_documents(tmp_path)
    validator = jsonschema.Draft202012Validator
    project_schema = _committed("project.schema.json")
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate({**project_doc, "name": ""}, project_schema, cls=validator)
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate({**project_doc, "units": "mm"}, project_schema, cls=validator)
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(
            {**provenance_doc, "steps": [{"name": "import"}]},
            _committed("provenance.schema.json"),
            cls=validator,
        )


def _write_project_with(tmp_path: Path, project_doc: dict[str, Any], name: str) -> Path:
    """Copy the saved sample archive, replacing ``project.json`` with ``project_doc``."""
    source = tmp_path / "sample.mrcast"
    target = tmp_path / name
    with zipfile.ZipFile(source) as old, zipfile.ZipFile(target, "w") as new:
        for item in old.infolist():
            data = old.read(item.filename)
            if item.filename == "project.json":
                data = json.dumps(project_doc).encode("utf-8")
            new.writestr(item.filename, data)
    return target


def test_schema_version_matches_what_load_project_accepts(tmp_path: Path) -> None:
    project_doc, _ = _saved_documents(tmp_path)
    schema = _committed("project.schema.json")
    validator = jsonschema.Draft202012Validator
    assert "schema_version" in schema["required"]

    without_version = {k: v for k, v in project_doc.items() if k != "schema_version"}
    newer = {**project_doc, "schema_version": CURRENT_SCHEMA_VERSION + 1}
    cases: list[tuple[str, dict[str, Any], type[Exception] | None]] = [
        ("missing", without_version, CorruptedProjectError),
        ("newer", newer, UnsupportedSchemaVersionError),
        ("zero", {**project_doc, "schema_version": 0}, UnsupportedSchemaVersionError),
        ("boolean", {**project_doc, "schema_version": True}, CorruptedProjectError),
        ("current", project_doc, None),
        ("oldest", {**project_doc, "schema_version": 1}, None),
    ]
    for label, document, error in cases:
        archive = _write_project_with(tmp_path, document, f"{label}.mrcast")
        schema_errors = list(validator(schema).iter_errors(document))
        if error is None:
            load_project(archive)
            assert schema_errors == [], label
        else:
            with pytest.raises(error):
                load_project(archive)
            assert schema_errors, label


def test_missing_file_is_stale_and_crlf_checkout_is_not(tmp_path: Path) -> None:
    assert tool.stale_files(tmp_path) == sorted(tool.MODELS)
    tool.write_all(tmp_path)
    path = tmp_path / "project.schema.json"
    path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
    assert tool.stale_files(tmp_path) == []
    path.write_bytes(path.read_bytes() + b" ")
    assert tool.stale_files(tmp_path) == ["project.schema.json"]


def test_check_mode_exit_codes(monkeypatch: pytest.MonkeyPatch) -> None:
    assert tool.main(["--check"]) == 0
    monkeypatch.setattr(tool, "stale_files", lambda: ["project.schema.json"])
    assert tool.main(["--check"]) == 1
