"""The example of ``docs/solidification-from-python.md`` runs and prints what the page shows.

The test writes the material files of the page to a folder, runs its Python blocks one after the
other in that folder, as a reader would, and compares what they print with the ``text`` blocks.
"""

import re
from pathlib import Path
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[3]
PAGE = REPO / "docs" / "solidification-from-python.md"
BLOCK = re.compile(r'^```(\w+)(?: title="([^"]+)")?\n(.*?)^```$', re.DOTALL | re.MULTILINE)


def test_the_example_of_the_page_prints_what_the_page_shows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    blocks = BLOCK.findall(PAGE.read_text("utf-8"))
    for language, name, text in blocks:
        if language == "toml":
            path = tmp_path / name
            path.parent.mkdir(exist_ok=True)
            path.write_text(text, "utf-8")
    names: dict[str, Any] = {}
    printed: list[str] = []
    for language, _, text in blocks:
        if language == "python":
            exec(compile(text, str(PAGE), "exec"), names)  # noqa: S102
            out = capsys.readouterr().out
            if out:
                printed.append(out)
    assert printed == [text for language, _, text in blocks if language == "text"]
    assert len(printed) == 3
