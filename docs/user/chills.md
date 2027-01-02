# Chills

This page explains the panel "Chills": how to enter chills as blocks and cylinders in the window, place them on
the casting with the mouse, and save them to a file.

Read this first:

- **The program proposes no chill.** Every size and the material are yours to enter, and an empty field stays
  empty.
- **The chills are not stored in the project.** Save them to a file of their own.
- **The panel does not check the contact.** A chill must touch the casting and must not reach into it. The panel
  only says what it knows about the [surface at the place](#curved-surfaces) that you clicked.
- **The simulation of the solidification takes the chills only when you press a button there:** see
  [Use the chills in the simulation](#use-the-chills-in-the-simulation).

Terms follow the [glossary](../GLOSSARY.md).

![Panel Chills with a block on an inclined face and a cylinder on a flat one](../images/chills-panel.png)

*All values in the picture are invented.*

## Enter the chills

**Analysis > Chills** opens the panel "Chills" on the right, as a tab beside the "Casting model" panel. It needs
an opened model.

"Add a block" and "Add a cylinder" add a chill, and "Delete" removes one. Each chill has a number, which also
stands beside it in the 3D view. Lengths are in mm and angles in degrees. Points are in the coordinates of the
model.

| Field | What to enter |
| --- | --- |
| "Name" | A name that no other chill has. A new chill has one, such as `chill_1`, which you can change. |
| "Material ID" | The ID of the material in the foundry profile, as in the inputs of a simulation. The panel does not check whether the profile has it. |
| "Length (mm)", "Width (mm)" of a block | The two sides of the contact face, which is the flat face toward the metal. |
| "Thickness (mm)" of a block | The size out of the metal. |
| "Diameter (mm)" of a cylinder | The diameter of the contact face. |
| "Length (mm)" of a cylinder | The size out of the metal. |
| "Turn on the surface (degrees)" of a block | How far the block is turned on the surface; see [Turn a block](#turn-a-block). |
| "Middle of the contact face (mm)" | The point of the casting on which the middle of the contact face stands. |
| "Direction out of the metal" | The direction across the contact face, away from the metal. Its length does not matter. |

What is missing or wrong is named below the fields, and a line at the top of the panel says which chills are
concerned. A comma and a dot are both the decimal separator. A number such as `1,200` is 1.2, and a note below the
field says so.

## Place the chills with the mouse

You can type the point and the direction, or set both with one click:

1. Press "Place in the 3D view" in the chill. Its heading is highlighted, and the chill gets another color.
2. **Click on the casting.** The contact face stands on that point, along the surface, and the thickness of a block
   or the length of a cylinder points out of the metal. Another click moves the chill there.
3. **Drag a chill** to move it over the surface. It turns with the surface. Beside the casting it stays at the last
   place on it. A click on another chill chooses that one.
4. Press Esc, or the button again, to end the placing.

A click never fills in a size. You can place a chill before you enter its sizes: until then a mark shows its point.
A drag that starts anywhere else turns the view, and so does one from a chill whose contact face the casting
hides.

The placing also ends when you delete the chill, close the panel, open another model or project, or start to
place something else. A chill that was placed with the mouse counts as an unsaved change, like a typed one.

### Turn a block

At 0 degrees the length of a block runs along the x axis of the model, as that axis lies in the contact face. On a
face that looks along the x axis (within 10 degrees) it runs along the y axis instead. A positive angle turns the
block counterclockwise, seen from outside the casting. The turn stays when you move the block.

### Curved surfaces

The contact face is flat. On a curved surface it leaves a gap or reaches into the metal. The program does not refuse
such a place. After a click or a drag it says: "The surface of the casting is not flat under the whole contact
face: it bends at a distance of \<distance> mm from the middle. ..."

**No such message does not mean that the contact is good.** The program looks only at the triangle of the model that
you clicked, and at the triangles beside it. It does not see a bend farther away or a sharp edge that the chill
reaches over, and it says nothing about a point that you typed or opened from a file. Of a long block it
compares only the circle of the smaller side around the middle.

## See the chills in the 3D view

Every complete chill is drawn at once and follows the numbers of the panel. Chills are purple, and the one that
is being placed is magenta. They stay in the 3D view when you close the panel. A chill that reaches farther from the
center of the casting than 20 times the diagonal of the casting is not drawn, and the panel says so; it is still
saved.

## Use the chills in the simulation

In the form of the input file of a [solidification simulation](solidification.md), "Take the chills" makes a model
file of each chill and puts the chills into the inputs, each with its material. Only complete chills are taken. A
chill that does not touch the casting and two chills that overlap are refused.
[Taking the chills](solidification.md#taking-the-chills) explains it.

## Save and open the chills

"Save..." writes the chills to a JSON file, "Open..." shows the chills of such a file instead of the present ones.
The panel shows the name of the file and "Unsaved changes" while the file does not hold what the panel shows.

- **Only complete chills are saved.** If a value is missing or wrong, nothing is written, and the message names the
  chill and the field.
- In the file the lengths are in **meters** and the turn is in **radians**. The file has a version number.
- A damaged file and a file of a newer version of the program are not opened, and the chills in the panel stay as
  they are. The dialog gives the reason in English. A file with an impossible size, such as a thickness of 0, is
  opened, and you can correct the size in the panel.
- The chills never replace the open project or a file whose name ends in `.mrcast`.

The program asks about unsaved chills before they are lost: when you close the window, open another project or model,
or open another file. If the chills cannot be saved as they are, only Discard and Cancel are offered. Another project
or model empties the panel, because the places belong to the casting. Closing the panel only hides it.

If another program changed the file that the panel shows, "Save..." asks in the dialog "Replace file" before it
replaces those changes.
