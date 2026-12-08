"""Guard: a foundry ``profile.toml`` may only live under ``tests/fixtures/profiles/<id>/``.

ADR 0017 section 3 ("Storage and privacy"): "Public repo: only format documentation and
fictitious fixtures in `tests/fixtures/profiles/`. Proposal for B: a CI guard against a
`profile.toml` anywhere else (rule 7)." Rule 7 of AGENTS.md: this repo is public and holds no
foundry data. Real profiles belong in the private ``mrfoundry-data`` repo.

Only files tracked by git are checked (``git ls-files``); untracked files are ignored. The file
name is compared case-insensitively. Exit status 0 when every ``profile.toml`` is in an allowed
place, 1 otherwise (each offending path is listed on stderr).

Usage: uv run python tools/check_profile_locations.py [REPO_DIR]
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path, PurePosixPath

REPO_ROOT = Path(__file__).resolve().parent.parent
PROFILE_NAME = "profile.toml"
ALLOWED_PREFIX = ("tests", "fixtures", "profiles")


class GitError(RuntimeError):
    """git is missing or ``root`` is not inside a git work tree."""


def _git_stdout(root: Path, *args: str) -> str:
    try:
        completed = subprocess.run(
            ["git", "-c", "core.quotepath=off", *args],
            cwd=root,
            capture_output=True,
            check=True,
        )
    except FileNotFoundError as exc:
        raise GitError(f"cannot run git ({exc})") from exc
    except NotADirectoryError as exc:
        raise GitError(f"{root} is not a directory") from exc
    except subprocess.CalledProcessError as exc:
        detail = exc.stderr.decode("utf-8", errors="replace").strip()
        raise GitError(f"git {args[0]} failed in {root}: {detail}") from exc
    return completed.stdout.decode("utf-8")


def tracked_files(root: Path) -> list[str]:
    """Paths (forward slashes, relative to the repository top level) of all tracked files.

    ``root`` may be any directory inside the work tree; the whole repository is listed.
    """
    top = Path(_git_stdout(root, "rev-parse", "--show-toplevel").strip())
    return [p for p in _git_stdout(top, "ls-files", "-z").split("\0") if p]


def is_allowed(path: str) -> bool:
    """True for exactly ``tests/fixtures/profiles/<id>/profile.toml`` (lower case)."""
    parts = PurePosixPath(path).parts
    return len(parts) == len(ALLOWED_PREFIX) + 2 and (
        parts[:3] == ALLOWED_PREFIX and parts[-1] == PROFILE_NAME
    )


def find_violations(root: Path) -> tuple[int, list[str]]:
    """Return ``(number of profile.toml files, those outside the allowed location)``."""
    profiles = [p for p in tracked_files(root) if PurePosixPath(p).name.lower() == PROFILE_NAME]
    return len(profiles), [p for p in profiles if not is_allowed(p)]


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    root = Path(args[0]) if args else REPO_ROOT
    try:
        total, bad = find_violations(root)
    except GitError as exc:
        print(f"check_profile_locations: ERROR: {exc}", file=sys.stderr)
        return 1
    if bad:
        for path in bad:
            print(
                f"check_profile_locations: ERROR: {path}: a profile.toml is only allowed "
                "under tests/fixtures/profiles/<id>/ (ADR 0017 section 3, AGENTS.md rule 7)",
                file=sys.stderr,
            )
        return 1
    print(f"check_profile_locations: OK: {total} profile(s), all under tests/fixtures/profiles/")
    return 0


if __name__ == "__main__":
    sys.exit(main())
