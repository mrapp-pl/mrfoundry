"""``mrf set-mold`` and ``mrf set-alloy``: edit the mold setup and the alloy of a project.

Usage::

    mrf set-mold <project.mrcast> [--top AXIS] [--parting-height MM | --no-parting-plane]
    mrf set-alloy <project.mrcast> --alloy ID (--profile DIR | --materials DIR)
                  [--public-materials DIR]

``mrf set-mold`` does what the desktop app does when the user chooses the mold top
(Orientation menu) and places the flat parting plane (parting plane panel): it replaces the
``mold_orientation`` and ``parting_plane`` of the project's casting model, validated by the
same :class:`~mrfoundry.project.CastingModelRef`, updates ``modified_at`` and saves the
project with its files and provenance unchanged (the app records no provenance step for
these choices either). ``--top`` takes the axis names of the app; another mold top removes
the parting plane, whose offset is measured along it, unless ``--parting-height`` places it
again in the same call. ``--parting-height`` is the signed offset in millimeters from the
model origin along the mold top, as the panel shows it, within the range of the model
along the mold top (the range of the panel's controls); ``--no-parting-plane`` removes the
plane.

``mrf set-alloy`` stores the alloy of the project (workflow step 4) in ``alloy_id``. The
alloys come from the public material layer with the ``materials/`` of a foundry profile
(``--profile``) or a materials directory (``--materials``) on top, as
:mod:`mrfoundry.app.alloy_choice` lists them; an id that is not an alloy there is an error.
It updates ``modified_at`` and nothing else, as ``mrf set-mold`` does. The public layer is the
one of the source checkout, or the one given with ``--public-materials``.
``mrf set-alloy`` is the only command besides ``mrf profile`` that takes a profile; it loads
the whole profile but uses only its materials.

``cli.py`` registers the commands and uses :func:`_mold_top_text` and :func:`_parting_plane_text`
for ``mrf info`` too. The model readers and the workflow are imported in the commands that use
them, so that ``mrf --help`` does not load trimesh or SciPy. The module does not import Qt.
"""

from __future__ import annotations

import argparse
from datetime import UTC, datetime
from pathlib import Path
from typing import TextIO

from mrfoundry.app.alloy_choice import (
    AlloyChoice,
    UnknownAlloyError,
    load_alloy_registry,
    require_alloy,
)
from mrfoundry.app.cli_args import EXIT_OK, finite_length
from mrfoundry.app.cli_profile import manifest_warnings, public_layer
from mrfoundry.app.path_checks import path_is_file
from mrfoundry.core.constants import TODO_SOURCE
from mrfoundry.core.materials import MaterialLoadError
from mrfoundry.core.profile import ProfileLoadError, load_profile
from mrfoundry.core.units import (
    LENGTH_ZERO_BELOW_M,
    VECTOR_COMPONENT_ZERO_BELOW,
    display_zero,
    format_significant,
    m_to_mm,
    mm_to_m,
)
from mrfoundry.project import (
    AXIS_DIRECTIONS,
    CastingModelRef,
    LoadedProject,
    MoldOrientation,
    MoldUpAxis,
    PartingPlane,
    load_project,
    save_project,
)

__all__ = ["EXIT_OK", "add_project_edit_parsers"]


def add_project_edit_parsers(
    commands: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    """Register ``set-mold`` and ``set-alloy`` on the subparsers of the ``mrf`` parser."""
    set_mold = commands.add_parser(
        "set-mold",
        help="set the mold top and the flat parting plane of a .mrcast project",
        description=(
            "Set the mold top (the model axis that points against gravity while pouring) "
            "and place the flat parting plane, as the desktop app does. Another mold top "
            "removes the parting plane, because its offset is measured along the mold top; "
            "give --parting-height in the same call to place it again. Nothing else in the "
            "project changes."
        ),
    )
    set_mold.add_argument("project", help="the .mrcast project file")
    set_mold.add_argument(
        "--top",
        choices=tuple(AXIS_DIRECTIONS),
        help="model axis that points to the mold top (default: keep the stored mold top)",
    )
    plane = set_mold.add_mutually_exclusive_group()
    plane.add_argument(
        "--parting-height",
        type=finite_length,
        metavar="MM",
        help=(
            "place the flat parting plane at this signed offset in mm from the model origin "
            "along the mold top, within the range of the model along it"
        ),
    )
    plane.add_argument("--no-parting-plane", action="store_true", help="remove the parting plane")
    set_mold.set_defaults(usage_error=set_mold.error, handler=_set_mold)

    set_alloy = commands.add_parser(
        "set-alloy",
        help="set the alloy of a .mrcast project from the alloys of a profile or materials",
        description=(
            "Set the alloy of the project to an alloy of the public material layer with a "
            "foundry profile's materials/ (--profile) or a materials directory (--materials) "
            "on top. An id that is not an alloy there is an error. Nothing else in the "
            "project changes."
        ),
    )
    set_alloy.add_argument("project", help="the .mrcast project file")
    set_alloy.add_argument("--alloy", required=True, metavar="ID", help="the alloy id")
    layer = set_alloy.add_mutually_exclusive_group(required=True)
    layer.add_argument(
        "--profile", type=Path, metavar="DIR", help="a foundry profile directory (ADR 0017)"
    )
    layer.add_argument(
        "--materials",
        type=Path,
        metavar="DIR",
        help="a materials directory loaded on top of the public layer (ADR 0010)",
    )
    set_alloy.add_argument(
        "--public-materials",
        type=Path,
        metavar="DIR",
        help="the public data/materials (default: the one of the source checkout)",
    )
    set_alloy.set_defaults(handler=_set_alloy)


def _require_project_file(project: str | Path) -> Path:
    """Return ``project`` as a path, or raise the CLI's error for a missing or non-file path.

    The check and its text are the ones of ``cli._require_project_file`` (``cli`` imports this
    module, so it cannot be imported from there), as in :mod:`mrfoundry.app.cli_analysis`.
    """
    path = Path(project)
    if not path_is_file(path):
        raise FileNotFoundError(f"project file not found: {path}")
    return path


def _set_mold(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    from mrfoundry.workflow import merge_stored_analyses

    axis: MoldUpAxis | None = args.top
    height_mm: float | None = args.parting_height
    if axis is None and height_mm is None and not args.no_parting_plane:
        # An invalid command line: usage, one error line and exit code 2, before the project
        # is read, so a missing project file does not hide the missing option.
        args.usage_error("nothing to set: give --top, --parting-height or --no-parting-plane")
    path = _require_project_file(args.project)
    loaded = load_project(path)
    reference = loaded.project.casting_model
    if reference is None:
        raise ValueError(f"the project has no casting model: {path}")
    orientation = reference.mold_orientation
    plane = reference.parting_plane
    removed_by_top = False
    if axis is not None:
        new_orientation = MoldOrientation.from_axis(axis)
        if new_orientation != orientation:
            removed_by_top = plane is not None
            orientation, plane = new_orientation, None
    if args.no_parting_plane:
        plane = None
    if height_mm is not None:
        if orientation is None:
            raise ValueError("a parting plane needs a mold top: give --top")
        offset_m = mm_to_m(height_mm)
        offset_m = _check_parting_range(loaded, orientation, offset_m, err)
        plane = PartingPlane(offset_m=offset_m)
    if removed_by_top and plane is None and not args.no_parting_plane:
        # --no-parting-plane removes the plane on purpose: no note asks to place it again.
        print(
            "note: the parting plane was removed: place it again for the new mold top",
            file=err,
        )
    updated = CastingModelRef.model_validate(
        {**reference.model_dump(), "mold_orientation": orientation, "parting_plane": plane}
    )
    changed = updated != reference
    if changed:
        project = loaded.project.model_copy(
            update={"casting_model": updated, "modified_at": datetime.now(UTC)}
        )
        held = LoadedProject(project=project, provenance=loaded.provenance, files=loaded.files)
        # Read the file again right before writing: an analysis that `mrf analyze` or the
        # desktop app stored while this command ran is kept. Another casting model in the
        # file raises ProjectMismatchError (a ValueError), reported by main() as `error:`.
        merged = merge_stored_analyses(load_project(path), held)
        save_project(merged.project, path, merged.files, provenance=merged.provenance)
    print(f"{'updated' if changed else 'unchanged'} {path}", file=out)
    print(f"mold top: {_mold_top_text(updated.mold_orientation)}", file=out)
    print(f"parting plane: {_parting_plane_text(updated.parting_plane)}", file=out)
    return EXIT_OK


def _set_alloy(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    from mrfoundry.workflow import merge_stored_analyses

    path = _require_project_file(args.project)  # before the materials, which take longer
    public_dir: Path | None = args.public_materials
    if public_dir is None:
        layer = public_layer()
        if layer is None:
            raise ValueError(
                "public material layer not bundled: this installation has no data/materials; "
                "give it with --public-materials"
            )
        public_dir = layer.materials_dir
    warnings: list[str] = []
    try:
        if args.profile is not None:
            # Loaded here, not in load_alloy_registry, for the manifest: a draft profile warns.
            profile = load_profile(args.profile, public_materials_dir=public_dir)
            registry = profile.materials
            warnings = manifest_warnings(profile.manifest, profile.content_hash)
        else:
            registry = load_alloy_registry(public_dir, materials_dir=args.materials)
    except (MaterialLoadError, ProfileLoadError) as exc:
        raise ValueError(str(exc)) from exc  # reported like any other error, see main()
    except RecursionError as exc:
        # Only a safety net for a recursion elsewhere: ``mrf-core`` reports a TOML file nested
        # too deeply as its own load error naming the file, caught above. A bare RecursionError
        # does not say which file was being processed.
        if args.profile is not None:
            failed, source = "profile does not load", args.profile
        else:
            failed, source = "materials do not load", args.materials
        msg = f"{failed}: recursion limit exceeded while loading {source} or {public_dir}"
        raise ValueError(msg) from exc
    for warning in warnings:  # before any error below, so a draft never goes unnoticed
        print(f"warning: {warning}", file=err)
    try:
        choice = require_alloy(registry, args.alloy)
    except UnknownAlloyError as exc:
        raise ValueError(f"unknown alloy: {exc}") from exc
    loaded = load_project(path)
    changed = loaded.project.alloy_id != choice.alloy_id
    if changed:
        project = loaded.project.model_copy(
            update={"alloy_id": choice.alloy_id, "modified_at": datetime.now(UTC)}
        )
        held = LoadedProject(project=project, provenance=loaded.provenance, files=loaded.files)
        # As in _set_mold: an analysis stored while this command ran is kept.
        merged = merge_stored_analyses(load_project(path), held)
        save_project(merged.project, path, merged.files, provenance=merged.provenance)
    print(f"{'updated' if changed else 'unchanged'} {path}", file=out)
    print(f"alloy: {choice.alloy_id}", file=out)
    for line in _alloy_lines(choice):
        print(f"  {line}", file=out)
    return EXIT_OK


def _alloy_lines(choice: AlloyChoice) -> list[str]:
    """The alloy's family, confidence and sources, as the material registry gives them."""
    sources = ", ".join(choice.source_keys) or "none cited"
    if choice.needs_source:
        sources += f" ({TODO_SOURCE} in an entry)"
    return [
        f"family: {choice.family if choice.family is not None else 'not given'}",
        f"confidence: {choice.confidence if choice.confidence is not None else 'no entries'}",
        f"layers: {', '.join(choice.layers) or 'none'}",
        f"origins: {', '.join(choice.origins) or 'none'}",
        f"sources: {sources}",
    ]


_NOTE_BELOW_MM = 1000.0
"""Height below which six significant digits are finer than the two decimals of the panel."""


def _check_parting_range(
    loaded: LoadedProject, orientation: MoldOrientation, offset_m: float, err: TextIO
) -> float:
    """Return the offset clamped to the model's range along the mold top, or refuse it.

    The range is the panel's: ends rounded as its spin box rounds them, so the exact edge of
    a model with float32 vertices is accepted and then stored as the true edge. A note on
    ``err`` says so when the stored height differs from the given one at six significant
    digits. Where those are no finer than the panel's decimals (from 1 m up) there is no note:
    the two heights read the same on the panel. The note also gives the edge as the panel
    shows it where that differs, because the ``parting plane:`` line prints it that way.
    """
    from mrfoundry.app.model_readers import build_reader_registry
    from mrfoundry.app.parting_range import (
        model_range_along_m,
        parting_height_in_range,
        parting_height_text,
    )
    from mrfoundry.workflow import import_casting_model_from_project

    surface = import_casting_model_from_project(loaded, build_reader_registry()).mesh
    low_m, high_m = model_range_along_m(surface.vertices_m, orientation.up)
    if not parting_height_in_range(offset_m, low_m, high_m):
        raise ValueError(
            f"the parting height {parting_height_text(offset_m)} mm is outside the model along "
            f"the mold top: {parting_height_text(low_m)} to {parting_height_text(high_m)} mm"
        )
    stored_m = min(max(offset_m, low_m), high_m)
    given = format_significant(m_to_mm(display_zero(offset_m, LENGTH_ZERO_BELOW_M)))
    stored = format_significant(m_to_mm(display_zero(stored_m, LENGTH_ZERO_BELOW_M)))
    if given != stored and abs(m_to_mm(offset_m)) < _NOTE_BELOW_MM:
        shown = parting_height_text(stored_m)
        rounded = "" if shown == stored else f" (shown as {shown} mm)"
        print(
            f"note: the parting height {given} mm was adjusted to the model edge, "
            f"{stored} mm{rounded}",
            file=err,
        )
    return stored_m


def _mold_top_text(orientation: MoldOrientation | None) -> str:
    """Return the mold-top direction: the axis (e.g. ``+z``), the vector, or ``not set``."""
    if orientation is None:
        return "not set"
    if orientation.axis is not None:
        return orientation.axis
    components = (display_zero(value, VECTOR_COMPONENT_ZERO_BELOW) for value in orientation.up)
    return "({}, {}, {})".format(*(format_significant(value, 6) for value in components))


def _parting_plane_text(plane: PartingPlane | None) -> str:
    """Return the offset of the flat parting plane along the mold top, or ``not set``."""
    if plane is None:
        return "not set"
    from mrfoundry.app.parting_range import parting_height_text

    return f"{parting_height_text(plane.offset_m)} mm along the mold top (flat)"
