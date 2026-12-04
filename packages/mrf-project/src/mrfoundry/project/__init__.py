"""Project model and the .mrcast project file format."""

from mrfoundry.project.archive import (
    DEFAULT_MAX_UNCOMPRESSED_BYTES,
    LoadedProject,
    load_project,
    save_project,
)
from mrfoundry.project.errors import (
    ArchiveTooLargeError,
    CorruptedProjectError,
    ProjectFileError,
    UnsafeArchiveError,
    UnsupportedSchemaVersionError,
)
from mrfoundry.project.migrations import (
    DEFAULT_MIGRATIONS,
    Migration,
    MigrationRegistry,
    RawDocuments,
)
from mrfoundry.project.models import (
    CURRENT_SCHEMA_VERSION,
    CastingModelRef,
    Project,
    Provenance,
    ProvenanceStep,
)

__all__ = [
    "CURRENT_SCHEMA_VERSION",
    "DEFAULT_MAX_UNCOMPRESSED_BYTES",
    "DEFAULT_MIGRATIONS",
    "ArchiveTooLargeError",
    "CastingModelRef",
    "CorruptedProjectError",
    "LoadedProject",
    "Migration",
    "MigrationRegistry",
    "Project",
    "ProjectFileError",
    "Provenance",
    "ProvenanceStep",
    "RawDocuments",
    "UnsafeArchiveError",
    "UnsupportedSchemaVersionError",
    "load_project",
    "save_project",
]
