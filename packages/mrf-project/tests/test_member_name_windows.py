"""Entry names that Windows cannot create, or would read as another name, are rejected (#623).

Windows forbids ``< > : " / \\ | ? *`` and the characters 1-31 in file names, and it
strips trailing dots and spaces from a path component, so ``input/a.stl.`` is the
same file as ``input/a.stl``. No name the program writes has these forms.
"""

import zipfile
from datetime import UTC, datetime
from pathlib import Path

import pytest

from mrfoundry.project import (
    CastingModelRef,
    Project,
    UnsafeArchiveError,
    load_project,
    save_project,
)
from mrfoundry.project.paths import validate_member_name, validate_member_names_distinct_case

CREATED_AT = datetime(2027, 1, 15, 9, 30, tzinfo=UTC)
MODEL_PATH = "input/a.stl"


def _project() -> Project:
    return Project(
        name="Windows names",
        casting_model=CastingModelRef(path=MODEL_PATH, original_units="mm", scale_to_m=0.001),
        created_at=CREATED_AT,
        modified_at=CREATED_AT,
    )


@pytest.mark.parametrize("char", ["<", ">", '"', "|", "?", "*"])
@pytest.mark.parametrize("template", ["input/a{}b.stl", "input/{}/a.stl", "cad/a.step{}"])
def test_characters_windows_forbids_are_rejected(char: str, template: str) -> None:
    with pytest.raises(UnsafeArchiveError, match="Windows forbids in file names"):
        validate_member_name(template.format(char))


@pytest.mark.parametrize(
    "name",
    [
        "input/a.stl.",
        "input/a.stl ",
        "input/a.stl. .",
        "input./a.stl",
        "input /a.stl",
        "results/run./field.npz",
        "input./",
        "input /",
    ],
)
def test_a_component_ending_in_a_dot_or_a_space_is_rejected(name: str) -> None:
    with pytest.raises(UnsafeArchiveError, match="ends in a dot or a space"):
        validate_member_name(name)


@pytest.mark.parametrize(
    "name",
    [
        "input/a b.stl",
        "input/a..b.stl",
        "input/.hidden.stl",
        "input/ a.stl",
        "input/a.b c.stl",
        "results/run 1/field.npz",
        "input/a/",
    ],
)
def test_dots_and_spaces_inside_a_component_are_accepted(name: str) -> None:
    validate_member_name(name)


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("input/a.stl", "input/a.stl."),
        ("input/a.stl", "input/a.stl "),
        ("input/a.stl", "input/a.stl. ."),
        ("input/a.stl", "input/A.STL."),
        ("results/run/field.npz", "results/run./field.npz"),
        ("results/run/field.npz", "results/RUN /field.npz"),
    ],
)
def test_names_that_differ_only_in_a_trailing_dot_or_space_collide(first: str, second: str) -> None:
    with pytest.raises(UnsafeArchiveError, match="differ only in trailing dots or spaces"):
        validate_member_names_distinct_case([first, second])
    with pytest.raises(UnsafeArchiveError, match="differ only in trailing dots or spaces"):
        validate_member_names_distinct_case([second, first])


def test_names_that_differ_only_in_case_keep_their_message() -> None:
    with pytest.raises(UnsafeArchiveError, match="differ only in letter case"):
        validate_member_names_distinct_case(["input/A.stl", "input/a.stl"])


@pytest.mark.parametrize(
    "names",
    [
        ["input/a.stl", "input/a.stl.stl"],
        ["input/a.stl", "input/a stl"],
        ["input/", "input/a.stl"],
        ["input/a/", "input/a.b/"],
        ["input/a..b.stl", "input/a.b.stl"],
    ],
)
def test_names_that_differ_in_more_than_trailing_dots_or_spaces_are_accepted(
    names: list[str],
) -> None:
    validate_member_names_distinct_case(names)


@pytest.mark.parametrize("extra", ["input/a.stl.", "input/a<b>.stl", "input/a*.stl"])
def test_loading_an_archive_with_a_windows_invalid_name_is_rejected(
    tmp_path: Path, extra: str
) -> None:
    path = tmp_path / "part.mrcast"
    save_project(_project(), path, {MODEL_PATH: b"solid"})
    with zipfile.ZipFile(path, "a") as archive:
        archive.writestr(extra, b"solid other")

    with pytest.raises(UnsafeArchiveError, match=r"Windows forbids|ends in a dot or a space"):
        load_project(path)


@pytest.mark.parametrize("extra", ["input/b.stl.", "input/b?.stl", "cad/b.step "])
def test_saving_a_windows_invalid_name_is_rejected_without_a_temporary_file(
    tmp_path: Path, extra: str
) -> None:
    path = tmp_path / "part.mrcast"
    files = {MODEL_PATH: b"solid", extra: b"other"}

    with pytest.raises(UnsafeArchiveError, match=r"Windows forbids|ends in a dot or a space"):
        save_project(_project(), path, files)

    assert list(tmp_path.iterdir()) == []
