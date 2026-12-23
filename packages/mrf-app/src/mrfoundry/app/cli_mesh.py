"""``mrf mesh``: generate the voxel grid of a project's casting model and print its figures.

Usage::

    mrf mesh <project.mrcast> [--spacing-mm X] [--thinnest-wall-mm T]
             [--surface-out <surface.stl|surface.vtk>] [--force]

It shows the grid an analysis would use before one is run: the model is imported from the
project as ``mrf analyze`` does it, and the grid comes from
:func:`mrfoundry.mesh.generate_voxel_grid` with the same grid options and thread count.
Nothing is stored in the project. When stderr is a terminal, the command says there what it is
doing before each slow step (:func:`mrfoundry.app.cli_analysis.print_progress`).

``--surface-out`` writes the voxel boundary surface
(:func:`mrfoundry.mesh.voxel_boundary_surface`) as a binary STL or a legacy ASCII VTK file,
by the file suffix, with the vertices in millimeters (the unit ``mrf import`` assumes for an
STL file). An existing file is replaced only with ``--force``, and never the project file.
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
from pathlib import Path
from typing import TYPE_CHECKING, Final, TextIO

from mrfoundry.app.cli_analysis import (
    _cell_limit_text,
    _voxels_across_text,
    add_grid_options,
    analysis_threads,
    print_progress,
)
from mrfoundry.app.cli_args import EXIT_ERROR, EXIT_OK, EXIT_USAGE, require_output_folder
from mrfoundry.app.file_suffix import file_suffix
from mrfoundry.app.path_checks import path_exists, path_is_file
from mrfoundry.core.units import format_significant, m3_to_cm3, m_to_mm, mm_to_m
from mrfoundry.project import AnalysisWarning, load_project

if TYPE_CHECKING:
    # Imported in the functions that use them: they load NumPy, trimesh and SciPy, which
    # ``mrf --help`` and the commands without a model do not need.
    import numpy as np
    from numpy.typing import NDArray

    from mrfoundry.mesh import GeneratedVoxelGrid, VoxelBoundarySurface

__all__ = ["add_mesh_parser", "mesh_rows"]

_SURFACE_SUFFIXES: Final = (".stl", ".vtk")


def add_mesh_parser(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Register ``mesh`` on the subparsers of the ``mrf`` parser."""
    mesh = commands.add_parser(
        "mesh",
        help="generate the voxel grid of a project and print its figures (nothing is stored)",
        description=(
            "Generate the voxel grid of the project's casting model, the one an analysis "
            "with the same grid options would use, and print its figures. The project file "
            "is not changed."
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
    from mrfoundry.app.model_readers import build_reader_registry
    from mrfoundry.mesh import generate_voxel_grid, voxel_boundary_surface
    from mrfoundry.mesh.errors import CellLimitError
    from mrfoundry.workflow import import_casting_model_from_project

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

    ``generated`` must carry the fill check and the located fill check, as
    :func:`~mrfoundry.mesh.generate_voxel_grid` gives them with ``locate_quality=True``.
    ``import_warnings`` is the number of warnings of the model import, counted with those of
    the grid, as ``mrf analyze`` counts both.
    """
    from mrfoundry.app.modulus_text import deviation_percent
    from mrfoundry.app.wall_text import PLUS_MINUS, format_length_mm, format_with_uncertainty_mm
    from mrfoundry.mesh.fill_check import VOLUME_DEVIATION_RTOL
    from mrfoundry.mesh.generate import PEAK_BYTES_PER_CELL
    from mrfoundry.workflow.distance_analysis import BYTES_PER_MEGABYTE

    grid, fill, located = generated.grid, generated.fill_check, generated.located_fill_check
    assert fill is not None  # see the docstring
    assert located is not None

    def percent(fraction: float | None) -> str:
        return "not measured" if fraction is None else f"{format_significant(100 * fraction, 3)} %"

    def located_row(name: str, hits: object, samples: int, triangles: int) -> str:
        return f"located, {name}: {hits} of {samples} samples, on {triangles} triangles"

    spacing = " x ".join(format_length_mm(h) for h in grid.spacing_m)
    given_spacing = generated.spacing_mode == "explicit"
    origin = "given" if given_spacing else "chosen from the thinnest wall"
    memory_mb = format_significant(PEAK_BYTES_PER_CELL * grid.cell_count / BYTES_PER_MEGABYTE, 3)
    rows = [
        f"spacing (x, y, z): {spacing} mm",
        f"requested spacing: {format_length_mm(generated.requested_spacing_m[0])} mm ({origin})",
        f"grid: {' x '.join(str(n) for n in grid.shape)} voxels",
        f"cells: {grid.cell_count}",
        f"inside voxels: {grid.inside_count}",
        f"working memory per pass that grows with the grid: at most {memory_mb} MB "
        f"(PEAK_BYTES_PER_CELL = {PEAK_BYTES_PER_CELL} bytes per cell)",
    ]

    thickness, source = generated.thinnest_wall_m, generated.thinnest_wall_source
    minimum = format_significant(generated.min_voxels_across_wall)
    if thickness is None:
        reason = (
            "not determined (part of the solid is not resolved)"
            if source == "estimated"
            else "not found"
        )
        rows.append(f"thinnest wall: {reason}")
    else:
        uncertainty = generated.thinnest_wall_uncertainty_m
        if uncertainty is not None and uncertainty > 0:
            value, plus_minus = format_with_uncertainty_mm(thickness, uncertainty)
            wall = f"{value} mm {PLUS_MINUS} {plus_minus} mm"
        else:
            wall = f"{format_length_mm(thickness)} mm"
        rows.append(f"thinnest wall: {wall} ({source})")
    voxels = generated.voxels_across_thinnest_wall
    if voxels is None:
        rows.append(f"voxels across the thinnest wall: not determined (at least {minimum} needed)")
    else:
        flags = [
            AnalysisWarning(code=w.code.value, message=w.message, quantity=w.quantity)
            for w in generated.warnings
        ]
        across = _voxels_across_text(voxels, generated.min_voxels_across_wall, flags)
        rows.append(f"voxels across the thinnest wall: {across} (at least {minimum} needed)")

    deviation = deviation_percent(fill.volume_deviation, VOLUME_DEVIATION_RTOL)
    rows += [
        f"voxel volume: {format_significant(m3_to_cm3(fill.voxel_volume_m3))} cm3",
        f"model volume: {format_significant(m3_to_cm3(fill.mesh_volume_m3))} cm3",
        f"voxel volume deviation: {deviation} %",
        "surface with no inside voxel nearby: " + percent(fill.unresolved_surface_fraction),
        "surface with no outside voxel nearby: " + percent(fill.unresolved_gap_fraction),
    ]
    thin = "surface on too thin sections"
    if fill.thin_section_m is not None:
        thin += f" (below {format_length_mm(fill.thin_section_m)} mm)"
    rows.append(f"{thin}: {percent(fill.thin_section_fraction)}")

    samples = int(located.samples.sum())
    rows += [
        located_row(
            "no inside voxel nearby",
            int(located.unresolved_surface_samples.sum()),
            samples,
            int(located.unresolved_surface.sum()),
        ),
        located_row(
            "no outside voxel nearby",
            int(located.unresolved_gap_samples.sum()),
            samples,
            int(located.unresolved_gap.sum()),
        ),
    ]
    hits, queried = located.thin_section_hits, located.thin_section_samples
    flagged = located.thin_section
    if hits is None or queried is None or flagged is None:
        rows.append("located, too thin sections: not measured")
    else:
        rows.append(
            located_row(
                "too thin sections", int(hits.sum()), int(queried.sum()), int(flagged.sum())
            )
        )

    passes = len(generated.estimate_passes)
    if passes:
        settled = "settled" if generated.estimate_stable else "NOT settled"
        rows.append(f"automatic-spacing passes: {passes}, estimate {settled}")
    else:
        given = "spacing" if given_spacing else "thinnest wall"
        rows.append(f"automatic-spacing passes: none (the {given} was given)")
    rows.append(f"warnings: {import_warnings + len(generated.warnings)}")
    return rows


def _check_surface_path(output: Path) -> None:
    """Raise ``ValueError`` or ``OSError`` for a path that cannot name a surface file."""
    require_output_folder(output)
    if file_suffix(output).lower() not in _SURFACE_SUFFIXES:
        raise ValueError(f"unknown surface file suffix (use .stl or .vtk): {output}")


def _require_replaceable(output: Path, project: Path, *, overwrite: bool) -> None:
    """Refuse the project file, and an existing file without ``overwrite``."""
    if path_exists(output):
        if output.samefile(project):
            raise ValueError(f"the surface file must differ from the project file: {output}")
        if not overwrite:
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
