# mrf-native

Native (C++20) extensions of mrFOUNDRY, bound to Python with
[nanobind](https://github.com/wjakob/nanobind) and built with
[scikit-build-core](https://github.com/scikit-build/scikit-build-core).

The package is a uv workspace member: `uv sync --all-packages --locked` compiles it. For
now the module exposes only `add(a, b)` and `cpp_standard`, which prove that the build and
the binding work. Native code is added only where a measurement shows that a Python
implementation is a bottleneck.

## Layout

| Path | What |
|---|---|
| `CMakeLists.txt` | Builds the nanobind module `_native` as C++20. |
| `src/native.cpp` | The C++ source of the module. |
| `src/mrfoundry/native/__init__.py` | Re-exports the public names of `mrfoundry.native._native`. |
| `src/mrfoundry/native/_native.pyi` | Hand-written type stub for mypy. Update it with every change to the bindings. |
| `tests/` | pytest tests run against the compiled module. |

## What the machine needs

- **A C++20 compiler.** CMake, Ninja, nanobind and scikit-build-core come from PyPI as
  build requirements pinned in `pyproject.toml` (CMake and Ninja through
  `[tool.scikit-build]`); nothing else has to be installed.
  - **Linux:** GCC or Clang with C++20 support (`g++` or `clang++` on `PATH`; set `CXX` to
    choose). Tested with GCC 13.3 and Clang 18.1 (Ubuntu 24.04);
    the `ubuntu-latest` CI runners build it with GCC 15.2.
  - **Windows:** MSVC from Visual Studio 2022 or its Build Tools, with the "Desktop
    development with C++" workload. scikit-build-core finds it through CMake's Visual Studio
    generator, so no developer prompt is needed. The `windows-latest` GitHub runners have it.
- **Minimum versions.** `src/native.cpp` has a `static_assert` that the compiler reports
  C++20 (`__cplusplus`, or `_MSVC_LANG` on MSVC, at least `202002L`). As far as we know
  from the compilers' documentation, that means GCC 11, Clang 10, or MSVC 19.29
  (Visual Studio 2019 16.11) or newer. GCC 10 reports `201709L` in C++20 mode, so it stops
  at that assert. We have only tested the versions listed above.
- The module is installed only by `uv sync --all-packages`, which the repo's README and CI
  use. A plain `uv sync` leaves it out, because no other package depends on it yet.

## Rebuilding after a C++ change

`pyproject.toml` lists `CMakeLists.txt`, `pyproject.toml` and the C++ sources under
`src/` as uv cache keys, so after editing them a plain

```sh
uv sync --all-packages --locked
```

rebuilds the module (about 4 s on the cloud container). To force a rebuild without a
change, for example after updating the compiler:

```sh
uv sync --all-packages --locked --reinstall-package mrf-native
```

Then run the tests:

```sh
uv run pytest packages/mrf-native
```

The Python files under `src/mrfoundry/native/` are installed in editable mode and need no
rebuild. Do not run CMake by hand in this directory: the build needs the settings that
scikit-build-core passes to it.
