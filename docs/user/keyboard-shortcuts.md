# Keyboard shortcuts

These are the keyboard shortcuts of the main window. **Help > Keyboard shortcuts** shows the same
list in the app, with the keys of the system you are using. The list comes from one table in the
code (`WINDOW_SHORTCUTS` in `packages/mrf-app/src/mrfoundry/app/shortcuts.py`); a test checks that
this page names the same actions. Of these keys, only those that move the camera also act in the
[window of the solidification results](#the-solidification-results-window).

| Menu | Action | Keys on Windows |
|---|---|---|
| File | New project from model... | Ctrl+N |
| File | Open project... | Ctrl+O |
| File | Save | Ctrl+S |
| File | Save as... | Ctrl+Shift+S (fallback) |
| File | Export STEP... | Ctrl+Shift+E |
| File | Open model... | Ctrl+Shift+O |
| File | Quit | Ctrl+Q (fallback) |
| Analysis | Find hot spots | Shift+F5 |
| Orientation | Reset view | Ctrl+0 |
| View > Standard views | Front view | Ctrl+1 |
| View > Standard views | Back view | Ctrl+2 |
| View > Standard views | Left view | Ctrl+3 |
| View > Standard views | Right view | Ctrl+4 |
| View > Standard views | Top view | Ctrl+5 |
| View > Standard views | Bottom view | Ctrl+6 |
| View > Standard views | Isometric view | Ctrl+7 |
| View > Move the view | Rotate left by 15° | Left |
| View > Move the view | Rotate right by 15° | Right |
| View > Move the view | Rotate up by 15° | Up |
| View > Move the view | Rotate down by 15° | Down |
| View > Move the view | Rotate left by 90° | Shift+Left |
| View > Move the view | Rotate right by 90° | Shift+Right |
| View > Move the view | Rotate up by 90° | Shift+Up |
| View > Move the view | Rotate down by 90° | Shift+Down |
| View > Move the view | Pan left | Ctrl+Left |
| View > Move the view | Pan right | Ctrl+Right |
| View > Move the view | Pan up | Ctrl+Up |
| View > Move the view | Pan down | Ctrl+Down |
| View > Move the view | Zoom in | + |
| View > Move the view | Zoom out | - |
| View | Transparent model (wireframe) | Ctrl+Shift+W |
| View | Show outline | Ctrl+Shift+B |
| View | Stereo red/blue | Ctrl+Shift+3 |
| View | Zoom to the point under the cursor | F |
| Help | User guide | F1 |
| Help | Keyboard shortcuts | Ctrl+F1 |

New project from model, Open project, Save, Save as, Quit and User guide use the standard key of
the system for that command (New, Open, Save, Save As, Quit, Help). Windows has no standard key
for Save As or Quit, so there the app uses the common keys marked *fallback* above. The fallback
is used on any system that has no standard key for the command. On other systems the keys can
differ (for example, macOS uses the Command key instead of Ctrl); Help > Keyboard shortcuts shows
them, and it says "No key on this system" for an action without a key.

The app gives the other actions in the table its own keys, the same on every system (on macOS, Ctrl
is shown as the Command key). Zoom in and Zoom out have standard keys, Ctrl++ and Ctrl+-, but the
app does not use them: it uses + and - in the 3D view instead. The remaining actions have no
standard key on any system. Analyze and Export report have no key: F5 is the standard Refresh key,
and Ctrl+E moves to the end of a line on Linux, so the app uses neither.

Some desktops use Ctrl+F1 themselves: KDE Plasma switches to desktop 1, and on macOS, where the key
is Command+F1, it switches display mirroring. There the app may not receive the key; Help >
Keyboard shortcuts in the menu still works. On macOS, Ctrl+Shift+3 is Command+Shift+3, the key of
the system for a picture of the screen, so the app may not receive it either.

On a keyboard where the digits need Shift, for example a French or Czech one, pressing Ctrl, Shift
and the 3 key is Ctrl+3 for the app, so it turns to the left view. There, use **View > Stereo
red/blue** in the menu. On macOS, use the menu entry too if the key does not work.

An action keeps its key when it is disabled, and the key does nothing then. For example, Quit,
Open model and Export STEP are disabled while the app is working on a background job. Export STEP
is also disabled until the open project holds a STEP model, and Reset view and all the shortcuts of
the View menu until a model is shown. These, User guide and Keyboard shortcuts stay enabled
while a job runs.

## 3D view

### Standard views

Ctrl+1 to Ctrl+7 turn the camera to a standard view and show the whole model. They work wherever the
focus is in the main window. The mold top is up: without a chosen mold top, or with the mold top +Z,
the views are these.

| View | The camera looks along | Up in the picture |
|---|---|---|
| Front | +Y | +Z |
| Back | −Y | +Z |
| Left | +X | +Z |
| Right | −X | +Z |
| Top | −Z | +Y |
| Bottom | +Z | −Y |
| Isometric | −X, −Y and −Z equally | +Z |

Isometric shows the right, back and top sides. It is the view that choosing a mold top in the
**Orientation** menu turns to.

With another mold top the views turn with it. Top always looks at the mold top from above, and the
mold top is up in every view except Top and Bottom. The table gives the axis the camera looks along;
the axis in parentheses is up in the picture. Isometric has the mold top up and shows the right, back
and top sides for every mold top.

| Mold top | Front | Back | Left | Right | Top | Bottom |
|---|---|---|---|---|---|---|
| +X | +Z (+X) | −Z (+X) | +Y (+X) | −Y (+X) | −X (+Z) | +X (−Z) |
| −X | −Z (−X) | +Z (−X) | +Y (−X) | −Y (−X) | +X (−Z) | −X (+Z) |
| +Y | −Z (+Y) | +Z (+Y) | +X (+Y) | −X (+Y) | −Y (−Z) | +Y (+Z) |
| −Y | +Z (−Y) | −Z (−Y) | +X (−Y) | −X (−Y) | +Y (+Z) | −Y (−Z) |
| +Z | +Y (+Z) | −Y (+Z) | +X (+Z) | −X (+Z) | −Z (+Y) | +Z (−Y) |
| −Z | −Y (−Z) | +Y (−Z) | +X (−Z) | −X (−Z) | +Z (−Y) | −Z (+Y) |

### How the model is drawn

These entries of the **View** menu have a check mark while they are on. They change only the picture,
and they stay as they are when you open another model.

- **Transparent model (wireframe)** draws only the edges of the triangles of the model, so you can
  see through it.
- **Show outline** draws the edges of the box around the model.
- **Stereo red/blue** draws the view for red and blue 3D glasses. The picture turns purple.

### Moving the camera with the keyboard

The arrow keys, +, - and F act only while the 3D view has the focus; click the view to give it the
focus. Elsewhere they keep their usual meaning, for example in a list or a text field. The entries
of **View > Move the view** work without the focus.

The model turns or moves in the picture the way the arrow points, as when you drag it with the mouse
in that direction. For example, Shift+Left leads from the front view to the right view, and
Shift+Down to the top view. A zoom step is one notch of the mouse wheel. Zooming with the keys stops
very near the center of the view and very far from it.

F zooms to the point of the model under the mouse cursor: the point moves to the center of the view,
and the camera comes nearer by two zoom steps. When the cursor is not over the model, nothing
happens. Holding F zooms only once. Use the key and not the menu entry for this: when you click the entry, the cursor is where
the entry was.

### The solidification results window

The window that plays a solidification results file has no menu, but its 3D view has the keys that
move the camera in the main window. Press Tab until the 3D view has the focus, or click it. The keys
do nothing until a result is shown.

- Ctrl+0 (the whole model) and Ctrl+1 to Ctrl+7 (the standard views) work wherever the focus is in
  this window. The file does not say where the mold top is, so +Z is always up.
- The arrow keys, also with Shift or Ctrl, +, - and F act only while the 3D view has the focus.
  Elsewhere they keep their usual meaning: on the time slider, for example, the arrow keys choose
  the frame.

They move the camera of the window they are pressed in, and no other. The other keys in the table at
the top of this page do not act in this window.

The **Solidification simulation** window, where you prepare and start a run, has no 3D view, so none of
the keys in the table act there.

### Mouse

The mouse moves the camera of the 3D view; the model itself does not move. The table gives the
mouse actions on Windows. On macOS, Ctrl in the table is the Command key.

| Mouse action on Windows | What the view does |
|---|---|
| Drag with the left button | Rotates the view around its center |
| Drag with the middle button (press the wheel) | Pans the view |
| Shift + drag with the left button | Pans the view |
| Drag with the right button | Zooms: up zooms in, down zooms out |
| Ctrl + Shift + drag with the left button | Zooms, as with the right button |
| Turn the wheel | Zooms: away from you zooms in, toward you zooms out |
| Ctrl + drag around the center of the view with the left button | Spins the view around the line of sight |

Zooming moves the camera toward the center of the view, not toward the mouse pointer. To zoom
into a detail, point at it and press F, or pan it to the center first.
