"""``tools/sbom_native.py`` names an unreadable inventory or output instead of a traceback."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

import pytest

TOOL = Path(__file__).resolve().parents[1] / "sbom_native.py"
SHA = "ab" * 32


def _load_tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("sbom_native", TOOL)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault(spec.name, module)
    spec.loader.exec_module(module)
    return sys.modules[spec.name]


tool = _load_tool()

GOOD_FILE = {"path": "_internal/python313.dll", "size": 10, "sha256": SHA}


@pytest.mark.parametrize(
    ("content", "reason"),
    [
        (b"", "not UTF-8 JSON"),
        (b"{not json", "not UTF-8 JSON"),
        (b"\xff\xfe{}", "not UTF-8 JSON"),
        (b"{}", 'not a JSON object with a "groups" list'),
        (b"[]", 'not a JSON object with a "groups" list'),
        (b'{"groups": {}}', 'not a JSON object with a "groups" list'),
        (b'{"groups": [1]}', 'groups[0] is not an object with an "owner" string'),
        (b'{"groups": [{"files": []}]}', 'groups[0] is not an object with an "owner" string'),
        (b'{"groups": [{"owner": "(none)"}]}', 'groups[0] has no "files" list'),
        (b'{"groups": [{"owner": "(none)", "files": [{"path": "x"}]}]}', "groups[0].files[0]"),
        (
            json.dumps(
                {"groups": [{"owner": "x", "files": [{**GOOD_FILE, "size": True}]}]}
            ).encode(),
            "groups[0].files[0]",
        ),
    ],
)
def test_bad_inventory_is_one_error_line(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], content: bytes, reason: str
) -> None:
    inventory = tmp_path / "native-binaries.json"
    inventory.write_bytes(content)
    output = tmp_path / "sbom.cdx.json"
    assert tool.main([str(inventory), str(output)]) == 1
    captured = capsys.readouterr()
    lines = captured.err.splitlines()
    assert len(lines) == 1
    assert lines[0].startswith(f"error: {inventory}: ")
    assert reason in lines[0]
    assert captured.out == ""
    assert not output.exists()


@pytest.mark.parametrize("kind", ["missing", "folder"])
def test_inventory_that_is_not_a_file_is_one_error_line(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], kind: str
) -> None:
    inventory = tmp_path / "native-binaries.json"
    if kind == "folder":
        inventory.mkdir()
    assert tool.main([str(inventory), str(tmp_path / "sbom.cdx.json")]) == 1
    assert capsys.readouterr().err.splitlines() == [f"error: {inventory}: not a file"]


def test_load_inventory_raises_inventory_error_for_an_unreadable_path(tmp_path: Path) -> None:
    with pytest.raises(tool.InventoryError):
        tool.load_inventory(tmp_path / "absent.json")
    with pytest.raises(tool.InventoryError):
        tool.load_inventory(tmp_path)  # a folder: IsADirectoryError, an OSError


def test_load_inventory_accepts_a_good_inventory(tmp_path: Path) -> None:
    inventory = tmp_path / "native-binaries.json"
    inventory.write_text(
        json.dumps({"groups": [{"owner": "(none)", "files": [GOOD_FILE]}]}), encoding="utf-8"
    )
    assert tool.load_inventory(inventory) == [{**GOOD_FILE, "owner": "(none)"}]


def test_output_that_cannot_be_written_is_one_error_line(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    inventory = tmp_path / "native-binaries.json"
    inventory.write_text(json.dumps({"groups": []}), encoding="utf-8")
    output = tmp_path / "no-such-folder" / "sbom.cdx.json"
    assert tool.main([str(inventory), str(output)]) == 1
    captured = capsys.readouterr()
    lines = captured.err.splitlines()
    assert len(lines) == 1
    assert lines[0].startswith(f"error: {output}: ")
    assert "Traceback" not in captured.err
    assert captured.out == ""


def test_output_that_is_a_folder_is_one_error_line(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    inventory = tmp_path / "native-binaries.json"
    inventory.write_text(json.dumps({"groups": []}), encoding="utf-8")
    output = tmp_path / "out"
    output.mkdir()
    assert tool.main([str(inventory), str(output)]) == 1
    assert capsys.readouterr().err.splitlines()[0].startswith(f"error: {output}: ")
