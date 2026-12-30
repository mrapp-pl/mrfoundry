"""The TOML text of one value, for the writers of the input files.

:mod:`mrfoundry.app.gating_input_file` and :mod:`mrfoundry.app.solidification_input_file` write
their values with :func:`toml_value`. Which keys a file has, and in which type a value is written,
stays with each format. :mod:`mrfoundry.app.toml_table` is the reading side. This module does not
import Qt.
"""

from __future__ import annotations

import json

from mrfoundry.workflow import SourcedValue

__all__ = ["toml_value"]


def toml_value(value: object) -> str:
    """``value`` in TOML, on one line. A number keeps all its digits.

    ``nan`` and ``inf`` are TOML too, and half of a surrogate pair stays in the text: refusing
    them is up to the caller, for example by reading the text back.

    Raises:
        TypeError: The input files have no form for a value of this type.
        ValueError: An ``int`` has more digits than Python turns into text.
    """
    match value:
        case bool():  # before int, of which it is a subclass
            return "true" if value else "false"
        case str():
            # The escapes of JSON, and DEL, which only TOML does not allow as it is.
            return json.dumps(value, ensure_ascii=False).replace("\x7f", "\\u007f")
        case int():
            return str(int(value))
        case float():
            return repr(float(value))  # the shortest text that reads back to the same float
        case SourcedValue():
            keys = toml_value(value.source_keys)
            return f"{{ value = {toml_value(value.value)}, source_keys = {keys} }}"
        case tuple() | list():
            return f"[{', '.join(toml_value(item) for item in value)}]"
        case _:
            raise TypeError(f"{value!r} has no place in the input file")
