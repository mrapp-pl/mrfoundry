"""Check that the Windows bundle can report the tool versions of a project.

The provenance of a project records the versions of the distributions that made it, through
``mrfoundry.workflow.model_import.tool_versions``. That function reads
``importlib.metadata.version``, which needs a ``*.dist-info`` folder in the bundle, and it
leaves out a distribution without one and says nothing. Run 47970751142 had the folders of
``mrf-app``, ``mrf-mesh``, ``mrf-report``, ``trimesh`` and ``numpy`` only, so a project made in
the installed app lost ``mrf-core``, ``mrf-geometry``, ``mrf-project``, ``mrf-workflow``,
``mrf-analysis``, ``edt`` and ``scipy`` from its provenance and report.

:data:`TRACKED_DISTRIBUTIONS` lists the names; ``installer/mrfoundry.spec`` collects their
metadata from it (``copy_metadata``). This tool checks the built bundle for one
``*.dist-info`` folder per name that holds a ``METADATA`` file with a ``Version`` field: an empty
folder, a plain file with that name, or a ``METADATA`` without a version gives
``importlib.metadata.version`` no version, so it does not count. The pure-Python check needs
no PyInstaller.

Usage (from the repository root)::

    uv run --no-sync python tools/check_bundle_tool_versions.py dist/mrfoundry

Exit code 1 when a tracked distribution has no ``*.dist-info/METADATA`` in ``_internal``.
"""

from __future__ import annotations

import argparse
import email.parser
import re
import sys
from collections.abc import Iterable
from pathlib import Path

# The union of _TRACKED_DISTRIBUTIONS and _STEP_DISTRIBUTIONS in mrfoundry.workflow.model_import
# and _TRACKED_DISTRIBUTIONS in mrfoundry.workflow.distance_analysis and
# mrfoundry.workflow.solidification
# (tools/tests/test_check_bundle_tool_versions.py checks that no name of those is missing here).
# The STEP names are recorded only for a model read by the STEP reader, but the bundle has
# that reader, so it needs their metadata too.
TRACKED_DISTRIBUTIONS: tuple[str, ...] = (
    "mrf-core",
    "mrf-geometry",
    "mrf-project",
    "mrf-workflow",
    "mrf-mesh",
    "mrf-analysis",
    "mrf-solid",
    "mrf-native",
    "trimesh",
    "edt",
    "numpy",
    "scipy",
    "mrf-cad",
    "cadquery-ocp-novtk",
)

_DIST_INFO = re.compile(r"^(.+?)-[^-]+\.dist-info$", re.IGNORECASE)


def _normalize(name: str) -> str:
    return re.sub(r"[-_.]+", "_", name).lower()


def _has_version(dist_info: Path) -> bool:
    """Whether ``dist_info/METADATA`` is a readable file with a non-empty ``Version`` field."""
    metadata = dist_info / "METADATA"
    if not metadata.is_file():
        return False
    try:
        text = metadata.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return False
    version = email.parser.HeaderParser().parsestr(text).get("Version")
    return bool(version and version.strip())


def missing_distributions(paths: Iterable[Path]) -> list[str]:
    """Return the tracked distributions with no ``*.dist-info/METADATA`` among ``paths``, sorted.

    A ``*.dist-info`` counts only if its ``METADATA`` is a file with a ``Version`` field:
    otherwise ``importlib.metadata.version`` returns ``None`` and the provenance has no version.
    """
    present = set()
    for path in paths:
        match = _DIST_INFO.match(path.name)
        if match and _has_version(path):
            present.add(_normalize(match.group(1)))
    return sorted(d for d in TRACKED_DISTRIBUTIONS if _normalize(d) not in present)


def check_bundle(bundle: Path) -> list[str]:
    """Print how many tracked distributions ``bundle`` has; return the problems."""
    internal = bundle / "_internal"
    if not internal.is_dir():
        return [f"{internal} does not exist"]
    missing = missing_distributions(internal.iterdir())
    have = len(TRACKED_DISTRIBUTIONS) - len(missing)
    print(
        f"_internal: {have} of {len(TRACKED_DISTRIBUTIONS)} tracked distributions have a "
        f"dist-info with METADATA, missing: {', '.join(missing) or 'none'}"
    )
    if missing:
        return [f"no *.dist-info/METADATA in _internal for: {', '.join(missing)}"]
    return []


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("bundle", type=Path, help="onedir bundle folder (dist/mrfoundry)")
    args = parser.parse_args(argv)
    problems = check_bundle(args.bundle)
    for problem in problems:
        print(f"error: {problem}", file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
