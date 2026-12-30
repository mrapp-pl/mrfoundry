"""python r_version.py N: put the modulus method version of #2528 in (run in the worktree, after the yes)."""

import sys, subprocess

n = int(sys.argv[1])
cur = str(n - 1)


def ed(p, a, b, k=1):
    s = open(p).read()
    assert s.count(a) == k, (p, a, s.count(a))
    open(p, "w").write(s.replace(a, b))


M = "packages/mrf-analysis/src/mrfoundry/analysis/modulus.py"
ed(M, f'MODULUS_METHOD_VERSION: Final = "{cur}"', f'MODULUS_METHOD_VERSION: Final = "{n}"')
s = open(M).read()
i = s.index("MODULUS_METHOD_VERSION: Final")
j = s.index('."""', i)
s = (
    s[:j]
    + f"; version {n} gives the\nsurface far from every voxel to the region that has its metal, instead of leaving it out"
    + s[j:]
)
open(M, "w").write(s)
ed(
    "packages/mrf-analysis/tests/test_modulus_internal_surface.py",
    f'record["version"] == "{cur}"',
    f'record["version"] == "{n}"',
)
for p, a, b in (
    ("docs/mrcast-format.md", "Before modulus method version ", " also the surface"),
    (
        "docs/user/hot-spots-and-feeding-zones.md",
        "Before modulus method version ",
        "\nthe surface of such a wall",
    ),
    (
        "docs/user/hot-spots-and-feeding-zones.md",
        "before modulus method version ",
        ". The program cannot",
    ),
    ("docs/cli.md", "before modulus method version ", " has a"),
    ("docs/desktop-app.md", "before modulus method version ", " has a"),
    ("docs/report.md", "Before modulus method version ", " it also held"),
):
    ed(p, a + "16" + b, a + str(n) + b)
print("check: docstrings, wrap of docs, test_report_number_audit.py, demo tests")
