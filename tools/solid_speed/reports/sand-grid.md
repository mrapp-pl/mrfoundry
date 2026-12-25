# The sand grid: a page for partner A

Two ideas share one mechanism, blocks of sand cells of another size than the metal voxels. All
materials are fictitious. Evidence: [a.md](a.md), [review-a.md](review-a.md),
[plate_cases.md](plate_cases.md).

## Coarser sand far from the casting: ready to decide

- **Gain:** 5, 9 and 11 times fewer cells at 1, 10 and 100 million cells with 40 mm of sand, more
  with thicker sand. The number of steps stays. 36 bytes per cell instead of 74.
- **Price in accuracy:** the last solidification time changes by up to 0.9 % with 4 fine layers per
  level, 0.4 % with `8,4` and 0.12 % with 12.
- **Price in code:** a new addressing of the cells, in the step and in the results file. This is the
  largest change of all the ideas in the study.

## Finer sand at the contact: not as a default

Half voxels in 8 layers of sand, always with the area factor of #2408.

| It gains (8 voxels per wall) | Error, sand as today | With finer sand |
|---|---:|---:|
| Plate along the grid, perfect contact | 3.4 % | 1.1 % |
| Cube, perfect contact | 22 % | 6 % |
| Cylinder, h = 3000, area factor in both | 12.5 % | 1.7 % |
| Bracket, mean time, area factor in both | 9.0 % | 0.4 % |

| It gets worse | Error, sand as today | With finer sand |
|---|---:|---:|
| Oblique wall, 8 voxels, h = 3000, area factor in both | 2.7 % | 4.0 % |
| Oblique wall, 8 voxels, perfect contact | 2.7 % | 4.9 % |
| Sphere, 16 voxels, perfect contact | 3.1 % | -5.0 % |
| Wall with one voxel layer too few | -11.9 % | -18.8 % |
| Curved or oblique wall at h = 300 without the area factor, 8 voxels | -8.4 % | -9.7 % |

The coarse sand of today makes times too long, the stairs of oblique and curved walls make them too
short. Finer sand removes only the first error, so where both cancel today the result gets worse.
Sand finer than half a voxel is worse still on curved walls. It does not help a wall that has the
wrong number of voxels.

## What partner A decides

1. **Contact area (ADR 0014, #2408) first.** Finer sand without it is harmful at small h. The factor
   on the contact resistance is not enough for good contact on oblique and curved walls: that needs a
   correction that also reaches the sand. None was tested.
2. **Finer sand:** not now, or as an option for castings with walls along the grid and at least 8
   voxels per wall. We advise to wait for point 1.
3. **Coarser sand:** which change of the last time is acceptable, 0.9, 0.4 or 0.1 %.
4. Gradients and Niyama with finer sand were not measured. We do that only if the grid is wanted.
