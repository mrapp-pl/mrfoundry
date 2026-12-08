"""Check a foundry profile directory (ADR 0017) against the schema and the public layer.

Usage: uv run python tools/check_profile.py --path DIR [--bib FILE] [--public-materials DIR]
       [--constants-dir DIR] [--allow-todo] [--release]

The logic lives in :mod:`mrfoundry.core.profile_check`; this script only sets the default
paths to the repository root.
"""

import sys
from pathlib import Path

from mrfoundry.core.profile_check import main

REPO_ROOT = Path(__file__).resolve().parent.parent

if __name__ == "__main__":
    sys.exit(main(root=REPO_ROOT))
