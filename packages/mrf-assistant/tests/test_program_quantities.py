"""Every warning quantity that a tool can return is a name that the assistant knows.

The model sees only the names in ``PROGRAM_QUANTITIES``: any other one can be a text from a
file, so it is left out. A new warning whose quantity is missing there loses its name without an
error. This test finds the quantities in the source of all packages below the assistant: the
constants ``*_QUANTITY``, the mappings ``*_QUANTITIES`` and the names written into a call.
"""

import ast
import importlib
from collections.abc import Iterable, Iterator, Mapping
from pathlib import Path

import pytest

from mrfoundry.assistant import read_tools
from mrfoundry.assistant.read_tools import PROGRAM_QUANTITIES

_PACKAGES = Path(__file__).parents[2]
_NOT_BELOW_THE_ASSISTANT = {"app", "assistant", "cad", "report"}
"""The assistant must not import them (import-linter), so no tool returns their warnings. A new
package is searched until it is named here."""

_NO_WARNING_NAMES = {"INPUT_QUANTITIES": "the units of the inputs of a foundry profile"}
"""Constants that are named like quantities of warnings and are something else."""

_TWO_GRIDS = "no tool compares an analysis with one on a finer grid"
_SOLIDIFICATION = "no tool runs a solidification calculation or reads its results"
NOT_RETURNED = {
    "mrfoundry.analysis.convergence": _TWO_GRIDS,
    "mrfoundry.analysis.feeding": "no tool calculates feeding routes",
    "mrfoundry.analysis.feeding_convergence": _TWO_GRIDS,
    "mrfoundry.analysis.hot_spot_convergence": _TWO_GRIDS,
    "mrfoundry.mesh.material_domain": _SOLIDIFICATION,
    "mrfoundry.rules.riser": "no tool sizes a riser",
    "mrfoundry.solid": _SOLIDIFICATION,
    "mrfoundry.workflow.hot_spot_check": _SOLIDIFICATION,
    "mrfoundry.workflow.solidification": _SOLIDIFICATION,
}
"""Modules and packages whose warnings no tool can return, with the reason. Take a module out when a tool
starts to use it, and add it to ``PROGRAM_QUANTITIES``."""


def _exception(module_name: str) -> str | None:
    """Return the entry of ``NOT_RETURNED`` that a module falls under."""
    return next(
        (one for one in NOT_RETURNED if f"{module_name}.".startswith(f"{one}.")),
        None,
    )


def _sources() -> dict[str, Path]:
    """Return the modules of the packages below the assistant."""
    return {
        ".".join(path.relative_to(source).with_suffix("").parts).removesuffix(".__init__"): path
        for source in sorted(_PACKAGES.glob("*/src"))
        for path in sorted(source.glob("mrfoundry/*/**/*.py"))
        if path.relative_to(source).parts[1] not in _NOT_BELOW_THE_ASSISTANT
    }


def _constant_names(tree: ast.Module) -> Iterator[str]:
    """Return the public constants of a module that hold quantities."""
    for node in tree.body:
        targets = node.targets if isinstance(node, ast.Assign) else [getattr(node, "target", None)]
        for target in targets:
            if (
                isinstance(target, ast.Name)
                and target.id.endswith(("_QUANTITY", "_QUANTITIES"))
                and not target.id.startswith("_")
                and target.id not in _NO_WARNING_NAMES
            ):
                yield target.id


def _written_names(tree: ast.Module) -> Iterator[str]:
    """Return the quantities written into a call: ``quantity="spacing_m"``."""
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.keyword)
            and node.arg == "quantity"
            and isinstance(node.value, ast.Constant)
            and isinstance(node.value.value, str)
        ):
            yield node.value.value


def _values(names: Iterable[str]) -> Iterable[str]:
    return names.values() if isinstance(names, Mapping) else names


def _quantities(module_name: str, path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found = set(_written_names(tree))
    for name in _constant_names(tree):
        value = getattr(importlib.import_module(module_name), name)
        found |= set([value] if isinstance(value, str) else _values(value))
    return found


@pytest.fixture(scope="module")
def missing() -> dict[str, set[str]]:
    """The quantities that the assistant does not know, by module."""
    found = {name: _quantities(name, path) for name, path in _sources().items()}
    assert sum(map(len, found.values())) > len(PROGRAM_QUANTITIES)  # the search finds something
    return {name: new for name, all_ in found.items() if (new := all_ - PROGRAM_QUANTITIES)}


def test_every_quantity_that_a_tool_can_return_is_known(missing: dict[str, set[str]]) -> None:
    unknown = {name: sorted(new) for name, new in missing.items() if _exception(name) is None}
    assert unknown == {}, (
        "the assistant drops the names of these warnings: add the module to PROGRAM_QUANTITIES "
        "in read_tools.py, or to NOT_RETURNED here if no tool can return them"
    )


def test_every_exception_is_needed(missing: dict[str, set[str]]) -> None:
    assert set(map(_exception, missing)) - {None} == NOT_RETURNED.keys()


def test_no_tool_uses_a_module_of_an_exception() -> None:
    """It covers what the tools import themselves, not what those functions call."""
    modules = {
        name: getattr(value, "__module__", None) or getattr(value, "__name__", None)
        for name, value in vars(read_tools).items()
    }
    used = {
        name: module
        for name, module in modules.items()
        if isinstance(module, str) and _exception(module) is not None
    }
    assert used == {}


def test_all_forms_of_a_quantity_are_found() -> None:
    tree = ast.parse(
        "A_QUANTITY = 'a'\n"
        "B_QUANTITY: Final = 'b'\n"
        "C_QUANTITIES: Final[Mapping[str, str]] = {'x': 'c'}\n"
        "_D_QUANTITY = 'd'\n"
        "INPUT_QUANTITIES = {'mass_kg': 'kg'}\n"
        "QUANTITY_LIMIT = 1\n"
        "def f():\n"
        "    return RuleWarning(quantity='e', message='m')\n"
        "g(quantity=A_QUANTITY)\n"
    )
    assert list(_constant_names(tree)) == ["A_QUANTITY", "B_QUANTITY", "C_QUANTITIES"]
    assert list(_written_names(tree)) == ["e"]
