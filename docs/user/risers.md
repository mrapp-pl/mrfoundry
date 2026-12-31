# List of risers

This page explains the panel "Risers": how to keep a list of the risers of a casting in the window,
save it to a file, and use it in other parts of the program.

Read this first:

- **The program does not size the risers of this list.** Every size is yours to enter, and it does not
  check whether a riser feeds the casting. Whether a riser touches the casting or overlaps another one is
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

## Use the volumes in the gating calculation

The yield of the [gating calculation](gating.md) counts the metal of the risers. In the section "Risers" of
the panel "Gating inputs", "Fill in from the panel Risers" takes the volume of every riser of this list, so
that you do not have to type it. Every riser must be complete.

The volume is that of the body and the neck, both full cylinders. The metal is counted as if the riser were
full, and an overlap with the casting is not taken off. The volumes do not follow the list: after a change
that gives other volumes, a note in the panel "Gating inputs" says so, and they stay until you press the
button again. [The riser volumes](gating.md#the-riser-volumes) has the details.

## Export the casting with its risers

**File > Export STEP...** writes the casting and the risers of the panel to one STEP file. The list need
not be saved first, and nothing is stored in the project.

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
For such a project the menu entry needs at least one complete riser in the list.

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
