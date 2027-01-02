"""Every package declares the distributions its ``src/`` imports directly (issue #510).

A package that imports a third-party module (or another ``mrfoundry`` package) only because
some other declared dependency happens to pull it in breaks as soon as that dependency stops
doing so. This test reads the imports of each workspace package with ``ast`` (no package is
imported) and compares them with the ``[project] dependencies`` of its own ``pyproject.toml``.
A distribution of an extra (``[project.optional-dependencies]``) may be missing, so it counts as
declared only for an import that a ``try`` with ``except ImportError`` guards.
"""

import ast
import re
import sys
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
PACKAGES = ROOT / "packages"

# Top-level import names whose distribution has another name. Every other import name is
# taken to be its own distribution name (compared after PEP 503 normalization), so a
# missing entry here shows up as an undeclared dependency, never as a silent pass.
IMPORT_TO_DISTRIBUTION = {
    "OCP": "cadquery-ocp-novtk",
    "PIL": "pillow",
    "vtkmodules": "vtk",
}

# The first-party namespace: ``mrfoundry.<name>`` lives in the distribution ``mrf-<name>``.
NAMESPACE = "mrfoundry"
FIRST_PARTY_PREFIX = "mrf-"


def normalize(name: str) -> str:
    """Distribution name normalized as in PEP 503 (case and ``-``/``_``/``.`` runs)."""
    return re.sub(r"[-_.]+", "-", name).lower()


def declared_distributions(pyproject: Path, *, extras: bool = False) -> set[str]:
    """Normalized names of the ``[project] dependencies`` of ``pyproject``, or of its extras."""
    with pyproject.open("rb") as handle:
        project = tomllib.load(handle)["project"]
    requirements = project.get("dependencies", [])
    if extras:
        extra = project.get("optional-dependencies", {})
        requirements = [requirement for listed in extra.values() for requirement in listed]
    names = set()
    for requirement in requirements:
        match = re.match(r"\s*([A-Za-z0-9][A-Za-z0-9._-]*)", requirement)
        assert match is not None, f"{pyproject}: unreadable requirement {requirement!r}"
        names.add(normalize(match.group(1)))
    return names


def imported_modules(source: str) -> set[str]:
    """Absolute modules imported by ``source``: ``mrfoundry.<name>`` or a top-level name.

    Relative imports stay inside the package and are left out, as are the standard
    library and ``__future__``.
    """
    modules: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            if node.module == NAMESPACE:
                names = [f"{NAMESPACE}.{alias.name}" for alias in node.names]
            else:
                names = [node.module]
        else:
            continue
        for name in names:
            parts = name.split(".")
            if parts[0] in sys.stdlib_module_names or parts[0] == "__future__":
                continue
            modules.add(".".join(parts[:2]) if parts[0] == NAMESPACE else parts[0])
    return modules


class _DropGuardedImports(ast.NodeTransformer):
    """Empties the body of every ``try`` that has an ``except ImportError``."""

    def visit_Try(self, node: ast.Try) -> ast.Try:
        self.generic_visit(node)
        caught = {
            name.id
            for handler in node.handlers
            if handler.type is not None
            for name in ast.walk(handler.type)
            if isinstance(name, ast.Name)
        }
        if caught & {"ImportError", "ModuleNotFoundError"}:
            node.body = [ast.Pass()]
        return node


def unguarded_modules(source: str) -> set[str]:
    """The modules of ``imported_modules`` that ``source`` cannot do without."""
    return imported_modules(ast.unparse(_DropGuardedImports().visit(ast.parse(source))))


def distribution_of(module: str) -> str:
    """Normalized distribution name that provides ``module`` (from ``imported_modules``)."""
    if module.startswith(f"{NAMESPACE}."):
        return normalize(FIRST_PARTY_PREFIX + module.removeprefix(f"{NAMESPACE}."))
    return normalize(IMPORT_TO_DISTRIBUTION.get(module, module))


def undeclared_imports(package_dir: Path) -> dict[str, list[str]]:
    """Distribution -> files of ``package_dir/src`` that import it without declaring it."""
    own = normalize(package_dir.name)
    declared = declared_distributions(package_dir / "pyproject.toml")
    optional = declared_distributions(package_dir / "pyproject.toml", extras=True)
    src = package_dir / "src"
    missing: dict[str, list[str]] = {}
    for path in sorted(src.rglob("*.py")):
        source = path.read_text(encoding="utf-8")
        unguarded = unguarded_modules(source)
        for module in imported_modules(source):
            distribution = distribution_of(module)
            allowed = declared if module in unguarded else declared | optional
            if distribution != own and distribution not in allowed:
                missing.setdefault(distribution, []).append(path.relative_to(src).as_posix())
    return missing


def undeclared_message(package_name: str, missing: dict[str, list[str]]) -> str:
    """Failure message for ``missing`` (from ``undeclared_imports``) that says how to fix it."""
    return (
        f"{package_name} imports distributions it does not declare in its pyproject.toml: "
        f"{missing}. Declare each one, or, if an import name differs from the name of the "
        "distribution that provides it (e.g. yaml from pyyaml), add it to "
        "IMPORT_TO_DISTRIBUTION in this test."
    )


def python_packages() -> list[Path]:
    """Workspace packages with a ``pyproject.toml`` and a ``src/`` directory."""
    return sorted(
        path.parent for path in PACKAGES.glob("*/pyproject.toml") if (path.parent / "src").is_dir()
    )


@pytest.mark.parametrize("package_dir", python_packages(), ids=lambda path: path.name)
def test_package_declares_its_direct_imports(package_dir: Path) -> None:
    missing = undeclared_imports(package_dir)
    assert missing == {}, undeclared_message(package_dir.name, missing)


def test_every_python_package_is_checked() -> None:
    names = {path.name for path in python_packages()}
    assert {"mrf-core", "mrf-rules", "mrf-app"} <= names
    assert names == {path.parents[1].name for path in PACKAGES.glob("*/src/mrfoundry")}


def test_every_mapped_import_is_used() -> None:
    """No stale entries: each mapped import name is imported by some package."""
    used = {
        module
        for package_dir in python_packages()
        for path in (package_dir / "src").rglob("*.py")
        for module in imported_modules(path.read_text(encoding="utf-8"))
    }
    assert set(IMPORT_TO_DISTRIBUTION) <= used


def test_imported_modules_reads_absolute_third_party_and_first_party_imports() -> None:
    source = (
        "from __future__ import annotations\n"
        "import os, json\n"
        "import numpy as np\n"
        "import scipy.ndimage\n"
        "from pydantic import BaseModel\n"
        "from mrfoundry.core.units import x\n"
        "from mrfoundry import project\n"
        "from . import sibling\n"
        "from .models import Model\n"
        "if True:\n"
        "    import OCP.gp\n"
    )
    assert imported_modules(source) == {
        "numpy",
        "scipy",
        "pydantic",
        "mrfoundry.core",
        "mrfoundry.project",
        "OCP",
    }


@pytest.mark.parametrize(
    ("module", "distribution"),
    [
        ("mrfoundry.core", "mrf-core"),
        ("OCP", "cadquery-ocp-novtk"),
        ("vtkmodules", "vtk"),
        ("PySide6", "pyside6"),
        ("numpy", "numpy"),
    ],
)
def test_distribution_of(module: str, distribution: str) -> None:
    assert distribution_of(module) == distribution


def test_declared_distributions_strip_specifiers_and_normalize(tmp_path: Path) -> None:
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(
        '[project]\nname = "x"\ndependencies = [\n'
        '    "PySide6>=6.8",\n    "cadquery_ocp.novtk>=8",\n    "mrf-core",\n'
        "    \"numpy ; python_version >= '3.13'\",\n]\n",
        encoding="utf-8",
    )
    assert declared_distributions(pyproject) == {
        "pyside6",
        "cadquery-ocp-novtk",
        "mrf-core",
        "numpy",
    }


def test_undeclared_import_is_reported(tmp_path: Path) -> None:
    package_dir = tmp_path / "mrf-demo"
    module_dir = package_dir / "src" / "mrfoundry" / "demo"
    module_dir.mkdir(parents=True)
    (package_dir / "pyproject.toml").write_text(
        '[project]\nname = "mrf-demo"\ndependencies = ["mrf-core"]\n', encoding="utf-8"
    )
    (module_dir / "a.py").write_text(
        "import pydantic\nfrom mrfoundry.core import units\nfrom mrfoundry.demo import b\n"
        "from mrfoundry.project import models\n",
        encoding="utf-8",
    )
    assert undeclared_imports(package_dir) == {
        "pydantic": ["mrfoundry/demo/a.py"],
        "mrf-project": ["mrfoundry/demo/a.py"],
    }


@pytest.mark.parametrize(
    ("source", "missing"),
    [
        ("try:\n    import h5py\nexcept ImportError:\n    h5py = None\n", False),
        ("import h5py\n", True),
        ("try:\n    import h5py\nexcept ValueError:\n    h5py = None\n", True),
        ("try:\n    import h5py\nexcept ImportError:\n    pass\nimport h5py\n", True),
        ("try:\n    import yaml\nexcept ImportError:\n    yaml = None\n", True),
    ],
    ids=["guarded", "not guarded", "other error", "guarded once", "in no extra"],
)
def test_an_extra_declares_only_guarded_imports(tmp_path: Path, source: str, missing: bool) -> None:
    package_dir = tmp_path / "mrf-demo"
    (package_dir / "src").mkdir(parents=True)
    (package_dir / "pyproject.toml").write_text(
        '[project]\nname = "mrf-demo"\n[project.optional-dependencies]\nresults = ["h5py>=3"]\n',
        encoding="utf-8",
    )
    (package_dir / "src" / "a.py").write_text(source, encoding="utf-8")
    assert bool(undeclared_imports(package_dir)) is missing


def test_failure_message_points_to_the_import_name_map() -> None:
    message = undeclared_message("mrf-demo", {"yaml": ["mrfoundry/demo/a.py"]})
    assert "mrf-demo" in message
    assert "'yaml': ['mrfoundry/demo/a.py']" in message
    assert "IMPORT_TO_DISTRIBUTION" in message
