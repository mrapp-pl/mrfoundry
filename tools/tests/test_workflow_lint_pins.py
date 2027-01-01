"""The linters in ``.github/workflows/workflow-lint.yml`` stay pinned and verified (#885).

Each linter job installs one exact release and checks it against a SHA-256 set in the job's
``env``: actionlint with ``sha256sum -c``, zizmor with ``pip install --require-hashes``. The
zizmor job runs offline audits only and uploads nothing, and every rule turned off in
``.github/zizmor.yml`` carries a comment with its reason.

The files are read as text, without a YAML library: the project does not depend on one.
"""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github" / "workflows" / "workflow-lint.yml"
ZIZMOR_CONFIG = ROOT / ".github" / "zizmor.yml"

_JOB = re.compile(r"^  (?P<name>[\w-]+):[ \t]*$", re.MULTILINE)
_VERSION = re.compile(r"^\d+\.\d+\.\d+$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")


def job_block(text: str, name: str) -> str:
    """Return the text of job ``name`` under ``jobs:``, up to the next job or the end."""
    jobs = text.index("\njobs:\n")
    starts = [m for m in _JOB.finditer(text, jobs) if m.start() > jobs]
    for i, match in enumerate(starts):
        if match.group("name") == name:
            end = starts[i + 1].start() if i + 1 < len(starts) else len(text)
            return text[match.start() : end]
    raise ValueError(f"no job {name!r} in {WORKFLOW.name}")


def env_value(block: str, key: str) -> str:
    """Return the quoted value of ``key:`` in a job block."""
    match = re.search(rf'^[ ]+{key}:[ \t]*"(?P<value>[^"]*)"', block, re.MULTILINE)
    if match is None:
        raise ValueError(f"no quoted {key} in the job")
    return match.group("value")


@pytest.fixture(scope="module")
def workflow() -> str:
    return WORKFLOW.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("job", "prefix", "verify"),
    [
        ("actionlint", "ACTIONLINT", "sha256sum -c"),
        ("zizmor", "ZIZMOR", "--require-hashes"),
    ],
)
def test_linter_is_pinned_and_verified(workflow: str, job: str, prefix: str, verify: str) -> None:
    block = job_block(workflow, job)
    assert _VERSION.match(env_value(block, f"{prefix}_VERSION"))
    assert _SHA256.match(env_value(block, f"{prefix}_SHA256"))
    assert f"${{{prefix}_SHA256}}" in block
    assert verify in block


def test_zizmor_installs_the_pinned_wheel_only(workflow: str) -> None:
    block = job_block(workflow, "zizmor")
    assert "zizmor==${ZIZMOR_VERSION} --hash=sha256:${ZIZMOR_SHA256}" in block
    pip = re.search(r'/bin/pip" install(?:[^\n]*\\\n)*[^\n]*', block)
    assert pip is not None
    for flag in ("--require-hashes", "--only-binary=:all:", "--no-deps"):
        assert flag in pip.group(0), flag


def test_zizmor_runs_offline_and_uploads_nothing(workflow: str) -> None:
    block = job_block(workflow, "zizmor")
    assert re.search(r"^\s+run: zizmor --offline\b", block, re.MULTILINE)
    for forbidden in (
        "upload-sarif",
        "upload-artifact",
        "sarif",
        "GH_TOKEN",
        "GITHUB_TOKEN",
        "github.token",
        "secrets.",
    ):
        assert forbidden not in block, forbidden
    # The job keeps the workflow-level read-only token.
    assert "permissions:" not in block
    assert re.search(r"^permissions:\n  contents: read\n", workflow, re.MULTILINE)


def test_every_disabled_or_ignored_zizmor_rule_has_a_reason() -> None:
    """Each ``disable: true`` and each ``ignore:`` list item has a comment line above it."""
    lines = ZIZMOR_CONFIG.read_text(encoding="utf-8").splitlines()
    in_ignore = False
    for i, line in enumerate(lines):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped == "ignore:":
            in_ignore = True
            continue
        needs_reason = stripped == "disable: true" or (in_ignore and stripped.startswith("- "))
        if not stripped.startswith("- "):
            in_ignore = False
        if needs_reason:
            assert i > 0
            assert lines[i - 1].strip().startswith("#"), (
                f"{ZIZMOR_CONFIG.name}:{i + 1}: put a comment with the reason above this entry"
            )
