"""Tests for ``tools/export_project_schema.py`` and the committed JSON Schema files."""

import importlib.util
import json
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from mrfoundry.project.models import CURRENT_SCHEMA_VERSION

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
