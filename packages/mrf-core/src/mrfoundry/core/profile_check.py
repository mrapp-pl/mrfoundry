"""Checker for a foundry profile directory (``uv run python tools/check_profile.py --path DIR``).

The check fails (exit code 1) when:

- the profile directory, its ``profile.toml`` or the public BibTeX file is missing, the public
  BibTeX file or the profile's optional ``refs.bib`` cannot be read (not a regular file, not
  valid UTF-8: one error each, and the keys it would hold are not checked; a ``refs.bib``
  that is not valid UTF-8 also leaves the content hash uncompared), an entry of either file
  is never closed (it hides every entry after it: one error each; for the profile's
  ``refs.bib`` its keys are then not checked and the content hash is not compared), or the
  manifest is not valid UTF-8, starts with a UTF-8 byte order mark, is not valid TOML or
  fails its schema (unknown ``schema_version``, a released profile without
  ``content_hash``, ...),
- a ``*.toml`` file lies outside ``profile.toml``, the sections and ``materials/``, or lies
  in a section but would not be loaded (a suffix not in lowercase, the bare name ``.toml``)
  (rule 11),
- a data file is not a regular file (a named pipe, ...; it is never opened), is not valid
  UTF-8, starts with a UTF-8 byte order mark, is not valid TOML, fails the schema of
  :mod:`mrfoundry.core.profile` (units, ranges, origin metadata and confidence ceilings,
  preset ratio against its system type, ...) or holds an entry kind that does not belong in
  its section (one error per data file of a section, however many checks read it; a
  dataset outside the sections is reported by each parameter that points to it),
- the public constants directory is given but does not exist, is not a directory or does not load,
- an entry id repeats, one parameter id is given in two units (or in another unit than the
  public constant of that id), or tables of one id differ in ``x_quantity`` or ``y_unit``,
- the ADR 0010 materials checker fails on ``materials/`` (layered on the public materials),
- a ``bibtex_key`` is neither in the public ``refs.bib`` nor in the profile's ``refs.bib``
  (a ``vendor_document``, in a profile entry or in ``materials/``, must cite the profile's own
  ``refs.bib``),
- an entry still has ``source = "TODO(source)"``, unless ``--allow-todo`` is given,
- a reference does not resolve: material ids, mold types, pour time methods and their chart
  tables (over ``mass_kg``, in ``s``), ladles, basins, filters, and calibration datasets with
  their canonical hash,
- a calibrated parameter disagrees with its dataset (ADR 0017 section 6): fewer than
  ``sample_count`` pours agree with it, fewer than ``sample_count`` agreeing pours lie inside
  its ``input_domain``, or its value lies outside its ``spread``; a coefficient in
  ``s/kg^0.5``, fitted on every agreeing pour, also fails when ``sample_count`` is below their
  number, when one of them lies outside its ``input_domain`` or when its ``input_domain`` is
  wider than their span. A pour agrees when it uses the parameter's ``pour_time_definition``
  and matches its ``applies_to`` (alloy, alloy family, system, mold type, mold class, filter,
  mass range; :func:`pour_mismatches`). One dataset may serve several parameters: a pour that
  does not agree is left out of that parameter's calibration and ``sample_count``, and is
  listed with the reason in one note per parameter (:attr:`CheckReport.notes`), not an error,
- a parameter in ``s/kg^0.5`` names a pour time method that is not ``sqrt_mass`` or that
  states another ``mass_basis`` (the mass of mu is the gross poured mass, whatever the method),
- pour time methods that name one chart table state different ``mass_basis`` (a chart is
  valid for one mass basis), or the chart table states another ``mass_basis`` than they do,
- two entries of one id make resolution depend on file order (``applies_to`` conflicts and
  overlapping ``mass_range_kg``, ADR 0017 section 4),
- a released profile does not match its ``content_hash``.

A directory without ``profile.toml`` is one error and nothing else is checked, so a wrong
``--path`` does not walk a whole tree. A draft profile passes with a warning. ``--release``
checks the profile, requires a changelog entry for its revision, then writes ``content_hash``
(at the top and in that changelog entry) and sets ``status = "released"`` in ``profile.toml``.
A revision whose changelog entry already records another hash is not released again: changed
content needs a new revision.

A loss coefficient mu whose ``effective_head_method`` is that of fewer than ``sample_count``
agreeing pours of its dataset passes with a warning. One that states no method is not reported
here: every value resolved from it carries a warning.

Exit code 0 means the profile passed (and, with ``--release``, was released). Exit code 2 means
wrong command-line arguments.
"""

import argparse
import math
import re
import sys
import tomllib
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final, TextIO

from mrfoundry.core.bibtex import (
    BIBTEX_READ_ERRORS,
    bibtex_problem_error,
    bibtex_read_error,
    load_bibtex,
    parse_bibtex_keys,
)
from mrfoundry.core.constants import (
    TODO_SOURCE,
    ConstantsLoadError,
    load_constants,
)
from mrfoundry.core.materials import (
    AlloyFamily,
    MaterialKind,
    MaterialLoadError,
    MaterialRegistry,
    Origin,
    load_material_file,
    load_materials,
    material_files,
)
from mrfoundry.core.materials_check import check_materials_with_keys
from mrfoundry.core.path_checks import PathReadError, directory_problem, path_exists
from mrfoundry.core.profile import (
    MANIFEST_FILE,
    MATERIALS_DIR,
    POUR_TIME_UNIT,
    REFS_FILE,
    SQRT_MASS_COEFFICIENT_UNIT,
    AppliesTo,
    ChillRecord,
    Manifest,
    MoldClass,
    MoldRecord,
    Parameter,
    PourRecord,
    PourTimeMethodRecord,
    Preset,
    ProfileFile,
    ProfileLoadError,
    ProfileTable,
    SleeveRecord,
    applies_to_conflicts,
    canonical_file_hash,
    has_materials,
    load_manifest,
    pour_time_method_mismatches,
    profile_content_hash,
    profile_data_files,
    read_profile_file,
    read_profile_refs,
    unexpected_profile_path_message,
    unexpected_profile_paths,
)
from mrfoundry.core.validity import ValidityRange

__all__ = [
    "CheckReport",
    "check_profile",
    "main",
    "pour_mismatches",
    "release_profile",
    "unexpected_profile_path_message",
]

BIBTEX_FILE_RELATIVE = Path("docs") / "theory" / "refs.bib"
MATERIALS_DIR_RELATIVE = Path("data") / "materials"
CONSTANTS_DIR_RELATIVE = Path("data") / "constants"

_FLOAT_STEPS: Final = 8
"""How many float steps (``math.ulp``) a recorded bound may miss the value it bounds by.

A property of the float type, not a physical constant (rule 2): a least-squares s and the
per-pour s_i of its spread are each rounded a few times, so a correctly fitted s can lie a
step or two outside its own ``[min, max]``. The relative rounding errors of the fit (square
root, product, two correctly rounded sums, division: 5 unit roundoffs) and of an s_i (square
root, division: 2) add up to 7 unit roundoffs, at most 7 steps of the bound.
"""


@dataclass
class CheckReport:
    """Outcome of :func:`check_profile`."""

    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    file_count: int = 0
    entry_count: int = 0
    manifest: Manifest | None = None
    notes: list[str] = field(default_factory=list)
    """Information that is neither an error nor a warning: the pours of a dataset left out of
    a calibrated parameter, one note per parameter. Last, so that the positional order of the
    fields above stays as it was."""

    @property
    def ok(self) -> bool:
        """Whether no errors were found (warnings are allowed)."""
        return not self.errors


@dataclass
class _Context:
    directory: Path
    report: CheckReport
    public_keys: frozenset[str] | None
    """Keys of the public BibTeX file; ``None`` when it could not be read (reported once)."""
    profile_keys: frozenset[str] | None
    """Keys of the profile's ``refs.bib`` (none when it is absent); ``None`` when it exists but
    could not be read (reported once)."""
    materials: MaterialRegistry | None
    files: list[tuple[Path, ProfileFile]]
    allow_todo: bool
    _records: dict[str, object] | None = field(default=None, init=False, repr=False)

    def records(self) -> dict[str, object]:
        """Every record of the profile by id, built once (``files`` does not change)."""
        if self._records is None:
            self._records = _records_by_id(self.files)
        return self._records

    def where(self, path: Path, entry_key: str) -> str:
        return f"{path}: {entry_key}"


def _records_by_id(files: Sequence[tuple[Path, ProfileFile]]) -> dict[str, object]:
    """Every record of ``files`` by id; of two records with one id, the later one."""
    return {record.id: record for _, parsed in files for record in parsed.records}


def check_profile(
    profile_dir: Path,
    bibtex_path: Path,
    *,
    public_materials_dir: Path,
    constants_dir: Path | None = None,
    allow_todo: bool = False,
) -> CheckReport:
    """Check a profile directory; every file is checked and every problem listed.

    Without ``profile.toml`` the directory is most likely not a profile: that is the only
    error, and nothing below the directory is read. A directory of the profile that cannot be
    listed is one error; the checks that need every entry (references, ``applies_to`` conflicts,
    the content hash) are then left out, since the entries in it would look missing.

    Args:
        profile_dir: the profile directory.
        bibtex_path: the public ``docs/theory/refs.bib``.
        public_materials_dir: the public ``data/materials`` the profile's materials go on.
        constants_dir: the public ``data/constants`` (a missing path or a file is an error); a
            parameter with the id of a public constant must use its unit. ``None``: no check.
        allow_todo: report ``TODO(source)`` as a warning instead of an error.
    """
    report = CheckReport()
    problem = directory_problem(profile_dir, "profile")
    if problem is not None:
        report.errors.append(f"{profile_dir}: {problem}")
        return report
    try:
        report.manifest = load_manifest(profile_dir)
    except ProfileLoadError as error:
        report.errors.append(str(error))
        try:
            manifest_exists = path_exists(profile_dir / MANIFEST_FILE)
        except OSError:
            return report  # nothing below the directory can be looked up; reported above
        if not manifest_exists:
            # Most likely not a profile directory at all (a wrong --path): walking it could
            # take minutes and bury this one error under many others.
            return report
    public_keys: frozenset[str] | None = None
    try:
        public_bibtex = load_bibtex(bibtex_path)
    except BIBTEX_READ_ERRORS as error:
        report.errors.append(bibtex_read_error(bibtex_path, error))
    else:
        public_keys = public_bibtex.keys
        report.errors.extend(bibtex_problem_error(bibtex_path, p) for p in public_bibtex.problems)
    profile_keys = _read_profile_keys(report, profile_dir)
    unread: set[Path] = set()

    def add_unread(error: PathReadError) -> None:
        # One error for a directory that cannot be listed: it is looked up more than once, and
        # everything below it is reported with it.
        if unread.isdisjoint((error.path, *error.path.parents)):
            report.errors.append(str(error))
        unread.add(error.path)

    for path in unexpected_profile_paths(profile_dir, on_error=add_unread):
        report.errors.append(f"{path}: {unexpected_profile_path_message(profile_dir, path)}")

    files: list[tuple[Path, ProfileFile]] = []
    unread_sections: list[Path] = []

    def add_unread_section(error: PathReadError) -> None:
        unread_sections.append(error.path)
        add_unread(error)

    for section, path in profile_data_files(profile_dir, on_error=add_unread_section):
        report.file_count += 1
        try:
            files.append((path, read_profile_file(path, section)))
        except ProfileLoadError as error:
            report.errors.append(str(error))

    materials = _check_materials(
        report,
        profile_dir,
        bibtex_path,
        public_keys,
        public_materials_dir,
        profile_keys,
        allow_todo,
    )
    context = _Context(profile_dir, report, public_keys, profile_keys, materials, files, allow_todo)
    _check_entries(context)
    _check_units(context, constants_dir)
    if not unread_sections:
        # With a section missing, a record or table that is there would be reported as unknown.
        _check_references(context)
        _check_conflicts(context)
    _check_manifest(context, compare_hash=not unread)
    return report


def _read_profile_keys(report: CheckReport, profile_dir: Path) -> frozenset[str] | None:
    """The keys of the profile's optional ``refs.bib``: none when it is absent.

    A ``refs.bib`` that is there but cannot be read (a directory, a dangling symbolic link, not
    valid UTF-8, ...) or holds an entry that is never closed is one error, and ``None`` is
    returned so that no key is checked against it. Anything else that is not a regular file (a
    named pipe, a device, ...) is not opened, since reading it could wait forever
    (:func:`~mrfoundry.core.profile.read_profile_refs`).
    """
    try:
        text = read_profile_refs(profile_dir)
    except ProfileLoadError as error:
        report.errors.append(str(error))
        return None
    return frozenset() if text is None else parse_bibtex_keys(text)


def _check_materials(
    report: CheckReport,
    profile_dir: Path,
    bibtex_path: Path,
    public_keys: frozenset[str] | None,
    public_materials_dir: Path,
    profile_keys: frozenset[str] | None,
    allow_todo: bool,
) -> MaterialRegistry | None:
    materials_dir = profile_dir / MATERIALS_DIR
    try:
        layered = has_materials(profile_dir)
    except ProfileLoadError as error:
        report.errors.append(str(error))
        return None
    if layered:
        # The public BibTeX file was read once above, and a read error reported once. A key
        # missing from it may be in the profile's refs.bib, so no key is checked when that
        # file could not be read (also reported once).
        materials_report = check_materials_with_keys(
            materials_dir,
            bibtex_path,
            public_keys if profile_keys is not None else None,
            allow_todo=allow_todo,
            public_layer=False,
            public_dir=public_materials_dir,
            extra_bibtex_keys=profile_keys or frozenset(),
        )
        report.errors.extend(materials_report.errors)
        report.warnings.extend(materials_report.warnings)
        report.file_count += materials_report.file_count
        report.entry_count += materials_report.entry_count
        if profile_keys is not None:
            _check_material_vendor_keys(report, materials_dir, profile_keys)
    try:
        if layered:
            return load_materials(public_materials_dir, materials_dir)
        return load_materials(public_materials_dir)
    except MaterialLoadError as error:
        message = str(error)
        if message not in report.errors:
            report.errors.append(message)
        return None


def _check_material_vendor_keys(
    report: CheckReport, materials_dir: Path, profile_keys: frozenset[str]
) -> None:
    """A ``vendor_document`` in ``materials/`` cites the profile's ``refs.bib``, as in entries."""
    # A directory that cannot be listed has been reported by the materials checker.
    for path in material_files(materials_dir, on_error=lambda _: None):
        try:
            material = load_material_file(path)
        except MaterialLoadError:
            continue  # reported by the materials checker
        for entry in material.entries:
            if entry.origin is not Origin.VENDOR_DOCUMENT:
                continue
            for key in entry.source_keys:
                if key not in profile_keys:
                    report.errors.append(
                        f"{path}: {material.id}: {' '.join(entry.key)}: bibtex_key {key!r} of a "
                        f"vendor document is not in the profile's {REFS_FILE}"
                    )


def _check_entries(context: _Context) -> None:
    report = context.report
    seen: dict[str, Path] = {}
    for path, parsed in context.files:
        for entry in parsed.entries:
            report.entry_count += 1
            where = context.where(path, entry.entry_key)
            if entry.entry_key in seen:
                report.errors.append(
                    f"{where}: entry id is already used in {seen[entry.entry_key]} (give each "
                    "entry a unique id, entry_id for parameters and tables)"
                )
            else:
                seen[entry.entry_key] = path
            if entry.needs_source:
                message = f"{where}: source is {TODO_SOURCE}"
                (report.warnings if context.allow_todo else report.errors).append(message)
            if context.profile_keys is None:
                continue  # the profile's refs.bib could not be read; that is reported once
            for key in entry.source_keys:
                if entry.origin is Origin.VENDOR_DOCUMENT:
                    if key not in context.profile_keys:
                        report.errors.append(
                            f"{where}: bibtex_key {key!r} of a vendor document is not in the "
                            f"profile's {REFS_FILE}"
                        )
                elif (
                    context.public_keys is not None
                    and key not in context.public_keys
                    and key not in context.profile_keys
                ):
                    report.errors.append(
                        f"{where}: bibtex_key {key!r} is neither in the public refs.bib nor in "
                        f"the profile's {REFS_FILE}"
                    )


def _check_units(context: _Context, constants_dir: Path | None) -> None:
    report = context.report
    units: dict[str, tuple[str, str]] = {}
    public: dict[str, str] = {}
    if constants_dir is not None:
        try:
            public = {key: constant.unit for key, constant in load_constants(constants_dir).items()}
        except ConstantsLoadError as error:
            report.errors.append(str(error))
    for path, parsed in context.files:
        for parameter in parsed.parameters:
            where = context.where(path, parameter.entry_key)
            first = units.setdefault(parameter.id, (parameter.unit, parameter.entry_key))
            if first[0] != parameter.unit:
                report.errors.append(
                    f"{where}: {parameter.id} is in {parameter.unit!r} here but in {first[0]!r} "
                    f"in {first[1]!r}"
                )
            if parameter.id in public and public[parameter.id] != parameter.unit:
                report.errors.append(
                    f"{where}: {parameter.id} is in {parameter.unit!r} but the public constant "
                    f"of that id is in {public[parameter.id]!r}"
                )
    axes: dict[str, tuple[str, str, str]] = {}
    for path, parsed in context.files:
        for table in parsed.tables:
            where = context.where(path, table.entry_key)
            first_axes = axes.setdefault(
                table.id, (table.x_quantity, table.y_unit, table.entry_key)
            )
            if first_axes[:2] != (table.x_quantity, table.y_unit):
                report.errors.append(
                    f"{where}: table {table.id} is over {table.x_quantity} in {table.y_unit!r} "
                    f"here but over {first_axes[0]} in {first_axes[1]!r} in {first_axes[2]!r}"
                )


def _material_kind(context: _Context, material_id: str) -> MaterialKind | None:
    if context.materials is None:
        return None
    material = context.materials.get(material_id)
    return material.material.kind if material is not None else None


def _check_material(
    context: _Context, where: str, material_id: str, kinds: frozenset[MaterialKind]
) -> None:
    if context.materials is None:
        return  # the materials did not load; that error is already reported
    kind = _material_kind(context, material_id)
    if kind is None:
        context.report.errors.append(f"{where}: material {material_id!r} is not loaded")
    elif kind not in kinds:
        allowed = " or ".join(sorted(item.value for item in kinds))
        context.report.errors.append(
            f"{where}: material {material_id!r} is of kind {kind.value!r}, not {allowed}"
        )


def _check_record_ref(
    context: _Context, where: str, name: str, record_id: str | None, kind: str
) -> None:
    if record_id is None:
        return
    record = context.records().get(record_id)
    if getattr(record, "kind", None) != kind:
        context.report.errors.append(
            f"{where}: {name} {record_id!r} is not a {kind} record of this profile"
        )


def _check_applies_to(context: _Context, where: str, applies_to: AppliesTo) -> None:
    if applies_to.alloy_id is not None:
        _check_material(context, where, applies_to.alloy_id, frozenset({MaterialKind.ALLOY}))
        family = _alloy_family(context, applies_to.alloy_id)
        if applies_to.alloy_family is not None and family not in (None, applies_to.alloy_family):
            context.report.errors.append(
                f"{where}: alloy {applies_to.alloy_id!r} is {family}, but applies_to says "
                f"{applies_to.alloy_family.value}"
            )
    if applies_to.mold_type is not None:
        _check_record_ref(context, where, "mold_type", applies_to.mold_type, "mold")
        mold_class = _mold_class(context, applies_to.mold_type)
        if applies_to.mold is not None and mold_class not in (None, applies_to.mold):
            context.report.errors.append(
                f"{where}: mold type {applies_to.mold_type!r} is a {mold_class} mold, but "
                f"applies_to says {applies_to.mold}"
            )


def _alloy_family(context: _Context, alloy_id: str) -> AlloyFamily | None:
    if context.materials is None:
        return None
    material = context.materials.get(alloy_id)
    if material is None or material.material.kind is not MaterialKind.ALLOY:
        return None
    return material.material.family


def _mold_class(context: _Context, mold_type: str) -> MoldClass | None:
    record = context.records().get(mold_type)
    return record.mold_class if isinstance(record, MoldRecord) else None


def _check_dataset(context: _Context, where: str, parameter: Parameter) -> None:
    dataset = parameter.dataset
    if dataset is None:
        return
    _check_spread(context, where, parameter)
    relative = Path(dataset.file)
    if relative.is_absolute() or ".." in relative.parts or relative.parts[:1] != ("measurements",):
        context.report.errors.append(
            f"{where}: dataset file {dataset.file!r} must be a path in measurements/"
        )
        return
    path = context.directory / relative
    try:
        exists = path_exists(path, follow_symlinks=False)
    except OSError:
        exists = True  # it cannot be looked up; reading it below reports the reason
    if not exists:
        context.report.errors.append(f"{where}: dataset file {dataset.file!r} does not exist")
        return
    try:
        actual = canonical_file_hash(path)
    except ProfileLoadError as error:
        # A dataset that is a data file of the measurements section has had the same error
        # reported by its loader already (not valid UTF-8, a named pipe, ...): one error per
        # file. One outside the section is not loaded, so the parameter reports it here.
        if str(error) not in context.report.errors:
            context.report.errors.append(f"{where}: dataset: {error}")
        return
    if actual != dataset.hash:
        context.report.errors.append(
            f"{where}: dataset {dataset.file!r} has canonical hash {actual}, not {dataset.hash} "
            "(measurement files referenced by an entry are immutable; put new pours in a new file)"
        )
    parsed = next((item for file, item in context.files if file.resolve() == path.resolve()), None)
    if parsed is None:
        return  # the file did not load; that error is already reported
    pours = [record for record in parsed.records if isinstance(record, PourRecord)]
    agreeing: list[PourRecord] = []
    skipped: list[str] = []
    for pour in pours:
        mismatches = pour_mismatches(
            parameter,
            pour,
            alloy_family=_alloy_family(context, pour.alloy_id),
            mold_class=_mold_class(context, pour.mold_type),
        )
        if mismatches:
            skipped.append(f"pour {pour.id} {' and '.join(mismatches)}")
        else:
            agreeing.append(pour)
    if skipped:
        context.report.notes.append(
            f"{where}: left {len(skipped)} of the {len(pours)} pour(s) in dataset "
            f"{dataset.file!r} out of its calibration and sample_count: {'; '.join(skipped)}"
        )
    counted = (
        f"the {len(agreeing)} pour(s) in dataset {dataset.file!r} that use its "
        "pour_time_definition and agree with its applies_to"
    )
    if parameter.sample_count is not None and parameter.sample_count > len(agreeing):
        context.report.errors.append(
            f"{where}: sample_count {parameter.sample_count} is above {counted}"
        )
    elif (
        parameter.sample_count is not None
        and _fitted_on_every_pour(parameter)
        and parameter.sample_count < len(agreeing)
    ):
        context.report.errors.append(
            f"{where}: sample_count {parameter.sample_count} is below {counted}; "
            f"{_FITTED_ON_EVERY_POUR}"
        )
    _check_input_domain(context, where, parameter, agreeing)
    _check_head_method(context, where, parameter, agreeing)


_FITTED_ON_EVERY_POUR: Final = (
    f"a coefficient in {SQRT_MASS_COEFFICIENT_UNIT!r} is fitted on every pour that agrees with it"
)


def _fitted_on_every_pour(parameter: Parameter) -> bool:
    """Whether the calibrated value was fitted on every pour of its group (ADR 0017 section 6).

    The coefficient s is the least-squares fit over all the pours grouped by its ``mass_basis``
    and ``applies_to``. The loss coefficient mu leaves out a pour whose mu_i is outside (0, 1],
    which this checker cannot tell: mu_i needs the liquid density at the pouring temperature.
    """
    return parameter.unit == SQRT_MASS_COEFFICIENT_UNIT


def _at_most(low: float, high: float) -> bool:
    """``low <= high``, allowing ``_FLOAT_STEPS`` float steps of rounding beyond ``high``."""
    return low <= high or (math.isfinite(high) and low - high <= _FLOAT_STEPS * math.ulp(high))


def _check_spread(context: _Context, where: str, parameter: Parameter) -> None:
    """The calibrated value lies inside its ``spread`` (ADR 0017 section 6).

    The stored mu is the mean of the per-pour mu_i, and the stored s the least-squares fit
    through the origin, sum(t_i * sqrt(m_i)) / sum(m_i), which is the mean of the per-pour s_i
    weighted by m_i: either lies between the minimum and the maximum of the per-pour values,
    up to ``_FLOAT_STEPS`` float steps of rounding.
    """
    spread = parameter.spread
    if spread is not None and not (
        _at_most(spread.min, parameter.value) and _at_most(parameter.value, spread.max)
    ):
        context.report.errors.append(
            f"{where}: value {parameter.value} is outside its spread [{spread.min}, "
            f"{spread.max}] (a mean or a least-squares fit through the origin lies between the "
            "per-pour minimum and maximum)"
        )


def pour_mismatches(
    parameter: Parameter,
    pour: PourRecord,
    *,
    alloy_family: AlloyFamily | None,
    mold_class: MoldClass | None,
) -> tuple[str, ...]:
    """Why a measured pour does not count for a calibrated parameter; empty if it counts.

    This is the one test of which pours of a dataset belong to a parameter's calibration and
    its ``sample_count`` (ADR 0017 section 6: pours are grouped by ``mass_basis`` and the
    ``applies_to`` keys). The checker uses it, and so must the code that fits the parameter,
    so that both count the same pours. One dataset may serve several parameters; a pour that
    does not count for one is left out of that one only.

    The pour must use the parameter's ``pour_time_definition`` (the value was fitted on pours
    timed by that method record) and match every ``applies_to`` key a pour record carries:
    ``alloy_id``, ``alloy_family`` (of the pour's alloy), ``system``, ``mold_type``, ``mold``
    (the class of the pour's mold type), ``filter`` (a pour without ``filter`` used none) and
    ``mass_range_kg`` (over the mass of the parameter's ``mass_basis``, else the gross poured
    mass). ``alloy_family`` and ``mold_class`` are those of the pour's alloy and mold type,
    looked up by the caller; ``None`` (not found) is not compared. ``None`` means "not
    compared", not "mismatch", so a caller must reject or report a pour whose alloy or mold
    type it cannot look up before it calls this, or that pour counts unclassified (the checker
    reports the missing material or mold type as an error of its own). Pure: no I/O.
    """
    problems: list[str] = []
    if pour.pour_time_definition != parameter.pour_time_definition:
        problems.append(
            f"uses pour_time_definition {pour.pour_time_definition!r}, not "
            f"{parameter.pour_time_definition!r} (the value was fitted on pours timed by its own "
            "pour time method record)"
        )
    applies_to = parameter.applies_to
    compared: tuple[tuple[str, object, object, str], ...] = (
        ("alloy_id", applies_to.alloy_id, pour.alloy_id, ""),
        (
            "alloy_family",
            applies_to.alloy_family,
            None if alloy_family is None else alloy_family.value,
            f" (alloy {pour.alloy_id!r})",
        ),
        ("system", applies_to.system, pour.system, ""),
        ("mold_type", applies_to.mold_type, pour.mold_type, ""),
        ("mold", applies_to.mold, mold_class, f" (mold_type {pour.mold_type!r})"),
    )
    for key, expected, actual, detail in compared:
        if expected is None or actual is None:
            continue
        expected_text = getattr(expected, "value", expected)
        if actual != expected_text:
            problems.append(
                f"has {key} {actual!r}{detail}, but applies_to says {key}={expected_text}"
            )
    if applies_to.filter == "required" and pour.filter is None:
        problems.append("has no filter, but applies_to says filter=required")
    elif applies_to.filter == "none" and pour.filter is not None:
        problems.append(f"has filter {pour.filter!r}, but applies_to says filter=none")
    mass_range = applies_to.mass_range_kg
    mass, note = _pour_inputs(parameter, pour)["mass_kg"]
    if mass_range is not None and mass is not None and not mass_range.contains(mass):
        problems.append(
            f"has mass_kg {mass} kg{note} outside applies_to mass_range_kg "
            f"[{mass_range.min}, {mass_range.max})"
        )
    return tuple(problems)


def _pour_inputs(parameter: Parameter, pour: PourRecord) -> dict[str, tuple[float | None, str]]:
    """The ``input_domain`` quantities of a pour, each with a note for messages.

    ``mass_kg`` is the mass of the parameter's ``mass_basis``; a parameter without one takes the
    gross poured mass. The loss coefficient mu states ``gross_poured`` or nothing (an entry
    written before ``mass_basis`` was required): its mass is the m of
    mu_i = m/(rho*A*t*sqrt(2*g*H_eff)) (ADR 0017 section 6).
    """
    if parameter.mass_basis == "casting":
        mass = (pour.casting_mass_kg, " (casting mass)")
    else:
        mass = (pour.gross_poured_mass_kg, " (gross poured mass)")
    return {
        "mass_kg": mass,
        "h_eff_m": (pour.effective_head_m, ""),
        "pouring_temperature_k": (pour.pouring_temperature_k, ""),
    }


def _check_input_domain(
    context: _Context, where: str, parameter: Parameter, pours: Sequence[PourRecord]
) -> None:
    """The agreeing pours against ``input_domain``, the span of the sample (ADR 0017 section 6).

    A value fitted on every agreeing pour (:func:`_fitted_on_every_pour`, the coefficient s)
    has their span as its domain: each pour outside it is an error, and so is a domain wider
    than the span. The loss coefficient mu may have left pours out of its fit, so only fewer
    than ``sample_count`` agreeing pours inside is an error, reported for each pour outside;
    a mu domain wider than its pours is not checked. Bounds allow ``_FLOAT_STEPS`` float
    steps of rounding.
    """
    domain = parameter.input_domain
    dataset = parameter.dataset
    if domain is None or dataset is None:
        return
    every = _fitted_on_every_pour(parameter)
    inputs = [_pour_inputs(parameter, pour) for pour in pours]
    outside: list[str] = []
    inside = 0
    for pour, values in zip(pours, inputs, strict=True):
        problems = []
        for name, bounds in domain.items():
            value, note = values[name]
            if value is not None and not (
                _at_most(bounds.min, value) and _at_most(value, bounds.max)
            ):
                problems.append(
                    f"{where}: pour {pour.id} of dataset {dataset.file!r} has {name} {value}"
                    f"{bounds.unit_suffix()}{note} outside input_domain {bounds.format_bounds()}"
                )
        outside.extend(problems)
        inside += not problems
    if every:
        context.report.errors.extend(f"{problem}; {_FITTED_ON_EVERY_POUR}" for problem in outside)
        for name, bounds in domain.items():
            known = [
                (value, note)
                for value, note in (item[name] for item in inputs)
                if value is not None
            ]
            if not known:
                continue
            low = min(value for value, _ in known)
            high = max(value for value, _ in known)
            if _at_most(low, bounds.min) and _at_most(bounds.max, high):
                continue
            span = ValidityRange(min=low, max=high, unit=bounds.unit).format_bounds()
            context.report.errors.append(
                f"{where}: input_domain {name} {bounds.format_bounds()} is wider than "
                f"{span}{known[0][1]}, the span of the {len(known)} pour(s) in dataset "
                f"{dataset.file!r} that agree with the parameter; {_FITTED_ON_EVERY_POUR}"
            )
        return
    required = len(pours) if parameter.sample_count is None else parameter.sample_count
    if inside < required:
        context.report.errors.extend(
            f"{problem}; only {inside} of the {len(pours)} pour(s) that agree with the parameter "
            f"lie inside it, fewer than sample_count {required}"
            for problem in outside
        )


def _check_head_method(
    context: _Context, where: str, parameter: Parameter, pours: Sequence[PourRecord]
) -> None:
    """Warn when the agreeing pours do not support the ``effective_head_method`` mu states.

    Like :func:`_check_input_domain` for mu: its fit may have left pours out, so only fewer than
    ``sample_count`` agreeing pours with the stated method are reported.
    """
    stated, dataset = parameter.effective_head_method, parameter.dataset
    if stated is None or dataset is None:
        return
    others = [
        f"pour {pour.id} uses {pour.effective_head_method!r}"
        for pour in pours
        if pour.effective_head_method != stated
    ]
    required = len(pours) if parameter.sample_count is None else parameter.sample_count
    using = len(pours) - len(others)
    if others and using < required:
        context.report.warnings.append(
            f"{where}: effective_head_method is {stated!r}, but {' and '.join(others)}; only "
            f"{using} of the {len(pours)} pour(s) of dataset {dataset.file!r} that agree with "
            f"the parameter use it, fewer than sample_count {required} (mu belongs to the method "
            "of the effective head it was calibrated with)"
        )


def _check_pour_time_method(context: _Context, where: str, parameter: Parameter) -> None:
    """A parameter agrees with the pour time method record it names.

    A parameter in ``s/kg^0.5`` (the coefficient s of tau = s * sqrt(m)) needs a ``sqrt_mass``
    method with its ``mass_basis``. Any other parameter (mu, or one with ``mass_basis`` for a
    mass range) keeps its own basis. A name that is not a pour time method record is reported
    by the reference check. :class:`ProfileResolver` applies the same rules to a project
    override (:func:`pour_time_method_mismatches`).
    """
    record_id = parameter.pour_time_definition
    record = context.records().get(record_id) if record_id is not None else None
    if not isinstance(record, PourTimeMethodRecord):
        return
    context.report.errors.extend(
        f"{where}: {mismatch}"
        for mismatch in pour_time_method_mismatches(parameter.unit, parameter.mass_basis, record)
    )


_ALLOY: frozenset[MaterialKind] = frozenset({MaterialKind.ALLOY})
_MOLD: frozenset[MaterialKind] = frozenset({MaterialKind.MOLD})
_NOT_INTERFACE: frozenset[MaterialKind] = frozenset({MaterialKind.ALLOY, MaterialKind.MOLD})


def _check_references(context: _Context) -> None:
    tables = {table.id for _, parsed in context.files for table in parsed.tables}
    not_charts = {
        table.id
        for _, parsed in context.files
        for table in parsed.tables
        if table.x_quantity != "mass_kg" or table.y_unit != POUR_TIME_UNIT
    }
    table_bases = [
        (table.id, table.entry_key, table.mass_basis)
        for _, parsed in context.files
        for table in parsed.tables
        if table.mass_basis is not None
    ]
    chart_methods: dict[str, PourTimeMethodRecord] = {}
    for path, parsed in context.files:
        for entry in parsed.entries:
            where = context.where(path, entry.entry_key)
            if isinstance(entry, Parameter | Preset | ProfileTable):
                _check_applies_to(context, where, entry.applies_to)
            if isinstance(entry, Parameter):
                _check_record_ref(
                    context,
                    where,
                    "pour_time_definition",
                    entry.pour_time_definition,
                    "pour_time_method",
                )
                _check_pour_time_method(context, where, entry)
                _check_dataset(context, where, entry)
            elif isinstance(entry, MoldRecord | SleeveRecord):
                _check_material(context, where, entry.material_id, _MOLD)
            elif isinstance(entry, ChillRecord):
                _check_material(context, where, entry.material_id, _NOT_INTERFACE)
            elif isinstance(entry, PourTimeMethodRecord) and entry.table is not None:
                if entry.table not in tables:
                    context.report.errors.append(
                        f"{where}: table {entry.table!r} is not a table of this profile"
                    )
                elif entry.table in not_charts:
                    context.report.errors.append(
                        f"{where}: every chart table {entry.table!r} must be a table over "
                        f"mass_kg in {POUR_TIME_UNIT!r}"
                    )
                first = chart_methods.setdefault(entry.table, entry)
                if first.mass_basis != entry.mass_basis:
                    context.report.errors.append(
                        f"{where}: chart table {entry.table!r} is also named by {first.id} "
                        f"with mass_basis {first.mass_basis!r}, but this method has mass_basis "
                        f"{entry.mass_basis!r}; the methods of one chart need one mass_basis"
                    )
                context.report.errors.extend(
                    f"{where}: chart table {entry.table!r} ({key}) states mass_basis {basis!r}, "
                    f"but this method has mass_basis {entry.mass_basis!r}; a chart table states "
                    "the mass_basis of its methods"
                    for table_id, key, basis in table_bases
                    if table_id == entry.table
                    and entry.mass_basis is not None
                    and basis != entry.mass_basis
                )
            elif isinstance(entry, PourRecord):
                _check_material(context, where, entry.alloy_id, _ALLOY)
                refs = (
                    ("pour_time_definition", entry.pour_time_definition, "pour_time_method"),
                    ("mold_type", entry.mold_type, "mold"),
                    ("ladle", entry.ladle, "ladle"),
                    ("basin", entry.basin, "basin"),
                    ("filter", entry.filter, "filter"),
                )
                for name, record_id, kind in refs:
                    _check_record_ref(context, where, name, record_id, kind)


def _check_conflicts(context: _Context) -> None:
    entries: list[Parameter | ProfileTable] = [
        parameter for _, parsed in context.files for parameter in parsed.parameters
    ]
    entries.extend(table for _, parsed in context.files for table in parsed.tables)
    implications = (
        lambda alloy_id: _alloy_family(context, alloy_id),
        lambda mold_type: _mold_class(context, mold_type),
    )
    for conflict in applies_to_conflicts(entries, implications):
        context.report.errors.append(
            f"{context.directory}: {conflict.entry_id}: entries {conflict.first!r} and "
            f"{conflict.second!r}: {conflict.message}"
        )


def _check_manifest(context: _Context, *, compare_hash: bool) -> None:
    """Report a ``content_hash`` that does not match, and warn about a draft.

    ``compare_hash`` is false when a directory of the profile could not be read: its files are
    then missing from the hash, so only the draft is checked.
    """
    manifest = context.report.manifest
    if manifest is None:
        return
    where = context.directory / MANIFEST_FILE
    actual: str | None = None
    try:
        # A refs.bib that is not a regular file is left out of the hash, as if it were absent.
        if compare_hash:
            actual = profile_content_hash(context.directory, omit_refs_not_a_regular_file=True)
    except ProfileLoadError as error:
        if error.path != context.directory / REFS_FILE:
            # The hash reads every TOML file again: a file the checks above have already
            # reported (not valid UTF-8, invalid TOML, ...) is not reported twice.
            if str(error) not in context.report.errors:
                context.report.errors.append(str(error))
            return
        # The hash covers refs.bib, which cannot be read or holds an unclosed entry (reported
        # once): not compared.
    if manifest.status == "released":
        if actual is not None and manifest.content_hash != actual:
            context.report.errors.append(
                f"{where}: released profile r{manifest.revision} does not match its content_hash "
                f'(content changed after release: increase the revision, set status = "draft", '
                "then release again)"
            )
        return
    context.report.warnings.append(
        f"{where}: profile {manifest.id!r} r{manifest.revision} is a draft; every parameter, "
        "preset and table value resolved with it carries a warning"
    )
    if actual is not None and manifest.content_hash not in (None, actual):
        context.report.warnings.append(f"{where}: content_hash is stale (draft)")


# ---------------------------------------------------------------------------
# Release
# ---------------------------------------------------------------------------

_HEADER_RE = re.compile(r"^\s*\[")
# TOML allows a key in quotes: "content_hash" = "..." is the same key as content_hash = "...".
_CHANGELOG_RE = re.compile(r"^\s*\[\[\s*(?P<quote>[\"']?)changelog(?P=quote)\s*\]\]\s*(#.*)?$")
_STATUS_RE = re.compile(r"^\s*(?P<quote>[\"']?)status(?P=quote)\s*=")
_HASH_RE = re.compile(r"^\s*(?P<quote>[\"']?)content_hash(?P=quote)\s*=")
_REVISION_RE = re.compile(
    r"^\s*(?P<quote>[\"']?)revision(?P=quote)\s*=\s*(?P<revision>[0-9]+)\s*(#.*)?$"
)


def _released_manifest_text(text: str, content_hash: str) -> str:
    """``profile.toml`` with ``status = "released"`` and the new ``content_hash``.

    Only the two top-level lines are replaced (or ``content_hash`` inserted after ``status``);
    comments, order and every other line stay as they are.
    """
    lines = text.splitlines(keepends=True)
    head = next((i for i, line in enumerate(lines) if _HEADER_RE.match(line)), len(lines))
    status_at = next((i for i in range(head) if _STATUS_RE.match(lines[i])), None)
    if status_at is None:
        raise ValueError("profile.toml has no top-level status line")
    lines[status_at] = 'status = "released"\n'
    hash_line = f'content_hash = "{content_hash}"\n'
    hash_at = next((i for i in range(head) if _HASH_RE.match(lines[i])), None)
    if hash_at is None:
        lines.insert(status_at + 1, hash_line)
    else:
        lines[hash_at] = hash_line
    return "".join(lines)


def _changelog_hash_text(text: str, revision: int, content_hash: str) -> str:
    """``profile.toml`` with ``content_hash`` in the ``[[changelog]]`` table of ``revision``.

    The line is replaced, or inserted after the table's ``revision`` line; nothing else changes.
    """
    lines = text.splitlines(keepends=True)
    starts = [i for i, line in enumerate(lines) if _CHANGELOG_RE.match(line)]
    for start in starts:
        end = next(
            (i for i in range(start + 1, len(lines)) if _HEADER_RE.match(lines[i])), len(lines)
        )
        block = range(start + 1, end)
        revision_at = next(
            (
                i
                for i in block
                if (match := _REVISION_RE.match(lines[i])) is not None
                and int(match.group("revision")) == revision
            ),
            None,
        )
        if revision_at is None:
            continue
        hash_line = f'content_hash = "{content_hash}"\n'
        if not lines[revision_at].endswith("\n"):
            lines[revision_at] += "\n"
        hash_at = next((i for i in block if _HASH_RE.match(lines[i])), None)
        if hash_at is None:
            lines.insert(revision_at + 1, hash_line)
        else:
            lines[hash_at] = hash_line
        return "".join(lines)
    raise ValueError(f"the changelog entry of revision {revision} is not a [[changelog]] table")


def _check_released_text(text: str, released: str, revision: int, content_hash: str) -> None:
    """Check that ``released`` is ``text`` with only the release fields changed.

    The release edits single lines, so a spelling it does not know (a key with an escape, a line
    of a multi-line string that looks like a key) could give a broken or a wrong manifest. This
    is checked before the file is written.

    Raises:
        ValueError: if ``released`` is not valid TOML or differs from ``text`` in anything but
            ``status``, ``content_hash`` and the ``content_hash`` of the changelog entry.
    """
    expected = tomllib.loads(text)
    expected["status"] = "released"
    expected["content_hash"] = content_hash
    for entry in expected["changelog"]:
        if entry["revision"] == revision:
            entry["content_hash"] = content_hash
    try:
        unchanged = tomllib.loads(released) == expected
    except tomllib.TOMLDecodeError:
        unchanged = False
    if not unchanged:
        raise ValueError(
            "cannot set status and content_hash in this file; write each of them as a plain "
            "key on its own line, and no line of a multi-line string that looks like one"
        )


def release_profile(
    profile_dir: Path,
    bibtex_path: Path,
    *,
    public_materials_dir: Path,
    constants_dir: Path | None = None,
) -> CheckReport:
    """Check the profile and, if it passes, write its content hash and set it released.

    A released profile whose hash still matches is left as it is. The changelog must have an
    entry for the profile's revision; the hash is written to it as well, and a revision whose
    entry already holds another hash is refused (ADR 0017 section 2: the revision is increased
    on every released change, so a source key ``profile:<id>@r<revision>#<entry>`` always names
    one value). ``TODO(source)`` entries block a release. A manifest whose lines cannot be edited
    safely is an error, and the file is left unchanged.
    """
    report = check_profile(
        profile_dir,
        bibtex_path,
        public_materials_dir=public_materials_dir,
        constants_dir=constants_dir,
    )
    manifest = report.manifest
    if not report.ok or manifest is None:
        report.errors.append(f"{profile_dir}: not released: the check failed")
        return report
    path = profile_dir / MANIFEST_FILE
    entry = manifest.changelog_entry(manifest.revision)
    if entry is None:
        report.errors.append(
            f"{path}: not released: the changelog has no entry for revision {manifest.revision}"
        )
        return report
    content_hash = profile_content_hash(profile_dir)
    if entry.content_hash is not None and entry.content_hash != content_hash:
        report.errors.append(
            f"{path}: not released: revision {manifest.revision} was released with content hash "
            f"{entry.content_hash}; the content has changed since, so increase the revision and "
            "add a changelog entry for it"
        )
        return report
    text = path.read_text(encoding="utf-8")
    try:
        released = _changelog_hash_text(
            _released_manifest_text(text, content_hash), manifest.revision, content_hash
        )
        _check_released_text(text, released, manifest.revision, content_hash)
    except ValueError as error:
        report.errors.append(f"{path}: not released: {error}")
        return report
    path.write_text(released, encoding="utf-8")
    report.manifest = load_manifest(profile_dir)
    report.warnings = [item for item in report.warnings if "is a draft" not in item]
    report.warnings = [item for item in report.warnings if "content_hash is stale" not in item]
    return report


# ---------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------


def _print_report(report: CheckReport, out: TextIO, *, released: bool) -> None:
    for note in report.notes:
        print(f"note: {note}", file=out)
    for warning in report.warnings:
        print(f"warning: {warning}", file=out)
    for error in report.errors:
        print(f"error: {error}", file=out)
    status = "OK" if report.ok else "FAILED"
    manifest = report.manifest
    profile = (
        f"profile {manifest.id!r} r{manifest.revision} ({manifest.status})"
        if manifest is not None
        else "profile"
    )
    action = ", released" if released and report.ok else ""
    print(
        f"check_profile: {status}: {profile}{action}, {report.entry_count} "
        f"entr{'y' if report.entry_count == 1 else 'ies'} in {report.file_count} file(s), "
        f"{len(report.errors)} error(s), {len(report.warnings)} warning(s), "
        f"{len(report.notes)} note(s)",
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
        prog="check_profile",
        description=(
            "Check a foundry profile directory (ADR 0017): schema, units, origins, sources, "
            "references, applies_to conflicts and the content hash."
        ),
    )
    parser.add_argument("--path", type=Path, required=True, help="the profile directory")
    parser.add_argument(
        "--bib",
        type=Path,
        default=base / BIBTEX_FILE_RELATIVE,
        help="public BibTeX file (default: %(default)s)",
    )
    parser.add_argument(
        "--public-materials",
        type=Path,
        default=base / MATERIALS_DIR_RELATIVE,
        help="public materials layer under the profile's materials/ (default: %(default)s)",
    )
    parser.add_argument(
        "--constants-dir",
        type=Path,
        default=base / CONSTANTS_DIR_RELATIVE,
        help="public constants, for parameter units (default: %(default)s)",
    )
    parser.add_argument(
        "--allow-todo",
        action="store_true",
        help=f"report {TODO_SOURCE} sources as warnings instead of errors",
    )
    parser.add_argument(
        "--release",
        action="store_true",
        help='write content_hash and set status = "released" when the check passes',
    )
    args = parser.parse_args(argv)
    if args.release and args.allow_todo:
        parser.error(f"--release does not take --allow-todo: {TODO_SOURCE} blocks a release")
    if args.release:
        report = release_profile(
            args.path,
            args.bib,
            public_materials_dir=args.public_materials,
            constants_dir=args.constants_dir,
        )
    else:
        report = check_profile(
            args.path,
            args.bib,
            public_materials_dir=args.public_materials,
            constants_dir=args.constants_dir,
            allow_todo=args.allow_todo,
        )
    _print_report(report, sys.stdout if report.ok else sys.stderr, released=args.release)
    return 0 if report.ok else 1
