# Plate cases shared by the studies of the wall error

One plate of W = 20 mm between two layers of sand, solved with the present solver and with the
variants of each study. The materials are the fictitious `METAL` and `SAND` of
`tools/solid_convergence_study.py`; metal at 1800 K, sand at 300 K, adiabatic outer sides.
Contact h = 300 and 3000 W/(m2*K), and perfect contact (1e12). The reference is the 1D solution of
the true plate (`radial.solve`, `graded_edges_m` with 200 cells in the half plate and 200 in the sand).

**Plates that do not fit.** W/h = 4.5, 5.3, 8.3 and 8.5. The grid is symmetric about x = 0 with
n = 2 * ceil((W/2 + 50 mm) / h) cells, so 0 is a cell face. The middle of the plate lies at
x = (k + 0.05) / 10 * h for k = 0 to 9. A cell is metal if its center is less than W/2 from the
middle. That gives 40 grids and 120 runs per variant.

**Oblique plates.** W/h = 4, 8 and 16; turned by 10, 30 and 45 degrees about z; one cell along z.
Length L = 160 mm (also 240 mm at W/h = 8, to see the influence of the ends), 50 mm of sand around
the rotated outline, cells per side a multiple of 4. The
middle lies at (0, 0), (0.5, 0.23),
(0.27, 0.61) and (0.81, 0.37) cells. Along and across the plate a cell center has
S = x cos a + y sin a and T = -x sin a + y cos a; it is metal if |S| < L/2 and |T| < W/2. The
times are read only where |S| <= 20 mm, because the ends freeze earlier.

Output: the last and the mean solidification time, the volume of the voxels over the true volume
(for oblique plates of the part with |S| <= 20 mm) and the error against the 1D solution.

## What was run

The present solver and the sand grid `1:8,4` (8 layers of half voxels, then 4 of whole ones), each
with and without the area factor of f3e3defa on the contact resistance. The factor was run only at
h = 300 and 3000 W/(m2*K). It was computed on 12 layers of the oblique plate, or on a column of
12 x 12 cells of the misfit plate.

- At W/h = 16 only the first two placements, and L = 240 mm only at (0, 0).
- The oblique plates with the finer sand have two cells along z. The misfit plates are columns of
  2 x 2 cells.

Raw results: `data/oblique_plates.jsonl` and `data/misfit_plates.jsonl`. `last` and `mean` are times
in s. `N` or `ratio` is W/h, `off` or `k` the placement, `h` the contact in W/(m2*K) (1e12 is perfect), `gr`
the sand grid (empty: uniform), `area` 1 with the factor, `vol` the voxel volume over the true one,
`ra` and `rc` the contact area over the true one before and after the factor, `lay` the layers of
metal cells, `fmin` the smallest factor.
