"""Read and write the parts of the panel "Gating system" as a JSON file.

The file holds one :class:`~mrfoundry.app.gating_part_record.GatingParts` record: lengths in
meters, angles in radians, and a ``format_version``. Nothing is stored in the project.

:func:`read_gating_parts_file` refuses a file of a newer version and a file whose record is not
whole. It does not check that the parts can exist: the panel shows such a part and says what is
wrong with it, so that the user can correct it. A float is written with all its digits, so writing
and reading give equal records.

The module has no Qt and no translated text. The message of a :class:`GatingPartsFileError` is in
English.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Final

from pydantic import ValidationError

from mrfoundry.app.gating_part_record import GatingParts

__all__ = [
    "FORMAT_VERSION",
    "GatingPartsFileError",
    "gating_parts_file_text",
    "read_gating_parts_file",
    "write_gating_parts_file",
]

FORMAT_VERSION: Final = 1
"""The version that this program writes, and the newest one it reads."""


class GatingPartsFileError(ValueError):
    """A file cannot be read or written, or does not hold the parts of a gating system.

    Attributes:
        path: The file.
        message: The reason, without the path.
    """

    def __init__(self, path: Path, message: str) -> None:
        super().__init__(f"{path}: {message}")
        self.path = path
        self.message = message


def read_gating_parts_file(path: Path) -> GatingParts:
    """Return the parts in the file ``path``, at least one.

    Raises:
        GatingPartsFileError: The file cannot be read, is not UTF-8 JSON, has no version or a
            newer one, holds no part, or a value is missing or is no finite number; the message
            then names the value.
    """
    try:
        content = path.read_bytes()
    except OSError as error:
        reason = error.strerror or error
        raise GatingPartsFileError(path, f"cannot read file: {reason}") from error
    except ValueError as error:  # a NUL character in the path
        raise GatingPartsFileError(path, f"cannot read file: {error}") from error
    return _parse(path, content)


def _parse(path: Path, content: bytes) -> GatingParts:
    try:
        data: Any = json.loads(content.decode("utf-8"))
    except UnicodeDecodeError as error:
        raise GatingPartsFileError(path, f"not UTF-8 text: {error}") from error
    except (ValueError, RecursionError) as error:
        raise GatingPartsFileError(path, f"not valid JSON: {error}") from error
    if not isinstance(data, dict) or "format_version" not in data:
        raise GatingPartsFileError(
            path, "the file does not hold the parts of a gating system: it has no format_version"
        )
    version = data["format_version"]
    if type(version) is not int or version < 1:
        raise GatingPartsFileError(path, f"format_version is {version!r}, not a version number")
    if version > FORMAT_VERSION:
        raise GatingPartsFileError(
            path,
            f"the file has format version {version}, but this program reads versions up to "
            f"{FORMAT_VERSION}: it was written by a newer program",
        )
    try:
        parts = GatingParts.model_validate(data)
    except ValidationError as error:
        problems = [
            f"{'.'.join(str(part) for part in detail['loc'])}: {detail['msg']}"
            for detail in error.errors()
        ]
        raise GatingPartsFileError(path, "; ".join(problems)) from error
    if parts.is_empty:
        raise GatingPartsFileError(path, "the file holds no part")
    return parts


def gating_parts_file_text(parts: GatingParts) -> str:
    """Return the content of a file with ``parts``."""
    return json.dumps(parts.model_dump(mode="json"), indent=2, allow_nan=False) + "\n"


def write_gating_parts_file(path: Path, parts: GatingParts) -> None:
    """Write ``parts`` to ``path``, replacing the file only once the new one is complete.

    Raises:
        GatingPartsFileError: There is no part, or the file cannot be written; a file that is
            there is then unchanged.
    """
    # Imported here: only the writer needs it, and it brings in the report.
    from mrfoundry.app.report_export import write_report_bytes

    if parts.is_empty:
        raise GatingPartsFileError(path, "there is no part to write")
    try:
        write_report_bytes(path, gating_parts_file_text(parts).encode("utf-8"), error_prefix="")
    except (OSError, ValueError) as error:  # ValueError: a NUL character in the path
        reason = (error.strerror if isinstance(error, OSError) else None) or str(error)
        raise GatingPartsFileError(path, f"cannot write file: {reason}") from error
