"""Exceptions raised while reading or writing ``.mrcast`` project files."""


class ProjectFileError(Exception):
    """Base class for every error about a ``.mrcast`` project file."""


class CorruptedProjectError(ProjectFileError):
    """The file is not a valid ``.mrcast`` archive or its content is damaged."""


class UnsafeArchiveError(ProjectFileError):
    """The archive contains an entry that could escape the project (zip slip)."""


class ArchiveTooLargeError(ProjectFileError):
    """The archive would expand beyond the configured uncompressed size limit.

    Attributes:
        size_bytes: The uncompressed size that went over the limit, in bytes:
            the total content size for ``save_project``; the total size declared in
            the archive's central directory for a load; or, when a load finds the limit
            passed while reading, the bytes counted against the limit until then (a
            lower bound of the real size, at most one read chunk over the limit).
            ``None`` only when raised without it.
        limit_bytes: The limit that was exceeded, in bytes; ``None`` only when raised
            without it.
    """

    def __init__(
        self, message: str, *, size_bytes: int | None = None, limit_bytes: int | None = None
    ) -> None:
        super().__init__(message)
        self.size_bytes = size_bytes
        self.limit_bytes = limit_bytes


class UnsupportedSchemaVersionError(ProjectFileError):
    """The project schema version is unknown or has no migration path."""


class NewerSchemaVersionError(UnsupportedSchemaVersionError):
    """The project was written by a newer mrFOUNDRY: its schema version is not known yet."""
