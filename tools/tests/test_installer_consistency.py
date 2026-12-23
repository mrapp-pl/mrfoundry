"""``installer/mrfoundry.iss`` against the app, the PyInstaller spec and the release workflow.

Pure Python: no Windows and no Inno Setup. The script, the spec and the workflows are only
read; the spec is parsed with :mod:`ast`, never run (running it needs PyInstaller). Each test
fails when one side changes and the other does not:

* the executable the setup installs and starts is the GUI executable the spec builds,
* the setup icon is the ``.ico`` file the spec puts into the executables, and it exists,
* the setup file name matches the ``*-setup.exe`` patterns of the build and release workflows,
* the ``.mrcast`` file association uses the project suffix of the app and one ProgID,
* the product name is the app's.
"""

from __future__ import annotations

import ast
import fnmatch
import importlib.util
import re
from pathlib import Path, PureWindowsPath
from types import ModuleType

from mrfoundry.app.app_icon import RESOURCES_DIR as APP_RESOURCES_DIR
from mrfoundry.app.main_window import APP_NAME, PROJECT_SUFFIX

REPO_ROOT = Path(__file__).resolve().parents[2]
INSTALLER_DIR = REPO_ROOT / "installer"
ISS = INSTALLER_DIR / "mrfoundry.iss"
SPEC = INSTALLER_DIR / "mrfoundry.spec"
BUILD_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "build-windows.yml"
RELEASE_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "release.yml"
ICON_TOOL = REPO_ROOT / "tools" / "build_app_icon.py"

SAMPLE_VERSION = "1.2.3"
"""Any version passed to ISCC as /DAppVersion; only used to expand the setup file name."""

# --- .iss parsing -------------------------------------------------------------------------


def _iss_lines() -> list[str]:
    return ISS.read_text(encoding="utf-8").splitlines()


def _defines() -> dict[str, str]:
    """``#define Name "value"`` of the script, the ``#ifndef`` defaults included."""
    found: dict[str, str] = {}
    for line in _iss_lines():
        match = re.match(r'\s*#define\s+(\w+)\s+"([^"]*)"\s*$', line)
        if match:
            found[match.group(1)] = match.group(2)
    return found


def _expand(text: str, defines: dict[str, str]) -> str:
    """Replace ``{#Name}`` by the value of the define; fail on an unknown name."""

    def value(match: re.Match[str]) -> str:
        name = match.group(1)
        assert name in defines, f"{{#{name}}} is not defined in {ISS.name}"
        return defines[name]

    return re.sub(r"\{#(\w+)\}", value, text)


def _section_lines(name: str) -> list[str]:
    """Non-comment, non-empty, non-preprocessor lines of the ``[name]`` section.

    As in a build without extra ``/D`` options: lines in an ``#ifdef`` block of a name the
    script does not define (``SignToolName``, set only by a signed build) are left out.
    """
    defines = _defines()
    lines: list[str] = []
    in_section = False
    active: list[bool] = []
    for raw in _iss_lines():
        stripped = raw.strip()
        if stripped.startswith("#"):
            # Fail loudly on #if, #else, #elif, #include and the like rather than read both
            # branches of a condition as active.
            assert re.match(r"#(define|ifdef|ifndef|endif)\b", stripped), (
                f"preprocessor directive not handled by this test: {stripped}"
            )
        directive = re.match(r"#(ifdef|ifndef|endif)\b\s*(\w*)", stripped)
        if directive:
            kind, symbol = directive.groups()
            if kind == "endif":
                active.pop()
            else:
                active.append((symbol in defines) == (kind == "ifdef"))
        elif not all(active):
            continue
        elif re.fullmatch(r"\[\w+\]", stripped):
            in_section = stripped.lower() == f"[{name.lower()}]"
        elif in_section and stripped and not stripped.startswith((";", "#")):
            lines.append(stripped)
    assert not active, f"unbalanced #ifdef/#endif in {ISS.name}"
    return lines


def _setup_directives() -> dict[str, str]:
    """``Key=value`` lines of ``[Setup]`` with the defines expanded."""
    defines = _defines()
    directives: dict[str, str] = {}
    for line in _section_lines("Setup"):
        key, _, value = line.partition("=")
        directives[key.strip()] = _expand(value.strip(), defines)
    return directives


def _split_parameters(line: str) -> dict[str, str]:
    """Parameters of a section entry: ``Name: value; Name: "quoted value"``.

    Semicolons inside double quotes do not split; two double quotes inside quotes are one.
    """
    parts: list[str] = []
    current: list[str] = []
    in_quotes = False
    for char in line:
        if char == '"':
            in_quotes = not in_quotes
        if char == ";" and not in_quotes:
            parts.append("".join(current))
            current = []
        else:
            current.append(char)
    parts.append("".join(current))
    assert not in_quotes, f"unbalanced quotes in {line!r}"
    params: dict[str, str] = {}
    for part in parts:
        if not part.strip():
            continue
        name, sep, value = part.partition(":")
        assert sep, f"no ':' in parameter {part!r} of {line!r}"
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] == '"':
            value = value[1:-1].replace('""', '"')
        params[name.strip()] = value
    return params


def _registry_entries() -> list[dict[str, str]]:
    defines = _defines()
    return [_split_parameters(_expand(line, defines)) for line in _section_lines("Registry")]


def _classes_entries() -> list[dict[str, str]]:
    """The ``[Registry]`` entries under ``Software\\Classes`` (the file association)."""
    return [e for e in _registry_entries() if e["Subkey"].startswith("Software\\Classes\\")]


# --- spec parsing -------------------------------------------------------------------------


def _spec_tree() -> ast.Module:
    return ast.parse(SPEC.read_text(encoding="utf-8"), filename=str(SPEC))


def _spec_paths() -> dict[str, Path]:
    """Module-level ``NAME = <path expression>`` of the spec that are built only from
    ``Path(SPECPATH).parent`` (REPO_ROOT), earlier such names and string constants joined
    with ``/``."""
    known: dict[str, Path] = {}

    def evaluate(node: ast.expr) -> Path | str | None:
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return node.value
        if isinstance(node, ast.Name):
            return known.get(node.id)
        if (
            isinstance(node, ast.Attribute)
            and node.attr == "parent"
            and isinstance(node.value, ast.Call)
            and isinstance(node.value.func, ast.Name)
            and node.value.func.id == "Path"
            and [ast.unparse(a) for a in node.value.args] == ["SPECPATH"]
        ):
            return INSTALLER_DIR.parent
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
            left, right = evaluate(node.left), evaluate(node.right)
            if isinstance(left, Path) and isinstance(right, str):
                return left / right
        return None

    for stmt in _spec_tree().body:
        if (
            isinstance(stmt, ast.Assign)
            and len(stmt.targets) == 1
            and isinstance(stmt.targets[0], ast.Name)
        ):
            value = evaluate(stmt.value)
            if isinstance(value, Path):
                known[stmt.targets[0].id] = value
    return known


def _keywords(call: ast.Call) -> dict[str, ast.expr]:
    return {kw.arg: kw.value for kw in call.keywords if kw.arg is not None}


def _spec_calls(function: str) -> list[ast.Call]:
    return [
        node
        for node in ast.walk(_spec_tree())
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == function
    ]


def _gui_exe() -> ast.Call:
    """The ``EXE(...)`` of the GUI: the one with ``console=False``."""
    gui = [
        call
        for call in _spec_calls("EXE")
        if ast.unparse(_keywords(call).get("console", ast.Constant(True))) == "False"
    ]
    assert len(gui) == 1, f"expected one EXE(console=False) in {SPEC.name}, found {len(gui)}"
    return gui[0]


def _gui_version_resource() -> ast.Call:
    """The ``write_version_file(...)`` call that writes the version resource of the GUI."""
    gui_version = [
        call
        for call in ast.walk(_spec_tree())
        if isinstance(call, ast.Call)
        and ast.unparse(call.func) == "_ver_tool.write_version_file"
        and "version_info_mrfoundry" in ast.unparse(call.args[0])
    ]
    assert len(gui_version) == 1, f"expected one GUI version resource in {SPEC.name}"
    return gui_version[0]


def _literal_keyword(call: ast.Call, name: str) -> str:
    node = _keywords(call).get(name)
    assert isinstance(node, ast.Constant), f"{name}= of {ast.unparse(call.func)} is not literal"
    assert isinstance(node.value, str)
    return node.value


def _load_icon_tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("build_app_icon", ICON_TOOL)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# --- executable ---------------------------------------------------------------------------


def test_app_exe_name_is_the_gui_executable_of_the_spec() -> None:
    # PyInstaller adds .exe to the EXE name on Windows.
    assert _defines()["AppExeName"] == _literal_keyword(_gui_exe(), "name") + ".exe"


def test_app_exe_name_is_the_file_name_in_the_gui_version_resource() -> None:
    assert _literal_keyword(_gui_version_resource(), "file_name") == _defines()["AppExeName"]


def test_every_use_of_the_exe_goes_through_app_exe_name() -> None:
    # A literal "mrfoundry.exe" outside the #define would not follow a rename.
    exe = _defines()["AppExeName"]
    for line in _iss_lines():
        stripped = line.strip()
        if stripped.startswith(";") or stripped.startswith("#define AppExeName"):
            continue
        assert exe not in stripped, f"literal {exe} in {ISS.name}: {stripped}"


# --- product name -------------------------------------------------------------------------


def test_app_name_is_the_app_product_name() -> None:
    assert _defines()["AppName"] == APP_NAME


def test_app_name_is_the_description_in_the_gui_version_resource() -> None:
    assert _literal_keyword(_gui_version_resource(), "description") == APP_NAME


# AppPublisher ("mrapp") is not checked: the app has no publisher constant. ORGANIZATION_NAME
# in mrfoundry.app.main is the QSettings organization, a different thing that happens to have
# the same value today; tools/tests/test_installer_uninstall_cleanup.py checks the paths that
# use it.

# --- icon ---------------------------------------------------------------------------------


def _setup_icon() -> Path:
    relative = PureWindowsPath(_setup_directives()["SetupIconFile"])
    return (INSTALLER_DIR / Path(*relative.parts)).resolve()


def test_setup_icon_file_exists() -> None:
    assert _setup_icon().is_file(), _setup_icon()


def test_both_executables_bundle_the_compiled_module_of_mrf_native() -> None:
    """A hidden import alone brings only the Python file of mrfoundry.native (#1713)."""
    values = {
        target.id: ast.unparse(stmt.value)
        for stmt in _spec_tree().body
        if isinstance(stmt, ast.Assign)
        for target in stmt.targets
        if isinstance(target, ast.Name)
    }
    assert "'mrfoundry.native'" in values["hiddenimports"]
    assert values["binaries"] == "[(_native_spec.origin, 'mrfoundry/native')]"
    analyses = _spec_calls("Analysis")
    assert len(analyses) == 2
    for call in analyses:
        assert ast.unparse(_keywords(call)["binaries"]) == "binaries"
        assert ast.unparse(_keywords(call)["hiddenimports"]) == "hiddenimports"


def test_setup_icon_is_the_icon_of_the_spec_executables() -> None:
    spec_icon = _spec_paths()["ICON_ICO"].resolve()
    assert _setup_icon() == spec_icon
    for call in _spec_calls("EXE"):
        assert ast.unparse(_keywords(call)["icon"]) == "str(ICON_ICO)"


def test_setup_icon_is_the_ico_in_the_app_resources() -> None:
    # The app has no constant for the .ico name (it loads the PNG files); the icon tool that
    # writes the file does.
    assert _setup_icon() == (APP_RESOURCES_DIR / _load_icon_tool().ICO_NAME).resolve()


# --- setup file name ----------------------------------------------------------------------


def _setup_file_name(version: str) -> str:
    defines = {**_defines(), "AppVersion": version}
    raw = [line for line in _section_lines("Setup") if line.startswith("OutputBaseFilename=")]
    assert len(raw) == 1
    return _expand(raw[0].partition("=")[2].strip(), defines) + ".exe"


def _setup_patterns(workflow: Path) -> list[str]:
    """Every glob of an ``.exe`` the workflow uses, with its folder, except the uninstaller
    (``unins*.exe``, named by Inno Setup, not by the script).

    Any ``*...exe`` glob is taken, whatever comes between ``*`` and ``.exe`` and in any
    letter case, so a pattern that drifts away from ``*-setup.exe`` is still found and then
    fails to match the setup file name.
    """
    text = workflow.read_text(encoding="utf-8")
    found = re.findall(r"[\w$\\/.\"{}-]*\*[\w.-]*\.exe\b", text, flags=re.IGNORECASE)
    return sorted({p for p in found if not _glob_name(p).lower().startswith("unins")})


def _glob_name(pattern: str) -> str:
    """The file name part of a workflow glob (``/`` or ``\\`` separators)."""
    return PureWindowsPath(pattern.replace("/", "\\")).name


def _glob_folder(pattern: str) -> str:
    """The folder part of a workflow glob, with ``/`` separators (``.`` if none)."""
    return PureWindowsPath(pattern.replace("/", "\\")).parent.as_posix()


def test_release_workflow_still_looks_for_setup_exe() -> None:
    assert _setup_patterns(RELEASE_WORKFLOW), f"no *-setup.exe in {RELEASE_WORKFLOW.name}"


def test_setup_file_name_matches_the_release_workflow() -> None:
    name = _setup_file_name(SAMPLE_VERSION)
    for pattern in _setup_patterns(RELEASE_WORKFLOW):
        assert fnmatch.fnmatchcase(name, _glob_name(pattern)), (
            f"{name} does not match {pattern} in {RELEASE_WORKFLOW.name}"
        )


def test_setup_file_name_matches_the_build_workflow_artifact() -> None:
    # release.yml takes the setup from the artifact build-windows.yml uploads.
    name = _setup_file_name(SAMPLE_VERSION)
    patterns = _setup_patterns(BUILD_WORKFLOW)
    assert patterns, f"no *-setup.exe in {BUILD_WORKFLOW.name}"
    for pattern in patterns:
        assert fnmatch.fnmatchcase(name, _glob_name(pattern)), (
            f"{name} does not match {pattern} in {BUILD_WORKFLOW.name}"
        )


def test_output_dir_is_the_folder_the_build_workflow_uploads() -> None:
    output_dir = PureWindowsPath(_setup_directives()["OutputDir"])
    # Relative to the script, like SetupIconFile; the workflow runs from the repository root.
    from_root = (INSTALLER_DIR / Path(*output_dir.parts)).resolve().relative_to(REPO_ROOT)
    # Every glob with a folder (the step that finds the setup after ISCC and the upload step)
    # must use OutputDir; a bare "*-setup.exe" in a description has no folder to compare.
    folders = {_glob_folder(p) for p in _setup_patterns(BUILD_WORKFLOW)} - {"."}
    assert folders == {from_root.as_posix()}


# --- .mrcast file association -------------------------------------------------------------

# The app has no ProgID constant: the ProgID exists only in the [Registry] section. So the
# ProgID is checked only for agreement between the entries that use it.


def _prog_id() -> str:
    """The ProgID: the default value of the suffix key."""
    default = [
        e
        for e in _classes_entries()
        if e["Subkey"] == f"Software\\Classes\\{PROJECT_SUFFIX}" and e["ValueName"] == ""
    ]
    assert len(default) == 1, f"no default value of Software\\Classes\\{PROJECT_SUFFIX}"
    return default[0]["ValueData"]


def test_the_only_associated_suffix_is_the_project_suffix() -> None:
    class_keys = {e["Subkey"].split("\\")[2] for e in _classes_entries()}
    suffix_keys = {key for key in class_keys if key.startswith(".")}
    assert suffix_keys == {PROJECT_SUFFIX}
    supported = [e for e in _classes_entries() if e["Subkey"].endswith("\\SupportedTypes")]
    assert [e["ValueName"] for e in supported] == [PROJECT_SUFFIX]


def test_the_suffix_lists_the_prog_id_in_open_with_progids() -> None:
    open_with = [
        e
        for e in _classes_entries()
        if e["Subkey"] == f"Software\\Classes\\{PROJECT_SUFFIX}\\OpenWithProgids"
    ]
    assert [e["ValueName"] for e in open_with] == [_prog_id()]


def test_every_class_key_besides_the_suffix_and_applications_is_the_prog_id() -> None:
    classes = {e["Subkey"].split("\\")[2] for e in _classes_entries()}
    assert classes == {PROJECT_SUFFIX, _prog_id(), "Applications"}


def test_the_prog_id_opens_and_shows_the_installed_exe() -> None:
    prog_id = _prog_id()
    exe = f"{{app}}\\{_defines()['AppExeName']}"
    by_subkey = {
        e["Subkey"]: e["ValueData"]
        for e in _classes_entries()
        if e["Subkey"].startswith(f"Software\\Classes\\{prog_id}\\")
    }
    assert by_subkey == {
        f"Software\\Classes\\{prog_id}\\DefaultIcon": f"{exe},0",
        f"Software\\Classes\\{prog_id}\\shell\\open\\command": f'"{exe}" "%1"',
    }


def test_the_applications_key_is_the_installed_exe() -> None:
    exe = _defines()["AppExeName"]
    applications = {
        e["Subkey"] for e in _classes_entries() if e["Subkey"].split("\\")[2] == "Applications"
    }
    assert applications == {
        f"Software\\Classes\\Applications\\{exe}",
        f"Software\\Classes\\Applications\\{exe}\\SupportedTypes",
    }
