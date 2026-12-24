"""The ``.mrcast`` suffix rule of :func:`project_output_path` (#1124) and the check of an output
by :func:`writes_to_project_name`, also through a chain of links (#2376).

The rule has no Qt, so these tests need no window; the desktop app's dialogs and
``mrf import -o`` use the same function.
"""

from pathlib import Path

import pytest

from mrfoundry.app.project_file_name import project_output_path, writes_to_project_name


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        ("project", "project.mrcast"),
        ("project.zip", "project.zip.mrcast"),
        ("project.mrcast", "project.mrcast"),
        ("project.MRCAST", "project.MRCAST"),
        ("dir/project", "dir/project.mrcast"),
    ],
)
def test_the_suffix_is_added_unless_the_name_has_it(given: str, expected: str) -> None:
    assert project_output_path(Path(given)) == Path(expected)


@pytest.mark.parametrize("given", [".mrcast", ".MRCAST", ".MrCast", "dir/.mrcast"])
def test_a_name_that_is_just_the_suffix_is_kept(given: str) -> None:
    # Path(".mrcast").suffix is "" (a dot-file name), so the suffix check alone added it again.
    assert project_output_path(Path(given)) == Path(given)


@pytest.mark.parametrize(
    ("given", "expected"), [(".zip", ".zip.mrcast"), ("dir/.step", "dir/.step.mrcast")]
)
def test_another_dot_file_name_still_gets_the_suffix(given: str, expected: str) -> None:
    assert project_output_path(Path(given)) == Path(expected)


def _link(link: Path, target: str | Path) -> Path:
    try:
        link.symlink_to(target)
    except OSError:
        pytest.skip("this system does not let the test create a symbolic link")
    return link


@pytest.mark.parametrize("target_exists", [True, False], ids=["existing", "missing"])
@pytest.mark.parametrize("name", ["two.mrcast", "two.MRCAST", ".mrcast"])
def test_a_link_in_between_with_the_name_of_a_project_counts(
    tmp_path: Path, name: str, target_exists: bool
) -> None:
    blob = tmp_path / "blob"
    if target_exists:
        blob.write_bytes(b"keep me")
    project = _link(tmp_path / name, blob)
    middle = _link(tmp_path / "middle", project)
    output = _link(tmp_path / "x.html", middle)

    assert writes_to_project_name(output)
    assert not writes_to_project_name(blob)


def test_a_chain_of_links_without_the_name_of_a_project_does_not_count(tmp_path: Path) -> None:
    middle = _link(tmp_path / "two.mrcast.txt", tmp_path / "blob")

    assert not writes_to_project_name(_link(tmp_path / "x.html", middle))


def test_a_relative_link_starts_at_its_own_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "out").mkdir()
    (tmp_path / "projects").mkdir()
    _link(tmp_path / "projects" / "two.mrcast", "blob")
    _link(tmp_path / "out" / "middle", "../projects/two.mrcast")
    _link(tmp_path / "out" / "x.html", "middle")
    monkeypatch.chdir(tmp_path)

    assert writes_to_project_name(Path("out/x.html"))


def test_a_relative_link_in_a_linked_folder_starts_at_the_real_folder(tmp_path: Path) -> None:
    # "../two.mrcast" is deep/two.mrcast, not the two.mrcast next to the linked folder.
    (tmp_path / "deep" / "real").mkdir(parents=True)
    _link(tmp_path / "deep" / "two.mrcast", "blob")
    _link(tmp_path / "deep" / "real" / "x.html", "../two.mrcast")
    folder = _link(tmp_path / "folder", tmp_path / "deep" / "real")

    assert writes_to_project_name(folder / "x.html")


@pytest.mark.parametrize("target", ["x.html", "../out/x.html", "middle"])
def test_a_loop_of_links_ends(tmp_path: Path, target: str) -> None:
    (tmp_path / "out").mkdir()
    _link(tmp_path / "out" / "middle", "x.html")
    output = _link(tmp_path / "out" / "x.html", target)

    assert not writes_to_project_name(output)


def test_a_file_that_windows_cannot_read_as_a_link_is_not_a_link(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def readlink(_path: Path) -> Path:
        # What Windows raises for a reparse point that is neither a link nor a junction.
        raise ValueError("not a symbolic link")

    monkeypatch.setattr(Path, "readlink", readlink)

    assert not writes_to_project_name(tmp_path / "x.html")
    assert writes_to_project_name(tmp_path / "two.mrcast")
