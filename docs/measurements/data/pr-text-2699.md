# Draft text for the pull request of `feat/separate-risers-warning` (#2699)

Closes #2699.

Two risers in one model file are one body and get one solidification time, that of the last one. The docs said so, the program did not, and the riser that is solid early was hidden.

A run now warns before it starts, once per model:

> the model of riser 'both' holds 2 separate bodies. They have one common solidification time, that of the last one, so a riser that is solid earlier does not show. Give each riser a file of its own

- **Which bodies count:** those of `separate_bodies` in `mrf-geometry`. Shells that touch and the wall of a cavity belong to one body, so a riser drawn in touching parts gives no warning.
- **A stray sheet** without volume does not count.
- **Cancel:** the search stops when the user cancels, after about 2.3 s at worst in our largest case (246,000 triangles).
- **Gating system:** no warning, because it often has several bodies.
- **Bodies that cannot be told apart** (a surface that is not consistently oriented): no warning.
- The warning names the body, not the file, because `mrf-workflow` gets the surface and the name. `mrf solidify` (#2694) prints the file of each body above it.
- The field panel of the app has the message too, in English and Polish, with the name of the riser as plain text.
- No time or volume changes.

**For partner B:** please check the Polish wording:

> Model nadlewu 'both' zawiera osobne bryły (2). Mają one wspólny czas krzepnięcia, czyli czas ostatniej z nich, więc nie widać nadlewu, który zakrzepł wcześniej. Podaj każdy nadlew w osobnym pliku.

**Tests:** four tests of the workflow and one of the app text. TODO before opening: run the suites of mrf-geometry, mrf-mesh and mrf-workflow and the app tests of the field panel, warning quantities and translations on the current head, and put the results here.

🤖 Generated with [Claude Code](https://claude.com/claude-code)

https://claude.ai/code/session_01PeJJa3wyFptK7Hs4EPz4mw
