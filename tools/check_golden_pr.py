"""Guard for ``tests/golden/``: golden files change only in their own PR (AGENTS.md rule 9).

A pull request that changes any file under ``tests/golden/`` must change nothing else.
The check gets the list of paths changed by the PR and fails when that list mixes golden
paths with any other path. A PR that changes no golden file passes, and so does a PR that
changes only golden files. A missing ``tests/golden/`` directory is not an error here.

Input: the changed paths, as arguments or on stdin. With ``-z`` stdin holds NUL-separated
paths, as ``git diff -z`` prints them; this is what CI uses (see
``.github/workflows/golden-guard.yml``). Without ``-z`` stdin holds one path per line. Git
prints a path with non-ASCII characters, a tab, a quote or a backslash C-quoted (for example
``"tests/golden/za\\305\\274.json"``) unless ``core.quotepath`` is off, so such a line is
unquoted before the check; otherwise it would not start with ``tests/golden/`` and a golden
file would slip through as "other".

Usage: git -c core.quotepath=off diff -z --name-only --no-renames BASE...HEAD \\
           | python3 tools/check_golden_pr.py -z
       git diff --name-only --no-renames BASE...HEAD | python3 tools/check_golden_pr.py
       python3 tools/check_golden_pr.py PATH [PATH ...]
"""

from __future__ import annotations

import sys
from collections.abc import Iterable

GOLDEN_PREFIX = "tests/golden/"
NUL_FLAGS = ("-z", "--null")

# Single-character escapes in a C-quoted path, as git prints them; any other byte that
# needs quoting is printed as three octal digits.
_C_ESCAPES = {
    "a": 0x07,
    "b": 0x08,
    "t": 0x09,
    "n": 0x0A,
    "v": 0x0B,
    "f": 0x0C,
    "r": 0x0D,
    '"': 0x22,
    "\\": 0x5C,
}


def unquote_c_path(line: str) -> str:
    """Undo git's C-quoting of a path; return any other line unchanged.

    A quoted path starts and ends with ``"``; inside it a backslash starts either one of
    the escapes in ``_C_ESCAPES`` or three octal digits for one byte. The bytes are decoded
    as UTF-8. A line that is not a well-formed quoted path is returned as it is.
    """
    text = line.strip()
    if len(text) < 2 or not (text.startswith('"') and text.endswith('"')):
        return line
    body = text[1:-1]
    out = bytearray()
    i = 0
    while i < len(body):
        ch = body[i]
        if ch != "\\":
            out += ch.encode("utf-8")
            i += 1
            continue
        nxt = body[i + 1 : i + 2]
        if nxt in _C_ESCAPES:
            out.append(_C_ESCAPES[nxt])
            i += 2
            continue
        octal = body[i + 1 : i + 4]
        if len(octal) == 3 and all(c in "01234567" for c in octal) and int(octal, 8) <= 0xFF:
            out.append(int(octal, 8))
            i += 4
            continue
        return line
    return out.decode("utf-8", errors="surrogateescape")


def check(paths: Iterable[str]) -> list[str]:
    """Return a list of problems (empty when the PR respects the rule)."""
    cleaned = [p.strip().replace("\\", "/") for p in paths]
    cleaned = [p for p in cleaned if p]
    golden = [p for p in cleaned if p.startswith(GOLDEN_PREFIX)]
    other = [p for p in cleaned if not p.startswith(GOLDEN_PREFIX)]
    if not golden or not other:
        return []
    return [
        f"{GOLDEN_PREFIX} is changed in a PR that also changes other files. "
        "Golden files only in their own PR (AGENTS.md rule 9). Move these to a separate PR:",
        *(f"  golden: {p}" for p in golden),
        *(f"  other:  {p}" for p in other),
    ]


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if any(a in NUL_FLAGS for a in args):
        if len(args) != 1:
            print("-z/--null reads paths from stdin and takes no paths", file=sys.stderr)
            return 2
        paths = [p for p in sys.stdin.read().split("\0") if p]
    elif args:
        paths = args
    else:
        paths = [unquote_c_path(line) for line in sys.stdin.read().splitlines()]
    problems = check(paths)
    for problem in problems:
        print(problem, file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
