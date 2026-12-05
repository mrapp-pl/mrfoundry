"""Check data/constants/*.toml against the schema and docs/theory/refs.bib.

Usage: uv run python tools/check_constants.py [--constants-dir DIR] [--bib FILE] [--allow-todo]

The logic lives in :mod:`mrfoundry.core.constants_check`; this script only sets the default
paths to the repository root.
"""

import sys
from pathlib import Path

from mrfoundry.core.constants_check import main

REPO_ROOT = Path(__file__).resolve().parent.parent

if __name__ == "__main__":
    sys.exit(main(root=REPO_ROOT))
