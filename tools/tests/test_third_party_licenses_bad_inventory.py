"""``tools/third_party_licenses.py --native-inventory`` names an unreadable inventory."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

TOOL = Path(__file__).resolve().parents[1] / "third_party_licenses.py"


def _load_tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("third_party_licenses", TOOL)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses looks the module up
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def tool() -> ModuleType:
    return _load_tool()


def _never_collect() -> Any:
    raise AssertionError("notices must not be collected for a bad --native-inventory")


@pytest.mark.parametrize(
    ("content", "reason"),
    [
        (None, "No such file or directory"),
        (b"", "not UTF-8 JSON"),
        (b"\xff{}", "not UTF-8 JSON"),
        (b"{}", 'not a JSON object with a "groups" list'),
        (b"[]", 'not a JSON object with a "groups" list'),
        (b'{"groups": "x"}', 'not a JSON object with a "groups" list'),
        (b'{"groups": [1]}', 'groups[0] is not an object with a "files" list'),
        (b'{"groups": [{"files": {}}]}', 'groups[0] is not an object with a "files" list'),
        (b'{"groups": [{"files": [{}]}]}', 'groups[0].files[0] is not an object with a "path"'),
        (b'{"groups": [{"files": [{"path": 1}]}]}', "groups[0].files[0]"),
    ],
)
def test_bad_native_inventory_is_one_error_line_and_writes_nothing(
    tool: ModuleType,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    content: bytes | None,
    reason: str,
) -> None:
    monkeypatch.setattr(tool, "collect_notices", _never_collect)
    inventory = tmp_path / "native-binaries.json"
    if content is not None:
        inventory.write_bytes(content)
    out = tmp_path / "licenses"
    assert tool.main([str(out), "--native-inventory", str(inventory)]) == 1
    captured = capsys.readouterr()
    lines = captured.err.splitlines()
    assert len(lines) == 1
    assert lines[0].startswith(f"error: {inventory}: ")
    assert reason in lines[0]
    assert captured.out == ""
    assert not out.exists()


def test_native_inventory_that_is_a_folder_is_one_error_line(
    tool: ModuleType,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(tool, "collect_notices", _never_collect)
    assert tool.main([str(tmp_path / "out"), "--native-inventory", str(tmp_path)]) == 1
    lines = capsys.readouterr().err.splitlines()
    assert len(lines) == 1
    assert lines[0].startswith(f"error: {tmp_path}: ")


def test_good_native_inventory_reaches_the_bundle_comparison(
    tool: ModuleType,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    good = tool.PackageNotice(
        name="good",
        version="1.0",
        license_expression="MIT",
        license_field=None,
        classifiers=[],
        home_page=None,
    )
    monkeypatch.setattr(tool, "collect_notices", lambda: ([good], []))
    seen: list[dict[str, Any]] = []

    def problems(inventory: dict[str, Any]) -> list[str]:
        seen.append(inventory)
        return ["from inventory"]

    monkeypatch.setattr(tool, "cpython_bundle_file_problems", problems)
    data = {"groups": [{"owner": "(none)", "files": [{"path": "_internal/x.dll"}]}, {"owner": "y"}]}
    inventory = tmp_path / "native-binaries.json"
    inventory.write_text(json.dumps(data), encoding="utf-8")
    assert tool.main([str(tmp_path / "out"), "--native-inventory", str(inventory)]) == 1
    assert seen == [data]
    assert "error: from inventory" in capsys.readouterr().err
