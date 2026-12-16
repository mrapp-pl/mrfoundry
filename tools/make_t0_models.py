"""Write the T0 reference solids as STEP and STL files, for the demo and by hand.

Usage::

    uv run python tools/make_t0_models.py OUTPUT_DIR [--solids cube plate ...]

For every T0 solid (cube, cylinder, sphere, plate, L, T and X junction; PLAN.md section 8,
test set T0) the tool writes ``<name>.step`` (the exact B-rep solid from
:func:`mrfoundry.cad.make_t0_solid`, AP214, in millimeters) and ``<name>.stl`` (the surface
mesh from :mod:`mrfoundry.geometry.t0`, in millimeters). No CAD file is committed to the
repository; the files are generated here, which is the point (rule 7 of AGENTS.md).

The dimensions are the T0 test dimensions of ``tools/m0_acceptance_report.py`` and
``tools/convergence_report.py``: ``SIZE_MM`` and ``WALL_MM``. They are **demo values**, test
geometry used to exercise the tool chain, not validation cases and not physical constants.
Nothing here computes an expected result: the numbers of the demo come from the analysis
code when you run it (see ``docs/demo-t0.md``).
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

from mrfoundry.cad import make_t0_solid, write_step
from mrfoundry.core.units import mm_to_m
from mrfoundry.geometry import t0

SIZE_MM = 100.0
"""Characteristic size of the demo solids (cube edge, cylinder and sphere diameter, plate and
junction extent). A demo value, equal to ``SIZE_M`` of ``tools/m0_acceptance_report.py``."""

WALL_MM = 20.0
"""Wall thickness of the demo plate and junctions. A demo value, equal to ``WALL_M`` of
``tools/m0_acceptance_report.py``."""

_SIZE_M = mm_to_m(SIZE_MM)
_WALL_M = mm_to_m(WALL_MM)

BUILDERS: dict[str, Callable[[], t0.T0Solid]] = {
    "cube": lambda: t0.cube(_SIZE_M),
    "cylinder": lambda: t0.cylinder(_SIZE_M / 2, _SIZE_M),
    "sphere": lambda: t0.sphere(_SIZE_M / 2),
    "plate": lambda: t0.plate(_WALL_M, _SIZE_M, _SIZE_M),
    "l_junction": lambda: t0.l_junction(_WALL_M, _SIZE_M, _SIZE_M),
    "t_junction": lambda: t0.t_junction(_WALL_M, _SIZE_M, _SIZE_M - _WALL_M, _SIZE_M),
    "x_junction": lambda: t0.x_junction(_WALL_M, _SIZE_M, _SIZE_M),
}
"""The demo T0 solids by name, in the same shapes as ``tools/m0_acceptance_report.py``."""


def _output_dir_error(directory: Path) -> str | None:
    """Return why ``directory`` cannot be the output folder, or ``None`` if it can.

    The first existing path among ``directory`` and its parents must be a folder, or
    ``mkdir`` fails with a traceback after nothing has been written.
    """
    for path in (directory, *directory.parents):
        if path.exists() or path.is_symlink():
            if path.is_dir():
                return None
            if path == directory:
                return f"'{directory}' exists and is not a directory"
            return f"'{path}' in '{directory}' is not a directory"
    return None


def write_t0_models(directory: Path, names: Sequence[str] | None = None) -> list[Path]:
    """Write ``<name>.step`` and ``<name>.stl`` for the given T0 solids (default: all).

    Returns the files written. The directory is created if it does not exist; existing
    files are overwritten.
    """
    directory.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for name in names or list(BUILDERS):
        solid = BUILDERS[name]()
        step = directory / f"{name}.step"
        write_step(make_t0_solid(solid), step, "AP214", verify=True)
        stl = directory / f"{name}.stl"
        # The surface mesh is in meters; STL carries no unit and the CLI assumes mm.
        mesh_mm = solid.mesh.to_trimesh()
        mesh_mm.vertices = mesh_mm.vertices * 1000.0
        mesh_mm.export(stl, file_type="stl")
        written += [step, stl]
    return written


def main(argv: Sequence[str] | None = None) -> int:
    """Run the tool and return its exit code."""
    parser = argparse.ArgumentParser(description="Write the T0 reference solids as STEP and STL.")
    parser.add_argument("output_dir", type=Path, help="the directory to write the files to")
    parser.add_argument(
        "--solids", nargs="+", choices=list(BUILDERS), metavar="NAME", help="default: all"
    )
    args = parser.parse_args(argv)
    error = _output_dir_error(args.output_dir)
    if error is not None:
        parser.error(f"argument output_dir: {error}")
    for path in write_t0_models(args.output_dir, args.solids):
        print(f"wrote {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
