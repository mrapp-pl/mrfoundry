# The largest sphere, searched between the voxel centers

Measured on 2026-12-30 with version 7 of the distance analysis (issue #1068), on 4 CPUs. The
search is `mrfoundry.analysis.inscribed_radius`; its module docstring has the derivation of the
error bound. All castings are invented.

## Radius of the T0 solids

The seven solids of [m0-acceptance.md](../m0-acceptance.md) at their automatic voxel spacing, on
grids of about 1 million cells, and at half of both spacings. The reference is the radius of the
largest sphere inside the surface mesh. The largest error of the search is below 0.00001 voxel. The
largest value at a voxel center is up to 0.87 voxel too low on the same grids.

## Castings

The maximum distance in millimeters. "Search" is the time of the search alone, "memory" how much the
peak memory of the analysis rises.

| Casting | Cells | At a voxel center | Searched | Analysis | Search | Memory |
|---|---|---|---|---|---|---|
| wheel | 1.09 M | 13.412 | 13.743 | 0.7 s | 0.06 s | 0.01 GB |
| valve | 1.09 M | 10.000 | 10.214 | 1.6 s | 0.36 s | 0.01 GB |
| bracket | 1.08 M | 11.781 | 12.019 | 1.1 s | 0.06 s | 0.00 GB |
| bearing | 1.10 M | 25.666 | 26.168 | 1.0 s | 0.04 s | 0.00 GB |
| housing | 1.08 M | 7.885 | 8.585 | 1.3 s | 0.52 s | 0.02 GB |
| wheel | 51.3 M | 13.671 | 13.743 | 10.2 s | 0.40 s | 0.19 GB |
| valve | 51.0 M | 10.158 | 10.214 | 17.1 s | 1.35 s | 0.19 GB |
| bracket | 50.9 M | 11.758 | 12.019 | 15.0 s | 0.41 s | 0.19 GB |
| bearing | 51.1 M | 26.032 | 26.168 | 16.1 s | 0.39 s | 0.19 GB |
| housing | 51.0 M | 8.449 | 8.585 | 11.5 s | 0.70 s | 0.19 GB |

The searched radius is the same on every grid.

## The work limit

`MAX_PROGRAM_CUBES` ends the search after 40,000 linear programs. Curved walls of constant thickness
need the most, because their whole middle surface is almost equally far from both faces. Largest
possible error, in voxels, on grids of about 1 million cells:

| Casting | 1,000 | 5,000 | 10,000 | 40,000 | Time at the end |
|---|---|---|---|---|---|
| pipe elbow | 0.038 | 0.028 | 0.024 | 0.005 | 9.4 s |
| pipe with flanges | 0.045 | 0.017 | 0.006 | 0.001 | 4.1 s |
| pot | 0.063 | 0.017 | 0.004 | 0.001 | 3.6 s |
| channel | 0.072 | 0.003 | 0.001 | | 2.5 s |

An error of 0.001 voxel is where the search ends. Of 105 castings, each on its automatic grid and on
about 1 million cells, two reach the limit and get a warning: the pipe elbow, whose radius of 10 mm
can be too small by up to 0.009 mm, and the channel on 16.5 million cells (3.51 mm, up to 0.006 mm).

Thin trays, pipes and pots also take the longest on fine grids: 11 s of an analysis of 46 s (tray, 56
million cells) and 9 s of 31 s (pipe, 100 million cells). On a coarse grid the difference to the value
at a voxel center is largest there: a tray with a wall of 5 mm on voxels of 2.8 mm gives 1.40 mm at a
voxel center and 3.17 mm searched, in a corner of the tray.
