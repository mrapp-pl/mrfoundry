# Prototype: walls at points, inward edges and small faces of the mesh

Measured on 2026-12-29 on top of `feat/one-rule-for-the-thinnest-wall` (a06d6ffb). A study, no change of the program. All castings are
invented.

**Question.** The thinnest wall can be wrong without a warning where the metal lies under a point or a line (drill point, V notch, groove,
small pore) or between faces too small for the surface samples (see [the page on the rule](../thinnest-wall-2026-12-29/README.md)). Can the mesh
itself show these places?

**Method.** Start from the center of every triangle, from samples on every edge that points into the metal, and from the ends of these edges. Send a
ray into the metal to the opposite surface. From the points of the mesh a ball also grows until it touches the surface, because the
nearest surface can lie at an angle to the ray. The distance `d` between the two ends is a wall when the ball over them holds no other surface (2 % of
its radius allowed; a numerical parameter) and both ends lie on the surface of the material. It is named when it is thinner than the printed wall
minus its range.

## Result

| Castings | Runs | Result |
|---|---|---|
| The 50 silent wrong walls of the fresh review | 50 | 50 found, each within 10 % of the value by hand |
| 94 castings, 4 orientations | 286 with a right wall | no new warning |
| 49 castings, 4 orientations | 180 with a right wall | no new warning |
| Fresh review, right walls | 385 | no new warning |
| Fresh review, wrong walls that already have a warning | 259 | 214 named with the right thickness, 44 not named, 1 named too thick |
| Letters, pads, recesses, chamfers of the first review (sets f and g) | 125 with a right wall | none without a warning gets one; 8 already warned name a flash of 0.5 mm that is there |
| Drill point 6 mm over a floor, tilted by 0, 15, 30, 45 and 60 degrees | 5 | 5 found |

Time, plain NumPy on one core: 1.6 s for 102,400 triangles, 3.9 s for 196,608 and 9.3 s for 409,600.

## Limits

- The straight ray was added after a first version missed 4 of the 50, so these 50 no longer are an independent test. A new review has to
  build other castings.
- Square pads and pins, and round necks with an odd number of facets, are often not named (44 runs, all with a warning today): the centers of
  opposite triangles do not face each other. More start points on small faces would help; not tried.
- Without the ball that grows from the points, drill points tilted by 15 and 45 degrees are missed.
- Without the test for the surface of the material, overlapping bodies get false warnings.
- Not measured: real CAD parts, bodies that cross themselves, open meshes, memory on fine meshes.

## Files

`tips` is the prototype, `tipf2` connects it to the surface of the material, `tipt` runs the 50 castings, `tipf` the 94 and 49, `tipg` the fresh review, `tiph`
sets f and g and the time, `obl` the tilted drill points. They end in `.py.txt` because they do not follow the code style of the repository.
