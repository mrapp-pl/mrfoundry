"""Every warning quantity that a tool can return is a name that the assistant knows.

The model sees only the names in ``PROGRAM_QUANTITIES``: any other one can be a text from a
file, so it is left out. A new warning whose quantity is missing there loses its name without an
error. This test finds the quantities in the source of all packages below the assistant: the
constants ``*_QUANTITY``, the mappings ``*_QUANTITIES`` and the names written into a call. A call
that gives its quantity in another way fails too. These stay unseen: a name that is passed on
through a helper without the keyword ``quantity``, and a constant in a class or under an ``if``.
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
    "mrfoundry.analysis.feeding_convergence": _TWO_GRIDS,
    "mrfoundry.analysis.hot_spot_convergence": _TWO_GRIDS,
    "mrfoundry.mesh.material_domain": _SOLIDIFICATION,
    "mrfoundry.rules.riser": "no tool sizes a riser",
    "mrfoundry.solid": _SOLIDIFICATION,
    "mrfoundry.workflow.hot_spot_check": _SOLIDIFICATION,
    "mrfoundry.workflow.solidification": _SOLIDIFICATION,
}
"""Modules and packages whose warnings no tool can return, with the reason. Take a module out when a
tool starts to use it, and add it to ``PROGRAM_QUANTITIES``."""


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
    """Return the constants of a module that hold quantities."""
    for node in tree.body:
        targets = node.targets if isinstance(node, ast.Assign) else [getattr(node, "target", None)]
        for target in targets:
            if (
                isinstance(target, ast.Name)
                and target.id.endswith(("_QUANTITY", "_QUANTITIES"))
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


def _hidden_names(tree: ast.Module) -> Iterator[str]:
    """Return the quantities of calls that the search cannot read.

    A variable or a field in lower case is fine: it passes on a name from somewhere else.
    """
    for node in ast.walk(tree):
        if not (isinstance(node, ast.keyword) and node.arg == "quantity"):
            continue
        value = node.value
        name = {ast.Name: "id", ast.Attribute: "attr"}.get(type(value))
        constant = "" if name is None else getattr(value, name)
        if isinstance(value, ast.JoinedStr | ast.IfExp | ast.BinOp) or (
            constant.isupper() and not constant.endswith("_QUANTITY")
        ):
            yield f"line {value.lineno}: {ast.unparse(value)}"


def _values(names: Iterable[str]) -> Iterable[str]:
    return names.values() if isinstance(names, Mapping) else names


def _quantities(module_name: str, path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found = set(_written_names(tree))
    for name in _constant_names(tree):
        value = getattr(importlib.import_module(module_name), name)
        if name.endswith("_QUANTITY"):
            assert isinstance(value, str), f"{module_name}.{name} is not the name of a quantity"
        names = {value} if isinstance(value, str) else set(_values(value))
        assert all(isinstance(one, str) for one in names), f"{module_name}.{name} holds no names"
        found |= names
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
    needed = set(map(_exception, missing))
    assert NOT_RETURNED.keys() - needed == set(), (
        "take these out of NOT_RETURNED: the assistant knows their names now, or they have none"
    )


def test_every_quantity_can_be_read_from_the_source() -> None:
    hidden = {
        name: found
        for name, path in _sources().items()
        if (found := list(_hidden_names(ast.parse(path.read_text(encoding="utf-8")))))
    }
    assert hidden == {}, "give each quantity a constant *_QUANTITY, so that it can be found"


def test_no_tool_uses_a_module_of_an_exception() -> None:
    """It covers what the assistant imports itself, not what those functions call. A name that a
    package passes on, such as one from ``mrfoundry.workflow``, is seen in ``read_tools`` only."""
    used = set()
    for path in sorted(Path(read_tools.__file__).parent.glob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module is not None:
                names = [node.module, *(f"{node.module}.{alias.name}" for alias in node.names)]
            else:
                continue
            used |= {(path.name, name) for name in names if _exception(name) is not None}
    # A name can also come from the package that the module is in.
    for name, value in vars(read_tools).items():
        origin = getattr(value, "__module__", None)
        if isinstance(origin, str) and _exception(origin) is not None:
            used.add((name, origin))
    assert used == set()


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
        "g(quantity=given.quantity)\n"
        "g(quantity=C_QUANTITIES[reason])\n"
        "g(quantity=f'wall_{n}')\n"
        "g(quantity='a' if n else 'b')\n"
        "g(quantity=OTHER)\n"
    )
    assert list(_constant_names(tree)) == [
        "A_QUANTITY",
        "B_QUANTITY",
        "C_QUANTITIES",
        "_D_QUANTITY",
    ]
    assert list(_written_names(tree)) == ["e"]
    assert [text.partition(": ")[2] for text in _hidden_names(tree)] == [
        "f'wall_{n}'",
        "'a' if n else 'b'",
        "OTHER",
    ]
