# Order of filling, preview (approximate)

`mrf fill` shows in which order a casting fills, and which places fill last. You give the project, the ingates and the volume flow. **The result is approximate.** It helps to compare gate positions and to find places that fill late. It is not a filling simulation, and it has not been compared with measured castings.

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
