# Is the riser large enough? A study of feeding from a solidification run

**Status: a study on a branch. No result of mrFOUNDRY uses it.** The solver of `packages/mrf-solid`
(ADR 0014) gives temperatures, solidification times and isolated liquid regions. It knows no
shrinkage. This page derives the simplest model that adds it, says what the model leaves out, and
measures a prototype. Which model the program gets, if any, is a decision of partner A: see the
[summary of one page](feeding-summary.md).

**All materials, shrinkages and limits on this page are fictitious.** They have the size of steel
and sand so that the effects have a realistic size, and none may be used for a casting. The metal
shrinks by 5 % on solidification and by 1e-4 per kelvin above the liquidus (TODO(source) for both),
in all by 5.475 % from the pouring temperature.

```
uv run python tools/feeding_study.py box risers pipe bosses split height limit length
uv run python tools/feeding_study.py grid grid-fine sinking feed-heat steps
uv run python tools/feeding_study.py sweep --share 0/1 --out sweep.json
uv run python tools/feeding_study.py sweep-report docs/measurements/data/feeding-2026-12-24/sweep.json
uv run python tools/feeding_study.py decision --share 0/1 --out decision.json
uv run python tools/feeding_study.py decision-report docs/measurements/data/feeding-2026-12-24/decision.json
uv run python tools/feeding_figures.py docs/images docs/measurements/data/feeding-2026-12-24/sweep.json
uv run pytest tools/tests/test_feeding_prototype.py
```

## The result in short

- **It can be done after the run, without touching the solver.** The metal of every cell is kept while it freezes;
  what is missing at the end is void. Metal is conserved to 1e-12, and the void agrees with every case
  calculated by hand.
- **For a casting without necks the verdict on the riser is already in the run:** when the riser is solid after
  the casting, next to no void is left in it (at most 0.0001 % in 126 runs of the sweep, 0.009 % in a block on
  a thick plate). The mass balance adds how much void,
  where, and how deep the riser sinks.
  All these risers stand on top and are 1.5 times as high as wide. A check on 2026-12-28 found the exceptions: a
  riser too flat to hold enough metal, and one that is lower than the casting ([summary](feeding-summary.md)).
- **Behind a neck no riser size helps**, and the modulus and volume rules do not see it. The model gives the
  volume and the place of the cavity, within 3 % of the calculation by hand.
- **The size of a sufficient riser depends on the void that is accepted:** about 1.06 times the modulus of the casting
  for 0.1 %, 1.2 times for 0.01 %. That threshold is a decision, not a result.
- **On a thick block with thin walls the block sets the riser, not the zone:** riser and casting are solid together at 0.93
  to 1.36 times the modulus of the block and 1.21 to 2.03 times that of the zone.
- **The sinking level** makes the riser freeze 1 to 4 % earlier when the pipe is insulated, and 6 to 12 % when
  its wall loses a fictitious 100 W/(m2 K). That uses up the reserve of a riser that just sufficed, and these are
  no upper bounds. Post-processing flatters
  a riser without a cover.
- **What it must never be used for:** feeding distance and centerline porosity (it feeds a bar of any length), and
  the place of a cavity in a boss that is higher than its riser (the variants disagree completely).

## What the present rules say, and what they cannot say

| Rule | Says | Cannot say |
|---|---|---|
| Modulus: `required_riser_modulus_m`, `size_cylindrical_riser` | The riser freezes after the zone when its V/A is larger by a margin that the caller gives. | Whether the zone has *one* modulus. A thick block on a thin wall has two (#2527). It knows no time, no contact, no chill, and not that the riser gets shorter while it feeds. |
| Feed volume: `riser_feed_volume_check` | The pipe takes at most the share `eta` of the riser: `eta V_R >= beta (V_C + V_R)`. | How deep the pipe is, and what `eta` is for this riser: it is an input with a source. It takes the whole zone as fed to the end. |
| Necks and routes: the Heuvers check of `mrfoundry.analysis.feeding` | Whether a neck on the way to the riser is thinner than the hot spot behind it. | When the neck closes and how much the part behind it still had to shrink. |
| Feeding distance | Nothing: it is a term in the glossary and a planned rule, there is no code. | – |
| Hot spots | The thickest places of the geometry. | Which place freezes last; bars that cross can be missed (#2490). |
| Liquid regions of a run | Where liquid is cut off from every riser cell, when, and how many cells it had. | How much of it was still liquid metal, how much void that gives, and where. A region with one riser cell that is not fully solid counts as fed. |
| Niyama value of a run | Where the gradient is small for the cooling rate. | Any volume. It is a value, not a verdict. |

None of them gives a **volume and a place** of a cavity, and none says how far the metal in the riser
sinks. A mass balance gives both.

## The model

### Balance of one cell

Take a cell of volume `V`. The solid metal has the density `rho_s`, the liquid `rho_l = d * rho_s`
with `d` below 1. With the shrinkage `beta = (rho_s - rho_l) / rho_s` (the definition
`relative_to_solid_density` of the material files) `d = 1 - beta` at the liquidus. Above it the
liquid is lighter still: `d = (1 - beta) * (1 - a * (T - T_liquidus))`.

The solver gives each cell the mass `rho_s * V`, that of a full *solid* cell, and reports the solid
fraction `f` of that mass. The latent heat that has left the cell therefore belongs to the mass
`f * rho_s * V` of solid metal, whose volume is `f * V`. In a cell that is kept full the liquid has
the rest of the space, so the metal in the cell, in units of `rho_s * V`, is

```text
m(f) = f + (1 - f) * d            from d (liquid) to 1 (solid)
```

While the cell freezes, `m` grows by `(1 - d) * df`. That metal has to come from somewhere. If it
does not come, the cell keeps the void `1 - (volume of its solid + volume of its liquid)`.

The split of the shrinkage over the solid fraction is an input. The straight line above is a liquid
of constant density. Another curve `share(f)` from (0, 0) to (1, 1) means a liquid whose density
changes while it freezes: `d(f) = 1 - beta * (1 - share(f)) / (1 - f)`.

### Balance of a region

Metal flows between cells that share a face while their solid fraction is below a limit `f_lim`. In
such a region no metal enters or leaves. So, per step:

1. label the regions;
2. let the cells freeze by the change of `f` that the solver gives;
3. sum the metal of each region and give it back to its cells in an order that says who runs empty
   first.

A cell that reaches `f_lim` keeps what it has. Metal is only moved, so for the whole casting

```text
void at the end = (1 - d_pour) * (volume poured)
```

with `d_pour` at the pouring temperature: for every variant, grid and step. This is the first test.
Several regions, splits and merges need no bookkeeping of their own, because every cell carries its
own metal.

### The variants

| Variant | Who runs empty first | What it assumes about pressure and flow | When it is wrong |
|---|---|---|---|
| **bookkeeping** | nobody; the volume is booked on the riser if the region has a riser cell, else on the region | The riser gives any volume through any opening. | As soon as the depth matters. The riser can give more than it holds. It says how much a region lacks, but places a cavity only at the cells that freeze last. |
| **highest** | the highest cells of the region | One pressure at one height; gas or vapor fills the top at once, wherever it is. | When a closed skin holds a boss that is higher than the metal in the riser: the air pressure on the riser keeps such a boss full. |
| **riser first** | the highest riser cells; the casting only when its region has no liquid riser left | The air pushes on the metal in the riser and the casting has a tight skin from the start. | Before the skin of the casting is tight (sand lets air through), when the riser has a closed skin itself, and above the height `p_air / (rho_l * g)` that air can hold. |

Two more choices are independent of these:

- **slurry** or **liquid only.** In a cell that runs empty the solid can go along with the liquid, or
  stay behind as a sponge. The first is right for loose crystals early on, the second for a rigid
  network. The solid fraction at which one becomes the other is an alloy property. The two bound the
  depth of the pipe.
- **The limit `f_lim`.** Below it metal flows without any resistance, above it not at all. What still
  shrinks above it, `(1 - f_lim) * (1 - d)`, becomes void *in place, in every cell, with any riser*.
  It is reported apart as "late void". It has the same size everywhere, so it says nothing about
  where the porosity is: that is the question for the Niyama value.

### What no variant knows

- **No resistance to flow.** Metal reaches every cell of a region however long and thin the way is.
  So the model has **no feeding distance** (table below). A casting that it calls fed can still have
  centerline porosity.
- **No surface sinks from outside.** A thin skin over a void can be pushed in by the air. The volume
  is the same, but it is a dent and not a cavity.
- **No gas, no movement of the mold wall, no graphite expansion.** The input refuses a negative
  shrinkage, as the material files do.
- **The temperatures are those of a casting that does not shrink.** The next section says what that
  costs.

## Mass that is added to a cell whose heat is already fixed

The solver has one density per metal cell. This is what does not fit together.

**In the casting.** Every cell has the mass of the full solid cell from time zero. In truth it is
poured with `d_pour` of that mass, and the rest, 5.475 % here, arrives later. The solver has thus put
the feed metal, with the heat of the pouring temperature, where it will freeze, but too early. In the
end the mass is right. The heat is not: the real feed metal has lost superheat on its way. In the slurry
variant it has lost more. The metal that moves there is on average 39 % solid (riser of 60 x 60 mm) and 50 %
(40 x 50 mm), so that share of its latent heat, up to 125 kJ/kg, is gone, against 42.5 kJ/kg of superheat.
The ledger also gives metal that moves the solid fraction of the cell where it arrives. **It conserves
mass, but neither solid nor heat.**

**In the riser.** The cells that run empty keep their metal in the thermal run. That mass is counted
twice: here and in the casting. Its heat keeps the riser warm. This is the error on the unsafe side.

**How large the first error can be.** The other extreme is a casting that never gets the mass
and heat of the feed metal. Then every cell has `d_pour` of its mass and heat. The truth lies between
the two, as long as the feed metal arrives no hotter than it was poured. While sand sets the pace, the
heat that a surface gives off grows with the square root of time (TODO(source): Chvorinov's rule), so
the time goes with the square of the heat per surface. That puts the change of a time at about
`1 - d_pour ** 2`, which is 11 % here. It is an estimate and no strict bound: where sand heats up fully, at
inner corners and cores, the time rises faster. Measured (`feed-heat`):

| riser, mm | mass of a cell | casting solid, s | riser solid, s | ratio | void in casting, cm3 | sink, mm |
|---|---|---|---|---|---|---|
| 70 x 80 | solver | 377.8 | 465.2 | 1.231 | 0.000 | 10 |
| 70 x 80 | only the poured mass | 349.0 | 427.6 | 1.225 | 0.000 | 10 |
| 60 x 60 | solver | 342.3 | 356.5 | 1.042 | 0.000 | 10 |
| 60 x 60 | only the poured mass | 316.1 | 328.2 | 1.038 | 0.000 | 10 |
| 40 x 50 | solver | 277.0 | 244.3 | 0.882 | 0.234 | 35 |
| 40 x 50 | only the poured mass | 256.4 | 224.6 | 0.876 | 0.248 | 40 |

The times are 7 to 8 % shorter, but those of riser and casting shorten together: their **ratio changes by
less than 1 %**, and the verdict on the riser rests on the ratio.

**Where this estimate does not hold: a neck.** All the metal for the part behind it passes through the
neck, and the solver knows nothing of its heat. The superheat it brings, over the latent heat of the
neck, is up to

```text
(1 - d_pour) * V_behind * c_p * (T_feed - T_liquidus) / (L * V_neck)
```

It grows with the volume behind the neck and has no limit. With the values here, feed metal at the
pouring temperature (50 K of superheat) and a neck of 1 % of the volume behind it, it is
0.05475 * 850 * 50 / (0.01 * 250000) = 0.93: as much as freezing the neck gives off. So the heat of a
real neck can keep it open longer than the run says. That is the safe side only for the part *behind* the
neck. A neck that closes too early also relieves the riser, whose pipe is then too shallow. And it is
the smaller half of the matter: the model has no resistance to flow, so with a flow limit of 1 it feeds
through a neck to the last drop of liquid. That is the opposite error, on the unsafe side. The net sign is
not known.

**How large the second error is.** `tools/feeding_coupled.py` takes cells that ran empty out of the
conduction problem. A cell that is only partly empty stays whole, so this takes out only part of the mass
that was counted twice: for the riser of 60 x 60 mm 104 of 168 cells (62 %), or 96 (57 %) with a pipe that
loses heat. The changes below are therefore no upper bounds.

| riser, mm | riser metal | casting solid, s | riser solid, s | void in casting, cm3 | sink, mm | depth at 1 cm2, mm |
|---|---|---|---|---|---|---|
| 70 x 80 | stays full | 378 | 465 | 0.000 | 10 | 10 |
| 70 x 80 | sinks, pipe insulated | 378 | 446 | 0.000 | 10 | 10 |
| 70 x 80 | sinks, pipe loses 100 W/(m2 K) | 378 | 408 | 0.000 | 30 | 30 |
| 60 x 60 | stays full | 342 | 357 | 0.000 | 10 | 10 |
| 60 x 60 | sinks, pipe insulated | 342 | 352 | 0.000 | 15 | 15 |
| 60 x 60 | sinks, pipe loses 100 W/(m2 K) | 336 | 335 | 0.001 | 25 | 20 |
| 40 x 50 | stays full | 277 | 244 | 0.234 | 35 | 15 |
| 40 x 50 | sinks, pipe insulated | 277 | 240 | 0.286 | 40 | 15 |
| 40 x 50 | sinks, pipe loses 100 W/(m2 K) | 273 | 216 | 0.673 | 45 | 45 |

With an insulated pipe the riser freezes up to 4 % earlier, because the metal that left had no
cooling surface but its ring. If the wall of the pipe loses heat, here with a fictitious
100 W/(m2 K) towards 300 K, it freezes up to 12 % earlier. The riser of 60 x 60 mm, which was solid 14 s after the
casting, is then solid 1 s before it: its reserve is gone, though the void in the casting is still only
0.001 cm3. The riser of 40 x 50 mm, too small already, leaves three times the void (0.67 instead of 0.23 cm3). **So the sinking level matters less through its lower height than through the surface it
opens.** Post-processing of a finished run is enough for a riser under a good cover; for an open one
it flatters the riser.

## Cases calculated by hand

**Closed boxes.** Three boxes, two alloys (freezing range 50 K and 0 K) and all five variants: the
void is 5.475 % of the box, with a relative difference of at most 1e-12.

**Pipe of a riser that freezes from its sides.** While the open width `w` of a slab falls by `dw`, the
new solid of height `h` needs `h * dw * b / (1 - b)` of liquid, and the surface sinks by `dh`:
`w * dh = h * dw * b / (1 - b)`. So

```text
h = H * (w / W) ** (b / (1 - b))
```

![Depth of the pipe](../images/feeding-pipe.png)

By hand the depth where half the width is left is 0.0358 of the height.

| cells across | depth at half width | depth of the tip | tip by hand | largest error beside the tip |
|---|---|---|---|---|
| 10 | 0.0401 | 0.111 | 0.114 | 0.0049 |
| 20 | 0.0383 | 0.141 | 0.146 | 0.0025 |
| 40 | 0.0371 | 0.171 | 0.176 | 0.0013 |
| 80 | 0.0364 | 0.200 | 0.206 | 0.0009 |
| 160 | 0.0361 | 0.228 | 0.234 | 0.0012 |

The pipe agrees with the formula, but its **tip has no depth of its own**: by the formula the
pipe reaches the bottom where the width is zero, so on a finer grid the tip is always deeper. Every depth on this page is therefore either that of
the lowest cell that is at least half empty (called *sink*, it depends on the grid), or the depth at
which the pipe has a cross section of 1 cm2, which settles.

**Cube of 60 mm with a cylinder riser** (open top without heat loss, voxels of 5 mm, volumes in cm3,
lengths in mm):

Riser 70 mm wide, 80 mm high. The casting is solid after 378 s, the riser after 465 s. All void by hand: 28.91 cm3.

| variant | void in riser | void in casting | late void | sink | margin | loss |
|---|---|---|---|---|---|---|
| bookkeeping | 28.91 | 0.000 | 0.00 | 7.4 | 72.6 | 1e-16 |
| highest, slurry | 28.91 | 0.000 | 0.00 | 10.0 | 70.0 | 1e-13 |
| highest, liquid only | 28.91 | 0.000 | 0.00 | 15.0 | 65.0 | 2e-13 |
| riser first, slurry | 28.91 | 0.000 | 0.00 | 10.0 | 70.0 | 1e-13 |
| highest, slurry, limit 0.7 | 21.31 | 0.000 | 7.60 | 10.0 | 70.0 | 2e-13 |

Riser 60 mm wide, 60 mm high. The casting is solid after 342 s, the riser after 357 s. All void by hand: 21.02 cm3.

| variant | void in riser | void in casting | late void | sink | margin | loss |
|---|---|---|---|---|---|---|
| bookkeeping | 21.02 | 0.000 | 0.00 | 7.5 | 52.5 | 0e+00 |
| highest, slurry | 21.02 | 0.000 | 0.00 | 10.0 | 50.0 | 3e-14 |
| highest, liquid only | 21.02 | 0.000 | 0.00 | 15.0 | 45.0 | 5e-14 |
| riser first, slurry | 21.02 | 0.000 | 0.00 | 10.0 | 50.0 | 3e-14 |
| highest, slurry, limit 0.7 | 15.50 | 0.000 | 5.53 | 10.0 | 50.0 | 7e-14 |

Riser 40 mm wide, 50 mm high. The casting is solid after 277 s, the riser after 244 s. All void by hand: 15.38 cm3.

| variant | void in riser | void in casting | late void | sink | margin | loss |
|---|---|---|---|---|---|---|
| bookkeeping | 15.15 | 0.234 | 0.00 | 11.7 | 38.3 | 2e-16 |
| highest, slurry | 15.15 | 0.234 | 0.00 | 35.0 | 15.0 | 9e-14 |
| highest, liquid only | 14.94 | 0.445 | 0.00 | 20.0 | 30.0 | 1e-14 |
| riser first, slurry | 15.15 | 0.234 | 0.00 | 35.0 | 15.0 | 9e-14 |
| highest, slurry, limit 0.7 | 11.20 | 0.142 | 4.04 | 15.0 | 35.0 | 9e-15 |

Riser 30 mm wide, 30 mm high. The casting is solid after 263 s, the riser after 189 s. All void by hand: 13.14 cm3.

| variant | void in riser | void in casting | late void | sink | margin | loss |
|---|---|---|---|---|---|---|
| bookkeeping | 12.08 | 1.059 | 0.00 | 15.1 | 14.9 | 1e-16 |
| highest, slurry | 12.08 | 1.059 | 0.00 | 30.0 | 0.0 | 3e-14 |
| highest, liquid only | 10.81 | 2.334 | 0.00 | 30.0 | 0.0 | 2e-14 |
| riser first, slurry | 12.08 | 1.059 | 0.00 | 30.0 | 0.0 | 3e-14 |
| highest, slurry, limit 0.7 | 8.96 | 0.727 | 3.45 | 30.0 | 0.0 | 2e-14 |

![Sections](../images/feeding-sections.png)

*Void in the middle section. The line is the edge of the casting.*

- The cube has exactly its volume in cells. The round risers do not: at 5 mm they are 1.3, -1.0, 3.5 and
  13 % off (70, 60, 40, 30 mm). Volumes "by hand" use the volume of the cells. The sweep and the thick
  blocks use square risers and sizes in whole cells, so they are exact.
- In each case the sum of the three volumes is the shrinkage calculated by hand.
- The bookkeeping gives the depth of a flat surface. The real pipe is deeper, because the walls freeze
  while the level sinks: for the riser of 40 x 50 mm 35 to 50 mm (slurry) or 20 to 23 mm (liquid only) instead of 12 mm.
- A riser that freezes *first* does not fail suddenly. When the riser of 40 x 50 mm is solid, 33 s
  before the casting, little of the casting is still liquid, and 0.23 cm3 of void is left, 0.11 % of
  the cube.

**Two cubes of 50 mm on a wall, one riser.** The second boss has no riser. When the wall closes, what
is liquid in the boss at that moment has to shrink without feed: `beta * (1 - f)` summed over its
cells at the cutting time (from `LiquidRegions` and the solid fraction there):

| wall, mm | casting solid, s | boss cut off, s | by hand, cm3 | void in the boss, cm3 | share of the boss |
|---|---|---|---|---|---|
| 10 | 306 | 62 | 3.12 | 3.14 | 2.51 % |
| 20 | 324 | 144 | 0.66 | 0.68 | 0.55 % |
| 30 | 345 | never | 0 | 0.00 | 0.00 % |
| 40 | 370 | never | 0 | 0.00 | 0.00 % |
| 50 | 397 | never | 0 | 0.00 | 0.00 % |

**Split.** A closed dumbbell with unequal ends:

| variant | large end | neck | small end | sum, cm3 | by hand, cm3 |
|---|---|---|---|---|---|
| bookkeeping | 13.590 | 0.000 | 2.616 | 16.206 | 16.206 |
| highest, slurry | 15.363 | 0.000 | 0.843 | 16.206 | 16.206 |
| highest, liquid only | 15.363 | 0.000 | 0.843 | 16.206 | 16.206 |
| riser first, slurry | 15.363 | 0.000 | 0.843 | 16.206 | 16.206 |
| highest, slurry, limit 0.7 | 14.445 | 0.240 | 1.521 | 16.206 | 16.206 |

**A boss that is higher than the riser**, and here the variants disagree completely:

| variant | riser, cm3 | high boss, cm3 | rest, cm3 | top of the boss, mm |
|---|---|---|---|---|
| bookkeeping | 25.31 | 0.00 | 1.24 | 140 |
| highest, slurry | 0.00 | 26.54 | 0.01 | 140 |
| highest, liquid only | 0.00 | 26.53 | 0.03 | 140 |
| riser first, slurry | 25.31 | 1.23 | 0.01 | 140 |
| highest, slurry, limit 0.7 | 0.00 | 19.57 | 0.00 | 140 |

![Bosses](../images/feeding-bosses.png)

"Highest" empties the boss, "riser first" keeps it full. Which one is right depends on the skin of the
boss and the pressure on the riser, and no run without pressures can tell. The place of the cavity is
certain only for a casting that lies below its riser.

**Feeding distance.** A bar of 20 x 20 mm with a riser at one end:

| bar of 20 x 20 mm, length | length / thickness | variant | void in the bar |
|---|---|---|---|
| 80 | 4 | bookkeeping | 0.000 % |
| 80 | 4 | highest, slurry | 0.000 % |
| 80 | 4 | highest, liquid only | 0.000 % |
| 80 | 4 | riser first, slurry | 0.000 % |
| 80 | 4 | highest, slurry, limit 0.7 | 0.000 % |
| 160 | 8 | bookkeeping | 0.000 % |
| 160 | 8 | highest, slurry | 0.000 % |
| 160 | 8 | highest, liquid only | 0.000 % |
| 160 | 8 | riser first, slurry | 0.000 % |
| 160 | 8 | highest, slurry, limit 0.7 | 0.000 % |
| 240 | 12 | bookkeeping | 0.000 % |
| 240 | 12 | highest, slurry | 0.000 % |
| 240 | 12 | highest, liquid only | 0.000 % |
| 240 | 12 | riser first, slurry | 0.000 % |
| 240 | 12 | highest, slurry, limit 0.7 | 0.000 % |

All zero. The model feeds a bar of 12 thicknesses to its end. It must never be shown as a check of the
feeding distance.

**Turned and mirrored grids:** the same void cell by cell to 1e-9 for a cyclic, a reversed and a
mirrored order of the axes (`test_a_turned_or_mirrored_casting_gets_the_same_void`). **Random freezing
and melting:** no metal lost, to 1e-12.

**The limit fraction of solid** (cube of 60 mm):

| riser, mm | limit | variant | void in riser | void in casting | late void | sink | margin |
|---|---|---|---|---|---|---|---|
| 60 x 60 | 1 | slurry | 21.02 | 0.000 | 0.00 | 10.0 | 50.0 |
| 60 x 60 | 1 | liquid | 21.02 | 0.000 | 0.00 | 15.0 | 45.0 |
| 60 x 60 | 0.9 | slurry | 19.20 | 0.000 | 1.82 | 10.0 | 50.0 |
| 60 x 60 | 0.9 | liquid | 19.26 | 0.000 | 1.76 | 15.0 | 45.0 |
| 60 x 60 | 0.7 | slurry | 15.50 | 0.000 | 5.53 | 10.0 | 50.0 |
| 60 x 60 | 0.7 | liquid | 15.58 | 0.000 | 5.44 | 10.0 | 50.0 |
| 60 x 60 | 0.5 | slurry | 11.72 | 0.000 | 9.31 | 10.0 | 50.0 |
| 60 x 60 | 0.5 | liquid | 11.77 | 0.000 | 9.25 | 10.0 | 50.0 |
| 60 x 60 | 0.3 | slurry | 7.86 | 0.003 | 13.16 | 5.0 | 55.0 |
| 60 x 60 | 0.3 | liquid | 7.88 | 0.003 | 13.14 | 5.0 | 55.0 |
| 40 x 50 | 1 | slurry | 15.15 | 0.234 | 0.00 | 35.0 | 15.0 |
| 40 x 50 | 1 | liquid | 14.94 | 0.445 | 0.00 | 20.0 | 30.0 |
| 40 x 50 | 0.9 | slurry | 13.85 | 0.198 | 1.33 | 20.0 | 30.0 |
| 40 x 50 | 0.9 | liquid | 13.85 | 0.278 | 1.25 | 20.0 | 30.0 |
| 40 x 50 | 0.7 | slurry | 11.20 | 0.142 | 4.04 | 15.0 | 35.0 |
| 40 x 50 | 0.7 | liquid | 11.30 | 0.146 | 3.94 | 20.0 | 30.0 |
| 40 x 50 | 0.5 | slurry | 8.42 | 0.154 | 6.81 | 15.0 | 35.0 |
| 40 x 50 | 0.5 | liquid | 8.48 | 0.158 | 6.74 | 15.0 | 35.0 |
| 40 x 50 | 0.3 | slurry | 5.59 | 0.163 | 9.63 | 10.0 | 40.0 |
| 40 x 50 | 0.3 | liquid | 5.61 | 0.165 | 9.61 | 10.0 | 40.0 |

A lower limit moves void out of the riser *and* out of the cavity in the casting into every cell of the
metal. The cavity mostly gets smaller, though not steadily: 0.234 cm3 at a limit of 1, 0.142 at 0.7 and 0.163 at 0.3
for the riser of 40 x 50 mm (slurry). In
the 95 runs of the sweep below with more than 0.1 % of void, a median of 0.55 of it is left (0.20 to 0.88).
That is not a better casting. The sum is the same, and the late void is in the casting too, so a verdict
that looks at the cavity alone mostly gets *milder* with a lower limit. It has to be shown with the late void.

**Grid.** Quarter models of the same cube:

| riser, mm | voxel, mm | variant | casting, s | riser, s | void in riser | void in casting | sink | depth at 1 cm2 |
|---|---|---|---|---|---|---|---|---|
| 70 x 80 | 5.00 | highest, slurry | 378 | 465 | 28.91 | 0.000 | 10.0 | 10.0 |
| 70 x 80 | 5.00 | highest, liquid only | 378 | 465 | 28.91 | 0.000 | 15.0 | 20.0 |
| 70 x 80 | 2.50 | highest, slurry | 365 | 451 | 28.69 | 0.000 | 10.0 | 10.0 |
| 70 x 80 | 2.50 | highest, liquid only | 365 | 451 | 28.69 | 0.000 | 17.5 | 20.0 |
| 60 x 60 | 5.00 | highest, slurry | 342 | 357 | 21.02 | 0.000 | 10.0 | 10.0 |
| 60 x 60 | 5.00 | highest, liquid only | 342 | 357 | 21.02 | 0.000 | 15.0 | 20.0 |
| 60 x 60 | 2.50 | highest, slurry | 329 | 345 | 21.02 | 0.000 | 12.5 | 10.0 |
| 60 x 60 | 2.50 | highest, liquid only | 329 | 345 | 21.02 | 0.000 | 17.5 | 20.0 |
| 40 x 50 | 5.00 | highest, slurry | 277 | 244 | 15.16 | 0.226 | 35.0 | 15.0 |
| 40 x 50 | 5.00 | highest, liquid only | 277 | 244 | 14.94 | 0.447 | 20.0 | 45.0 |
| 40 x 50 | 2.50 | highest, slurry | 263 | 234 | 15.21 | 0.178 | 50.0 | 17.5 |
| 40 x 50 | 2.50 | highest, liquid only | 263 | 234 | 15.01 | 0.379 | 22.5 | 45.0 |
| 70 x 80 | 1.67 | highest, slurry | 363 | 453 | 28.81 | 0.000 | 10.0 | 10.0 |
| 70 x 80 | 1.67 | highest, liquid only | 363 | 453 | 28.81 | 0.000 | 16.7 | 20.0 |
| 60 x 60 | 1.67 | highest, slurry | 328 | 346 | 21.13 | 0.000 | 11.7 | 10.0 |
| 60 x 60 | 1.67 | highest, liquid only | 328 | 346 | 21.13 | 0.000 | 16.7 | 20.0 |
| 40 x 50 | 1.67 | highest, slurry | 258 | 226 | 15.01 | 0.218 | 50.0 | 16.7 |
| 40 x 50 | 1.67 | highest, liquid only | 258 | 226 | 14.77 | 0.463 | 23.3 | 46.7 |

- The void in the casting is zero at every grid when the riser is large enough. For the riser that is
  too small it moves between 0.18 and 0.23 cm3 (slurry) and 0.38 and 0.46 cm3 (liquid only) without a
  clear order: an uncertainty of about a quarter of the value.
- The *sink* does not settle (35, 50, 50 mm). The depth at 1 cm2 does (15, 17.5, 16.7 mm).
- The times still change by 3 to 4 % from 5 mm to 1.67 mm, and by 7 % for the riser of 40 x 50 mm, those of
  riser and casting together.

**Step.** The balance need not follow every step of the run. Void in the casting:

| riser, mm | steps of the run per balance | highest, slurry, cm3 | highest, liquid only, cm3 |
|---|---|---|---|
| 60 x 60 | 1 | 0.000 | 0.000 |
| 60 x 60 | 4 | 0.000 | 0.000 |
| 60 x 60 | 8 | 0.000 | 0.000 |
| 60 x 60 | 32 | 0.000 | 0.000 |
| 40 x 50 | 1 | 0.234 | 0.447 |
| 40 x 50 | 4 | 0.234 | 0.445 |
| 40 x 50 | 8 | 0.226 | 0.447 |
| 40 x 50 | 32 | 0.178 | 0.475 |
| 30 x 30 | 1 | 1.068 | 2.324 |
| 30 x 30 | 4 | 1.059 | 2.334 |
| 30 x 30 | 8 | 1.042 | 2.349 |
| 30 x 30 | 32 | 1.008 | 2.444 |

Every fourth step costs less than 1 %, every eighth up to 4 %, every 32nd up to a quarter.

## Sixty invented castings against the present rules

Blocks, plates, blocks on a plate, steps and pairs of bosses with random sizes, each with a scan of
five or so riser sizes, half of them with an open top and half with sand on top
(`feeding_study.py sweep`). The riser that "just suffices" is the smallest from which on no larger one
leaves more void in the casting than allowed.

![Void against the modulus ratio](../images/feeding-sweep.png)

60 castings, 301 runs, largest loss of metal 3e-13.

Riser modulus over casting modulus of the smallest riser that suffices.

| void allowed | variant | block | block on plate | plate | step | two bosses |
|---|---|---|---|---|---|---|
| 1 % | bookkeeping | 0.78 (0.64 to 1.06) | 0.73 (0.63 to 0.87) | 0.79 (0.61 to 0.98) | 0.79 (0.71 to 0.93) | 0.76 (0.63 to 0.86) |
| 1 % | highest, slurry | 0.78 (0.64 to 1.06) | 0.73 (0.63 to 0.87) | 0.79 (0.61 to 0.98) | 0.83 (0.71 to 0.96) | 0.78 (0.63 to 0.86) |
| 1 % | highest, liquid only | 0.92 (0.71 to 1.06) | 0.85 (0.63 to 1.02) | 0.93 (0.77 to 1.07) | 0.88 (0.71 to 1.11) | 0.85 (0.75 to 1.11) |
| 1 % | highest, slurry, limit 0.7 | 0.69 (0.58 to 0.83) | 0.66 (0.58 to 0.81) | 0.76 (0.61 to 0.98) | 0.72 (0.58 to 0.91) | 0.75 (0.57 to 0.85) |
| 0.1 % | bookkeeping | 1.06 (0.95 to 1.42) | 1.06 (0.85 to 1.16) | 1.03 (0.96 to 1.30) | 1.11 (0.90 to 1.24) | 1.09 (0.95 to 1.30), 2 never |
| 0.1 % | highest, slurry | 1.06 (0.95 to 1.42) | 1.06 (0.85 to 1.16) | 1.03 (0.96 to 1.30) | 1.11 (0.90 to 1.24) | 1.09 (0.95 to 1.30), 2 never |
| 0.1 % | highest, liquid only | 1.16 (0.96 to 1.42) | 1.06 (0.94 to 1.16) | 1.03 (0.96 to 1.30) | 1.11 (0.98 to 1.24) | 1.12 (1.01 to 1.30), 2 never |
| 0.1 % | highest, slurry, limit 0.7 | 0.96 (0.83 to 1.28) | 1.03 (0.85 to 1.16) | 1.01 (0.82 to 1.19) | 0.99 (0.82 to 1.21) | 1.02 (0.79 to 1.14), 2 never |
| 0.01 % | bookkeeping | 1.21 (0.96 to 1.42) | 1.22 (1.03 to 1.46) | 1.17 (1.01 to 1.30) | 1.23 (1.07 to 1.52) | 1.26 (1.03 to 1.39), 5 never |
| 0.01 % | highest, slurry | 1.21 (0.96 to 1.42) | 1.22 (1.03 to 1.46) | 1.17 (1.01 to 1.30) | 1.23 (1.07 to 1.52) | 1.26 (1.03 to 1.39), 5 never |
| 0.01 % | highest, liquid only | 1.21 (1.10 to 1.42) | 1.22 (1.03 to 1.46) | 1.24 (1.02 to 1.38) | 1.24 (1.08 to 1.52) | 1.26 (1.03 to 1.39), 5 never |
| 0.01 % | highest, slurry, limit 0.7 | 1.18 (0.96 to 1.42) | 1.22 (1.03 to 1.46) | 1.17 (1.01 to 1.30) | 1.21 (1.07 to 1.52) | 1.22 (1.03 to 1.58), 4 never |

Share of the riser that is void at that size (0.1 % allowed).

| variant | block | block on plate | plate | step | two bosses |
|---|---|---|---|---|---|
| bookkeeping | 0.14 (0.11 to 0.24) | 0.18 (0.12 to 0.25) | 0.25 (0.18 to 0.38) | 0.15 (0.11 to 0.18) | 0.18 (0.15 to 0.28) |
| highest, slurry | 0.14 (0.11 to 0.24) | 0.18 (0.12 to 0.25) | 0.25 (0.18 to 0.38) | 0.15 (0.11 to 0.18) | 0.18 (0.15 to 0.28) |
| highest, liquid only | 0.13 (0.11 to 0.15) | 0.18 (0.12 to 0.25) | 0.25 (0.18 to 0.38) | 0.14 (0.11 to 0.18) | 0.18 (0.15 to 0.23) |
| highest, slurry, limit 0.7 | 0.14 (0.09 to 0.18) | 0.14 (0.12 to 0.18) | 0.23 (0.14 to 0.46) | 0.13 (0.09 to 0.24) | 0.17 (0.13 to 0.23) |

Every run judged by the rules (modulus margin, volume with an efficiency of 0.3, both fictitious) and by the model (highest, slurry; at most 0.1 % void in the casting).

| margin | casting | both enough | both too small | rules enough, model not | model enough, rules not | of these: modulus | volume only |
|---|---|---|---|---|---|---|---|
| 1 | block | 37 | 17 | 1 | 5 | 5 | 0 |
| 1 | block on plate | 43 | 18 | 0 | 2 | 2 | 0 |
| 1 | plate | 39 | 18 | 0 | 4 | 1 | 3 |
| 1 | step | 39 | 18 | 0 | 2 | 2 | 0 |
| 1 | two bosses | 34 | 17 | 6 | 1 | 1 | 0 |
| 1.2 | block | 30 | 18 | 0 | 12 | 12 | 0 |
| 1.2 | block on plate | 31 | 18 | 0 | 14 | 14 | 0 |
| 1.2 | plate | 33 | 18 | 0 | 10 | 10 | 0 |
| 1.2 | step | 30 | 18 | 0 | 11 | 11 | 0 |
| 1.2 | two bosses | 26 | 19 | 4 | 9 | 9 | 0 |

Runs in which the rules are content (margin 1.2) and the model is not:

- casting 3 (two bosses), modulus ratio 1.48, void 0.23 %, casting solid 175 s, riser 185 s
- casting 3 (two bosses), modulus ratio 1.85, void 0.23 %, casting solid 198 s, riser 276 s
- casting 38 (two bosses), modulus ratio 1.40, void 0.13 %, casting solid 238 s, riser 265 s
- casting 38 (two bosses), modulus ratio 1.68, void 0.13 %, casting solid 262 s, riser 342 s

What the numbers say:

1. **The scan is coarse.** From one riser to the next smaller one the ratio falls by 0.26 (median), so
   every "smallest" ratio is up to one step too high. The differences between the kinds of casting and
   between open and covered tops are smaller than a step and are not resolved.
2. **The allowed void sets the margin.** With 0.1 % of void allowed the riser needs about 1.06 times
   the modulus of the casting, with 0.01 % about 1.2 times. The present margin is an input without a
   source. The model does not replace it; it turns it into a question that can be answered: how much
   void is acceptable, and where. The scan starts near a ratio of 0.6, so the values in the rows for 1 % are
   upper bounds.
3. **For a casting without necks the freezing times decide.** The void in the casting against the
   ratio of the solidification times of riser and casting, without the pairs of bosses:

   | riser time / casting time | runs | void in the casting, % (least, median, most) |
   |---|---|---|
   | below 0.8 | 58 | 0.19, 0.58, 3.05 |
   | 0.8 to 0.9 | 20 | 0.04, 0.12, 0.20 |
   | 0.9 to 0.95 | 16 | 0.02, 0.04, 0.06 |
   | 0.95 to 1 | 23 | 0.000, 0.001, 0.012 |
   | above 1 | 126 | 0.0000, 0.0000, 0.0001 |

   Those times are in every run today. The mass balance adds the volume, the place and the depth.
4. **The modulus is a rough stand-in for the time.** The ratio that suffices for 0.1 % runs from 0.85
   to 1.42. The kind of casting explains little of it. An open riser without heat loss needs
   1.13 (median), one covered with sand 1.03, but that is less than a step of the scan. In 121 of the 301 runs
   the riser is wider than the block under it, and its modulus leaves out the overhanging bottom face, so
   there it is a little too high.
5. **Rules content, model not: at a margin of 1.2 only the pairs of bosses.** In castings 3 and 38 the wall between the
   bosses closes, and no riser size on the first boss helps the second. The modulus and volume rules
   cannot see that; the Heuvers check is there for it and was not part of this comparison. At a margin of 1
   one block joins them (ratio 1.06, void 0.15 %, riser solid at 0.85 of the time of the casting).
6. **Model content, rules not:** between 9 and 14 runs of each kind at a margin of 1.2, all because of
   the modulus rule. Of these 56 runs 11 are rejected at a margin of 1 too; the others only by the
   margin. That is what a margin is for. It covers what the model leaves out: a pipe that loses
   heat, flow resistance, and the grid.
7. **The efficiency of 0.3 rarely decides.** At the smallest sufficient size the pipe takes 14 to 25 %
   of the riser (median by kind), most for plates, up to 38 %. The volume rule alone rejected a riser three
   times, always on a plate, where the riser is small against the volume that it feeds.

## How large must the riser be when a thick block carries thin walls?

An open decision of partner A is whether the riser is measured against the modulus of the whole **zone** or
that of the **thick part** (#2209, #2527). Sixteen castings on which the two differ, with risers of rising
size, square, 1.5 times as high as wide, their top open without heat loss (`feeding_study.py decision`).
"Block" is the volume of the thick part over its surface without the faces where a wall joins it, "zone"
takes the walls too; on the bars it ends in the middle of the bar. The last two shapes come from the study
of thick parts (the step is 35 mm here instead of 36). Voxels are 2.5 mm, for the bars and the stepped plate
5 mm. All castings have their exact volume in cells, except the round boss (0.7 % off).

Riser modulus in mm (over that of the zone; over that of the block).

| casting, mm | M zone, mm | M block, mm | solid together | slurry, 0.1 % | slurry, 0.01 % | liquid only, 0.01 % |
|---|---|---|---|---|---|---|
| block 40 on plate 120 x 120 x 10 | 5.0 | 8.0 | 9.2 (1.84; 1.15) | 7.5 (1.50; 0.94) | 8.8 (1.75; 1.09) | 8.8 (1.75; 1.09) |
| block 40 on plate 200 x 200 x 20 | 8.4 | 10.0 | 13.6 (1.62; 1.36) | 10.0 (1.19; 1.00) | 13.8 (1.64; 1.38) | 13.8 (1.64; 1.38) |
| block 40 at the crossing of walls of 20, 40 long | 6.7 | 10.0 | 9.3 (1.40; 0.93) | 7.5 (1.12; 0.75) | 8.8 (1.31; 0.88) | 8.8 (1.31; 0.88) |
| two blocks 40 on a bar of 20 x 20 x 40, a riser on each | 6.7 | 7.0 | 8.1 (1.21; 1.16) | 7.5 (1.12; 1.08) | 7.5 (1.12; 1.08) | 10.0 (1.50; 1.44) |
| two blocks 40 on a bar of 20 x 20 x 200, one riser | 6.0 | 7.0 | 8.0 (1.32; 1.14) | none (best 0.47 %) | none (best 0.47 %) | none (best 0.47 %) |
| block 40 on plate 200 x 200 x 10 | 4.8 | 8.0 | 9.8 (2.03; 1.23) | 7.5 (1.55; 0.94) | 8.8 (1.81; 1.09) | 8.8 (1.81; 1.09) |
| block 40 at the crossing of walls of 10, 40 long | 5.0 | 8.0 | 7.8 (1.57; 0.98) | 6.2 (1.25; 0.78) | 7.5 (1.50; 0.94) | 7.5 (1.50; 0.94) |
| block 40 at the crossing of walls of 20, 80 long | 6.7 | 10.0 | 9.9 (1.49; 0.99) | 7.5 (1.12; 0.75) | 8.8 (1.31; 0.88) | 10.0 (1.50; 1.00) |
| two blocks 40 on a bar of 20 x 20 x 100, one riser | 6.4 | 7.0 | 8.0 (1.25; 1.14) | none (best 0.59 %) | none (best 0.59 %) | none (best 0.59 %) |
| two blocks 40 on a bar of 20 x 20 x 200, a riser on each | 6.0 | 7.0 | 8.0 (1.32; 1.14) | 7.5 (1.24; 1.08) | 7.5 (1.24; 1.08) | 7.5 (1.24; 1.08) |
| block 40 on plate 120 x 120 x 20 | 7.7 | 10.0 | 12.1 (1.57; 1.21) | 10.0 (1.30; 1.00) | 12.5 (1.62; 1.25) | 12.5 (1.62; 1.25) |
| block 40 at the crossing of walls of 10, 80 long | 4.6 | 8.0 | 8.1 (1.76; 1.02) | 6.2 (1.35; 0.78) | 7.5 (1.62; 0.94) | 7.5 (1.62; 0.94) |
| two blocks 40 on a bar of 20 x 20 x 40, one riser | 6.7 | 7.0 | 8.1 (1.21; 1.16) | none (best 0.56 %) | none (best 0.56 %) | none (best 0.56 %) |
| two blocks 40 on a bar of 20 x 20 x 100, a riser on each | 6.4 | 7.0 | 8.0 (1.25; 1.14) | 7.5 (1.18; 1.08) | 7.5 (1.18; 1.08) | 7.5 (1.18; 1.08) |
| round boss 44 x 40 on a disk 140 x 10 | 5.1 | 8.5 | 9.3 (1.83; 1.10) | 7.5 (1.48; 0.89) | 8.8 (1.72; 1.03) | 8.8 (1.72; 1.03) |
| stepped plate 10, 20, 35 | 7.2 | 9.0 | 10.2 (1.41; 1.13) | 10.0 (1.39; 1.11) | 10.0 (1.39; 1.11) | 10.0 (1.39; 1.11) |

The first riser of the scan with 1.2 times the modulus of the zone or of the block.

| casting, mm | 1.2 times | riser, mm | riser time / casting time | void in casting |
|---|---|---|---|---|
| block 40 on plate 120 x 120 x 10 | zone | 6.2 | 0.78 | 0.141 to 0.264 % |
| block 40 on plate 120 x 120 x 10 | block | 10.0 | 1.02 | 0.000 to 0.000 % |
| block 40 on plate 200 x 200 x 20 | zone | 11.2 | 0.83 | 0.041 to 0.066 % |
| block 40 on plate 200 x 200 x 20 | block | 12.5 | 0.90 | 0.019 to 0.029 % |
| block 40 at the crossing of walls of 20, 40 long | zone | 8.8 | 0.99 | 0.001 to 0.003 % |
| block 40 at the crossing of walls of 20, 40 long | block | 12.5 | 1.19 | 0.000 to 0.000 % |
| two blocks 40 on a bar of 20 x 20 x 40, a riser on each | zone | 10.0 | 1.08 | 0.000 to 0.000 % |
| two blocks 40 on a bar of 20 x 20 x 40, a riser on each | block | 10.0 | 1.08 | 0.000 to 0.000 % |
| two blocks 40 on a bar of 20 x 20 x 200, one riser | zone | 7.5 | 0.98 | 0.475 to 0.477 % |
| two blocks 40 on a bar of 20 x 20 x 200, one riser | block | 10.0 | 1.09 | 0.474 to 0.474 % |
| block 40 on plate 200 x 200 x 10 | zone | 6.2 | 0.76 | 0.611 to 1.582 % |
| block 40 on plate 200 x 200 x 10 | block | 10.0 | 1.01 | 0.000 to 0.000 % |
| block 40 at the crossing of walls of 10, 40 long | zone | 6.2 | 0.89 | 0.065 to 0.154 % |
| block 40 at the crossing of walls of 10, 40 long | block | 10.0 | 1.13 | 0.000 to 0.000 % |
| block 40 at the crossing of walls of 20, 80 long | zone | 8.8 | 0.97 | 0.005 to 0.012 % |
| block 40 at the crossing of walls of 20, 80 long | block | 12.5 | 1.11 | 0.000 to 0.000 % |
| two blocks 40 on a bar of 20 x 20 x 100, one riser | zone | 10.0 | 1.09 | 0.586 to 0.586 % |
| two blocks 40 on a bar of 20 x 20 x 100, one riser | block | 10.0 | 1.09 | 0.586 to 0.586 % |
| two blocks 40 on a bar of 20 x 20 x 200, a riser on each | zone | 7.5 | 0.98 | 0.002 to 0.008 % |
| two blocks 40 on a bar of 20 x 20 x 200, a riser on each | block | 10.0 | 1.09 | 0.000 to 0.000 % |
| block 40 on plate 120 x 120 x 20 | zone | 10.0 | 0.88 | 0.056 to 0.102 % |
| block 40 on plate 120 x 120 x 20 | block | 12.5 | 1.03 | 0.000 to 0.001 % |
| block 40 at the crossing of walls of 10, 80 long | zone | 6.2 | 0.87 | 0.051 to 0.132 % |
| block 40 at the crossing of walls of 10, 80 long | block | 10.0 | 1.10 | 0.000 to 0.000 % |
| two blocks 40 on a bar of 20 x 20 x 40, one riser | zone | 10.0 | 1.08 | 0.586 to 0.586 % |
| two blocks 40 on a bar of 20 x 20 x 40, one riser | block | 10.0 | 1.08 | 0.586 to 0.586 % |
| two blocks 40 on a bar of 20 x 20 x 100, a riser on each | zone | 10.0 | 1.09 | 0.000 to 0.000 % |
| two blocks 40 on a bar of 20 x 20 x 100, a riser on each | block | 10.0 | 1.09 | 0.000 to 0.000 % |
| round boss 44 x 40 on a disk 140 x 10 | zone | 6.2 | 0.78 | 0.138 to 0.260 % |
| round boss 44 x 40 on a disk 140 x 10 | block | 11.2 | 1.18 | 0.000 to 0.000 % |
| stepped plate 10, 20, 35 | zone | 10.0 | 0.99 | 0.000 to 0.001 % |
| stepped plate 10, 20, 35 | block | 12.5 | 1.07 | 0.000 to 0.000 % |

*Solid together* is the riser modulus at which riser and casting are solid at the same time, between two sizes
of the scan. It does not depend on an allowed void. The columns with a void give a size of the scan (steps of
1.2 mm at 2.5 mm voxels, 2.5 mm at 5 mm), so they are up to one step too high. The share is that of the whole
casting, so a large plate makes 0.1 % generous: look at 0.01 %.

What it says about the decision, for these shapes and fictitious values:

1. **The thick part sets the size.** Riser and casting are solid together at 0.93 to 1.36 times the modulus of the
   block, but at 1.21 to 2.03 times that of the zone. With walls of 10 mm the zone is furthest off: 1.57 to
   2.03 times.
2. **A margin of 1.2 on the zone is too little.** Leaving out the three castings with one riser for two blocks,
   the riser is solid before the casting in 11 of 13, down to 0.76 of its time, with up to 0.6 % (slurry)
   or 1.6 % (liquid only) of void. In 3 of the 11 it is late by so little that the void stays below 0.01 %. And
   that is with the riser rounded *up* to the next size of the scan. At exactly 1.2 it would be late in all 13
   (the smallest ratio needed is 1.21).
3. **A margin of 1.2 on the block holds in 10 of 13**, and in 12 with the riser rounded up to the next size.
   Just missed are the plate of 200 x 200 x 10 (needs 1.23) and that of 120 x 120 x 20 (1.21). The real exception is the block on the large plate of 20 mm
   (0.90 of the time, 0.02 to 0.03 % void): a wall half as thick as the block, long in both directions,
   keeps it warm. There the riser needs 1.36 times the block. Part of that is the riser itself: at 54 mm it is wider than the
   block, and its modulus leaves out the overhanging bottom face. With that face it is 1.26 times the block
   and 1.50 times the zone (and 1.15 instead of 1.21 for the plate of 120 x 120 x 20). So the block modulus is the better reference
   and not a safe one: it takes the junction as neither cooling nor heating.
4. **At a crossing the walls cool.** Blocks at a crossing need only 0.93 to 1.02 times the modulus of the block.
   There a margin of 1.2 on the block is more than enough.
5. **One riser does not feed two blocks through a bar of 20 x 20 mm**, at any size and length tried: 0.5 to 0.6 %
   of void stays in the far block. No modulus shows this; the regions of the run do. With a riser on each,
   riser and casting are solid together at 1.14 to 1.16 times the block.

The model has no feeding distance and no resistance, and the riser top loses no heat. Both make these sizes
too *small*. They compare the two moduli with each other; they are not a rule for a riser.

## What the engineer would see

For the cube with the riser of 60 x 60 mm and for the one with 40 x 50 mm (fictitious values):

| | 60 x 60 mm | 40 x 50 mm |
|---|---|---|
| Riser solid after the casting | +14 s | **-33 s** |
| Sink of the riser (depth at 1 cm2) | 10 to 20 mm of 60 mm | 15 to 45 mm of 50 mm |
| Left above the casting | 40 to 50 mm | 5 to 35 mm |
| Void in the riser | 21.0 cm3 | 14.9 to 15.2 cm3 |
| Void in the casting | none | 0.23 to 0.45 cm3 (0.11 to 0.21 %), below the riser |

The two ends of a range are "slurry" and "liquid only": a model that does not know which one holds
should show both. The result would also need the marked cells in the 3D view, one entry for each
region that was cut off (when, where, how much void), and always the sentence that feeding distance
and centerline porosity are not covered.

"Left above the casting" is not a promise of sound metal. With "liquid only" cells that are less than
half empty can reach far below the sink. In one of the attacks on the prototype the void went 60 mm
down while the sink was 10 mm.

## How it could enter the program

A proposal in steps. Each is useful alone, and none changes a result that exists.

1. **Only the times** (no new input). For each riser: how long before or after the last casting cell of
   its zone it is solid. Above a ratio of 1 the model found at most 0.009 % of void in a casting without a neck.
   Both times are in every run already.
   **Done since the study:** `compare_risers_with_casting` (#2815) gives the order and the difference, and
   #2970 prints a line for a riser that is solid before the casting. Both compare with the whole casting,
   not with a zone. They do not show a riser that runs empty: see the [summary](feeding-summary.md).
   **Between steps 1 and 2:** `run_solidification` can follow the regions of liquid metal (#2816), but
   `mrf solidify` does not show them. A list of those that were cut off from every riser needs no new input.
2. **Volume and place** as an observer in `mrf-solid`, next to `LiquidRegions`: the ledger with both
   bounds (slurry, liquid only), per riser and per region. It needs `solidification_shrinkage` of the
   alloy and returns nothing, with a warning, when the file has none or the riser is higher or lower
   than a boss that shares its region (the variants then disagree on the place).
3. **The sinking level inside the solver**, only if risers without a cover are to be judged. This
   changes temperatures, so it needs its own ADR and validation. Until then step 2 warns about a riser
   whose pipe would lose heat.
4. **Feeding distance** stays a separate rule with its own source, and the Niyama value stays the hint
   for centerline porosity. The mass balance replaces neither.

Before step 2 the prototype would have to be rewritten, not moved: it keeps no result per region, and
"liquid only" treats metal that melts again coarsely (below).

## Inputs and sources that are needed

| Input | State | Effect here |
|---|---|---|
| Shrinkage on solidification | `solidification_shrinkage` exists in the material files, with its definition | All volumes are proportional to it |
| Contraction of the liquid | no property; TODO(source) | 0.5 of the 5.5 % here; more with more superheat |
| Split over the solid fraction | no property; TODO(source) | Moves void between early (pipe) and late (in place) |
| Solid fraction where crystals stop moving with the liquid (coherency) | no property; TODO(source) | Decides between slurry and liquid only: 0.23 or 0.45 cm3 |
| Solid fraction where flow stops | `critical_liquid_fraction` exists, with `feeding_mode` | At 0.7 about a quarter of the void lies in every cell and cannot be fed; the cavity shrinks to about half |
| Heat loss of the pipe and of the riser top | TODO(source) | Riser up to 12 % faster with the fictitious 100 W/(m2 K) |
| Air pressure on the riser, skin of a boss | no model | Decides the place of the cavity in a boss above the riser |
| Void that may be accepted | a quality requirement, not a property | Sets the margin: 1.06 or 1.2 |
| Modulus margin, feed efficiency | inputs of the present rules, without a source here | See the sweep |

## Known weak points of the prototype

An agent that did not write the prototype attacked it with a naive model of its own. In 2000 random
cases without remelting for "slurry" and as many for "liquid only", every cell agreed to 1e-9. It found
five faults, which are corrected and tested: metal that froze and melted again stayed closed to
feeding; two risers in separate pools were measured from the higher top; void in the gating was counted
as casting; a depth was reported where there is no pipe; and inputs without physical meaning were
accepted. No cell of a real run ever melted again, and the tables above did not change. What remains:

- In "liquid only" a drained cell does not melt again, and metal that remelts can overfill a cell. This
  matters only with remelting.
- The bookkeeping variant books any volume on a riser, however small it is.
- The coupled run takes a cell out only when it is empty, so a cell that is half empty keeps all its
  heat. It refuses "liquid only", where no cell runs empty, and a top that loses heat with a pipe that
  does not: both gave plausible but misleading numbers.
- Fewer balances than steps of the run usually hide a little void (table of the steps). The sweep and the
  grid table use every eighth step.

A second agent repeated the hand calculations, the derivation and, with a ledger of its own, the
risers of 60 x 60, 40 x 50 and 30 x 30 mm, the bosses, the dumbbell and four runs of the sweep, all with the
same result to the digits shown. A third agent built four of the thick-block castings (seven runs, slurry and liquid only) and recomputed the
claims from the data. It also checked the heat balance of the coupled run in every step, and repeated the riser of
60 x 60 mm with an explicit solver of its own: 351.7 s against 351.8 s with the insulated pipe, 334.8 s
against 334.9 s with the loss. All numbers agreed; the two agents corrected about twenty sentences of earlier
drafts. **Not repeated by anybody:** "riser first" on real runs, the other two coupled risers, the grid table,
the depths, and the other twelve thick-block castings. Apart from that one riser the solver of the program was
used as given, so an error in it would be in both.

## Decisions for partner A

1. **Is feeding to be computed from the run at all?** Options: only the times (step 1), times and
   volumes (step 2), or neither.
2. **One variant or two bounds?** Showing "slurry" and "liquid only" side by side is honest but gives a
   range. One of them needs a coherency fraction with a source.
3. **A boss above the riser:** give no place (the proposal above), take "highest" (it puts the void in
   the casting, the cautious side), or model the pressure.
4. **How much void is acceptable, and is it given in volume, in share, or as "none above the riser
   neck"?** Without this number the model cannot say "large enough".
5. **The reference modulus of the riser**, zone or thick part: see the section on thick blocks.
6. **Risers without a cover:** refuse, warn, or couple the level to the heat (step 3).
7. **New material properties:** contraction of the liquid, split, coherency; each needs a source.
