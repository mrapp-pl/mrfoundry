# Troubleshooting

This page lists only problems that the code itself reports, and the [temporary
files](#temporary-files-that-a-stopped-program-leaves-behind) that a stopped program leaves
behind. Each entry gives the text you see (quoted from the code), the cause, what to do, and where
it comes from. Code paths are relative to `packages/`. Items that nobody has tried on a real
Windows PC are marked **not verified**. For a first walk through the app see
[getting-started.md](getting-started.md).

Contents: [Start-up and the 3D view](#start-up-and-the-3d-view),
[Where the log file is](#where-the-log-file-is),
[Temporary files that a stopped program leaves behind](#temporary-files-that-a-stopped-program-leaves-behind),
[Opening a model](#opening-a-model),
[Opening and saving a project](#opening-and-saving-a-project), [Analysis](#analysis),
[Report](#report), [Hot spots (`mrf hot-spots`)](#hot-spots-mrf-hot-spots),
[Hot spots in the desktop app](#hot-spots-in-the-desktop-app),
[STEP and the command line](#step-and-the-command-line),
[Other messages of the desktop app](#other-messages-of-the-desktop-app). How large a model can be,
and how much memory and time a step takes: [model-size-and-memory.md](model-size-and-memory.md).

## Start-up and the 3D view

### The window has no 3D view

- **You see:** "The 3D view is not available: this computer does not support OpenGL 3.2.
  Install or update the graphics card driver."
- **Cause:** the 3D view needs desktop OpenGL 3.2 (core profile). A PC without a graphics
  driver, a virtual machine, or a PC with only Windows' built-in OpenGL 1.1 does not offer it.
  The check also fails on purpose when the environment variable `MRF_APP_DISABLE_3D_VIEW` is `1`.
- **What to do:** install or update the graphics driver. The rest of the app works without the
  view (analysis, panels, report); only the slice is not drawn. After an analysis the status bar
  adds "The 3D view is not available, so no slice is shown."
- **Code:** `mrf-app/src/mrfoundry/app/opengl.py` (`probe_opengl`),
  `main_window_texts.py` (`view_unavailable_text`).
  See [desktop-app.md](../desktop-app.md#starting-the-app).
- **Not verified:** this message on a real Windows PC without a GPU driver, in English and
  Polish (open item "Still to check on a real Windows PC" in
  [sprint0-installer.md](../measurements/sprint0-installer.md)).

### The app crashes or shows a black view at start

- **Cause:** a graphics driver that reports OpenGL 3.2 but fails when drawing.
- **What to do:** set the environment variable `MRF_APP_DISABLE_3D_VIEW=1` before starting the
  app; it then starts without the 3D view (`opengl.py`, `DISABLE_3D_VIEW_ENV`). Update the
  driver, then remove the variable.

### The app does not start because it has no folder it can write to

- **You see:** a message box, and in a console start the last line on stderr (after `error:`),
  that begins with
  `mrFOUNDRY Cast Design cannot start because it has no folder it can write to.` and ends with the
  error `<error>` of the library. The text is always in English. The library may print a line of
  its own before it.
- **Cause:** a library of the 3D view (Matplotlib) needs a folder for its cache, and neither its
  own folder, which `<error>` names, nor a temporary folder is writable.
- **What to do:** make one of the two folders writable, or set the environment variable
  `MPLCONFIGDIR` to a folder that is writable for your user.
- **Code:** `mrf-app/src/mrfoundry/app/main.py` (`main`, `_report_no_writable_folder`).
- **Not verified:** the message box on a real Windows PC.

### Windows shows "Windows protected your PC", or Defender slows the first start

- **Cause:** the setup program and `mrfoundry.exe` are not code-signed.
- **Not verified.** What SmartScreen and Microsoft Defender show on a real PC, and whether
  "Run anyway" is offered, is still an open check in
  [sprint0-installer.md](../measurements/sprint0-installer.md#still-to-check-on-a-real-windows-pc).
  The app reports nothing here, so no text is quoted.

## Where the log file is

The app writes `mrfoundry.log` (plus rotated copies `mrfoundry.log.1` to `.3`) to
`%LOCALAPPDATA%\mrapp\mrFOUNDRY Cast Design\`. **Help > About** shows the full path as "Log file:
\<path>" when the app could create the file. The uninstaller removes this folder (and the app's
settings in the registry) for the user who runs it, but never your projects (`.mrcast` files); see
[What uninstall removes and what stays](../../installer/README.md#what-uninstall-removes-and-what-stays). An
unexpected error in the app is written there with its traceback
(`mrf-app/src/mrfoundry/app/logging_setup.py`: `configure_file_logging`, `install_excepthooks`).
Attach this file when you report a problem. For the `mrf` command, `mrf --verbose <command>`
prints the traceback on the terminal ([cli.md](../cli.md#exit-codes-and-errors)).

### Help > About says that no log file is written

- **You see:** in **Help > About**, instead of "Log file: \<path>", the line
  "No log file is written: cannot write to \<folder>: \<error>" (in Polish: "Plik dziennika nie
  jest zapisywany: nie można zapisać w \<folder>: \<error>"). `<folder>` is the log folder above and
  `<error>` is the reason the system gave. The installed Windows app has no console, so About is
  the only place this shows. Run from a terminal outside the installed build (for example from a
  source install), the app also prints
  `warning: file logging is off, cannot write to <folder>: <error>` on stderr.
- **Cause:** the app could not create the log folder or open `mrfoundry.log` in it when it started, for
  example because the profile is read-only or the disk is full. The app still starts and works,
  but writes no log file, so unexpected errors are not recorded in a file.
- **What to do:** fix what `<error>` names (free disk space, or make the folder writable for
  your user), then start the app again. Until then there is no log file to attach to a problem
  report.
- **Code:** `mrf-app/src/mrfoundry/app/main.py` (`setup_logging`, `file_logging_off`),
  `main_window_help.py` (`about_text`).

### The log file says that log records were lost

- **You see:** in `mrfoundry.log`, a line that ends with
  `<n> log record(s) lost here: the log file could not be written`. While records are being lost,
  **Help > About** shows, instead of "Log file: \<path>", "The log file \<path> cannot be written:
  \<error>. Messages are being lost." (in Polish: "Nie można zapisać pliku dziennika \<path>:
  \<error>. Komunikaty są tracone."). Run from a terminal outside the installed build, the app
  also prints `warning: cannot write to the log file <path>: <error>` on stderr, once until writing
  works again.
- **Cause:** the app started with a working log file, but later could not write to it for a while,
  for example because the disk was full. The `<n>` messages of that time are not in the file.
- **What to do:** free disk space, or fix what `<error>` in **Help > About** names. The app then
  writes to the file again on its own, without a restart, and adds the line above. If the disk is
  still full when the app closes, the file has no such line, although messages are missing.
- **Code:** `mrf-app/src/mrfoundry/app/logging_setup.py` (`_RetryingRotatingFileHandler`,
  `log_file_write_error`), `main_window_help.py` (`about_text`).

## Temporary files that a stopped program leaves behind

- **You see:** no message, but files or folders you did not make:

  | Name | Where | What it is |
  | --- | --- | --- |
  | `.<file name>.<16 characters, 0-9 and a-f>.tmp`, for example `.plate.mrcast.4a4448ce331bf810.tmp` (a very long file name is cut) | In the folder of the file that was being written: a project, a report, a STEP file or the surface of `mrf mesh --surface-out`. If you wrote through a symbolic link, in the folder of the file it points to. | The new content of that file, often incomplete or empty |
  | A folder `mrfoundry-model-<random characters>` | In the [folder for temporary files](#where-the-folder-for-temporary-files-is) | A copy of the casting model of a project, made to read it |
  | A folder `tmp<random characters>` that is empty or holds `solid.step` or `.solid.step.<16 characters>.tmp` | In the folder for temporary files | A copy of the STEP model or solid of a project, made to store or read it |

  Linux and macOS hide names that start with a dot: use `ls -a` in a terminal, or show hidden files
  in the file manager.
- **Cause:** `mrf` or the app was killed, or the computer stopped, while it worked with the file.
  Normally the program removes these files itself, also when a write fails. After a kill it cannot,
  and the next run neither uses nor removes them, because they could belong to another mrFOUNDRY
  program that is still running.
- **Is my file damaged?** No. The new content is written to the temporary file first and then
  moved into place in one step. So the project, report, STEP or surface file is the complete old one
  or the complete new one, or does not exist if there was none before. If it is the old one, or there
  is none, run the command or save again. One case is special: `mrf import` of a STEP
  file, and a new project made from a STEP file in the app, write the project twice, first without
  and then with its solid. Killed in between, they leave a complete project that has no solid to
  export. Create the project again from the STEP file (`mrf import` with `--force`, or
  **File > New project from model...** in the app). This replaces the whole project, with any
  settings and analyses you added since.
- **What to do:** close the app and wait until every `mrf` command has ended, also on other computers
  that use the same folder. Then you can delete the files and folders in the table. Other programs
  also make folders that start with `tmp`: delete one only if it holds `solid.step` or
  `.solid.step.<16 characters>.tmp`, and leave an empty one.
  The leftovers can hold a full copy of a casting model, so delete them if the model is confidential.
- **Code:** `mrf-core/src/mrfoundry/core/tempfiles.py` (`create_temp_file`), used by
  `mrf-project/src/mrfoundry/project/archive.py`, `mrf-app/src/mrfoundry/app/report_export.py` and
  `mrf-cad/src/mrfoundry/cad/step_io.py`; the folders come from
  `mrf-workflow/src/mrfoundry/workflow/model_import.py` (`import_casting_model_from_project`) and
  `mrf-cad/src/mrfoundry/cad/project_solids.py` (`_temporary_step_path`).
- **Not verified:** the names were checked by killing `mrf` commands on Linux, not on Windows or macOS.

### Where the folder for temporary files is

mrFOUNDRY uses the folder that Python chooses (`tempfile.gettempdir`): the first one it can write
to of those named by the environment variables `TMPDIR`, `TEMP` and `TMP`, then the usual folders
of the system, and last the current folder.

- **Windows:** usually `%LOCALAPPDATA%\Temp`. Type `%TEMP%` in the address bar of File Explorer to
  open it.
- **Linux:** usually `/tmp`, unless `TMPDIR` is set (`echo "$TMPDIR"` in a terminal shows it).
- **macOS:** a folder of your user under `/var/folders/`. Run `open "$TMPDIR"` in Terminal to open it.

## Opening a model

The dialog "Cannot open model" says "The file \<name> could not be opened as a casting model:" and
then a short general sentence (`mrf-app/src/mrfoundry/app/error_texts.py`, `describe_error`). It
does not show the English reason from the table below. That reason is under **Show Details...** in
the dialog (as `<exception type>: <reason>`; `error_texts.py`, `technical_detail`) and in the log
file. For most reasons in the table, including the messages about truncated STL files, the exception
type is `ModelImportError` and the sentence is "The casting model could not be imported. See the
details." Four reasons differ:

- `no reader for '.xyz' files; ...` and `no reader for files without a suffix; ...` are an
  `UnsupportedFormatError` and the dialog says "This file format is not supported."
- `casting model file not found: <path>` is a `FileNotFoundError` and the dialog says "The file was
  not found."
- `casting model path is not a regular file: <path>` is an `OSError` and the dialog says "A file
  operation failed (disk, permissions, or the file is in use)."
- `[Errno 13] Permission denied: '<path>'` is a `PermissionError` and the dialog says "Access to the
  file was denied."

The folder reason is printed only by `mrf import`; the app refuses a dropped folder. The command
line prints the reason itself after `error:`. The reason is one of:

| Reason (from the code) | Cause and what to do | Code |
| --- | --- | --- |
| `no reader for '.xyz' files; supported: ...` or `no reader for files without a suffix; supported: ...` | The suffix is not a supported format, or the file name has no suffix. Use STL or STEP (`.stl`, `.step`, `.stp`). | `mrf-geometry/src/mrfoundry/geometry/model_readers.py` (`ReaderRegistry.reader_for`) |
| `cannot parse STL file <path>: ...` | The STL file is damaged. Export it again from CAD. | `model_readers.py` (`StlReader.read`) |
| `<path> contains no triangles` | The STL file has a header but no triangles. | `model_readers.py` |
| `<path> contains no triangles with an area: all N facets collapse to a line or a point (two or three equal corners); export the model again` | Every triangle of an STL or STEP file has two or three equal corners, so the surface has no area and there is nothing to import. Examples are a binary STL file whose triangle records hold only zeros, and a STEP file that holds stored triangles without exact surfaces when all those triangles are collapsed. The message gives the number of triangles. Export the model again from CAD. | `model_readers.py` (`StlReader.read`), `mrf-cad/src/mrfoundry/cad/step_reader.py` (`StepReader.read`) |
| `<path>: a vertex has a coordinate of ... m, beyond the 9.22e+10 m up to which vertices can be merged; ...` (for a STEP file after `cannot tessellate`) | The model lies absurdly far from the origin, so its triangles cannot be joined to a surface. The file is damaged or was read in the wrong length unit. Check both, or export the file again from CAD. | `mrf-geometry/src/mrfoundry/geometry/surface_mesh.py` (`_require_mergeable`) |
| `<path> is too short to be an STL file: ...` or `<path> is not an STL file: ...` | The file is empty, shorter than a binary STL header, or text that is not an ASCII STL. Check that you picked the right file, or export it again from CAD. | `model_readers.py` (`_binary_stl_records`) |
| `<path> is truncated or its triangle count is wrong: ...` or `<path> has a wrong triangle count or extra data: ...` | A binary STL file was cut off (for example by an interrupted copy or download), or the writer stored a wrong triangle count. The message gives the count from the file header and the bytes found. Export the file again from CAD. Padding after the last triangle is ignored when it is shorter than one triangle or holds only zero bytes. | `model_readers.py` (`_binary_stl_records`) |
| `<path> is truncated or malformed: it has N 'solid' lines but M 'endsolid' lines; ...` or `<path> is malformed: it has N 'facet' lines but M triangles were read` | An ASCII STL file was cut off, so a body (for example the riser in a file with several solids) would be missing, or a facet is damaged. Export the file again from CAD. | `model_readers.py` (`_count_ascii_stl_facets`, `StlReader.read`) |
| `cannot parse STEP file: <path>` or `STEP file produced an empty shape: <path>` | OCCT cannot read the file, or it holds no geometry. A file that was cut off, for example by an interrupted copy or download, gives the first message. Check that you picked the right file and that the model in CAD holds a body, then export it again from CAD. | `mrf-cad/src/mrfoundry/cad/step_read.py` (`_read_step_in_process`) |
| `STEP file contains no transferable shape: <path>` | The file can be parsed, but OCCT finds no shape in it, for example because its data section is empty or holds only loose entities that no shape uses. Check that you picked the right file and that the model in CAD holds a body, then export it again. | `mrf-cad/src/mrfoundry/cad/step_read.py` (`_read_step_in_process`) |
| `the length unit of STEP file <path> has an invalid conversion factor (... mm per file unit); it must be positive and finite` | The file declares its own length unit with a conversion factor that is zero, negative or not finite, so the size of the model is unknown. The message gives the factor. `--unit` does not help: for a STEP file it applies only when the file declares no unit. Check the length unit in CAD and export the file again. | `mrf-cad/src/mrfoundry/cad/step_read.py` (`_read_step_in_process`), `step_units.py` (`_declared_length_unit`) |
| `STEP file has syntax errors (... first: ...); the geometry would be incomplete: <path>` | The file has a syntax error, for example a coordinate written as `NaN`, or an entity the model is built from is damaged or refers to a type OCCT does not know. The message names the line or the first such entity. Export the file again from CAD. (An annotation or a drawing text that OCCT does not know does not cause this message; it is left out and the part is read.) | `mrf-cad/src/mrfoundry/cad/step_damage.py` (`_reject_damaged_files`) |
| `STEP file needs entities from its REFERENCE section (N found, first: ...); the reader does not follow such references, which usually point to another file, so export the model as one file: <path>` | The data of the file uses entities or values from outside its data section, usually from another STEP file, so they are not in this file. The file is refused whatever uses them, because a part of the model could be missing. The file itself need not be damaged. The message gives the first such name and the address it stands for. In CAD, export the model as one STEP file that holds all the data, then import that file. (An `ANCHOR` section, which gives names to faces and other entities, and a `REFERENCE` section that the data does not use do not cause a message; they are left out and the part is read.) | `mrf-cad/src/mrfoundry/cad/step_damage.py` (`_reject_damaged_files`), `step_sections.py` (`_outside_references`) |
| `STEP file has invalid geometry (N found, first: ...); OCCT cannot read it: <path>` | The file has no syntax error, but OCCT would crash on its geometry: an edge does not end in a `VERTEX_POINT`, the point of a `VERTEX_POINT` is not a 3D point, or entities refer to each other in a circle (`reference cycle`). (A property such as the density that only lists itself does not cause this message; the part is read.) The message names the first entity or the cycle. Export the file again from CAD. | `mrf-cad/src/mrfoundry/cad/step_damage.py` (`_reject_damaged_files`, `_vertex_problems`, `_shape_reference_cycle`, `_self_listed_properties`) |
| `STEP file has geometry OCCT could not transfer (N reported, first: ...); the geometry would be incomplete: <path>` | OCCT could not build a solid or a face of the model, for example because a surface has a negative radius or a point lies extremely far away, so a part of the model would be missing and its volume and modulus would be wrong. The message names the first entity and gives its position in the file. Check and repair that body in CAD, then export the file again. | `mrf-cad/src/mrfoundry/cad/step_read.py` (`_read_step_in_process`), `step_dropped_solids.py` (`_transfer_losses`) |
| `STEP file has solids of a type OCCT does not translate (N found, first: ...); the geometry would be incomplete: <path>` | The file describes a solid by the way it is made, for example as a primitive (`BLOCK`), an extrusion or a revolution (`EXTRUDED_AREA_SOLID`, `REVOLVED_AREA_SOLID`) or a Boolean combination (`CSG_SOLID`), not by its faces. OCCT leaves such a solid out, so the file is refused, also when the same part is in the file with its faces too. The file itself need not be damaged. The message names the type of the first such solid and gives its position in the file. (A `BOOLEAN_RESULT` or `CSG_SOLID` made of primitives gives the syntax error message above instead.) Export the model from CAD as a boundary representation (B-rep), without the construction history, or export it as STL instead. An STL file has no length unit, so choose it in "STL unit" or with `--unit`; see [The model is 1000 times too large or too small](#the-model-is-1000-times-too-large-or-too-small). | `mrf-cad/src/mrfoundry/cad/step_read.py` (`_read_step_in_process`), `step_dropped_solids.py` (`_dropped_solids`) |
| `STEP file has components whose shape is in another file (N found, first: ...); their geometry is not in this file, so export the assembly as one file: <path>` | The file is an assembly, and at least one of its components is only a reference to another file. That component would be missing from the volume, so the file is refused. The message names the first such component and, when the file gives it, the name of the other file. In CAD, export the assembly as one STEP file that holds all parts (turn off an option such as external references or one file per part), then import that file. A component without a shape that refers to no file, or only to a text, a picture or a drawing known by its suffix, such as `.pdf` or `.dwg`, is no reason to refuse: the assembly is read without it and without a message. If the component named has no body at all, remove it or its link to the file in CAD before you export. | `mrf-cad/src/mrfoundry/cad/step_read.py` (`_read_step_in_process`), `step_missing_bodies.py` (`external_components`) |
| `STEP file has solids behind entities OCCT does not follow (N found, first: ...); the geometry would be incomplete: <path>` | The file ties a solid to the part in a way OCCT does not follow, for example through an `ELEMENTARY_BREP_SHAPE_REPRESENTATION`, a `MAPPED_ITEM` written as a complex entity, a component of an assembly that has no placement OCCT can read (`NEXT_ASSEMBLY_USAGE_OCCURRENCE`), or a chain of relationships between the part and the solid (`SHAPE_REPRESENTATION_RELATIONSHIP`, `REPRESENTATION_RELATIONSHIP`). OCCT leaves the solid out, so its volume would be missing and the file is refused. The file itself need not be damaged. The message names the type of the first such entity and gives its position in the file. Export the model from CAD again as one part instead of an assembly, or export it as STL instead. An STL file has no length unit, so choose it in "STL unit" or with `--unit`; see [The model is 1000 times too large or too small](#the-model-is-1000-times-too-large-or-too-small). | `mrf-cad/src/mrfoundry/cad/step_read.py` (`_read_step_in_process`), `step_missing_bodies.py` (`lost_solids`, `distant_solids`), `step_shape_graph.py` (`_ShapeGraph`) |
| `STEP file has entity names OCCT cannot use (N found, first: ...); names go from #1 to #2147483647, and the geometry could be incomplete, so export the model again from CAD: <path>` or `STEP file has N entities, but OCCT read M; the geometry could be incomplete, so export the model again from CAD: <path>` | The text of the file and OCCT, the library that reads STEP files, do not agree on the entities in it, so a solid could be missing without a sign of it. The first message names an entity with a number OCCT cannot hold, such as `#0`. The second one comes mostly from a comment or a tab right after a text in quotes, where OCCT takes the entities that follow for a part of that text. Export the file again from CAD without changing it in a text editor or with another program, or export the model as STL instead. An STL file has no length unit, so choose it in "STL unit" or with `--unit`; see [The model is 1000 times too large or too small](#the-model-is-1000-times-too-large-or-too-small). (Text after the line `END-ISO-10303-21;`, which ends the file, does not cause a message; it is not read.) | `mrf-cad/src/mrfoundry/cad/step_entities.py` (`_checked_references`) |
| `STEP file places a shape with a transformation OCCT does not apply correctly (N found, first: ...); the geometry would be wrong: <path>` | The file places a shape with a `MAPPED_ITEM` or an assembly placement (`REPRESENTATION_RELATIONSHIP_WITH_TRANSFORMATION`) that scales or mirrors it, or whose transformation is written in a form OCCT does not read (for example as a complex entity, with a 2D operator or a 2D origin, or as a relationship that is not exactly the kind OCCT expects). OCCT would build the shape with the wrong size, orientation or position, or leave a part of the assembly out, so the file is refused. The file itself need not be damaged. Export the model from CAD without a scaled or mirrored placement, or as one part instead of an assembly, or export it as STL instead. An STL file has no length unit, so choose it in "STL unit" or with `--unit`; see [The model is 1000 times too large or too small](#the-model-is-1000-times-too-large-or-too-small). | `mrf-cad/src/mrfoundry/cad/step_damage.py` (`_reject_damaged_files`), `step_placements.py` (`_placement_operator_problems`, `_operator_problems`, `_mapped_shape_problems`, `_component_problems`) |
| `STEP file has faces that OCCT reads on the wrong side of their edges (N found, first: ...); the shape and its volume would be wrong, so export the model as STL instead: <path>` | OCCT, the library that reads STEP files, confuses the two sides of an edge on a closed surface, mostly on a ball with a hole or a boss that crosses its seam (the line on a ball where its surface starts and ends). A hole could be read as filled. mrFOUNDRY compares each such face with the file and reads the file again with other settings, and then without the curves that the file gives in the parameters of each surface; this message means that no attempt gave a shape that agrees with the file. It is seen mostly with two or more holes or bosses on one seam. A file with several bodies can also be refused although each body can be read alone, because one attempt has to suit all of them. The file itself need not be damaged. In rare cases a face much narrower than a micrometer, left over from a boolean operation, causes the message too; remove it in CAD. The message names the kind of the first such face. Export the model from CAD as STL instead. An STL file has no length unit, so choose it in "STL unit" or with `--unit`; see [The model is 1000 times too large or too small](#the-model-is-1000-times-too-large-or-too-small). | `mrf-cad/src/mrfoundry/cad/step_face_sides.py` (`transfer_on_right_side`) |
| `STEP file could not be read within N s; the reader was stopped ...: <path>` | OCCT did not finish reading the file within the time limit (`STEP_READ_TIMEOUT_S`, 300 s). On some damaged files OCCT never finishes. The app and `mrf` cannot set a longer limit. Export the file again from CAD, or export the model as STL instead (the STL reader has no time limit). An STL file has no length unit, so choose it in "STL unit" or with `--unit`; see [The model is 1000 times too large or too small](#the-model-is-1000-times-too-large-or-too-small). | `mrf-cad/src/mrfoundry/cad/step_read_process.py` (`_StepReader.read`) |
| `the STEP reader stopped unexpectedly (exit code N); OCCT cannot read the file: <path>` or `the STEP reader process was ended before it finished (exit code N); a lack of memory is a possible cause, and the file need not be damaged: <path>` | mrFOUNDRY reads STEP files in a separate process, and that process ended during the read. The program itself keeps running. The first message means that OCCT crashed while reading the file, which is usually damaged: export the file again from CAD. In rare cases a lack of memory causes such a crash too. The second one means that the system or another program ended the process, or that it ran out of memory (Windows). Linux ends a process when memory runs out, but mrFOUNDRY cannot tell who ended it: close other programs and open the file again. | `mrf-cad/src/mrfoundry/cad/step_read_process.py` (`_StepReader.read`) |
| `the STEP reader process could not start (exit code N), so the file was not read: <path>` (unless N is negative, followed by ``. In a Python script the usual cause is a missing `if __name__ == "__main__":` around the main code``) | mrFOUNDRY reads STEP files in a separate process, and that process ended before it opened the file. So the message says nothing about the file, which need not be damaged. A negative exit code (Linux and macOS) means that a signal ended the process, for example for lack of memory: close other programs and open the file again. If you call mrFOUNDRY from a Python script of your own, put the main code of the script under `if __name__ == "__main__":`. In the app and in `mrf` the sentence about a Python script does not apply. | `mrf-cad/src/mrfoundry/cad/step_read_process.py` (`_StepReader.read`) |
| `OCCT cannot read the file (...): <path>` | OCCT reported an error of its own while it read the file, which is usually damaged. The parentheses hold the type and the text of that error. Export the file again from CAD. If the type is `Standard_OutOfMemory`, the computer ran out of memory: close other programs and open the file again. | `mrf-cad/src/mrfoundry/cad/step_read_process.py` (`_picklable`) |
| `the shape read from the STEP file could not be restored (...); export the file again from CAD: <path>` or `the shape read from the STEP file could not be restored: <path>` | OCCT read the file, but the shape it made could not be passed on to the program, for example because a number in the file is damaged and extremely large. The parentheses hold the type and the text of the error of OCCT. Export the file again from CAD. | `mrf-cad/src/mrfoundry/cad/step_read_process.py` (`_shape_from_brep`) |
| `cannot tessellate <path>: ...` or `the STEP shape has an empty bounding box` | The STEP geometry cannot be turned into a surface. Check the model in CAD. When the message says `OCCT made no triangles for N of the M faces`, OCCT, the library that reads STEP files, could not mesh those faces. mrFOUNDRY does not leave them out, because the model would have a hole. The two points in the message are opposite corners of a box around the first such face, in the coordinates of the model and in the length unit that the message names, so you can find it in CAD. They are missing when OCCT cannot measure the face. Export the model as STL instead, or repair that face in CAD (for example delete it and make it again) and export the model again. An STL file has no length unit, so choose it in "STL unit" or with `--unit`; see [The model is 1000 times too large or too small](#the-model-is-1000-times-too-large-or-too-small). When the message adds `the model's bounding-box diagonal is ... mm when read in '...', outside the plausible range ...`, the model is far too small or too large: check the length unit of the file (for example a part drawn in meters in a file that declares millimeters), or the file holds no faces at all (only points or curves). | `mrf-cad/src/mrfoundry/cad/step_reader.py`, `mrf-cad/src/mrfoundry/cad/tessellation.py` |
| `the STEP geometry of <path> is degenerate (collapsed below the OCCT tolerance or unbounded), so it has no measurable size; ...` | The geometry is so small that OCCT cannot measure it (for example coordinates written with a wrong exponent, or a length unit with a conversion factor that is far too small), or it is unbounded. Check the length unit of the file and the model in CAD. | `mrf-cad/src/mrfoundry/cad/step_reader.py` (`_bounding_box_diagonal_m`) |
| `casting model file not found: <path>` | The file was moved or deleted. | `model_readers.py`, `mrf-workflow/src/mrfoundry/workflow/model_import.py`, `mrf-app/src/mrfoundry/app/cli.py` |
| `casting model path is a folder, not a file: <path>` | `mrf import` was given a folder. Give the path of the model file inside it, not the folder. | `mrf-app/src/mrfoundry/app/cli.py` (`_import`) |
| `casting model path is not a regular file: <path>` | The path is not an ordinary file, for example a named pipe or a device. Copy the model to an ordinary file and open that file. | `mrf-workflow/src/mrfoundry/workflow/model_import.py` (`require_casting_model_file`) |
| `[Errno 13] Permission denied: '<path>'` | Your user may not read the STL or STEP file. Get read permission for the file (from its owner or an administrator), then open it again. The text after `[Errno 13]` comes from the operating system. | `mrf-workflow/src/mrfoundry/workflow/model_import.py` (`import_casting_model`) |

### The model is 1000 times too large or too small

- **You see:** in the Casting model panel "The model size is implausible for a casting; check the
  length unit." On the command line: `warning: the model's bounding-box diagonal is ... mm when
  read in 'mm', outside the plausible range 1 mm to 10000 mm; check the length unit of the file`.
- **Cause:** an STL file has no unit, so the unit chosen in "STL unit" (or `--unit`; the default
  is mm) was wrong. A STEP file normally declares its unit, and the declared unit can be wrong too,
  for example kilometers. The check accepts bounding-box diagonals from 1 mm to 10 m. That range is
  a software sanity limit, not a casting rule.
- **What to do:** for an STL file, create the project again with the right unit: "millimeters (mm)",
  "centimeters (cm)", "meters (m)" or "inches (in)". For a STEP file that declares a unit, `--unit`
  is ignored: correct the unit in CAD, export the file again and create the project from the new
  file. For a STEP file without a unit, see "The file declares no length unit ..." under
  [Other import warnings](#other-import-warnings).
- **Code:** `mrf-geometry/src/mrfoundry/geometry/surface_mesh.py` (`IMPLAUSIBLE_SIZE`,
  `PLAUSIBLE_DIAGONAL_RANGE_M`). See [STL unit question](../desktop-app.md#stl-unit-question).

### The surface is not watertight

- **You see:** "The surface is not watertight, so it does not enclose a volume; repair the model
  in CAD before the analysis. If the model has several separate bodies, overlaps between them
  were not checked." The volume then reads "Volume: not available (the surface is not
  watertight)". The command line also gives the number of open edges.
- **Cause:** holes, or edges that are not shared by exactly two triangles. A STEP file that stores a
  part in two forms can give this too, although the model is sound, when one of the forms is not
  closed or neither is a solid: the import then also warns about two shape representations in the
  same place, see [Other import warnings](#other-import-warnings).
- **What to do:** with that other warning, export the part again with only one of the two forms.
  Otherwise repair the model in CAD. The analysis cannot run on an open surface; the
  dialog "Analysis failed" gives the reason "The model is not a closed solid, so it cannot be
  analyzed. Repair it in CAD first." The English message "voxelization needs a watertight surface
  mesh; repair the model in CAD first" is under **Show Details...**, in the log file, and printed
  by `mrf` after `error:` (`mrf-mesh/src/mrfoundry/mesh/voxelization.py`, `require_watertight`).
- **Overlaps not checked:** the import looks for overlapping bodies only in a watertight,
  consistently oriented surface. So a missing "Separate bodies of the model overlap; ..." warning
  does not mean here that the bodies do not overlap. Import the repaired model again: its overlaps
  are then checked. The sentence is the same for every model and does not matter for a single
  body. When the surface has more than one separate shell, the tooltip of the warnings in the
  Casting model panel and the command line (`warning: ...`) give their number:
  `overlapping bodies were not checked: the surface has N separate shells, ...`. The wall of a
  closed cavity inside a body is a separate shell too, so N can be larger than the number of
  bodies.
- **Faces that do not meet:** for a STEP file the text can go on: "Faces of the model do not meet
  near the point x = ... mm, y = ... mm, z = ... mm: the gap between them is ... mm wide there.
  Rebuild this joint in CAD." The file describes the body as closed, but two of its faces miss each
  other there, for example where the bend of a pipe meets the straight part. A check of the body in
  a CAD program can still call it closed. Look at the place in CAD and build the joint there again.
  Only the widest gap is given, so import the repaired model again: there can be more. A gap up to
  about twice the distance that the triangles may have from the exact surface (0.1 % of the diagonal
  of the model) can go without this text, and so can a gap in a body that also lacks a face. The
  command line and the tooltip give the place in the length unit of the file
  (`mrf-cad/src/mrfoundry/cad/step_open_joints.py`, `widest_open_joint`).

Separate bodies that only touch (a riser standing on a face of the casting, a sleeve around a riser)
are checked for watertightness one by one, so they do not cause this warning. An STL file rounds its
coordinates, so touching bodies can cross in it by a tiny amount; that does not count as an overlap.
A round body that lies on a flat face can still be reported as overlapping, and so can touching
bodies in a text STL file with few decimals (four or fewer, in mm). An inverted body among
them gives the "closed but its normals point inwards" warning below. The same holds for voids that
meet, such as two cores that share a whole face. Overlapping bodies that share an edge, such as two
bars of a frame that meet at a corner, are checked one by one, too, and give the warning about
bodies that overlap. Some models are still reported only as not watertight, although each body and
void is closed: the same body or void stored twice, an inverted body that shares a whole face with a
correct one, overlapping bodies that share all edges around a face, such as two cylinders of
different height on the same base circle, and a few models in which several bodies and several voids
touch each other. Join such bodies, or such voids, into one in CAD.

In a STEP file this concerns only bodies that are stored as loose surfaces, and voids of one solid.
Each solid is checked on its own, so a solid that is stored twice, and two solids that share all
edges around a face and overlap, give the "Separate bodies of the model overlap; ..." warning below,
and the analysis runs. See [Warnings](../desktop-app.md#warnings).

### Other import warnings

The import still succeeds. These are warnings, not errors (`surface_mesh.py`,
`ImportWarningCode`; panel texts in `mrf-app/src/mrfoundry/app/i18n/mrfoundry_app_pl.ts`, source
column):

- "Some triangles of the surface faced the other way than their neighbors and were turned at
  import. ..." The analysis uses the repaired surface, the same for the volume, the voxel grid and
  the modulus; the file is not changed. The tooltip of the warnings and the command line give the
  number of triangles. In a closed part of the surface, neighbors fix each other's orientation, but
  not which side is the outside: the import takes the side that most of the area has in the file.
  For a part that contains, lies in or crosses another one, this side decides between cavity and
  metal. Then at least two thirds of its area must agree, and the tooltip and the command line give
  the size and the position of up to three such parts and say what they, and the parts inside them,
  were taken for: check them in CAD. The import does not turn a whole body or the
  wall of a cavity whose normals all point the wrong way. An older version left the overlap of two
  bodies empty in such a model, so analyze such a project again; the program
  [asks for it](#old-analyses).
- "Neighboring triangles have opposite orientation; the volume is unreliable. Where bodies overlap,
  the voxel grid is empty; ..." The import could not repair the orientation: too much of the area
  of a closed part of the surface faces each way, it has no inside and outside, or bodies share all
  edges around a face, so that the surface does not tell which body a face belongs to. Fix the
  triangle orientation in CAD and import the model again. A finer voxel spacing does not fill the
  overlap. The last sentence means the same as for a surface that
  [is not watertight](#the-surface-is-not-watertight).
- "The surface, or one of the separate bodies of the model, is closed but its normals point
  inwards, so the volume of the surface is wrong. Fix the orientation in CAD." Flip the normals
  in CAD. When all normals of the model are reversed, the analysis reads the model as if they
  were correct: a closed cavity inside a body stays empty. An older version filled it with
  metal, so analyze such a project again. If only some of the bodies are inverted, or if a cavity
  reaches out of its body, the cavity of an inverted body can still be filled with metal. A
  separate body that lies wholly inside a larger inverted one is taken for a cavity. In these
  cases correct the orientation before you use the results. The same text can appear when the model
  holds flat remains without any volume, for example two equal triangles back to back. The tooltip of
  the warnings and the command line then say that such a part is flat: its normals cannot be
  corrected, so delete it in CAD and import the model again.
- "Separate bodies of the model overlap; ..." The analysis uses the union of the bodies, but the volume of
  the surface counts the overlap more than once. There is one exception: a body whose normals point
  inwards counts as a void when about half of its triangles or more lie in another body. It is then
  cut out of the metal, so the volume is too small. `mrf import` and `mrf analyze` say how many of the
  overlapping shells count as voids. If one of them is meant as a body, reverse its normals in CAD; if
  it is meant as a void, leave it as it is. A
  body that lies completely inside another one may
  be a void or the space of a core whose normals point the wrong way: the program cannot tell them
  apart, takes it for metal and fills it, so the volume and the modulus are too large. In that case
  reverse its normals, so that they point into the void, and do not merge it, because merging
  deletes the void. If the import also reports normals that point inwards, correct those bodies
  first. Merge the other bodies in CAD if they form one casting, but keep the void: until they are
  merged, a void stays filled where two bodies overlap in it. Then import the model again.
- "The surface of the model runs through itself; ..." One closed body crosses itself, for example a
  swept bar whose last arm passes through the first. The volume and the mass are withheld, because
  the place where the parts cross counts twice. The **Casting model** panel withholds the surface
  area as well, because it would count faces inside the metal. Where the parts cross, the analysis
  counts the metal only once and leaves the faces inside it out of the cooling surface, as for the
  same part drawn as one solid. A cavity that crosses itself is treated in the same way. A cavity
  that lies where the parts cross is filled with metal, because the metal is there twice and the
  cavity only once. For such a body, the volume behind the modulus is counted in voxels, so on a
  coarse grid the modulus can be some percent off; the analysis says so in a warning, and warns
  again when the volume is more than 8 % off. Such a
  model takes much longer than a sound one. Examples from one computer: 20 s instead of 3 s with 170,000 triangles and 3 minutes
  instead of 16 s with 870,000, with up to twice the memory. With many long, narrow triangles it
  takes far longer still: 25 s with 15,000 triangles. A part can also be turned inside out, for
  example a sweep that twists over; its volume is then subtracted, and the analysis leaves that part
  out, so the modulus is wrong. A finer voxel spacing does not bring it back, and the automatic
  spacing does not try. A warning then says how much of the cooling surface has no metal on either
  side. Join the parts into
  one solid in CAD (a Boolean union, not only a common file), or repair the twisted part, and import
  the model again. The command line says how much volume counts wrongly. A crossing is not reported
  when it is smaller than 0.1 % of the volume of the body and also thinner than 0.5 % of its
  bounding-box diagonal, or so narrow that the test misses it: it looks along parallel lines, about
  1 mm apart for a casting of 300 x 300 mm and farther apart for a larger one, for a model of many
  bodies or for one with very many walls behind each other. Near these limits the volume in the
  message is rough. In a STEP file a crossing thinner than about 0.15 % of the bounding-box diagonal
  of the whole model is not reported either, even if its volume is larger than that: the triangles
  of a thin wall can be off by nearly as much.
- "The file declares its own length unit; the chosen unit was ignored." (STEP) Nothing to do: the
  unit of the file was used.
- "The file declares no length unit or inconsistent units; an assumption was made." (STEP) The
  panel shows this one text for four cases. The tooltip of the warnings and the command line
  (`warning: ...`) name the case (`mrf-cad/src/mrfoundry/cad/step_reader.py`):
  - `the model file declares no length unit; millimeters were assumed`: check "Size" in the Casting model
    panel. If it is wrong, the window has no way to choose a unit for a STEP file. Make the project
    on the command line with the right unit (`mm`, `cm`, `m` or `in`), for example
    `mrf import part.step --unit in -o part.mrcast`, and open that project in the app.
  - `the model file declares a length unit for some parts only; the parts without one were not converted
    ...`: the numbers of the parts without a unit, or their positions, were read as meters, so
    those parts may be 1000 times too large or too far away if the author meant millimeters.
    Check their size in CAD.
  - `the model file declares a length unit for some parts only; any numbers of the model without one, such
    as the positions of parts, were read in the unit of other parts ...`: for example, an assembly
    gives no unit for the positions of its parts. Check the size of the model and the distances
    between its parts in the 3D view.
  - `the model file declares different length units in different parts; ...`: each part was converted
    with its own unit.

  One file can give the last case together with one of the two before it; the panel then shows
  the text twice.
- "The file has bodies that are hidden in CAD; they were read as part of the casting. If they do not
  belong to it, delete them in CAD and export the model again." (STEP) A STEP file also holds the
  bodies that are switched off in CAD (an `INVISIBILITY` entity), for example an old version of the
  part or a tool body. The app cannot know whether such a body is material, so it keeps it: the
  volume and the modulus include it. The tooltip of the warnings and the command line give the number:
  `the model file has bodies that are hidden in CAD (N found); ...`. Each copy in an assembly counts. Look
  for the bodies in the 3D view. If they belong to the casting, there is nothing to do. A file can
  mark the body itself although only one copy of the component is hidden (files written with the
  OCCT library do so); N then counts all its copies. A body hidden in only one view of a drawing gives no warning
  (`mrf-cad/src/mrfoundry/cad/step_hidden_bodies.py`, `hidden_body_count`).
- "The file has a part with two shape representations in the same place; both were read. If they
  show the same part, the model has it twice: export the part again with only one of them." (STEP) A
  STEP file can store a part in several forms: its exact faces and a mesh of triangles, or the exact
  shape and a simplified one. When the file lists the same body in both forms, or links the triangles
  to the exact body, the part is read once and there is no warning. Otherwise the app cannot know whether the second form is the same part or
  another body, so it reads both. The volume is then too large, and the import can also say that the
  surface is not watertight or that bodies overlap. In that case do not repair the model: look in the
  export settings of the CAD program for the shape forms it writes, choose one, and export again. If
  the two shapes are different bodies, for example a pin in a recess, there is nothing to do. The
  tooltip of the warnings and the command line name the two:
  `the model file has a part with two shape representations in the same place (N found, first: ... and ...); ...`
  (`mrf-cad/src/mrfoundry/cad/step_repeated_shapes.py`, `overlapping_representations`).

### Solid not stored

- **The dialog shows:** "Solid not stored" after **File > New project from model...** with a STEP
  file, or after **File > Save as...** of a STEP model opened with **File > Open model...**: "The
  project \<name> was created, but the solid of the STEP model could not be stored in it, so the
  project cannot be exported to a STEP file:\n\<reason>". `mrf import` prints it as a `warning:`, see
  [STEP and the command line](#step-and-the-command-line).
- **Cause:** mostly the reason "The model is not a closed solid (an open shell or a surface)." The
  same reason appears when faces or shells lie outside a closed solid.
- **What to do:** look at the warnings in the Casting model panel first. With this reason the surface
  is usually open too, and then the model cannot be analyzed either, see
  [The surface is not watertight](#the-surface-is-not-watertight). In CAD, make every body a closed
  solid and delete loose faces and shells, then export the model again and create a new project from
  the new file. You can go on without the solid only if the panel does not say that the surface is
  open and you do not need **File > Export STEP...**.
- **Code:** `mrf-app/src/mrfoundry/app/main_window_project.py` (`on_project_created`).

## Opening and saving a project

"Cannot open project" says "The project \<name> could not be opened:\n\<reason>", and "Cannot save
project" says "The project \<name> could not be saved:\n\<reason>". As with a model, the reason in
the dialog is a short translated sentence, given under **The dialog shows** in each entry below.
The English message quoted under **Details** is under **Show Details...** in the dialog (as
`<ExceptionType>: <message>`), in the log file, and printed by `mrf` after `error:`. These
messages come from `mrf-project/src/mrfoundry/project/archive.py` and `migrations.py`; the
dialog texts from `mrf-app/src/mrfoundry/app/error_texts.py` (`describe_error`,
`describe_write_error`).

### The project is newer than the app

- **The dialog shows:** "The project was created by a newer version of mrFOUNDRY. Update
  mrFOUNDRY to open it."
- **Details:** `<file> uses project schema version N, but this version of mrFOUNDRY supports up
  to version M; update mrFOUNDRY to open it`
- **Cause:** the file was written by a newer release (`NewerSchemaVersionError`).
- **What to do:** install the newer release. If the project is still open in the window, first use **File > Save as...**
  with a new file name, as in [The project file is damaged](#the-project-file-is-damaged): it keeps
  the analyses that the window lists.

### The project cannot be upgraded

- **The dialog shows:** "The project was created by an unsupported version of mrFOUNDRY."
- **Details:** `<file>: no migration from project schema version N to N+1; this project file
  cannot be opened`
- **Cause:** an old file whose format has no upgrade path (`migrations.py`).
- **What to do:** there is no workaround in the app. Create a new project from the model.

### The project holds a STEP model that is refused today

- **The dialog shows:** "The STEP model in the project places a shape with a transformation that
  earlier versions of mrFOUNDRY read incorrectly. Any results stored in the project were calculated
  from a wrong shape: do not use them. Export the model again from CAD as one part, or without
  scaled or mirrored placements, and create a new project from it. See the details."
- **Details:** `STEP file places a shape with a transformation OCCT does not apply correctly (N
  found, first: ...); the geometry would be wrong: input/<file>` (`ModelImportError`, from
  `mrf-cad/src/mrfoundry/cad/step_damage.py`). It names the first such placement.
- **Cause:** the project was made by an earlier version of the program, which read such a STEP file
  without a message but with a wrong size, orientation or position of a part, or without that part.
  The analyses stored in the project were calculated from that wrong shape. The reason is explained
  in the table of [Opening a model](#opening-a-model).
- **For other reasons the dialog shows:** "The STEP model in the project was refused, because the
  shape read from it could be wrong or incomplete. Earlier versions of mrFOUNDRY did not refuse
  such a model, so any results stored in the project may come from a wrong shape: do not use
  them. Export the model again from CAD, as STL if STEP does not work, and create a new project from
  it. See the details." The details then start with one of these messages, each explained in the
  table of [Opening a model](#opening-a-model):
  - `STEP file has syntax errors`
  - `STEP file needs entities from its REFERENCE section`
  - `STEP file has geometry OCCT could not transfer`
  - `STEP file has solids of a type OCCT does not translate`
  - `STEP file has solids behind entities OCCT does not follow`
  - `STEP file has components whose shape is in another file`
  - `STEP file has faces that OCCT reads on the wrong side of their edges`
  - `STEP file has entity names OCCT cannot use`
  - `STEP file has N entities, but OCCT read M`
  - `the length unit of STEP file ... has an invalid conversion factor`

  An earlier version could leave out a part of such a model or read it with a wrong shape or size.
  It did not do so for every such file, so the stored results may also be right, but the program
  cannot tell.
- **`mrf report` does not notice it:** `mrf info`, `mrf analyze`, `mrf mesh`, `mrf hot-spots`
  and `mrf export-step` end with an error that gives the message above, but `mrf report` prints the
  stored numbers (volume, modulus and the others) without reading the model again, so it gives no
  warning. Do not rely on a report of such a project, nor on one you made before. To check an older project made from a STEP file, open it in
  the app or run `mrf info <project>`.
- **What to do:** export the model again from CAD, make a new project from it and run the analysis
  there. For a refused placement, export it as one part instead of an assembly, or without a scaled
  or mirrored placement. For the other reasons, follow the table. Do not use the old project or its reports any more.

### The STEP model of the project has another length unit today

- **The dialog shows:** "The STEP model in the project gives another length unit or scale today than
  the one stored in the project. An earlier version of mrFOUNDRY may have read the model in the
  wrong size, or another program may have changed the project file. Any results stored in the
  project may have been calculated in the wrong size: do not use them. Create a new project from the
  STEP file, check the size of the model there and run the analysis again. See the details."
- **Details:** `the project stores the casting model as 'mm' (scale to meters 0.001), but importing
  it again gives 'in' (scale to meters 0.0254); the project file is inconsistent or the model was
  changed, so it is not used in a different scale` (`StoredModelScaleError`, from
  `mrf-workflow/src/mrfoundry/workflow/model_import.py`). The units and scales are those of your
  project.
- **Cause:** the program compares only the unit and its scale, so it cannot tell which of these it
  is:
  - An early version misread the length unit of a STEP file and stored millimeters. When the file
    gives no uncertainty with its units, the casting was also read 1000 times too small, and so were
    the lengths in the stored results.
  - Another program changed the project file: the unit or scale stored in it, or the model.
- **`mrf report` does not notice it:** `mrf info`, `mrf analyze`, `mrf mesh` and
  `mrf hot-spots` end with an error that gives the message above. `mrf report` prints the stored
  numbers without reading the model again; at most it lists the warnings stored with the import.
  `mrf export-step` does not compare the unit, but it writes nothing when the solid stored in the
  project has another size than the model read today. Do not use a report made from such a project,
  nor a STEP file that an earlier version exported from it.
- **Projects in millimeters are not refused:** the early version also read a STEP file in
  millimeters without an uncertainty 1000 times too small, but the stored unit is then right and the
  project opens. The **Casting model** panel and `mrf info` show the size read today. The stored
  analyses get a notice that they were calculated in another size ([Old analyses](#old-analyses));
  a new analysis has the right size. If the import warnings in `mrf report` say that the file
  declares no length unit, create a new project from the STEP file as below: the solid stored in the
  old project may have the wrong size too, and a new analysis does not correct it. **File > Export
  STEP...** and `mrf export-step` refuse a solid of the wrong size.
- **What to do:** create a new project from the original STEP file (the project file is a ZIP
  archive with a copy in its `input/` folder), compare the size in the **Casting model** panel with
  the drawing, and run the analysis again. Do not use the old project or its reports any more.

### The project file is damaged

- **The dialog shows:** "The file is damaged or is not a valid mrFOUNDRY project."
- **Details** (examples): `<file> is not a valid .mrcast project file (damaged ZIP archive: ...)`;
  `<file> is damaged: casting model file '...' referenced in project.json is missing`; `<file> is
  damaged: results file '...' of a stored analysis referenced in project.json is missing`;
  `<file> is damaged: project.json is not valid JSON (...)`; `<file> is damaged: project.json has
  no schema_version`; `<file>: encrypted archive entry '...' is not supported`.
- **Cause:** the content of the file is wrong, for example an incomplete copy or a `.mrcast` edited
  with a ZIP tool (`CorruptedProjectError`). An error while reading the file is reported
  differently, see [The project file cannot be read](#the-project-file-cannot-be-read).
- **What to do:** if the project is still open in the window, do not restore a copy yet. **File >
  Save** fails with this same reason, but **File > Save as...** with a new file name writes a
  complete project with all analyses that the window lists. "Analyses not merged" then says that the
  damaged file could not be read; that is expected. If you close the window or open a project or a
  model without that, and the window lists analyses, the app asks "Unsaved changes": "The project file
  \<name> can no longer be read as a project, so perhaps only this window still holds the analyses it
  lists. Save the project under another name to keep them?" **Save as...** saves them to a new file,
  Discard drops them, and Cancel changes nothing. The app asks only after it has found the damage, for
  example when you analyzed, saved, exported or estimated a simulation. If the project is not open,
  restore the file from a copy; analyses made after that copy are lost.

### The project file cannot be read

- **The dialog shows:** "A file operation failed (disk, permissions, or the file is in use)."
- **Details** (example): `OSError: [Errno 5] Input/output error: '<file>'` (Linux). The number
  and the text before the file name come from the operating system. What Windows reports for such an
  error is **not verified**; if it reports that access is denied, the dialog shows "Access to the
  file was denied." instead.
- **Cause:** the disk or the network share failed while the app read the file (`OSError`). This says
  nothing about the content: the file itself may be intact.
- **What to do:** do not replace the file yet. Check the connection to the share or the disk, then
  try again. If it fails again, copy the file to another disk (from a share: to a local disk) and
  open the copy. Restore an older copy only if the file cannot be copied either. If the project is
  still open in the window, first use **File > Save as...** to write it to a new file: the copy does
  not hold your unsaved changes.

### The project is too large, or has an unsafe entry

- **The dialog shows:** "The project would be too large when unpacked." An entry whose name
  could leave the project folder is refused with "The project file contains unsafe paths and
  was not opened." (`UnsafeArchiveError`).
- **Details:** `<file> expands to N bytes, over the limit of M bytes`, or `... expands beyond the
  limit of M bytes (while reading '...')` (`ArchiveTooLargeError`).
- **Cause:** the limit on the uncompressed size is 2 GiB (`DEFAULT_MAX_UNCOMPRESSED_BYTES` in
  `archive.py`); it protects against decompression bombs.
- **What to do:** If the project is still open in the window, first use **File > Save as...**
  with a new file name, as in [The project file is damaged](#the-project-file-is-damaged): it keeps
  the analyses that the window lists.

### The analysis finished, but its result is too large to store

- **You see:** the dialog "Analysis could not be stored": "The analysis finished, but its result is
  too large to store in the project file: the project would hold X MB, over the limit of Y MB. The
  project file is unchanged and the result is lost." In `mrf analyze` and `mrf run` the same case is
  one line on stderr starting with `error: the analysis finished, but its result is too large to
  store in the project file`, with exit code 1 ([cli.md](../cli.md)). Sizes are in MB of 10^6
  bytes, so the 2 GiB limit reads as 2147.5 MB.
- **Cause:** the distance field, stored in the project, would take the content of the project
  (the model, the results of every stored analysis) over the 2 GiB limit above. The field is
  computed first and stored last, so the computed result is lost; the project file is not
  changed (`AnalysisTooLargeToStoreError` in `mrf-workflow/src/mrfoundry/workflow/distance_analysis.py`).
- **What to do:** run the analysis again with a coarser analysis resolution (a larger voxel
  spacing: "Explicit voxel spacing" in the dialog, `--spacing-mm` in `mrf`). `mrf` also has
  `--no-field`, which stores only the provenance and no distance field. The limit is not raised
  by the app.

### The analysis finished, but it could not be stored in the project

- **The dialog shows:** "Analysis could not be stored": "The analysis finished, but it could not be
  stored in the project \<name>:\n\<reason>\nThe result is lost." The reason is for example "Access
  to the file was denied." or "A file operation failed (disk, permissions, or the file is in use)."
- **Cause:** the distance field was computed, but the project file could not be written, for example
  because its folder is read-only, the disk is full or, on Windows, the project file itself is
  read-only. The file may also have been removed or damaged during the calculation; the app then
  leaves it as it is (`on_analysis_failed` in `mrf-app/src/mrfoundry/app/main_window_analysis.py`).
- **What to do:** it depends on the reason.
  - "The file was not found.": the file was removed or moved. Use **File > Save** first: it writes
    the project of the window to the same place again. If the folder is gone too, use **File > Save
    as...**. Then run the analysis again. A file that was only moved or renamed stays at its new
    place, so you then have two copies.
  - "The file is damaged or is not a valid mrFOUNDRY project.": use **File > Save as...** with a new
    file name first, as in [The project file is damaged](#the-project-file-is-damaged). Then run the
    analysis again.
  - Any other reason: remove the cause (make the folder or the file writable, free some disk
    space), then run the analysis again.

  If the file is gone or damaged and you do not save first, the next **Analyze** stops with
  "Analysis failed" and the same reason.
- **If the dialog is "Cannot show analysis"** and says "The analysis finished and was stored in the
  project \<name>, but the project could not be read back", read what the dialog says next. If
  it says that **File > Save** would be refused, the file can no longer be read as a project, for
  example because it was damaged right after the save. Then use **File > Save as...** with a new file
  name, as in [The project file is damaged](#the-project-file-is-damaged), and run the analysis again
  there.

  In all other cases the result is not lost. Do not run the analysis again: open the project again
  to see it. If the window lists earlier analyses, the dialog says to save the project first (**File
  > Save**): another program may have replaced the file by an older one, and saving puts back the
  analyses that it lacks. If you do not save, the app asks "Unsaved changes" before it opens a
  project or a model, creates a new project or closes: Save keeps the earlier analyses, Discard
  drops the ones that the file lacks. **File > Export report...** asks too, because the report is
  made from the file: "Save and export" gives a report with all analyses listed in the window,
  "Export saved version" one without those that the file lacks. If the save fails too, for example
  because the file is in use, choose Cancel when the app asks, remove the cause and save again
  before you open the project.
- **If the dialog is "Analysis may not be stored"** and says "The analysis finished, but the program
  failed while it stored the result in the project \<name>", the memory ran out (reason "Not enough
  memory. ...") or the calculation stopped unexpectedly during the save (reason "The computation
  process stopped unexpectedly. ..."). The project file is complete, with or without the new result.
  Open the project again to see which, after saving it if the dialog says so, for the same reason as
  above; if the result is missing, close other programs and run the analysis again.

### No new analysis

- **The dialog shows:** "No new analysis": "The project file now holds another casting model than
  the one shown, so there is no new analysis. Reopen the project, then analyze again." If the
  window lists analyses, it is: "The project file now holds another casting model than the one
  shown, so there is no new analysis. To keep the analyses listed in this window, first save the
  project under another name (File > Save as), then analyze again. Opening the project again without
  that drops them."
- **Cause:** another program replaced the project file by a project of another casting model while
  the window had it open. The app leaves that file as it is (`_project_replaced_text` in
  `mrf-app/src/mrfoundry/app/main_window_analysis.py`).
- **What to do:** if the window lists analyses, only the window still holds them. Use **File > Save
  as...** with a new file name: the new file holds them, and the window goes on with it. Right after
  this save, "Analyses not merged" says that the analyses of the other casting model are not in the
  new file; that is expected. Then analyze again. **File > Save** does not help, see [the next
  entry](#save-says-the-file-holds-another-casting-model). If you close the window or open a project or
  a model without that, the app asks "Unsaved changes": "The project file \<name> now holds another
  casting model, so only this window still holds the analyses it lists. Save the project under another
  name to keep them?" **Save as...** saves them to a new file, Discard drops them, and Cancel changes
  nothing.
  Without analyses in the window, open the project again to work with the other casting model.

### Save says the file holds another casting model

- **The dialog shows:** "Cannot save project" after **File > Save**, with the reason "The file on
  disk now holds another casting model, so it was not overwritten." If the window lists analyses, the
  reason is "The file on disk now holds another casting model, so it was not overwritten. To keep the
  analyses listed in this window, save the project under another name (File > Save as)."
- **Details:** `the file holds another casting model than the open project '<name>'; its
  analyses cannot be merged` (`mrf-workflow/src/mrfoundry/workflow/project_merge.py`,
  `ProjectMismatchError`).
- **Cause:** the file at that path was replaced by a different project after you opened yours.
  Save also shows "Cannot save project" when the file cannot be read (with the reasons of the
  entries above) or written (for example "Access to the file was denied." or "A file operation
  failed (disk, permissions, or the file is in use)."). **File > Save as...** to a new file still
  saves, then warns "Analyses not merged" with "The project was saved as \<new>, but the open file
  \<old> now holds another casting model, so its analyses are not in \<new>.", because analyses
  another program added to the open file cannot be taken over. The English **Details** message
  above is under **Show Details...** of that warning and in the log file.
- **What to do:** do not overwrite the other file. Use **File > Save as...** with a new file name to
  keep your work in a new project. If the window lists analyses, or a setting is not saved, the app
  asks before it closes or opens something else, and offers **Save as...** there too.

### The folder of the project is gone

- **The dialog shows:** "Cannot save project" after **File > Save**, **File > Save as...** or
  **File > New project from model...**, with the reason "The folder \<folder> was not found. Create
  the folder or choose another file."
- **Details:** `cannot save the project: its folder '<folder>' does not exist: '<file>'`
  (`FileNotFoundError`).
- **Cause:** the folder was deleted, moved or renamed after you opened the project or chose the
  file. No project file is written.
- **What to do:** create the folder again and repeat the command, or write the project to another
  folder: after **File > Save**, use **File > Save as...**.

### Save says that another program changed the project file

- **The dialog shows:** "Project file changed" after **File > Save**, **File > Save as...** or an
  action that saves first (for example **Analyze**), with one or more settings and their values
  in the window and in the file.
- **Cause:** the mold top, the parting plane, the alloy or the project name was changed in the
  file while the window had it open (for example by `mrf set-mold`, `mrf set-alloy` or a second
  window), and you changed the same setting in the window to another value. Nothing is written
  before you answer.
- **What to do:** "Save this window's version" saves your values. To keep both versions, press
  Cancel and use **File > Save as...** with a new file name; the open file then keeps its values.
  See [Saving](../desktop-app.md#saving-and-the-mrcast-file).

### The app says that project settings changed

- **The dialog shows:** "Project settings changed" after **Analyze**, **File > Save**, **File >
  Save as...** or another action that saves first: "Another program changed the project file
  \<name> while it was open here. The window now uses the settings of the file:", then each setting
  with its value before and now.
  If analyses were lost as well, "Analysis not stored" or "Earlier analyses not stored" gives the
  same text.
- **Cause:** another program (for example `mrf set-mold`, `mrf set-alloy` or a second window) wrote
  the project file after this window last read or saved it. The values of the file win, also over
  values you had saved here before (`mrf-app/src/mrfoundry/app/main_window_settings.py`,
  `changed_settings`).
- **What to do:** if the new values are right, nothing. Otherwise close the other program or let it
  finish, set the mold top, the parting plane or the alloy again and save. Running the analysis
  again does not restore them. The window cannot clear a mold top or an alloy that was not set
  before. Check the gating inputs, whose heights belong to a mold top.

### Save as says the casting model could not be imported

- **The dialog shows:** "Cannot save project" after **File > Save as...** of a model opened with
  **File > Open model...**, with the reason "The casting model could not be imported. See the
  details."
- **Details:** one of two messages (`ModelImportError`, from
  `mrf-workflow/src/mrfoundry/workflow/model_import.py`, `create_project_from_import`):
  - `<path> changed after it was imported; import it again`: the model file was changed since
    it was opened, for example exported again from CAD to the same path.
  - `<path> cannot be read after it was imported (<reason>); import it again`: the model file
    is gone (deleted or moved; the reason is then `No such file or directory`) or cannot be read.
- **Cause:** Save as stores the model as it was when it was opened, and checks that the file
  still holds it. No project file is written. **File > New project from model...** runs the
  same check right after its import, so it can show the same dialog only if the file changes
  or disappears in that short time.
- **What to do:** open the model again with **File > Open model...** (it reads the file as it
  is now; open it from where it is now, or restore it first if it was deleted), check it, then use **File > Save as...** again. Or create the project at once with
  **File > New project from model...**.

### Old analyses

An analysis stored before the solidification modulus existed shows "Solidification modulus: not
computed (stored before it was added)" in the Distance field panel. Run **Analysis > Analyze**
again to get the modulus; the old entry stays in the list. In the report the same case reads
"not computed (analysis stored before the modulus)" ([report.md](../report.md)). A project
saved before the mold top and parting plane existed shows them as "not set" (`mrf info`: `mold
top: not set`).

A warning sign (⚠) after a modulus in the Project panel means that the modulus should not be used, or
that a newer version of mrFOUNDRY computed it. For a newer version the tooltip of the modulus says to
update mrFOUNDRY. The other reasons are a model in another size, an older modulus method and triangles
that face the wrong way; the notes below explain them. For these the tooltip also says what to do: run
the analysis again, or show the current analysis that the project already holds. It gives every reason
that applies.

The notes below ask for a new analysis only when the project holds no current one with a distance
field. Otherwise they end differently and name it: "The analysis in row 1 of the Project panel
(2026-12-28 10:00) is current: show that one instead." Click that row. The notes of `mrf info` and the report
then say `analysis 1 is current`, and the warning of `mrf hot-spots` ends with
`analysis 1 is current; use --analysis 1`. No new analysis is needed then.

The note "Calculated with the model in another size: the voxel grid measures 0.1016 × 0.2032 × 0.3048
mm, the model as it is read today 101.6 × 203.2 × 304.8 mm. Do not use the results. Run the analysis
again." (the same first warning in the Feeding zones panel, `mrf info` and `mrf hot-spots`): an early
version of the program read some STEP files 1000 times too small, and the analysis was calculated in
that size. When the hot spots cannot be found in it, the error gives the same text. All its lengths, areas, volumes and moduli are wrong. Compare the size read today with the
drawing and run **Analysis > Analyze** again (or `mrf analyze`). A finer voxel spacing does not help,
and **Check convergence (h/2)** does not run for such an analysis. A new analysis does not correct the
STEP solid stored in the project: to export it, create a new project from the STEP file. The report
does not read the model, so it only says that the model may have been read in the wrong size, when the
stored warnings say that the unit of the STEP file was assumed and the size is implausible.

The note "Computed with an older modulus method (v3, current v4); run the analysis again": the
analysis was computed with an earlier version of the modulus method. Run **Analysis > Analyze** again (or `mrf analyze`) to compute it with the current
method. The stored result is not changed until you do.

The note "Computed with an older distance analysis (v5, current v7); run the analysis again", or a
warning about it with the hot spots: the stored distance field was made by an earlier version of the
program, and what is found in it (the hot spot radii, the shape factors, the feeding zones and their
moduli, the necks, the feeding routes and the padding advice) can be wrong. Where a body runs
through itself, the modulus of a zone can be far off, not only by a few percent. Run **Analysis >
Analyze** again (or `mrf analyze`) and find the hot spots in the new analysis.

The note "Computed with an older distance analysis (v5, current v7), before the program turned
triangles that face the wrong way at import; ...", or a warning about both with the hot spots (`mrf
info` and the report show two notes instead; the tooltip of a modulus with a warning sign (⚠) too):
some triangles of the model face the other way than their neighbors, and an earlier version of the program left the overlap of two bodies of such a
model empty in the voxel grid. The modulus, the hot spots and the necks can then be wrong, for
example a modulus that is too small. Run **Analysis > Analyze** again (or `mrf analyze`): the import
now turns such triangles where it can. When it can, the desktop app and `mrf hot-spots` leave out
the stored advice to repair the orientation in CAD; the report still shows it. Follow the advice of
the stored warnings to repair the orientation in CAD only when the new analysis gives it too: then
the import could not turn them, and the results stay unreliable.

The note "Stored before a check of the voxel grid was added, so a warning can be missing; the missing
check does not change the numbers. Run the analysis again.", or the same as the first warning with
the hot spots: the warnings about the voxel grid are stored with the analysis, and the program has
learned to warn about more since. The missing check does not make the stored numbers wrong. Run
**Analysis > Analyze** again (or `mrf analyze`) to see whether the new analysis has a warning that
this one lacks. Its numbers can still differ a little or, with another automatic voxel spacing, more.
The note names a current analysis only when that one has all checks. It is left out where another
note about the version or the size of the analysis is shown, because one new analysis is enough for
both. The Feeding zones panel and `mrf hot-spots` have no note about an older modulus method, so they
can show this one while the Distance field panel, `mrf info` and the report show the one about the
modulus method.

The Distance field panel, the Feeding zones panel, the tooltip of a modulus with a warning sign (⚠),
`mrf info`, `mrf hot-spots` or the report says that a result comes from a newer version of mrFOUNDRY:
a later version of the program saved the project. Update mrFOUNDRY. To run the analysis again in the
older program would only add a result of its older method. The Feeding zones panel and `mrf hot-spots`
say it only about the distance analysis, not about the modulus method; the tooltip says it only about
the modulus method.

## Analysis

"Analysis failed" says "The distance field could not be computed:\n\<reason>". The reason in the
dialog is a short translated sentence (`mrf-app/src/mrfoundry/app/error_texts.py`,
`describe_error`). The English message of the code is under **Show Details...** in the dialog and
in the log file. `mrf analyze` and `mrf run` print the same message after `error:`, except for the
cell-limit messages: they keep the text before the first `;` and replace the hint about
`max_cells` with `; use a coarser --spacing-mm` when `--spacing-mm` was given, or with
`; try giving the voxel spacing with --spacing-mm` when it was not
(`mrf-app/src/mrfoundry/app/cli_analysis.py`, `_cell_limit_text`). For example:
`error: the grid would have N cells, more than max_cells=100000000; use a coarser --spacing-mm`.
`mrf hot-spots --convergence` has a text of its own for the finer grid of the check (h/2): it
prints the results at h, then an `error:` line that asks for a coarser analysis or a run without
`--convergence` (`cli_hot_spots.py`, `_convergence_cell_limit_text`; see
[cli.md](../cli.md#mrf-hot-spots)).
When the field was computed but the project could not be written, the dialog is "Analysis could not
be stored" instead; see
[the entry above](#the-analysis-finished-but-it-could-not-be-stored-in-the-project).

| The dialog shows | English message (details, log) | Cause and what to do | Code |
| --- | --- | --- | --- |
| "The computation process stopped unexpectedly. A lack of memory is a possible cause. If so, a coarser resolution or closing other programs can help." | `the computation stopped unexpectedly (exit code N)`; on Linux also the signal, for example `signal SIGKILL, possibly the system's out-of-memory killer` | The system or another program ended the process that computes, or it crashed. The program cannot tell which. If the dialog is "Analysis may not be stored", the process ended while the result was being stored: do what the dialog says first, see [the entry above](#the-analysis-finished-but-it-could-not-be-stored-in-the-project). Otherwise close other programs and run the step again; if it stops again, analyze with a larger voxel spacing. **Find hot spots** and **Check convergence (h/2)** can give this reason too. | `mrf-app/src/mrfoundry/app/solver_process.py` (`JobCrashedError`) |
| "The model is not a closed solid, so it cannot be analyzed. Repair it in CAD first." | `voxelization needs a watertight surface mesh; repair the model in CAD first` | Open surface; see above. | `mrf-mesh/src/mrfoundry/mesh/voxelization.py` (`OpenSurfaceError`) |
| "The calculation stopped, because parts of the model take away more material than there is: voids overlap, a void reaches out of its body, a part runs through itself, or a body is turned inside out and counts as a void. In CAD, join voids that overlap into one, keep every void inside its body, repair parts that run through themselves and turn bodies that are inside out. Then import the model again." | `parts of the model take away more material than there is on this voxel grid: voids overlap, a void reaches out of its body, a part runs through itself, or a body is turned inside out and counts as a void; in CAD, join voids that overlap into one, keep every void inside its body, repair parts that run through themselves and turn bodies that are inside out, then import the model again` | Every void takes its volume away once, so the overlap of two voids is taken away twice. In a part with thin walls this can be more than all its metal. A body whose normals point inwards and that lies half or more in another body counts as a void of it, and takes its volume away too. Another voxel spacing can avoid the message, but the volume is wrong at every spacing. | `mrf-mesh/src/mrfoundry/mesh/errors.py` (`NegativeMaterialError`) |
| "The voxel grid would exceed the cell limit at this resolution. Enter a coarser voxel spacing." | `the grid would have N cells, more than max_cells=100000000; use a coarser spacing or raise max_cells` | The explicit voxel spacing in "Analysis resolution" is too small for this model. Enter a larger spacing, or untick it for the automatic spacing. The app and `mrf` do not let you raise the limit of 100 million cells. | `mrf-mesh/src/mrfoundry/mesh/generate.py` (`MAX_CELLS`, `CellLimitError`) |
| "The model is too thin or too large for the voxel grid cell limit, so the automatic voxel spacing found no usable resolution. Try entering a voxel spacing explicitly." | `no voxel center lies inside the solid even at the finest spacing allowed by the cell limit; give spacing_m explicitly or raise max_cells` | The automatic estimate found no voxel inside the solid (a very thin model). Give an explicit spacing or the thinnest wall. | `generate.py` (`CellLimitError`) |
| "The file was not found." | `[Errno 2] No such file or directory: '<path>'` (`mrf analyze` prints `project file not found: <path>` instead) | The project file was moved, renamed or deleted while the window had it open. **Analyze** reads the model from this file. Use **File > Save**: it writes the project of the window, with its analyses, to the same place again. If the folder is gone too, use **File > Save as...**. Then analyze again. A file that was only moved or renamed stays at its new place, so you then have two copies; or open the project from there instead, but then analyses that only the window holds are lost. | `mrf-project/src/mrfoundry/project/archive.py` (`load_project`) |
| "The file is damaged or is not a valid mrFOUNDRY project." | one of the messages under [The project file is damaged](#the-project-file-is-damaged) | The project file was damaged or overwritten while the window had it open. **File > Save** fails with the same reason. Use **File > Save as...** with a new file name, then analyze again. | `archive.py` (`CorruptedProjectError`) |

Not an "Analysis failed" reason: if a field of the "Analysis resolution" dialog is not a
positive, finite number, the dialog stays open and shows "Invalid length: enter a positive
number, for example 2.5." under the fields; no analysis starts. Correct the number or press
Cancel (`mrf-app/src/mrfoundry/app/analysis_resolution.py`).

### Analysis warnings

These do not stop the analysis. The Distance field panel lists them and the status bar counts
them: "Distance field ready. Voxel spacing ... mm, warnings: N." The numbers they concern are not
reliable. Each text names the remedy, except the one about the maximum distance (texts: `i18n/mrfoundry_app_pl.ts`, source column):

- "Only N voxels across the thinnest wall (at least M are needed); the distance field may be
  inaccurate. Give a finer voxel spacing." This helps with an estimated wall and with one that you
  gave. It is not possible at the cell limit, see the next point.
- "The cell limit forces a coarser voxel spacing of X mm." The model is too large for the
  requested resolution (limit: 100 million cells). A noticeably finer spacing is then not possible,
  also not by hand, so the other warnings say "The cell limit does not allow a finer voxel spacing." instead of
  advising one. Only the text about separate bodies that nearly touch (below) has a sentence of its
  own when the gap is too narrow for the limit. A slot in one body, or a gap between bodies that hides
  a thin wall, can be the reason why the program looked for such a fine grid. If it is not meant,
  close it in CAD.
- "The thinnest-wall estimate is unreliable: it did not settle when the voxel grid was refined.
  Give the thinnest wall thickness or the voxel spacing explicitly." Tick one of them in
  "Analysis resolution". When the cell limit set the grid, the text is "The thinnest-wall estimate is
  unreliable: the cell limit stopped the refinement of the voxel grid. Give the thinnest wall
  thickness explicitly.", because a finer spacing is not possible there.
- "There was not enough memory for the finer grid that unclear hot spots may need, ..." The analysis was
  finished on its first grid. Close other programs and run it again, or check the hot spots with a finer
  voxel spacing of your own that fits the memory.
- "The maximum distance can be too small by up to X mm (Y of a voxel edge)." The search for the
  largest sphere inside the casting ended early. This can happen in curved walls of constant thickness,
  such as pipes, and in flat walls split into very small triangles. A possible error of up to 0.05 of
  a voxel edge gives no warning. The error concerns only the maximum distance. There is nothing to
  correct.
- "Part of the solid is not resolved by the voxel grid: ..." Walls thinner than a voxel may be
  missing. Give a finer spacing or the thinnest wall.
- "Part of the solid is not resolved by the voxel grid: N % of its surface has no voxel outside the
  solid nearby ..." (gap check) A gap narrower than a voxel is closed on the grid, which joins the
  metal on both sides, and an estimated thinnest wall reads "not determined". A finer voxel spacing
  helps. If you give a voxel spacing, the thinnest wall does not change the grid. If you do not, a
  thinnest wall too thin for a grid of about 1 million cells makes the grid finer, so another value
  can close or open the gap; still, enter only the real thickness, and give a voxel spacing if the grid has to be finer. Next to a slot in
  one body the distances are measured to the faces of the slot and are right. Bodies that touch on a
  curved face can give this warning too, because their surface meshes leave narrow slits between
  them: merge them in CAD. A gap between two separate bodies is not counted in N. It gives the
  warning "Separate bodies of the casting model nearly touch ..." instead.
- "Bodies of the model that touch or overlap meet in a sharp notch or leave slits between them,
  narrower than one voxel diagonal (D mm) ..." The distances of the whole casting, also far from the
  notch, are then measured to voxel centers outside it and not to its surface. They can be too large
  by up to about one voxel diagonal, and by more next to gaps, holes, voids and notches that the
  grid does not resolve, because the metal on both sides may count as one. In a notch sharper than
  about 45 degrees, a finer spacing makes the error smaller but does not bring the distance to the
  surface back: next to its edge the notch is narrower than any voxel. If the bodies form one
  casting, for example a riser cut to the round of a cylinder, merge them in CAD. Analyses stored by
  earlier versions have this warning for bodies with a gap between them too, and it then starts with
  "Separate bodies of the model lie less than one voxel diagonal (D mm) apart, or touch or overlap
  ...". Those bodies now get the next warning instead.
- "Separate bodies of the casting model nearly touch but have a gap between them (pairs of bodies:
  N) ..." Two bodies are closer than two voxels. Often a riser was drawn as a body of its own and
  does not quite reach the casting. For each pair, for the eight narrowest gaps at most, the text
  gives the gap, a place in the coordinates of the model and what the grid makes of it:
  - *Joined by the grid:* a voxel of one body touches a voxel of the other. Every analysis then
    takes the two for one casting: a neck or a feeding route between them can run through the mold,
    a hot spot of one can be hidden by the other, and an estimated thinnest wall can read "not
    determined".
  - *Joined through another body:* the grid joins both to another body, or to a chain of them,
    and so makes one casting of them. Their own gap can be open on the grid.
  - *Kept apart:* the grid does not join them. A riser does not feed the casting across the gap.
    A body so thin that no voxel center lies in it is missing from the grid and also counts as
    kept apart.

  In a STEP model the text can add that the modulus takes a narrow gap for contact. The entry about
  the error of the facets, below, explains it.

  Which of these it is depends on where the voxel centers lie, so it can change with the voxel
  spacing. When a gap is narrower than one voxel diagonal, the text also says that the distances of
  the whole casting can be too large. That is so when the bodies face each other across the gap, and
  not when they only come close at an edge or a corner. If the bodies belong together, close the gap
  and merge them in CAD. If the gap is meant, a voxel spacing smaller than the narrowest gap surely
  keeps the bodies apart. For a very narrow gap in a large model, such a grid needs more cells than
  the limit of 100 million. The text then says "If the gap is meant, no voxel spacing within the cell
  limit is sure to keep the bodies apart: close the gap, or accept that the grid joins the bodies."
  A coarser grid can keep them apart by chance. When the grid joins no bodies and only the distances
  can be too large, a spacing that is just smaller than the gap does not help. The text then says
  "If the gaps are meant, give a voxel spacing of at most \<spacing> mm: ...", with the spacing whose
  voxel diagonal is smaller than the narrowest gap: a little less than the gap divided by 1.73. If
  such a grid needs more cells than the limit, the text says that no voxel spacing within the limit
  is sure to do it: close the gap, or accept that the distances can be too large. Bodies that touch
  or overlap are one casting already and do not give this warning.

  Without a given spacing, the program does not refine a grid of 1 million cells or more only to
  open such a gap. So it usually joins a riser that stands 0.2 mm above its casting, and this
  warning says so. The modulus still counts both sides of the gap as cooling area. The joint can
  hide a thin wall, such as a thin plate under a block. So when bodies are joined and the model has a
  place thinner than the estimated wall, anywhere, the program refines the grid as for a slot, up to
  the cell limit if needed. A pin or rib clearly lower than it is wide does not count for
  this. It has a warning of its own, unless it is too low for the grid. The program also refines when
  the triangles are not consistently oriented.
- "The voxel volume was not checked against the model: the triangles of the surface mesh are not
  consistently oriented ..." The import could not repair the orientation, see
  [Other import warnings](#other-import-warnings). Fix it in CAD. A finer spacing does not fill
  an overlap of bodies. Unless you gave the thinnest wall, the warning adds that thin sections were
  not checked either: thin parts can be missing from the grid, and an estimated thinnest wall can be
  too large.
- "N % of the surface lies on sections with fewer voxels across them than required ..."
  (thin-section check) The distance field there and the thinnest-wall estimate are unreliable.
  Give the spacing that the warning names, or a finer one, or the thinnest wall. An analysis
  stored by an earlier version names no spacing; run **Analysis > Analyze** again to get one.
- "Only N voxels across the smallest dimension of the model (at least M are needed); the
  distance field is unreliable. Give a thinnest wall no thicker than the model, or a finer voxel
  spacing." Enter a thinnest wall that is not thicker than the model, or a finer spacing, in
  "Analysis resolution".
- "The given thinnest wall of W mm is thicker than the model (E mm at its smallest dimension), so
  it cannot be its thinnest wall. Give the thinnest wall of the model itself." The thinnest wall
  entered in "Analysis resolution" is larger than the smallest dimension of the model.
- "The solidification modulus is unreliable: the voxel volume differs from the volume of the
  model by P % ..." Give a finer spacing.
- "The solidification modulus cannot be checked: the triangles of the surface mesh are not
  consistently oriented, so the volume of the model is not known and the voxel volume has no
  reference volume. Repair the model." The modulus is shown, but nothing tells how far the voxel
  volume in it is from the volume of the model. The import could not repair the orientation. Fix it
  in CAD, see [Other import warnings](#other-import-warnings); a finer spacing does not help.
- "Size a riser from N mm or more, not from the solidification modulus V/A = M mm ..." or "Size no
  riser from the solidification modulus: more than 1 % of the cooling surface is on walls that the
  voxel grid does not resolve ..." Walls thinner than a voxel are in the modulus with their metal and
  their surface, and a thick part beside them freezes later than that modulus says. Size the riser
  from the N of its zone or more, or give a finer spacing.
- "Size no riser on this voxel grid, also not from the solidification modulus: N % of the metal has no
  voxel ..." The grid is too coarse to tell the modulus of the thick part. Give a finer spacing.
- "The solidification modulus may be too large: up to N % of its cooling surface has no voxel of the
  casting nearby ..." Walls thinner than a voxel are missing from the cooling area. The modulus can
  be up to N % lower than the value shown. Give a finer spacing.
- "The solidification modulus is unreliable: up to N % of its cooling surface has no voxel of the
  casting nearby ..." The triangles of the model are not consistently oriented. Where bodies overlap,
  the voxel grid is empty, so both metal and cooling surface can be missing and the modulus can be
  too large or too small. Repair the orientation in CAD, see
  [Other import warnings](#other-import-warnings). A finer spacing does not fill an overlap; it only
  brings back walls thinner than a voxel.
- "Up to N % of the cooling surface of the solidification modulus has no voxel of the casting nearby
  and is not counted, because it has no metal on either side, ..." A finer spacing does not
  change this. If a part of the model is turned inside out, the modulus is wrong there: repair the
  part in CAD, see [Other import warnings](#other-import-warnings). Where voids overlap, or a void
  reaches the outside of its body, that surface does not cool the casting, and leaving it out is right.
- "N % of the cooling area lies in gaps narrower than a voxel between bodies that the voxel grid
  joins. ..." The program cannot tell a real narrow gap from two bodies that touch along a curved
  face, such as a round neck in its hole, so it gives two moduli. If the gap is real, the modulus
  shown is right, as far as the gap is concerned. If the bodies touch there, the one shown is too small: 18 % for a neck of 35 mm
  radius in a 50 mm plate. The other one leaves out that area. It is no limit: it is too large if
  some of the gaps are real, and too small if parts of them are wider than a voxel, as on a coarse
  STL file or a fine grid. Do not size a riser by either. Join the bodies into one in the CAD
  program, or draw the neck so that it reaches into the casting, without a hole for it, and run the
  analysis again. A finer spacing does not correct this. Where the gaps are wider than a voxel in
  most places there is no warning, so its absence does not prove that the bodies are joined. The
  modulus of a feeding zone next to such a gap is too small in the same way, without a warning of
  its own.
- "An older modulus method warned of cooling area in closed gaps between bodies of this model. ..."
  stands with the feeding zones of an analysis that an earlier version stored. The zones have the
  modulus of today, so the values of the old warning do not fit them. Run the analysis again.
  When the project already holds a current analysis, the warning names that one instead: show it (in
  `mrf hot-spots` use `--analysis` with its number). Its own warnings say whether wider gaps are
  left.
- "N % of the surface lies in gaps between bodies that are no wider than the error of
  the facets of this model. ..." Only for STEP models. Two bodies that touch along a curved face get
  facets that do not fit exactly, with gaps up to a thousandth of the diagonal of the model between
  them. The program takes gaps that narrow for contact, so their surface does not cool. If a gap is
  real, the modulus shown is too large, and the warning gives the one with that surface. The
  warning comes when that surface is more than 1 % of the whole. The distance field and the
  feeding routes do not follow this rule: bodies that touch nowhere stay separate there, and the
  warning that they nearly touch can appear as well. That warning and those of the feeding routes
  then say both: no metal flows across the gap, but the modulus takes it for contact. Join
  bodies that belong together into one in the CAD program.
- "The volume of the solidification modulus is counted in whole voxels, ..." The modulus of the
  casting and above all those of its feeding zones are less certain. The warning gives the reason,
  for example voids that overlap: join them into one in the CAD program. In an analysis from before
  modulus method version 20 the reason can be that the model is drawn as several bodies; run the
  analysis again. See
  [How the volume is taken](hot-spots-and-feeding-zones.md#how-the-volume-is-taken).
- "The solidification modulus is typically right within N %, not exact: ..." The model is drawn as
  several bodies that overlap. If N is too large for your purpose, join them into one in the CAD
  program. A finer voxel spacing often makes N smaller, but not where faces lie almost in one plane.
- "The bodies of the surface mesh cannot be told apart. ..." Join the bodies of the model into one
  in the CAD program, or close the surface and repair the orientation of the triangles.
- "The surface of the casting is large for this voxel spacing: ..." The area of a small feeding zone
  and its modulus are less certain. A finer spacing does not help; a coarser one
  removes the warning, but the borders are then as coarse as its voxels.
- "The solidification modulus is undefined: ..." The casting or the zone has no voxel or
  touches no casting surface.
- "No voxel center lies inside the solid; the spacing is too coarse."
- "The model lies far from the origin compared with the voxel spacing: ..." The
  coordinates of the model are so large compared with the voxel spacing that rounding them, as an
  STL file does, may change which voxels lie inside the solid. Move the model nearer the origin in
  CAD, export it again and create the project again.
- "A section of about T mm next to a thicker one is not counted as a wall ..." When the message
  says that the voxels are small enough for that section, do not give T as the thinnest wall: with
  the automatic spacing that can make the grid coarser. Otherwise give the thinnest wall if that
  section matters. When the warning also says how much of
  the surface lies on such sections, a share just above the limit is a close case, and a small thin
  place can be the reason.
- "The metal is only about T mm thick at (x; y; z) mm ..." The thinnest-wall estimate misses that
  place, for example the metal under the tip of a drilled hole, between two crossing holes or in a
  small pin. When the message says that the grid is fine enough there, nothing has to be done for the
  grid. Otherwise look at the place in the model and give T as the thinnest wall if it matters:
  with the automatic spacing the grid then gets finer, as far as the cell limit allows.
  In both cases, look for other thin places before you trust the estimate: the message names one
  place, not every one. A wall that tapers can be thinner beside the place, and where bodies overlap
  a thinner place can go unnamed.

All of them, and the meaning of the numbers: [Warnings](../desktop-app.md#warnings),
[report.md](../report.md).

### Analyze, Save, Quit are grayed out

A job is running: opening, creating, saving or exporting a project, importing a model, the analysis,
Find hot spots, Check convergence (h/2), Feeding routes, the gating calculation, the estimate or the
run of a solidification simulation, or the reading of a results file of a simulation. Actions that
would conflict are disabled until it ends.

A simulation shows its progress in its own window, which can be behind the main window. The status
bar of the main window then says "The solidification simulation is calculating in its own window."
While a results file is read, it says "Reading a results file of a solidification simulation..."

An analysis, Find hot spots and Check convergence (h/2) can be stopped with the button **Cancel** in
the status bar ([Canceling a job](../desktop-app.md#canceling-a-job)), and a simulation or its estimate in its
own window; the other jobs cannot. Closing the main window meanwhile shows "Please wait until the current
operation has finished, then close.", or during a simulation "A solidification simulation is running.
Stop or cancel it in its window, then close.", or during its estimate "An estimate of the solidification
simulation is running. Cancel it in its window, then close." See
[Closing while the app works](../desktop-app.md#closing-while-the-app-works)
(`mrf-app/src/mrfoundry/app/main_window_solidification.py`, `is_busy`).

### Nothing is saved after the analysis

- **You see:** "Not saved: no project is open." and in the status bar "Without a project,
  analysis results are not saved."
- **Cause:** the model was shown with **File > Open model...**, or it is the demo solid.
- **What to do:** use **File > New project from model...** first.

### Another program replaced the project file while the result was being stored

- **The dialog shows:** "Analysis not stored": "The analysis finished, but another program replaced
  the project file \<name> while the result was being stored. The analysis shown is not stored in the
  project.\nRun the analysis again to store it." The Distance field panel says "Not stored in the
  project: run the analysis again to store it."
- **Cause:** another program (a second window or `mrf`) read the project file before the new result
  was stored and wrote it afterwards, so the file does not hold the result
  (`on_analysis_succeeded` in `mrf-app/src/mrfoundry/app/main_window_analysis.py`).
- **What to do:** the result is only on the screen, and neither **File > Save** nor **File > Save
  as...** stores it. **File > Save as...** and **File > Export report...** ask before they go on
  without it. Close the other program or let it finish, then run **Analysis > Analyze** again.

### Another program replaced the project file, and earlier analyses are gone from it

- **The dialog shows:** "Earlier analyses not stored" after **Analyze**: "Another program replaced
  the project file \<name>, and these earlier analyses are no longer in it:\n\<analyses>\nThey could
  not be stored again:\n\<reason>\nOnly this window still holds them. To store them, save the
  project. To go on without them, open the project again without saving." Each analysis is named with
  its date and voxel spacing. If settings changed as well, the dialog also names them. If the new
  analysis was lost as well, "Analysis not stored" gives the same text.
- **Cause:** another program wrote an older state of the project over the file, or somebody put a
  backup copy in its place. The app normally stores the missing analyses again without a dialog and
  says so in the status bar; here that write failed, for example because the disk is full
  (`_read_back` in `mrf-app/src/mrfoundry/app/analysis_worker.py`).
- **What to do:** remove the reason, then use **File > Save**. If the folder cannot be written,
  **File > Save as...** can write the project to another one. If the project would be too large with
  these analyses, no save can store them, and **Analyze** cannot start, because it saves first: open
  the project again without saving. The analyses in the file, the new one among them, stay there.

### "No distance field" or "Cannot show analysis"

"This analysis was stored without its distance field." means the analysis was made with `mrf
analyze --no-field`; run it again. "The stored distance field could not be read:" followed by a
reason mostly means that the results file of this one analysis is damaged. The project itself opens,
so you need no copy of it: run **Analysis > Analyze** again. The new analysis is added to the list,
and the damaged entry stays there. If the reason is "Not enough memory. Try a coarser resolution or
close other programs.", the file need not be damaged: close other programs and choose the analysis
again.

## Report

"Cannot export report" shows one of two sentences:

- "The project \<name> could not be opened:\n\<reason>" when the app cannot read the project file it
  makes the report from, for example because the file was deleted or damaged after you opened the
  project.
- "The report \<name> could not be written:\n\<reason>" for every other error, for example when the
  report file cannot be written.

The reason in the dialog is a short translated sentence (`error_texts.py`, `describe_error`,
`describe_write_error`). The English message (from `mrf-app/src/mrfoundry/app/report_export.py`,
given here in parentheses after the dialog text where the command has the same case) is under **Show Details...** in the dialog and
in the log file; `mrf report` prints it after `error:`.

- "The output file must differ from the project file." (`the report file must differ from the
  project file: <path>`). Choose another name.
- "The file was not found." after "The project \<name> could not be opened:" (`project file not
  found: <path>`). The report is made from the saved file; save the project first. If the window lists
  analyses, the app asks "Unsaved changes" before it drops them.
- "The folder \<folder> was not found. Create the folder or choose another file." after "The report
  \<name> could not be written:" (under **Show Details...**: `cannot write the report: its
  folder '<folder>' does not exist: '<report>'`; `mrf report` prints `output folder not found:
  <folder>`). The folder was deleted, moved or renamed. Create it, or export to another folder.
- "The file is damaged or is not a valid mrFOUNDRY project." after "The project \<name> could not be
  opened:". The window still holds the project: use **File > Save as...** to write it to a new file
  (see [Save as](../desktop-app.md#save-as)), then export again. See also [The project file is
  damaged](#the-project-file-is-damaged).
- "A file operation failed (disk, permissions, or the file is in use)." after "The project \<name>
  could not be opened:" (`[Errno 5] Input/output error: '<project>'`, for example). The disk or the
  network share failed while the project file was read; the file itself may be intact, so try
  again. The window still holds the project: if it fails again, use **File > Save as...** to write it
  to a new file on another disk, then export again. Save as then warns "Analyses not merged", because
  it cannot read the old file either. See [The project file cannot be
  read](#the-project-file-cannot-be-read).
- "The project file was replaced by another program. Reopen it, then export again." The file
  now holds another casting model than the window (`ProjectReplacedError`, app only; its details
  carry the message of [Save says the file holds another casting model](#save-says-the-file-holds-another-casting-model)).
  If the window lists analyses, only the window still holds them, and the reason is: "The project
  file was replaced by another program. To keep the analyses listed in this window, first save the
  project under another name (File > Save as), then export again. Opening the project again without
  that drops them." See also [No new analysis](#no-new-analysis). "Cannot export STEP" gives the
  same reasons.
- "The PDF report needs fonts, and this Qt platform has none installed." (`PdfFontsMissingError`,
  `mrf-app/src/mrfoundry/app/report_pdf.py`).
- `report file already exists: <path> (use --force)`. Only in `mrf report`; the save dialog of
  the app asks before it replaces a file.
- `the PDF report needs the Qt libraries, and one could not be loaded: <reason>`
  (`PdfQtMissingError`). Only in `mrf report` with a PDF output (`-o x.pdf` or `--format pdf`):
  the PDF is drawn with Qt, and a Qt library, or a system library it needs, could not be loaded.
  `<reason>` is the message of the loader, for example the name of a missing system library such
  as `libEGL.so.1`, or `No module named 'PySide6'` when PySide6 itself is not installed. The
  command prints this one line after `error:`, exits with code 1 and writes no file. Install what
  `<reason>` names, or write the HTML report instead (`-o x.html`), which does not need Qt.

The report shows the project as saved in its file. If it lacks something you just did (the mold
top, the parting plane, the alloy), save first.

`mrf report` does not read the casting model again. For a project made by an earlier version from a
STEP file that is refused today, it prints wrong numbers without a warning; see [The project holds a
STEP model that is refused today](#the-project-holds-a-step-model-that-is-refused-today).
It also prints the stored numbers when [the STEP model of the project has another length unit
today](#the-step-model-of-the-project-has-another-length-unit-today).

## Hot spots (`mrf hot-spots`)

`mrf hot-spots` finds the hot spots and feeding zones of a stored analysis. The options, an
example and the exit codes are in [cli.md](../cli.md#mrf-hot-spots); what the numbers mean is in
[hot-spots-and-feeding-zones.md](hot-spots-and-feeding-zones.md). The desktop app runs the step
too (**Analysis > Find hot spots**, see
[In the desktop app](hot-spots-and-feeding-zones.md#in-the-desktop-app)); this section is about
the command. Errors are normally one line on stderr starting with `error:` and exit
code 1; a wrong option gives the usage text and exit code 2, but a `--riser-zone` that is a whole
number but not a zone label gives one `error:` line without the usage text, also with exit code 2
(`mrf-app/src/mrfoundry/app/cli_args.py`:
`EXIT_ERROR`, `EXIT_USAGE`; `cli_hot_spots.py`).

### No distance field (after `--no-field`)

- **You see:** `error: no analysis of the project stored a distance field (it was run with
  --no-field); run 'mrf analyze' without --no-field`. With `--analysis N` for such an analysis:
  `error: analysis N stored no distance field (it was run with --no-field)`.
- **Cause:** `mrf analyze --no-field` stores only the provenance, and the hot spot step needs the
  field. Without `--analysis`, the command uses the last analysis that stored a field and skips
  the ones without.
- **What to do:** run `mrf analyze <project>` without `--no-field` (it adds a new analysis; the
  old one stays). If the field is too large to store, see
  [the entry above](#the-analysis-finished-but-its-result-is-too-large-to-store): use a coarser
  `--spacing-mm`, because a project without the field cannot be used here.
- **Code:** `cli_hot_spots.py` (`_select_analysis`).

### No analysis, or no such analysis number

- **You see:** `error: the project has no analysis; run 'mrf analyze' first`, or
  `error: the project has N analyses, no analysis M`.
- **Cause:** nothing was analyzed yet, or `--analysis` is beyond the list. The number is 1-based,
  as `mrf info` lists the analyses (`analysis 1:`, ...).
- **What to do:** run `mrf analyze`, or check the numbers with `mrf info <project>`.
- **Code:** `cli_hot_spots.py` (`_select_analysis`).

### A wrong option value, or a missing file

- **You see:** exit code 2 and the usage text, for example `mrf hot-spots: error: argument
  --min-prominence-mm: must be 0 or more and finite, got '-1'`; `argument --analysis: must be 1
  or more, got '0'`; `argument --analysis: not a whole number: 'x'`; `argument
  --min-prominence-mm: not a number: 'x'`. A `--riser-zone` that is a whole number but not a zone
  label gives exit code 2 and one line without the usage text: `error: riser zone 99 is not a zone
  label of the analysis (1 to N)`. For a wrong path: `error: project file not found:
  <path>` (exit code 1).
- **What to do:** correct the option or the path. The project errors of
  [Opening and saving a project](#opening-and-saving-a-project) also apply: the command opens the
  file with the same code, and it reads the casting model of the project again, so the reasons
  of [Opening a model](#opening-a-model) can appear too.

### It takes long, or runs out of memory

- **Cause:** the time and the memory grow with the voxels in the metal and with the cells of the
  whole box around the solid, so a thin or turned casting needs more than its metal suggests. Many
  triangles add time. On the measured shapes the step alone took 0.65 s (block, 1.0 x 10^6 voxels in
  the metal) to 30 s (thin turned housing, 8.1 x 10^7 cells in the box), on one Linux computer. A plate with 1 290 432 triangles took
  27 to 34 s on another, faster one, and 36 s in the window. The memory
  estimate for the step in one process, as in this command, is 18 bytes per cell of the box plus 42 bytes per voxel in the metal; the app needs
  more, because it runs the step in a child process. Sources and more rows:
  [model-size-and-memory.md](model-size-and-memory.md#hot-spots-and-feeding-zones). The command
  prints no progress, and `total time:` in its output covers the step only.
- **What to do:** wait; or analyze again with a coarser `--spacing-mm` (fewer voxels) and run
  `mrf hot-spots` on that new analysis. A coarse spacing makes the hot spots less accurate; the
  analysis warns when fewer voxels cross the thinnest wall than it needs. If the computer runs
  out of memory, the command ends with `error:` and exit code 1, because the command catches
  `MemoryError` (`cli.py`, `_main`); the text after `error:` is Python's and is not quoted here.
- **Not measured:** models above 3.0 x 10^7 voxels in the metal (plain block) or 1.0 x 10^7 (other
  shapes), boxes above 8.1 x 10^7 cells, and the time of the whole command including loading the project.
- **Not changed by the command:** it stores nothing, so the project file is the same after an
  error.

### The convergence check exceeds the cell limit

- **You see:** the results at h, then `error: the convergence check needs a finer grid (h/2), which
  would exceed the cell limit: ...` and exit code 1.
- **Cause:** `--convergence` builds a second grid at half the voxel spacing, about eight times as
  many cells, so it can exceed the limit of 100 million cells when the analysis did not.
- **What to do:** the printed results at h are complete. To check the convergence, run
  `mrf analyze` with a larger `--spacing-mm` and then `mrf hot-spots --convergence` on that new
  analysis.
- **Code:** `cli_hot_spots.py` (`_convergence_cell_limit_text`).

## STEP and the command line

If Windows does not find `mrf` after the installation, see
[how to call it in PowerShell](getting-started.md#call-mrf-in-powershell-on-windows).

Errors of `mrf` are normally one line starting with `error:` and exit code 1; a wrong command line gives
code 2, mostly with the usage text; success (warnings allowed) is 0 ([cli.md](../cli.md#exit-codes-and-errors);
`mrf-app/src/mrfoundry/app/cli_args.py`: `EXIT_OK`, `EXIT_ERROR`, `EXIT_USAGE`). An unexpected error
reads `error: unexpected <ExceptionType>: ...`; run `mrf --verbose <command>` for the traceback.
The desktop app exports the same solid with **File > Export STEP...**; from a terminal use `mrf export-step`
([cli.md](../cli.md#mrf-export-step)). The messages below are those of the command. The app does
not show them in the dialog. "Cannot export STEP" says "The project \<name> could not be
opened:\n\<reason>" when the app cannot read the project file, for example because it was deleted
("The file was not found.") or damaged ("The file is damaged or is not a valid mrFOUNDRY project.")
after you opened the project. For every other error it says "The STEP file \<name> could not be
written:\n\<reason>". The reason is a short translated sentence (`error_texts.py`,
`describe_write_error`), for example "The folder \<folder> was not found. Create the folder or choose
another file." when the folder of the STEP file is gone, "The solid fails the geometry validity
check." for an invalid solid, "The exported STEP file failed the read-back check, so it was
discarded and an existing file was kept." for the read-back check, "The model is not a closed solid (an open shell or a
surface)." or "The STEP solid could not be read or written." For a stored solid of the wrong size it
is "The solid stored in the project does not have the size of its STEP model. An earlier version of
mrFOUNDRY may have stored it in the wrong size, or another program may have changed the project
file. Create a new project from the STEP file, check the size of the model there and export the solid
again. See the details." The English message of an `error:` row
(without `error:`) is under **Show Details...** in the dialog and in the log file. **File > Export STEP...** is
available only when the project holds a STEP solid.

| `mrf` text | Cause and what to do | Code |
| --- | --- | --- |
| `error: project file already exists: <path> (use --force)` | `mrf import` does not overwrite. Choose another name, or add `--force` (it replaces the whole project, `cad/` included). | `cli.py`, `mrf-workflow/src/mrfoundry/workflow/model_import.py` |
| `error: project file not found: <path>` | Wrong path. | `cli.py`, `step_export.py`, `report_export.py` |
| `note: <file> carries no length unit; assuming 'mm' (use --unit)` | An STL file without `--unit`. Add `--unit` if the model is not in millimeters. | `cli.py` |
| `warning: the model file declares no length unit; millimeters were assumed` | A STEP file without a unit. Check the size; if the model is not in millimeters, import it again with `--unit`. | `mrf-cad/src/mrfoundry/cad/step_reader.py` (the text after `warning: `, which `cli.py` `_print_warnings` adds) |
| `warning: the model file declares no length unit; the requested unit '<unit>' was used` | A STEP file without a unit, read in the unit given with `--unit`. Check the size. | `mrf-cad/src/mrfoundry/cad/step_reader.py` (the text after `warning: `, which `cli.py` `_print_warnings` adds) |
| `warning: the model file has bodies that are hidden in CAD (N found); they were read as part of the casting, ...` | A STEP file with bodies that are switched off in CAD. If they do not belong to the casting, delete them in CAD, export the model again and import it again; see [Other import warnings](#other-import-warnings). | `mrf-cad/src/mrfoundry/cad/step_reader.py` (the text after `warning: `, which `cli.py` `_print_warnings` adds) |
| `warning: the model file has a part with two shape representations in the same place (N found, first: ... and ...); both were read, ...` | A STEP file that stores a part in two forms, for example exact and simplified. If both show the same part, export it again with only one of them; do not repair the model. See [Other import warnings](#other-import-warnings). | `mrf-cad/src/mrfoundry/cad/step_reader.py` (the text after `warning: `, which `cli.py` `_print_warnings` adds) |
| `error: the project has no STEP solid in 'cad/': its model '...' is not a STEP file, so it has only a surface mesh` | `mrf export-step` on a project made from an STL file. Only a STEP import has a solid. | `mrf-app/src/mrfoundry/app/step_export.py` (`_no_solid_reason`) |
| `error: the project has no STEP solid in 'cad/': the solid of its STEP model '...' was not stored: ...` | The STEP model is not a closed solid (an open shell or a surface), or the project was made by an app version that did not store a solid yet. Open the STEP file again in the desktop app, or run `mrf import` on the STEP file again (`--force` replaces the project). | `step_export.py` |
| `warning: the project was created, but its solid could not be stored in 'cad/': the STEP model is not a closed solid` (during `mrf import`; with `: faces or shells lie outside a closed solid` at the end when a closed solid has extra faces or shells) | The project is created and the exit code is 0, but it has no solid, so no STEP export. | `cli.py` (`_store_solid`, the text up to the colon), `mrf-cad/src/mrfoundry/cad/project_solids.py` (`casting_model_to_cad`, `NotClosedSolidError`: the reason), called through `step_export.py` (`store_casting_solid`) |
| `error: cannot read the casting model 'input/...', so the solid 'cad/...' made from it may be incomplete: <reason>; nothing was written; export the model again from CAD and make a new project from it` | `mrf export-step` reads the STEP model of the project first, and the model is refused. An older version may have read it without a part of it, so the solid stored in the project can lack that part. `<reason>` is one of the messages under [Opening a model](#opening-a-model). Do what is said there, export the model again from CAD and make a new project from it. | `step_export.py` (`_require_readable_model`) |
| `error: the solid 'cad/...' does not have the size of the STEP model it was made from: volume ... cm3 and area ... cm2, but the model as read today has ... cm3 and ... cm2; an earlier version may have stored the solid in the wrong size; nothing was written; create a new project from the STEP file` | An earlier version could read some STEP files 1000 times too small and store a solid of that size. Running the analysis again does not replace the solid. Create a new project from the STEP file (the project file is a ZIP archive with a copy in its `input/` folder), check the size of the model and export the solid again. | `step_export.py` (`_require_model_size`) |
| `error: the project has several solids in 'cad/': <names>; choose one with --solid` | More than one STEP file in `cad/`. Pick one with `--solid`. | `step_export.py` (`_select_solid`) |
| `error: the solid '...' fails the OCCT validity check (BRepCheck_Analyzer); nothing was written` or `refusing to export an invalid shape to STEP (BRepCheck_Analyzer found errors); repair the geometry first` | The stored solid is invalid; nothing is written. Repair the model in CAD. | `step_export.py`, `mrf-cad/src/mrfoundry/cad/step_io.py` |
| `error: the STEP file written cannot be read back: ...`, `error: the STEP file read back has no geometry (its bounding box is void): ...` or `error: the STEP file written does not match the solid: ...` | The read-back check failed. The last message lists every difference, for example in the volume or the center of mass. No file is created, and an existing file is left unchanged. | `step_io.py` (`verify_step_file`) |
| `error: STEP file already exists: <path> (use --force)` or `the STEP file must differ from the project file: <path>` | Choose another output name, or add `--force`. | `step_export.py` |
| `error: unknown STEP file suffix (use .step or .stp): <path>` or `the STEP file is a link to a project file: <path>` | `mrf export-step` writes only to a name that ends in `.step` or `.stp`, also with `--force`. Give the full name; the suffix is not added. A symbolic link to a `.mrcast` file is refused too, because the file it points to would be replaced. | `step_export.py` (`check_step_arguments`) |
| `error: a report file cannot end in .mrcast, the suffix of a project (nor be a link to such a file): <path>` | `mrf report` does not write over a project, also with `--force`. Choose another name, for example with `.html` or `.pdf`. | `report_export.py` (`check_report_arguments`) |
| `error: the JSON file cannot end in .mrcast, the suffix of a project (nor be a link to such a file): <path>` (also `the HTML file` or `the PDF file`) | `mrf gating` does not write over a project, also with `--force`. No file is written. Choose another name, for example with `.json`, `.html` or `.pdf`. | `cli_gating.py` (`_require_replaceable`) |
| `error: the surface file is a link to a project file: <path>` | `mrf mesh --surface-out` does not write through a link to a `.mrcast` file, also with `--force`, because the project it points to would be replaced. Choose another name. | `cli_mesh.py` (`_require_replaceable`) |

## Hot spots in the desktop app

- **Analysis > Find hot spots is disabled.** The item needs an analysis that is shown in the
  window (run **Analyze**, or choose a stored one in the project panel) with the casting model loaded, and no other job running.
- **"Hot spots failed".** The dialog shows "The hot spots could not be found:" and the reason.
  Check the model and its unit; the warnings are explained in
  [hot-spots-and-feeding-zones.md](hot-spots-and-feeding-zones.md#warnings).
- **"Convergence check failed".** The dialog shows "The convergence of the hot spots could not be
  checked:" and the reason. The check builds a second voxel grid at half the spacing of the shown
  analysis, so it can reach the cell limit when the analysis itself did not. The reason is then
  "The finer voxel grid of the check (half the voxel spacing of the shown analysis) would exceed
  the cell limit. Run the analysis with a coarser resolution first, then check the convergence
  again." Run **Analysis > Analyze** again: in "Analysis resolution" tick "Explicit voxel spacing
  (mm):" and enter a value larger than the spacing of the shown analysis. Then run
  **Find hot spots** and **Check convergence (h/2)** again
  (`mrf-app/src/mrfoundry/app/main_window_zones.py`, `_convergence_failure_reason`). Any other
  reason is one of the usual short sentences (`error_texts.py`, `describe_error`), for example
  "Not enough memory. Try a coarser resolution or close other programs."
- **"Feeding routes failed".** The dialog shows "The feeding routes could not be found:" and the
  reason, one of the usual short sentences. The zones and the project stay as they are. If the reason
  is "Not enough memory. Try a coarser resolution or close other programs.", close other programs and
  click **Feeding routes** again. For any other reason the English message is under **Show
  Details...** and in [the log file](#where-the-log-file-is)
  (`mrf-app/src/mrfoundry/app/main_window_zones.py`, `_on_routes_failed`).
- **The question "Find hot spots ... Continue?".** It appears from 5 x 10^6 voxels in the
  metal or 2 x 10^7 cells in the box around the solid, and names the size that caused it. Answer
  No (the default) to analyze again with a coarser spacing, or Yes to wait. The figures are a
  rough guide from one computer; see
  [model-size-and-memory.md](model-size-and-memory.md#hot-spots-and-feeding-zones).
- **The panel is gone or empty.** The result is "Not stored in the project yet": it is removed
  when you analyze again, choose another analysis, open another project or close the project. Run **Find hot spots** again.

## Other messages of the desktop app

- **"Project not found"** after a choice in **File > Open recent**: the file was moved, renamed or
  deleted, and the entry is removed from the list. Open the project from where it is now with **File >
  Open project...**. See [Open recent](../desktop-app.md#open-recent).
- **"Analysis results will be lost"** at **File > Save as...** of a model opened with **File > Open
  model...**: the analysis shown was run without a project and cannot be stored in the new one. "Save
  without results" goes on; run **Analysis > Analyze** again in the new project. Cancel writes nothing.
  See [Save as](../desktop-app.md#save-as).
- **"Gating calculation failed":** the dialog gives the reason, and there is no result. Correct the
  inputs and calculate again. See
  [Calculate and read the result](gating.md#calculate-and-read-the-result).
- **"Foundry profile not changed":** the path of the chosen directory contains characters that are not
  valid UTF-8, so the app cannot store it. The dialog says which directory stays set, if any. Rename
  the folder, or the folder above it that has such characters, and choose it again with **File >
  Foundry profile > Choose directory...** (`mrf-app/src/mrfoundry/app/main_window_profile.py`,
  `_show_not_stored`).
- **"Invalid number of threads: enter a whole number from 1 to N."** in **Analysis > Computation
  settings**: the dialog stays open and keeps the old choice until the number is right. N is the
  number of threads available to the app. Correct the number, or choose "All available threads". See
  [Threads](computer-resources.md#threads).
