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
    migrate_v2_to_v3,
)
from mrfoundry.project.models import (
    AXIS_DIRECTIONS,
    CURRENT_SCHEMA_VERSION,
    UNIT_LENGTH_TOLERANCE,
    AnalysisInputRef,
    AnalysisRecord,
    AnalysisWarning,
    CastingModelRef,
    MoldOrientation,
    MoldUpAxis,
    PartingPlane,
    Project,
    Provenance,
    ProvenanceStep,
)

__all__ = [
    "AXIS_DIRECTIONS",
    "CURRENT_SCHEMA_VERSION",
    "DEFAULT_MAX_UNCOMPRESSED_BYTES",
    "DEFAULT_MIGRATIONS",
    "UNIT_LENGTH_TOLERANCE",
    "AnalysisInputRef",
    "AnalysisRecord",
    "AnalysisWarning",
    "ArchiveTooLargeError",
    "CastingModelRef",
    "CorruptedProjectError",
    "LoadedProject",
    "Migration",
    "MigrationRegistry",
    "MoldOrientation",
    "MoldUpAxis",
    "PartingPlane",
    "Project",
    "ProjectFileError",
    "Provenance",
    "ProvenanceStep",
    "RawDocuments",
    "UnsafeArchiveError",
    "UnsupportedSchemaVersionError",
    "load_project",
    "migrate_v1_to_v2",
    "migrate_v2_to_v3",
    "save_project",
]
