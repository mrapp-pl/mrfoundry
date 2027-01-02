"""``mrf mesh``: generate the voxel grid of a project's casting model and print its figures.

Usage::

    mrf mesh <project.mrcast> [--spacing-mm X] [--thinnest-wall-mm T]
             [--surface-out <surface.stl|surface.vtk>] [--force]

It shows the first grid an analysis would use before one is run (a second, finer one for unclear
hot spots is not made): the model is imported from the
project as ``mrf analyze`` does it, and the grid comes from
:func:`mrfoundry.mesh.generate_voxel_grid` with the same grid options and thread count.
Nothing is stored in the project. When stderr is a terminal, the command says there what it is
doing before each slow step (:func:`mrfoundry.app.cli_analysis.print_progress`).

``--surface-out`` writes the voxel boundary surface
(:func:`mrfoundry.mesh.voxel_boundary_surface`) as a binary STL or a legacy ASCII VTK file,
by the file suffix, with the vertices in millimeters (the unit ``mrf import`` assumes for an
STL file). An existing file is replaced only with ``--force``, and never the project file or,
through a link, another ``.mrcast`` file.
A binary STL file stores float32 coordinates: when these would merge neighboring voxel planes
of the surface (a model far from the origin compared with the voxel spacing), nothing is
written and the command ends with an error.

Exit codes: 0 success (warnings allowed), 1 error (as in the other commands, also an existing
surface file without ``--force``, or a surface that STL cannot hold), 2 invalid command line,
including an unknown surface suffix or a surface path that cannot be written. ``cli.py``
registers the command with :func:`add_mesh_parser`. This module does not import Qt.
"""

from __future__ import annotations

import argparse
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Final, TextIO

from mrfoundry.app.cli_analysis import (
    _cell_limit_text,
    add_grid_options,
    analysis_threads,
    print_progress,
)
from mrfoundry.app.cli_args import EXIT_ERROR, EXIT_OK, EXIT_USAGE, require_output_folder
from mrfoundry.app.file_suffix import file_suffix
from mrfoundry.app.path_checks import path_exists, path_is_file
from mrfoundry.app.project_file_name import writes_to_project_name
from mrfoundry.core.units import m_to_mm, mm_to_m
from mrfoundry.project import load_project

if TYPE_CHECKING:
    # Imported in the functions that use them: they load NumPy, trimesh and SciPy, which
    # ``mrf --help`` and the commands without a model do not need.
    import numpy as np
    from numpy.typing import NDArray

    from mrfoundry.app.mesh_figures import MeshFigure
    from mrfoundry.mesh import GeneratedVoxelGrid, VoxelBoundarySurface

__all__ = ["add_mesh_parser", "mesh_rows"]

_SURFACE_SUFFIXES: Final = (".stl", ".vtk")

_LABELS: Final[Mapping[str, str]] = {
    "spacing": "spacing (x, y, z)",
    "requested_spacing": "requested spacing",
    "grid_shape": "grid",
    "cell_count": "cells",
    "inside_count": "inside voxels",
    "peak_memory": "working memory per pass that grows with the grid",
    "thinnest_wall": "thinnest wall",
    "voxels_across_thinnest_wall": "voxels across the thinnest wall",
    "voxel_volume": "voxel volume",
    "model_volume": "model volume",
    "volume_deviation": "voxel volume deviation",
    "unresolved_surface": "surface with no inside voxel nearby",
    "unresolved_gap": "surface with no outside voxel nearby",
    "thin_section": "surface on too thin sections",
    "located_unresolved_surface": "located, no inside voxel nearby",
    "located_unresolved_gap": "located, no outside voxel nearby",
    "located_thin_section": "located, too thin sections",
    "estimate_passes": "automatic-spacing passes",
    "warnings": "warnings",
}
"""Label of every ``MeshQuantity``, by its value: the enum is in a module that loads SciPy."""

_STATES: Final[Mapping[str, str]] = {
    "given": "given",
    "estimated": "estimated",
    "from_thinnest_wall": "chosen from the thinnest wall",
    "refined_to_cells": "finer than the thinnest wall needs, for the hot spots",
    "not_determined": "not determined",
    "solid_not_resolved": "not determined (part of the solid is not resolved)",
    "bodies_nearly_touch": "not determined (separate bodies nearly touch)",
    "not_found": "not found",
    "not_measured": "not measured",
    "settled": "settled",
    "not_settled": "NOT settled",
    "spacing_given": "the spacing was given",
    "thinnest_wall_given": "the thinnest wall was given",
}
"""Words for every ``MeshState``, by its value."""


def add_mesh_parser(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Register ``mesh`` on the subparsers of the ``mrf`` parser."""
    mesh = commands.add_parser(
        "mesh",
        help="generate the voxel grid of a project and print its figures (nothing is stored)",
        description=(
            "Generate the voxel grid of the project's casting model, the first one an analysis "
            "with the same grid options would use, and print its figures. Without --spacing-mm "
            "the analysis can go on to a finer grid of up to about 50 million cells, where hot "
            "spots stay unclear. The project file is not changed."
        ),
    )
    mesh.add_argument("project", help="the .mrcast project file (not changed)")
    add_grid_options(mesh)
    mesh.add_argument(
        "--surface-out",
        metavar="PATH",
        help=(
            "also write the boundary surface of the inside voxels, in millimeters, as "
            "STL or VTK (by the suffix: .stl or .vtk)"
        ),
    )
    mesh.add_argument(
        "--force", action="store_true", help="overwrite the surface file if it exists"
    )
    mesh.set_defaults(handler=_mesh)


def _mesh(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    from mrfoundry.app.model_readers import build_reader_registry, close_idle_step_readers
    from mrfoundry.mesh import generate_voxel_grid, voxel_boundary_surface
    from mrfoundry.mesh.errors import CellLimitError
    from mrfoundry.workflow import import_casting_model_from_project
    from mrfoundry.workflow.distance_analysis import ANALYSIS_GRID_CELLS

    # The check and its text are the ones of cli._require_project_file (``cli`` imports this
    # module, so it cannot be imported from there).
    project = Path(args.project)
    if not path_is_file(project):
        raise FileNotFoundError(f"project file not found: {project}")
    surface_out = None if args.surface_out is None else Path(args.surface_out)
    if surface_out is not None:
        # Checked before the grid is generated, which can take long.
        try:
            _check_surface_path(surface_out)
        except (OSError, ValueError) as exc:
            print(f"error: {exc}", file=err)
            return EXIT_USAGE
        # Refused as by the other commands (exit code 1, through cli.main()).
        _require_replaceable(surface_out, project, overwrite=args.force)

    loaded = load_project(project)
    if loaded.project.casting_model is None:
        raise ValueError(f"project {loaded.project.name!r} has no casting model to mesh")
    print_progress("reading the casting model of the project...", err)
    imported = import_casting_model_from_project(loaded, build_reader_registry())
    # The command reads no other model: free the memory of the reader before the grid is made.
    close_idle_step_readers()
    for import_warning in imported.warnings:
        print(f"warning: {import_warning.message}", file=err)
    spacing_mm: float | None = args.spacing_mm
    wall_mm: float | None = args.thinnest_wall_mm
    print_progress("generating the voxel grid...", err)
    try:
        generated = generate_voxel_grid(
            imported.mesh,
            None if spacing_mm is None else mm_to_m(spacing_mm),
            thinnest_wall_m=None if wall_mm is None else mm_to_m(wall_mm),
            parallel=analysis_threads(),
            locate_quality=True,
            refine_to_cells=ANALYSIS_GRID_CELLS,  # the first grid of mrf analyze
        )
    except CellLimitError as exc:
        raise ValueError(_cell_limit_text(exc, spacing_given=spacing_mm is not None)) from exc

    for row in mesh_rows(generated, import_warnings=len(imported.warnings)):
        print(row, file=out)
    for warning in generated.warnings:
        print(f"warning: {warning.message}", file=err)

    if surface_out is None:
        return EXIT_OK
    print_progress("writing the voxel boundary surface...", err)
    grid = generated.grid
    surface = voxel_boundary_surface(grid.mask, grid.origin_m, grid.spacing_m)
    if surface.triangle_count == 0:
        print("error: no voxel lies inside the solid, so there is no surface to write", file=err)
        return EXIT_ERROR
    try:
        _write_surface(surface, surface_out)
    except OSError as exc:
        # strerror, not the whole exception: that one names the surface file again.
        print(f"error: cannot write the surface to {surface_out}: {exc.strerror or exc}", file=err)
        return EXIT_USAGE
    print(f"surface: {surface_out} ({surface.triangle_count} triangles, vertices in mm)", file=out)
    return EXIT_OK


def mesh_rows(generated: GeneratedVoxelGrid, *, import_warnings: int) -> list[str]:
    """The figures of a generated grid, one line each (warnings are only counted).

    The figures are those of :func:`mrfoundry.app.mesh_figures.mesh_figures`, which also says
    what ``generated`` must carry and what ``import_warnings`` is; here are only the words.
    """
    from mrfoundry.app.mesh_figures import mesh_figures

    return [_row(figure) for figure in mesh_figures(generated, import_warnings=import_warnings)]


def _row(figure: MeshFigure) -> str:
    """The line of one figure: its label, its numbers with their units and its state."""
    from mrfoundry.app.wall_text import PLUS_MINUS

    label = _LABELS[figure.quantity]
    state = "" if figure.state is None else _STATES[figure.state]
    texts = [value.text for value in figure.values]
    numbers = [f"{value.text} {value.unit}".rstrip() for value in figure.values]
    limit = "" if figure.limit is None else f"{figure.limit.text} {figure.limit.unit}".rstrip()

    match figure.quantity.value:
        case "spacing":
            text = f"{' x '.join(texts)} {figure.values[0].unit}"
        case "grid_shape":
            text = f"{' x '.join(texts)} voxels"
        case "peak_memory":
            text = f"at most {numbers[0]} (PEAK_BYTES_PER_CELL = {texts[1]} bytes per cell)"
        case "requested_spacing" | "thinnest_wall" if numbers:
            text = f"{f' {PLUS_MINUS} '.join(numbers)} ({state})"
        case "voxels_across_thinnest_wall":
            text = f"{texts[0] if texts else state} (at least {limit} needed)"
        case "thin_section":
            label += f" (below {limit})" if limit else ""
            text = numbers[0] if numbers else state
        case "located_unresolved_surface" | "located_unresolved_gap" | "located_thin_section" if (
            texts
        ):
            text = f"{texts[0]} of {texts[1]} samples, on {texts[2]} triangles"
        case "estimate_passes":
            text = f"{texts[0]}, estimate {state}" if texts else f"none ({state})"
        case _:
            text = numbers[0] if numbers else state
    return f"{label}: {text}"


def _check_surface_path(output: Path) -> None:
    """Raise ``ValueError`` or ``OSError`` for a path that cannot name a surface file."""
    require_output_folder(output)
    if file_suffix(output).lower() not in _SURFACE_SUFFIXES:
        raise ValueError(f"unknown surface file suffix (use .stl or .vtk): {output}")


def _require_replaceable(output: Path, project: Path, *, overwrite: bool) -> None:
    """Refuse the project file, a link to a project, and an existing file without ``overwrite``."""
    exists = path_exists(output)
    if exists and output.samefile(project):
        raise ValueError(f"the surface file must differ from the project file: {output}")
    # Before the check for an existing file, whose message suggests --force.
    if writes_to_project_name(output):
        raise ValueError(f"the surface file is a link to a project file: {output}")
    if exists and not overwrite:
        raise FileExistsError(f"surface file already exists: {output} (use --force)")


def _axes_with_merged_planes(vertices_mm: NDArray[np.float64]) -> list[str]:
    """The axes along which float32 gives two voxel planes of the surface one coordinate."""
    import numpy as np

    merged = []
    for name, coordinates_mm in zip("xyz", vertices_mm.T, strict=True):
        # The vertices of one voxel plane share the same float64 coordinate, and rounding
        # keeps the order, so only neighbors in the sorted planes can become equal.
        planes_mm = np.unique(coordinates_mm)
        with np.errstate(over="ignore"):  # planes beyond the float32 range all become inf
            stored_mm = planes_mm.astype(np.float32)
        if np.any(stored_mm[1:] == stored_mm[:-1]):
            merged.append(name)
    return merged


def _stl_bytes(surface: VoxelBoundarySurface, vertices_mm: NDArray[np.float64]) -> bytes:
    """The surface as a binary STL file.

    Raises:
        ValueError: If the float32 coordinates of the file would merge voxel planes, which
            leaves triangles without area and drops voxel layers.
    """
    import trimesh

    merged = _axes_with_merged_planes(vertices_mm)
    if merged:
        raise ValueError(
            "the surface cannot be written as STL: the model lies so far from the origin that "
            "the float32 coordinates of an STL file would merge neighboring voxel planes along "
            f"{', '.join(merged)}; move the model nearer the origin or "
            "use a .vtk file, which stores more digits"
        )
    mesh = trimesh.Trimesh(vertices_mm, surface.triangles, process=False)
    content = mesh.export(file_type="stl")
    assert isinstance(content, bytes)  # binary STL, not the ASCII variant
    return content


def _vtk_bytes(surface: VoxelBoundarySurface, vertices_mm: NDArray[np.float64]) -> bytes:
    import pyvista
    from vtkmodules.vtkIOLegacy import vtkPolyDataWriter

    poly = pyvista.PolyData.from_regular_faces(vertices_mm, surface.triangles.astype(int))
    # Written to a string, not by VTK to the path, so that STL and VTK share one atomic write.
    writer = vtkPolyDataWriter()
    writer.SetInputData(poly)
    writer.SetHeader("mrFOUNDRY voxel boundary surface, millimeters")
    writer.SetFileTypeToASCII()
    writer.WriteToOutputStringOn()
    writer.Write()
    return str(writer.GetOutputString()).encode("ascii")


def _write_surface(surface: VoxelBoundarySurface, output: Path) -> None:
    """Write the surface atomically as STL or VTK, by the suffix, in millimeters.

    Nothing is written when an STL file cannot hold the surface (see :func:`_stl_bytes`).
    """
    from mrfoundry.app.report_export import write_report_bytes

    # A unit conversion for the file only (rule 1); m_to_mm works on an array too.
    vertices_mm = m_to_mm(1.0) * surface.vertices_m
    if file_suffix(output).lower() == ".stl":
        content = _stl_bytes(surface, vertices_mm)
    else:
        content = _vtk_bytes(surface, vertices_mm)
    # The caller prints "cannot write the surface to ..." itself, so the error is the reason only.
    write_report_bytes(output, content, error_prefix="")
