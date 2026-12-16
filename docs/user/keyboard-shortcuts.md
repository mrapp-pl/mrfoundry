# Keyboard shortcuts

These are the keyboard shortcuts of the main window. **Help > Keyboard shortcuts** shows the same
list in the app, with the keys of the system you are using. The list comes from one table in the
code (`WINDOW_SHORTCUTS` in `packages/mrf-app/src/mrfoundry/app/shortcuts.py`); a test checks that
this page names the same actions.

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
| Help | User guide | F1 |
| Help | Keyboard shortcuts | Ctrl+F1 |

New project from model, Open project, Save, Save as, Quit and User guide use the standard key of
the system for that command (New, Open, Save, Save As, Quit, Help). Windows has no standard key
for Save As or Quit, so there the app uses the common keys marked *fallback* above. The fallback
is used on any system that has no standard key for the command. On other systems the keys can
differ (for example, macOS uses the Command key instead of Ctrl); Help > Keyboard shortcuts shows
them, and it says "No key on this system" for an action without a key.

The other actions in the table have no standard key on any system, so the app gives them its own
keys, the same on every system (on macOS, Ctrl is shown as the Command key). Analyze and Export
report have no key: F5 is the standard Refresh key, and Ctrl+E moves to the end of a line on
Linux, so the app uses neither.

Some desktops use Ctrl+F1 themselves: KDE Plasma switches to desktop 1, and on macOS, where the key
is Command+F1, it switches display mirroring. There the app may not receive the key; Help >
Keyboard shortcuts in the menu still works.

An action keeps its key when it is disabled, and the key does nothing then. For example, Quit,
Open model and Export STEP are disabled while the app is working on a background job. Export STEP
is also disabled until the open project holds a STEP model, and Reset view until a model is
shown. Reset view, User guide and Keyboard shortcuts stay enabled while a job runs.

## 3D view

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
into a detail, pan it to the center first.
