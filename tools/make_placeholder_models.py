"""Write PLACEHOLDER STEP models of the test parts T1 and T4, for the tool chain only.

Usage::

    uv run python tools/make_placeholder_models.py OUTPUT_DIR [--parts t1 t4]

PLAN.md section 8 (test set) gives only the envelope of T1 (disc O300 x 40 with hub O100) and
T4 (ribbed plate 600 x 400 x 30). The other dimensions are ``PLACEHOLDER_*`` constants of
:mod:`mrfoundry.cad.placeholder_parts`, to be replaced by the casting engineer's drawing. The
tool writes ``<name>_placeholder.step`` (AP214, millimeters) and warns on stderr. No CAD
file is committed (rule 7 of AGENTS.md). The mesh comes from ``mrf import`` of the STEP file.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from mrfoundry.cad import write_step
from mrfoundry.cad.placeholder_parts import PLACEHOLDER_NAMES, make_placeholder_solid

WARNING = (
    "WARNING: these are PLACEHOLDER models; only the envelope comes from PLAN.md, the other "
    "dimensions are placeholders to be replaced by the casting engineer's drawing."
)


def _output_dir_error(directory: Path) -> str | None:
    """Return why ``directory`` cannot be the output folder, or ``None`` if it can.

    The first existing path among ``directory`` and its parents must be a folder, or
    ``mkdir`` fails with a traceback after nothing has been written.
    """
    for path in (directory, *directory.parents):
        if path.exists() or path.is_symlink():
            if path.is_dir():
                return None
            if path == directory:
                return f"'{directory}' exists and is not a directory"
            return f"'{path}' in '{directory}' is not a directory"
    return None


def write_placeholder_models(directory: Path, names: Sequence[str] | None = None) -> list[Path]:
    """Write ``<name>_placeholder.step`` for the given parts (default: all); return the files."""
    directory.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for name in names or PLACEHOLDER_NAMES:
        step = directory / f"{name}_placeholder.step"
        write_step(make_placeholder_solid(name), step, "AP214", verify=True)
        written.append(step)
    return written


def main(argv: Sequence[str] | None = None) -> int:
    """Run the tool and return its exit code."""
    parser = argparse.ArgumentParser(description="Write PLACEHOLDER STEP models of T1 and T4.")
    parser.add_argument("output_dir", type=Path, help="the directory to write the files to")
    parser.add_argument(
        "--parts", nargs="+", choices=list(PLACEHOLDER_NAMES), metavar="NAME", help="default: all"
    )
    args = parser.parse_args(argv)
    error = _output_dir_error(args.output_dir)
    if error is not None:
        parser.error(f"argument output_dir: {error}")
    print(WARNING, file=sys.stderr)
    for path in write_placeholder_models(args.output_dir, args.parts):
        print(f"wrote {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
