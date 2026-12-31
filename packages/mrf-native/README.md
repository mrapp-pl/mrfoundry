# mrf-native

Native (C++20) extensions of mrFOUNDRY, bound to Python with
[nanobind](https://github.com/wjakob/nanobind) and built with
[scikit-build-core](https://github.com/scikit-build/scikit-build-core).

The package is a uv workspace member: `uv sync --all-packages --locked` compiles it. Native
code is added only where a measurement shows that a Python implementation is a bottleneck. The
module exposes:

- `TriangleBvh(vertices_m, faces)`, a bounding box tree over the triangles of a mesh. Its
  method `nearest(points_m, threads=1)` returns the exact unsigned distance from every point to
  the mesh and the nearest triangle (see below);
- `ConductionStep(...)`, one explicit step of heat conduction on a grid of cells, for the
  solidification simulation of `mrf-solid` (see below);
- `FillingFlow(...)`, the flow of a liquid with a free surface into a mold, for the filling
  simulation of `mrf-flow` (see below);
- `ColumnPieces(...)`, triangles clipped to the columns of a grid, for the volume fractions of
  `mrf-mesh` (see below);
- `steepest_ascent(...)` and `basin_passes(...)`, the two loops over neighboring voxels with which
  `mrf-analysis` finds hot spots (see below);
- `add(a, b)` and `cpp_standard`, which prove that the build and the binding work.

## The exact distance query

```python
bvh = TriangleBvh(vertices_m, faces)  # float64 (v, 3) and int32 or int64 (t, 3)
distance_m, triangle = bvh.nearest(points_m, threads=4)  # float64 (n,) and int32 (n,)
```

- **Exact up to rounding.** The distance is the minimum over all triangles, computed in float64;
  the tree only skips triangles that cannot win. The proof is in `src/triangle_bvh.cpp`. The
  result is float64: whoever stores float32 rounds it once.
- **Ties** go to the triangle with the lowest row in `faces`. The result does not depend on the
  number of threads or on the shape of the tree.
- **Any list of triangles** is accepted, open or closed. A triangle without an area counts as the
  segment or the point it is. Bad arguments raise `ValueError` or `TypeError`; nothing is
  converted silently.
- **Memory** is proportional to the number of triangles, plus 12 bytes per point for the result.
- The arguments and results are NumPy arrays, so NumPy is a runtime dependency. The C++ code is
  not compiled against it.

`mrfoundry.mesh.surface_distance` uses the query for the distance field of a voxel grid.
`tools/bench_bvh_distance.py` measures its time and memory.

## The pieces of triangles in grid columns

`ColumnPieces(triangles, column_x, column_y, band_x, band_y)` clips every triangle to one column of
a voxel grid. It gives the lowest and highest point of each piece, the area of its projection and
its moment in z, whole or below a grid plane. Use it through `mrfoundry.mesh.cut_cell_fractions`,
which has the method and adds the values up.

- **The same bits as the NumPy version** that it replaced, because every value is computed by the
  same operations in the same order. `tests/test_column_pieces.py` keeps that version and compares.
- It runs on one thread. The memory is 130 to 280 bytes per piece.

## The basins of a distance field

`steepest_ascent(values_m, mask, bodies, distances_m, threads=1)` gives for every voxel inside the
solid the neighbor to which the distance field rises most steeply. `basin_passes(basins, values_m,
threads=1)` gives the highest pass between every two basins that touch. `basins_of_ways(next)`
numbers the peaks and gives every voxel the peak that its ascent leads to. Use them through
`mrfoundry.analysis.find_hot_spots`, which has the method.

- **The same bits as the NumPy version** that they replaced: the slopes are computed by the same
  operations, and the passes are only compared. `tests/test_basins.py` keeps that version and
  compares.
- **The same result for every number of threads.** Following the ways runs on one.
- **Only voxels inside the solid** are worked on. The codes have one byte for each of them, not for
  the whole grid.
- **Memory:** three planes of voxels per thread for the ascent. For the passes, each thread has a
  list of 16 bytes per entry, which is shortened to one entry per pair of basins when it has 65,536
  entries, or twice as many as after the last time.

## The distance query on a grid

`bvh.nearest_in_grid(mask, x_m, y_m, z_m, least_m=0.0, threads=1)` gives the answers of `nearest`
for the voxel centers of a grid, as float32 distances and rows of `faces` for every cell.

- **The same bits as `nearest`**, for every number of threads. Tiles of 8 x 8 x 8 voxels share the
  search for the triangles near them; what a tile leaves out is proven to be farther away, or the
  voxel goes through the whole tree. Where many triangles are near, as in a finely meshed round
  part, or few voxels are asked for, every voxel does. The time is then close to that of
  `nearest`; measured cases took from about 10 % less to about 50 % more (few voxels, thin parts
  along z).
- **Memory:** 8 bytes per cell for the result, and little else.

## The thick part of a feeding zone

`cover_with_spheres(level, radii_m, spacing_m, doubt, threads=1)` tells for every voxel whether one
of many spheres of several radii holds its center. `climb_to_covered(values_m, mask, codes,
distances_m, least_slope, covered)` follows the steepest ascent of every voxel and tells whether it
meets such a voxel. Use them through `mrfoundry.analysis.zone_block`, which has the method.

- **One pass for all spheres.** The work grows with the voxels, not with the number of radii.
- **What rounding could decide is said, not decided:** a voxel that lies on a sphere within `doubt`
  is in doubt, and so is a voxel whose way depends on one. The caller decides those.
- **The same result for every number of threads.** The climb runs on one.
- **Memory:** 8 bytes per voxel of the box for the spheres, 2 per voxel of the grid for the climb.

## The order of filling

`fill_order(metal, inlets, shares)` fills a casting from its inlets with level pools that spill over
their rims, and tells how much metal is poured when the level stands at the middle of each cell. Use
it through `mrfoundry.analysis.fill_order`, which has the method and its limits.

- **No metal is lost:** the levels follow from volumes counted in cells.
- **One thread,** so the number of threads cannot change the result.
- **Memory:** 20 bytes per cell of the box, and a little for each pool.
- **Speed:** a ball in 8 million cells took 0.1 s. Every pool that fills costs a new look at the
  streams, so very many small pits are slow: 90 000 pits in 5.4 million cells took 12 s.

## The conduction step

`ConductionStep` holds the cells, the material curves, the contact resistances and the outer faces
of a run. `advance(old_enthalpy, old_temperature, new_enthalpy, new_temperature, time_step_s,
threads=1)` writes the state one step later into the two new arrays and returns the heat that
entered through the outer faces. Use it through `mrfoundry.solid.NativeUpdateStep`, which is also
where its accuracy is derived.

- **The same bits as the NumPy step** of `mrf-solid`, because every value is computed by the same
  operations in the same order. Only the outer heat differs, by the rounding of its sum. Numbers
  that no material has can differ: near the limits of float64 (about 1e308), or a last node at
  -0.0 K, whose sign is lost.
- **The same bits for every number of threads**, the outer heat included.
- **The heat through a face** leaves one cell and enters the other with the same bits. Why this
  also holds between two threads is in `src/conduction_step.cpp`.
- **Cells outside the domain** (material ID 0) may hold anything, also NaN. A bad argument, or a
  value inside the domain that is not finite, is an error before anything is written.
- **Memory:** 16 bytes for each run of cells with one material along z, and 8 bytes for each row
  along z. That is well below 1 byte per cell in the grid of a casting, but 16 in a grid whose
  neighbors all differ, and up to twice that while the object is made. During a step, three planes
  of cells per thread, or up to seven where the cell widths differ between the axes.
- **Speed:** the loops over a run of cells are vectorized, with the instructions that every x86-64
  processor has. The longer the runs, the faster the step. `src/conduction_step.cpp` says more.
- The grid is divided among the threads along x, so a grid of one cell along x uses one thread.

`tools/bench_solidification_step.py` measures its time and memory next to those of the NumPy step.

## The filling of a mold

`FillingFlow` holds a grid of open cells, inlets and the liquid in them. `advance(time_s, max_steps=...,
threads=1)` goes on to a time and returns whether it got there within the steps. Use it through
`mrfoundry.flow.FillingSolver`. [How the solvers work](../../docs/theory/filling-solver.md) derives the
method and gives its accuracy, time and memory.

- **Close to the NumPy solver, not the same bits**: the pressure comes from an iteration.
- **The same bits for every number of threads.**
- **One Python thread at a time**: calls on the same object wait for each other.

## Layout

| Path | What |
|---|---|
| `CMakeLists.txt` | Builds the nanobind module `_native` as C++20. |
| `src/native.cpp` | The bindings: argument checks and arrays. |
| `src/triangle_bvh.hpp`, `src/triangle_bvh.cpp` | The exact distance query, plain C++ without Python. |
| `src/conduction_step.hpp`, `src/conduction_step.cpp` | The conduction step, plain C++ without Python. |
| `src/basins.hpp`, `src/basins.cpp` | The loops of the hot spots, plain C++ without Python. |
| `src/spheres.hpp`, `src/spheres.cpp` | The two loops of the thick parts, plain C++ without Python. |
| `src/fill_order.hpp`, `src/fill_order.cpp` | The order of filling, plain C++ without Python. |
| `src/filling_flow.hpp`, `src/filling_flow.cpp` | The filling of a mold, plain C++ without Python. |
| `src/pressure_system.hpp`, `src/pressure_system.cpp` | Its pressure: conjugate gradients with a hierarchy of grids. |
| `src/thread_team.hpp` | Its threads, which stay for a whole call: its loops are too short to start new ones. |
| `src/parallel_blocks.hpp` | The threads of all the others: runs a list of blocks. |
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
  - **Windows:** MSVC from Visual Studio or its Build Tools, with the "Desktop development
    with C++" workload. scikit-build-core finds it through CMake's Visual Studio generator,
    so no developer prompt is needed. The `windows-latest` CI runners build it with Visual
    Studio 2026 (image `windows-2025-vs2026`, read from the CI logs on 2026-12-22).
- **Minimum versions.** `src/native.cpp` has a `static_assert` that the compiler reports
  C++20 (`__cplusplus`, or `_MSVC_LANG` on MSVC, at least `202002L`). As far as we know
  from the compilers' documentation, that means GCC 11, Clang 10, or MSVC 19.29
  (Visual Studio 2019 16.11) or newer. GCC 10 reports `201709L` in C++20 mode, so it stops
  at that assert. We have only tested the versions that the Linux and Windows entries
  above name.
- `mrf-mesh`, `mrf-analysis` and `mrf-solid` depend on this package, so a plain `uv sync` compiles it as well.

## Rebuilding after a C++ change

`pyproject.toml` lists `CMakeLists.txt`, `pyproject.toml` and the C++ sources and headers
under `src/` (`.cpp`, `.h`, `.hpp`) as uv cache keys, so after editing them a plain

```sh
uv sync --all-packages --locked
```

rebuilds the module (about 4 s on the cloud container). uv compares only the newest
timestamp of these files, so it can miss a deleted file and, on Windows, a file copied in with
an old modification time. To force a rebuild in these cases, or without a change (for example
after updating the compiler):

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

## Compiler warnings

`uv sync` hides the output of a successful build. To see the compiler warnings of the C++ files
in `src/`, build a wheel that is thrown away:

```sh
uv build --wheel --package mrf-native --out-dir dist/warnings --config-setting cmake.define.MRF_NATIVE_WARNINGS=ON
```

This compiles our own files with `-Wall -Wextra` (GCC, Clang) or `/W4` (MSVC) and turns every
warning into an error. nanobind's own sources keep their options, and warnings from its headers are
left out. The `checks` jobs of CI run the same build on Linux and Windows, so a new warning fails
them. A normal `uv sync` does not use these options.

## Licenses of the build tools

The versions are the ones pinned in `pyproject.toml`. Each license below was read from the
project's own repository at that version; the links point to the files that were read.

| Tool | Version | License | License file | Code in the compiled module? |
|---|---|---|---|---|
| scikit-build-core | 1.2.0 | Apache-2.0 | [`LICENSE`](https://github.com/scikit-build/scikit-build-core/blob/v1.2.0/LICENSE) | No, build time only. See the note on the editable install below. |
| nanobind | 3.1.0 | BSD-3-Clause | [`LICENSE`](https://github.com/wjakob/nanobind/blob/v3.1.0/LICENSE) | **Yes.** Its headers and C++ sources are compiled and linked statically (`NB_STATIC`). |
| CMake | 4.4.5 | BSD-3-Clause | [`LICENSE.rst`](https://github.com/Kitware/CMake/blob/v4.4.5/LICENSE.rst) | No, build time only. |
| Ninja (not used by the Visual Studio generator on Windows) | 1.13.2 | Apache-2.0 | [`COPYING`](https://github.com/ninja-build/ninja/blob/v1.13.2/COPYING) | No, build time only. |

CMake and Ninja come from PyPI as repackaged builds, so two more projects are involved, both
at build time only:

- The [`cmake` package](https://github.com/scikit-build/cmake-python-distributions/tree/4.4.5)
  4.4.5: the packaging is Apache-2.0
  ([`LICENSE_Apache_20`](https://github.com/scikit-build/cmake-python-distributions/blob/4.4.5/LICENSE_Apache_20))
  and CMake itself is BSD-3-Clause
  ([`LICENSE_BSD_3`](https://github.com/scikit-build/cmake-python-distributions/blob/4.4.5/LICENSE_BSD_3)).
  Its Windows and macOS builds repackage Kitware's binaries; its Linux build compiles
  Kitware's source.
- The [`ninja` package](https://github.com/scikit-build/ninja-python-distributions/tree/1.13.2)
  1.13.2 is Apache-2.0
  ([`LICENSE_Apache_20`](https://github.com/scikit-build/ninja-python-distributions/blob/1.13.2/LICENSE_Apache_20)).
  It builds its binary from Kitware's fork of Ninja, not from the upstream tag; the fork at the
  commit the package uses is Apache-2.0 too
  ([`COPYING`](https://github.com/Kitware/ninja/blob/7659b3d8f4f6204f6f9a1b3a5c9832334fa2834f/COPYING)).

The CMake repository also holds LGPL texts in `Licenses/` for the Qt GUI. The Windows wheel
of the `cmake` package (`win_amd64`) contains `cmake-gui.exe` and `LGPLv3.txt`, so the GUI
is installed on a Windows build machine. The build does not use it and mrFOUNDRY does not
distribute it.

### Third-party code that nanobind brings into the module

| Code | Version | License | Where it is stated |
|---|---|---|---|
| [robin-map](https://github.com/Tessil/robin-map), nanobind's only submodule (`ext/robin_map`) | 1.4.0 (commit `4ec1bf1`) | MIT | [`LICENSE`](https://github.com/Tessil/robin-map/blob/v1.4.0/LICENSE) |
| MurmurHash3 finalizers (Austin Appleby), adapted | copied into nanobind 3.1.0 | Public domain | Header comment of [`src/hash.h`](https://github.com/wjakob/nanobind/blob/v3.1.0/src/hash.h); there is no separate license file. |

Some nanobind files refer to other projects and carry nanobind's own license header. For
example, `stl/detail/traits.h`, `eval.h` and `make_iterator.h` were adapted or ported from
pybind11 (`src/native.cpp` includes none of them today). `src/native.cpp` does include
`ndarray.h`, whose API is "based on the DLPack project".

`src/nb_datetime.cpp`, one of the sources of nanobind's static library, names a second
copyright holder next to Wenzel Jakob: Hudson River Trading LLC
([header](https://github.com/wjakob/nanobind/blob/v3.1.0/src/nb_datetime.cpp)). nanobind's
`LICENSE` does not name it.

A binary that is distributed with this module in it has to carry the copyright notices and
license texts of nanobind (BSD-3-Clause, clause 2) and robin-map (MIT). The Windows bundle has
them in `licenses\THIRD-PARTY-NOTICES.txt`; the texts are in `tools/notices_native.py`, which has
to be updated together with the nanobind pin.

The editable install that `uv sync` creates also puts an import redirect generated from
scikit-build-core (`_editable_skbc_mrf_native.py`) into the virtual environment. It is not
part of the compiled module.

Not covered here: the Python dependencies of the build tools, the libraries bundled into
the CMake and Ninja binaries, and the CPython headers and the
C++ runtime of the compiler.
