# Is the riser large enough? A study of feeding from a solidification run

**Status: a study on a branch. No result of mrFOUNDRY uses it.** The solver of `packages/mrf-solid`
(ADR 0014) gives temperatures, solidification times and isolated liquid regions. It knows no
shrinkage. This page derives the simplest model that adds it, says what the model leaves out, and
measures a prototype. Which model the program gets, if any, is a decision of partner A.

**All materials, shrinkages and limits on this page are fictitious.** They have the size of steel
and sand so that the effects have a realistic size, and none may be used for a casting. The metal
shrinks by 5 % on solidification and by 1e-4 per kelvin above the liquidus (TODO(source) for both),
in all by 5.475 % from the pouring temperature.

```
uv run python tools/feeding_study.py box risers pipe bosses split height limit length
uv run python tools/feeding_study.py grid sinking feed-heat
uv run pytest tools/tests/test_feeding_prototype.py
```

## The result in short

@@SHORT@@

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
end the mass is right. The heat is right up to the superheat that the feed metal lost in the riser,
at most `(1 - d_pour)` of the superheat of the cell.

**In the riser.** The cells that run empty keep their metal in the thermal run. That mass is counted
twice: here and in the casting. Its heat keeps the riser warm. This is the error on the unsafe side.

**How large the first error is at most.** The other extreme is a casting that never gets the mass
and heat of the feed metal. Then every cell has `d_pour` of its mass and heat. The truth lies between
the two, as long as the feed metal arrives no hotter than it was poured. While sand sets the pace, the
heat that a surface gives off grows with the square root of time (TODO(source): Chvorinov's rule), so
the time goes with the square of the heat per surface. That bounds the change of a time by about
`1 - d_pour ** 2`, which is 11 % here. Measured (`feed-heat`):

@@FEEDHEAT@@

The times are 8 % shorter, but those of riser and casting shorten together: their **ratio changes by
less than 1 %**, and the verdict on the riser rests on the ratio.

**Where this bound does not hold: a neck.** All the metal for the part behind it passes through the
neck, and the solver knows nothing of its heat. The superheat it brings, over the latent heat of the
neck, is up to

```text
(1 - d_pour) * V_behind * c_p * (T_feed - T_liquidus) / (L * V_neck)
```

It grows with the volume behind the neck and has no limit. With the values here, feed metal at the
pouring temperature (50 K of superheat) and a neck of 1 % of the volume behind it, it is
0.05475 * 850 * 50 / (0.01 * 250000) = 0.93: as much as freezing the neck gives off. So a real neck
can stay open longer than the run says. The model closes necks too early, which is the safe side.

**How large the second error is.** `tools/feeding_coupled.py` takes cells that ran empty out of the
conduction problem. That removes exactly the mass that was counted twice.

@@SINKING@@

With an insulated pipe the riser freezes up to 4 % earlier, because the metal that left had no
cooling surface but its ring. If the wall of the pipe loses heat, here with a fictitious
100 W/(m2 K) towards 300 K, it freezes up to 12 % earlier, and the riser that just sufficed no longer
does. **So the sinking level matters less through its lower height than through the surface it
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

@@PIPE@@

The pipe agrees with the formula, but its **tip has no depth of its own**: the depth grows with the
logarithm of the number of cells, without end. Every depth on this page is therefore either that of
the lowest cell that is at least half empty (called *sink*, it depends on the grid), or the depth at
which the pipe has a cross section of 1 cm2, which settles.

**Cube of 60 mm with a cylinder riser** (open top without heat loss, voxels of 5 mm, volumes in cm3,
lengths in mm):

@@RISERS@@

![Sections](../images/feeding-sections.png)

*Void in the middle section. The line is the edge of the casting.*

- In each case the sum of the three volumes is the shrinkage calculated by hand.
- The bookkeeping gives the depth of a flat surface. The real pipe is deeper, because the walls freeze
  while the level sinks: 35 to 50 mm instead of 12 mm for the riser of 40 x 50 mm.
- A riser that freezes *first* does not fail suddenly. When the riser of 40 x 50 mm is solid, 33 s
  before the casting, little of the casting is still liquid, and 0.23 cm3 of void is left, 0.1 % of
  the cube.

**Two cubes of 50 mm on a wall, one riser.** The second boss has no riser. When the wall closes, what
is liquid in the boss at that moment has to shrink without feed: `beta * (1 - f)` summed over its
cells at the cutting time (from `LiquidRegions` and the solid fraction there):

@@BOSSES@@

**Split.** A closed dumbbell with unequal ends:

@@SPLIT@@

**A boss that is higher than the riser**, and here the variants disagree completely:

@@HEIGHT@@

![Bosses](../images/feeding-bosses.png)

"Highest" empties the boss, "riser first" keeps it full. Which one is right depends on the skin of the
boss and the pressure on the riser, and no run without pressures can tell. The place of the cavity is
certain only for a casting that lies below its riser.

**Feeding distance.** A bar of 20 x 20 mm with a riser at one end:

@@LENGTH@@

All zero. The model feeds a bar of 12 thicknesses to its end. It must never be shown as a check of the
feeding distance.

**Turned and mirrored grids:** the same void cell by cell to 1e-9 for a cyclic, a reversed and a
mirrored order of the axes (`test_a_turned_or_mirrored_casting_gets_the_same_void`). **Random freezing
and melting:** no metal lost, to 1e-12.

**The limit fraction of solid** (cube of 60 mm):

@@LIMIT@@

A lower limit moves void from the riser into every cell of the metal and hardly changes the void that
a larger riser could have prevented.

**Grid.** Quarter models of the same cube:

@@GRID@@

@@GRIDTEXT@@

@@REST@@
