# OpenCL stencil bandwidth on every detected device

How fast the CPU (NumPy) and each OpenCL device run a 3D 7-point stencil: every cell and its six face neighbors, the core loop of grid solvers. The goal is a measured basis for choosing a compute device. Nothing in the packages uses these numbers yet.

**The kernel is a benchmark, not a solver.** Its weights (0.4 for the cell, 0.1 for each neighbor) are arbitrary; they only keep the values bounded. Its result is used only to check that each OpenCL device computes the same as NumPy.

Tool: `tools/bench_opencl_stencil.py` (see its docstring for all details).

## How to run it

```
uv sync --all-packages
uv run python tools/bench_opencl_stencil.py --json opencl-stencil.json
```

`pyopencl` is in the `dev` dependency group, so `uv sync` installs it. It talks to the OpenCL drivers already installed on the computer (GPU drivers from AMD, Intel or NVIDIA usually include them).

Options:

| Option | Default | Meaning |
|---|---|---|
| `--cells N [N ...]` | `1e6 1e7 1e8` | grid sizes in cells, each rounded to a cube (`100^3`, `215^3`, `464^3`) |
| `--repeat N` | 5 | timed launches per case; the summary uses their median |
| `--warmup N` | 1 | untimed launches before them |
| `--backends` | `numpy opencl` | which backends run |
| `--precisions` | `fp32 fp64` | FP64 runs only on devices with `cl_khr_fp64` (always on NumPy) |
| `--tdr-s S` | 2 | GPU timeout to compare launches with (Windows' default `TdrDelay`) |
| `--verify-edge N` | 32 | edge of the grid on which each OpenCL device is checked against NumPy |
| `--json PATH` | none | write all results as JSON |

The largest default case needs, in FP64, two 800 MB buffers on the device and three 800 MB arrays on the host for NumPy. A case that does not fit is skipped with the reason. With no OpenCL device the tool runs the NumPy cases, prints `No OpenCL device was found.` and exits with 0.

## What it reports

For each backend (NumPy, then each OpenCL device that `mrfoundry.app.hardware.detect_hardware` lists) and each grid size and precision:

- **time per launch**: minimum, median and maximum. On OpenCL this is the kernel time from the event profiling counters (no transfers); on NumPy the wall-clock time of one step, in one thread. The kernel runs in work-groups of 32 x 4 x 1 work-items; the launch is padded up to a multiple of that, and the padding work-items do nothing.
- **GB/s**: effective bandwidth from the median, counting one read and one write of each cell (`2 x cells x 4` bytes in FP32, `x 8` in FP64). Neighbor reads served from a cache are not counted again, so for the OpenCL kernel this is comparable with the device's memory bandwidth. NumPy makes several passes over its arrays per step (a scratch array collects the neighbor sum), so it moves several times more bytes than counted: its figure is the useful rate of a NumPy step, well below the memory bandwidth of the computer. 1 GB = 10^9 bytes.
- **cells/s**: cells updated per second, from the median.
- **TDR**: the longest launch as a fraction of the GPU timeout. On Windows, a GPU that drives a display is reset when one kernel runs longer than `TdrDelay` (2 s by default). A fraction above 1 means the solver must split the work into smaller launches on that device. The fraction is reported for every OpenCL device; it matters for GPUs.
- **largest grid**: the largest cube that fits. On OpenCL: each of the two buffers within the device's maximum allocation (`CL_DEVICE_MAX_MEM_ALLOC_SIZE`) and both within its global memory. On NumPy: the three arrays within the available memory the operating system reports.
- **check against NumPy** (OpenCL only): the largest absolute difference from the NumPy result on a small grid, and whether it is within the tolerance.

## Results

To be filled on real hardware. Record the machine, the driver versions, the commit and the exact command line with every table, and add the JSON file under [data/](data/).

Machine:

| Field | Value |
|---|---|
| Date | |
| Commit | |
| Command line | |
| Operating system | |
| CPU, cores, memory | |
| OpenCL devices and driver versions | |

| Backend / device | Precision | Grid | Cells | Median ms / launch | GB/s | Cells/s | Longest launch / TDR | Largest grid |
|---|---|---|---:|---:|---:|---:|---:|---|
| | | | | | | | | |
