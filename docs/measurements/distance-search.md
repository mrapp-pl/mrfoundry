# Time of the exact distance field, and what could make it faster (#1067)

Measured on 2026-12-25 on `main` at dc20acd6, on a machine with 4 processors while other jobs ran, so the times are rough. No code was changed.

| Shape | Triangles | Cells | Distance step, 4 threads |
|---|---|---|---|
| sphere | 5,120 | 1.0e7 | 2.5 s |
| sphere | 5,120 | 9.5e7 | 17 s |
| sphere | 81,920 | 9.5e7 | 25 s |
| torus | 102,400 | 9.6e7 | 34 s |
| plate with 100 pins | 25,612 | 9.6e7 | 24 s, of which 7 s for the surface of the metal |
| turned block, finely meshed faces | 196,608 | 9.6e7 | 59 s |

#2383 gave 33 to 244 s for spheres. #2483 made the search faster since.

**Idea.** A node of the search tree is limited across the surface (a slab along the mean normal), but not along it. On a flat oblique face all triangles are equally far along the normal, so the slab drops none of them. Two more limits in the plane of the surface do. Search time at 1e7 cells with 3 threads, two runs each:

| Shape | Now | With the idea |
|---|---|---|
| turned block, finely meshed | 6.9 and 8.6 s | 1.8 and 1.7 s |
| turned cylinder, 2,880 triangles | 1.0 and 1.0 s | 0.6 and 0.6 s |
| sphere, 81,920 triangles | 3.5 and 2.5 s | 2.8 and 2.8 s |
| sphere, 5,120 triangles | 2.2 and 2.2 s | 2.3 and 2.2 s |
| torus | 3.2 and 3.5 s | 3.2 and 2.8 s |
| finely meshed block along the grid | 1.5 and 1.7 s | 2.0 and 2.3 s |

Distances and triangles were identical to the last bit on all six shapes. The trial is in `data/distance-search/slab-in-plane.patch`. It is not ready: the rounding margin of the new limits is not proved, a node is larger, and it has no tests. The script `data/distance-search/time_distance_steps.py` (shape, cells, threads) gives the times of the first table.

**Recommendation:** leave it for now. CAD models rarely have finely meshed flat faces, and the usual grid is far below 1e8 cells.
