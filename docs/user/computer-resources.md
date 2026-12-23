# How the program uses the computer

Which parts of your computer the program uses for its computations, what you can change, and what
it checks before a large analysis. Measured memory use and times are on a separate page:
[Model size, memory and time](model-size-and-memory.md).

In short:

- The computations run on the processor. No computation uses the graphics card.
- The analysis uses all available processor threads unless you choose fewer in the app.
- The program limits the number of cells of the voxel grid. It does not compare the grid with the
  memory of your computer.

Contents: [What the program sees: mrf hardware](#what-the-program-sees-mrf-hardware),
[Threads](#threads), [Which device computes](#which-device-computes), [Memory](#memory).

## What the program sees: mrf hardware

The command `mrf hardware` prints what the program detects on this computer. It changes nothing.
In the Windows installation the program is `mrf.exe`, in the same folder as the app
([Getting started](getting-started.md)). The lines mean:

| Line | Meaning |
| --- | --- |
| `logical cores` | The logical processors the operating system reports. A core that runs two threads at once counts as two. |
| `physical cores` | The processor cores themselves. |
| `processor groups` | Windows only: the groups into which Windows divides the logical processors. |
| `efficiency class N` | Windows only: the cores of each class. A higher number means faster cores; if all cores are equal there is one class. |
| `memory total` | The physical memory the operating system can use. |
| `memory available` | The part of it that programs can still take at this moment. It changes from run to run. |
| `commit limit` | On Windows, the physical memory plus the page files: the most that all programs together can reserve. On Linux it is computed differently and can be lower than the total memory. |
| `OpenCL device N` | A device that an OpenCL driver offers, for example a graphics card, with its vendor, type, memory (`global memory`), largest single allocation (`max allocation`), number of `compute units` and whether it supports double precision (`fp64`). |
| `no OpenCL devices` | No OpenCL driver, no device behind it, or the devices could not be read (a `note` line then says why). The program needs none. |
| `note` | Something that could not be read, with the reason. |

A value the operating system does not report is `not reported`. Sizes are in GiB, with the exact
number of bytes in parentheses. `mrf hardware --json` prints the same result for other programs.
An example of the output is in the [command reference](../cli.md#mrf-hardware).

The dialog of **Analysis > Computation settings** in the app shows the cores, the total and
available memory and the names of the OpenCL devices too.

## Threads

**The default.** The analysis uses all available threads. On Windows that is the number of logical
cores. On Linux it is the number of processors this process may run on, which can be lower.

**How to change it.** In the app, open **Analysis > Computation settings**. Under "Threads" keep
"All available threads", or choose "Number of threads:" and enter a whole number from 1 to the
number available. Fewer threads leave more of the processor to other programs. The result of the
analysis does not depend on the number of threads.

**When it takes effect.** After OK, from the next **Analysis > Analyze** on; you do not need to
restart the app, and the app remembers the choice. A running analysis keeps the number it started
with, so the menu item is disabled while the app works. If the stored number is higher than this
computer allows, the analysis uses the available threads; the dialog says so, and the log file has
a warning.

**What it covers.** The choice applies to **Analysis > Analyze** only, not to **Find hot spots**,
**Check convergence (h/2)** or **Feeding routes**. Within the analysis, only the distance
transforms use this number of threads, so do not expect half the time from twice the threads.

**The command line.** `mrf analyze`, `mrf run` and `mrf mesh` always use all available threads.
They have no option for the number and do not read the choice made in the app. If you run `mrf`
from the source code, the environment variable `PYTHON_CPU_COUNT` of Python sets how many threads
count as available; `mrf hardware` then prints that number as `logical cores` too.

## Which device computes

The processor (CPU) does all computations: the voxel grid, the distance field, the hot spots and
the feeding zones. The program detects OpenCL devices such as a graphics card and lists them, but
it does not compute on them. The dialog says the same: "OpenCL devices (not used by
computations)". There is no setting to choose a device.

The 3D view is separate: it draws the model with OpenGL, for which it needs a suitable graphics
driver ([Troubleshooting](troubleshooting.md)). Drawing does not change any result.

## Memory

**What is checked before an analysis.** For the memory, only the size of the voxel grid: it may
have at most 100 million cells, counting the empty cells around the model. This is a fixed limit of the
program. It is the same on every computer, and neither the app nor `mrf` lets you change it. The
program does not compare the grid with the total or available memory, so a grid below the limit can
still need more memory than your computer has free.

**When the grid is over the limit:**

- With an explicit voxel spacing, the analysis stops before it builds the grid. The app says "The
  voxel grid would exceed the cell limit at this resolution. Enter a coarser voxel spacing."
  `mrf` prints an `error:` line. The program never changes a spacing you entered to fit the limit.
- With the automatic spacing or a given thinnest wall, the program takes a coarser spacing that
  fits and warns. The app says "The cell limit forces a coarser voxel spacing of \<spacing> mm.";
  `mrf` prints a `warning:` line with the spacing in meters. The result is then less accurate than
  you asked for; read the other warnings as well.
- If the automatic spacing finds no voxel inside the model even at the finest spacing that fits (a
  very thin model), the analysis fails. The app then advises to enter a voxel spacing, `mrf` to
  give `--spacing-mm`.

See [Troubleshooting: Analysis](troubleshooting.md#analysis) for these and the other messages.

**When the memory runs out.** If the operating system refuses the program more memory, the analysis
fails. The app shows "Not enough memory. Try a coarser resolution or close other programs."; `mrf`
ends with an `error:` line and exit code 1.

**Later steps.** Before a large **Find hot spots** or **Check convergence (h/2)**, the app shows an
estimate of the time and memory and asks whether to continue. The estimate comes from measurements
on other computers, not from the memory of yours
([Hot spots and feeding zones](hot-spots-and-feeding-zones.md#in-the-desktop-app)). The convergence
check builds a second grid at half the spacing, about eight times as many cells, so it can reach the
cell limit when the analysis did not. It then fails with a message that says so.

**To keep the memory use low:**

- Start with a coarse voxel spacing and refine it step by step. Half the spacing gives about eight
  times as many cells. A coarse spacing puts fewer voxels across thin walls; the analysis warns when
  they are too few.
- Compare the number of cells with the [measured sizes](model-size-and-memory.md#largest-sizes-reached).
  `mrf mesh` prints it, with an upper bound of the working memory of one pass of the grid
  generation, and stores nothing ([command reference](../cli.md#mrf-mesh)). It builds the same grid
  as an analysis with the same options, so it can run out of memory too: use it at a coarse spacing
  to estimate a finer one.
- Close other programs.
