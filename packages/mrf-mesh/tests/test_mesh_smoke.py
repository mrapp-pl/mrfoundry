"""Smoke test: the mrfoundry.mesh package is importable and its names are unambiguous."""

import importlib
import importlib.util
import pkgutil
from types import FunctionType, ModuleType

import mrfoundry.mesh
from mrfoundry.mesh import voxelization, voxelize


def test_mesh_imports() -> None:
    module = importlib.import_module("mrfoundry.mesh")
    assert module.__doc__


def test_voxelize_function_and_voxelization_module_are_distinct() -> None:
    """Issue #639: the fill module no longer shares its name with the function it defines.

    Before the rename ``mrfoundry.mesh.voxelize`` was both a submodule and the re-exported
    function, so the attribute path gave the function and the module had to be taken from
    ``importlib``.
    """
    assert isinstance(voxelize, FunctionType)
    assert isinstance(voxelization, ModuleType)
    assert voxelization.__name__ == "mrfoundry.mesh.voxelization"
    assert voxelization.voxelize is voxelize
    assert mrfoundry.mesh.voxelize is voxelize
    assert mrfoundry.mesh.voxelization is importlib.import_module("mrfoundry.mesh.voxelization")
    assert importlib.util.find_spec("mrfoundry.mesh.voxelize") is None


def test_no_submodule_shares_a_name_with_a_public_name() -> None:
    """A submodule named like a re-exported name would be shadowed by it (issue #639)."""
    submodules = {info.name for info in pkgutil.iter_modules(mrfoundry.mesh.__path__)}
    assert submodules
    assert submodules.isdisjoint(mrfoundry.mesh.__all__)


def test_every_submodule_attribute_is_the_submodule() -> None:
    """No package attribute outside ``__all__`` shadows a submodule either (issue #639).

    The attribute is read before the import, which would rebind an attribute only for a
    submodule that was not imported yet.
    """
    submodules = sorted(info.name for info in pkgutil.iter_modules(mrfoundry.mesh.__path__))
    assert submodules
    for name in submodules:
        attribute = getattr(mrfoundry.mesh, name, None)
        module = importlib.import_module(f"mrfoundry.mesh.{name}")
        assert attribute is None or attribute is module, name
