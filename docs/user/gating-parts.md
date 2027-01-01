# Parts of the gating system

This page explains the panel "Gating system": how to enter a sprue, a runner, ingates and a filter in the
window, place them on the casting with the mouse, and save them to a file.

Read this first:

- **The program proposes no size.** Every size is yours to enter, and an empty field stays empty. The panel
  shows the areas of the [gating calculation](gating.md) beside the areas of your sizes, but gives no verdict
  and changes nothing.
- **The parts are not stored in the project.** Save them to a file of their own.
- **The panel only draws the parts.** It does not check whether they touch each other or the casting. The filter
  is a box: nothing is cut out of the runner around it.
- **They can be [exported as STEP](#export-the-parts-as-step).** The export checks the contacts.
- **A simulation of the solidification has them only when you ask for it,** with "Take the gating system" in the
  form of its inputs. The contacts are checked then, and the filter is left out: see
  [Taking the gating system](solidification.md#taking-the-gating-system).

Terms follow the [glossary](../GLOSSARY.md).

![Panel Gating system with the parts on a box, and the areas of a gating calculation](../images/gating-parts-panel.png)

*All values in the picture are invented.*

## Enter the parts

**Analysis > Gating system** opens the panel "Gating system" on the right, as a tab beside the "Casting model"
panel. It needs an opened model. In a narrow window the "Workflow steps" panel is closed to make room for the
3D view; the **View** menu shows it again.

"Add a sprue", "Add a runner", "Add an ingate" and "Add a filter" add a part with empty fields. There can be
one sprue, one runner and one filter, and any number of ingates. "Delete" removes a part; the ingates after a
deleted one get new numbers.

Lengths are in mm and angles in degrees. Points are in the coordinates of the model. What is missing or wrong
is named below the fields, the labels of these fields are bold, and a line at the top of the panel says which
parts are concerned.

A comma and a dot are both the decimal separator. A number such as `1,200` is 1.2, and a note below the field
says so.

### Sprue

A round sprue along a straight axis. Two equal diameters give a cylinder.

| Field | What to enter |
| --- | --- |
| "Diameter at the top (mm)", "Diameter at the bottom (mm)" | The two diameters. |
| "Height (mm)" | The distance from the bottom to the top along the axis. |
| "Center of the bottom (mm)" | The center of the lower end. |
| "Axis from the bottom to the top" | The direction of the axis. Its length does not matter. |

### Runner

A runner with the same section everywhere, along a line of straight pieces.

| Field | What to enter |
| --- | --- |
| "Width of the base (mm)", "Height (mm)" | The width of the wide side of the section and its height. |
| "Draft of each side (degrees)" | The angle between each side and the direction of the height: 0 for a rectangle, more for a trapezoid that gets narrower along the height. |
| "Point 1 of the line (mm)" and on | The line from one end to the other, at least two points. It runs **in the middle of the base** of the section, not in the middle of the runner. "Add a point to the line" adds one at the end. |
| "Direction of the height" | Where the height points, seen from the base. It must be perpendicular to every piece of the line. |

At a corner the pieces meet on the plane that halves the angle, so the outer side of a sharp corner reaches far
past its point.

### Ingate

A straight ingate from the runner to the casting. The section has the same fields as that of the runner.

| Field | What to enter |
| --- | --- |
| "Length inside the runner (mm)", "Length inside the casting (mm)" | How far the ingate goes past each of its two points. |
| "Point on the runner, middle of the base (mm)", "Point on the casting, middle of the base (mm)" | The two ends, both in the middle of the base of the section. |
| "Direction of the height" | Where the height points. Only its part perpendicular to the ingate counts. |

"Take the point of ingate 1 from Gating inputs" fills in the point on the casting with the point that the
ingate with the same number has in the panel "Gating inputs". The button is disabled while there is no such
point. Nothing is taken over without the click, and a later change there does not come over. In the gating
inputs the point only says where the metal enters; here it is the middle of the base, so check the height.

### Filter

| Field | What to enter |
| --- | --- |
| "Width of the face (mm)", "Height of the face (mm)" | The face that the metal enters. |
| "Thickness (mm)" | The size along the direction of the metal. |
| "Center of the box (mm)" | The center of the box, not of a face. |
| "Direction of the metal through the filter" | A direction perpendicular to the face. |
| "Direction of the face height" | Where the height of the face points. |

### Directions from the mold top

The axis of a new sprue and the direction of the height of the other parts are the mold top of the project, and
a note below them says so. Without a mold top they are empty. When you choose another mold top later, they do not
change; the note then names both directions, so that you can check them.

## See the parts in the 3D view

Every complete part is drawn at once and follows the numbers of the panel. The camera does not move;
**Orientation > Reset view** shows everything. A part with a missing or impossible value is not drawn, and its
fields say why. A part that reaches farther from the center of the casting than 20 times the diagonal of the
casting is not drawn either: the 3D view could not show both. The panel says so, and such a part is still saved.
A part that is not complete has [marks](#marks) at its points.

The parts stay in the 3D view when you close the panel. Points for the ingates and other points on the casting are
placed through them, as if they were not there.

## Place the parts with the mouse

You can type every point, or set it in the 3D view:

1. Press "Place in the 3D view" in the part. Its heading is highlighted, and the text below the button says what
   a click does now.
2. **Set a point:** click as the table below says. Another click moves the point there; for a runner it sets the
   next point.
3. **Move a point:** drag its red mark. The point stays on the same surface or in the same plane, and the numbers
   in the panel follow. Beside the surface it stays at the last place on it.
4. Press Esc, or the button again, to end the placing. The points stay. To place another part, press its button.

A click sets points only. Sizes and directions are yours to enter, before or after.

| Part | What a click sets |
| --- | --- |
| Ingate | On the casting: its point on the casting. On the drawn runner: its point on the runner. Both are the middle of the base of the section, so check the height. |
| Runner | The next point of its line, in the [plane for the clicks](#the-plane-for-the-clicks). The first clicks fill in the points without a value; then each click adds a point at the end. |
| Sprue | The center of its bottom: on the drawn runner, or beside it in the plane for the clicks. |
| Filter | The center of its box, with a click on the drawn runner. |

**The center of a filter** is not the place on the surface that you click. The program takes the section of the
runner at that place and puts the center in its middle: on the line of the runner, half the height of the runner
above the base. At a corner it takes the nearest point of the line. If the filter is to stand elsewhere, type its center.

An ingate and a filter need a runner that is drawn, that is, one with all its sizes. While you place a part, you
see through the parts, because many points lie inside them. Only the runner takes clicks; you click through the
other parts.

### The plane for the clicks

The points of a runner lie in one plane, perpendicular to the direction of its height. "Level of the plane for the
clicks, along the height (mm)" says where this plane is: the distance from the origin of the model along that
direction. With the mold top +z it is the z coordinate of the points. A sprue has the same field, along its axis.

- **Give the level** by typing it. Or leave the field empty and click on the casting: this first click takes the
  level of that place and sets no point. To take it from another place, empty the field and click again.
- **Without a level** a click sets no point of the runner, and the panel says so.
- **Another level does not move the points that are set.** Drag them into the new plane, or type them. While they
  lie in different planes, the panel says so.
- The level is not saved. When you open a file, or start to place a runner that has points but no level, the
  runner gets the level of its first point.
- The plane itself is not drawn. Where the casting hides it, or where you see it nearly from the side (less than
  5 degrees), a click does nothing: turn the view.

### Marks

A part with a missing or wrong value is not drawn, but each point that is set has a mark: a yellow one with the
number of the ingate, or of the point of the runner. So you can place a part before you know its sizes. The marks
of the part that is being placed are red, also when it is complete.

You can still turn the view while you place a part: drag anywhere but on a red mark. A mark that the casting hides
cannot be dragged. A click on a red mark sets nothing, also where you see the mark through the runner: click beside
it, or turn the view.

What else ends the placing:

- **You delete the part, or open another file.** Deleting another part does not end it. The Delete key deletes
  nothing: use "Delete" in the panel.
- **You open another model or project, or create a new project.**
- **You close the panel.** The parts and the marks stay in the 3D view.
- **You start to place ingates, a riser or a thermocouple.** Only one kind can be placed at a time.

A point that was set with the mouse counts as an unsaved change, like a typed one. Placing needs the mouse; with
the keyboard, type the coordinates.

![A complete runner that one sees through, the red marks of an ingate and its fields in the panel](../images/gating-parts-placing.png)

*All values in the picture are invented.*

## Compare the areas

Below the sizes the panel shows the area of the section that you entered: at the bottom of the sprue, of the
runner and of each ingate. If there is a current gating calculation, the line below it is the area from the panel
"Gating calculation", and the last line is the difference of the two numbers shown, entered sizes minus calculation.
The difference is a number, not a verdict.

- **Runner:** "Runner area of the calculation" is one number. The program does not split it between the arms of a
  runner: whether it is the area of one arm or of all arms together is not settled yet.
- **Ingates:** ingate 1 of this panel stands beside ingate 1 of the calculation, and so on. If you entered the
  areas in the panel "Gating inputs", the line says so instead of calling them calculated.
- **Not current:** when an input or the mold top has changed since, or the parting plane if the gate level is taken
  from it, the areas of the calculation disappear, and the panel says: "The gating calculation is outdated, so its areas are not shown.
  Calculate again."

## Export the parts as STEP

When the panel holds parts, **File > Export STEP...** first asks what the file should hold: "Gating system, each
part as a separate solid", and also the [risers](risers.md) if the panel "Risers" holds any. The file gets the
parts as they are in the panel when you choose the menu entry, saved or not. Nothing is stored in the project.

![Question before the export, with a riser and five parts on a block](../images/step-export-gating.png)

*All values in the picture are invented.*

- **Each part is a separate solid.** It is not fused with the casting or with another part. Where two solids
  overlap, such as an ingate inside the runner, both hold the common volume, so the sum of the volumes counts it
  twice. Join the solids in your CAD program if you need one body. Risers are fused with the casting, as without
  a gating system.
- **The filter is a separate box**, and nothing is cut out of the runner around it.
- **Every part must touch another part or the casting,** along a face or with a common volume, and the casting
  must touch a part. A riser that goes into the file counts as part of the casting. If something touches nothing,
  if a part is not complete or cannot be built, or if the casting consists of several solids, the message says
  so and names the parts, and no file is written.
- **A gap between two groups of parts is not refused.** For example, a sprue that touches only the filter, and a
  runner that touches only the ingates, are written, although no metal can flow from one group to the other. The
  message after the export then names the groups.
- **Without the solid of the casting,** as in a project from an STL file, the file holds the added parts alone.
  Then every part must touch another part of the gating system; a riser or the casting does not count, so a
  single part is refused. Whether the parts touch the casting is not checked, and the window says so.

## Export the parts list

**Analysis > Export parts list...** writes a page, HTML or a draft PDF, that lists these parts and the risers with
their sizes, positions and volumes, for the people who make the pattern. Every part must be complete. What a
position refers to, and what the sizes do not include, is described in
[Export the parts list](risers.md#export-the-parts-list).

Of a runner and an ingate the page gives the width of the base, the height and the draft, and the points in the
middle of the base. The volume of an ingate includes the lengths inside the runner and the casting. The volume of
a filter is that of the whole box.

## Save and open the parts

"Save..." writes the parts to a JSON file, "Open..." shows the parts of such a file instead of the present ones.
The panel shows the name of the file and "Unsaved changes" while the file does not hold what the panel shows.

- **Only complete parts are saved.** If a value is missing or wrong, nothing is written, and the message names the
  part and the field.
- In the file the lengths are in **meters** and the angles in **radians**, not in mm and degrees. The file has a
  version number.
- A damaged file and a file of a newer version of the program are not opened, and the parts in the panel stay as
  they are. The dialog gives the reason in English. A file with an impossible size, such as a height of 0, is
  opened, and you can correct the size in the panel.
- The parts never replace the open project or a file whose name ends in `.mrcast`.

The program asks about unsaved parts before they are lost: when you close the window, open another project or
model, or open another file. If the parts cannot be saved as they are, only Discard and Cancel are offered. Another
project or model empties the panel, because the points belong to the casting. Closing the panel only hides it.

If another program changed the file that the panel shows, "Save..." asks in the dialog "Replace file" before it
replaces those changes. "Choose another file..." opens the save dialog again, and Cancel writes nothing.
