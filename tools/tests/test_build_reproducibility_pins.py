"""``build-reproducibility.yml`` keeps the interpreter and Inno Setup pins of ``build-windows.yml``.

The reproducibility check builds the installer twice and compares the results. It only says
something about the release build if it builds with the same interpreter and the same Inno
Setup as ``build-windows.yml``, so its ``build`` job copies five variables from the ``env``
block of the ``build`` job there. Nothing kept the copies equal, and they drifted once
(#245 point 8, fixed by #368). This test compares them (#1043).

The files are read as text, without a YAML library: the project does not depend on one.
"""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github" / "workflows"
BUILD_WINDOWS = WORKFLOWS / "build-windows.yml"
BUILD_REPRODUCIBILITY = WORKFLOWS / "build-reproducibility.yml"

PINS = (
    "PYTHON_BUILD_VERSION",
    "UV_PYTHON",
    "UV_PYTHON_DOWNLOADS",
    "INNOSETUP_VERSION",
    "INNOSETUP_SHA256",
)

_JOB = re.compile(r"^  (?P<name>[\w-]+):[ \t]*$", re.MULTILINE)
_JOB_ENV = re.compile(r"^    env:[ \t]*$", re.MULTILINE)


def job_block(text: str, name: str) -> str:
    """Return the text of job ``name`` under ``jobs:``, up to the next job or the end."""
    jobs = text.index("\njobs:\n")
    starts = [m for m in _JOB.finditer(text, jobs) if m.start() > jobs]
    for i, match in enumerate(starts):
        if match.group("name") == name:
            end = starts[i + 1].start() if i + 1 < len(starts) else len(text)
            return text[match.start() : end]
    raise ValueError(f"no job {name!r}")


def job_env(block: str) -> str:
    """Return the lines of the job-level ``env:`` block (indented by six or more spaces)."""
    match = _JOB_ENV.search(block)
    if match is None:
        raise ValueError("the job has no env block")
    lines = []
    for line in block[match.end() :].split("\n")[1:]:
        if line.strip() and not line.startswith("      "):
            break
        lines.append(line)
    return "\n".join(lines)


def pin_values(text: str) -> dict[str, str]:
    """Return the value of each pin set in the ``env`` block of job ``build``.

    A value may be quoted or bare; a bare value ends at a trailing comment. A pin that is not
    set is left out of the result.
    """
    env = job_env(job_block(text, "build"))
    values = {}
    for key in PINS:
        match = re.search(
            rf'^      {key}:[ \t]*(?:"(?P<quoted>[^"]*)"|(?P<bare>[^\s#]+))',
            env,
            re.MULTILINE,
        )
        if match is not None:
            values[key] = (
                match.group("quoted") if match.group("quoted") is not None else match.group("bare")
            )
    return values


def pin_problems(windows: str, reproducibility: str) -> list[str]:
    """Return one message for each pin that is missing from a file or differs between them."""
    ours = pin_values(windows)
    theirs = pin_values(reproducibility)
    problems = []
    for key in PINS:
        if key not in ours:
            problems.append(f"{key} is not set in {BUILD_WINDOWS.name}")
        if key not in theirs:
            problems.append(f"{key} is not set in {BUILD_REPRODUCIBILITY.name}")
        if key in ours and key in theirs and ours[key] != theirs[key]:
            problems.append(
                f"{key} is {ours[key]!r} in {BUILD_WINDOWS.name} "
                f"but {theirs[key]!r} in {BUILD_REPRODUCIBILITY.name}"
            )
    return problems


@pytest.fixture(scope="module")
def windows() -> str:
    return BUILD_WINDOWS.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def reproducibility() -> str:
    return BUILD_REPRODUCIBILITY.read_text(encoding="utf-8")


@pytest.mark.parametrize("key", PINS)
def test_both_workflows_set_the_pin(windows: str, reproducibility: str, key: str) -> None:
    assert pin_values(windows).get(key), f"{key} is not set in {BUILD_WINDOWS.name}"
    assert pin_values(reproducibility).get(key), f"{key} is not set in {BUILD_REPRODUCIBILITY.name}"


def test_the_pins_are_equal(windows: str, reproducibility: str) -> None:
    assert pin_problems(windows, reproducibility) == []


@pytest.mark.parametrize("key", PINS)
def test_a_changed_value_is_caught(windows: str, reproducibility: str, key: str) -> None:
    value = pin_values(reproducibility)[key]
    line = re.compile(rf'^(      {key}:[ \t]*"?){re.escape(value)}', re.MULTILINE)
    changed, count = line.subn(lambda m: m.group(1) + value + "x", reproducibility)
    assert count == 1
    assert pin_problems(windows, changed) == [
        f"{key} is {value!r} in {BUILD_WINDOWS.name} "
        f"but {value + 'x'!r} in {BUILD_REPRODUCIBILITY.name}"
    ]


@pytest.mark.parametrize("key", PINS)
@pytest.mark.parametrize("which", ["windows", "reproducibility"])
def test_a_missing_pin_is_caught(windows: str, reproducibility: str, key: str, which: str) -> None:
    line = re.compile(rf"^      {key}:.*\n", re.MULTILINE)
    texts = {"windows": windows, "reproducibility": reproducibility}
    texts[which], count = line.subn("", texts[which])
    assert count == 1
    name = BUILD_WINDOWS.name if which == "windows" else BUILD_REPRODUCIBILITY.name
    assert pin_problems(texts["windows"], texts["reproducibility"]) == [
        f"{key} is not set in {name}"
    ]


def test_a_pin_outside_the_job_env_does_not_count(windows: str, reproducibility: str) -> None:
    """A pin only in a step's ``env`` (deeper indent) does not satisfy the job-level copy."""
    value = pin_values(reproducibility)["INNOSETUP_VERSION"]
    line = re.compile(r"^      INNOSETUP_VERSION:.*\n", re.MULTILINE)
    moved, count = line.subn("", reproducibility)
    assert count == 1
    moved = moved.replace(
        "    steps:\n",
        f'    steps:\n      - run: echo\n        env:\n          INNOSETUP_VERSION: "{value}"\n',
        1,
    )
    assert pin_problems(windows, moved) == [
        f"INNOSETUP_VERSION is not set in {BUILD_REPRODUCIBILITY.name}"
    ]
