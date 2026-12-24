"""Checker for material data (run as ``uv run python tools/check_materials.py``).

By default it checks the public layer ``data/materials/*.toml``. With ``--path DIR --user-layer``
it checks a user/foundry directory on the user's own computer, layered on top of the public layer
(``--public-path``, default ``data/materials``).

The check fails (exit code 1) when:

- the directory or the BibTeX file is missing, or the directory or one below it cannot be listed,
- an entry of the BibTeX file is never closed (it hides every entry after it),
- a file is not valid UTF-8, starts with a UTF-8 byte order mark, is not valid TOML or fails
  the schema in :mod:`mrfoundry.core.materials` (unknown property, non-SI or wrong unit,
  missing qualifier, value outside its validity range, table temperatures not strictly
  increasing, both thermal models, missing provenance metadata, confidence above the ceiling
  of its origin, ...),
- a file is not named ``<id>.toml``, or a material id is defined twice,
- a file or subdirectory looks like material data but would not be loaded (``STEEL.TOML``,
  ``sub/steel.toml``): the loader reads only ``*.toml`` directly in the directory,
- the layers do not merge (a user layer changes a material's identity, a reference temperature
  without its enthalpy table, ...), or an interface names an alloy or mold that is not loaded,
- a ``bibtex_key`` is not in ``docs/theory/refs.bib``,
- an entry still has ``source = "TODO(source)"``, unless ``--allow-todo`` is given,
- in the public layer: an entry has no source, is a foundry or laboratory measurement, comes
  from a vendor document or a CALPHAD calculation, or declares a data license. Measurements and
  vendor documents belong to a foundry and stay in its user layer or foundry profile (rule 7).
  CALPHAD values and values derived from licensed databases (for example ODbL) stay out of the
  public repo until the license question is settled (ADR 0002, ADR 0010, issue #720).

A composition whose mass fractions sum above 1 is reported as a warning with the sum, never as
an error (issue #720); for a user layer, also after merging with the public layer.

An alloy with ``thermal_model = "cp_latent"`` that has neither ``melting_temperature_k`` nor a
``solid_fraction`` table is reported as a warning: it does not say where its latent heat is
released, so it cannot be simulated yet (ADR 0014). It still loads, since a file may hold part
of the data. A user layer is checked after merging with the public layer.

Exit code 0 means every material passed. Exit code 2 means wrong command-line arguments.
"""

import argparse
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TextIO

from mrfoundry.core.bibtex import (
    BIBTEX_READ_ERRORS,
    bibtex_problem_error,
    bibtex_read_error,
    load_bibtex,
)
from mrfoundry.core.constants import TODO_SOURCE
from mrfoundry.core.materials import (
    UNLOADED_PATH_MESSAGE,
    Layer,
    MaterialLoadError,
    Origin,
    ResolvedMaterial,
    ThermalModel,
    composition_sum_warning,
    load_material_file,
    load_materials,
    material_file_name,
    material_files,
    unloaded_layer_paths,
)
from mrfoundry.core.path_checks import PathReadError, directory_problem

__all__ = [
    "PUBLIC_LAYER_LICENSES",
    "PUBLIC_LAYER_ORIGINS",
    "CheckReport",
    "check_materials",
    "check_materials_with_keys",
    "main",
]

MATERIALS_DIR_RELATIVE = Path("data") / "materials"
BIBTEX_FILE_RELATIVE = Path("docs") / "theory" / "refs.bib"

PUBLIC_LAYER_LICENSES: frozenset[str] = frozenset()
"""Data licenses accepted in the public layer: none (ADR 0010, issue #720)."""

PUBLIC_LAYER_ORIGINS: frozenset[Origin] = frozenset({Origin.LITERATURE, Origin.DEFAULT})
"""Origins accepted in the public layer: measurements and vendor documents belong to a foundry's
user layer, and CALPHAD values stay in user layers until the license question is settled
(issue #720)."""

_MEASUREMENT_ORIGINS: frozenset[Origin] = frozenset(
    {Origin.FOUNDRY_MEASUREMENT, Origin.LAB_MEASUREMENT}
)


@dataclass
class CheckReport:
    """Outcome of :func:`check_materials`."""

    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    file_count: int = 0
    material_count: int = 0
    entry_count: int = 0

    @property
    def ok(self) -> bool:
        """Whether no errors were found (warnings are allowed)."""
        return not self.errors


def check_materials(
    materials_dir: Path,
    bibtex_path: Path,
    *,
    allow_todo: bool = False,
    public_layer: bool = True,
    public_dir: Path | None = None,
    extra_bibtex_keys: frozenset[str] = frozenset(),
) -> CheckReport:
    """Check every ``*.toml`` file in ``materials_dir``; all files are checked, all errors listed.

    Args:
        materials_dir: directory with one material per file.
        bibtex_path: BibTeX file the source keys must exist in.
        allow_todo: report ``TODO(source)`` as a warning instead of an error.
        public_layer: apply the public-layer rules (a source on every entry, no measurement,
            no data license).
        public_dir: for a user layer, the public layer it is merged with when checking
            the layering and the interface pairs. Without it, a user layer is checked alone.
        extra_bibtex_keys: further keys a source may cite, e.g. those of a foundry profile's
            own ``refs.bib`` (ADR 0017).
    """
    problem = directory_problem(materials_dir, "materials")
    if problem is not None:
        return CheckReport(errors=[f"{materials_dir}: {problem}"])
    errors: list[str] = []
    bibtex_keys: frozenset[str] | None = None
    try:
        bibtex = load_bibtex(bibtex_path)
    except BIBTEX_READ_ERRORS as error:
        errors.append(bibtex_read_error(bibtex_path, error))
    else:
        bibtex_keys = bibtex.keys
        errors.extend(bibtex_problem_error(bibtex_path, p) for p in bibtex.problems)
    report = check_materials_with_keys(
        materials_dir,
        bibtex_path,
        bibtex_keys,
        allow_todo=allow_todo,
        public_layer=public_layer,
        public_dir=public_dir,
        extra_bibtex_keys=extra_bibtex_keys,
    )
    report.errors[:0] = errors
    return report


def check_materials_with_keys(
    materials_dir: Path,
    bibtex_path: Path,
    bibtex_keys: frozenset[str] | None,
    *,
    allow_todo: bool = False,
    public_layer: bool = True,
    public_dir: Path | None = None,
    extra_bibtex_keys: frozenset[str] = frozenset(),
) -> CheckReport:
    """:func:`check_materials` with the keys of ``bibtex_path`` already read by the caller.

    A caller that checks more than the materials against the same BibTeX file (the foundry
    profile checker) reads the file once and reports a read error once.

    Args:
        materials_dir: directory with one material per file.
        bibtex_path: the BibTeX file ``bibtex_keys`` were read from, named in the errors.
        bibtex_keys: its keys, or ``None`` when the caller could not read it and has reported
            that; the source keys are then not checked against it.
        allow_todo: as in :func:`check_materials`.
        public_layer: as in :func:`check_materials`.
        public_dir: as in :func:`check_materials`.
        extra_bibtex_keys: as in :func:`check_materials`.
    """
    problem = directory_problem(materials_dir, "materials")
    if problem is not None:
        return CheckReport(errors=[f"{materials_dir}: {problem}"])
    report = CheckReport()

    def add_unread(error: PathReadError) -> None:
        if str(error) not in report.errors:  # the directory is listed twice below
            report.errors.append(str(error))

    for path in unloaded_layer_paths(materials_dir, on_error=add_unread):
        report.errors.append(f"{path}: {UNLOADED_PATH_MESSAGE}")
    origins: dict[str, Path] = {}
    for path in material_files(materials_dir, on_error=add_unread):
        report.file_count += 1
        try:
            material = load_material_file(path)
        except MaterialLoadError as error:
            report.errors.append(str(error))
            continue
        report.material_count += 1
        if path.name != material_file_name(material.id):
            report.errors.append(
                f"{path}: the file of material {material.id!r} must be named "
                f"{material_file_name(material.id)!r}"
            )
        if material.id in origins:
            report.errors.append(
                f"{path}: material id {material.id!r} is already defined in {origins[material.id]}"
            )
        else:
            origins[material.id] = path
        composition_sum = composition_sum_warning(material)
        if composition_sum is not None:
            report.warnings.append(f"{path}: {composition_sum.message}")
        for entry in material.entries:
            report.entry_count += 1
            where = f"{path}: {material.id}: {' '.join(entry.key)}"
            if entry.needs_source:
                message = f"{where}: source is {TODO_SOURCE}"
                (report.warnings if allow_todo else report.errors).append(message)
            elif entry.source is None and public_layer:
                report.errors.append(f"{where}: the public layer needs a source on every entry")
            if public_layer and entry.origin not in PUBLIC_LAYER_ORIGINS:
                report.errors.append(
                    f"{where}: origin {entry.origin.value!r} is {_origin_kind(entry.origin)}; "
                    "it belongs in a user layer, not the public layer"
                )
            if bibtex_keys is not None:
                for key in entry.source_keys:
                    if key not in bibtex_keys and key not in extra_bibtex_keys:
                        report.errors.append(f"{where}: bibtex_key {key!r} is not in {bibtex_path}")
            if (
                public_layer
                and entry.license is not None
                and entry.license not in PUBLIC_LAYER_LICENSES
            ):
                report.errors.append(
                    f"{where}: data license {entry.license!r} is not accepted in the public "
                    "layer until the license question is settled; keep it in a user layer"
                )
    if report.ok and bibtex_keys is not None:
        _check_layering(report, materials_dir, public_layer=public_layer, public_dir=public_dir)
    return report


def _origin_kind(origin: Origin) -> str:
    """What an origin that the public layer rejects is, for the error message."""
    if origin in _MEASUREMENT_ORIGINS:
        return "a measurement"
    if origin is Origin.CALPHAD:
        return "a CALPHAD calculation, kept out until the license question is settled"
    return "foundry data"


def _check_layering(
    report: CheckReport, materials_dir: Path, *, public_layer: bool, public_dir: Path | None
) -> None:
    """Merge the layers as the loader does: identity, reference temperature, interface pairs."""
    try:
        if public_layer:
            _warn_latent_heat_release(report, load_materials(materials_dir), Layer.PUBLIC)
        elif public_dir is not None:
            registry = load_materials(public_dir, materials_dir)
            _warn_merged_composition(report, registry, public_dir)
            _warn_latent_heat_release(report, registry, Layer.USER)
        else:
            report.warnings.append(
                f"{materials_dir}: checked without a public layer; layering and interface pairs "
                "were not checked"
            )
    except MaterialLoadError as error:
        report.errors.append(str(error))


def _warn_merged_composition(
    report: CheckReport, registry: Mapping[str, ResolvedMaterial], public_dir: Path
) -> None:
    """Warn about compositions above 1 that only the merge of both layers produces.

    A composition taken from one layer alone was already checked with its file.
    """
    for material_id, resolved in registry.items():
        layers = {
            item.layer for item in resolved.entries.values() if item.entry.prop == "composition"
        }
        if layers != {Layer.PUBLIC, Layer.USER}:
            continue
        warning = composition_sum_warning(resolved.material)
        if warning is not None:
            report.warnings.append(
                f"{material_id} merged with the public layer ({public_dir}): {warning.message}"
            )


def _warn_latent_heat_release(
    report: CheckReport, registry: Mapping[str, ResolvedMaterial], layer: Layer
) -> None:
    """Warn about ``cp_latent`` alloys that do not say where their latent heat is released.

    Only materials with an entry from ``layer``, the one being checked, are reported.
    """
    for material_id, resolved in registry.items():
        if resolved.material.thermal_model is not ThermalModel.CP_LATENT:
            continue
        if all(item.layer is not layer for item in resolved.entries.values()):
            continue
        names = {item.entry.prop for item in resolved.entries.values()}
        if names.isdisjoint({"melting_temperature_k", "solid_fraction"}):
            report.warnings.append(
                f"{material_id}: thermal_model 'cp_latent' has neither melting_temperature_k nor "
                "a solid_fraction table, so it does not say where the latent heat is released"
            )


def _print_report(report: CheckReport, out: TextIO) -> None:
    for warning in report.warnings:
        print(f"warning: {warning}", file=out)
    for error in report.errors:
        print(f"error: {error}", file=out)
    status = "OK" if report.ok else "FAILED"
    print(
        f"check_materials: {status}: {report.material_count} material(s) with "
        f"{report.entry_count} entr{'y' if report.entry_count == 1 else 'ies'} in "
        f"{report.file_count} file(s), {len(report.errors)} error(s), "
        f"{len(report.warnings)} warning(s)",
        file=out,
    )


def main(argv: Sequence[str] | None = None, *, root: Path | None = None) -> int:
    """Command-line entry point. Returns the process exit code.

    Args:
        argv: arguments without the program name (default: ``sys.argv[1:]``).
        root: repository root used for the default paths (default: the current directory).
    """
    base = Path.cwd() if root is None else root
    parser = argparse.ArgumentParser(
        prog="check_materials",
        description="Check material data: schema, SI units, provenance, sources and tables.",
    )
    parser.add_argument(
        "--path",
        type=Path,
        default=base / MATERIALS_DIR_RELATIVE,
        help="directory with the material TOML files (default: %(default)s)",
    )
    parser.add_argument(
        "--bib",
        type=Path,
        default=base / BIBTEX_FILE_RELATIVE,
        help="BibTeX file with the cited references (default: %(default)s)",
    )
    parser.add_argument(
        "--allow-todo",
        action="store_true",
        help=f"report {TODO_SOURCE} sources as warnings instead of errors",
    )
    parser.add_argument(
        "--user-layer",
        action="store_true",
        help=(
            "check a user/foundry layer: entries may lack a source, may be measurements and may "
            "declare a license"
        ),
    )
    parser.add_argument(
        "--public-path",
        type=Path,
        default=base / MATERIALS_DIR_RELATIVE,
        help="with --user-layer: the public layer it is merged with (default: %(default)s)",
    )
    args = parser.parse_args(argv)
    report = check_materials(
        args.path,
        args.bib,
        allow_todo=args.allow_todo,
        public_layer=not args.user_layer,
        public_dir=args.public_path if args.user_layer else None,
    )
    _print_report(report, sys.stdout if report.ok else sys.stderr)
    return 0 if report.ok else 1
