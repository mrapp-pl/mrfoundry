# Drawing time of the voxel boundary surface

Measurement of how the time to build and draw the boundary surface of a voxel grid grows with its number of voxel
faces (issue #1755). `voxel_surface_view` (`packages/mrf-app/src/mrfoundry/app/voxel_surface_view.py`) returns the
face count so that a caller can refuse a surface that is too large to draw smoothly. This page only reports numbers. It
proposes no limit: a constant needs its own reviewed change.

**An off-screen software render is not the speed of a graphics card.** The machine below has no graphics card, so Mesa's
`llvmpipe` drew every frame on the processor. The build times and the memory before the first render do not depend on the
renderer. The render times and the memory of the render do, and say nothing about a desktop computer. The run on
Windows with a graphics card is issue #1776.

## Method

Tool: `tools/bench_voxel_surface_view.py` (its docstring has the details).

- **Solid:** generated, no customer file. A cube of voxels cut into fins 4 voxels thick and 4 voxels apart on a base
  plate. It has many faces in a small grid. The tool takes the smallest cube with at least the requested number of faces:
  edges of 71, 155 and 338 voxels here.
- **Build:** the time of `voxel_surface_view`, with the boundary surface ready before. Two triangles per voxel face;
  "with edges" also builds the voxel edges as lines.
- **First render:** from an empty off-screen plotter (1280 x 960 pixels) to the finished first frame. It includes adding
  the meshes, creating the OpenGL context and copying the meshes to OpenGL, but not creating the plotter object.
- **Frame:** the camera turns by 7 degrees and the scene is drawn again. Each run gives the median of 5 frames.
- Every time ends when OpenGL reports that the frame is finished. The tool also checks that the last frame is not empty.
- **Peak memory:** the peak resident memory of the whole process (`VmHWM`) after the imports, after the boundary
  surface, after the meshes and after the last frame. A peak never goes down, so a step that stays below an earlier peak
  does not show. With `llvmpipe` the OpenGL buffers are in the memory of the process too.
- Every run is a fresh child process, one after another. The table gives the median time and the largest peak of 3 runs.
- Before each run the tool compares the free memory with an estimate (800 MiB plus 750 bytes per face, above every peak
  measured here) and skips a size that would not fit. No size was skipped or failed in this run.

## Machine and command

- 2026-12-22, commit `b666540` (the tool on top of `main` at `5c50782`). Later commits of the same pull request changed
  how the tool reports a failed run, not what it measures. They added `edge_lines`, which the raw output does not have.
- Linux cloud container, Ubuntu 24.04.5 LTS, Intel Xeon Processor @ 2.10GHz (4 processors), 16 087 MiB of memory, 15 532
  MiB available before the run, no swap: [`machine.txt`](data/voxel-surface-view-2026-12-22/machine.txt). This session
  ran no other benchmark or test at the same time (one small `git` commit and push fell into the run).
- Python 3.13.18, NumPy 2.5.5, PyVista 0.49.3, VTK 9.7.2. OpenGL renderer: `llvmpipe (LLVM 20.1.2, 256 bits)`.
- The container needed the Ubuntu package `libegl1` for an off-screen render.

```
QT_QPA_PLATFORM=offscreen uv run python tools/bench_voxel_surface_view.py --faces 100000 1000000 10000000 --edges both --frames 5 --repeat 3 --out docs/measurements/data/voxel-surface-view-2026-12-22/bench_voxel_surface_view.json
```

The run took 8 min 20 s. Raw output, with every run and every frame:
[`bench_voxel_surface_view.json`](data/voxel-surface-view-2026-12-22/bench_voxel_surface_view.json).

## Results (software renderer)

Time in seconds, median of 3 runs [smallest-largest run]:

| Voxel faces | Edges | Build | First render | Frame |
|---:|---|---:|---:|---:|
| 101 668 | without | 0.011 [0.009-0.011] | 0.343 [0.326-0.399] | 0.210 [0.210-0.217] |
| 101 668 | with | 0.063 [0.060-0.071] | 0.463 [0.439-0.466] | 0.301 [0.292-0.314] |
| 1 010 588 | without | 0.090 [0.082-0.096] | 1.337 [1.254-1.392] | 0.998 [0.967-1.012] |
| 1 010 588 | with | 0.556 [0.506-0.585] | 1.868 [1.613-1.909] | 1.497 [1.454-1.564] |
| 10 056 168 | without | 0.954 [0.953-0.990] | 7.748 [7.436-8.153] | 7.200 [7.113-7.587] |
| 10 056 168 | with | 5.691 [5.566-5.860] | 14.217 [12.854-14.321] | 12.696 [12.562-12.798] |

Peak memory of the process in MiB, largest of 3 runs:

| Voxel faces | Edges | After imports | After boundary surface | After meshes | After last frame |
|---:|---|---:|---:|---:|---:|
| 101 668 | without | 235 | 269 | 269 | 501 |
| 101 668 | with | 235 | 269 | 282 | 549 |
| 1 010 588 | without | 235 | 568 | 568 | 1057 |
| 1 010 588 | with | 235 | 568 | 678 | 1468 |
| 10 056 168 | without | 235 | 3152 | 3152 | 5215 |
| 10 056 168 | with | 235 | 3152 | 4376 | 6437 |

## What the numbers show

- The build time grows about in proportion to the faces: 8 to 11 times longer for 10 times the faces.
- The voxel edges make the build about 6 times longer at every size. At 1e7 faces that is 5.7 s instead of 1.0 s.
- With this renderer the frame time grows more slowly than the faces: about 5 times from 1e5 to 1e6 faces and 7 to 8.5 times
  from 1e6 to 1e7. The edges add 43 to 76 % to a frame.
- With this renderer a frame takes 0.2 to 0.3 s already at 1e5 faces.
- At 1e7 faces the boundary surface alone brings the peak to 3.1 GiB, before anything is drawn. After the last frame it is
  5.1 GiB without the edges and 6.3 GiB with them.

## Limits of this measurement

- One generated solid. A solid with the same number of faces but another shape hides and covers other parts of the window,
  so its frame time differs.
- One window size, and a plain plotter instead of the main window of the app.
- The build time has 3 samples per size and the shortest is about 10 ms, so the ratios at 1e5 faces are rough.
