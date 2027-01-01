"""Tests of the nanobind extension mrfoundry.native."""

import tomllib
from pathlib import Path, PurePosixPath

import pytest

import mrfoundry.native
from mrfoundry.native import _native, add, cpp_standard

# The value of __cplusplus that the C++20 standard defines (ISO/IEC 14882:2020, [cpp.predefined]).
CPP20_STANDARD = 202002

INT32_MIN = -(2**31)
INT32_MAX = 2**31 - 1

PACKAGE_DIR = Path(__file__).parents[1]


def test_the_package_re_exports_the_compiled_module() -> None:
    assert mrfoundry.native.add is _native.add
    assert mrfoundry.native.__all__ == [
        "ColumnPieces",
        "ConductionStep",
        "FillingFlow",
        "TriangleBvh",
        "add",
        "basin_passes",
        "basins_of_ways",
        "climb_to_covered",
        "cover_with_spheres",
        "cpp_standard",
        "fill_order",
        "steepest_ascent",
    ]


def test_the_extension_is_a_compiled_module() -> None:
    assert _native.__file__ is not None
    assert not _native.__file__.endswith(".py")


def test_the_module_was_compiled_as_cpp20_or_later() -> None:
    assert isinstance(cpp_standard, int)
    assert cpp_standard >= CPP20_STANDARD


@pytest.mark.parametrize(
    ("a", "b", "expected"),
    [
        (0, 0, 0),
        (2, 3, 5),
        (-7, 4, -3),
        (INT32_MAX, INT32_MAX, 2 * INT32_MAX),
        (INT32_MIN, INT32_MIN, 2 * INT32_MIN),
    ],
)
def test_add_returns_the_exact_sum(a: int, b: int, expected: int) -> None:
    assert add(a, b) == expected


def test_add_takes_keyword_arguments() -> None:
    assert add(a=1, b=2) == 3


@pytest.mark.parametrize("too_big", [INT32_MAX + 1, INT32_MIN - 1])
def test_add_rejects_an_argument_outside_int32(too_big: int) -> None:
    with pytest.raises(TypeError):
        add(too_big, 0)


def test_add_rejects_a_float() -> None:
    with pytest.raises(TypeError):
        add(1.5, 0)  # type: ignore[arg-type]


def _is_uv_cache_key(path: str) -> bool:
    """Tell whether ``uv sync`` watches ``path`` (relative to the package) for changes."""
    pyproject = tomllib.loads((PACKAGE_DIR / "pyproject.toml").read_text(encoding="utf-8"))
    keys = pyproject["tool"]["uv"]["cache-keys"]
    return any(PurePosixPath(path).full_match(key["file"]) for key in keys if "file" in key)


@pytest.mark.parametrize("suffix", [".cpp", ".h", ".hpp"])
@pytest.mark.parametrize("folder", ["src", "src/nested/folder"])
def test_cpp_sources_and_headers_are_uv_cache_keys(folder: str, suffix: str) -> None:
    assert _is_uv_cache_key(f"{folder}/example{suffix}")


def test_every_native_source_in_the_package_is_a_uv_cache_key() -> None:
    # The Python files live in src/mrfoundry; they are installed in editable mode, not compiled.
    sources = [
        path.relative_to(PACKAGE_DIR).as_posix()
        for path in (PACKAGE_DIR / "src").rglob("*")
        if path.is_file() and not path.is_relative_to(PACKAGE_DIR / "src" / "mrfoundry")
    ]
    assert "src/native.cpp" in sources
    assert [source for source in sources if not _is_uv_cache_key(source)] == []
