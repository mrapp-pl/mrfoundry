"""Read and write the risers of the panel "Risers" as a JSON file.

The file is a JSON list of :class:`~mrfoundry.core.risers.RiserSpec` records, lengths in meters:
the input of the command ``mrf risers``. Nothing is stored in the project.

:func:`read_riser_file` checks every record by itself, not that the ids differ: the panel shows the
risers of such a file and names the id, so that the user can correct it. A float is written with
all its digits, so :func:`write_riser_file` followed by :func:`read_riser_file` gives equal records.

The module has no Qt and no translated text. The message of a :class:`RiserFileError` is in English.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from mrfoundry.core.risers import RiserSpec

__all__ = ["RiserFileError", "read_riser_file", "riser_file_text", "write_riser_file"]


class RiserFileError(ValueError):
    """A riser file cannot be read or written, or does not hold valid risers.

    Attributes:
        path: The file.
        message: The reason, without the path.
    """

    def __init__(self, path: Path, message: str) -> None:
        super().__init__(f"{path}: {message}")
        self.path = path
        self.message = message


def read_riser_file(path: Path) -> tuple[RiserSpec, ...]:
    """Return the risers of the file ``path``, at least one.

    Raises:
        RiserFileError: The file cannot be read, is not UTF-8 JSON, is not a list with at least
            one record, or a record is no valid riser; the message then names the number of the
            record, counted from 1, and the field.
    """
    try:
        return _parse(path, path.read_bytes())
    except OSError as error:
        raise RiserFileError(path, f"cannot read file: {error.strerror or error}") from error


def _parse(path: Path, content: bytes) -> tuple[RiserSpec, ...]:
    try:
        data: Any = json.loads(content.decode("utf-8"))
    except UnicodeDecodeError as error:
        raise RiserFileError(path, f"not UTF-8 text: {error}") from error
    except (ValueError, RecursionError) as error:
        raise RiserFileError(path, f"not valid JSON: {error}") from error
    if not isinstance(data, list):
        raise RiserFileError(path, "the file must hold a JSON list of risers")
    if not data:
        raise RiserFileError(path, "the file holds no riser")
    specs = []
    for number, record in enumerate(data, start=1):
        try:
            specs.append(RiserSpec.model_validate(record))
        except ValidationError as error:
            raise RiserFileError(path, _record_text(number, error)) from error
    return tuple(specs)


def _record_text(number: int, error: ValidationError) -> str:
    """Every problem of the record with this number, each with its field."""
    problems = []
    for detail in error.errors():
        name = ".".join(str(part) for part in detail["loc"])
        problems.append(f"{name}: {detail['msg']}" if name else detail["msg"])
    return f"riser {number}: {'; '.join(problems)}"


def riser_file_text(specs: Sequence[RiserSpec]) -> str:
    """Return the content of a file with ``specs``."""
    records = [spec.model_dump(mode="json") for spec in specs]
    return json.dumps(records, indent=2, ensure_ascii=False, allow_nan=False) + "\n"


def write_riser_file(path: Path, specs: Sequence[RiserSpec]) -> None:
    """Write ``specs`` to ``path``, replacing the file only once the new one is complete.

    Raises:
        RiserFileError: ``specs`` is empty, or the file cannot be written; a file that is there
            is then unchanged.
    """
    # Imported here: only the writer needs it, and it brings in the report.
    from mrfoundry.app.report_export import write_report_bytes

    if not specs:
        raise RiserFileError(path, "there is no riser to write")
    try:
        write_report_bytes(path, riser_file_text(specs).encode("utf-8"), error_prefix="")
    except UnicodeEncodeError as error:
        raise RiserFileError(path, "a text of a riser is not valid text") from error
    except (OSError, ValueError) as error:  # ValueError: a NUL character in the path
        reason = (error.strerror if isinstance(error, OSError) else None) or str(error)
        raise RiserFileError(path, f"cannot write file: {reason}") from error
