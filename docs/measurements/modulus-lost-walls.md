# Modulus of castings with walls that the voxel grid loses

A wall thinner than a voxel can lie between the voxel centers. Its metal counts in the volume V of the modulus. Its
surface did not count in the cooling area A, so V/A was too large (issue #2528). Where bodies of a model overlap, V was
also only a count of whole voxels (issue #1070). This page measures both changes, each alone and together.

**In short:** castings drawn as overlapping bodies with thin walls need both changes. Each alone leaves an error of up to
25 or 30 %. Together the error is below 0.1 %. All shapes are fictitious.

## The modulus of the whole casting

`tools/lost_walls_study.py` holds four castings of blocks, 2 and 3 mm ribs or sheets and a riser. Each is drawn as bodies
that reach into each other, and as one body. V/A of the one body is exact, because all its faces lie along the axes. The
grids have voxels of 15, 10 and 8 mm.

Error of V/A in percent, on the three grids in this order:

| Casting | Drawn as | Before | #2528 alone | #1070 alone | Both |
| --- | --- | ---: | ---: | ---: | ---: |
| block and riser, no thin wall | bodies | -5.6 / +6.3 / +0.6 | -5.6 / +6.3 / +0.6 | 0.0 / 0.0 / 0.0 | 0.0 / 0.0 / 0.0 |
| block, 2 ribs | bodies | +13.7 / +25.4 / +17.9 | +13.7 / +25.4 / +17.9 | +30.2 / +14.0 / +16.3 | 0.0 / 0.0 / 0.0 |
| block, riser, 3 ribs | bodies | +11.9 / +12.4 / +11.3 | +11.9 / +12.4 / +11.3 | +13.8 / 0.0 / +7.5 | 0.0 / 0.0 / 0.0 |
| 2 blocks and a sheet | bodies | +10.2 / +18.7 / +18.7 | +10.2 / +18.7 / +18.7 | 0.0 / +20.2 / +21.9 | 0.0 / 0.0 / 0.0 |
| block and riser, no thin wall | one body | 0.0 / 0.0 / 0.0 | 0.0 / 0.0 / 0.0 | 0.0 / 0.0 / 0.0 | 0.0 / 0.0 / 0.0 |
| block, 2 ribs | one body | +30.3 / +14.0 / +15.7 | 0.0 / 0.0 / 0.0 | +30.3 / +14.0 / +15.7 | 0.0 / 0.0 / 0.0 |
| block, riser, 3 ribs | one body | +13.5 / 0.0 / +7.4 | 0.0 / 0.0 / 0.0 | +13.5 / 0.0 / +7.4 | 0.0 / 0.0 / 0.0 |
| 2 blocks and a sheet | one body | 0.0 / +20.2 / +21.9 | 0.0 / 0.0 / 0.0 | 0.0 / +20.2 / +21.9 | 0.0 / 0.0 / 0.0 |

- **#2528 alone** does not help overlapping bodies: with a V counted in whole voxels the surface far from every voxel is
  not given to a region.
- **#1070 alone** can be worse than before: +30 instead of +14 % for the block with 2 ribs on 15 mm voxels. V was 12.7 %
  too small there and A 23.2 % too small, so the two errors partly canceled.

The tool prints the column "Both", with the errors of V and A. The other columns were measured on 2026-12-29 with the
same castings at the commits `2e8e3b53` (before), `2ebabca3` (#2528 alone) and `ca4e78d5` (#1070 alone).

## The modulus for a riser

A right V/A is an average of thick and thin parts, so it is too small for a riser beside a thin wall. The program names a
larger value for the zone, or none where the grid cannot tell. 14 castings, each one body, on grids of 8 to 20 mm, give 55
zones with walls that the grid loses. The value named is compared with the modulus of the thick part on a grid of 1.5 mm:

| Rule | Values named | More than 25 % too small | More than 10 % too small | Within 10 % | More than 25 % too large | Worst |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| before, V/A | 55 | 4 | 10 | 36 | 8 | -41 / +246 % |
| before, following the warning about the thick part | 55 | 0 | 4 | 42 | 8 | -16 / +246 % |
| #2528 | 45 | 0 | 3 | 39 | 2 | -16 / +28 % |

Five results of two trays are left out: there the coarse grid makes a zone of the wall that the fine grid does not have.
Beside many thin ribs the value can still be less than half of the right one (issue #3038 and the
[user guide](../user/hot-spots-and-feeding-zones.md#warnings)).
