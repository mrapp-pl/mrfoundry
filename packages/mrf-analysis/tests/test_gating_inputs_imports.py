"""``mrfoundry.analysis.gating_inputs`` loads trimesh only when it snaps ingates.

trimesh is heavy, so the module imports it inside the function that needs it, not at
module level. Other modules (``mrfoundry.geometry``) may still load trimesh on import, so a
probe of ``sys.modules`` after importing this module would not single it out; the test
reads the module's own top-level imports instead.
"""

from __future__ import annotations

import ast
import importlib.util
from pathlib import Path

_MODULE = "mrfoundry.analysis.gating_inputs"
_LAZY = "trimesh"


def _is_type_checking(test: ast.expr) -> bool:
    return (isinstance(test, ast.Name) and test.id == "TYPE_CHECKING") or (
        isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING"
    )


def _module_level_imports(statements: list[ast.stmt]) -> list[str]:
    """Names imported when the module runs: not in functions, classes or TYPE_CHECKING."""
    names: list[str] = []
    for statement in statements:
        if isinstance(statement, ast.Import):
            names.extend(alias.name for alias in statement.names)
        elif isinstance(statement, ast.ImportFrom) and statement.level == 0:
            names.append(statement.module or "")
        elif isinstance(statement, ast.If):
            if not _is_type_checking(statement.test):
                names.extend(_module_level_imports(statement.body))
            names.extend(_module_level_imports(statement.orelse))
        elif isinstance(statement, ast.Try):
            for block in (statement.body, statement.orelse, statement.finalbody):
                names.extend(_module_level_imports(block))
            for handler in statement.handlers:
                names.extend(_module_level_imports(handler.body))
        elif isinstance(statement, ast.With):
            names.extend(_module_level_imports(statement.body))
    return names


def test_gating_inputs_does_not_import_trimesh_at_module_level() -> None:
    spec = importlib.util.find_spec(_MODULE)
    assert spec is not None
    assert spec.origin is not None
    tree = ast.parse(Path(spec.origin).read_text(encoding="utf-8"))
    imports = _module_level_imports(tree.body)
    assert "numpy" in imports  # the walk sees the module's real imports
    assert [name for name in imports if name.split(".")[0] == _LAZY] == []
