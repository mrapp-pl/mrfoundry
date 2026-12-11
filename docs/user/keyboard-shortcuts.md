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
| File | Quit | Ctrl+Q (fallback) |
| Help | User guide | F1 |

Each action uses the standard key of the system for that command (New, Open, Save, Save As,
Quit, Help). Windows has no standard key for Save As or Quit, so there the app uses the common
keys marked *fallback* above. The fallback is used on any system that has no standard key for the
command. On other systems the keys can differ (for example, macOS uses the Command key instead of
Ctrl); Help > Keyboard shortcuts shows them, and it says "No key on this system" for an action
without a key.

Quit and its shortcut are disabled while the app is working on a background job. Help > Keyboard
shortcuts itself has no key: there is no standard key for it, and the app does not invent one.
