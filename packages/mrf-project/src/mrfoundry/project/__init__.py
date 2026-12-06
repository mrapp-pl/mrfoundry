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
    migrate_v1_to_v2,
)
from mrfoundry.project.models import (
    CURRENT_SCHEMA_VERSION,
    AnalysisInputRef,
    AnalysisRecord,
    AnalysisWarning,
    CastingModelRef,
    ModulusRecord,
    Project,
    Provenance,
    ProvenanceStep,
)
from mrfoundry.project.paths import CAD_DIR, validate_cad_file_name

__all__ = [
    "CAD_DIR",
    "CURRENT_SCHEMA_VERSION",
    "DEFAULT_MAX_UNCOMPRESSED_BYTES",
    "DEFAULT_MIGRATIONS",
    "AnalysisInputRef",
    "AnalysisRecord",
    "AnalysisWarning",
    "ArchiveTooLargeError",
    "CastingModelRef",
    "CorruptedProjectError",
    "LoadedProject",
    "Migration",
    "MigrationRegistry",
    "ModulusRecord",
    "Project",
    "ProjectFileError",
    "Provenance",
    "ProvenanceStep",
    "RawDocuments",
    "UnsafeArchiveError",
    "UnsupportedSchemaVersionError",
    "load_project",
    "migrate_v1_to_v2",
    "save_project",
    "validate_cad_file_name",
]
