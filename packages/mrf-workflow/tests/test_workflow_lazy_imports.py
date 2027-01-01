"""``import mrfoundry.workflow`` does not load the solidification solver or h5py (#2690).

The checks of what is loaded run in a fresh interpreter, because the test process has loaded
the solver already.
"""

import importlib
import subprocess
import sys

import pytest

from mrfoundry import workflow

SUBPROCESS_TIMEOUT_S = 120
LAZY_MODULES = (
    "filling_file",
    "filling_simulation",
    "hot_spot_check",
    "solidification",
    "solidification_file",
)
SOLVER_MODULES = (
    "mrfoundry.solid",
    "mrfoundry.flow",
    "h5py",
    *(f"mrfoundry.workflow.{m}" for m in LAZY_MODULES),
)


def _run(code: str) -> str:
    """Run ``code`` in a fresh interpreter; return what it printed."""
    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=SUBPROCESS_TIMEOUT_S,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


def _loaded_after(statement: str) -> list[str]:
    """The ``SOLVER_MODULES`` that are loaded after ``statement`` in a fresh interpreter."""
    code = f"import sys\n{statement}\nprint(*[m for m in {SOLVER_MODULES!r} if m in sys.modules])"
    return _run(code).split()


@pytest.mark.parametrize(
    "statement",
    [
        "import mrfoundry.workflow",
        "from mrfoundry.workflow import analyze_casting_model, calculate_gating",
        "import mrfoundry.workflow; dir(mrfoundry.workflow)",
        "import mrfoundry.workflow; hasattr(mrfoundry.workflow, 'no_such_name')",
    ],
)
def test_the_solver_is_not_loaded(statement: str) -> None:
    assert _loaded_after(statement) == []


def test_a_solidification_name_loads_the_solver() -> None:
    # Also a check of SOLVER_MODULES: a renamed module would make the test above say nothing.
    loaded = _loaded_after("from mrfoundry.workflow import save_solidification_run")
    assert set(loaded) >= {"mrfoundry.solid", "h5py", "mrfoundry.workflow.solidification_file"}


def test_a_star_import_has_every_public_name() -> None:
    code = (
        "from mrfoundry.workflow import *\n"
        "import mrfoundry.workflow as w\n"
        "print(*[n for n in w.__all__ if globals().get(n) is not getattr(w, n)])"
    )
    assert _run(code) == ""


def test_dir_lists_every_name_before_the_first_use() -> None:
    listed = _run("import mrfoundry.workflow as w; print(*dir(w))").split()
    assert set(listed) >= {*workflow.__all__, *LAZY_MODULES}


@pytest.mark.parametrize("module", LAZY_MODULES)
def test_a_lazy_module_is_an_attribute_of_the_package(module: str) -> None:
    code = f"import mrfoundry.workflow as w; print(w.{module}.__name__)"
    assert _run(code) == f"mrfoundry.workflow.{module}"


def test_the_lazy_names_are_public_and_those_of_their_module() -> None:
    for module, names in workflow._LAZY_NAMES.items():
        source = importlib.import_module(f"mrfoundry.workflow.{module}")
        for name in names:
            assert name in workflow.__all__
            assert getattr(workflow, name) is getattr(source, name)


def test_an_unknown_name_is_an_attribute_error() -> None:
    with pytest.raises(AttributeError, match=r"'mrfoundry\.workflow' has no attribute 'no_such'"):
        getattr(workflow, "no_such")  # noqa: B009  (mypy refuses workflow.no_such)
    with pytest.raises(ImportError, match="no_such"):
        exec("from mrfoundry.workflow import no_such")


def test_a_patch_of_a_lazy_module_does_not_stay_in_the_package() -> None:
    code = (
        "from unittest import mock\n"
        "import mrfoundry.workflow as w\n"
        "with mock.patch('mrfoundry.workflow.solidification.run_solidification', 'fake'):\n"
        "    w.run_solidification\n"
        "print(w.run_solidification is w.solidification.run_solidification)"
    )
    assert _run(code) == "True"
