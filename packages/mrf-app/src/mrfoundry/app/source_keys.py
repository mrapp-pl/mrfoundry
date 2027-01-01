"""Source keys of parameters the foundry supplies, checked against ``docs/theory/refs.bib``.

A rule parameter entered by the user must name its source by a BibTeX key (ADR 0012, rule 4
in AGENTS.md), and the key must be in the bibliography. A key that is not in the
bibliography counts as no source at all. The functions here are Qt-free. ``mrf profile check``
(:mod:`mrfoundry.app.cli_profile`) takes the default bibliography from :func:`refs_bib_path`,
and the bundle smoke test loads its keys with :func:`load_known_keys`. Nothing calls
:func:`source_key_status` yet.

``refs.bib`` lives at ``docs/theory/refs.bib`` in the repository. The Windows bundle holds a
copy at the same relative path under its resource root (``installer/mrfoundry.spec``,
``datas``).
"""

import re
import sys
from collections.abc import Collection, Iterable
from pathlib import Path
from typing import Final, Literal

from mrfoundry.core.bibtex import load_bibtex_keys
from mrfoundry.core.constants import BIBTEX_KEY_PATTERN, is_placeholder_key

__all__ = [
    "REFS_BIB_RELATIVE_PATH",
    "SourceKeyStatus",
    "load_known_keys",
    "refs_bib_path",
    "source_key_status",
]

SourceKeyStatus = Literal["ok", "missing", "unknown"]
"""``ok``: every key is in the bibliography. ``missing``: no usable key was given.
``unknown``: at least one key is not in the bibliography."""

REFS_BIB_RELATIVE_PATH: Final = Path("docs/theory/refs.bib")
"""Location of the bibliography below the repository root or the bundle's resource root."""

_KEY_RE: Final = re.compile(BIBTEX_KEY_PATTERN)
_REPO_ROOT_PARENT_INDEX: Final = 5
"""This module is in ``packages/mrf-app/src/mrfoundry/app``; its fifth parent is the root."""


def source_key_status(keys: Iterable[str], known_keys: Collection[str]) -> SourceKeyStatus:
    """Classify the source keys given for one parameter.

    Blank entries, entries that cannot be BibTeX keys (such as ``TODO(source)``) and those that
    only stand for "no source" (such as ``TODO``,
    :func:`~mrfoundry.core.constants.is_placeholder_key`, the rule of mrf-rules as well) are not
    keys: when nothing else remains the result is ``missing``. Otherwise one key absent
    from ``known_keys`` makes the result ``unknown``; callers treat ``unknown`` like
    ``missing`` (a source that cannot be found is no source).
    """
    usable = [
        key
        for key in (k.strip() for k in keys)
        if key and _KEY_RE.match(key) and not is_placeholder_key(key)
    ]
    if not usable:
        return "missing"
    if any(key not in known_keys for key in usable):
        return "unknown"
    return "ok"


def refs_bib_path() -> Path:
    """Return the path of ``refs.bib``: in the bundle under its resource root, else the repo."""
    bundle_root = getattr(sys, "_MEIPASS", None)
    if getattr(sys, "frozen", False) and bundle_root is not None:
        return Path(bundle_root) / REFS_BIB_RELATIVE_PATH
    root = Path(__file__).resolve().parents[_REPO_ROOT_PARENT_INDEX]
    return root / REFS_BIB_RELATIVE_PATH


def load_known_keys(path: Path | None = None) -> frozenset[str]:
    """Return the keys of ``refs.bib`` (or of ``path``); an empty file gives no keys."""
    return load_bibtex_keys(refs_bib_path() if path is None else path)
