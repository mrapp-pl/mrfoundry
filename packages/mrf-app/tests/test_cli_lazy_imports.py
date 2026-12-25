"""The ``mrf`` commands without a model do not load trimesh, SciPy or the convergence analysis.

``import mrfoundry.app.cli`` used to load them through the model readers, the workflow and the
analysis modules, so ``mrf --help``, ``mrf profile`` and ``mrf hardware`` paid for libraries
they never use. Each check runs in a fresh interpreter, because the test process has loaded
them already.
"""

import subprocess
import sys
import textwrap

import pytest

from mrfoundry.app import cli, cli_hardware, hot_spot_cost, report_export

HEAVY_MODULES = ("trimesh", "scipy", "mrfoundry.analysis.convergence")
SUBPROCESS_TIMEOUT_S = 120

_CHECK = textwrap.dedent(
    """
    import contextlib
    import io
    import sys

    from mrfoundry.app import cli

    with contextlib.redirect_stdout(io.StringIO()), contextlib.suppress(SystemExit):
        cli.main({argv!r})
    {extra}
    print(",".join(name for name in {heavy!r} if name in sys.modules))
    """
)


def _loaded_heavy_modules(
    argv: list[str], extra: str = "", heavy: tuple[str, ...] = HEAVY_MODULES
) -> list[str]:
    """Run ``cli.main(argv)`` in a fresh interpreter; return those of ``heavy`` it loaded."""
    code = _CHECK.format(argv=argv, extra=extra, heavy=heavy)
    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=SUBPROCESS_TIMEOUT_S,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    return [name for name in result.stdout.strip().split(",") if name]


@pytest.mark.parametrize(
    "argv",
    [
        ["--help"],
        ["--version"],
        ["profile", "--help"],
        ["profile", "show", "--help"],
        ["hardware", "--help"],
        ["analyze", "--help"],
        ["hot-spots", "--help"],
        ["report", "--help"],
        ["solidify", "--help"],
    ],
    ids=" ".join,
)
def test_help_and_version_load_no_model_libraries(argv: list[str]) -> None:
    assert _loaded_heavy_modules(argv) == []


@pytest.mark.parametrize("argv", [["--help"], ["export-step", "--help"]], ids=" ".join)
def test_help_does_not_load_ocp(argv: list[str]) -> None:
    # ``cli_step`` imports ``step_export``, which loads OCP (about a second), in the command.
    assert _loaded_heavy_modules(argv, heavy=("OCP",)) == []


def test_a_profile_command_loads_no_model_libraries() -> None:
    # The command runs (and reports the missing directory) without reading a model.
    assert _loaded_heavy_modules(["profile", "show", "no-such-profile-dir"]) == []


def test_the_hardware_sizes_load_no_model_libraries() -> None:
    # ``mrf hardware`` itself asks the operating system, so only its formatting runs here.
    extra = "from mrfoundry.app import cli_hardware; cli_hardware._size(1024**3)"
    assert _loaded_heavy_modules(["--version"], extra=extra) == []


def test_the_report_format_choices_are_those_of_report_export() -> None:
    assert cli._REPORT_FORMATS == report_export.REPORT_FORMATS


def test_the_hardware_gib_is_the_one_of_hot_spot_cost() -> None:
    assert cli_hardware._BYTES_PER_GIB == hot_spot_cost.BYTES_PER_GIB
