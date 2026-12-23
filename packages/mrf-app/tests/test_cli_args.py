"""The shared exit codes and value parsers of ``mrf`` live in ``cli_args``, defined once."""

import ast
import subprocess
import sys
from pathlib import Path

import pytest

from mrfoundry.app import (
    cli,
    cli_analysis,
    cli_args,
    cli_entry,
    cli_hardware,
    cli_hot_spots,
    cli_profile,
)

_APP_SOURCES = Path(cli_args.__file__).parent

_EXIT_CODES = {"EXIT_OK": 0, "EXIT_ERROR": 1, "EXIT_USAGE": 2, "EXIT_INTERRUPTED": 130}

_ENTRY_COPY = ("cli_entry", "EXIT_INTERRUPTED")
"""The one deliberate copy: ``cli_entry`` imports only the standard library (it handles a
Ctrl-C during the startup imports), so it cannot import ``cli_args``; its value is pinned below."""


def _module_level_exit_codes(path: Path) -> list[str]:
    """Names ``EXIT_*`` that the module at ``path`` assigns at module level."""
    names: list[str] = []
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        targets: list[ast.expr] = []
        if isinstance(node, ast.Assign):
            targets = node.targets
        elif isinstance(node, ast.AnnAssign):
            targets = [node.target]
        names += [t.id for t in targets if isinstance(t, ast.Name) and t.id.startswith("EXIT_")]
    return names


def test_the_exit_codes_have_their_values() -> None:
    assert {name: getattr(cli_args, name) for name in _EXIT_CODES} == _EXIT_CODES


def test_each_exit_code_is_defined_only_in_cli_args() -> None:
    found = {
        (path.stem, name)
        for path in sorted(_APP_SOURCES.rglob("*.py"))
        for name in _module_level_exit_codes(path)
    }
    assert found == {("cli_args", name) for name in _EXIT_CODES} | {_ENTRY_COPY}
    assert cli_entry.EXIT_INTERRUPTED == cli_args.EXIT_INTERRUPTED


@pytest.mark.parametrize("name", sorted(_EXIT_CODES))
def test_the_cli_modules_use_the_shared_exit_codes(name: str) -> None:
    assert getattr(cli, name) is getattr(cli_args, name)
    for module in (cli_analysis, cli_hardware, cli_hot_spots, cli_profile):
        if hasattr(module, name):
            assert getattr(module, name) is getattr(cli_args, name)


@pytest.mark.parametrize("name", ["positive_length", "finite_length", "project_name"])
def test_cli_re_exports_the_value_parsers(name: str) -> None:
    assert name in cli.__all__
    assert getattr(cli, name) is getattr(cli_args, name)


def test_cli_analysis_re_exports_positive_length() -> None:
    assert cli_analysis.positive_length is cli_args.positive_length


def _modules_loaded_by(module: str) -> set[str]:
    """Names of the modules in ``sys.modules`` after importing ``module`` in a fresh Python."""
    code = f"import sys, {module}; print('\\n'.join(sorted(sys.modules)))"
    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=False, timeout=120
    )
    assert result.returncode == 0, result.stderr
    return set(result.stdout.splitlines())


def test_the_resolution_dialog_does_not_import_the_cli() -> None:
    loaded = _modules_loaded_by("mrfoundry.app.analysis_resolution")
    assert "mrfoundry.app.cli_args" in loaded
    assert "mrfoundry.app.cli" not in loaded


def test_cli_args_imports_no_other_project_module_than_the_path_checks() -> None:
    loaded = _modules_loaded_by("mrfoundry.app.cli_args")
    ours = {name for name in loaded if name.split(".")[0] == "mrfoundry"}
    assert ours == {
        "mrfoundry",
        "mrfoundry.app",
        "mrfoundry.app.cli_args",
        "mrfoundry.app.path_checks",
    }
