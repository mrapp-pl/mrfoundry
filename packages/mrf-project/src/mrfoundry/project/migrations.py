"""Schema migrations for ``.mrcast`` project files.

A migration upgrades the raw JSON documents of a project by exactly one schema
version. Migrations are registered in a :class:`MigrationRegistry`, keyed by the
version they start from, and :meth:`MigrationRegistry.migrate` chains them until
the documents reach the target version.

Version 1 is the first released schema. Version 2 adds the ``analyses`` list to
``project.json`` (:func:`migrate_v1_to_v2`). Version 3 adds the ``mold_orientation`` of
the casting model and its ``parting_plane`` (:func:`migrate_v2_to_v3`). Version 4 adds the
``feeding_zones`` of every analysis and the ``remarks`` of the caster
(:func:`migrate_v3_to_v4`). Add a migration
here whenever ``CURRENT_SCHEMA_VERSION`` is raised.
"""

from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass
from typing import Any

from mrfoundry.project.errors import CorruptedProjectError, UnsupportedSchemaVersionError

JsonObject = dict[str, Any]


@dataclass(frozen=True)
class RawDocuments:
    """Parsed but not yet validated JSON documents of a project archive."""

    project: JsonObject
    provenance: JsonObject


Migration = Callable[[RawDocuments], RawDocuments]
"""Function that upgrades documents from version ``n`` to version ``n + 1``."""


class MigrationRegistry:
    """Migration functions keyed by the schema version they start from."""

    def __init__(self) -> None:
        self._migrations: dict[int, Migration] = {}

    def register(self, from_version: int) -> Callable[[Migration], Migration]:
        """Return a decorator that registers a migration from ``from_version``.

        Raises:
            ValueError: ``from_version`` is negative or already has a migration.
        """
        if from_version < 0:
            msg = f"schema versions are non-negative, got {from_version}"
            raise ValueError(msg)
        if from_version in self._migrations:
            msg = f"a migration from schema version {from_version} is already registered"
            raise ValueError(msg)

        def decorator(migration: Migration) -> Migration:
            self._migrations[from_version] = migration
            return migration

        return decorator

    def migrate(self, documents: RawDocuments, from_version: int, to_version: int) -> RawDocuments:
        """Upgrade ``documents`` from ``from_version`` to ``to_version``.

        The input is not modified. After each step the project ``schema_version``
        is set to the new version, so a migration does not have to do it.

        Raises:
            UnsupportedSchemaVersionError: A step in the chain has no migration,
                or ``from_version`` is newer than ``to_version``.
            CorruptedProjectError: A document is nested too deeply to copy. The
                message names the document but not the file.
        """
        if from_version > to_version:
            msg = f"cannot migrate down from schema version {from_version} to {to_version}"
            raise UnsupportedSchemaVersionError(msg)
        current = RawDocuments(
            _copy_document(documents.project, "project.json"),
            _copy_document(documents.provenance, "provenance.json"),
        )
        for version in range(from_version, to_version):
            migration = self._migrations.get(version)
            if migration is None:
                msg = (
                    f"no migration from project schema version {version} to {version + 1}; "
                    f"this project file cannot be opened"
                )
                raise UnsupportedSchemaVersionError(msg)
            current = migration(current)
            current.project["schema_version"] = version + 1
        return current


def _copy_document(document: JsonObject, name: str) -> JsonObject:
    """Return a deep copy of ``document``, the JSON document ``name`` of the archive.

    ``copy.deepcopy`` uses about two Python frames per nesting level, so it overflows
    the stack on nesting that ``json.loads`` still parses.

    Raises:
        CorruptedProjectError: ``document`` is nested too deeply to copy.
    """
    try:
        return deepcopy(document)
    except RecursionError as exc:
        msg = f"{name} is nested too deeply"
        raise CorruptedProjectError(msg) from exc


DEFAULT_MIGRATIONS = MigrationRegistry()
"""Migrations applied by :func:`mrfoundry.project.load_project` by default."""


@DEFAULT_MIGRATIONS.register(1)
def migrate_v1_to_v2(documents: RawDocuments) -> RawDocuments:
    """Schema 1 -> 2: add the empty ``analyses`` list to ``project.json``.

    A version-1 project has no stored analyses, so nothing else changes.
    """
    project = dict(documents.project)
    project.setdefault("analyses", [])
    return RawDocuments(project=project, provenance=documents.provenance)


@DEFAULT_MIGRATIONS.register(2)
def migrate_v2_to_v3(documents: RawDocuments) -> RawDocuments:
    """Schema 2 -> 3: add ``mold_orientation`` and ``parting_plane`` (both ``null``) to the model.

    Version 2 recorded neither, so both are "not set". A value that is already there is kept.
    """
    project = dict(documents.project)
    model = project.get("casting_model")
    if isinstance(model, dict):
        model = dict(model)
        model.setdefault("mold_orientation", None)
        model.setdefault("parting_plane", None)
        project["casting_model"] = model
    return RawDocuments(project=project, provenance=documents.provenance)


@DEFAULT_MIGRATIONS.register(3)
def migrate_v3_to_v4(documents: RawDocuments) -> RawDocuments:
    """Schema 3 -> 4: add ``feeding_zones`` (``null``) to every analysis and empty ``remarks``.

    Version 3 stored no hot spots, feeding zones or remarks of the caster, so there are none
    (``remarks`` is an empty list). A value that is already there is kept. Nothing else changes.
    """
    project = dict(documents.project)
    project.setdefault("remarks", [])
    analyses = project.get("analyses")
    if isinstance(analyses, list):
        upgraded: list[Any] = []
        for analysis in analyses:
            if isinstance(analysis, dict):
                analysis = dict(analysis)
                analysis.setdefault("feeding_zones", None)
            upgraded.append(analysis)
        project["analyses"] = upgraded
    return RawDocuments(project=project, provenance=documents.provenance)
