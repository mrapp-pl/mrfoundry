"""OCCT messages stay off stdout and non-ASCII file names are written as ISO 10303-21 escapes."""

import subprocess
import sys
from pathlib import Path

import pytest
from OCP.APIHeaderSection import APIHeaderSection_MakeHeader
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.Message import Message
from OCP.STEPControl import STEPControl_Reader

from mrfoundry.cad import StepError, read_step, write_step
from mrfoundry.cad.step_io import _part21_ascii
from mrfoundry.cad.step_occt import _occt_messages_silenced

BS = "\\"


def _box() -> object:
    return BRepPrimAPI_MakeBox(0.1, 0.05, 0.02).Shape()


def _file_name_line(path: Path) -> bytes:
    return next(line for line in path.read_bytes().split(b"\n") if line.startswith(b"FILE_NAME"))


def _header_name(path: Path) -> str:
    reader = STEPControl_Reader()
    reader.ReadFile(str(path))
    return str(APIHeaderSection_MakeHeader(reader.Model()).Name().ToCString())


def test_write_and_read_print_nothing(tmp_path: Path, capfd: pytest.CaptureFixture[str]) -> None:
    target = tmp_path / "box.step"
    write_step(_box(), target, verify=True)
    read_step(target)
    captured = capfd.readouterr()
    assert captured.out == ""
    assert captured.err == ""


def test_a_failed_read_prints_nothing(tmp_path: Path, capfd: pytest.CaptureFixture[str]) -> None:
    broken = tmp_path / "broken.step"
    broken.write_text("ISO-10303-21;\nHEADER;\nENDSEC;\nDATA;\n#1 = BOGUS(;\nENDSEC;\n")
    with pytest.raises(StepError):
        read_step(broken)
    assert capfd.readouterr().out == ""


# Files the OCCT STEP parser rejects with a syntax error of gravity ``Message_Fail`` (#634):
# an empty file and a header cut off in the middle.
UNPARSABLE = {
    "empty": "",
    "truncated_header": "ISO-10303-21;\nHEADER;\nFILE_DESCRIPTION(('a'),'2;1');\nFILE_NA",
}


@pytest.mark.parametrize("content", UNPARSABLE.values(), ids=UNPARSABLE.keys())
def test_an_unparsable_file_prints_nothing(
    tmp_path: Path, capfd: pytest.CaptureFixture[str], content: str
) -> None:
    broken = tmp_path / "broken.step"
    broken.write_text(content)
    with pytest.raises(StepError, match=r"^cannot parse STEP file: "):
        read_step(broken)
    captured = capfd.readouterr()
    assert captured.out == ""
    assert captured.err == ""


_UNPARSABLE_SCRIPT = """
import sys
from mrfoundry.cad import StepError, read_step
try:
    read_step(sys.argv[1])
except StepError as error:
    sys.exit(0 if str(error) == "cannot parse STEP file: " + sys.argv[1] else 2)
sys.exit(3)
"""


@pytest.mark.parametrize("content", UNPARSABLE.values(), ids=UNPARSABLE.keys())
def test_an_unparsable_file_prints_nothing_in_a_separate_process(
    tmp_path: Path, content: str
) -> None:
    # The parser writes through the C++ stream; a child process collects all of it.
    broken = tmp_path / "broken.step"
    broken.write_text(content)
    result = subprocess.run(
        [sys.executable, "-c", _UNPARSABLE_SCRIPT, str(broken)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0
    assert result.stdout == ""
    assert result.stderr == ""


def test_printers_are_attached_again_after_a_failed_read(tmp_path: Path) -> None:
    messenger = Message.DefaultMessenger_s()
    before = list(messenger.Printers())
    assert before  # OCCT attaches a stream printer by default
    broken = tmp_path / "broken.step"
    broken.write_text("")
    with pytest.raises(StepError):
        read_step(broken)
    assert list(messenger.Printers()) == before


def test_nested_blocks_attach_the_printers_only_at_the_end() -> None:
    messenger = Message.DefaultMessenger_s()
    before = list(messenger.Printers())
    with _occt_messages_silenced():
        with _occt_messages_silenced():
            assert list(messenger.Printers()) == []
        assert list(messenger.Printers()) == []
    assert list(messenger.Printers()) == before


def test_trace_levels_are_restored(tmp_path: Path) -> None:
    printers = list(Message.DefaultMessenger_s().Printers())
    before = [printer.GetTraceLevel() for printer in printers]
    write_step(_box(), tmp_path / "box.step")
    read_step(tmp_path / "box.step")
    assert [printer.GetTraceLevel() for printer in printers] == before


def test_polish_file_name_is_ascii_in_the_header(tmp_path: Path) -> None:
    target = tmp_path / "odlew żeliwny.step"
    write_step(_box(), target)
    line = _file_name_line(target)
    assert line.isascii()
    assert (BS + "X2" + BS + "017C" + BS + "X0" + BS).encode() in line
    assert _header_name(target) == "odlew żeliwny.step"
    assert read_step(target) is not None


def test_file_name_above_the_bmp_uses_x4(tmp_path: Path) -> None:
    target = tmp_path / "a\U0001f600b.step"
    write_step(_box(), target)
    assert _file_name_line(target).isascii()
    assert _header_name(target) == "a\U0001f600b.step"


def test_ascii_names_are_unchanged(tmp_path: Path) -> None:
    target = tmp_path / "it's a box.step"
    write_step(_box(), target)
    assert b"FILE_NAME('it''s a box.step'" in _file_name_line(target)
    assert _header_name(target) == "it's a box.step"


def test_part21_ascii_groups() -> None:
    assert _part21_ascii("abc") == "abc"
    assert _part21_ascii("ż") == BS + "X2" + BS + "017C" + BS + "X0" + BS


_SCRIPT = """
import sys
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from mrfoundry.cad import read_step, write_step
write_step(BRepPrimAPI_MakeBox(0.1, 0.05, 0.02).Shape(), sys.argv[1], verify=True)
read_step(sys.argv[1])
"""


def test_a_separate_process_prints_nothing(tmp_path: Path) -> None:
    # OCCT writes through the C++ stream, which a pytest capture may not see until exit, so
    # the check runs in a child process whose whole stdout and stderr are collected.
    result = subprocess.run(
        [sys.executable, "-c", _SCRIPT, str(tmp_path / "box.step")],
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout == ""
    assert result.stderr == ""
