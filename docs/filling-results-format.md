# The results file of the order of filling

Reference for the file that `mrf fill --results` writes, **format version 1**, as implemented in `packages/mrf-workflow/src/mrfoundry/workflow/filling_file.py`. If code and document disagree, the code wins. The result is **approximate**, whichever of the two methods made it: the quick preview or the calculated flow. [Order of filling, preview](user/filling-preview.md) says what each leaves out. A program that shows it must say so too.

```python
from mrfoundry.workflow import load_fill_results

results = load_fill_results("fill.h5")
filled = results.fill_time_s <= t  # the metal at time t, from 0 to results.summary.end_time_s
```

The file is separate from the project, like the results of a solidification. It names neither the project nor the model.

## Container

An HDF5 file (format 1.8) with all datasets in the root group. The root group has two attributes, which keep their name, type and place in every later version:

| Attribute | Type | Value |
|---|---|---|
| `format` | text of fixed length | `mrfoundry-fill-order-results` |
| `format_version` | integer | `1` |

## Arrays

Little-endian, uncompressed. `nx`, `ny` and `nz` are the numbers of voxels along x, y and z. In the file x varies fastest; `load_fill_results` returns the fields as `(nx, ny, nz)`.

| Dataset | Type | `units` | Shape | Content |
|---|---|---|---|---|
| `metal` | uint8 | `1` | `(nz, ny, nx)` | 1 where the voxel is metal, else 0. |
| `fill_time_s` | float32 | `s` | `(nz, ny, nx)` | With `level_pools`: when the metal level stands at the middle of the voxel, for the given flow. With `free_surface_flow`: when the voxel is first more than half full; the metal can leave it again. NaN outside the metal, and in metal that no ingate reaches. Never above `end_time_s`. |
| `origin_m` | float64 | `m` | `(3,)` | Minimum corner of voxel `(0, 0, 0)`. |
| `spacing_m` | float64 | `m` | `(3,)` | Edges of a voxel along x, y and z. |

Every dataset has the attributes `units` and `sha256` (of its bytes), the two fields also `axes` = `z y x`.

## `summary_json`

One text of fixed length with a JSON object, and the attribute `sha256`. Points are `[x, y, z]` in meters in the coordinates of the model.

| Name | Content |
|---|---|
| `method`, `method_version` | `level_pools` (the preview) or `free_surface_flow` (the calculated flow), and the version of that method. |
| `approximate` | Always `true`. |
| `model_sha256` | SHA-256 of the file of the casting model, or `null`. If it differs from that of the project, the result is of another model. |
| `up` | Direction to the mold top, a unit vector along an axis. |
| `flow_m3_per_s` | The given flow of all ingates together. |
| `gravity_m_per_s2` | As given, or `null`. |
| `ingates` | For each: `point_m` and `area_m2` as given (`null` without an area), `center_m` of its voxel, `flow_share`. At most 1000. |
| `end_time_s` | Poured volume over the given flow: the end of the scale of `fill_time_s`. **Not a calculated filling time; do not show it as one.** |
| `poured_volume_m3` | Metal poured until every reached voxel is full. |
| `largest_fall_m` | Largest height that metal comes down, or `null` with `free_surface_flow`, which does not give it. |
| `last_places_share` | Part of the metal in all last places. |
| `last_place_count` | How many last places there are. |
| `last_places` | The latest first, at most 1000: `point_m`, `volume_m3`, `poured_share` (part of the metal that is poured when the place is reached; with `free_surface_flow`, when it fills for good, which can be later than its `fill_time_s`). |
| `warnings` | Of the grid and of the method: `code`, `message`, `quantity`, `value` (a number or `null`) and `valid_range` (`null`, or an object with `min`, `max` and `unit`). An infinite number is the text `"Infinity"` or `"-Infinity"`. At most 1000. Warnings of the import of the model are not here. |

`fill_time_s / end_time_s` is the part of the metal that is poured, from 0 to 1. With `level_pools` it does not depend on the flow, so it is the better scale for a slider or a color bar.
