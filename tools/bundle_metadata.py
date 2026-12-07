"""Keep uv's installer cache files out of the PyInstaller bundle (build reproducibility).

``uv sync`` writes ``uv_cache.json`` into the ``*.dist-info`` folder of every package it installs
from a local directory (the workspace packages). The file holds uv's own freshness data for that
directory (``timestamp`` and ``directories.src``, file times of the checked-out sources), so it
differs between two builds of the same commit. Python's ``importlib.metadata`` reads
``METADATA``, ``entry_points.txt`` and the like, not ``uv_cache.json``, and the app does not read
it. ``RECORD`` lists the file with its SHA-256, so the ``RECORD`` of the same dist-info differs
as well.

The spec uses :func:`without_uv_cache` on the collected data files: ``uv_cache.json`` is dropped
and the ``RECORD`` next to it is rewritten without its row (the file is no longer in the
bundle, so the row would point at nothing). :func:`find_uv_cache` is the check of the finished
bundle. See docs/measurements/reproducible-build.md.
"""

from __future__ import annotations

import csv
import io
from collections.abc import Iterable
from pathlib import Path
from typing import Any

UV_CACHE_NAME = "uv_cache.json"


def _parts(name: str) -> list[str]:
    return name.replace("\\", "/").split("/")


def is_uv_cache(name: str) -> bool:
    """True for ``<something>.dist-info/uv_cache.json`` (a path inside the bundle)."""
    parts = _parts(name)
    return len(parts) >= 2 and parts[-1] == UV_CACHE_NAME and parts[-2].endswith(".dist-info")


def is_dist_info_record(name: str) -> bool:
    parts = _parts(name)
    return len(parts) >= 2 and parts[-1] == "RECORD" and parts[-2].endswith(".dist-info")


def record_without_uv_cache(text: str) -> str:
    """``RECORD`` text without the row of ``uv_cache.json``; every other byte is kept."""
    kept = []
    for line in text.splitlines(keepends=True):
        row = next(csv.reader(io.StringIO(line)), [])
        if row and row[0].replace("\\", "/").rsplit("/", 1)[-1] == UV_CACHE_NAME:
            continue
        kept.append(line)
    return "".join(kept)


def without_uv_cache(toc: Iterable[tuple[Any, ...]], work_dir: Path) -> list[tuple[Any, ...]]:
    """``toc`` (PyInstaller ``(dest, src, typecode)`` entries) without ``uv_cache.json`` files.

    A ``RECORD`` that lists such a file is replaced by a rewritten copy under ``work_dir``.
    """
    result = []
    for entry in toc:
        dest, src = entry[0], entry[1]
        if is_uv_cache(dest):
            continue
        if is_dist_info_record(dest):
            text = Path(src).read_bytes().decode("utf-8")
            new_text = record_without_uv_cache(text)
            if new_text != text:
                out = work_dir / dest.replace("\\", "/")
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_bytes(new_text.encode("utf-8"))
                entry = (dest, str(out), *entry[2:])
        result.append(entry)
    return result


def find_uv_cache(bundle: Path) -> list[str]:
    """Paths (relative, ``/``) of ``uv_cache.json`` files left in the bundle folder."""
    return sorted(
        p.relative_to(bundle).as_posix() for p in bundle.rglob(UV_CACHE_NAME) if p.is_file()
    )
