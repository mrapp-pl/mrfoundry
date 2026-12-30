# How the program uses the computer

Which parts of your computer the program uses for its computations, what you can change, and what
it checks before a large analysis. Measured memory use and times are on a separate page:
[Model size, memory and time](model-size-and-memory.md).

In short:

- The computations run on the processor. No computation uses the graphics card.
- The distance field of the analysis and, in the app, the solidification simulation use all available
  processor threads unless you choose fewer in the app.
- The program limits the number of cells of the voxel grid. It does not compare the grid with the
  memory of your computer.

Contents: [What the program sees: mrf hardware](#what-the-program-sees-mrf-hardware),
[Threads](#threads), [Which device computes](#which-device-computes), [Memory](#memory).

## What the program sees: mrf hardware

The command `mrf hardware` prints what the program detects on this computer. It changes nothing.
In the Windows installation, first
[make PowerShell find `mrf`](getting-started.md#call-mrf-in-powershell-on-windows). The lines mean:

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

**What uses them.** Two parts of the analysis run on several threads. The first is the distance
field, which measures the distance from each voxel to the surface of the casting. On a fine grid of a
model with many triangles it is the longest step. The second part belongs to making the voxel grid:
it looks for thin places, and in a model of several bodies for narrow gaps, between separate bodies
and between bodies that touch or overlap. The convergence check runs both parts on several threads
too. The distance transforms, in the estimate of the thinnest wall and in the distance field of a
model with gaps narrower than one voxel diagonal between its bodies, always run on one thread,
because more threads made them slower on most of the grids measured on one Linux computer ([measurements](../measurements/edt-threads.md)). So do not expect half the
time from twice the threads. The result of the analysis does not depend on the number of threads.

In the app, the [solidification simulation](solidification.md#in-the-app) runs on several threads as
well, for the estimate and for the run. Its result does not depend on the number of threads either.
Here too, do not expect half the time from twice the threads. While other programs keep the
processor busy, more threads can bring nothing.

**The setting.** In the app, **Analysis > Computation settings** has the box "Threads" with "All
available threads" (the default) and "Number of threads:", a whole number from 1 to the number
available. On Windows the number available is the number of logical cores. On Linux it is the number
of processors this process may run on, which can be lower. Fewer threads leave more of the processor
to other programs. The app remembers the choice and uses it from the next **Analysis > Analyze** or
**Check convergence (h/2)** on, and from the next estimate of a solidification simulation on. If the
number changes after an estimate, the solidification window asks for a new one, because the estimated
duration is measured with that number. If the stored number is higher than this computer allows, the
analysis and the simulation use the available threads; the dialog says so, and the log file has a
warning.

**The command line.** `mrf analyze`, `mrf run`, `mrf hot-spots` and `mrf mesh` have no option for
the number of threads and do not read the choice made in the app: `mrf analyze` and `mrf run` use
all available threads, as does the check of `mrf hot-spots --convergence`. `mrf mesh` computes no
distance field; it uses all available threads only to look for thin places and, in a model of
several bodies, for narrow gaps, and one for the rest. `mrf solidify` does not read the choice either: it runs on
one thread unless you give another number with `--threads`. If you run `mrf` or the app from the
source code, the environment variable `PYTHON_CPU_COUNT` of Python sets how many threads count as
available; `mrf hardware` then prints that number as `logical cores` too.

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
  `mrf` prints a `warning:` line with the spacing in millimeters. The result is then less accurate than
  you asked for; read the other warnings as well. None of the warnings in the
  app, `mrf analyze` or `mrf hot-spots` then advises a finer spacing, because the limit does not
  allow one. For an analysis that an earlier version stored, `mrf hot-spots`, a report and the
  assistant can still do so.
- If the automatic spacing finds no voxel inside the model even at the finest spacing that fits (a
  very thin model), the analysis fails. The app then advises to enter a voxel spacing, `mrf` to
  give `--spacing-mm`.

See [Troubleshooting: Analysis](troubleshooting.md#analysis) for these and the other messages.

**When the memory runs out.** If the operating system refuses the program more memory, the analysis
fails. The app shows "Not enough memory. Try a coarser resolution or close other programs."; `mrf`
ends with an `error:` line and exit code 1. Only the second, finer grid for unclear hot spots is not
needed for a result: when it does not fit, the analysis keeps the first grid and warns that hot spots can
be missing.

The operating system can also end the process that computes. The app then shows "The computation
process stopped unexpectedly. A lack of memory is a possible cause. If so, a coarser resolution or
closing other programs can help." The program cannot tell why the process ended: another program can
end it too, or it can crash. What to do is in the row with this text in
[Troubleshooting: Analysis](troubleshooting.md#analysis).

**Later steps.** Before a large **Find hot spots** or **Check convergence (h/2)**, the app shows an
estimate of the time and memory and asks whether to continue. The estimate comes from measurements
on other computers, not from the memory of yours
([Hot spots and feeding zones](hot-spots-and-feeding-zones.md#in-the-desktop-app)). The convergence
check builds a second grid at half the spacing, about eight times as many cells, so it can reach the
cell limit when the analysis did not. The app then says so at once, without the question, and does not
start the check.

**To keep the memory use low:**

- Start with a coarse voxel spacing and refine it step by step. Half the spacing gives about eight
  times as many cells. A coarse spacing puts fewer voxels across thin walls; the analysis warns when
  they are too few.
- Compare the number of cells with the [measured sizes](model-size-and-memory.md#largest-sizes-reached).
  `mrf mesh` prints it, with an upper bound of the working memory of one pass of the grid
  generation, and stores nothing ([command reference](../cli.md#mrf-mesh)). It builds the same
  first grid as an analysis with the same options, so it can run out of memory too: use it at a coarse
  spacing to estimate a finer one. Without a voxel spacing, the analysis can go on to a second grid of up
  to about 50 million cells, where hot spots stay unclear. `mrf mesh` does not show that one. In our
  measurements such an analysis took up to about 2.3 GB.
- Close other programs.
