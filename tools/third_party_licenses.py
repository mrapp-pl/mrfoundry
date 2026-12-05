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
DLLs (``vcruntime140*.dll``, ``msvcp140*.dll``), OpenSSL (``libcrypto-3*.dll``,
``libssl-3*.dll``) and libffi (``libffi-8.dll``). They get their own entries, see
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


# --- Native libraries that ship with the CPython Windows runtime --------------------------
#
# The CPython LICENSE.txt does not contain the OpenSSL or libffi license texts (checked on
# the python.org/uv 3.13 Windows interpreter: no mention of either), so they are embedded
# here, copied verbatim from the upstream projects. The bundle contains libcrypto-3*.dll and
# libssl-3*.dll (OpenSSL) and libffi-8.dll (libffi), copied from the interpreter's DLLs.

# OpenSSL 3.x is licensed under the Apache License 2.0. The text is the file LICENSE.txt of
# the tag openssl-3.5.9 of https://github.com/openssl/openssl (also published at
# https://www.openssl.org/source/license.html). All OpenSSL 3.x releases carry this text.
OPENSSL_LICENSE_URL = "https://www.openssl.org/source/license.html"
OPENSSL_LICENSE_TEXT = r"""
                                 Apache License
                           Version 2.0, January 2004
                        https://www.apache.org/licenses/

   TERMS AND CONDITIONS FOR USE, REPRODUCTION, AND DISTRIBUTION

   1. Definitions.

      "License" shall mean the terms and conditions for use, reproduction,
      and distribution as defined by Sections 1 through 9 of this document.

      "Licensor" shall mean the copyright owner or entity authorized by
      the copyright owner that is granting the License.

      "Legal Entity" shall mean the union of the acting entity and all
      other entities that control, are controlled by, or are under common
      control with that entity. For the purposes of this definition,
      "control" means (i) the power, direct or indirect, to cause the
      direction or management of such entity, whether by contract or
      otherwise, or (ii) ownership of fifty percent (50%) or more of the
      outstanding shares, or (iii) beneficial ownership of such entity.

      "You" (or "Your") shall mean an individual or Legal Entity
      exercising permissions granted by this License.

      "Source" form shall mean the preferred form for making modifications,
      including but not limited to software source code, documentation
      source, and configuration files.

      "Object" form shall mean any form resulting from mechanical
      transformation or translation of a Source form, including but
      not limited to compiled object code, generated documentation,
      and conversions to other media types.

      "Work" shall mean the work of authorship, whether in Source or
      Object form, made available under the License, as indicated by a
      copyright notice that is included in or attached to the work
      (an example is provided in the Appendix below).

      "Derivative Works" shall mean any work, whether in Source or Object
      form, that is based on (or derived from) the Work and for which the
      editorial revisions, annotations, elaborations, or other modifications
      represent, as a whole, an original work of authorship. For the purposes
      of this License, Derivative Works shall not include works that remain
      separable from, or merely link (or bind by name) to the interfaces of,
      the Work and Derivative Works thereof.

      "Contribution" shall mean any work of authorship, including
      the original version of the Work and any modifications or additions
      to that Work or Derivative Works thereof, that is intentionally
      submitted to Licensor for inclusion in the Work by the copyright owner
      or by an individual or Legal Entity authorized to submit on behalf of
      the copyright owner. For the purposes of this definition, "submitted"
      means any form of electronic, verbal, or written communication sent
      to the Licensor or its representatives, including but not limited to
      communication on electronic mailing lists, source code control systems,
      and issue tracking systems that are managed by, or on behalf of, the
      Licensor for the purpose of discussing and improving the Work, but
      excluding communication that is conspicuously marked or otherwise
      designated in writing by the copyright owner as "Not a Contribution."

      "Contributor" shall mean Licensor and any individual or Legal Entity
      on behalf of whom a Contribution has been received by Licensor and
      subsequently incorporated within the Work.

   2. Grant of Copyright License. Subject to the terms and conditions of
      this License, each Contributor hereby grants to You a perpetual,
      worldwide, non-exclusive, no-charge, royalty-free, irrevocable
      copyright license to reproduce, prepare Derivative Works of,
      publicly display, publicly perform, sublicense, and distribute the
      Work and such Derivative Works in Source or Object form.

   3. Grant of Patent License. Subject to the terms and conditions of
      this License, each Contributor hereby grants to You a perpetual,
      worldwide, non-exclusive, no-charge, royalty-free, irrevocable
      (except as stated in this section) patent license to make, have made,
      use, offer to sell, sell, import, and otherwise transfer the Work,
      where such license applies only to those patent claims licensable
      by such Contributor that are necessarily infringed by their
      Contribution(s) alone or by combination of their Contribution(s)
      with the Work to which such Contribution(s) was submitted. If You
      institute patent litigation against any entity (including a
      cross-claim or counterclaim in a lawsuit) alleging that the Work
      or a Contribution incorporated within the Work constitutes direct
      or contributory patent infringement, then any patent licenses
      granted to You under this License for that Work shall terminate
      as of the date such litigation is filed.

   4. Redistribution. You may reproduce and distribute copies of the
      Work or Derivative Works thereof in any medium, with or without
      modifications, and in Source or Object form, provided that You
      meet the following conditions:

      (a) You must give any other recipients of the Work or
          Derivative Works a copy of this License; and

      (b) You must cause any modified files to carry prominent notices
          stating that You changed the files; and

      (c) You must retain, in the Source form of any Derivative Works
          that You distribute, all copyright, patent, trademark, and
          attribution notices from the Source form of the Work,
          excluding those notices that do not pertain to any part of
          the Derivative Works; and

      (d) If the Work includes a "NOTICE" text file as part of its
          distribution, then any Derivative Works that You distribute must
          include a readable copy of the attribution notices contained
          within such NOTICE file, excluding those notices that do not
          pertain to any part of the Derivative Works, in at least one
          of the following places: within a NOTICE text file distributed
          as part of the Derivative Works; within the Source form or
          documentation, if provided along with the Derivative Works; or,
          within a display generated by the Derivative Works, if and
          wherever such third-party notices normally appear. The contents
          of the NOTICE file are for informational purposes only and
          do not modify the License. You may add Your own attribution
          notices within Derivative Works that You distribute, alongside
          or as an addendum to the NOTICE text from the Work, provided
          that such additional attribution notices cannot be construed
          as modifying the License.

      You may add Your own copyright statement to Your modifications and
      may provide additional or different license terms and conditions
      for use, reproduction, or distribution of Your modifications, or
      for any such Derivative Works as a whole, provided Your use,
      reproduction, and distribution of the Work otherwise complies with
      the conditions stated in this License.

   5. Submission of Contributions. Unless You explicitly state otherwise,
      any Contribution intentionally submitted for inclusion in the Work
      by You to the Licensor shall be under the terms and conditions of
      this License, without any additional terms or conditions.
      Notwithstanding the above, nothing herein shall supersede or modify
      the terms of any separate license agreement you may have executed
      with Licensor regarding such Contributions.

   6. Trademarks. This License does not grant permission to use the trade
      names, trademarks, service marks, or product names of the Licensor,
      except as required for reasonable and customary use in describing the
      origin of the Work and reproducing the content of the NOTICE file.

   7. Disclaimer of Warranty. Unless required by applicable law or
      agreed to in writing, Licensor provides the Work (and each
      Contributor provides its Contributions) on an "AS IS" BASIS,
      WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or
      implied, including, without limitation, any warranties or conditions
      of TITLE, NON-INFRINGEMENT, MERCHANTABILITY, or FITNESS FOR A
      PARTICULAR PURPOSE. You are solely responsible for determining the
      appropriateness of using or redistributing the Work and assume any
      risks associated with Your exercise of permissions under this License.

   8. Limitation of Liability. In no event and under no legal theory,
      whether in tort (including negligence), contract, or otherwise,
      unless required by applicable law (such as deliberate and grossly
      negligent acts) or agreed to in writing, shall any Contributor be
      liable to You for damages, including any direct, indirect, special,
      incidental, or consequential damages of any character arising as a
      result of this License or out of the use or inability to use the
      Work (including but not limited to damages for loss of goodwill,
      work stoppage, computer failure or malfunction, or any and all
      other commercial damages or losses), even if such Contributor
      has been advised of the possibility of such damages.

   9. Accepting Warranty or Additional Liability. While redistributing
      the Work or Derivative Works thereof, You may choose to offer,
      and charge a fee for, acceptance of support, warranty, indemnity,
      or other liability obligations and/or rights consistent with this
      License. However, in accepting such obligations, You may act only
      on Your own behalf and on Your sole responsibility, not on behalf
      of any other Contributor, and only if You agree to indemnify,
      defend, and hold each Contributor harmless for any liability
      incurred by, or claims asserted against, such Contributor by reason
      of your accepting any such warranty or additional liability.

   END OF TERMS AND CONDITIONS
"""

# The text is the file LICENSE of the tag v3.5.2 of https://github.com/libffi/libffi
# (MIT-style license). The bundled libffi-8.dll carries no version resource and no version
# string, so its exact version is not known.
# TODO(source): the libffi version of the interpreter build (python-build-standalone); only
# the copyright years of the text below depend on it.
LIBFFI_LICENSE_URL = "https://github.com/libffi/libffi/blob/v3.5.2/LICENSE"
LIBFFI_LICENSE_TEXT = r"""libffi - Copyright (c) 1996-2025  Anthony Green, Red Hat, Inc and others.
See source files for details.

Permission is hereby granted, free of charge, to any person obtaining
a copy of this software and associated documentation files (the
``Software''), to deal in the Software without restriction, including
without limitation the rights to use, copy, modify, merge, publish,
distribute, sublicense, and/or sell copies of the Software, and to
permit persons to whom the Software is furnished to do so, subject to
the following conditions:

The above copyright notice and this permission notice shall be
included in all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED ``AS IS'', WITHOUT WARRANTY OF ANY KIND,
EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF
MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT.
IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY
CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT,
TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE
SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.
"""
LIBFFI_VERSION_UNKNOWN = "8 (libffi-8.dll, exact version not determinable)"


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


def openssl_version(version_string: str | None = None) -> str:
    """The OpenSSL version of the build interpreter, e.g. ``3.5.9``, from ``ssl.OPENSSL_VERSION``.

    The bundle ships the OpenSSL DLLs of that interpreter. Falls back to ``3.x`` (the Apache-2.0
    series the license text covers) when the ``ssl`` module or its version string is missing.
    """
    if version_string is None:
        try:
            import ssl
        except ImportError:
            return "3.x"
        version_string = ssl.OPENSSL_VERSION
    match = re.match(r"OpenSSL (3\.\d+\.\d+)", version_string)
    return match.group(1) if match else "3.x"


def openssl_notice(version_string: str | None = None) -> PackageNotice:
    """The notice for the bundled OpenSSL (libcrypto-3*.dll, libssl-3*.dll)."""
    return PackageNotice(
        name="OpenSSL",
        version=openssl_version(version_string),
        license_expression="Apache-2.0",
        license_field=None,
        classifiers=[],
        home_page="https://www.openssl.org/",
        license_files=[LicenseFile("LICENSE.txt", OPENSSL_LICENSE_TEXT.encode("utf-8"))],
    )


def libffi_notice() -> PackageNotice:
    """The notice for the bundled libffi (libffi-8.dll)."""
    return PackageNotice(
        name="libffi",
        version=LIBFFI_VERSION_UNKNOWN,
        license_expression="MIT",
        license_field=None,
        classifiers=[],
        home_page="https://github.com/libffi/libffi",
        license_files=[LicenseFile("LICENSE", LIBFFI_LICENSE_TEXT.encode("utf-8"))],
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
        found += [msvc_notice(), openssl_notice(), libffi_notice()]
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
        "interpreter's own LICENSE file) and, on Windows, the Microsoft Visual C++ runtime,",
        "OpenSSL and libffi.",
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
