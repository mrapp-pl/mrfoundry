"""Exceptions raised while reading or writing ``.mrcast`` project files."""


class ProjectFileError(Exception):
    """Base class for every error about a ``.mrcast`` project file."""


class CorruptedProjectError(ProjectFileError):
    """The file is not a valid ``.mrcast`` archive or its content is damaged."""


class UnsafeArchiveError(ProjectFileError):
    """The archive contains an entry that could escape the project (zip slip)."""


class ArchiveTooLargeError(ProjectFileError):
    """The archive would expand beyond the configured uncompressed size limit."""


class UnsupportedSchemaVersionError(ProjectFileError):
    """The project schema version is unknown or has no migration path."""


class NewerSchemaVersionError(UnsupportedSchemaVersionError):
    """The project was written by a newer mrFOUNDRY: its schema version is not known yet."""
