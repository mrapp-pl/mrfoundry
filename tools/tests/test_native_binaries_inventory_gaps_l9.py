"""Coverage gaps (round 3, L9) for ``tools/native_binaries_inventory.py``: RECORD hash decoding."""

from __future__ import annotations

import base64
import hashlib
import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

TOOL = Path(__file__).resolve().parents[1] / "native_binaries_inventory.py"


def _load_tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("native_binaries_inventory", TOOL)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault(spec.name, module)
    spec.loader.exec_module(module)
    return sys.modules[spec.name]


tool = _load_tool()


def test_record_hash_decodes_the_urlsafe_unpadded_digest() -> None:
    digest = hashlib.sha256(b"native").digest()
    record = "sha256=" + base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
    assert tool.record_hash_to_hex(record) == digest.hex()


@pytest.mark.parametrize(
    "value",
    [
        "md5=" + "A" * 22,  # not a sha256 RECORD hash
        "sha256=",  # no digest
        "sha256",  # no "=" separator at all
        "sha256=a",  # one data character cannot be valid base64
    ],
)
def test_record_hash_that_is_not_a_decodable_sha256_gives_none(value: str) -> None:
    assert tool.record_hash_to_hex(value) is None
