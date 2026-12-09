"""Check data/materials/*.toml against the schema and docs/theory/refs.bib.

Usage: uv run python tools/check_materials.py [--path DIR] [--bib FILE] [--allow-todo]
       [--user-layer] [--public-path DIR]

The logic lives in :mod:`mrfoundry.core.materials_check`; this script only sets the default
paths to the repository root.
"""

import sys
from pathlib import Path

from mrfoundry.core.materials_check import main

REPO_ROOT = Path(__file__).resolve().parent.parent

if __name__ == "__main__":
    sys.exit(main(root=REPO_ROOT))
