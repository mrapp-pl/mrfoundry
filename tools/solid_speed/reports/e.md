# (e) A cheaper C++ step

**Result: the step of `mrf-native` takes about 40 % of its time (2.6 times faster on 1 thread) with the same bits.** The
change is finished and in commits of its own (`packages/mrf-native` only). The step stays compute-bound on 1 thread.

## What changed

- **Runs of cells.** A row along z is cut into runs of one material, and these into runs in one piece of a curve. All
  cells of a run share their coefficients, so the arithmetic is in loops without a branch and without a table lookup,
  which GCC and Clang vectorize with plain SSE2. There is one definition of a run for the materials, the contact
  resistances, k(T), T(H) and the check for finite values.
- **`half / k` once per cell**, not twice per face. With different cell widths, once per cell and different width.
- The runs replace the copy of the material IDs: 0.2 instead of 1 byte per cell for the bracket at 1 mm.
- The two checks for finite values start the threads once, not twice.
- `-fno-math-errno -fno-trapping-math` for this one file: GCC needs both to vectorize the square root and the
  conditions. They concern `errno` and the exception flags, not results. `-ffp-contract=off` stays.

Every value is still computed by the same operations in the same order.

## Bits

| Check | Result |
|---|---|
| old core against new one, all 7 cases at 4 mm, H, T and outer heat of **every** step (33 600 steps) | equal |
| old core against new one, 3000 random problems, 1 to 8 threads: H, T, outer heat, text of the errors | equal |
| new test: runs, row lengths 1 to 100, three kinds of spacing, against a step in plain Python | equal |
| existing tests against `NumpyUpdateStep` | pass |

The random problems have 1 to 6 materials, plateaus, one-cell materials, ID 0 with NaN and infinity, equal and unequal
spacings, outer faces, rows of 1 to 150 cells, values on and beside nodes. In 918 of them the step succeeds, in 454 the
input is bad, and in 1628 an enthalpy leaves its table; the same cell is named each time. These two checks ran with
scripts outside the repo, which need the old core. So the accuracy tables of the brief are
all zero: the results of a run do not change. Only the balance is worth a number: 2e-16 to 9e-16, as before.

## Speed (rough: up to 5 other agents on the 4 CPUs)

ns per cell and step, CPU time on 1 thread, fastest of 6 to 25 steps, old and new taking turns:

| Case | old | new, GCC 13 | new, Clang 18 | new, GCC with AVX2 |
|---|---:|---:|---:|---:|
| plain, 2 mm (0.83 million cells) | 27.6 | **10.7** | 10.3 | 8.8 |
| plain, 1 mm (6.7 million cells), while the machine was busier | 43.2 | **17.0** | | 14.9 |
| plain, 2 mm, three different cell widths | 28.0 | **13.3** | | |
| plain, 2 mm, all curves with 12 times as many points | 26.5 | 11.4 (one version earlier) | 10.2 | 8.9 |
| worst case: every cell a random one of 2 materials | 29.0 | **49** (one version earlier) | 47 | 47 |

The worst case is 1.7 times slower than before. It is no casting: a row of the bracket with all options has 1.7 runs on average.
The times with 4 threads were useless on the loaded machine and are left to the final measurement.

Where the time goes now (share of the sum of the fastest time of each stage, 2 mm): T(H) 37 %, faces 25 %, `half / k`
with k(T) 16 %, sums 14 %, check for finite values 8 %. What is left is mostly 6 divisions and 1 square root per cell.

## Ideas measured or estimated, and not built in

| Idea | What it gives | Why not |
|---|---|---|
| AVX2 with a run-time check of the CPU | 13 to 18 % here. A division takes this processor as long per value in any width; others may gain more | A second object file with `/arch:AVX2` and care that no inline function of it is used on an old CPU. Possible later, bits stay |
| AVX-512 | another 10 % (early version) | as above |
| Leave out the check for finite values, or do it while computing | 8 % on 1 thread, and 16 of about 64 bytes of memory traffic per cell | The contract promises that nothing is written for a bad input |
| Several steps per sweep (temporal blocking) | Traffic of 64 bytes per cell takes 2.1 ns at the 31 GB/s of 4 threads, the arithmetic about 2.7 ns. Nothing to gain before 5 or more threads | It breaks "observers see every step" and the crossing times, which need every old state |
| Persistent threads | not measurable on the loaded machine; a step of 1 million cells takes milliseconds, a start tens of microseconds | Locks, `fork` and the end of the process for a gain on small grids only |
| Other block size | Estimated: two planes of half cells and one of faces are computed twice per block: about 6 % at 100 planes on 4 threads, 1 to 2 % at 460 | Fewer blocks balance the load worse. `kBlocksPerThread` is worth a try on a quiet machine |

### `float32`

`native_core.py float32` rounds the state after every step and computes in `float64`, the best case of a smaller state.
"plain", against the present solver:

| Voxel | State in `float32` | last solidification time | per cell, max | curves, max | balance | changes lost |
|---|---|---:|---:|---:|---:|---:|
| 4 mm | T | +4e-9 | 5e-7 | 8e-5 K | 4e-16 | none |
| 2 mm | T | -8e-10 | 1e-6 | 9e-5 K | 9e-17 | none |
| 4 mm | H and T | -2e-7 | 3e-6 | 6e-4 K | **-3e-7** | 0.2 % |
| 2 mm | H and T | +1e-5 | 7e-5 | 0.03 K | **4e-5** | 0.5 % |

- **T alone is harmless.** The heat of a face is still one number for both cells, so the balance closes to rounding.
- **H breaks the balance**, because each cell rounds on its own, and a finer grid makes it 100 times worse. It grows with the number of steps
  and not with the time: a change below half the spacing `u` of `float32` at H is lost in every step, so a cell can stay
  behind by up to `N * u / (2 C)`. With H = 1e9 J/m3 (`u` = 64 J/m3), C = 2e6 J/(m3 K): 1.6e-5 K per step, 0.03 K over
  the 2 200 steps at 4 mm, 0.14 K at 2 mm, 0.6 K over the 35 000 steps at 1 mm. Cold sand does better here only because
  its H starts near zero. A stored rounding error per cell would repair it and take the memory back.
- `float32` arithmetic would also double the vector width. Not tried: it changes every result.

## Memory for 100 million cells

Measured with `native_core.py memory` (NumPy arrays, "plain", 2 mm), per cell of the grid:

| Phase | peak | holds |
|---|---:|---|
| set-up with the step limit | 73 | IDs 1, cell lists 8, and 64 while `step_limit` computes |
| steps | 44 | IDs 1, cell lists 8, H and T old and new 32, the rest for the metal cells |
| end | 76 | the steps, and T, solid fraction, liquidus and solidification time as fields of the grid, 8 each |

So 100 million cells need 7.6 GB at the peak and 4.4 GB during the steps. The C++ core adds less than 0.2 bytes per
cell and three planes per thread. Without changing a result:

| Change (all in `mrf-solid`, none made here) | saves | contract |
|---|---|---|
| `step_limit` in slabs along x | set-up from 73 to about 10 to 20 | none |
| fraction, liquidus and solidification time on metal cells until they are written | about 24 at the end | result fields |
| free the new state before the end is stored | 16 at the end | none |
| cell lists as `int32` or as runs | 4 to 8 | `ConductionProblem.cells_of` |
| T computed from H where it is needed, plane by plane, instead of stored | 16 in the steps | observers get `temperature_k` |
| step in place with two planes of old values | 16 in the steps | old and new state side by side |

The first three bring the peak to about 45 bytes (4.5 GB) without touching `advance`. All of them together end at about
10 to 15 bytes. After this change `NATIVE_RUN_BYTES_PER_CELL` (74) is about 1 byte too high, which is on the safe side.

## Contracts, size, risk

- `UpdateStep.advance`, the binding, the type stub, `material_domain`, observers and files: unchanged. The name of the
  step stays "NativeUpdateStep 1", because no result changes.
- About 500 lines of C++, as before. Not built with MSVC here. The code has nothing special for it, but whether MSVC
  vectorizes the loops, and so the speed on Windows, has to be measured there. The bits do not depend on it.
- `packages/mrf-solid/README.md` quotes 32 ns per cell for the old step and should get new numbers.

Decisions for partner A: none for the change. For later: may the check for finite values come after the first write, and
may T be stored in `float32`?

## Commands

```sh
# Speed alone on the machine: once here and once in a worktree without the change.
uv run --no-sync python tools/bench_solidification_step.py --cores native --threads 1 2 4 --cells 1e6 1e7 --measure step
# On the bracket (copy the file into the other worktree):
uv run --no-sync python tools/solid_speed/native_core.py speed --voxel-mm 1 --threads 1 2 4
uv run --no-sync python tools/solid_speed/native_core.py memory --voxel-mm 2
uv run --no-sync python tools/solid_speed/native_core.py float32 --voxel-mm 4  # 2 mm: about 15 minutes under load
```
