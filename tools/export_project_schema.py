"""Write the JSON Schema files for ``project.json`` and ``provenance.json`` of a ``.mrcast`` file.

The schemas are generated from the Pydantic models in ``packages/mrf-project``
(``Project`` and ``Provenance``, ``model_json_schema()``), so the models stay the single source of
truth. The output is deterministic: sorted keys, 2-space indent, LF line endings, a trailing
newline. The top-level key ``x-mrcast-schema-version`` holds ``CURRENT_SCHEMA_VERSION``.

Usage (from the repository root)::

    uv run python tools/export_project_schema.py          # write docs/schemas/*.schema.json
    uv run python tools/export_project_schema.py --check  # exit 1 when a file is stale

``tools/tests/test_project_schema.py`` runs the same comparison, so a model change without a
regenerated schema fails the test suite.
"""

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from mrfoundry.project.models import CURRENT_SCHEMA_VERSION, Project, Provenance

REPO_ROOT = Path(__file__).resolve().parents[1]
SCHEMA_DIR = REPO_ROOT / "docs" / "schemas"
JSON_SCHEMA_DIALECT = "https://json-schema.org/draft/2020-12/schema"

# File name -> model of the document it describes.
MODELS: dict[str, type[BaseModel]] = {
    "project.schema.json": Project,
    "provenance.schema.json": Provenance,
}


def build_schema(model: type[BaseModel]) -> dict[str, Any]:
    """Return the JSON Schema of ``model`` with the dialect and the schema version added."""
    schema = model.model_json_schema()
    return {
        "$schema": JSON_SCHEMA_DIALECT,
        "x-mrcast-schema-version": CURRENT_SCHEMA_VERSION,
        **schema,
    }


def render(model: type[BaseModel]) -> str:
    """Return the schema of ``model`` as deterministic JSON text (sorted keys, LF)."""
    return json.dumps(build_schema(model), indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def render_all() -> dict[str, str]:
    """Return the expected content of every schema file, by file name."""
    return {name: render(model) for name, model in MODELS.items()}


def stale_files(directory: Path = SCHEMA_DIR) -> list[str]:
    """Return the names of schema files in ``directory`` that are missing or differ."""
    stale = []
    for name, expected in render_all().items():
        path = directory / name
        # Line endings are normalized: git on Windows (core.autocrlf) checks files out as CRLF.
        actual = path.read_bytes().replace(b"\r\n", b"\n") if path.is_file() else None
        if actual != expected.encode("utf-8"):
            stale.append(name)
    return stale


def write_all(directory: Path = SCHEMA_DIR) -> None:
    """Write every schema file into ``directory`` (created if missing), LF line endings."""
    directory.mkdir(parents=True, exist_ok=True)
    for name, text in render_all().items():
        (directory / name).write_bytes(text.encode("utf-8"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("--check", action="store_true", help="only report stale files")
    args = parser.parse_args(argv)
    if args.check:
        stale = stale_files()
        for name in stale:
            print(f"stale: docs/schemas/{name}", file=sys.stderr)
        if stale:
            print("run: uv run python tools/export_project_schema.py", file=sys.stderr)
        return 1 if stale else 0
    write_all()
    for name in MODELS:
        print(f"wrote docs/schemas/{name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
