# Order of filling, preview (approximate)

`mrf fill` shows in which order a casting fills, and which places fill last. You give the project, the ingates and the volume flow. **The result is approximate.** It helps to compare gate positions and to find places that fill late. It is not a filling simulation, and it has not been compared with measured castings. A second, slow method calculates the flow of the metal: see [The calculated flow](#the-calculated-flow). The rest of this page is about the preview.

Read this first:

- **It gives an order, not a filling time or a speed.** All times are the metal poured so far over the flow you entered. Twice the flow gives half of every time and the same order.
- **The metal has no inertia.** It does not jet, splash or shoot over a floor. Friction, trapped air, and the heat the metal loses are missing too: a thin wall always fills, and so does a pocket without a vent.
- **Nothing is stored in the project.**

Most castings take a few seconds. A casting with very many small pits or pores, such as a rough scanned surface or a foam, can take a minute or more on a fine grid; a larger `--spacing-mm` helps.

Terms follow the [glossary](../GLOSSARY.md).

## What the program assumes

The metal lies in pools with level surfaces. It falls straight down to the first floor or pool and raises the level there. When a pool is full up to its rim, the metal runs over the rim into the next one. Where it can leave over several edges it divides equally along them; that is a simple rule of ours, a real stream need not do so.

In a casting where all metal forms one pool, the order is simply from the bottom to the top. The preview says more where chambers are joined only above a rim.

## Run it

You need a project with a casting model and a mold top. In the Windows installation, first [make PowerShell find `mrf`](getting-started.md#call-mrf-in-powershell-on-windows).

```text
mrf import part.stl -o part.mrcast --unit mm
mrf set-mold part.mrcast --top +z
mrf fill part.mrcast --flow-cm3-per-s 72 --ingate-mm 0 6 0 --ingate-area-cm2 1.44 --gravity-m-per-s2 9.81 --spacing-mm 3 -o fill.vti
```

- `--flow-cm3-per-s`: the flow of all ingates together. If it changes during the pour, give the largest.
- `--ingate-mm X Y Z`: the **lowest** point where the ingate meets the casting, in the coordinates of the model. From a higher point the metal falls to the floor first, and you get a warning about falling metal that only comes from your point. The metal enters at the voxel of the casting nearest to this point; check the distance in the output. Repeat the option for every ingate.
- `--ingate-area-cm2`: the area of each ingate, in the same order. The flow is divided in proportion to the areas, or equally if you give none.
- `--gravity-m-per-s2`: used only to check whether the ingates are too fast for this preview.
- `--spacing-mm`: the size of the voxels. Without it the program chooses one from the thinnest wall.
- `-o fill.vti`: the fill time of every voxel, for the free program ParaView (paraview.org).
- `--results fill.h5`: a file with the whole result, to keep it or to read it with another program. [Its format](../filling-results-format.md) is documented.

The mold top must lie along the x, y or z axis of the model.

## Read the result

This is the output of that command for a part of two chambers, each 48 mm wide and joined only above a rim 60 mm high. The flow is invented.

```text
result: order of filling, preview (approximate)
model: level_pools v1, not compared with measured castings; no inertia, no friction, no air
stored: nothing is stored in the project
grid: 38 x 6 x 34 voxels
spacing: 3 x 3 x 3 mm
ingate 1: (1.5, 4.5, 1.5) mm, 2.598 mm from the given point, 100.0 % of the flow
last to fill: 1 place(s) with the last 10.1 % of the metal
  1: (52.5, 4.5, 94.5) mm, 11.7 cm3, reached after 98.3 % of the metal
warnings: 1
warning: metal falls or runs down by up to 60 mm from the point of an ingate or from a rim; the preview lets it arrive at once and without splashing
fill times: fill.vti
```

A **last place** is a connected region that fills with about the last 10 % of the metal. This 10 % is only a choice for the display. The program counts whole voxel layers, so the output says how much metal it really is; on a coarse grid it can be much more, and a small place can be missing. If the places matter to you, repeat the run with smaller voxels. The position is where the region fills last, and the percentage says how much metal is poured when the level stands at the middle of its last voxel.

## See it as an animation in ParaView

1. Open `fill.vti` and click **Apply**.
2. Add the filter **Threshold** on `poured_share`, from 0 to 1. This hides everything that is not metal.
3. Lower the upper limit to 0.5 to see the casting when half of the metal is poured. Move it from 0 to 1 to play the filling.

`fill_time_s` holds the same order in seconds, for the flow you entered.

## What the warnings mean

| Warning | What it means | What to do |
| --- | --- | --- |
| the flow is divided between ingates | The real split depends on speed and losses, which the preview does not have. | Do not rely on where the metal of two ingates meets. Try other areas and see what stays the same. |
| metal falls or runs down | Metal comes down by more than one voxel, from the point of an ingate or from a rim. In reality it splashes and takes in air. A smaller fall gives no warning, so a coarse grid can hide one. | Check that you gave the lowest point of the ingate. Then treat the order near that place as unknown. |
| the casting is flat | Its height is less than two thirds of its width. Metal can shoot over the floor, reach the far end first and come back. | Do not use the order for such a casting. |
| the ingates are fast | S = u²/(2 g H) is above 0.2, where u is the speed in the ingate, g the gravitational acceleration and H the height of the casting. The metal jets. | Do not use the order, or check a larger ingate area or a smaller flow. |
| not checked whether the ingates are too fast | The area of an ingate or the gravitational acceleration is missing. | Give both. |
| no metal reaches a part | It is not joined to an ingate on the voxel grid. | Give it an ingate, or use a smaller `--spacing-mm` if a thin wall leads to it. |
| metal found no room | An ingate went on after everything joined to it was full. | Check the areas and the positions of the ingates. |

**The limits 0.2 and two thirds are our own.** They come from a study in which we compared this method with two flow solvers on a few simple shapes, coarse grids and invented values. They are not from the literature. How far the fill times were from those of the flow solvers, on average, for upright castings with one ingate and S below 0.2:

- metal in one pool, where the order is just that of height: 2 to 7 % of the pour from the main solver;
- two chambers joined above a rim, as in the example: 6 to 9 % from the main solver and 8 to 13 % from the second one. Sorting by height alone was 14 to 17 % from the main solver.

A casting without any warning can still fill differently in reality.

## The calculated flow

`--method flow` calculates how the metal moves: with inertia, jets and waves. It takes minutes to hours instead of seconds. **It is approximate too, and it has not been compared with a casting, a water model or an experiment.** Read these limits first; the program prints them with every result:

- **Do not trust a time to fill through a sprue or a thin channel.** The walls have no friction and the metal has no viscosity.
- Air is missing. Empty space behaves as if every place had a perfect vent, and enclosed air is not shown.
- Metal that fills a space up to a closed top can hang there and does not drain as it should.
- The metal does not cool and does not freeze, so a thin wall always fills.

```text
mrf fill part.mrcast --method flow --flow-direction=+x --flow-cm3-per-s 72 --ingate-mm 0 6 0 --ingate-area-cm2 1.44 --gravity-m-per-s2 9.81 --spacing-mm 3 -o flow.vti --results flow.h5
```

What is different from the preview:

- `--flow-direction` is the direction in which the metal enters, along an axis of the model and the same for all ingates. Write it with `=`, because a direction such as `-x` looks like an option otherwise.
- `--ingate-area-cm2` and `--gravity-m-per-s2` are needed. The metal enters through whole voxel faces with one speed: the flow over the area of all these faces. An ingate therefore needs a flat surface of its size on the voxel grid, across the direction and within two voxels of its point; if there is none, the program stops with an error. The ingate is made of the voxels nearest to its point, so it is a half disc above the point (a disc if the metal enters from above or below), also when the real one is wide and flat. Two ingates close to each other can overlap that way, which is an error too. A fine grid gives the area more exactly, but on a sloped or curved wall it can leave no flat surface that is large enough; then use a coarser one.
- `--ingate-mm` is the lowest point of the ingate, as above, or its middle if the metal enters from above or below.
- The voxels are cubes and are not fitted to the model, so the casting can come out larger or smaller than it is: with 5 mm voxels, a plate of 12 mm is only 10 mm thick. There is a warning when the volume of the casting or the area of an ingate is off by more than 10 %. That limit is a choice of ours.
- Before it starts, the program says how large the grid is. On a terminal it then shows how much metal is poured. **Ctrl+C** stops it, and nothing is written.

Halving the voxel size takes about 16 times as long, so start with a coarse grid. The files have the same form as those of the preview. A voxel counts as filled when it is first more than half full, and stays so in the file even if the metal leaves it again. So where the metal jets, the picture shows more metal than was poured: by up to 23 % of the casting in the example below. The program looks at the metal 200 times during the pour, so a short splash can be missed. The last places go by the time at which a voxel fills for good.

This is the output for the part above:

```text
calculating the flow on 38 x 6 x 34 voxels of 3 mm, 4288 of them metal; this can take minutes to hours (Ctrl+C stops it)
result: calculated filling (approximate)
model: free_surface_flow v1, not compared with measured castings; no friction at the walls, no air, no freezing: a time to fill through a sprue or a thin channel cannot be trusted
stored: nothing is stored in the project
grid: 38 x 6 x 34 voxels
spacing: 3 x 3 x 3 mm
ingate 1: (1.5, 4.5, 1.5) mm, 2.598 mm from the given point, 100.0 % of the flow
last to fill: 2 place(s) with the last 13.7 % of the metal
  1: (91.5, 1.5, 73.5) mm, 15.6 cm3, reached after 99.8 % of the metal
  2: (85.5, 7.5, 94.5) mm, 0.27 cm3, reached after 90.9 % of the metal
warnings: 5
```

The five warnings are the limits above. "Metal found no room" can come in addition, with the same meaning as in the table above. The method is described in [the theory of the filling solver](../theory/filling-solver.md).
