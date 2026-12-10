"""Coverage gaps (round 3, L9) for ``tools/sbom_native.py``: the library component fields."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

TOOL = Path(__file__).resolve().parents[1] / "sbom_native.py"


def _load_tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("sbom_native", TOOL)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault(spec.name, module)
    spec.loader.exec_module(module)
    return sys.modules[spec.name]


tool = _load_tool()


def test_library_carries_description_license_and_properties() -> None:
    component = tool._library(
        "lib-ref",
        "OpenCASCADE",
        "7.8.1",
        "LGPL-2.1-only",
        [],
        [("source", "docs"), ("todo", "")],
        description="geometry kernel",
    )
    assert component == {
        "type": "library",
        "bom-ref": "lib-ref",
        "name": "OpenCASCADE",
        "version": "7.8.1",
        "description": "geometry kernel",
        "licenses": [{"license": {"name": "LGPL-2.1-only"}}],
        "properties": [
            {"name": tool.PROP + "source", "value": "docs"},
            {"name": tool.PROP + "todo", "value": ""},
        ],
    }


def test_library_without_optional_fields_omits_them() -> None:
    component = tool._library("ref", "VTK", None, None, [], [])
    assert component == {
        "type": "library",
        "bom-ref": "ref",
        "name": "VTK",
        "properties": [],
    }
