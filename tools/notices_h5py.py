"""Notices for the third-party libraries inside the h5py wheels (issue #2435).

The h5py wheels ship license files for h5py and for some of the code it contains, but not for
every library: the text for HDF5 (``licenses/hdf5.txt``) is older than the HDF5 inside, and
there is none for zlib, libaec, LibLZF and uthash. This module lists the libraries, with the
license files of the bundled versions.

Where everything comes from (checked on 2026-12-24):

* the files: the two h5py 3.16.0 wheels for CPython 3.13 on PyPI, named with their SHA-256 in
  ``WHEEL_SHA256``;
* the versions: strings inside those files, or the build scripts of h5py, quoted in
  ``version_source``;
* the license texts: copied by a script from the git repository of each project, at the tag of
  the bundled version, see ``SOURCES``. ``SOURCES`` also holds the git blob SHA-1 of each
  file and the SHA-256 of the text. Where a library keeps its license only in a source file,
  the text is the first comment of that file (``excerpt``).

Third-party code in the HDF5 sources that has no entry, because its own notice asks for none:

* ``hl/src/H5LTparse.c`` is the output of GNU Bison 3.8.2. Its header names the GPL and a
  special exception: "you may create a larger work that contains part or all of the Bison
  parser skeleton and distribute that work under terms of your choice", unless that work is
  itself a parser generator using the skeleton;
* ``src/H5checksum.c`` has a hash function by Bob Jenkins: "You may use this code any way you
  wish, private, educational, or commercial. It's free.";
* ``src/H5system.c`` has a ``gettimeofday`` for Windows, "released in the public domain".

The Linux wheel does not hold zlib: its libhdf5 needs the ``libz.so.1`` of the system.

This module states facts only and draws no license conclusion. After an h5py version bump, read
the files of the new wheels and the license files of the new versions again.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

H5PY_VERSION = "3.16.0"
WHEEL_SHA256: dict[str, str] = {
    "h5py-3.16.0-cp313-cp313-win_amd64.whl": (
        "18f2bbcd545e6991412253b98727374c356d67caa920e68dc79eab36bf5fedad"
    ),
    "h5py-3.16.0-cp313-cp313-manylinux_2_28_x86_64.whl": (
        "9300ad32dea9dfc5171f94d5f6948e159ed93e4701280b0f508773b3f582f402"
    ),
}

# The folders of the wheels that hold native files, relative to site-packages (in the bundle:
# relative to _internal).
FOLDERS = ("h5py", "h5py.libs")
# h5py's own extension modules. Every other native file of the wheel is a library.
_EXTENSION_MODULE = re.compile(r"\.(?:pyd|cpython-[^/]+\.so|abi3\.so)\Z", re.IGNORECASE)
_NATIVE = re.compile(r"\.(?:dll|pyd|dylib|so(?:\.\d+)*)\Z", re.IGNORECASE)


@dataclass(frozen=True)
class SourceText:
    """A license text and where it was copied from."""

    repository: str
    ref: str  # the release tag
    commit: str  # the commit the tag points to
    path: str  # path in the repository
    blob_sha1: str  # git blob SHA-1 of the whole file
    text_sha256: str  # SHA-256 of the text in TEXTS
    excerpt: bool = False  # the text is the first comment of the file, not the whole file
    remark: str = ""

    @property
    def url(self) -> str:
        return f"{self.repository}/blob/{self.ref}/{self.path}"

    @property
    def file_name(self) -> str:
        """The name of the copy in the notices."""
        return f"{self.path}.LICENSE.txt" if self.excerpt else self.path


@dataclass(frozen=True)
class BundledLibrary:
    """One library in the h5py wheel: files of its own, or code compiled into another file."""

    name: str  # entry name in THIRD-PARTY-NOTICES
    version: str
    version_source: str
    license_name: str
    home_page: str
    text: str  # key of SOURCES and TEXTS
    windows: str | None = None  # regex of its file names in the Windows wheel
    linux: str | None = None  # regex of its file names in the Linux wheel
    # No file of its own: regex of the names of the files it is compiled into (both wheels),
    # and what shows that it is.
    compiled_into: str | None = None
    evidence: str = ""

    def holds(self, file_name: str) -> bool:
        """True when ``file_name`` (without folder) is a file of this library."""
        return any(
            re.fullmatch(pattern, file_name, re.IGNORECASE)
            for pattern in (self.windows, self.linux)
            if pattern
        )

    def is_compiled_into(self, file_name: str) -> bool:
        return self.compiled_into is not None and bool(
            re.fullmatch(self.compiled_into, file_name, re.IGNORECASE)
        )


SOURCES: dict[str, SourceText] = {
    "hdf5/LICENSE": SourceText(
        repository="https://github.com/HDFGroup/hdf5",
        ref="2.0.0",
        commit="a6ff8aed236ee1e1deff6415e88b16c42b22f17c",
        path="LICENSE",
        blob_sha1="60abcc29ca67d24cee34ae67e045c041f3692b47",
        text_sha256="b384492d25c6e4a49f371b646d9a81bc0a4b97cf0c66c2f3ed1b35f78a148732",
    ),
    "hdf5/src/uthash.h": SourceText(
        repository="https://github.com/HDFGroup/hdf5",
        ref="2.0.0",
        commit="a6ff8aed236ee1e1deff6415e88b16c42b22f17c",
        path="src/uthash.h",
        blob_sha1="2f136ab5b818d87622a6ebeb1dedf5ea2c917d97",
        text_sha256="4d1e0bb8f58c5b3dff6aa2a0b608c4c9889c6a1bc7e61635be6bac7eb65399f0",
        excerpt=True,
    ),
    "zlib/LICENSE": SourceText(
        repository="https://github.com/madler/zlib",
        ref="v1.3.2",
        commit="da607da739fa6047df13e66a2af6b8bec7c2a498",
        path="LICENSE",
        blob_sha1="b7a69d058e616651eae27b3f90c0b7fd36c099b2",
        text_sha256="e32ff4e00d9d94930537635291da39e7e612703334bf6fde8c7f1686fe8a45a2",
    ),
    "libaec/LICENSE.txt": SourceText(
        repository="https://github.com/Deutsches-Klimarechenzentrum/libaec",
        ref="v1.1.4",
        commit="7204505af7d6635734fc12a38d6bd0a6253c9c6d",
        path="LICENSE.txt",
        blob_sha1="1b94e5d52561fb644f66e4645e8516f16594b5de",
        text_sha256="66924e663d6e156dc45fe5aba993f5dcb131a8a5400b5580d956877c2c77c717",
        remark="the build of the wheel took the same tag from https://gitlab.dkrz.de/k202009/"
        "libaec, which was not read; install_libaec.sh in https://github.com/h5py/hdf5-manylinux "
        "names the GitHub repository since commit ff378a3",
    ),
    "h5py/lzf/lzf/lzf_c.c": SourceText(
        repository="https://github.com/h5py/h5py",
        ref="3.16.0",
        commit="b2f0347c4200333acd89b43733f1caa0c115162f",
        path="lzf/lzf/lzf_c.c",
        blob_sha1="e021a2473094be67d1278b3fd1e292df1de37dc2",
        text_sha256="dc31c432762f20780ea7e918a6424a5148138455fad36a9129b6140b3f9e85fa",
        excerpt=True,
        remark="lzf_d.c has the same comment with the years 2000-2007",
    ),
}

_NOT_STATED = "license name not stated in the license file; text below"
_WINDOWS_HDF5 = r"hdf5\.dll"
_LINUX_HDF5 = r"libhdf5-[0-9a-f]{8}\.so[.\d]*"

LIBRARIES: tuple[BundledLibrary, ...] = (
    BundledLibrary(
        name="HDF5 (in the h5py wheel)",
        version="2.0.0",
        version_source='"HDF5 Version: 2.0.0" in the build settings inside hdf5.dll and libhdf5',
        license_name="3-clause BSD License (as stated in LICENSE); text below",
        home_page="https://github.com/HDFGroup/hdf5",
        text="hdf5/LICENSE",
        windows=r"hdf5(?:_hl)?\.dll",
        linux=r"libhdf5(?:_hl)?-[0-9a-f]{8}\.so[.\d]*",
    ),
    BundledLibrary(
        name="uthash (header-only code in HDF5, in the h5py wheel)",
        version="2.3.0",
        version_source="UTHASH_VERSION in src/uthash.h of HDF5 2.0.0",
        license_name=_NOT_STATED,
        home_page="https://troydhanson.github.io/uthash/",
        text="hdf5/src/uthash.h",
        compiled_into=f"{_WINDOWS_HDF5}|{_LINUX_HDF5}",
        evidence="source only: src/H5private.h of HDF5 2.0.0 includes uthash.h, and src/H5C.c, "
        "src/H5Ctag.c and others use its macros",
    ),
    BundledLibrary(
        name="zlib (in the h5py wheel)",
        version="1.3.2",
        version_source='"deflate 1.3.2 Copyright 1995-2026" in z.dll',
        license_name=_NOT_STATED,
        home_page="https://zlib.net/",
        text="zlib/LICENSE",
        windows=r"z\.dll",
    ),
    BundledLibrary(
        name="libaec (in the h5py wheel)",
        version="1.1.4",
        version_source='"/tmp/libaec-v1.1.4/src/vector.c" in libaec and libsz; both are built '
        "from the libaec sources (libsz is its replacement for the SZIP library)",
        license_name=_NOT_STATED,
        home_page="https://github.com/Deutsches-Klimarechenzentrum/libaec",
        text="libaec/LICENSE.txt",
        linux=r"lib(?:aec|sz)-[0-9a-f]{8}\.so[.\d]*",
    ),
    BundledLibrary(
        name="LibLZF (compiled into h5py)",
        version="unknown (TODO(source))",
        version_source="lzf/lzf/lzf.h of h5py 3.16.0 names only the API version "
        "(LZF_VERSION 0x0105, 1.5), not the release",
        license_name="BSD or GPL version 2 or later (as stated in lzf_c.c); text below",
        home_page="http://liblzf.plan9.de/",
        text="h5py/lzf/lzf/lzf_c.c",
        compiled_into=r"h5z\..+\.(?:pyd|so)",
        evidence="setup_build.py of h5py 3.16.0 compiles lzf_c.c and lzf_d.c into the module "
        "h5z, and h5z of the Linux wheel exports lzf_compress and lzf_decompress",
    ),
)


def is_library(path: str) -> bool:
    """True when ``path``, a native file of the h5py wheel, is not an h5py extension module."""
    return _NATIVE.search(path) is not None and _EXTENSION_MODULE.search(path) is None


def _file_name(path: str) -> str:
    return path.replace("\\", "/").rsplit("/", 1)[-1]


def unmapped_libraries(paths: Iterable[str]) -> list[str]:
    """The libraries among ``paths`` (native files of the h5py wheel) with no entry here."""
    return [
        path
        for path in paths
        if is_library(path) and not any(lib.holds(_file_name(path)) for lib in LIBRARIES)
    ]


def libraries_in(paths: Iterable[str]) -> list[BundledLibrary]:
    """The entries with a file, or compiled into a file, among ``paths``."""
    names = [_file_name(path) for path in paths]
    return [lib for lib in LIBRARIES if any(lib.holds(n) or lib.is_compiled_into(n) for n in names)]


def h5py_notices(tool: Any, installed_h5py: str, windows: bool) -> list[Any]:
    """The notice entries for the h5py wheel of Windows, or of Linux.

    ``tool`` is the loaded ``tools/third_party_licenses.py`` module (passed in, because that
    tool also runs as ``__main__``). The texts are those of ``H5PY_VERSION``; when the installed
    h5py differs, every note says so with a TODO.
    """
    found: list[Any] = []
    for lib in LIBRARIES:
        if not (lib.compiled_into or (lib.windows if windows else lib.linux)):
            continue
        source = SOURCES[lib.text]
        note = ""
        if installed_h5py != H5PY_VERSION:
            note = (
                f"TODO(source): the installed h5py is {installed_h5py}, not {H5PY_VERSION}; the "
                f"version and the text below are those of h5py {H5PY_VERSION}. "
            )
        if lib.compiled_into:
            note += f"No file of its own: compiled into a file of the h5py wheel ({lib.evidence})."
        else:
            note += "Bundled in the h5py wheel as files of its own."
        what = "first comment of the file" if source.excerpt else "license file"
        note += (
            f" Version: {lib.version_source}. The {what} is copied verbatim from {source.url} "
            f"(commit {source.commit})"
        )
        note += f"; {source.remark}." if source.remark else "."
        found.append(
            tool.PackageNotice(
                name=lib.name,
                version=lib.version,
                license_expression=None,
                license_field=lib.license_name,
                classifiers=[],
                home_page=lib.home_page,
                license_files=[tool.LicenseFile(source.file_name, TEXTS[lib.text].encode("utf-8"))],
                note=note,
            )
        )
    return found


TEXTS: dict[str, str] = {
    "hdf5/LICENSE": """\
Copyright Notice and License Terms for
HDF5 (Hierarchical Data Format 5) Software Library and Utilities
-----------------------------------------------------------------------------

HDF5 (Hierarchical Data Format 5) Software Library and Utilities
Copyright 2006 by The HDF Group.

NCSA HDF5 (Hierarchical Data Format 5) Software Library and Utilities
Copyright 1998-2006 by The Board of Trustees of the University of Illinois.

All rights reserved.

This software library and utilities is covered by the 3-clause BSD License.

Redistribution and use in source and binary forms, with or without
modification, are permitted for any purpose (including commercial purposes)
provided that the following conditions are met:

1. Redistributions of source code must retain the above copyright notice,
   this list of conditions, and the following disclaimer.

2. Redistributions in binary form must reproduce the above copyright notice,
   this list of conditions, and the following disclaimer in the documentation
   and/or materials provided with the distribution.

3. Neither the name of The HDF Group, the name of the University, nor the
   name of any Contributor may be used to endorse or promote products derived
   from this software without specific prior written permission from
   The HDF Group, the University, or the Contributor, respectively.

DISCLAIMER:
THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS
“AS IS” AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO,
THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE
ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT HOLDER OR CONTRIBUTORS BE LIABLE
FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL
DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS
OR SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER
CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR
TORT (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE OF THIS
SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.

For further details, please refer to the full license text available
at https://opensource.org/licenses/bsd-3-clause

You are under no obligation whatsoever to provide any bug fixes, patches, or
upgrades to the features, functionality or performance of the source code
("Enhancements") to anyone; however, if you choose to make your Enhancements
available either publicly, or directly to The HDF Group, without imposing a
separate written license agreement for such Enhancements, then you hereby
grant the following license: a non-exclusive, royalty-free perpetual license
to install, use, modify, prepare derivative works, incorporate into other
computer software, distribute, and sublicense such enhancements or derivative
works thereof, in binary and source code form.

-----------------------------------------------------------------------------
-----------------------------------------------------------------------------

Contributors:   National Center for Supercomputing Applications (NCSA) at
the University of Illinois, Fortner Software, Unidata Program Center
(netCDF), The Independent JPEG Group (JPEG), Jean-loup Gailly and Mark Adler
(gzip), and Digital Equipment Corporation (DEC).

-----------------------------------------------------------------------------

Portions of HDF5 were developed with support from the Lawrence Berkeley
National Laboratory (LBNL) and the United States Department of Energy
under Prime Contract No. DE-AC02-05CH11231.

-----------------------------------------------------------------------------

Portions of HDF5 were developed with support from Lawrence Livermore
National Laboratory and the United States Department of Energy under
Prime Contract No. DE-AC52-07NA27344.

-----------------------------------------------------------------------------

Portions of HDF5 were developed with support from the University of
California, Lawrence Livermore National Laboratory (UC LLNL).
The following statement applies to those portions of the product and must
be retained in any redistribution of source code, binaries, documentation,
and/or accompanying materials:

   This work was partially produced at the University of California,
   Lawrence Livermore National Laboratory (UC LLNL) under contract
   no. W-7405-ENG-48 (Contract 48) between the U.S. Department of Energy
   (DOE) and The Regents of the University of California (University)
   for the operation of UC LLNL.

   DISCLAIMER:
   THIS WORK WAS PREPARED AS AN ACCOUNT OF WORK SPONSORED BY AN AGENCY OF
   THE UNITED STATES GOVERNMENT. NEITHER THE UNITED STATES GOVERNMENT NOR
   THE UNIVERSITY OF CALIFORNIA NOR ANY OF THEIR EMPLOYEES, MAKES ANY
   WARRANTY, EXPRESS OR IMPLIED, OR ASSUMES ANY LIABILITY OR RESPONSIBILITY
   FOR THE ACCURACY, COMPLETENESS, OR USEFULNESS OF ANY INFORMATION,
   APPARATUS, PRODUCT, OR PROCESS DISCLOSED, OR REPRESENTS THAT ITS USE
   WOULD NOT INFRINGE PRIVATELY- OWNED RIGHTS. REFERENCE HEREIN TO ANY
   SPECIFIC COMMERCIAL PRODUCTS, PROCESS, OR SERVICE BY TRADE NAME,
   TRADEMARK, MANUFACTURER, OR OTHERWISE, DOES NOT NECESSARILY CONSTITUTE
   OR IMPLY ITS ENDORSEMENT, RECOMMENDATION, OR FAVORING BY THE UNITED
   STATES GOVERNMENT OR THE UNIVERSITY OF CALIFORNIA. THE VIEWS AND
   OPINIONS OF AUTHORS EXPRESSED HEREIN DO NOT NECESSARILY STATE OR REFLECT
   THOSE OF THE UNITED STATES GOVERNMENT OR THE UNIVERSITY OF CALIFORNIA,
   AND SHALL NOT BE USED FOR ADVERTISING OR PRODUCT ENDORSEMENT PURPOSES.

-----------------------------------------------------------------------------

Portions of HDF5 were developed with support from the National Science
Foundation under Federal Award No. 2534078.

-----------------------------------------------------------------------------""",
    "hdf5/src/uthash.h": """\
/*
Copyright (c) 2003-2022, Troy D. Hanson  https://troydhanson.github.io/uthash/
All rights reserved.

Redistribution and use in source and binary forms, with or without
modification, are permitted provided that the following conditions are met:

    * Redistributions of source code must retain the above copyright
      notice, this list of conditions and the following disclaimer.

THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS
IS" AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED
TO, THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A
PARTICULAR PURPOSE ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT OWNER
OR CONTRIBUTORS BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL,
EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT LIMITED TO,
PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS OF USE, DATA, OR
PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND ON ANY THEORY OF
LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT (INCLUDING
NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE OF THIS
SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.
*/
""",
    "zlib/LICENSE": """\
Copyright notice:

 (C) 1995-2026 Jean-loup Gailly and Mark Adler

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
""",
    "libaec/LICENSE.txt": """\
Copyright 2025 Mathis Rosenhauer, Moritz Hanke, Joerg Behrens, Luis Kornblueh
All rights reserved.

Redistribution and use in source and binary forms, with or without
modification, are permitted provided that the following conditions
are met:

1. Redistributions of source code must retain the above copyright
   notice, this list of conditions and the following disclaimer.
2. Redistributions in binary form must reproduce the above copyright
   notice, this list of conditions and the following disclaimer in the
   documentation and/or other materials provided with the distribution.

THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS
``AS IS'' AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT
LIMITED TO, THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR
A PARTICULAR PURPOSE ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT
HOLDER OR CONTRIBUTORS BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL,
SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT
LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS OF USE,
DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND ON ANY
THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT
(INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE
OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.
""",
    "h5py/lzf/lzf/lzf_c.c": """\
/*
 * Copyright (c) 2000-2008 Marc Alexander Lehmann <schmorp@schmorp.de>
 *
 * Redistribution and use in source and binary forms, with or without modifica-
 * tion, are permitted provided that the following conditions are met:
 *
 *   1.  Redistributions of source code must retain the above copyright notice,
 *       this list of conditions and the following disclaimer.
 *
 *   2.  Redistributions in binary form must reproduce the above copyright
 *       notice, this list of conditions and the following disclaimer in the
 *       documentation and/or other materials provided with the distribution.
 *
 * THIS SOFTWARE IS PROVIDED BY THE AUTHOR ``AS IS'' AND ANY EXPRESS OR IMPLIED
 * WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE IMPLIED WARRANTIES OF MER-
 * CHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE ARE DISCLAIMED.  IN NO
 * EVENT SHALL THE AUTHOR BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPE-
 * CIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT LIMITED TO,
 * PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS OF USE, DATA, OR PROFITS;
 * OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY,
 * WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTH-
 * ERWISE) ARISING IN ANY WAY OUT OF THE USE OF THIS SOFTWARE, EVEN IF ADVISED
 * OF THE POSSIBILITY OF SUCH DAMAGE.
 *
 * Alternatively, the contents of this file may be used under the terms of
 * the GNU General Public License ("GPL") version 2 or any later version,
 * in which case the provisions of the GPL are applicable instead of
 * the above. If you wish to allow the use of your version of this file
 * only under the terms of the GPL and not to allow others to use your
 * version of this file under the BSD license, indicate your decision
 * by deleting the provisions above and replace them with the notice
 * and other provisions required by the GPL. If you do not delete the
 * provisions above, a recipient may use your version of this file under
 * either the BSD or the GPL.
 */
""",
}
