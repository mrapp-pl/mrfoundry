# List of risers

This page explains the panel "Risers": how to keep a list of the risers of a casting in the window,
save it to a file, and use it in other parts of the program.

Read this first:

- **The program does not check whether a riser of this list feeds the casting.** You enter every size, take it
  from the [riser proposals](#let-the-program-propose-risers) of the program, or open a file of
  [`mrf propose-risers -o`](../cli.md#mrf-propose-risers) with sizes and places it proposes. Whether a riser
  touches the casting or overlaps another one is
  checked only where this page says so.
- **The list is not stored in the project.** Save it to a file of its own.
- **The list changes no result by itself.** What you can use it for, and how, is described in the sections
  below.

Terms follow the [glossary](../GLOSSARY.md).

## Enter a riser

**Analysis > Risers** opens the panel "Risers" on the right, as a tab beside the "Casting model" panel.
It needs an opened model. In a narrow window the "Workflow steps" panel is closed to make room for the
3D view; the **View** menu shows it again.

"Add a riser" adds one riser with these fields. Lengths are in mm.

| Field | What to enter |
| --- | --- |
| "Id" | A name that no other riser of the list has: lowercase letters without accents, digits and underscores, starting with a letter. A new riser gets a free one, such as `riser_1`, which you can change. |
| "Kind" | "open" for a riser that reaches the top of the mold, "blind" for one that is closed inside the mold. |
| "Body diameter (mm)", "Body height (mm)" | The size of the cylindrical body. |
| "Neck diameter (mm)", "Neck height (mm)" | The size of a cylindrical neck between the casting and the body. Fill both, or leave both empty for a riser without a neck. |
| "Base point on the casting (mm)" | The center of the base of the neck, or of the body without a neck, in the coordinates of the model. |
| "Axis from the casting into the riser" | The direction of the riser axis. Its length does not matter. |

The size fields, the kind and the base point of a new riser are empty. What is missing or wrong is named
below the fields, the labels of these fields are bold, and a line at the top of the panel says which
risers are concerned. "Delete" removes a riser.

A comma and a dot are both the decimal separator. A number such as `1,200` is 1.2, and a note below the
field says so.

### The axis

The axis of a new riser is the mold top of the project, and a note below it says so. Without a mold top
the axis is empty. When you choose another mold top later, the axis does not change; the note then names
both directions, so that you can check the axis.

The length of the vector does not matter, but it cannot be zero. When you leave the three fields, or press
Enter in one of them, the panel shows the same direction with length 1: `1`, `0`, `1` becomes
`0.707106781186547`, `0`, `0.707106781186547`. The file holds this unit vector.

## Let the program propose risers

The panel "Riser proposals" proposes cylindrical risers for the feeding zones of the casting, with the zones
each one feeds and its size by the modulus method. It gives the same results as
[`mrf propose-risers`](../cli.md#mrf-propose-risers), where the method is described.

1. Analyze the model and use **Analysis > Find hot spots**
   ([Hot spots and feeding zones](hot-spots-and-feeding-zones.md)).
2. **Analysis > Propose risers** opens the panel, as a tab beside the panel "Feeding zones".
3. Fill in the fields. **No value has a default, and the program suggests none:** each depends on your alloy,
   riser type and foundry practice. What is missing or wrong is named below its field.
   For the places of the risers, the project also needs a mold top: choose it in the menu **Orientation**.
4. Press "Propose risers".
5. Choose the rows of the risers you want (Ctrl+click for more than one) and press "Take into the list".

| Field | What to enter |
| --- | --- |
| "Margin of the riser over the zone" | The safety margin; 1 means no margin. |
| "The margin multiplies" | "the modulus" or "the solidification time". |
| "Exponent of Chvorinov's rule" | Only for a margin on the solidification time; otherwise the field is not there. |
| "Height of the riser over its diameter" | The height divided by the diameter. |
| "Cooling end faces of the riser" | The end faces that give off heat. The bottom of a riser that stands on the casting with its whole base does not; the ring around a neck does. |
| "Feed efficiency" | The largest fraction of the riser volume that the shrinkage cavity may take up. |
| "Volumetric shrinkage" | The shrinkage of the alloy on solidification, as a fraction: 0.05, not 5. |
| "Source keys, separated by commas" | The BibTeX keys of the source of the value beside it. Without one the value is used, and a warning names it. |

The table has a row for every proposed riser. Choosing a row highlights its zone in the 3D view.

- **Size decided by:** the modulus of the thickest zone it feeds, or the feed volume when the riser had to be
  enlarged to hold enough metal.
- **Notes:** the warnings of this riser, or why it has no size, and [its place](#the-place-of-a-proposed-riser).
  A riser without a size cannot be taken.
- **In the list:** whether this riser is in the panel "Risers" already. It is not added twice. After you
  delete it there, you can take it again. In a list opened from a file, a riser with the same diameter and
  height counts as this one. "with another size" means that you took a riser of another size for the same
  hot spot before: taking this one too gives two risers there.

Below the table are the zones that no riser feeds, with the reason, and the warnings about the values and the
feeding routes. The warnings about the zones themselves are in the panel "Feeding zones".

**The feeding distance is not checked,** because the program has no data with a source for it: a zone that is
listed as fed can be too far from its riser.

A riser that you take gets a free id, the diameter and the height. When it has a place, it also gets the base
point and the axis of that place, so it already stands on the casting; otherwise the base point stays empty, and
you place the riser with the mouse, as [the next section](#risers-in-the-3d-view) describes. With a mold top,
the message in the status bar says how many have no place. **The kind and the neck stay empty:** the program does not know them.
Until you choose the kind, the 3D view shows only a mark at the base point.

Nothing in the list is replaced or moved. A riser that is in the list already stays where it is, also when the
program now has a place for it: to get that place, delete the riser there and take it again.

The proposals belong to the zones, the values and the mold top they were calculated from. When one of them changes, or you
show another analysis or model, the proposals are removed and a note says so; risers that you took stay in the
list. The values stay in the panel until you close the program, also for another casting: check them then.
Neither the values nor the proposals are stored in the project.

No riser is sized from an analysis of another model, of the model in another size or of an older or newer
method. The panel then gives the reason; except after a newer version of the program, a new analysis helps.

### The place of a proposed riser

With a mold top, the notes of each riser say where it stands: how far the axis is beside the hot spot of its
zone, and how far the base is above or below it. The riser stands upright, along the direction of the mold top,
with its whole base on a flat face of the zone and nothing of the casting above it. Of all such places the
program takes the one closest to the hot spot. That is its own choice, not a rule from the literature.

Without a mold top the risers are proposed without places, and a sentence below the table says so.

A riser can have no place. The notes then give the reason:

- **No flat face:** the zone has no flat face that points to the mold top with free space above it.
- **The base is too wide** for these faces. The note gives the largest diameter that fits.
- **On a neck:** with "bottom" or "top and bottom" as the cooling end faces the riser stands on a neck, whose
  size is not known.

Two more notes need your attention before you take a riser:

- **It overlaps another riser.** Two risers that overlap cannot be built together: move one of them.
- **It ends below the highest point of the casting.** An open riser reaches the top of the mold, so this one
  cannot be open as it is: make it higher, or choose "blind".

**Look at every place before you use it:**

- **The metal between the base and the hot spot is not checked.** When no closer face has room, the base can
  stand on a thin arm of the zone, which freezes before the hot spot.
- **A riser can touch a wall of the casting beside it,** although its size counts the whole side as cooling.
- **A curved or inclined face gives no place,** although you can fit a riser to it by hand.

The places are those of [`mrf propose-risers`](../cli.md#mrf-propose-risers), where their accuracy is described.

![Panel Riser proposals with two risers, the first one taken into the panel Risers](../images/riser-proposals.png)

## Risers in the 3D view

The 3D view shows the risers of the list with the numbers of the panel, and follows every change of the
fields:

- A riser without a missing or wrong value is drawn with its body and neck.
- Any other riser gets only a mark at its base point, if it has one.
- The selected riser is red, the others are blue. In the panel, the heading of the selected riser is
  highlighted.
- A base point far away from the casting is not shown, and a riser many times larger than the casting
  gets only the mark. Both are usually typing errors.

You can type the base point, or place the riser with the mouse:

1. Press "Place in the 3D view" below the base point of the riser. This selects the riser.
2. **Place:** click on the casting. The click sets the base point of the selected riser; another click
   moves it there. A click beside the casting changes nothing. The axis stays as it is: turn it in the
   fields if the riser stands on a side of the casting.
3. **Move:** drag a riser over the casting. The three coordinates in the panel follow. Beside the casting
   the riser stays at the last place on it.
4. **Choose another riser:** click it in the 3D view, or press its button in the panel. The next click on
   the casting is then for that one.
5. Press Esc, or the button again, to end the placing. The risers stay. After Esc in the 3D view, the
   keyboard focus is on the button again if you can see the panel.

You can still turn the view while you place risers: drag anywhere but on a riser. Where the casting hides
the base point of a riser, a drag on that riser turns the view too.

A riser that was placed or moved counts as an unsaved change. The program does not
check whether the riser touches the casting along its whole base.

What else ends the placing:

- **You delete the selected riser, or open another list.** Deleting another riser does not end it. The
  Delete key deletes no riser: use "Delete" in the panel.
- **You open another model or project, or create a new project.** The list is emptied, and its risers go
  from the 3D view. If the file cannot be opened, only the placing ends, and the risers stay.
- **You close the panel.** The risers stay in the 3D view.
- **You start to place ingates or a thermocouple.** Only one kind can be placed at a time. A click on a
  riser then places the ingate or the thermocouple on the casting behind it, where the riser can hide it: turn the view first.

Placing and moving need the mouse. With the keyboard, type the coordinates in the panel.

## Save and open the list

"Save..." writes the list to a JSON file, "Open..." shows the list of such a file instead of the present
one. The panel shows the name of the file and "Unsaved changes" while the file does not hold what the
panel shows.

- **Only a complete list is saved.** If a value is missing or wrong, nothing is written, and the message
  names the riser and the field. A list without a riser is not saved either.
- The file is a JSON list with one record for each riser. Its lengths are in **meters**, not in mm.
- A riser in a file can also have a sleeve and sources. The panel shows them, keeps them and writes them
  back, but you cannot change them there.
- A file with an error is not opened, and the list in the panel stays as it is. The dialog gives the
  reason in English, with the number of the riser and the name of the value in the file. If two risers of
  a file have the same id, the file is opened, and you can correct the id in the panel.
- The list never replaces the open project or a file whose name ends in `.mrcast`.

The program asks about unsaved risers before they are lost: when you close the window, open another
project or model, or open another list. If the list cannot be saved as it is, only Discard and Cancel are
offered. Another project or model empties the list, because the base points belong to the casting.

If another program changed the file that the panel shows, "Save..." asks in the dialog "Replace file"
before it replaces those changes. "Choose another file..." opens the save dialog again, and Cancel writes
nothing.

## Take the risers into a simulation

A simulation of the solidification gets the risers only when you say so, with the button "Take the risers of
the list" in the form of its inputs. The app then checks that every riser touches the casting and that no two
of them overlap. [Taking the risers of the list](solidification.md#taking-the-risers-of-the-list) explains it.

## Use the volumes in the gating calculation

The yield of the [gating calculation](gating.md) counts the metal of the risers. In the section "Risers" of
the panel "Gating inputs", "Fill in from the panel Risers" takes the volume of every riser of this list, so
that you do not have to type it. Every riser must be complete.

The volume is that of the body and the neck, both full cylinders. The metal is counted as if the riser were
full, and an overlap with the casting is not taken off. The volumes do not follow the list: after a change
that gives other volumes, a note in the panel "Gating inputs" says so, and they stay until you press the
button again. [The riser volumes](gating.md#the-riser-volumes) has the details.

## Export the parts list

**Analysis > Export parts list...** writes one page, HTML or a draft PDF, for the people who make the pattern. It
lists the risers of this panel and the [parts of the gating system](gating-parts.md), each with its sizes, its
position and its volume. The page is in English, also when the program is in Polish.

- **The sizes are those of the model:** without an allowance for shrinkage or machining, and without any draft
  that you did not enter. The page says so at the top.
- **Positions** are x, y and z in mm from the origin of the casting model. The page names the model file and, if
  the project has a mold top, the direction that is up in the mold.
- **Each volume is that of the part alone.** The page has no sum, because parts can overlap each other or reach
  into the casting, and a sum would count that metal twice.
- **Every riser and every part must be complete.** Otherwise nothing is written, and the message names what is not.
- **The page shows what the panels hold when you export,** saved to a file or not, with the date and the version
  of the program. A later change does not change the page.

The suggested name is the name of the project plus `-parts.html`. The entry is disabled without a project and
while both panels are empty; its tool tip says which. It never replaces a project, or the file of the risers, of
the gating system or of the gating inputs. If the solid of a gating part cannot be built, the page gives the
reason in place of its volume.

![The page with two risers and the four kinds of gating parts](../images/parts-list.png)

*All values in the picture are invented.*

## Export the casting with its risers

**File > Export STEP...** writes the casting and the risers of the panel to one STEP file. The list need
not be saved first, and nothing is stored in the project. When the panel "Gating system" holds parts, another
question offers both, and the file can hold more solids: see
[Parts of the gating system](gating-parts.md#export-the-parts-as-step). Otherwise:

1. When the list holds risers, the app asks whether to export the casting "With risers" or "Without
   risers". Cancel writes nothing.
2. Choose the file. The suggested name is the name of the project plus `-with-risers`, for example
   `part-with-risers.step`. The file type sets the STEP schema, as for the
   [casting alone](getting-started.md#8-export-the-casting-as-a-step-file).
3. The status bar says how many risers are in the file, for example "STEP file written:
   part-with-risers.step (risers: 2, fused with the casting)".

The file holds one solid: every riser is fused with the casting. If you change the list while the file is
being written, the file still gets the risers from the moment you chose the export.

**A project without a solid**, for example from an STL file, gives a file with the risers alone, each as a
solid of its own. The app says why before it asks for the file, whose suggested name ends in `-risers`.
For such a project the menu entry needs at least one complete riser in the list, or a complete part of a
[gating system](gating-parts.md).

Nothing is written, and an existing file stays as it was, when:

- a riser has a missing or wrong value: the message gives its number in the panel;
- a riser does not touch the casting: the message gives its id. It must touch the casting itself, not only
  another riser, and with a face: a line or a point is not enough;
- the casting has several separate solids, so it cannot become one solid with the risers;
- two risers overlap: the message gives both ids. Risers that only touch each other do not overlap;
- the disk is full, or another program holds the file.

![The question of File > Export STEP for a casting with two risers](../images/export-step-risers.png)

From a terminal, [`mrf risers`](../cli.md#mrf-risers) writes the same file from the saved list:
`mrf risers part.mrcast risers.json -o part-with-risers.step`, with `--risers-only` for a project without
a solid. A project can also hold solids that are not the casting, for example the risers that `mrf risers`
stores without `-o`. The app never fuses risers with those; for the command, `--solid` chooses the casting.
