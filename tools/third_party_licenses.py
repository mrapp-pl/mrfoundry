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
DLLs (``vcruntime140*.dll``, ``msvcp140*.dll``), the Microsoft Universal C Runtime
(``ucrtbase.dll``, ``api-ms-win-*.dll``), OpenSSL (``libcrypto-3*.dll``, ``libssl-3*.dll``),
libffi (``libffi-8.dll``) and the libraries linked statically into CPython's binaries that its
LICENSE.txt does not cover (expat, mpdecimal, zlib, xz/liblzma, bzip2), plus the third-party
components inside CPython that its Doc/license.rst lists (mimalloc, SipHash24, dtoa, the
Unicode database and others). They get their own entries,
see ``runtime_notices``.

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
    declared_text: str | None = None  # the "declared license" line of a note-only entry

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
            return self.declared_text or (
                "Microsoft Software License Terms; text not included, see the note below"
            )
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


# The Universal C Runtime: ucrtbase.dll and the api-ms-win-crt-*.dll / api-ms-win-core-*.dll
# forwarders that PyInstaller copies from the build machine's Windows into the bundle (the
# files carry the company Microsoft Corporation and the product "Microsoft Windows Operating
# System", file version 10.0.26100.1742 in the checked CI bundle). Microsoft's page "Universal
# CRT deployment" says the UCRT is a Windows operating system component and that local
# deployment of the files from the Windows SDK is supported but not recommended:
# https://learn.microsoft.com/en-us/cpp/windows/universal-crt-deployment
# That page states no license terms, so none are described here.
# TODO(source): the license text that applies to these files must come from Microsoft; a
# human decides what to ship.
UCRT_DEPLOYMENT_DOC = "https://learn.microsoft.com/en-us/cpp/windows/universal-crt-deployment"
UCRT_NOTE = (
    "The bundle contains the Microsoft Universal C Runtime (ucrtbase.dll and the "
    "api-ms-win-crt-*.dll and api-ms-win-core-*.dll files in the application folder), "
    "copied from the Windows of the build machine. Microsoft describes the Universal CRT as a "
    f"Windows operating system component ({UCRT_DEPLOYMENT_DOC}). The license terms that "
    "apply to these files are Microsoft's; their text is not included in this file."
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

# The text is the file LICENSE of the tag v3.4.4 of https://github.com/libffi/libffi
# (MIT-style license). libffi-8.dll carries no version resource, but the interpreter that
# the build uses is a python.org Windows build (the CI log shows
# C:\hostedtoolcache\windows\Python\3.13.17\x64), and CPython v3.13.17 pins the libffi
# binary it ships: PCbuild/get_externals.bat, ``libffi-3.4.4``
# (https://github.com/python/cpython/blob/v3.13.17/PCbuild/get_externals.bat). The same
# text is in that interpreter's own LICENSE.txt (libffi 1996-2022).
LIBFFI_LICENSE_URL = "https://github.com/libffi/libffi/blob/v3.4.4/LICENSE"
LIBFFI_LICENSE_TEXT = r"""libffi - Copyright (c) 1996-2022  Anthony Green, Red Hat, Inc and others.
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
LIBFFI_VERSION = "3.4.4"


# --- Libraries linked statically into the CPython Windows binaries ------------------------
#
# The build interpreter is the python.org Windows build of CPython 3.13.17 (the CI log shows
# ``C:\hostedtoolcache\windows\Python\3.13.17\x64``, and python313.dll, pyexpat.pyd,
# _decimal.pyd and _lzma.pyd carry the file version 3.13.17). Its LICENSE.txt contains the
# texts of bzip2, libffi, OpenSSL and Tcl/Tk but NOT of expat, libmpdec, zlib and xz, which are
# linked into the binaries. The authority for what the python.org build links is the CPython
# source at the tag v3.13.17:
#   * PCbuild/get_externals.bat: mpdecimal-4.0.0, xz-5.2.5, zlib-1.3.1, bzip2-1.0.8,
#     libffi-3.4.4, openssl-3.5.9, sqlite-3.50.4.0, tcl/tk-8.6.15.0
#     (https://github.com/python/cpython/blob/v3.13.17/PCbuild/get_externals.bat)
#   * PCbuild/pyexpat.vcxproj and _elementtree.vcxproj compile Modules/expat (XML_STATIC),
#     _decimal.vcxproj compiles mpdecimal's libmpdec, _lzma.vcxproj links the static library
#     built by liblzma.vcxproj (ConfigurationType StaticLibrary), pythoncore.vcxproj
#     (python313.dll) compiles zlib (_Py_HAVE_ZLIB).
# bzip2 (PCbuild/_bz2.vcxproj compiles the library sources into _bz2.pyd) has its own entry
# although CPython's LICENSE.txt also quotes its text: the entry names the file it covers.
# TODO(source): the bundle also holds libcrypto-3.dll and libssl-3.dll (no -x64 suffix, other
# sizes than CPython's libcrypto-3-x64.dll / libssl-3-x64.dll) in _internal/ with no owning
# distribution (inventory of CI run 47693388696). Their OpenSSL version and origin are not
# established, so the OpenSSL entry may not describe them (it states the version of the build
# interpreter's ssl module). No locked dependency ships them; the PyInstaller Qt hook only
# looks for such non-x64 names on a 32-bit build. Do not add text for them until the source
# of those two files is known.
# The bundle has no _sqlite3.pyd and no _tkinter.pyd, so SQLite and Tcl/Tk are not shipped.
# The versions are read from the interpreter where it reports them (pyexpat, zlib, decimal);
# liblzma reports none, so its version is the CPython pin above.
# --- Components inside CPython itself -----------------------------------------------------
#
# These are third-party works that CPython's Doc/license.rst ("Licenses and Acknowledgements
# for Incorporated Software") lists and that are in the files the bundle contains: compiled
# into python313.dll / unicodedata.pyd, or pure Python modules of the standard library. Source
# of every text below: Doc/license.rst of the tag v3.13.17 of https://github.com/python/cpython
# (https://github.com/python/cpython/blob/v3.13.17/Doc/license.rst), the section named in the
# comment of each constant. The texts are the literal blocks of that file, copied verbatim
# by a script (only the common indentation of the reStructuredText block is removed); they
# were not typed or reworded by hand. That these sections apply to the python.org build is
# checked in PCbuild/pythoncore.vcxproj of the same tag, which compiles Python/pyhash.c,
# Python/dtoa.c, Python/hashtable.c, Python/qsbr.c and Modules/_randommodule.c into
# python313.dll.
#
# Left out on purpose, because the files they cover are not part of the Windows bundle: the
# WIDE Project getaddrinfo/getnameinfo (Modules/getaddrinfo.c is not compiled by
# PCbuild/_socket.vcxproj), the kqueue notice of the select module (BSD and macOS only),
# test_epoll (a test), test.support.asyncore/asynchat (test support package) and the W3C C14N
# test suite (test data). The OpenSSL, expat, libffi, zlib and libmpdec sections of the same
# file have their own entries above.
# TODO(source): the file list of the bundle was not compared with this list file by file. An
# entry for a component that is absent from the bundle is harmless; a component of the bundle
# that Doc/license.rst does not list would be a gap, and this list cannot show it.
CPYTHON_NOTICES_SOURCE_URL = "https://github.com/python/cpython/blob/v3.13.17/Doc/license.rst"
CPYTHON_NOTICES_FOR_PYTHON = "3.13.17"

# Doc/license.rst of v3.13.17, section "mimalloc".
MIMALLOC_LICENSE_TEXT = r"""Copyright (c) 2018-2021 Microsoft Corporation, Daan Leijen

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
"""

# Doc/license.rst of v3.13.17, section "SipHash24".
SIPHASH24_LICENSE_TEXT = r"""<MIT License>
Copyright (c) 2013  Marek Majkowski <marek@popcount.org>

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in
all copies or substantial portions of the Software.
</MIT License>

Original location:
   https://github.com/majek/csiphash/

Solution inspired by code from:
   Samuel Neves (supercop/crypto_auth/siphash24/little)
   djb (supercop/crypto_auth/siphash24/little2)
   Jean-Philippe Aumasson (https://131002.net/siphash/siphash24.c)
"""

# Doc/license.rst of v3.13.17, section "strtod and dtoa".
DTOA_LICENSE_TEXT = r"""/****************************************************************
 *
 * The author of this software is David M. Gay.
 *
 * Copyright (c) 1991, 2000, 2001 by Lucent Technologies.
 *
 * Permission to use, copy, modify, and distribute this software for any
 * purpose without fee is hereby granted, provided that this entire notice
 * is included in all copies of any software which is or includes a copy
 * or modification of this software and in all copies of the supporting
 * documentation for such software.
 *
 * THIS SOFTWARE IS BEING PROVIDED "AS IS", WITHOUT ANY EXPRESS OR IMPLIED
 * WARRANTY.  IN PARTICULAR, NEITHER THE AUTHOR NOR LUCENT MAKES ANY
 * REPRESENTATION OR WARRANTY OF ANY KIND CONCERNING THE MERCHANTABILITY
 * OF THIS SOFTWARE OR ITS FITNESS FOR ANY PARTICULAR PURPOSE.
 *
 ***************************************************************/
"""

# Doc/license.rst of v3.13.17, section "Unicode Character Database".
UNICODE_LICENSE_TEXT = r"""UNICODE LICENSE V3

COPYRIGHT AND PERMISSION NOTICE

Copyright © 1991-2026 Unicode, Inc.

NOTICE TO USER: Carefully read the following legal agreement. BY
DOWNLOADING, INSTALLING, COPYING OR OTHERWISE USING DATA FILES, AND/OR
SOFTWARE, YOU UNEQUIVOCALLY ACCEPT, AND AGREE TO BE BOUND BY, ALL OF THE
TERMS AND CONDITIONS OF THIS AGREEMENT. IF YOU DO NOT AGREE, DO NOT
DOWNLOAD, INSTALL, COPY, DISTRIBUTE OR USE THE DATA FILES OR SOFTWARE.

Permission is hereby granted, free of charge, to any person obtaining a
copy of data files and any associated documentation (the "Data Files") or
software and any associated documentation (the "Software") to deal in the
Data Files or Software without restriction, including without limitation
the rights to use, copy, modify, merge, publish, distribute, and/or sell
copies of the Data Files or Software, and to permit persons to whom the
Data Files or Software are furnished to do so, provided that either (a)
this copyright and permission notice appear with all copies of the Data
Files or Software, or (b) this copyright and permission notice appear in
associated Documentation.

THE DATA FILES AND SOFTWARE ARE PROVIDED "AS IS", WITHOUT WARRANTY OF ANY
KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF
MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT OF
THIRD PARTY RIGHTS.

IN NO EVENT SHALL THE COPYRIGHT HOLDER OR HOLDERS INCLUDED IN THIS NOTICE
BE LIABLE FOR ANY CLAIM, OR ANY SPECIAL INDIRECT OR CONSEQUENTIAL DAMAGES,
OR ANY DAMAGES WHATSOEVER RESULTING FROM LOSS OF USE, DATA OR PROFITS,
WHETHER IN AN ACTION OF CONTRACT, NEGLIGENCE OR OTHER TORTIOUS ACTION,
ARISING OUT OF OR IN CONNECTION WITH THE USE OR PERFORMANCE OF THE DATA
FILES OR SOFTWARE.

Except as contained in this notice, the name of a copyright holder shall
not be used in advertising or otherwise to promote the sale, use or other
dealings in these Data Files or Software without prior written
authorization of the copyright holder.
"""

# Doc/license.rst of v3.13.17, section "Mersenne Twister".
MERSENNE_LICENSE_TEXT = r"""A C-program for MT19937, with initialization improved 2002/1/26.
Coded by Takuji Nishimura and Makoto Matsumoto.

Before using, initialize the state by using init_genrand(seed)
or init_by_array(init_key, key_length).

Copyright (C) 1997 - 2002, Makoto Matsumoto and Takuji Nishimura,
All rights reserved.

Redistribution and use in source and binary forms, with or without
modification, are permitted provided that the following conditions
are met:

 1. Redistributions of source code must retain the above copyright
    notice, this list of conditions and the following disclaimer.

 2. Redistributions in binary form must reproduce the above copyright
    notice, this list of conditions and the following disclaimer in the
    documentation and/or other materials provided with the distribution.

 3. The names of its contributors may not be used to endorse or promote
    products derived from this software without specific prior written
    permission.

THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS
"AS IS" AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT
LIMITED TO, THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR
A PARTICULAR PURPOSE ARE DISCLAIMED.  IN NO EVENT SHALL THE COPYRIGHT OWNER OR
CONTRIBUTORS BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL,
EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT LIMITED TO,
PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS OF USE, DATA, OR
PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND ON ANY THEORY OF
LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT (INCLUDING
NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE OF THIS
SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.


Any feedback is very welcome.
http://www.math.sci.hiroshima-u.ac.jp/~m-mat/MT/emt.html
email: m-mat @ math.sci.hiroshima-u.ac.jp (remove space)
"""

# Doc/license.rst of v3.13.17, section "cfuhash".
CFUHASH_LICENSE_TEXT = r"""Copyright (c) 2005 Don Owens
All rights reserved.

This code is released under the BSD license:

Redistribution and use in source and binary forms, with or without
modification, are permitted provided that the following conditions
are met:

  * Redistributions of source code must retain the above copyright
    notice, this list of conditions and the following disclaimer.

  * Redistributions in binary form must reproduce the above
    copyright notice, this list of conditions and the following
    disclaimer in the documentation and/or other materials provided
    with the distribution.

  * Neither the name of the author nor the names of its
    contributors may be used to endorse or promote products derived
    from this software without specific prior written permission.

THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS
"AS IS" AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT
LIMITED TO, THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS
FOR A PARTICULAR PURPOSE ARE DISCLAIMED. IN NO EVENT SHALL THE
COPYRIGHT OWNER OR CONTRIBUTORS BE LIABLE FOR ANY DIRECT, INDIRECT,
INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES
(INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR
SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION)
HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN CONTRACT,
STRICT LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE)
ARISING IN ANY WAY OUT OF THE USE OF THIS SOFTWARE, EVEN IF ADVISED
OF THE POSSIBILITY OF SUCH DAMAGE.
"""

# Doc/license.rst of v3.13.17, section "Global Unbounded Sequences (GUS)".
GUS_LICENSE_TEXT = r"""Copyright (c) 2019,2020 Jeffrey Roberson <jeff@FreeBSD.org>

Redistribution and use in source and binary forms, with or without
modification, are permitted provided that the following conditions
are met:
1. Redistributions of source code must retain the above copyright
   notice unmodified, this list of conditions, and the following
   disclaimer.
2. Redistributions in binary form must reproduce the above copyright
   notice, this list of conditions and the following disclaimer in the
   documentation and/or other materials provided with the distribution.

THIS SOFTWARE IS PROVIDED BY THE AUTHOR "AS IS" AND ANY EXPRESS OR
IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE IMPLIED WARRANTIES
OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE ARE DISCLAIMED.
IN NO EVENT SHALL THE AUTHOR BE LIABLE FOR ANY DIRECT, INDIRECT,
INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT
NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS OF USE,
DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND ON ANY
THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT
(INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE OF
THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.
"""

# Doc/license.rst of v3.13.17, section "asyncio".
ASYNCIO_LICENSE_TEXT = r"""Copyright (c) 2015-2021 MagicStack Inc.  http://magic.io

Permission is hereby granted, free of charge, to any person obtaining
a copy of this software and associated documentation files (the
"Software"), to deal in the Software without restriction, including
without limitation the rights to use, copy, modify, merge, publish,
distribute, sublicense, and/or sell copies of the Software, and to
permit persons to whom the Software is furnished to do so, subject to
the following conditions:

The above copyright notice and this permission notice shall be
included in all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND,
EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF
MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND
NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE
LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION
OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION
WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.
"""

# Doc/license.rst of v3.13.17, section "Cookie management".
COOKIE_LICENSE_TEXT = r"""Copyright 2000 by Timothy O'Malley <timo@alum.mit.edu>

               All Rights Reserved

Permission to use, copy, modify, and distribute this software
and its documentation for any purpose and without fee is hereby
granted, provided that the above copyright notice appear in all
copies and that both that copyright notice and this permission
notice appear in supporting documentation, and that the name of
Timothy O'Malley  not be used in advertising or publicity
pertaining to distribution of the software without specific, written
prior permission.

Timothy O'Malley DISCLAIMS ALL WARRANTIES WITH REGARD TO THIS
SOFTWARE, INCLUDING ALL IMPLIED WARRANTIES OF MERCHANTABILITY
AND FITNESS, IN NO EVENT SHALL Timothy O'Malley BE LIABLE FOR
ANY SPECIAL, INDIRECT OR CONSEQUENTIAL DAMAGES OR ANY DAMAGES
WHATSOEVER RESULTING FROM LOSS OF USE, DATA OR PROFITS,
WHETHER IN AN ACTION OF CONTRACT, NEGLIGENCE OR OTHER TORTIOUS
ACTION, ARISING OUT OF OR IN CONNECTION WITH THE USE OR
PERFORMANCE OF THIS SOFTWARE.
"""

# Doc/license.rst of v3.13.17, section "Execution tracing".
TRACE_LICENSE_TEXT = r"""portions copyright 2001, Autonomous Zones Industries, Inc., all rights...
err...  reserved and offered to the public under the terms of the
Python 2.2 license.
Author: Zooko O'Whielacronx
http://zooko.com/
mailto:zooko@zooko.com

Copyright 2000, Mojam Media, Inc., all rights reserved.
Author: Skip Montanaro

Copyright 1999, Bioreason, Inc., all rights reserved.
Author: Andrew Dalke

Copyright 1995-1997, Automatrix, Inc., all rights reserved.
Author: Skip Montanaro

Copyright 1991-1995, Stichting Mathematisch Centrum, all rights reserved.


Permission to use, copy, modify, and distribute this Python software and
its associated documentation for any purpose without fee is hereby
granted, provided that the above copyright notice appears in all copies,
and that both that copyright notice and this permission notice appear in
supporting documentation, and that the name of neither Automatrix,
Bioreason or Mojam Media be used in advertising or publicity pertaining to
distribution of the software without specific, written prior permission.
"""

# Doc/license.rst of v3.13.17, section "UUencode and UUdecode functions".
UU_LICENSE_TEXT = r"""Copyright 1994 by Lance Ellinghouse
Cathedral City, California Republic, United States of America.
                       All Rights Reserved
Permission to use, copy, modify, and distribute this software and its
documentation for any purpose and without fee is hereby granted,
provided that the above copyright notice appear in all copies and that
both that copyright notice and this permission notice appear in
supporting documentation, and that the name of Lance Ellinghouse
not be used in advertising or publicity pertaining to distribution
of the software without specific, written prior permission.
LANCE ELLINGHOUSE DISCLAIMS ALL WARRANTIES WITH REGARD TO
THIS SOFTWARE, INCLUDING ALL IMPLIED WARRANTIES OF MERCHANTABILITY AND
FITNESS, IN NO EVENT SHALL LANCE ELLINGHOUSE CENTRUM BE LIABLE
FOR ANY SPECIAL, INDIRECT OR CONSEQUENTIAL DAMAGES OR ANY DAMAGES
WHATSOEVER RESULTING FROM LOSS OF USE, DATA OR PROFITS, WHETHER IN AN
ACTION OF CONTRACT, NEGLIGENCE OR OTHER TORTIOUS ACTION, ARISING OUT
OF OR IN CONNECTION WITH THE USE OR PERFORMANCE OF THIS SOFTWARE.

Modified by Jack Jansen, CWI, July 1995:
- Use binascii module to do the actual line-by-line conversion
  between ascii and binary. This results in a 1000-fold speedup. The C
  version is still 5 times faster, though.
- Arguments more compliant with Python standard
"""

# Doc/license.rst of v3.13.17, section "XML Remote Procedure Calls".
XMLRPC_LICENSE_TEXT = r"""    The XML-RPC client interface is

Copyright (c) 1999-2002 by Secret Labs AB
Copyright (c) 1999-2002 by Fredrik Lundh

By obtaining, using, and/or copying this software and/or its
associated documentation, you agree that you have read, understood,
and will comply with the following terms and conditions:

Permission to use, copy, modify, and distribute this software and
its associated documentation for any purpose and without fee is
hereby granted, provided that the above copyright notice appears in
all copies, and that both that copyright notice and this permission
notice appear in supporting documentation, and that the name of
Secret Labs AB or the author not be used in advertising or publicity
pertaining to distribution of the software without specific, written
prior permission.

SECRET LABS AB AND THE AUTHOR DISCLAIMS ALL WARRANTIES WITH REGARD
TO THIS SOFTWARE, INCLUDING ALL IMPLIED WARRANTIES OF MERCHANT-
ABILITY AND FITNESS.  IN NO EVENT SHALL SECRET LABS AB OR THE AUTHOR
BE LIABLE FOR ANY SPECIAL, INDIRECT OR CONSEQUENTIAL DAMAGES OR ANY
DAMAGES WHATSOEVER RESULTING FROM LOSS OF USE, DATA OR PROFITS,
WHETHER IN AN ACTION OF CONTRACT, NEGLIGENCE OR OTHER TORTIOUS
ACTION, ARISING OUT OF OR IN CONNECTION WITH THE USE OR PERFORMANCE
OF THIS SOFTWARE.
"""

# (name, license expression, License field text, file name, license text, where it is)
CPYTHON_INTERNAL_COMPONENTS: tuple[tuple[str, str | None, str | None, str, str, str], ...] = (
    (
        "mimalloc",
        "MIT",
        None,
        "mimalloc-LICENSE.txt",
        MIMALLOC_LICENSE_TEXT,
        "python313.dll (Objects/mimalloc, the allocator of the default build)",
    ),
    (
        "SipHash24",
        "MIT",
        None,
        "siphash24-license.txt",
        SIPHASH24_LICENSE_TEXT,
        "python313.dll (Python/pyhash.c, string and bytes hashing)",
    ),
    (
        "strtod and dtoa (David M. Gay)",
        None,
        "license name not stated by CPython; text below",
        "dtoa-license.txt",
        DTOA_LICENSE_TEXT,
        "python313.dll (Python/dtoa.c, float parsing and formatting)",
    ),
    (
        "Unicode Character Database",
        "Unicode License V3",
        None,
        "unicode-license.txt",
        UNICODE_LICENSE_TEXT,
        "python313.dll (str type) and unicodedata.pyd",
    ),
    (
        "Mersenne Twister",
        None,
        "license name not stated by CPython; text below",
        "mersenne-twister-license.txt",
        MERSENNE_LICENSE_TEXT,
        "python313.dll (Modules/_randommodule.c, the random module)",
    ),
    (
        "cfuhash",
        None,
        "BSD license (as the notice itself says)",
        "cfuhash-license.txt",
        CFUHASH_LICENSE_TEXT,
        "python313.dll (Python/hashtable.c, used by tracemalloc)",
    ),
    (
        "Global Unbounded Sequences (GUS)",
        "BSD-2-Clause",
        None,
        "gus-license.txt",
        GUS_LICENSE_TEXT,
        "python313.dll (Python/qsbr.c, adapted from FreeBSD subr_smr.c)",
    ),
    (
        "asyncio (uvloop 0.16 parts)",
        "MIT",
        None,
        "uvloop-license.txt",
        ASYNCIO_LICENSE_TEXT,
        "Lib/asyncio (pure Python standard library)",
    ),
    (
        "http.cookies (Timothy O'Malley)",
        None,
        "license name not stated by CPython; text below",
        "cookies-license.txt",
        COOKIE_LICENSE_TEXT,
        "Lib/http/cookies.py (pure Python standard library)",
    ),
    (
        "trace (Autonomous Zones Industries)",
        None,
        "license name not stated by CPython; text below",
        "trace-license.txt",
        TRACE_LICENSE_TEXT,
        "Lib/trace.py (pure Python standard library)",
    ),
    (
        "uu codec (Lance Ellinghouse)",
        None,
        "license name not stated by CPython; text below",
        "uu-license.txt",
        UU_LICENSE_TEXT,
        "Lib/encodings/uu_codec.py (pure Python standard library)",
    ),
    (
        "xmlrpc.client (Secret Labs AB)",
        None,
        "license name not stated by CPython; text below",
        "xmlrpc-license.txt",
        XMLRPC_LICENSE_TEXT,
        "Lib/xmlrpc/client.py (pure Python standard library)",
    ),
)

EXPAT_LICENSE_URL = "https://github.com/libexpat/libexpat/blob/R_2_8_5/expat/COPYING"
# Text of expat/COPYING of the tag R_2_8_5 of libexpat/libexpat; it is byte-identical to
# Modules/expat/COPYING of CPython v3.13.17, whose Modules/expat/expat.h defines 2.8.5.
EXPAT_LICENSE_TEXT = r"""
Copyright (c) 1998-2000 Thai Open Source Software Center Ltd and Clark Cooper
Copyright (c) 2001-2025 Expat maintainers

Permission is hereby granted, free of charge, to any person obtaining
a copy of this software and associated documentation files (the
"Software"), to deal in the Software without restriction, including
without limitation the rights to use, copy, modify, merge, publish,
distribute, sublicense, and/or sell copies of the Software, and to
permit persons to whom the Software is furnished to do so, subject to
the following conditions:

The above copyright notice and this permission notice shall be included
in all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND,
EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF
MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT.
IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY
CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT,
TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE
SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.
"""
EXPAT_VERSION_UNKNOWN = "unknown (TODO(source) - pyexpat.EXPAT_VERSION is missing)"

MPDECIMAL_LICENSE_URL = "https://www.bytereef.org/mpdecimal/"
# Text of COPYRIGHT.txt of the tag mpdecimal-4.0.0 of
# https://github.com/python/cpython-source-deps (the copy of the mpdecimal release that
# CPython builds). The upstream project, https://www.bytereef.org/mpdecimal/, publishes
# release tarballs and has no git repository, so there is no upstream tag to cite.
MPDECIMAL_LICENSE_TEXT = r"""Copyright (c) 2008-2024 Stefan Krah. All rights reserved.

Redistribution and use in source and binary forms, with or without
modification, are permitted provided that the following conditions
are met:

1. Redistributions of source code must retain the above copyright
   notice, this list of conditions and the following disclaimer.
2. Redistributions in binary form must reproduce the above copyright
   notice, this list of conditions and the following disclaimer in the
   documentation and/or other materials provided with the distribution.

THIS SOFTWARE IS PROVIDED BY THE AUTHOR AND CONTRIBUTORS ``AS IS'' AND
ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE
IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE
ARE DISCLAIMED.  IN NO EVENT SHALL THE AUTHOR OR CONTRIBUTORS BE LIABLE
FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL
DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS
OR SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION)
HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT
LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY
OUT OF THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF
SUCH DAMAGE.
"""
MPDECIMAL_VERSION_UNKNOWN = "unknown (TODO(source) - decimal.__libmpdec_version__ is missing)"

ZLIB_LICENSE_URL = "https://github.com/madler/zlib/blob/v1.3.1/zlib.h"
# The zlib license is the comment at the top of zlib.h (the file LICENSE of the upstream
# repository carries the same terms with the years 1995-2022). Text: zlib.h of the tag v1.3.1
# of madler/zlib, identical to zlib.h of the tag zlib-1.3.1 of python/cpython-source-deps.
ZLIB_LICENSE_TEXT = r"""zlib.h -- interface of the 'zlib' general purpose compression library
  version 1.3.1, January 22nd, 2024

  Copyright (C) 1995-2024 Jean-loup Gailly and Mark Adler

  This software is provided 'as-is', without any express or implied
  warranty.  In no event will the authors be held liable for any damages
  arising from the use of this software.

  Permission is granted to anyone to use this software for any purpose,
  including commercial applications, and to alter it and redistribute it
  freely, subject to the following restrictions:

  1. The origin of this software must not be misrepresented; you must not
     claim that you wrote the original software. If you use this software
     in a product, an acknowledgment in the product documentation would be
     appreciated but is not required.
  2. Altered source versions must be plainly marked as such, and must not be
     misrepresented as being the original software.
  3. This notice may not be removed or altered from any source distribution.

  Jean-loup Gailly        Mark Adler
  jloup@gzip.org          madler@alumni.caltech.edu


  The data format used by the zlib library is described by RFCs (Request for
  Comments) 1950 to 1952 in the files http://tools.ietf.org/html/rfc1950
  (zlib format), rfc1951 (deflate format) and rfc1952 (gzip format).
"""
ZLIB_VERSION_UNKNOWN = "unknown (TODO(source) - zlib.ZLIB_VERSION is missing)"

XZ_LICENSE_URL = "https://github.com/tukaani-project/xz/blob/v5.2.5/COPYING"
# Text of COPYING of the tag v5.2.5 of tukaani-project/xz, identical to COPYING of the tag
# xz-5.2.5 of python/cpython-source-deps. It states that liblzma is in the public domain
# (only the library is linked; the command line tools and scripts are not shipped).
XZ_LICENSE_TEXT = r"""
XZ Utils Licensing
==================

    Different licenses apply to different files in this package. Here
    is a rough summary of which licenses apply to which parts of this
    package (but check the individual files to be sure!):

      - liblzma is in the public domain.

      - xz, xzdec, and lzmadec command line tools are in the public
        domain unless GNU getopt_long had to be compiled and linked
        in from the lib directory. The getopt_long code is under
        GNU LGPLv2.1+.

      - The scripts to grep, diff, and view compressed files have been
        adapted from gzip. These scripts and their documentation are
        under GNU GPLv2+.

      - All the documentation in the doc directory and most of the
        XZ Utils specific documentation files in other directories
        are in the public domain.

      - Translated messages are in the public domain.

      - The build system contains public domain files, and files that
        are under GNU GPLv2+ or GNU GPLv3+. None of these files end up
        in the binaries being built.

      - Test files and test code in the tests directory, and debugging
        utilities in the debug directory are in the public domain.

      - The extra directory may contain public domain files, and files
        that are under various free software licenses.

    You can do whatever you want with the files that have been put into
    the public domain. If you find public domain legally problematic,
    take the previous sentence as a license grant. If you still find
    the lack of copyright legally problematic, you have too many
    lawyers.

    As usual, this software is provided "as is", without any warranty.

    If you copy significant amounts of public domain code from XZ Utils
    into your project, acknowledging this somewhere in your software is
    polite (especially if it is proprietary, non-free software), but
    naturally it is not legally required. Here is an example of a good
    notice to put into "about box" or into documentation:

        This software includes code from XZ Utils <https://tukaani.org/xz/>.

    The following license texts are included in the following files:
      - COPYING.LGPLv2.1: GNU Lesser General Public License version 2.1
      - COPYING.GPLv2: GNU General Public License version 2
      - COPYING.GPLv3: GNU General Public License version 3

    Note that the toolchain (compiler, linker etc.) may add some code
    pieces that are copyrighted. Thus, it is possible that e.g. liblzma
    binary wouldn't actually be in the public domain in its entirety
    even though it contains no copyrighted code from the XZ Utils source
    package.

    If you have questions, don't hesitate to ask the author(s) for more
    information.

"""
# liblzma exposes no version at run time. 5.2.5 is the pin of CPython 3.13.17 (PCbuild/
# python.props lzmaDir and get_externals.bat, xz-5.2.5).
XZ_PINNED_VERSION = "5.2.5"
XZ_PINNED_FOR_PYTHON = "3.13.17"

BZIP2_VERSION = "1.0.8"
BZIP2_PINNED_FOR_PYTHON = "3.13.17"
BZIP2_LICENSE_URL = "https://github.com/python/cpython-source-deps/blob/bzip2-1.0.8/LICENSE"
# Text of the file LICENSE of the tag bzip2-1.0.8 of https://github.com/python/cpython-source-deps
# (commit 05301997b2f9590f49c672cf3dfd3d3dfa7ad521, blob 81a37eab7a5be1a34456f38adb74928cc9073e9b),
# the bzip2 source that CPython 3.13.17 builds (PCbuild/get_externals.bat pins bzip2-1.0.8;
# PCbuild/_bz2.vcxproj compiles the bzip2 library sources into _bz2.pyd). Copied verbatim by a
# script from the GitHub API; only the library is linked (the bzip2 command line tool is not
# shipped). The upstream lines that end in a blank keep it (written  , so that the source
# file itself has no trailing whitespace).
BZIP2_LICENSE_TEXT = """

--------------------------------------------------------------------------

This program, "bzip2", the associated library "libbzip2", and all
documentation, are copyright (C) 1996-2019 Julian R Seward.  All
rights reserved.

Redistribution and use in source and binary forms, with or without
modification, are permitted provided that the following conditions
are met:

1. Redistributions of source code must retain the above copyright
   notice, this list of conditions and the following disclaimer.

2. The origin of this software must not be misrepresented; you must\x20
   not claim that you wrote the original software.  If you use this\x20
   software in a product, an acknowledgment in the product\x20
   documentation would be appreciated but is not required.

3. Altered source versions must be plainly marked as such, and must
   not be misrepresented as being the original software.

4. The name of the author may not be used to endorse or promote\x20
   products derived from this software without specific prior written\x20
   permission.

THIS SOFTWARE IS PROVIDED BY THE AUTHOR ``AS IS'' AND ANY EXPRESS
OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE IMPLIED
WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE
ARE DISCLAIMED.  IN NO EVENT SHALL THE AUTHOR BE LIABLE FOR ANY
DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL
DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE
GOODS OR SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS
INTERRUPTION) HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY,
WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT (INCLUDING
NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE OF THIS
SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.

Julian Seward, jseward@acm.org
bzip2/libbzip2 version 1.0.8 of 13 July 2019

--------------------------------------------------------------------------
"""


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


def ucrt_notice() -> PackageNotice:
    """The notice for the Microsoft Universal CRT DLLs (no license text, see ``UCRT_NOTE``)."""
    return PackageNotice(
        name="Microsoft Universal C Runtime",
        version="10.x (ucrtbase, api-ms-win DLLs)",
        license_expression=None,
        license_field=None,
        classifiers=[],
        home_page=UCRT_DEPLOYMENT_DOC,
        note=UCRT_NOTE,
        declared_text="Microsoft Windows component; terms not included, see the note below",
    )


def openssl_version(version_string: str | None = None) -> str:
    """The OpenSSL version of the build interpreter, e.g. ``3.5.9``, from ``ssl.OPENSSL_VERSION``.

    The bundle ships the OpenSSL DLLs of that interpreter. Falls back to ``3.x`` (the Apache-2.0
    series the license text covers) only when the ``ssl`` module is missing. A version string
    without a patch component gives ``3.5``. Raises ``ValueError`` for an unrecognized string
    (LibreSSL, empty) and for an OpenSSL whose major version is not 3, because the bundled
    license text covers OpenSSL 3.x only; the build then fails instead of mislabeling it.
    """
    if version_string is None:
        try:
            import ssl
        except ImportError:
            return "3.x"
        version_string = ssl.OPENSSL_VERSION
    match = re.match(r"OpenSSL (\d+)\.(\d+)(?:\.(\d+))?", version_string)
    if match is None:
        raise ValueError(
            f"unrecognized OpenSSL version string {version_string!r}; the OpenSSL notice text "
            "covers OpenSSL 3.x only and must be updated for this library"
        )
    if match.group(1) != "3":
        raise ValueError(
            f"OpenSSL {match.group(1)}.x found ({version_string!r}); the OpenSSL notice text "
            "covers OpenSSL 3.x only and must be updated"
        )
    return ".".join(g for g in match.groups() if g is not None)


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
        version=LIBFFI_VERSION,
        license_expression="MIT",
        license_field=None,
        classifiers=[],
        home_page="https://github.com/libffi/libffi",
        license_files=[LicenseFile("LICENSE", LIBFFI_LICENSE_TEXT.encode("utf-8"))],
    )


def _reported_version(raw: str | None, pattern: str, fallback: str) -> str:
    """The version captured by ``pattern`` in what a module reports, or ``fallback``."""
    match = re.search(pattern, raw) if raw else None
    return match.group(1) if match else fallback


def expat_version(version_string: str | None = None) -> str:
    """The expat version of ``pyexpat.EXPAT_VERSION`` (``expat_2.8.5``), or a TODO text."""
    if version_string is None:
        try:
            import pyexpat
        except ImportError:
            return EXPAT_VERSION_UNKNOWN
        version_string = getattr(pyexpat, "EXPAT_VERSION", None)
    return _reported_version(version_string, r"expat_(\d+\.\d+\.\d+)", EXPAT_VERSION_UNKNOWN)


def mpdecimal_version(version_string: str | None = None) -> str:
    """The libmpdec version of ``decimal.__libmpdec_version__``, or a TODO text."""
    if version_string is None:
        try:
            import decimal
        except ImportError:
            return MPDECIMAL_VERSION_UNKNOWN
        version_string = getattr(decimal, "__libmpdec_version__", None)
    return _reported_version(version_string, r"^(\d+\.\d+\.\d+)", MPDECIMAL_VERSION_UNKNOWN)


def zlib_version(version_string: str | None = None) -> str:
    """The zlib version of ``zlib.ZLIB_VERSION`` (the version the interpreter was built with)."""
    if version_string is None:
        try:
            import zlib
        except ImportError:
            return ZLIB_VERSION_UNKNOWN
        version_string = getattr(zlib, "ZLIB_VERSION", None)
    return _reported_version(version_string, r"^(\d+\.\d+(?:\.\d+)*)", ZLIB_VERSION_UNKNOWN)


def xz_version(python_version: str | None = None) -> str:
    """The liblzma version: the CPython pin, with a TODO when the interpreter differs from it."""
    running = platform.python_version() if python_version is None else python_version
    if running == XZ_PINNED_FOR_PYTHON:
        return f"{XZ_PINNED_VERSION} (as pinned by CPython {XZ_PINNED_FOR_PYTHON})"
    return (
        f"{XZ_PINNED_VERSION} (pin of CPython {XZ_PINNED_FOR_PYTHON}; TODO(source) - "
        f"the pin of CPython {running} was not checked)"
    )


def _static_library_notice(
    name: str, version: str, expression: str, home_page: str, file_name: str, text: str
) -> PackageNotice:
    return PackageNotice(
        name=name,
        version=version,
        license_expression=expression,
        license_field=None,
        classifiers=[],
        home_page=home_page,
        license_files=[LicenseFile(file_name, text.encode("utf-8"))],
    )


def expat_notice(version_string: str | None = None) -> PackageNotice:
    """The notice for expat, linked into pyexpat.pyd and _elementtree.pyd."""
    return _static_library_notice(
        "expat",
        expat_version(version_string),
        "MIT",
        "https://libexpat.github.io/",
        "COPYING",
        EXPAT_LICENSE_TEXT,
    )


def mpdecimal_notice(version_string: str | None = None) -> PackageNotice:
    """The notice for mpdecimal (libmpdec), linked into _decimal.pyd."""
    return _static_library_notice(
        "mpdecimal",
        mpdecimal_version(version_string),
        "BSD-2-Clause",
        MPDECIMAL_LICENSE_URL,
        "COPYRIGHT.txt",
        MPDECIMAL_LICENSE_TEXT,
    )


def zlib_notice(version_string: str | None = None) -> PackageNotice:
    """The notice for zlib, linked into python313.dll."""
    return _static_library_notice(
        "zlib",
        zlib_version(version_string),
        "Zlib",
        "https://zlib.net/",
        "zlib-license.txt",
        ZLIB_LICENSE_TEXT,
    )


def xz_notice(python_version: str | None = None) -> PackageNotice:
    """The notice for xz (liblzma), linked into _lzma.pyd."""
    return _static_library_notice(
        "xz (liblzma)",
        xz_version(python_version),
        "LicenseRef-public-domain",
        "https://tukaani.org/xz/",
        "COPYING",
        XZ_LICENSE_TEXT,
    )


def bzip2_version(python_version: str | None = None) -> str:
    """The libbzip2 version: the CPython pin, with a TODO when the interpreter differs from it."""
    running = platform.python_version() if python_version is None else python_version
    if running == BZIP2_PINNED_FOR_PYTHON:
        return f"{BZIP2_VERSION} (as pinned by CPython {BZIP2_PINNED_FOR_PYTHON})"
    return (
        f"{BZIP2_VERSION} (pin of CPython {BZIP2_PINNED_FOR_PYTHON}; TODO(source) - "
        f"the pin of CPython {running} was not checked)"
    )


def bzip2_notice(python_version: str | None = None) -> PackageNotice:
    """The notice for bzip2 (libbzip2), linked into _bz2.pyd."""
    return _static_library_notice(
        "bzip2 (libbzip2)",
        bzip2_version(python_version),
        "LicenseRef-bzip2-1.0.8",
        "https://sourceware.org/bzip2/",
        "LICENSE",
        BZIP2_LICENSE_TEXT,
    )


def cpython_internal_version(python_version: str | None = None) -> str:
    """The version label of the CPython-internal entries; flags an interpreter that differs."""
    running = platform.python_version() if python_version is None else python_version
    if running == CPYTHON_NOTICES_FOR_PYTHON:
        return f"as in CPython {CPYTHON_NOTICES_FOR_PYTHON}"
    return (
        f"as in CPython {CPYTHON_NOTICES_FOR_PYTHON}; TODO(source) - the Doc/license.rst of "
        f"CPython {running} was not checked"
    )


def cpython_internal_notices(python_version: str | None = None) -> list[PackageNotice]:
    """Notices for the third-party components inside CPython (texts from Doc/license.rst)."""
    version = cpython_internal_version(python_version)
    return [
        PackageNotice(
            name=name,
            version=version,
            license_expression=expression,
            license_field=field,
            classifiers=[],
            home_page=CPYTHON_NOTICES_SOURCE_URL,
            license_files=[LicenseFile(file_name, text.encode("utf-8"))],
        )
        for name, expression, field, file_name, text, _where in CPYTHON_INTERNAL_COMPONENTS
    ]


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
        found += [msvc_notice(), ucrt_notice(), openssl_notice(), libffi_notice()]
        found += [expat_notice(), mpdecimal_notice(), zlib_notice(), xz_notice()]
        found.append(bzip2_notice())
        found += cpython_internal_notices()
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
        "the Microsoft Universal C Runtime, OpenSSL, libffi and the libraries linked into",
        "CPython (expat, mpdecimal, zlib, xz, bzip2) and the third-party components inside CPython",
        "(mimalloc, SipHash24, dtoa, Unicode database and others, texts from CPython's",
        "Doc/license.rst).",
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
