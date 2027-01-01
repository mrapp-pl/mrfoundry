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
_VALUE = r"""(?:"(?P<double>[^"]*)"|'(?P<single>[^']*)'|(?P<bare>[^\s#]+))"""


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
    """Return the lines of the job-level ``env:`` block (indented by six or more spaces).

    Comment lines do not end the block, whatever their indent.
    """
    match = _JOB_ENV.search(block)
    if match is None:
        raise ValueError("the job has no env block")
    lines = []
    for line in block[match.end() :].split("\n")[1:]:
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and not line.startswith("      "):
            break
        lines.append(line)
    return "\n".join(lines)


def pin_values(text: str) -> dict[str, str]:
    """Return the value of each pin set in the ``env`` block of job ``build``.

    A value may be double-quoted, single-quoted or bare; a bare value ends at a trailing
    comment. A pin that is not set is left out of the result.
    """
    env = job_env(job_block(text, "build"))
    values = {}
    for key in PINS:
        match = re.search(
            rf"^      {key}:[ \t]*{_VALUE}",
            env,
            re.MULTILINE,
        )
        if match is not None:
            values[key] = next(g for g in match.group("double", "single", "bare") if g is not None)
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


def problems_of(key: str, problems: list[str]) -> list[str]:
    """Keep the messages about ``key``, so a self-test reports only the pin it changed."""
    return [problem for problem in problems if problem.startswith(f"{key} ")]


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
    assert problems_of(key, pin_problems(windows, changed)) == [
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
    assert problems_of(key, pin_problems(texts["windows"], texts["reproducibility"])) == [
        f"{key} is not set in {name}"
    ]


def test_a_pin_outside_the_job_env_does_not_count(windows: str, reproducibility: str) -> None:
    """A pin only in a step's ``env`` (deeper indent) does not satisfy the job-level copy."""
    value = pin_values(reproducibility)["INNOSETUP_VERSION"]
    line = re.compile(r"^      INNOSETUP_VERSION:.*\n", re.MULTILINE)
    moved, count = line.subn("", reproducibility)
    assert count == 1
    build = job_block(moved, "build")
    assert build.count("    steps:\n") == 1
    step = f'    steps:\n      - run: echo\n        env:\n          INNOSETUP_VERSION: "{value}"\n'
    moved = moved.replace(build, build.replace("    steps:\n", step))
    assert problems_of("INNOSETUP_VERSION", pin_problems(windows, moved)) == [
        f"INNOSETUP_VERSION is not set in {BUILD_REPRODUCIBILITY.name}"
    ]


@pytest.mark.parametrize(
    "line",
    [
        '      UV_PYTHON: "3.13.17"\n',
        "      UV_PYTHON: '3.13.17'\n",
        "      UV_PYTHON: 3.13.17 # bare\n",
    ],
)
def test_quoting_and_comments_do_not_change_the_value(line: str) -> None:
    text = (
        "on:\n  push:\njobs:\n  build:\n    env:\n"
        f"      # A comment at the env indent.\n    # A comment at a smaller indent.\n{line}"
        "    steps:\n      - run: echo\n"
    )
    assert pin_values(text) == {"UV_PYTHON": "3.13.17"}
