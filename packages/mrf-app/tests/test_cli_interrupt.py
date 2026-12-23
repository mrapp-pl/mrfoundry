"""``mrf`` interrupted with Ctrl-C: one ``error: interrupted`` line and exit code 130."""

import builtins
import contextlib
import os
import shutil
import signal
import subprocess
import sys
import textwrap
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import FrameType
from typing import cast

import pytest

from mrfoundry.app import cli

CLI_TIMEOUT_S = 120

# Started as a program: a command that gets SIGINT while it runs. With ``group`` as its argument
# the whole process group gets it, as from Ctrl-C in a terminal; otherwise only ``mrf`` does.
# SIGINT gets Python's default handler first: a child started with SIGINT ignored (for example
# by ``cmd &`` in a non-interactive shell) would otherwise never see it.
_INTERRUPTED_MRF = textwrap.dedent(
    """
    import os, signal, sys, time
    from mrfoundry.app import cli

    to_group = sys.argv[1:] == ["group"]

    def slow_command(args, out):
        if to_group:
            os.killpg(os.getpgid(0), signal.SIGINT)
        else:
            os.kill(os.getpid(), signal.SIGINT)
        time.sleep(10)
        return cli.EXIT_OK

    signal.signal(signal.SIGINT, signal.default_int_handler)
    cli._dispatch = slow_command
    sys.argv = ["mrf", "info", "unused.mrcast"]
    raise SystemExit(cli.main())
    """
)

# Started as a program: replaces itself with the command in its arguments, with SIGINT at its
# default action. A POSIX shell cannot do this itself: a signal that is ignored when a
# non-interactive shell starts stays ignored in it.
_WITH_DEFAULT_SIGINT = (
    "import os, signal, sys; "
    "signal.signal(signal.SIGINT, signal.SIG_DFL); "
    "os.execvp(sys.argv[1], sys.argv[1:])"
)

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="sends SIGINT to a process")


def _run(args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        timeout=CLI_TIMEOUT_S,
        check=False,
        start_new_session=True,  # a signal to the process group does not reach pytest
    )


def test_ctrl_c_in_a_command_prints_one_line_and_returns_130(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def interrupted(args: object, out: object) -> int:
        raise KeyboardInterrupt

    monkeypatch.setattr(cli, "_dispatch", interrupted)
    try:
        code = cli.main(["info", "unused.mrcast"])
    except KeyboardInterrupt:  # would stop the whole test session, not just fail this test
        pytest.fail("KeyboardInterrupt escaped mrf's main()")
    assert code == 130
    captured = capsys.readouterr()
    assert captured.err == "error: interrupted\n"
    assert captured.out == ""


@posix_only
def test_a_real_sigint_prints_one_line_and_ends_the_process_by_sigint() -> None:
    result = _run([sys.executable, "-c", _INTERRUPTED_MRF])
    assert result.stderr == "error: interrupted\n"
    assert result.returncode == -signal.SIGINT


@posix_only
@pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash")
def test_the_shell_reports_exit_code_130() -> None:
    result = _run(["bash", "-c", '"$0" -c "$1"; echo "exit $?"', sys.executable, _INTERRUPTED_MRF])
    assert result.stderr == "error: interrupted\n"
    assert result.stdout == "exit 130\n"


@posix_only
@pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash")
@pytest.mark.parametrize(
    "handler",  # of the parent: a child inherits only whether SIGINT is ignored
    [signal.default_int_handler, signal.SIG_IGN],
    ids=["sigint-default", "sigint-ignored"],
)
def test_ctrl_c_stops_a_shell_loop_at_the_first_command(
    handler: Callable[[int, FrameType | None], object] | signal.Handlers,
) -> None:
    """Ctrl-C reaches the shell and ``mrf``; the loop stops instead of starting the next one.

    When the tests themselves were started with SIGINT ignored, as by ``pytest &`` in a script,
    ``bash`` would inherit that, never see the Ctrl-C and go on with the loop. So it gets the
    default action back first, whatever it inherits.
    """
    loop = 'for i in 1 2; do "$0" -c "$1" group; echo "exit $?"; done; echo finished'
    shell = ["bash", "-c", loop, sys.executable, _INTERRUPTED_MRF]
    previous = signal.signal(signal.SIGINT, handler)
    try:
        result = _run([sys.executable, "-c", _WITH_DEFAULT_SIGINT, *shell])
    finally:
        signal.signal(signal.SIGINT, previous)
    seen = (result.stdout, result.stderr, result.returncode)
    assert seen == ("", "error: interrupted\n", -signal.SIGINT), (
        f"stdout {result.stdout!r}, stderr {result.stderr!r}, return code {result.returncode}"
    )


# Started as a program: ``mrf`` through its entry function, with SIGINT sent while Python
# imports ``mrfoundry.app.cli``, before ``cli.main`` and its ``try`` run. A finder placed first
# on ``sys.meta_path`` sends the signal when that import starts and prints a line first, so the
# test can see that the signal came during the import. Its argument says what the code that
# gets the ``KeyboardInterrupt`` does, as libraries imported by the CLI sometimes do: ``raise``
# lets it through, ``convert`` raises another error in its place (as pydantic's schema builder
# does), ``swallow`` ignores it and goes on. With ``finalizer`` the signal comes in a finalizer,
# where Python cannot raise the ``KeyboardInterrupt`` and would print "Exception ignored in".
_INTERRUPTED_IMPORT = textwrap.dedent(
    """
    import os, signal, sys, time

    mode = sys.argv[1]

    class InterruptedFinalizer:
        def __del__(self):
            os.kill(os.getpid(), signal.SIGINT)
            time.sleep(10)

    class InterruptTheCliImport:
        def find_spec(self, name, path=None, target=None):
            if name == "mrfoundry.app.cli":
                print("importing mrfoundry.app.cli", flush=True)
                if mode == "finalizer":
                    InterruptedFinalizer()  # finalized at once: no reference is kept
                    return None
                try:
                    os.kill(os.getpid(), signal.SIGINT)
                    time.sleep(10)
                except KeyboardInterrupt:
                    if mode == "convert":
                        raise RuntimeError("a library error raised in place of the interrupt")
                    if mode == "raise":
                        raise
            return None

    signal.signal(signal.SIGINT, signal.default_int_handler)
    from mrfoundry.app import cli_entry

    assert "mrfoundry.app.cli" not in sys.modules, "cli_entry must not import the CLI itself"
    sys.meta_path.insert(0, InterruptTheCliImport())
    sys.argv = ["mrf", "info", "unused.mrcast"]
    raise SystemExit(cli_entry.main())
    """
)


# Started as a program: a command that gets Ctrl-C while an extension module initializes. OCP
# turns that ``KeyboardInterrupt`` into ``ImportError: initialization failed``, raised from it.
_INTERRUPTED_IMPORT_MRF = textwrap.dedent(
    """
    import sys
    from mrfoundry.app import cli

    def importing_command(args, out):
        try:
            raise KeyboardInterrupt
        except KeyboardInterrupt as exc:
            raise ImportError("initialization failed") from exc

    cli._dispatch = importing_command
    sys.argv = ["mrf", "info", "unused.mrcast"]
    raise SystemExit(cli.main())
    """
)


def _console_script(name: str) -> str | None:
    """Return the path of an installed console script next to this Python, if there is one."""
    return shutil.which(name, path=os.path.dirname(sys.executable))


@posix_only
@pytest.mark.parametrize("mode", ["raise", "convert", "swallow", "finalizer"])
def test_ctrl_c_during_the_cli_import_prints_one_line_and_ends_by_sigint(mode: str) -> None:
    result = _run([sys.executable, "-c", _INTERRUPTED_IMPORT, mode])
    assert result.stdout == "importing mrfoundry.app.cli\n"
    assert result.stderr == "error: interrupted\n"
    assert result.returncode == -signal.SIGINT


@posix_only
@pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash")
def test_ctrl_c_during_the_cli_import_gives_the_shell_exit_code_130() -> None:
    script = '"$0" -c "$1" raise >/dev/null; echo "exit $?"'
    result = _run(["bash", "-c", script, sys.executable, _INTERRUPTED_IMPORT])
    assert result.stderr == "error: interrupted\n"
    assert result.stdout == "exit 130\n"


def test_the_entry_returns_130_after_ctrl_c_where_it_cannot_end_by_sigint(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """On Windows ``_exit_by_sigint`` returns; the entry then returns exit code 130."""
    from mrfoundry.app import cli_entry

    def interrupted() -> int:
        raise KeyboardInterrupt

    ended_by_sigint: list[bool] = []
    monkeypatch.setattr(cli, "main", interrupted)
    monkeypatch.setattr(cli_entry, "_exit_by_sigint", lambda: ended_by_sigint.append(True))
    try:
        code = cli_entry.main()
    except KeyboardInterrupt:  # would stop the whole test session, not just fail this test
        pytest.fail("KeyboardInterrupt escaped the entry of mrf")
    assert code == cli_entry.EXIT_INTERRUPTED == cli.EXIT_INTERRUPTED == 130
    assert ended_by_sigint == [True]
    captured = capsys.readouterr()
    assert captured.err == "error: interrupted\n"
    assert captured.out == ""


def _raise_from_interrupt(error: Exception) -> None:
    try:
        raise KeyboardInterrupt
    except KeyboardInterrupt as exc:
        raise error from exc


def _raise_during_interrupt(error: Exception) -> None:
    try:
        raise KeyboardInterrupt
    except KeyboardInterrupt:
        raise error  # noqa: B904 -- chained implicitly, through __context__ only


def _raise_twice_removed_from_interrupt(error: Exception) -> None:
    try:
        _raise_from_interrupt(RuntimeError("inner"))
    except RuntimeError as exc:
        raise error from exc


@pytest.mark.parametrize(
    "raise_error",
    [_raise_from_interrupt, _raise_during_interrupt, _raise_twice_removed_from_interrupt],
    ids=["cause", "context", "two-links"],
)
@pytest.mark.parametrize(
    "error",
    [ImportError("initialization failed"), OSError("read failed")],
    ids=["unexpected-error", "expected-error"],
)
def test_an_error_chained_from_ctrl_c_is_reported_as_interrupted(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    raise_error: Callable[[Exception], None],
    error: Exception,
) -> None:
    def interrupted(args: object, out: object) -> int:
        raise_error(error)
        return cli.EXIT_OK

    monkeypatch.setattr(cli, "_dispatch", interrupted)
    code = cli.main(["info", "unused.mrcast"])
    assert code == 130
    captured = capsys.readouterr()
    assert captured.err == "error: interrupted\n"
    assert captured.out == ""


def test_an_import_error_without_ctrl_c_is_still_unexpected(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def failing(args: object, out: object) -> int:
        try:
            raise ValueError("not an interrupt")
        except ValueError as exc:
            raise ImportError("initialization failed") from exc

    monkeypatch.setattr(cli, "_dispatch", failing)
    code = cli.main(["info", "unused.mrcast"])
    assert code == 1
    captured = capsys.readouterr()
    assert captured.err == "error: unexpected ImportError: initialization failed\n"
    assert captured.out == ""


def test_an_error_whose_chain_loops_is_still_unexpected(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def failing(args: object, out: object) -> int:
        first = ImportError("initialization failed")
        second = RuntimeError("second")
        first.__context__ = second
        second.__context__ = first
        raise first

    monkeypatch.setattr(cli, "_dispatch", failing)
    code = cli.main(["info", "unused.mrcast"])
    assert code == 1
    assert capsys.readouterr().err == "error: unexpected ImportError: initialization failed\n"


@posix_only
def test_an_import_error_from_ctrl_c_ends_the_program_by_sigint() -> None:
    result = _run([sys.executable, "-c", _INTERRUPTED_IMPORT_MRF])
    assert result.stderr == "error: interrupted\n"
    assert result.returncode == -signal.SIGINT


# Started as a program: ``mrf`` with one SIGINT sent when the module named by the first argument
# is first imported; the other arguments are those of ``mrf``.
_INTERRUPTED_AT_MODULE = textwrap.dedent(
    """
    import os, signal, sys

    target = sys.argv.pop(1)

    class InterruptTheImport:
        def find_spec(self, name, path=None, spec=None):
            if name == target and self in sys.meta_path:
                sys.meta_path.remove(self)
                print(f"importing {name}", flush=True)
                os.kill(os.getpid(), signal.SIGINT)
            return None

    signal.signal(signal.SIGINT, signal.default_int_handler)
    if target.startswith("ignored:"):
        target = target.removeprefix("ignored:")
        signal.signal(signal.SIGINT, signal.SIG_IGN)
    sys.meta_path.insert(0, InterruptTheImport())
    from mrfoundry.app.cli_entry import main

    sys.exit(main())
    """
)


def _imported_tetrahedron(folder: Path) -> Path:
    """Return a new project with the tetrahedron as its casting model."""
    model = folder / "tetrahedron.stl"
    model.write_text(_TETRAHEDRON_STL, encoding="ascii")
    project = folder / "tetrahedron.mrcast"
    assert cli.main(["import", str(model), "--unit", "mm", "-o", str(project)]) == cli.EXIT_OK
    return project


@posix_only
@pytest.mark.parametrize("module", ["networkx", "scipy.sparse", "shapely"])
def test_ctrl_c_swallowed_by_trimesh_ends_the_command(module: str, tmp_path: Path) -> None:
    """trimesh imports these in ``try: ... except BaseException``, which catches Ctrl-C too."""
    project = _imported_tetrahedron(tmp_path)
    before = project.read_bytes()
    args = ["analyze", str(project), "--spacing-mm", "1"]
    result = _run([sys.executable, "-c", _INTERRUPTED_AT_MODULE, module, *args])
    assert result.stdout == f"importing {module}\n"
    assert result.stderr == "error: interrupted\n"
    assert result.returncode == -signal.SIGINT
    assert project.read_bytes() == before
    assert sorted(path.name for path in tmp_path.iterdir()) == [
        "tetrahedron.mrcast",
        "tetrahedron.stl",
    ]


@posix_only
def test_an_ignored_sigint_during_the_imports_of_a_command_stays_ignored(tmp_path: Path) -> None:
    project = _imported_tetrahedron(tmp_path)
    args = [sys.executable, "-c", _INTERRUPTED_AT_MODULE, "ignored:networkx", "info", str(project)]
    result = _run(args)
    assert result.returncode == 0, result.stderr
    assert "importing networkx\n" in result.stdout
    assert "analyses: 0\n" in result.stdout
    assert "interrupted" not in result.stderr


def _import_a_module_that_loses_ctrl_c(
    folder: Path, monkeypatch: pytest.MonkeyPatch, body: str
) -> None:
    """Import a new module with ``body``, in which ``interrupt()`` sends this process SIGINT."""
    name = "mrf_test_module_that_loses_ctrl_c"
    header = "import signal\ndef interrupt(): signal.raise_signal(signal.SIGINT)\n"
    (folder / f"{name}.py").write_text(header + textwrap.dedent(body), encoding="utf-8")
    monkeypatch.syspath_prepend(str(folder))
    monkeypatch.delitem(sys.modules, name, raising=False)
    import mrf_test_module_that_loses_ctrl_c  # type: ignore[import-not-found]  # noqa: F401


_SWALLOWED = """
try:
    interrupt()
except BaseException:
    pass
"""
_CONVERTED = """
try:
    interrupt()
except BaseException:
    raise ValueError("a library error raised in place of the interrupt") from None
"""
_CONVERTED_TO_A_BASE_EXCEPTION = """
try:
    interrupt()
except BaseException:
    raise SystemExit("a library error raised in place of the interrupt") from None
"""
_IN_A_FINALIZER = """
class Interrupted:
    def __del__(self):
        interrupt()
Interrupted()
"""


@pytest.fixture
def default_sigint() -> Iterator[None]:
    """Give the test Python's default SIGINT handler, also when pytest runs with it ignored."""
    previous = signal.signal(signal.SIGINT, signal.default_int_handler)
    try:
        yield
    finally:
        signal.signal(signal.SIGINT, previous)


@pytest.mark.usefixtures("default_sigint")
@pytest.mark.parametrize(
    "body",
    [_SWALLOWED, _CONVERTED, _CONVERTED_TO_A_BASE_EXCEPTION, _IN_A_FINALIZER],
    ids=["swallowed", "converted", "converted-to-base-exception", "finalizer"],
)
def test_ctrl_c_lost_by_an_import_ends_a_command_called_from_python(
    body: str,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    went_on: list[bool] = []

    def importing(args: object, out: object) -> int:
        _import_a_module_that_loses_ctrl_c(tmp_path, monkeypatch, body)
        went_on.append(True)
        return cli.EXIT_OK

    monkeypatch.setattr(cli, "_dispatch", importing)
    state = (signal.getsignal(signal.SIGINT), builtins.__import__, sys.unraisablehook)
    try:
        code = cli.main(["info", "unused.mrcast"])
    except KeyboardInterrupt:  # would stop the whole test session, not just fail this test
        pytest.fail("KeyboardInterrupt escaped mrf's main()")
    assert code == 130
    assert went_on == []
    captured = capsys.readouterr()
    assert captured.err == "error: interrupted\n"
    assert captured.out == ""
    assert (signal.getsignal(signal.SIGINT), builtins.__import__, sys.unraisablehook) == state


@pytest.mark.usefixtures("default_sigint")
@pytest.mark.parametrize("swallowed", [False, True], ids=["ctrl-c", "error-after-ctrl-c"])
def test_clean_up_code_with_an_import_runs_to_its_end(
    swallowed: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only an import of the command itself raises a lost Ctrl-C, not one in its clean-up."""
    cleaned_up: list[str] = []

    def cleaning_up(args: object, out: object) -> int:
        try:
            with contextlib.suppress(*([KeyboardInterrupt] if swallowed else [])):
                signal.raise_signal(signal.SIGINT)
            raise NameError("name '_ndimage_api' is not defined")
        finally:
            import json

            cleaned_up.append(json.__name__)

    monkeypatch.setattr(cli, "_dispatch", cleaning_up)
    assert cli.main(["info", "unused.mrcast"]) == 130
    assert cleaned_up == ["json"]


@pytest.mark.usefixtures("default_sigint")
def test_a_ctrl_c_lost_earlier_is_raised_by_the_next_import(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    went_on: list[str] = []

    def importing(args: object, out: object) -> int:
        with contextlib.suppress(KeyboardInterrupt):
            signal.raise_signal(signal.SIGINT)
        import json

        went_on.append(json.__name__)
        return cli.EXIT_OK

    monkeypatch.setattr(cli, "_dispatch", importing)
    try:
        raise ValueError("handled by the caller")
    except ValueError:  # an exception that the caller handles is not clean-up of the command
        assert cli.main(["info", "unused.mrcast"]) == 130
    assert went_on == []


@pytest.mark.usefixtures("default_sigint")
def test_an_error_after_a_swallowed_ctrl_c_is_reported_as_interrupted(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def failing(args: object, out: object) -> int:
        with contextlib.suppress(KeyboardInterrupt):
            signal.raise_signal(signal.SIGINT)
        raise NameError("name '_ndimage_api' is not defined")

    monkeypatch.setattr(cli, "_dispatch", failing)
    assert cli.main(["info", "unused.mrcast"]) == 130
    assert capsys.readouterr().err == "error: interrupted\n"


@pytest.mark.usefixtures("default_sigint")
def test_a_command_that_finished_after_a_swallowed_ctrl_c_is_not_interrupted(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def finishing(args: object, out: object) -> int:
        with contextlib.suppress(KeyboardInterrupt):
            signal.raise_signal(signal.SIGINT)
        return cli.EXIT_OK

    monkeypatch.setattr(cli, "_dispatch", finishing)
    assert cli.main(["info", "unused.mrcast"]) == cli.EXIT_OK
    assert capsys.readouterr().err == ""


def _own_handler(signum: int, frame: object) -> None:
    """Stand for a SIGINT handler of the program that calls ``cli.main``."""


@pytest.mark.parametrize("handler", [signal.default_int_handler, signal.SIG_IGN, _own_handler])
def test_the_cli_leaves_the_sigint_handler_of_its_caller(
    handler: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    during: list[object] = []

    def record_handler(args: object, out: object) -> int:
        during.append(signal.getsignal(signal.SIGINT))
        return cli.EXIT_OK

    monkeypatch.setattr(cli, "_dispatch", record_handler)
    previous = signal.signal(signal.SIGINT, handler)  # type: ignore[arg-type]
    try:
        assert cli.main(["info", "unused.mrcast"]) == cli.EXIT_OK
        assert signal.getsignal(signal.SIGINT) is handler
    finally:
        signal.signal(signal.SIGINT, previous)
    # Only Python's default handler is replaced while the command runs.
    assert (during == [handler]) is (handler is not signal.default_int_handler)


@pytest.mark.usefixtures("default_sigint")
def test_the_cli_runs_outside_the_main_thread(monkeypatch: pytest.MonkeyPatch) -> None:
    """No SIGINT handler can be set there; the command runs with everything as it was."""
    state = (signal.default_int_handler, builtins.__import__, sys.unraisablehook)
    during: list[object] = []

    def record_state(args: object, out: object) -> int:
        during.append((signal.getsignal(signal.SIGINT), builtins.__import__, sys.unraisablehook))
        return cli.EXIT_OK

    monkeypatch.setattr(cli, "_dispatch", record_state)
    with ThreadPoolExecutor(max_workers=1) as pool:
        code = pool.submit(cli.main, ["info", "unused.mrcast"]).result(timeout=CLI_TIMEOUT_S)
    assert code == cli.EXIT_OK
    assert during == [state]
    assert (signal.getsignal(signal.SIGINT), builtins.__import__, sys.unraisablehook) == state


def test_the_entry_returns_the_exit_code_of_the_cli(monkeypatch: pytest.MonkeyPatch) -> None:
    from mrfoundry.app import cli_entry

    monkeypatch.setattr(cli, "main", lambda: cli.EXIT_USAGE)
    assert cli_entry.main() == cli.EXIT_USAGE


@pytest.mark.parametrize("handler", [signal.default_int_handler, signal.SIG_IGN])
def test_the_entry_runs_the_cli_with_the_sigint_handler_it_found(
    handler: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The handler that notes a SIGINT during the import is gone when the command runs.

    So is the hook that keeps an ignored ``KeyboardInterrupt`` quiet during the import.
    """
    from mrfoundry.app import cli_entry

    seen: list[object] = []

    def record_handler() -> int:
        seen.append(signal.getsignal(signal.SIGINT))
        return cli.EXIT_OK

    unraisablehook = sys.unraisablehook
    previous = signal.signal(signal.SIGINT, handler)  # type: ignore[arg-type]
    try:
        monkeypatch.setattr(cli, "main", record_handler)
        assert cli_entry.main() == cli.EXIT_OK
        assert signal.getsignal(signal.SIGINT) is handler
        assert sys.unraisablehook is unraisablehook
    finally:
        signal.signal(signal.SIGINT, previous)
    assert seen == [handler]


def test_the_entry_module_imports_only_the_standard_library() -> None:
    """Ctrl-C during the import of the entry module itself would still print a traceback."""
    code = (
        "import sys; before = set(sys.modules); import mrfoundry.app.cli_entry; "
        "print(sorted(m for m in set(sys.modules) - before "
        "if m.split('.')[0] not in sys.stdlib_module_names))"
    )
    result = _run([sys.executable, "-c", code])
    assert result.returncode == 0, result.stderr
    assert result.stdout == "['mrfoundry', 'mrfoundry.app', 'mrfoundry.app.cli_entry']\n"


@pytest.mark.skipif(
    _console_script("mrf") is None, reason="the mrf console script is not installed"
)
def test_the_console_script_prints_the_version_and_runs_a_command(tmp_path: Path) -> None:
    mrf = cast(str, _console_script("mrf"))
    version = _run([mrf, "--version"])
    assert version.returncode == 0, version.stderr
    assert version.stdout.startswith("mrf ")
    model = tmp_path / "tetrahedron.stl"
    model.write_text(_TETRAHEDRON_STL, encoding="ascii")
    project = tmp_path / "tetrahedron.mrcast"
    imported = _run([mrf, "import", str(model), "--unit", "mm", "-o", str(project)])
    assert imported.returncode == 0, imported.stderr
    info = _run([mrf, "info", str(project)])
    assert info.returncode == 0, info.stderr
    assert "project: tetrahedron\n" in info.stdout


_TETRAHEDRON_STL = """solid tetrahedron
facet normal 0 0 -1
outer loop
vertex 0 0 0
vertex 0 10 0
vertex 10 0 0
endloop
endfacet
facet normal 0 -1 0
outer loop
vertex 0 0 0
vertex 10 0 0
vertex 0 0 10
endloop
endfacet
facet normal -1 0 0
outer loop
vertex 0 0 0
vertex 0 0 10
vertex 0 10 0
endloop
endfacet
facet normal 1 1 1
outer loop
vertex 10 0 0
vertex 0 10 0
vertex 0 0 10
endloop
endfacet
endsolid tetrahedron
"""
"""A closed tetrahedron with legs of 10 (mm with ``--unit mm``), the smallest watertight STL."""
