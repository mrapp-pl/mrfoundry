"""Temporary (issue #3107, do not merge): facts about the Visual C++ runtime DLLs of the bundle.

``facts BUNDLE``     compare the runtime DLLs with originals fetched from Microsoft
``swap BUNDLE SRC``  replace the DLLs with normal names by those of the folder SRC
``steps WORKFLOW OUT``  write the run blocks of build-windows.yml used by the swap job
"""

import hashlib
import io
import json
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pefile
from asn1crypto import cms

RUNTIME = re.compile(
    r"(?:msvcp|vcruntime|vcomp|concrt|vccorlib|vcamp|mfc|atl)\d+[\w-]*\.dll\Z", re.I
)
HASHED = re.compile(r"-[0-9a-f]{32}\.dll\Z", re.I)
CHANNELS = (
    "https://aka.ms/vs/16/release/channel",
    "https://aka.ms/vs/17/release/channel",
    "https://aka.ms/vs/18/stable/channel",
)
STEPS = (
    "Write the smoke test script",
    "Smoke test of the bundle (QT_OPENGL not set, no GPU driver)",
    "Second start (warm file cache)",
    "Smoke test of the bundle (QT_OPENGL=software)",
    "Check that Windows finds the DLLs the mrf-native module links to (#1775)",
    "[installer checks] mrf.exe --help (bundle)",
    "[installer checks] mrf.exe --help (installed)",
    "[installer checks] installed mrf.exe: STEP import and export-step (AP214, AP242)",
    "[installer checks] installed mrf.exe: main CLI flow "
    "(analyze, run, info, set-mold, hot-spots, report, solidify)",
)


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def base_name(name: str) -> str:
    return re.sub(r"-[0-9a-f]{32}(?=\.dll\Z)", "", name.lower())


class Dll:
    """One DLL: version, hash of the file, hash without the signature, exports."""

    def __init__(self, data: bytes, where: str) -> None:
        self.data, self.where, self.sha = data, where, sha(data)
        pe = pefile.PE(data=data)
        header = pe.OPTIONAL_HEADER
        entry = header.DATA_DIRECTORY[4]
        checksum, directory = header.get_file_offset() + 64, entry.get_file_offset()
        end = entry.VirtualAddress or len(data)
        # What Authenticode covers: all but the checksum, the directory entry and the signature.
        self.covered = data[:checksum] + data[checksum + 4 : directory] + data[directory + 8 : end]
        self.body = sha(self.covered)
        self.trailing = len(data) - end - entry.Size
        self.signer, self.digest_ok = "-", False
        if entry.Size:
            size = struct.unpack("<I", data[end : end + 4])[0]
            blob = data[end + 8 : end + size]
            signed = cms.ContentInfo.load(blob)["content"]
            serial = signed["signer_infos"][0]["sid"].chosen["serial_number"].native
            for cert in signed["certificates"]:
                if cert.chosen.serial_number == serial:
                    self.signer = cert.chosen.subject.native.get("common_name", "?")
            self.digest_ok = bytes.fromhex(self.body) in blob
        fixed = pe.VS_FIXEDFILEINFO[0]
        ms, ls = fixed.FileVersionMS, fixed.FileVersionLS
        self.version = f"{ms >> 16}.{ms & 0xFFFF}.{ls >> 16}.{ls & 0xFFFF}"
        self.machine = pe.FILE_HEADER.Machine
        table = getattr(pe, "DIRECTORY_ENTRY_EXPORT", None)
        self.names = {s.name for s in table.symbols if s.name} if table else set()
        self.ordinals = {s.ordinal for s in table.symbols if not s.name} if table else set()
        self.original = ""
        for info in getattr(pe, "FileInfo", [[]])[0]:
            for strings in getattr(info, "StringTable", []):
                self.original = strings.entries.get(b"OriginalFilename", b"").decode().lower()


def try_dll(data: bytes, where: str) -> Dll | None:
    try:
        dll = Dll(data, where)
    except Exception as error:
        print("  not read:", where, repr(error)[:100])
        return None
    return dll if dll.machine == 0x8664 else None


def get(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=120) as reply:
        return reply.read()


def from_channels() -> list[Dll]:
    """The Redist packages of the Visual Studio channels (checked against the manifest hash)."""
    payloads: dict[str, tuple[str, str]] = {}
    for channel in CHANNELS:
        try:
            items = json.loads(get(channel))["channelItems"]
            url = next(
                i["payloads"][0]["url"]
                for i in items
                if i["id"] == "Microsoft.VisualStudio.Manifests.VisualStudio"
            )
            packages = json.loads(get(url))["packages"]
        except Exception as error:
            print("channel failed:", channel, repr(error)[:200])
            continue
        found = 0
        for package in packages:
            name = package["id"]
            if re.search(r"^Microsoft\.VC\..*(CRT|OpenMP).*Redist.*X64", name, re.I):
                for payload in package.get("payloads", []):
                    if payload["fileName"].lower().endswith(".vsix"):
                        found += 1
                        label = f"{name} {package['version']}"
                        payloads[payload["sha256"].lower()] = (label, payload["url"])
        print("channel", channel, "->", url.rsplit("/", 1)[-1], len(packages), "packages,", found)

    def load(item: tuple[str, tuple[str, str]]) -> list[Dll]:
        expected, (label, url) = item
        try:
            data = get(url)
        except Exception as error:
            print("payload failed:", label, repr(error)[:200])
            return []
        if sha(data) != expected:
            print("payload hash differs from the manifest:", label)
            return []
        out = []
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            for name in archive.namelist():
                leaf = name.rsplit("/", 1)[-1]
                if RUNTIME.match(leaf) and "onecore" not in name.lower():
                    out.append(try_dll(archive.read(name), f"VS package {label}: {name}"))
        print("payload", label, sorted({d.version for d in out if d}), url)
        return [d for d in out if d]

    with ThreadPoolExecutor(8) as pool:
        return [dll for part in pool.map(load, sorted(payloads.items())) for dll in part]


def carve(path: Path, label: str, depth: int = 0) -> list[Dll]:
    """The runtime DLLs in the cabinets inside a file (vc_redist.x64.exe is not run)."""
    data, out, start = path.read_bytes(), [], 0
    while (start := data.find(b"MSCF\0\0\0\0", start)) >= 0:
        size = struct.unpack("<I", data[start + 8 : start + 12])[0]
        if size < 100 or start + size > len(data):
            start += 4
            continue
        with tempfile.TemporaryDirectory() as folder:
            cab, files = Path(folder) / "c.cab", Path(folder) / "f"
            files.mkdir()
            cab.write_bytes(data[start : start + size])
            subprocess.run(["expand.exe", str(cab), "-F:*", str(files)], capture_output=True)
            for file in files.rglob("*"):
                head = file.read_bytes()[:2] if file.is_file() else b""
                if head == b"MZ" and re.search(r"\.dll", file.name, re.I):
                    out.append(try_dll(file.read_bytes(), f"{label}: {file.name}"))
                elif head == b"MS" and depth < 2:
                    out += carve(file, label, depth + 1)
        start += size
    return [d for d in out if d]


def from_redist(folder: Path) -> list[Dll]:
    out = []
    for exe in sorted(folder.rglob("*.exe")):
        found = carve(exe, f"vc_redist {exe.parent.name}/{exe.name}")
        print("redist", exe, sha(exe.read_bytes()), sorted({d.version for d in found}), len(found))
        out += found
    return out


def from_disk() -> list[Dll]:
    out = []
    roots = [Path(r"C:\Windows\System32")]
    for vs in Path(r"C:\Program Files\Microsoft Visual Studio").glob("*/*/VC/Redist/MSVC"):
        roots += [p for p in vs.glob("*/x64/*") if p.is_dir()]
    roots += [p for p in Path(sys.base_prefix).glob(".") if p.is_dir()]
    for root in roots:
        for file in root.glob("*.dll"):
            if RUNTIME.match(file.name):
                out.append(try_dll(file.read_bytes(), str(file)))
    return [d for d in out if d]


def bundle_dlls(bundle: Path) -> list[Path]:
    return sorted(p for p in bundle.rglob("*.dll") if RUNTIME.match(p.name))


def differences(ours: Dll, other: Dll) -> str:
    if ours.sha == other.sha:
        return "IDENTICAL FILE"
    if ours.body == other.body:
        return "same outside the signature"
    if len(ours.covered) != len(other.covered):
        return f"DIFFERENT, covered length {len(ours.covered)} and {len(other.covered)}"
    count = sum(a != b for a, b in zip(ours.covered, other.covered, strict=True))
    return f"DIFFERENT, {count} of {len(ours.covered)} covered bytes"


def facts(bundle: Path, redist: Path) -> None:
    ours = [Dll(p.read_bytes(), p.relative_to(bundle).as_posix()) for p in bundle_dlls(bundle)]
    print("runtime DLLs in the bundle:", len(ours))
    originals = from_disk() + from_channels() + from_redist(redist)
    print("candidates:", len(originals))
    for dll in ours:
        name = base_name(dll.where.rsplit("/", 1)[-1])
        print(f"\nDLL|{dll.where}|{dll.version}|{len(dll.data)}|{dll.sha}|{dll.signer}")
        print(f"  digest in signature matches: {dll.digest_ok}, trailing bytes: {dll.trailing}")
        if HASHED.search(dll.where):
            print("  hash in the name = start of SHA-256:", dll.where[-36:-4] == dll.sha[:32])
        same_name = [o for o in originals if o.original == name]
        seen = set()
        for other in same_name:
            if other.version == dll.version and (other.sha, other.where) not in seen:
                seen.add((other.sha, other.where))
                print(
                    f"  SAMEVER|{differences(dll, other)}|{other.signer}|{other.sha}|{other.where}"
                )
        if not seen:
            print("  no original of this version; have:", sorted({o.version for o in same_name}))
        for other in same_name:
            if "Visual Studio" in other.where:
                lost = dll.names - other.names, dll.ordinals - other.ordinals
                print(
                    f"  EXPORTS|{len(dll.names)} names, missing in {other.where}: {len(lost[0])}"
                    f" names, {len(lost[1])} ordinals {sorted(lost[0])[:5]}"
                )


def swap(bundle: Path, source: Path) -> None:
    for old in bundle_dlls(bundle):
        if HASHED.search(old.name):
            print("kept", old.relative_to(bundle))
            continue
        new = next(p for p in source.rglob("*.dll") if p.name.lower() == old.name.lower())
        before, after = Dll(old.read_bytes(), ""), Dll(new.read_bytes(), "")
        shutil.copyfile(new, old)
        assert sha(old.read_bytes()) == after.sha
        print(
            f"SWAP|{old.relative_to(bundle)}|{before.version} {before.sha[:16]} {before.signer}|"
            f"{after.version} {after.sha} {after.signer}|{new}"
        )


def steps(workflow: Path, out: Path) -> None:
    import yaml

    found = {
        s["name"]: s
        for s in yaml.safe_load(workflow.read_text("utf-8"))["jobs"]["build"]["steps"]
        if "name" in s
    }
    out.mkdir(parents=True)
    for number, name in enumerate(STEPS):
        step = found[name]
        lines = ["$ErrorActionPreference = 'stop'", f"Write-Host '=== {name}'"]
        lines += [f"$env:{key} = '{value}'" for key, value in step.get("env", {}).items()]
        lines += [step["run"], "if (Test-Path variable:LASTEXITCODE) { exit $LASTEXITCODE }"]
        (out / f"{number}.ps1").write_text("\n".join(lines), "utf-8")


if __name__ == "__main__":
    command, *rest = sys.argv[1:]
    {"facts": facts, "swap": swap, "steps": steps}[command](*map(Path, rest))
