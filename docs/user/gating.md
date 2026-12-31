# Gating calculation

This page explains how to calculate a gating system in the window: the panel for the inputs, the
ingates in the 3D view, the panel with the result, and the file that holds the inputs. The command
[`mrf gating`](../cli.md#mrf-gating) does the same calculation with the same file.

Read this first:

- **The model is not validated against measured pours.** It is a quasi-steady hydraulic
  calculation, not a filling simulation. [Limits of the model](#limits-of-the-model) lists what it
  leaves out.
- **The program has no default for any physical value.** Densities, the loss coefficient, the
  gravitational acceleration, the gating ratio, the velocity limit and the filter data are yours to
  enter, each with the key of its source. The program suggests none of its own; it
  can offer [those of your foundry profile](#values-of-the-foundry-profile). It does not judge whether
  a value is plausible.
- **Neither the inputs nor the result are stored in the project.** Save the inputs to a file of their
  own (see [Save the inputs to a file](#save-the-inputs-to-a-file)). The result is gone when you
  close the window; calculate it again from the file.

Terms follow the [glossary](../GLOSSARY.md).

## What you need

1. A project with a casting model whose surface is closed. A model opened without a project is not
   enough, because the mold top belongs to a project; **File > Save as...** makes a project from it.
   Use the model of the whole casting: a half cut at a plane of symmetry gives half the casting mass,
   and no warning says so.
2. The mold top, chosen in the **Orientation** menu. All levels are heights along this direction, in
   the coordinates of the model.
3. A parting plane, if the calculation is to take the gate level from it (see
   [The gate level](#the-gate-level)).

[Getting started](getting-started.md) shows how to set up all three.

## Enter the inputs

**Analysis > Gating inputs** opens the panel "Gating inputs" on the right, as a tab beside the
"Casting model" panel. In a narrow window the "Workflow steps" panel is closed to make room for the
3D view; the **View** menu shows it again.

Lengths are entered in mm, areas in cm² and volumes in cm³. The sections of the panel are:

| Section | What it holds |
| --- | --- |
| "Levels and mold" | The reference gate level, the metal level in the pouring basin and the kind of mold. |
| "Metal and gravity" | The densities of the liquid and of the solid metal, the gravitational acceleration and the mass of the gating system. |
| "Foundry profile" | Which foundry profile is loaded, the alloy and the masses its values are looked up for, and the choice of one of its mold types. See [Values of the foundry profile](#values-of-the-foundry-profile). |
| "Loss coefficient" | The loss coefficient μ, its validity range if its source states one, and the effective head it was determined with. |
| "Pour time" | One of three methods: "from the square root of the mass", "from the chart of the foundry" or "entered by the engineer". Only the fields of the chosen method are shown. |
| "Gating ratio" | The relative areas of the sprue bottom, of the runner and of all ingates in total, and the system type. |
| "Ingate velocity" | The velocity limit, and whether its source is verified for this alloy family. |
| "Ingates" | One point per ingate, and optionally its area and its fraction of the flow. |
| "Risers" | The volume of each riser, if there are any, typed or taken from the list of risers. See [The riser volumes](#the-riser-volumes). |
| "Filters" | The filter data, if the gating system has a filter. |

A value that is missing or wrong is named below its field, and a line of the panel counts them. A
value without a source key is accepted, but the calculation warns about it. The exception is a
velocity limit marked "verified": it needs the key of its source. A key that only stands for "no
source", such as `TODO`, `TBD`, `unknown` or `?`, counts as no key.

The loss coefficient belongs to the way the effective head was determined. This calculation takes
the effective head from the real shape of the casting, so it warns unless "Effective head that μ was
determined with" is "from the real shape".

### Values of the foundry profile

With a foundry profile (**File > Foundry profile**) the panel offers the values of the profile that fit
the alloy of the project and the inputs entered so far: loss coefficients, pour time coefficients and
charts, gating ratio presets, velocities and filters. They stand under "From the foundry profile" above
the fields that they fill. Choose one and press "Use this value"; nothing is filled in before that. The
button replaces what is in these fields, also a value that you typed.

- **Warnings.** The warnings of the profile for the value stand below the button, in English, and stay
  there while the value is in the fields and still offered. The calculation does not repeat them. They follow the inputs,
  so read them again when a mass has changed.
- **Mold type.** A profile can state a value for one of its mold types. "Mold type of the profile" lists
  the mold types that fit the "Mold" you entered, or all of them while you have entered none. Choose
  one to be offered its values too, and those that the profile states for its kind of mold. Where the
  profile has a value for the mold type and a more general one of the same parameter, only the one for
  the mold type is offered. A general value that is already in the fields stays there, but the panel
  then says that it is not offered and no longer shows its warnings.
- **What the mold type does not do.** The choice only selects which values are offered: it does not fill
  in "Mold", is not an input of the calculation and is not saved in the file. It is cleared when you
  change "Mold" to a kind that does not fit, or load a profile or a file with which it does not hold,
  and the panel says so. Another casting model clears it together with the inputs. The list is hidden
  when the profile has no mold type that fits.
- **Not offered.** The panel names values that need a mass that is not known yet, that belong to a mold
  type of the profile that is not chosen, that the calculation cannot take, or that the profile does
  not give in a usable way. For a missing mass it says which mass is missing and for which range the
  value holds. The casting mass needs a casting model with a reliable volume and the density of the
  solid metal; the gross poured mass also needs the mass of the gating system and the volume of every
  riser. For the other reasons, and when the profile cannot be asked at all, for example because it
  does not know the alloy, technical details for the author of the profile follow, in English and with
  the names used in the files of the profile.
- **Velocity limit.** A profile does not say which of its velocities is the limit for the ingates, so
  every parameter in m/s is listed. A value taken from the profile is marked "not verified".
- **Filters.** The profile gives the filter data. Enter the number of filters yourself.
- **Changes by hand.** When you change a number that came from the profile, its source key is removed,
  because the number is no longer that of the profile.
- **A changed profile.** The app reads the profile again when you open the panel with **Analysis > Gating
  inputs** or the **View** menu. If somebody changed the profile while the panel is open, choose **Analysis >
  Gating inputs** again to be offered the new values. [Foundry profile](../desktop-app.md#foundry-profile)
  lists every time at which it is read. Values that are already in the fields stay, with the source key
  of the revision they came from.

Without a profile the panel says so, and you enter every value yourself.

### The pour time

- **"from the square root of the mass"** multiplies the "Pour time coefficient (s/√kg)" by the square
  root of a mass in kg. "Mass the coefficient is stated for" says which mass: the "casting mass" alone,
  or the "gross poured mass", which adds the risers and the gating system.
- **"from the chart of the foundry"** reads the pour time from points that you enter, each with a mass
  and a time. A chart needs at least two points, and the mass must rise from each point to the next.
  "Mass the chart is stated for" is the same choice between the two masses.
- **"entered by the engineer"** takes the time you type into "Pour time (s)".

Take the mass from the source of the coefficient or of the chart. The other one gives another pour
time, and so other areas, and no warning says that the choice is wrong.

### The riser volumes

The risers are part of the poured mass, so their volumes change the yield. Type the volume of each one, or
take them from the [list of risers](risers.md): "Fill in from the panel Risers" puts one volume for each
riser of the panel "Risers" into the section "Risers", in the same order. Nothing is filled in before that.

- **How the volume is counted.** It is the volume of the body and of the neck, both as full cylinders. The
  metal is counted as if the riser were full: a shrinkage cavity or a riser that is not filled to its top is
  not taken off. Where the riser reaches into the casting, or into another riser, the metal of the overlap is
  counted twice.
- **Volumes that are there already** are replaced only after a question, also those that you typed.
- **An incomplete list** fills in nothing. If a riser has a missing or wrong value, a message gives its
  number. An empty list gives a message too.
- **When the list changes later,** the volumes stay as they are. If it now gives other volumes, a note says:
  "The volumes were taken from an earlier list: the panel Risers has changed since. They stay as they are
  until you fill them in again." A riser that is only moved or renamed keeps its volume, so there is no note.
  A new riser counts as a change once it is complete.
- **The note is not saved.** Filled in, the volumes are inputs like typed ones: the file of the gating inputs
  holds them, and you are asked about unsaved changes. The file does not say that they came from the list, so
  after loading it the program does not compare them with the list.

### The gating ratio and the system type

The three numbers of the ratio must agree with the "System type":

- "pressurized": the ingates in total have the smallest area. It must be smaller than that of the
  sprue bottom, but may be equal to that of the runner.
- "unpressurized": the sprue bottom has the smallest area, and the runner and the ingates in total are
  both larger than it.
- "naturally pressurized": the sprue bottom has the smallest area, but the others may be equal to it.

This is checked only when you calculate: a ratio that does not agree opens the dialog "Gating
calculation failed".

### Filters

Tick "The gating system has a filter" to show the fields. Besides the "Number of filters" the
calculation needs one of two criteria: "Filter capacity (kg/m², one criterion is enough)" or "Ratio of
the filter area to the choke area (one criterion is enough)". With both, the larger filter area counts.

With a filter the sprue bottom must be the choke, that is, the smallest area of the gating system. A
"pressurized" system with a filter is therefore calculated with a warning, unless you enter areas for
the ingates: then the warning depends on whether the entered areas make the ingates the smallest
element.

### The gate level

"Reference gate level (mm)" is the height from which the metal head is measured. There are two ways
to give it:

- **Type it.** The calculation then uses this height, and the parting plane does not matter.
- **Leave the field empty.** The calculation then takes the height of the parting plane of the
  project. The panel says so below the field: "Empty: the calculation takes the height of the parting
  plane of the project, \<level> mm. The file is saved without a gate level." When you move the
  parting plane, the gate level moves with it.

With an empty field and no parting plane the gate level is a missing value. Choosing another mold top
removes the parting plane, so set it again then. The panel with the result says which of the two
levels was used.

### The levels and the mold top

The reference gate level and the metal level are heights along the mold top, from the origin of the
model. The line above the two fields says where the casting lies along it: "The bottom of the casting
is at \<low> mm, its top at \<high> mm."

With another mold top the same numbers mean other heights in the casting. If a level is entered when
you change the mold top, "Calculate" therefore waits until you edit a level, or press "The levels are
right" to confirm both. The program never changes a level by itself.

The input file names the mold top that its levels were entered for, if one was chosen when you saved
it. "Calculate" waits in the same way after you load a file that was saved for another mold top, and
`mrf gating` stops with an error that names both. A file that names no mold top is used without a
question: compare its levels with the line above the fields after you load it, and before you use it
with `mrf gating`.

### Ingates in the 3D view

An ingate is the point where the metal enters the casting. Type its coordinates into "X (mm)",
"Y (mm)" and "Z (mm)", or place it in the 3D view:

1. Press "Place in the 3D view" in the section "Ingates".
2. **Place:** click on the casting. The point fills the first ingate that has no point yet, or a new
   one. A marker shows it with the number of the ingate in the panel. The marker you placed or
   clicked last is red, the others are orange. A click beside the casting places nothing.
3. **Move:** drag the marker over the casting. The coordinates in the panel follow when you release
   it.
4. **Delete:** click the marker, so that it is red, and press Delete. The ingates after it move up by
   one number. The panel always keeps one ingate, so deleting the only one empties its fields.
5. Press Esc, or the button again, to end the placing. The markers stay. After Esc in the 3D view,
   the keyboard focus is on the button again if you can see the panel.

You can still turn the view while you place ingates: drag anywhere but on a marker.

Placing, moving and deleting in the 3D view need the mouse. With the keyboard, do the same in the
panel: type or change the coordinates in the fields, and delete an ingate with "Remove".

"Add an ingate" adds one without a point, and "Remove" beside an ingate deletes it. The calculation
moves every point to the nearest point of the casting surface, however far away that is. The result
says how far each one was moved: check that distance, because no warning judges it. A point far away
from the casting, for example after a typing error, has no marker in the 3D view.

### Areas and fractions of the ingates

"Area (cm², optional)" and "Fraction of the flow, 0 to 1 (optional)" are each given for every ingate
or for none, and a fraction must be greater than 0. Without areas, the ingates share the total area
of the gating ratio equally. Without fractions, the flow is split by the areas. The fractions must
add up to 1. An ingate at the metal level or above it gets no flow, and the other ingates share the
whole flow; see [below](#an-ingate-that-the-metal-does-not-reach).

## Calculate and read the result

Press "Calculate" in the panel, or choose **Analysis > Calculate gating system**. While something is
missing both are disabled, and the panel says what to do next. The panel "Gating calculation" then
opens with the result:

1. Where the gate level comes from, and how far each ingate point was moved.
2. The method of the pour time, which element is the choke by the gating ratio, and the number of
   warnings.
3. The table of values: "Levels and heights", "Effective head", "Masses" (with the yield), "Pour",
   "Choke", "Areas by the gating ratio" and, with a filter, "Filters". A row marked "(for comparison
   only)" comes from the literature formula for the effective head; nothing is sized with it.
4. The table of ingates. The flow and the velocity are means over the pour, and the column "Velocity
   check" reads "within the limit" or "above the limit". An ingate at the metal level or above it
   reads "left out" there and has no area, flow or velocity; see
   [below](#an-ingate-that-the-metal-does-not-reach).
5. The warnings. Read them all: a warning does not stop the calculation, and it can say that a number
   above it has low confidence.

A pour time chart is never extrapolated. When it does not cover the mass, the result has no pour time
and nothing that follows from it: no choke, no areas and no ingate velocities.

Some inputs are checked only when you calculate, so the panel can say that nothing is wrong and the
dialog "Gating calculation failed" still opens. It gives the reason, and there is no result. This
happens, for example, when the gating ratio does not agree with the system type, when the fractions
of the flow do not add up to 1, or when the metal level does not reach the casting.

### An ingate that the metal does not reach

No metal flows through an ingate that lies at the metal level or above it. The calculation leaves it
out, and a warning names it:

- The whole flow is divided among the other ingates: by their areas, or by the fractions you
  entered, scaled so that they add up to 1 again. With the fractions 0.2, 0.5 and 0.3 and the second
  ingate left out, the first gets 0.4 of the flow and the third 0.6.
- The element areas from the gating ratio, the choke and the pour time are not adjusted. The ingate
  that is left out keeps its share of the total ingate area.
- The ingates that remain can together be narrower than the calculated choke. They are then the smallest
  element of the gating system, and at the calculated effective head less metal flows than calculated:
  the calculated flow, for which the velocities are given, does not pass through them. A warning gives
  both areas. It does not say that the pour takes longer: a casting that fills only in part needs less
  metal, the effective head leaves the risers out, and an ingate at another level than the reference
  gate level can have another head.
- When no ingate lies below the metal level, the result has the choke, the areas and the filters, but
  no ingate velocities.

Enter a fraction above 0 for such an ingate too: a fraction of 0 is refused. Check the metal level and
the points of the ingates first, because a wrong level or a wrong mold top is a likely reason.

### Ingate areas that do not fit on the casting

The metal enters the casting through its surface, so the ingates together cannot be larger than the
whole surface of the casting. When the areas you entered are, a warning gives both: "The entered areas
of all ingates together, 50000 cm², are larger than the whole surface of the casting, 600 cm². Ingates
of this size cannot exist: check the unit in which the areas were entered".

The usual reason is a wrong unit. The panel takes ingate areas in cm², the input file in m²: 5 cm² is
`area_m2 = 0.0005` in the file, not `area_m2 = 5.0`. The calculation still uses the areas as entered.
The velocity can then be far too low, and the column "Velocity check" can read "within the limit" although
the velocity in the real ingates is above it. Correct the areas and calculate again. If the
areas are right, check the size of the casting model: it may have been read in the wrong unit.

When you enter no areas, the areas from the gating ratio are compared in the same way. When they do not
fit, a warning says: "The areas of all ingates together from the gating ratio, 2292 cm², are larger than
the whole surface of the casting, 1000 cm². Ingates of this size cannot exist". One of the other inputs is
then wrong. Check the riser volumes first (cm³ in the panel, m³ in the input file), then
the mass of the gating system, the density of the liquid metal, the pour time, the size of the casting
model and the other inputs of the choke.

- The areas of all ingates count, also of an ingate that is left out because the metal does not reach
  it.
- The warning finds only areas that are impossible. An area that is ten times too large usually still
  fits on the casting, so compare the areas in the table of ingates with your drawing.
- Without a pour time the areas are not used, so they are not checked either.

### Limits of the model

The panels do not show this list. Keep it in mind when you use a result:

- The loss coefficient μ and the metal level in the pouring basin are constant during the pour.
- Freezing of the metal, gas back pressure in the mold cavity, the inertia of the metal and the time
  to fill the gating system are left out.
- The flow and the ingate velocities are means over the pour. The flow is larger when the metal enters
  the casting, by the "Peak-to-mean flow ratio", and the velocities are not raised by it.
- The risers fill together with the casting, but only their volume is known, not their shape. Their
  mass is in the poured mass; the volume profile, and so the effective head, covers the casting alone.
  Whether the metal level reaches the riser tops is not checked.
- With a metal level below the top of the casting the effective head is that of the part that fills,
  but the poured mass is still that of the whole casting. At the calculated effective head the
  choke, the flow and the velocities are then larger than those that fill that part in the pour time.
- The effective head and the choke use the reference gate level alone, also when the ingates lie at
  another level or at several levels. A warning says so.
- An ingate at the metal level or above it is left out: it gets no flow and no velocity, and the flow
  is divided among the other ingates, by their areas or by the engineer's fractions scaled to add up
  to 1 again. A warning says so. The element areas from the gating ratio, the choke and the pour time
  are not adjusted: the left-out ingate keeps its share of the total ingate area. Another warning says
  when the ingates that remain are together narrower than the calculated choke.
- The ingate areas, entered or from the gating ratio, are compared with the surface of the casting only
  as a whole: a warning says when they are together larger than it. An area that is wrong but still fits
  on the casting is not found.
- The layout checks that need more than these inputs (velocity reducer, filter in free fall,
  one-sided runner) and the sprue taper (G5) are not made.

There is also a warning when you enter risers, when the metal level is below the top of the casting,
and when the mold is a "permanent mold": "The choke formula is stated for gravity pouring into sand
molds, but the mold is a permanent mold." The warning about risers does not say that their tops are
not checked, and no warning reminds you of the other limits.

To keep the list with a result, write the calculation to a file; see
[Export the result](#export-the-result).

### Export the result

The result is not stored in the project. To keep it, choose **Analysis > Export gating
calculation...** while it is shown, and choose an HTML page or a PDF. The file has the inputs, the
result, the warnings and the [limits of the model](#limits-of-the-model). It is in English, also
when the program is in Polish. The HTML page shows the exact SI value of a number when you point at
it; the PDF, which is a draft, prints it in parentheses after the number.

The file also says what the result belongs to: the project name, the model file with its SHA-256 and
its length unit, and the build commit and the app version of the program. The SHA-256 is a number made
from the content of the model file. Two versions of a model have different ones, also when both files
have the same name.
Compare it with the SHA-256 of the model file in the [project report](../report.md) to see whether a
page belongs to the model that is in the project now. The SHA-256 does not depend on the length unit
chosen at the import: the same file imported once in millimeters and once in centimeters has the same
one, but the casting is ten times as large. So compare the row *Input length unit* too: it gives the
unit and its scale to meters, here `mm` with 0.001 m and `cm` with 0.01 m. The project report has
the same unit in the row *Original length unit*. The page shows no date.

An STL file has no length unit. When the project was made with `mrf import` without `--unit`, the
row reads `mm, assumed`: nobody confirmed the millimeters, so check the size of the casting before
you use the result. If it is wrong, import the file again with `--unit`. The same holds for a STEP
file that declares no length unit, also when the project was made in the app. A project of
an STL file from an older program does not record this, and its row reads `mm` also when the unit was assumed.

The file has the result as it is shown; nothing is calculated again. The entry is disabled without a
result, so calculate again after a change that [removed it](#what-removes-a-result). The file cannot
replace a project or the file of the inputs.

[`mrf gating`](#the-same-example-with-mrf-gating) writes the same page with `--html` and the same PDF
with `--pdf`. Two things can differ: the line that says where the gate level comes from, and the
warnings of reading the casting model. After you create a project, the window has the warnings of the
import, and the command has those of reading the model stored in the project.

### Put the calculation into the project report

The [project report](../report.md) shows what the project stores, and a gating calculation is not
stored. To have it in the report too:

1. Calculate, so that the panel "Gating calculation" shows the result.
2. Choose **File > Export report with gating calculation...** and an HTML page or a PDF.

The report then has one more section with the inputs, the result, the yield, the warnings and the limits
of the model. It says that the calculation comes from the open window and is not stored in the project.
**File > Export report...** still writes the report without it.

The rest of the report comes from the project file. When you have changes that are not saved, the app
asks as for every report, and says that the calculation is that of the window. If you then choose
"Export saved version", the section says when the project stores another mold top, or another parting
plane than the one the gate level was taken from.

The entry is disabled without a result; point at it to see why. The export is refused, and no file is
written, when the calculation does not belong to the project any more. The message says what to do:
usually save, calculate again and export again.

In a terminal, `mrf report block.mrcast -o block.html --gating gating.toml` makes the same section from
the [file of the inputs](#save-the-inputs-to-a-file). The numbers are the same for the same project
and inputs ([cli.md](../cli.md#mrf-report)).

### What removes a result

A result never stands next to inputs that it does not belong to. It is removed as soon as one of
these changes:

- any input in the panel, also a source key or an ingate moved in the 3D view;
- the mold top. With an entered level you also have to check the levels before you calculate again (see
  [The levels and the mold top](#the-levels-and-the-mold-top));
- the parting plane, if the gate level is taken from it.

The panel then says "The result was removed: an input, the model, the mold top or the parting plane
has changed since." and "Calculate again." Typing the old value again does not bring the result back.

Another casting model or project empties both panels. The program asks about unsaved inputs first.

## Save the inputs to a file

"Save to a file..." writes the inputs to a TOML file, and "Load from a file..." reads one. The panel
shows the name of the file and whether there are unsaved changes.

- All values in the file are in SI units (meters, square meters, cubic meters, kilograms, seconds),
  not in the units of the panel.
- An empty gate level is not written, so the file takes that of the parting plane of the project it is
  used with. Any other value that is missing or wrong has to be corrected before the file can be
  saved. Until then the question about unsaved inputs, for example when you close the window, says how
  many values are missing or wrong and offers only Discard and Cancel. Cancel, the preselected button,
  keeps the inputs in the panel.
- The parting plane and the casting model are in the project, not in this file. The calculation uses
  the mold top of the project; `mold_top` in the file only says for which one the levels were entered.
- You can also write or change the file by hand. The easiest way is to save a file from the panel and
  change that one: it has the right keys for the methods you chose. Its words are not those of the
  panel: "from the real shape", for example, is `fill_profile` in the file. All keys and words are
  listed at the top of the source file `gating_input_file.py`. The guide inside the app cannot open it;
  read it in a web browser at
  `https://github.com/mrapp-pl/mrfoundry/blob/main/packages/mrf-app/src/mrfoundry/app/gating_input_file.py`.
- A file with an error is not loaded, and the inputs in the panel stay as they are. The dialog gives
  the reason. Most reasons are in English, also when the program is in Polish, and the dialog says so.
  They name the key of a wrong value and usually the line of an error in the TOML text.
- Saving from the panel does not keep comments. See the next section.

### When saving asks before it replaces a file

Saving writes the whole file anew. After you chose the file, the dialog "Replace file" therefore opens
if the save would lose something, even if you already agreed to replace the file:

- "Another program changed \<name> after it was loaded or saved here. Saving replaces those changes
  with the inputs in the panel." The panel notices this only for the file whose name it shows, the one
  loaded or saved last.
- "\<name> has comments. Saving removes them, because the panel writes only the inputs." The comment
  line that the panel itself writes at the top does not count.
- "\<name> cannot be read, so changes by another program or comments in it may be lost. The reason, in
  English: \<reason>"

If several of these apply, they are in one question. If the program added `.toml` to the name you
typed, the question also says that the file already exists. Its buttons are:

- "Replace" writes the inputs of the panel to the file. The changes or comments named are lost.
- "Choose another file..." leaves this file as it is and opens the save dialog again, for example to
  save under another name.
- Cancel, the preselected button, writes nothing and keeps the inputs in the panel.

After Cancel, the panel shows "Unsaved changes" if another program changed the file, even if you
changed nothing in the panel. To take over the changes of the other program, choose Cancel, load the
file again and answer the question about unsaved changes with Discard. The inputs in the panel are then
replaced by those of the file.

When a save fails, the panel also looks at the file whose name it shows. If that file is gone (for example
because its folder was renamed), was changed by another program or cannot be read, the panel shows "Unsaved
changes" too, and it also does so after Cancel if that file cannot be read. If the file is gone, save the
inputs again, if needed to another file: they may be in no file.

## Worked example

**Every input in this example is invented.** None is a value of a real alloy, foundry or gating
system, and the source keys name no real source. Do not copy them into a calculation of yours.

The casting is a block of 120 x 80 x 40 mm with one corner at the origin of the model, saved as
`block.stl`. Create the project `block.mrcast` from it with **File > New project from model...** and
the unit millimeter, choose **Orientation > Mold top: +Z**, and in the "Parting plane" panel tick
"Flat parting plane" and set the height to 20 mm.

Open **Analysis > Gating inputs** and enter these values. Leave every field that is not in the table
as it is, also the reference gate level.

| Section | Field | Value | Source key |
| --- | --- | --- | --- |
| "Levels and mold" | "Metal level in the pouring basin (mm)" | 170 | |
| "Levels and mold" | "Mold" | "sand mold" | |
| "Metal and gravity" | "Density of the liquid metal (kg/m³)" | 7000 | FakeLiquid2000 |
| "Metal and gravity" | "Density of the solid metal (kg/m³)" | 8000 | FakeSolid2000 |
| "Metal and gravity" | "Gravitational acceleration (m/s²)" | 10 | FakeGravity2000 |
| "Metal and gravity" | "Mass of the gating system (kg)" | 1 | |
| "Loss coefficient" | "Loss coefficient μ" | 0.5 | FakeMu2000 |
| "Loss coefficient" | "Effective head that μ was determined with" | "from the real shape" | |
| "Pour time" | "Method" | "entered by the engineer" | |
| "Pour time" | "Pour time (s)" | 4 | |
| "Gating ratio" | "Sprue bottom (relative area)" | 1 | |
| "Gating ratio" | "Runner (relative area)" | 2 | |
| "Gating ratio" | "All ingates in total (relative area)" | 2 | FakeRatio2000 |
| "Gating ratio" | "System type" | "unpressurized" | |
| "Ingate velocity" | "Ingate velocity limit (m/s)" | 0.4 | FakeLimit2000 |
| "Ingate velocity" | "Source of the limit for this alloy family" | "verified" | |
| "Ingate 1" | "X (mm)" | 0 | |
| "Ingate 1" | "Y (mm)" | 40 | |
| "Ingate 1" | "Z (mm)" | 20 | |

Then press "Add an ingate" and enter the second one:

| Section | Field | Value | Source key |
| --- | --- | --- | --- |
| "Ingate 2" | "X (mm)" | 120 | |
| "Ingate 2" | "Y (mm)" | 40 | |
| "Ingate 2" | "Z (mm)" | 20 | |

Above the two levels the panel says "The bottom of the casting is at 0 mm, its top at 40 mm.", and
below the empty gate level it names the 20 mm of the parting plane. Press "Calculate". Both
ingates are above the velocity limit, and there is one warning for each: "Ingate 1: the velocity of
0.4254 m/s is above the limit of 0.4 m/s."

Now set "All ingates in total (relative area)" to 3. The result is removed at once. Press "Calculate"
again: with larger ingates the same flow is slower, and there is no warning now. The two results
side by side:

| Quantity | Ratio 1 : 2 : 2 | Ratio 1 : 2 : 3 | Unit |
| --- | --- | --- | --- |
| "Reference gate level" | 20 | 20 | mm |
| "Metal head" | 150 | 150 | mm |
| "Effective head from the real shape" | 144.8 | 144.8 | mm |
| "Casting mass" | 3.072 | 3.072 | kg |
| "Gross poured mass" | 4.072 | 4.072 | kg |
| "Yield" | 75.44 | 75.44 | % |
| "Pour time" | 4 | 4 | s |
| "Mean volume flow" | 145.4 | 145.4 | cm³/s |
| "Choke area" | 1.709 | 1.709 | cm² |
| "Runner area" | 3.419 | 3.419 | cm² |
| "Total ingate area by the gating ratio" | 3.419 | 5.128 | cm² |

The two ingates have the same values, because they share the total area and the flow equally:

| Each ingate | Ratio 1 : 2 : 2 | Ratio 1 : 2 : 3 | Unit |
| --- | --- | --- | --- |
| Area | 1.709 | 2.564 | cm² |
| Flow | 72.71 | 72.71 | cm³/s |
| Velocity | 0.4254 | 0.2836 | m/s |
| "Velocity check" | "above the limit" | "within the limit" | |

This shows how the panels work, not how to choose a gating ratio.

### The same example with `mrf gating`

Save the inputs with "Save to a file..." as `gating.toml`. With the second ratio the file holds, below
a comment line:

```toml
metal_level_m = 0.17
mold_top = [0.0, 0.0, 1.0]
gating_mass_kg = 1.0
mold_class = "sand"
density_liquid_kg_per_m3 = { value = 7000.0, source_keys = ["FakeLiquid2000"] }
density_solid_kg_per_m3 = { value = 8000.0, source_keys = ["FakeSolid2000"] }
gravity_m_per_s2 = { value = 10.0, source_keys = ["FakeGravity2000"] }

[loss_coefficient]
value = 0.5
source_keys = ["FakeMu2000"]
effective_head_method = "fill_profile"

[pour_time.manual]
pour_time_s = 4.0

[gating_ratio]
ratio = [1.0, 2.0, 3.0]
system_type = "unpressurized"
source_keys = ["FakeRatio2000"]

[velocity_limit]
velocity_limit_m_per_s = { value = 0.4, source_keys = ["FakeLimit2000"] }
verified = true

[[ingates]]
point_m = [0.0, 0.04, 0.02]

[[ingates]]
point_m = [0.12, 0.04, 0.02]
```

Save the project too (**File > Save**): the command reads the mold top and the parting plane from the
project file. Then run it in a terminal, in the folder of the two files. In the Windows installation, first
[make PowerShell find `mrf`](getting-started.md#call-mrf-in-powershell-on-windows).

```text
$ mrf gating block.mrcast --inputs gating.toml
model: quasi-steady hydraulic calculation, not validated against measured pours and not a filling simulation
stored: nothing is stored in the project
mold top: +z
reference gate level from: the parting plane of the project (the input file gives no gate_level_m)
...
choke area: 1.709 cm2
...
total ingate area by the gating ratio: 5.128 cm2
ingate 1: moved 0 mm to the casting surface, level above the reference gate level 0 mm, area 2.564 cm2, mean flow 72.71 cm3/s, mean velocity 0.2836 m/s, velocity limit 0.4 m/s, within the limit
...
warnings: 0
```

The lines `...` stand for lines left out here: the command prints the inputs and all values of the
result. Its count of warnings also includes those of reading the casting model. It is described in
[cli.md](../cli.md#mrf-gating).

To write the calculation with the [limits of the model](#limits-of-the-model) as an HTML page and as a
PDF too, run `mrf gating block.mrcast --inputs gating.toml --html gating.html --pdf gating.pdf`.
Add `--force` to overwrite files that exist.
