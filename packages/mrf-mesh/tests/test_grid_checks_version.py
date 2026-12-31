"""The number of the grid checks is raised when a check is added (issue #2678).

A stored analysis keeps the warnings of its grid. Only ``GRID_CHECKS_VERSION`` tells that a check
was added after it. No test can see that a check finds more than before: the docstring of the
constant asks for a new number then, too.
"""

import ast
import importlib
from collections.abc import Iterator
from pathlib import Path

import mrfoundry.mesh
from mrfoundry.mesh import GRID_CHECKS_VERSION

OTHER_MODULES = {"material_domain.py", "surface_attribution.py"}
"""Their warnings are not those of a generated grid: they come with the domain of the simulation and
with the modulus. Every other module is read, so a check in a new one is found."""

_FIRST = frozenset(
    {
        "coordinate_band_voxels",
        "given_thinnest_wall_m",
        "hidden_section_thickness_m",
        "inside_cells",
        "near_body_pairs",
        "spacing_m",
        "surface_orientation",
        "thin_section_fraction",
        "thinnest_wall_estimate_change_voxels",
        "unresolved_gap_fraction",
        "unresolved_surface_fraction",
        "voxel_volume_deviation",
        "voxels_across_smallest_extent",
        "voxels_across_thinnest_wall",
    }
)

QUANTITIES_OF_VERSION = {
    "1": _FIRST,
    # The same quantities. Surface without metal no longer hides a lost or thin wall (issue #2751).
    "2": _FIRST,
    # Narrow places are searched on the surface mesh, too.
    "3": _FIRST | {"narrow_place_thickness_m"},
    # The same quantities. Pins and ribs that are lower than wide are found, too (issue #3143).
    "4": _FIRST | {"narrow_place_thickness_m"},
}
"""What the checks of each version warn about. A new quantity here means a new version: add an
entry and raise ``GRID_CHECKS_VERSION``, and leave the entries of the older versions alone."""


def _warned_quantities(folder: Path) -> Iterator[str]:
    """Return the ``quantity`` of every warning in the source of the modules of the grid checks."""
    for path in sorted(folder.glob("**/*.py")):
        if path.name in OTHER_MODULES:
            continue
        module = importlib.import_module(f"mrfoundry.mesh.{path.stem}")
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not (isinstance(node, ast.keyword) and node.arg == "quantity"):
                continue
            if isinstance(node.value, ast.Constant):
                yield str(node.value.value)
            else:
                assert isinstance(node.value, ast.Name), ast.dump(node.value)
                yield str(getattr(module, node.value.id))


def test_a_new_check_comes_with_a_new_version() -> None:
    folder = Path(mrfoundry.mesh.__path__[0])
    assert set(_warned_quantities(folder)) == QUANTITIES_OF_VERSION[GRID_CHECKS_VERSION]
    assert max(QUANTITIES_OF_VERSION, key=int) == GRID_CHECKS_VERSION
