# Second reading of the extrapolation study (f)

By an agent that did not write the study. It fixed its claims before the first run and did not edit
them. All materials are fictitious. Where this file and `f.md` differ, this file holds.

**Verdict.** The pair (2h, h) is good for castings whose walls have the true thickness on both
grids. The volume of a body cannot show that. The check needs the thickness of each wall.

## The claims

**1. "If the walls fit by volume, the pair is within 2 %": refuted.** It holds for 162 of 174 pairs;
the worst error is +14.6 %. The 12 failures:

| Case | Error of the pair |
|---|---|
| 4 plates 1 % thinner or thicker than their voxels (1D reference) | +2.0 to +2.9 % |
| 2 plates of an aluminium-like alloy with a plateau, 2 and 4 voxels (1D reference) | +2.4, +2.6 % |
| Bar 8.8 x 18.2 mm seen as 8 x 20 on both grids, volume -0.1 % | -4.3, -3.8 % |
| Block seen as 8 x 12 x 12 mm, volume -0.1 % | +7.4, +13.1 % |
| Block that is 8 x 12 x 12 mm | +8.8, +14.6 % |

The last row fits exactly, so 2 voxels at 2h are too few for a compact body. With whole layers on
every axis 145 of 149 pairs pass, and with more than 4 voxels at 2h all 57, within 0.2 %. The five
plain castings and the block with a rib pass in all 60 pairs (-0.3 to +0.9 %).

**2. "A right total volume can hide a wrong wall": true.**
- Thick block with a thin rib: the last time is hardly wrong (-0.9 %), the time of the rib is -32 %.
- If the wrong wall freezes last, the last time is wrong too: a riser pad on a plate that fits
  -5.2 %, two pads with a total volume error of 0.0 % -5.9 %. The fine run alone was within 1 %.
- 450 random castings in whole millimeters on the automatic grid and on half of it: 149 have the
  total volume within 1 % on both. In 127 of these a wall is off by more than 1 %, in 27 by more than
  5 %. Six were solved: -2.5 to +4.3 % in the last time, one rib +22.9 %.
- Session A9 found the same in 600 other castings (sizes only, preliminary): 254 have the volume
  within 1 % on h and 2h. 200 of them are plain blocks. Of the other 54, 8 have a wall more than 5 %
  off on h and 23 on h or 2h. In one box the volumes are +0.05 and -0.14 %, but on 2h the base is
  +17.9 % and the wall -18.5 %.

**3. "The difference t(h) - t estimates the error of the fine run": refuted as a general rule.** An
estimate counts as usable with the right sign and within a factor of 1.5. Bodies that fit by volume:
128 of 149. Steel-like plates and castings that fit: 103 of 104. Aluminium-like alloy: 5 of 18.
Bodies that do not fit: 10 of 53, often with the wrong sign.

## The estimate of the grid error in castings that fit

h = 3000 W/(m2*K), voxels 4 and 2 mm. The reference is the solver itself on finer grids.

| Casting | t(2h), s | t(h), s | Extrapolated, s | Estimate of the grid error of t(h) | True error of t(h) | True error extrapolated |
|---|---:|---:|---:|---:|---:|---:|
| L | 109.6 | 101.6 | 98.2 | +3.5 % | +3.6 % | +0.1 % |
| T | 129.3 | 121.3 | 117.8 | +2.9 % | +2.9 % | 0.0 % |
| U | 81.2 | 73.4 | 70.1 | +4.7 % | +4.6 % | -0.1 % |
| Steps | 145.1 | 136.0 | 132.2 | +2.9 % | +2.8 % | -0.1 % |
| Block with rib | 76.1 | 68.0 | 64.5 | +5.3 % | +5.9 % | +0.5 % |
| Box with core | 81.9 | 73.7 | 70.3 | +4.9 % | +5.0 % | 0.0 % |

On 55 pairs with shifted voxel sizes the fine run is -9.0 to +19.9 % off and the pair -42.0 to
+41.4 %; 19 pairs are within 2 %. Where the walls do not fit, the pair is worse than its own fine run
in 38 of 54 cases.

**Order.** 1.75 is the best single choice (worst +2.6 %; 1.5 gives -5.0 %, 2 gives +3.4 %). Plates of
the aluminium-like alloy often show no order, but their errors are small (at most 3.2 % at 4 voxels).

## What the check must be

The thickness of each wall along each axis in whole voxels, on both grids, within 0.5 %. A tolerance
of 1 % is too loose. For compact bodies at least 4 voxels at 2h (judgment). Bodies and feeding zones
are too coarse: `find_hot_spots` put a pad and its plate in one zone. The program has the parts:
- `cut_cell_fractions`: the sum along a grid line is the true thickness of a flat wall along the grid.
- `voxel_boundary_surface` with `nearest_triangle`: the offset of each CAD face in voxels. It found
  every misfit that was built.
- Missing: a function that joins these offsets per wall and pairs opposite faces.

## Corrections to `f.md`

1. Its section 4 checks per body, against its own section 2.
2. "-1.4 to -0.7 %" for the volume filter is one-sided. The 100 places are 5 sizes, all with voxels
   0.3 to 0.6 % too thin. The other side reaches +2.9 %.
3. The limit of 2 voxels at 2h has no support for compact bodies. Its own cube gives +3.3 and +4.2 %.

Not tested: curved or oblique walls, chills, sleeves, open tops, risers through
`generate_material_domain`, fields per cell, the aluminium-like alloy in 3D, an independent reference
in 2D or 3D.
