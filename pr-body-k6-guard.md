`[InstallDelete]` removed `{app}\_internal` and `{app}\licenses` unconditionally, so picking an existing folder of another program with such subfolders would wipe them (#245 item 10).

## Change
- `installer/mrfoundry.iss`: both entries get `Check: IsPreviousInstall`, a `[Code]` function returning `FileExists(ExpandConstant('{app}\mrfoundry.exe'))`. Nothing else changes; upgrades into a real mrFOUNDRY folder still clean up.
- `.github/workflows/build-windows.yml`: new step "install into a foreign folder keeps its _internal and licenses" (after the /ALLUSERS step; a fresh folder with foreign `_internal\keep.txt` and `licenses\keep.txt`, installs, asserts both survive, then uninstalls). The existing upgrade step still asserts the stale sentinels are removed.
- `installer/README.md`: upgrade bullet updated.

## Inno Setup documentation used
- "Check Parameter" (https://jrsoftware.org/ishelp/topic_scriptcheck.htm): Check is supported by "all sections whose entries are separated into parameters"; a Boolean function, entry processed on True, skipped otherwise; may be called several times; constants in script code are not auto-expanded, hence `ExpandConstant`.
- "[InstallDelete] section" (https://jrsoftware.org/ishelp/topic_installdeletesection.htm): "identical in format to the [UninstallDelete] section".
- Pascal Scripting support functions: `FileExists`, `ExpandConstant`.
- Why the exe and not the uninstall key: the key is per AppId and mode (HKCU/HKLM) and says nothing about the folder the user chose; the exe in the chosen `{app}` is exactly what identifies a previous install there.

Not verified locally (Inno Setup not installed here, by design); CI is the check.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
