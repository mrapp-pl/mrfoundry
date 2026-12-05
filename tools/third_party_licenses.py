"""Generate ``THIRD-PARTY-NOTICES`` for the runtime dependencies of the desktop app.

Everything in the output comes from the metadata of the installed distributions
(``importlib.metadata``): name, version, the declared license (``License-Expression``,
``License`` field, ``License ::`` classifiers), the home page and the license files that the
distribution itself ships in its ``.dist-info`` directory (``License-File`` entries, the
``licenses/`` folder, and top-level files named like ``LICENSE*``, ``COPYING*`` or
``NOTICE*``). Nothing is typed by hand and nothing is guessed: a distribution without a
license file is listed with a note saying so.

The set of distributions is the dependency closure of ``mrf-app`` in the current
environment (``uv sync --all-packages --locked`` installs exactly the locked versions).
Distributions installed from a local directory (the workspace packages ``mrf-*``) are the
project's own code and are not covered here.

The PyInstaller bundle also contains runtime components that are not Python distributions:
the CPython interpreter (``python3xx.dll``) and, on Windows, the Microsoft Visual C++ runtime
DLLs (``vcruntime140*.dll``, ``msvcp140*.dll``). They get their own entries, see
``runtime_notices``.

Usage (from the repository root)::

    uv run python tools/third_party_licenses.py OUTPUT_DIR [--check]

Writes ``OUTPUT_DIR/THIRD-PARTY-NOTICES.txt`` (index and full license texts) and
``OUTPUT_DIR/packages/<name>-<version>/...`` (the license files, copied verbatim). With
``--check`` it also verifies the written output and exits 1 on a problem. This script
states what the packages declare; it draws no legal conclusion.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import re
import shutil
import sys
from dataclasses import dataclass, field
from importlib.metadata import Distribution, PackageNotFoundError, distribution
from pathlib import Path

from packaging.requirements import InvalidRequirement, Requirement
from packaging.utils import canonicalize_name

ROOT_DISTRIBUTION = "mrf-app"
NOTICES_NAME = "THIRD-PARTY-NOTICES.txt"
PACKAGES_DIRNAME = "packages"
OWN_OUTPUTS = frozenset({NOTICES_NAME, PACKAGES_DIRNAME})
NO_LICENSE_FILE_NOTE = "license file not found in package metadata"
# Top-level .dist-info files that older build backends use for license texts.
_LICENSE_LIKE = re.compile(r"^(licen[sc]e|copying|notice|copyright)", re.IGNORECASE)
# A ``License`` metadata field this long (or multi-line) holds a license text, not a name.
_LICENSE_TEXT_MIN_CHARS = 200


@dataclass
class LicenseFile:
    """One license file of a distribution: its path inside the ``.dist-info`` and its text."""

    relative_path: str
    content: bytes
    source: Path | None = None  # the file inside the .dist-info this was read from

    @property
    def text(self) -> str:
        return self.content.decode("utf-8", errors="replace")


@dataclass
class PackageNotice:
    """What one distribution declares about its license, and its license files."""

    name: str
    version: str
    license_expression: str | None
    license_field: str | None
    classifiers: list[str]
    home_page: str | None
    license_files: list[LicenseFile] = field(default_factory=list)
    note: str | None = None  # a fixed statement for entries that are not Python distributions

    @property
    def declared(self) -> str:
        """The declared license in one line, as written in the metadata."""
        parts: list[str] = []
        if self.license_expression:
            parts.append(self.license_expression)
        if self.license_field and not _is_license_text(self.license_field):
            parts.append(self.license_field)
        parts.extend(self.classifiers)
        if not parts and self.license_field:
            parts.append("see the License field text below")
        if not parts and self.note:
            return "Microsoft Software License Terms; text not included, see the note below"
        return "; ".join(parts) if parts else "not declared in package metadata"

    @property
    def license_note(self) -> str | None:
        """A plain statement when the shipped files cannot be the declared license text.

        This is the case when every shipped file is a ``LicenseRef-*`` file (a custom license
        reference, for example Qt's commercial license) that the declared license expression
        does not mention. It states what the package ships and declares and decides nothing.
        """
        if self.note:
            return self.note
        expression = self.license_expression or self.license_field
        if not self.license_files or not expression or _is_license_text(expression):
            return None
        names = [Path(lf.relative_path).name for lf in self.license_files]
        if not all(name.startswith("LicenseRef-") for name in names):
            return None
        if any(Path(name).stem in expression for name in names):
            return None
        return (
            f"The package ships only {', '.join(names)}; the declared license is "
            f"{expression}; the text of the declared license is not included in the "
            "package. This file does not decide which license applies (issue #30, ADR 0002)."
        )

    @property
    def directory(self) -> str:
        return f"{self.name}-{self.version}"


def _is_license_text(value: str) -> bool:
    return "\n" in value.strip() or len(value) >= _LICENSE_TEXT_MIN_CHARS


def _is_local_install(dist: Distribution) -> bool:
    """True for a distribution installed from a local directory (a workspace package)."""
    raw = dist.read_text("direct_url.json")
    if not raw:
        return False
    try:
        info = json.loads(raw)
    except ValueError:
        return False
    return str(info.get("url", "")).startswith("file:") and "archive_info" not in info


def runtime_closure(root: str = ROOT_DISTRIBUTION) -> tuple[list[Distribution], list[str]]:
    """Return the installed dependency closure of ``root`` and a list of problems.

    Requirements whose environment marker is false, and extras nobody asks for, are skipped.
    A required distribution that is not installed is reported as a problem. Local (workspace)
    distributions are followed but not returned.
    """
    problems: list[str] = []
    seen: dict[str, Distribution] = {}
    queue = [canonicalize_name(root)]
    while queue:
        name = queue.pop()
        if name in seen:
            continue
        try:
            dist = distribution(name)
        except PackageNotFoundError:
            problems.append(f"required distribution {name!r} is not installed")
            continue
        seen[name] = dist
        for line in dist.requires or []:
            try:
                req = Requirement(line)
            except InvalidRequirement:
                problems.append(f"{name}: unparsable requirement {line!r}")
                continue
            if req.marker is not None and not req.marker.evaluate({"extra": ""}):
                continue
            queue.append(canonicalize_name(req.name))
    external = [d for n, d in sorted(seen.items()) if not _is_local_install(d)]
    return external, problems


def _dist_info_dir(dist: Distribution) -> Path | None:
    """The ``.dist-info`` directory of ``dist``, or None when it is not on a file system."""
    path = getattr(dist, "_path", None)
    return Path(str(path)) if path is not None else None


def _license_files(dist: Distribution) -> list[LicenseFile]:
    """Collect the license files that ``dist`` ships inside its ``.dist-info`` directory."""
    info = _dist_info_dir(dist)
    if info is None or not info.is_dir():
        return []
    candidates: list[Path] = []
    for declared in dist.metadata.get_all("License-File") or []:
        # Metadata 2.4 puts them under licenses/; older wheels put them at the top level.
        for base in (info / "licenses", info):
            if (base / declared).is_file():
                candidates.append(base / declared)
                break
    licenses_dir = info / "licenses"
    if licenses_dir.is_dir():
        candidates.extend(sorted(p for p in licenses_dir.rglob("*") if p.is_file()))
    candidates.extend(
        sorted(p for p in info.iterdir() if p.is_file() and _LICENSE_LIKE.match(p.name))
    )
    files: list[LicenseFile] = []
    seen_paths: set[Path] = set()
    for path in candidates:
        resolved = path.resolve()
        if resolved in seen_paths:
            continue
        seen_paths.add(resolved)
        files.append(LicenseFile(path.relative_to(info).as_posix(), path.read_bytes(), path))
    return files


def collect_notice(dist: Distribution) -> PackageNotice:
    """Read the license-related metadata and license files of one distribution."""
    meta = dist.metadata
    classifiers = [c for c in meta.get_all("Classifier") or [] if c.startswith("License ::")]
    home_page = meta.get("Home-page")
    if not home_page:
        for entry in meta.get_all("Project-URL") or []:
            label, _, url = entry.partition(",")
            if label.strip().lower() in ("homepage", "home", "home page", "source", "repository"):
                home_page = url.strip()
                break
    return PackageNotice(
        name=meta["Name"],
        version=meta["Version"],
        license_expression=meta.get("License-Expression"),
        license_field=(meta.get("License") or "").strip() or None,
        classifiers=classifiers,
        home_page=home_page or None,
        license_files=_license_files(dist),
    )


# --- Runtime components bundled by PyInstaller that are not Python distributions ---------

# The CPython license is read from the interpreter that runs the build (and that PyInstaller
# bundles): the file LICENSE.txt in ``sys.base_prefix`` of a python.org or uv
# (python-build-standalone) Windows interpreter. It is the PSF license text of that release.
CPYTHON_LICENSE_NAMES = ("LICENSE.txt", "LICENSE")

# Microsoft's own statement about redistributing the VC++ runtime files, from "Redistribute
# Visual C++ Files", section "Redistributable files and licensing":
# https://learn.microsoft.com/en-us/cpp/windows/redistributing-visual-cpp-files
# Distribution of the individual binaries is limited to licensed Visual Studio users and is
# subject to the Microsoft Software License Terms, listed in the Visual Studio License
# Directory. The text of those terms is NOT copied here.
# TODO(source): the license text itself must come from Microsoft (License Directory,
# "Distributable Code" section of the Visual Studio 2022 terms); a human decides what to ship.
MSVC_REDISTRIBUTION_DOC = (
    "https://learn.microsoft.com/en-us/cpp/windows/redistributing-visual-cpp-files"
)
MSVC_LICENSE_DIRECTORY = "https://visualstudio.microsoft.com/license-terms/"
MSVC_NOTE = (
    "The bundle contains Microsoft Visual C++ runtime DLLs (vcruntime140*.dll, "
    "msvcp140*.dll, vcomp140*.dll, in the application folder and inside several packages). "
    "Microsoft states that distributing these files is limited to licensed Visual Studio "
    f"users and subject to the Microsoft Software License Terms ({MSVC_REDISTRIBUTION_DOC}). "
    f"The terms are listed in the Visual Studio License Directory ({MSVC_LICENSE_DIRECTORY}). "
    "Their text is not included in this file."
)


def cpython_notice(base_prefix: str | None = None) -> tuple[PackageNotice | None, list[str]]:
    """The notice for the bundled CPython: PSF license text from the interpreter's own file."""
    prefix = Path(sys.base_prefix if base_prefix is None else base_prefix)
    for name in CPYTHON_LICENSE_NAMES:
        path = prefix / name
        if path.is_file():
            notice = PackageNotice(
                name="CPython",
                version=platform.python_version(),
                license_expression="PSF-2.0",
                license_field=None,
                classifiers=[],
                home_page="https://www.python.org/",
                license_files=[LicenseFile(name, path.read_bytes(), path)],
            )
            return notice, []
    return None, [f"no CPython license file ({' or '.join(CPYTHON_LICENSE_NAMES)}) in {prefix}"]


def msvc_notice() -> PackageNotice:
    """The notice for the Microsoft VC++ runtime DLLs (no license text, see ``MSVC_NOTE``)."""
    return PackageNotice(
        name="Microsoft Visual C++ Runtime",
        version="14.x (vcruntime140, msvcp140, vcomp140)",
        license_expression=None,
        license_field=None,
        classifiers=[],
        home_page=MSVC_REDISTRIBUTION_DOC,
        note=MSVC_NOTE,
    )


def runtime_notices(
    base_prefix: str | None = None, windows: bool | None = None
) -> tuple[list[PackageNotice], list[str]]:
    """Notices for the bundled runtime. On other platforms: CPython only, no problems."""
    found: list[PackageNotice] = []
    on_windows = (sys.platform == "win32") if windows is None else windows
    notice, problems = cpython_notice(base_prefix)
    if notice is not None:
        found.append(notice)
    if on_windows:
        found.append(msvc_notice())
    else:
        problems = []  # the notices only ship in the Windows bundle; other builds may lack it
    return found, problems


def collect_notices(root: str = ROOT_DISTRIBUTION) -> tuple[list[PackageNotice], list[str]]:
    """Notices of the runtime closure of ``root``, sorted by name, and the problems found.

    For the real application (``mrf-app``) the bundled CPython and VC++ runtime entries are
    included as well.
    """
    dists, problems = runtime_closure(root)
    notices = [collect_notice(d) for d in dists]
    if root == ROOT_DISTRIBUTION:
        extra, extra_problems = runtime_notices()
        notices += extra
        problems += extra_problems
    return sorted(notices, key=lambda n: n.name.lower()), problems


def render_notices(notices: list[PackageNotice]) -> str:
    """Render the notices file: an index, then every package with its license texts."""
    rule = "=" * 78
    out: list[str] = [
        "THIRD-PARTY NOTICES",
        "",
        "This file lists the third-party Python distributions that the application depends",
        "on at run time, generated from the metadata of the installed packages. For each one",
        "it gives the name, the version, the license as declared in the package metadata,",
        "the home page and the license files shipped inside the package itself, copied",
        "verbatim. Where a package ships no license file the entry says:",
        f"{NO_LICENSE_FILE_NOTE}. It also lists the runtime components bundled with the",
        "application that are not Python packages: CPython (license text from the",
        "interpreter's own LICENSE file) and, on Windows, the Microsoft Visual C++ runtime.",
        "",
        f"Copies of the license files are also in the {PACKAGES_DIRNAME}/ folder next to this",
        "file. The application's own packages (mrf-*) are not covered by this file.",
        "",
        f"Entries: {len(notices)}",
        "",
        "INDEX",
        "",
    ]
    for n in notices:
        flag = " [see note below]" if n.license_note else ""
        out.append(f"  {n.name} {n.version} - {n.declared}{flag}")
    for n in notices:
        out += ["", rule, f"{n.name} {n.version}", rule, ""]
        out.append(f"Declared license: {n.declared}")
        out.append(f"Home page: {n.home_page or 'not declared in package metadata'}")
        if n.license_note:
            out.append(f"NOTE: {n.license_note}")
        if n.license_files:
            out.append(f"License files: {len(n.license_files)}")
        elif n.note:
            out.append("License files: none included, see the note above")
        else:
            out.append(f"License files: {NO_LICENSE_FILE_NOTE}")
        for lf in n.license_files:
            out += ["", f"--- {lf.relative_path} ---", "", lf.text.rstrip(), ""]
        if n.license_field and _is_license_text(n.license_field):
            out += [
                "",
                "--- text of the License field of the package metadata ---",
                "",
                n.license_field,
                "",
            ]
    return "\n".join(out).rstrip() + "\n"


def write_output(notices: list[PackageNotice], output_dir: Path) -> None:
    """Write the notices file and the verbatim license file copies into ``output_dir``."""
    if output_dir.exists():
        if not output_dir.is_dir():
            raise ValueError(f"{output_dir} exists and is not a directory")
        foreign = sorted(p.name for p in output_dir.iterdir() if p.name not in OWN_OUTPUTS)
        if foreign:
            raise ValueError(
                f"refusing to delete {output_dir}: it contains files that are not output of "
                f"this tool ({', '.join(foreign[:5])}); pass an empty or new directory"
            )
        shutil.rmtree(output_dir)
    output_dir.mkdir(parents=True)
    (output_dir / NOTICES_NAME).write_text(render_notices(notices), encoding="utf-8", newline="\n")
    for n in notices:
        for lf in n.license_files:
            target = output_dir / PACKAGES_DIRNAME / n.directory / lf.relative_path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(lf.content)


def check_output(notices: list[PackageNotice], output_dir: Path) -> list[str]:
    """Verify a written output directory against ``notices``; return the problems."""
    problems: list[str] = []
    notices_file = output_dir / NOTICES_NAME
    if not notices_file.is_file() or notices_file.stat().st_size == 0:
        return [f"{notices_file}: missing or empty"]
    text = notices_file.read_bytes().decode("utf-8")  # no newline translation
    if text != render_notices(notices):
        problems.append(f"{notices_file}: differs from the notices rendered from the metadata")
    if not notices:
        problems.append("no third-party packages found")
    for n in notices:
        if f"{n.name} {n.version}" not in text:
            problems.append(f"{n.name} {n.version}: not in {NOTICES_NAME}")
        for lf in n.license_files:
            copy = output_dir / PACKAGES_DIRNAME / n.directory / lf.relative_path
            # Compare with the package's file on disk, not with the bytes read earlier.
            reference = lf.source.read_bytes() if lf.source is not None else lf.content
            if not copy.is_file() or hashlib.sha256(copy.read_bytes()).digest() != (
                hashlib.sha256(reference).digest()
            ):
                problems.append(f"{copy}: missing or differs from the package's file")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("output_dir", type=Path)
    parser.add_argument("--check", action="store_true", help="verify the written output")
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    notices, problems = collect_notices()
    try:
        write_output(notices, args.output_dir)
    except ValueError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    if args.check:
        problems += check_output(notices, args.output_dir)
    for problem in problems:
        print(f"error: {problem}", file=sys.stderr)
    without = [n for n in notices if not n.license_files and not n.note]
    print(f"{len(notices)} entries, {len(notices) - len(without)} with license files")
    for n in without:
        print(f"  no license file in metadata: {n.name} {n.version} (declared: {n.declared})")
    print(f"Wrote {args.output_dir / NOTICES_NAME}")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
