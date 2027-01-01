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
DLLs (``vcruntime140*.dll``, ``msvcp140*.dll``), OpenSSL (``libcrypto-3.dll``, ``libssl-3.dll``),
libffi (``libffi-8.dll``) and the libraries linked statically into CPython's binaries that its
LICENSE.txt does not cover (expat, mpdecimal, zlib, xz/liblzma), bzip2 (whose text LICENSE.txt
does quote; its entry names the file it covers), plus the third-party
components inside CPython that its Doc/license.rst lists (mimalloc, SipHash24, dtoa, the
Unicode database and others). They get their own entries,
see ``runtime_notices``. So do the libraries in ``vtk.libs`` of the vtk wheel (HDF5,
netCDF, libxml2, SQLite, zlib and others), whose texts are in ``notices_vtk.py``, and the
libraries compiled into our own extension module (``notices_native.py``). When ``mrf-app``
depends on h5py, the libraries inside the h5py wheel are listed too (``notices_h5py.py``).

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
import importlib.util
import json
import os
import platform
import re
import shutil
import sys
from dataclasses import dataclass, field
from importlib.metadata import Distribution, PackageNotFoundError, distribution
from pathlib import Path, PurePosixPath
from types import ModuleType
from typing import Any

from packaging.requirements import InvalidRequirement, Requirement
from packaging.utils import canonicalize_name

ROOT_DISTRIBUTION = "mrf-app"
NOTICES_NAME = "THIRD-PARTY-NOTICES.txt"
PACKAGES_DIRNAME = "packages"
OWN_OUTPUTS = frozenset({NOTICES_NAME, PACKAGES_DIRNAME})
NO_LICENSE_FILE_NOTE = "license file not found in package metadata"
# Distributions in the runtime closure of mrf-app (PySide6 requires them) that put no file into
# the Windows bundle: the onedir artifact of Build Windows run 47728632079 has no Qt WebEngine or
# Qt PDF file (Qt6Pdf is left out by installer/mrfoundry.spec, UNUSED_QT), and the only Python
# files these wheels have (PySide6/__init__.py, _config.py, _git_pyside_version.py) are the same
# files that PySide6_Essentials ships (same RECORD hash for __init__.py). License audit
# 2026-12-07, N3. pyside6-addons likewise: none of the 1260 files in its RECORD is in _internal
# of the onedirs of Build Windows runs 47730625657 and 47739817206, its own Python package
# PySide6.QtAsyncio is not in the PYZ of mrfoundry.exe or mrf.exe (pyi-archive_viewer), and its
# PySide6/__init__.py, _config.py and _git_pyside_version.py have the same RECORD hashes as in
# PySide6_Essentials (PR #229).
# Their entries are left out of the notices of mrf-app.
NOT_IN_BUNDLE = frozenset({"pyside6-addons", "pyside6-pdf", "pyside6-webengine"})
# Top-level .dist-info files that older build backends use for license texts.
_LICENSE_LIKE = re.compile(r"^(licen[sc]e|copying|notice|copyright)", re.IGNORECASE)
# A ``License`` metadata field this long (or multi-line) holds a license text, not a name.
_LICENSE_TEXT_MIN_CHARS = 200


def _normalize_newlines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


_SAFE_DIRNAME = re.compile(r"[A-Za-z0-9._+() -]+")
_MAX_DIRNAME = 80


def safe_directory_name(label: str) -> str:
    """A folder name for ``label`` that is valid on every platform, whatever the label says.

    Labels that are already plain and short are returned unchanged. Anything else (path
    separators, ``:``, ``*``, control characters, very long text) is reduced to safe characters
    and bounded in length, with a short hash of the full label so different labels stay apart.
    """
    plain = _SAFE_DIRNAME.fullmatch(label) and not label.endswith((".", " "))
    if plain and len(label) <= _MAX_DIRNAME:
        return label
    digest = hashlib.sha256(label.encode("utf-8")).hexdigest()[:8]
    cleaned = re.sub(r"[^A-Za-z0-9._+-]+", "_", label).strip("._")
    return f"{cleaned[: _MAX_DIRNAME - 9].rstrip('._')}-{digest}"


@dataclass
class LicenseFile:
    """One license file of a distribution: its path inside the ``.dist-info`` and its text."""

    relative_path: str
    content: bytes
    source: Path | None = None  # the file inside the .dist-info this was read from

    @property
    def encoding(self) -> str:
        """The encoding the bytes are read as: UTF-8 when they are valid UTF-8, else cp1252."""
        try:
            self.content.decode("utf-8")
        except UnicodeDecodeError:
            return "cp1252"
        return "utf-8"

    @property
    def text(self) -> str:
        """The text for the rendered notices file: decoded, with LF line endings.

        Only files that are not valid UTF-8 are read as Windows-1252 (the license texts of some
        Windows libraries); the verbatim copies in ``packages/`` are written from ``content``.
        """
        if self.encoding == "utf-8":
            text = self.content.decode("utf-8")
        else:
            text = self.content.decode("cp1252", errors="replace")
        return _normalize_newlines(text.removeprefix("\ufeff"))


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
    # Folder name label used instead of "<name>-<version>" when the version text is long or
    # depends on the build interpreter (the TODO labels): keeps the folder name short and stable.
    directory_label: str | None = None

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
        return safe_directory_name(self.directory_label or f"{self.name}-{self.version}")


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
    The requirements of an extra that a followed package asks for, as in ``package[extra]``, are
    followed. An extra of ``root`` itself is not seen, because nothing in the installed metadata
    says that it was chosen. A required distribution that is not installed is reported as a
    problem. Local (workspace) distributions are followed but not returned.
    """
    problems: list[str] = []
    seen: dict[str, Distribution] = {}
    # The extras already followed; "" stands for the requirements without an extra.
    followed: dict[str, set[str]] = {}
    queue: list[tuple[str, set[str]]] = [(canonicalize_name(root), {""})]
    while queue:
        name, extras = queue.pop()
        new = extras - followed.get(name, set())
        if not new:
            continue
        try:
            dist = distribution(name)
        except PackageNotFoundError:
            problems.append(f"required distribution {name!r} is not installed")
            continue
        seen[name] = dist
        followed.setdefault(name, set()).update(new)
        for line in dist.requires or []:
            try:
                req = Requirement(line)
            except InvalidRequirement:
                problem = f"{name}: unparsable requirement {line!r}"
                if problem not in problems:  # the package can be read again for another extra
                    problems.append(problem)
                continue
            if req.marker is None or any(req.marker.evaluate({"extra": e}) for e in new):
                wanted = {canonicalize_name(extra) for extra in req.extras}
                queue.append((canonicalize_name(req.name), {"", *wanted}))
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
        files.append(LicenseFile(path.relative_to(info).as_posix(), _fs(path).read_bytes(), path))
    return files


# --- License texts for packages whose installed wheel ships no license file --------------
#
# edt 3.1.2 (Euclidean distance transform, LGPL-3.0-or-later, one native extension in the
# bundle) declares LGPL in its metadata, but its wheel has no license file (checked: the
# .dist-info of the installed wheel holds only INSTALLER, METADATA, RECORD, REQUESTED,
# WHEEL, pbr.json and top_level.txt). The texts below are the files COPYING (GNU GPL 3)
# and COPYING.LESSER (GNU LGPL 3) of the tag 3.1.2 of
# https://github.com/seung-lab/euclidean-distance-transform-3d, the project's own repository:
#   https://github.com/seung-lab/euclidean-distance-transform-3d/blob/3.1.2/COPYING
#     blob 94a9ed024d3859793618152ea559a168bbcbb5e2, 35147 bytes
#   https://github.com/seung-lab/euclidean-distance-transform-3d/blob/3.1.2/COPYING.LESSER
#     blob 79b8aa7944ba5a287091d0263b35de89dcb80d1f, 7439 bytes
# Copied byte for byte from the GitHub contents API (raw media type, ref 3.1.2); neither
# file has trailing whitespace, so no escaping is needed. The LGPL text incorporates the GPL
# text by reference, hence both files.
EDT_COPYING_TEXT = """\
                    GNU GENERAL PUBLIC LICENSE
                       Version 3, 29 June 2007

 Copyright (C) 2007 Free Software Foundation, Inc. <http://fsf.org/>
 Everyone is permitted to copy and distribute verbatim copies
 of this license document, but changing it is not allowed.

                            Preamble

  The GNU General Public License is a free, copyleft license for
software and other kinds of works.

  The licenses for most software and other practical works are designed
to take away your freedom to share and change the works.  By contrast,
the GNU General Public License is intended to guarantee your freedom to
share and change all versions of a program--to make sure it remains free
software for all its users.  We, the Free Software Foundation, use the
GNU General Public License for most of our software; it applies also to
any other work released this way by its authors.  You can apply it to
your programs, too.

  When we speak of free software, we are referring to freedom, not
price.  Our General Public Licenses are designed to make sure that you
have the freedom to distribute copies of free software (and charge for
them if you wish), that you receive source code or can get it if you
want it, that you can change the software or use pieces of it in new
free programs, and that you know you can do these things.

  To protect your rights, we need to prevent others from denying you
these rights or asking you to surrender the rights.  Therefore, you have
certain responsibilities if you distribute copies of the software, or if
you modify it: responsibilities to respect the freedom of others.

  For example, if you distribute copies of such a program, whether
gratis or for a fee, you must pass on to the recipients the same
freedoms that you received.  You must make sure that they, too, receive
or can get the source code.  And you must show them these terms so they
know their rights.

  Developers that use the GNU GPL protect your rights with two steps:
(1) assert copyright on the software, and (2) offer you this License
giving you legal permission to copy, distribute and/or modify it.

  For the developers' and authors' protection, the GPL clearly explains
that there is no warranty for this free software.  For both users' and
authors' sake, the GPL requires that modified versions be marked as
changed, so that their problems will not be attributed erroneously to
authors of previous versions.

  Some devices are designed to deny users access to install or run
modified versions of the software inside them, although the manufacturer
can do so.  This is fundamentally incompatible with the aim of
protecting users' freedom to change the software.  The systematic
pattern of such abuse occurs in the area of products for individuals to
use, which is precisely where it is most unacceptable.  Therefore, we
have designed this version of the GPL to prohibit the practice for those
products.  If such problems arise substantially in other domains, we
stand ready to extend this provision to those domains in future versions
of the GPL, as needed to protect the freedom of users.

  Finally, every program is threatened constantly by software patents.
States should not allow patents to restrict development and use of
software on general-purpose computers, but in those that do, we wish to
avoid the special danger that patents applied to a free program could
make it effectively proprietary.  To prevent this, the GPL assures that
patents cannot be used to render the program non-free.

  The precise terms and conditions for copying, distribution and
modification follow.

                       TERMS AND CONDITIONS

  0. Definitions.

  "This License" refers to version 3 of the GNU General Public License.

  "Copyright" also means copyright-like laws that apply to other kinds of
works, such as semiconductor masks.

  "The Program" refers to any copyrightable work licensed under this
License.  Each licensee is addressed as "you".  "Licensees" and
"recipients" may be individuals or organizations.

  To "modify" a work means to copy from or adapt all or part of the work
in a fashion requiring copyright permission, other than the making of an
exact copy.  The resulting work is called a "modified version" of the
earlier work or a work "based on" the earlier work.

  A "covered work" means either the unmodified Program or a work based
on the Program.

  To "propagate" a work means to do anything with it that, without
permission, would make you directly or secondarily liable for
infringement under applicable copyright law, except executing it on a
computer or modifying a private copy.  Propagation includes copying,
distribution (with or without modification), making available to the
public, and in some countries other activities as well.

  To "convey" a work means any kind of propagation that enables other
parties to make or receive copies.  Mere interaction with a user through
a computer network, with no transfer of a copy, is not conveying.

  An interactive user interface displays "Appropriate Legal Notices"
to the extent that it includes a convenient and prominently visible
feature that (1) displays an appropriate copyright notice, and (2)
tells the user that there is no warranty for the work (except to the
extent that warranties are provided), that licensees may convey the
work under this License, and how to view a copy of this License.  If
the interface presents a list of user commands or options, such as a
menu, a prominent item in the list meets this criterion.

  1. Source Code.

  The "source code" for a work means the preferred form of the work
for making modifications to it.  "Object code" means any non-source
form of a work.

  A "Standard Interface" means an interface that either is an official
standard defined by a recognized standards body, or, in the case of
interfaces specified for a particular programming language, one that
is widely used among developers working in that language.

  The "System Libraries" of an executable work include anything, other
than the work as a whole, that (a) is included in the normal form of
packaging a Major Component, but which is not part of that Major
Component, and (b) serves only to enable use of the work with that
Major Component, or to implement a Standard Interface for which an
implementation is available to the public in source code form.  A
"Major Component", in this context, means a major essential component
(kernel, window system, and so on) of the specific operating system
(if any) on which the executable work runs, or a compiler used to
produce the work, or an object code interpreter used to run it.

  The "Corresponding Source" for a work in object code form means all
the source code needed to generate, install, and (for an executable
work) run the object code and to modify the work, including scripts to
control those activities.  However, it does not include the work's
System Libraries, or general-purpose tools or generally available free
programs which are used unmodified in performing those activities but
which are not part of the work.  For example, Corresponding Source
includes interface definition files associated with source files for
the work, and the source code for shared libraries and dynamically
linked subprograms that the work is specifically designed to require,
such as by intimate data communication or control flow between those
subprograms and other parts of the work.

  The Corresponding Source need not include anything that users
can regenerate automatically from other parts of the Corresponding
Source.

  The Corresponding Source for a work in source code form is that
same work.

  2. Basic Permissions.

  All rights granted under this License are granted for the term of
copyright on the Program, and are irrevocable provided the stated
conditions are met.  This License explicitly affirms your unlimited
permission to run the unmodified Program.  The output from running a
covered work is covered by this License only if the output, given its
content, constitutes a covered work.  This License acknowledges your
rights of fair use or other equivalent, as provided by copyright law.

  You may make, run and propagate covered works that you do not
convey, without conditions so long as your license otherwise remains
in force.  You may convey covered works to others for the sole purpose
of having them make modifications exclusively for you, or provide you
with facilities for running those works, provided that you comply with
the terms of this License in conveying all material for which you do
not control copyright.  Those thus making or running the covered works
for you must do so exclusively on your behalf, under your direction
and control, on terms that prohibit them from making any copies of
your copyrighted material outside their relationship with you.

  Conveying under any other circumstances is permitted solely under
the conditions stated below.  Sublicensing is not allowed; section 10
makes it unnecessary.

  3. Protecting Users' Legal Rights From Anti-Circumvention Law.

  No covered work shall be deemed part of an effective technological
measure under any applicable law fulfilling obligations under article
11 of the WIPO copyright treaty adopted on 20 December 1996, or
similar laws prohibiting or restricting circumvention of such
measures.

  When you convey a covered work, you waive any legal power to forbid
circumvention of technological measures to the extent such circumvention
is effected by exercising rights under this License with respect to
the covered work, and you disclaim any intention to limit operation or
modification of the work as a means of enforcing, against the work's
users, your or third parties' legal rights to forbid circumvention of
technological measures.

  4. Conveying Verbatim Copies.

  You may convey verbatim copies of the Program's source code as you
receive it, in any medium, provided that you conspicuously and
appropriately publish on each copy an appropriate copyright notice;
keep intact all notices stating that this License and any
non-permissive terms added in accord with section 7 apply to the code;
keep intact all notices of the absence of any warranty; and give all
recipients a copy of this License along with the Program.

  You may charge any price or no price for each copy that you convey,
and you may offer support or warranty protection for a fee.

  5. Conveying Modified Source Versions.

  You may convey a work based on the Program, or the modifications to
produce it from the Program, in the form of source code under the
terms of section 4, provided that you also meet all of these conditions:

    a) The work must carry prominent notices stating that you modified
    it, and giving a relevant date.

    b) The work must carry prominent notices stating that it is
    released under this License and any conditions added under section
    7.  This requirement modifies the requirement in section 4 to
    "keep intact all notices".

    c) You must license the entire work, as a whole, under this
    License to anyone who comes into possession of a copy.  This
    License will therefore apply, along with any applicable section 7
    additional terms, to the whole of the work, and all its parts,
    regardless of how they are packaged.  This License gives no
    permission to license the work in any other way, but it does not
    invalidate such permission if you have separately received it.

    d) If the work has interactive user interfaces, each must display
    Appropriate Legal Notices; however, if the Program has interactive
    interfaces that do not display Appropriate Legal Notices, your
    work need not make them do so.

  A compilation of a covered work with other separate and independent
works, which are not by their nature extensions of the covered work,
and which are not combined with it such as to form a larger program,
in or on a volume of a storage or distribution medium, is called an
"aggregate" if the compilation and its resulting copyright are not
used to limit the access or legal rights of the compilation's users
beyond what the individual works permit.  Inclusion of a covered work
in an aggregate does not cause this License to apply to the other
parts of the aggregate.

  6. Conveying Non-Source Forms.

  You may convey a covered work in object code form under the terms
of sections 4 and 5, provided that you also convey the
machine-readable Corresponding Source under the terms of this License,
in one of these ways:

    a) Convey the object code in, or embodied in, a physical product
    (including a physical distribution medium), accompanied by the
    Corresponding Source fixed on a durable physical medium
    customarily used for software interchange.

    b) Convey the object code in, or embodied in, a physical product
    (including a physical distribution medium), accompanied by a
    written offer, valid for at least three years and valid for as
    long as you offer spare parts or customer support for that product
    model, to give anyone who possesses the object code either (1) a
    copy of the Corresponding Source for all the software in the
    product that is covered by this License, on a durable physical
    medium customarily used for software interchange, for a price no
    more than your reasonable cost of physically performing this
    conveying of source, or (2) access to copy the
    Corresponding Source from a network server at no charge.

    c) Convey individual copies of the object code with a copy of the
    written offer to provide the Corresponding Source.  This
    alternative is allowed only occasionally and noncommercially, and
    only if you received the object code with such an offer, in accord
    with subsection 6b.

    d) Convey the object code by offering access from a designated
    place (gratis or for a charge), and offer equivalent access to the
    Corresponding Source in the same way through the same place at no
    further charge.  You need not require recipients to copy the
    Corresponding Source along with the object code.  If the place to
    copy the object code is a network server, the Corresponding Source
    may be on a different server (operated by you or a third party)
    that supports equivalent copying facilities, provided you maintain
    clear directions next to the object code saying where to find the
    Corresponding Source.  Regardless of what server hosts the
    Corresponding Source, you remain obligated to ensure that it is
    available for as long as needed to satisfy these requirements.

    e) Convey the object code using peer-to-peer transmission, provided
    you inform other peers where the object code and Corresponding
    Source of the work are being offered to the general public at no
    charge under subsection 6d.

  A separable portion of the object code, whose source code is excluded
from the Corresponding Source as a System Library, need not be
included in conveying the object code work.

  A "User Product" is either (1) a "consumer product", which means any
tangible personal property which is normally used for personal, family,
or household purposes, or (2) anything designed or sold for incorporation
into a dwelling.  In determining whether a product is a consumer product,
doubtful cases shall be resolved in favor of coverage.  For a particular
product received by a particular user, "normally used" refers to a
typical or common use of that class of product, regardless of the status
of the particular user or of the way in which the particular user
actually uses, or expects or is expected to use, the product.  A product
is a consumer product regardless of whether the product has substantial
commercial, industrial or non-consumer uses, unless such uses represent
the only significant mode of use of the product.

  "Installation Information" for a User Product means any methods,
procedures, authorization keys, or other information required to install
and execute modified versions of a covered work in that User Product from
a modified version of its Corresponding Source.  The information must
suffice to ensure that the continued functioning of the modified object
code is in no case prevented or interfered with solely because
modification has been made.

  If you convey an object code work under this section in, or with, or
specifically for use in, a User Product, and the conveying occurs as
part of a transaction in which the right of possession and use of the
User Product is transferred to the recipient in perpetuity or for a
fixed term (regardless of how the transaction is characterized), the
Corresponding Source conveyed under this section must be accompanied
by the Installation Information.  But this requirement does not apply
if neither you nor any third party retains the ability to install
modified object code on the User Product (for example, the work has
been installed in ROM).

  The requirement to provide Installation Information does not include a
requirement to continue to provide support service, warranty, or updates
for a work that has been modified or installed by the recipient, or for
the User Product in which it has been modified or installed.  Access to a
network may be denied when the modification itself materially and
adversely affects the operation of the network or violates the rules and
protocols for communication across the network.

  Corresponding Source conveyed, and Installation Information provided,
in accord with this section must be in a format that is publicly
documented (and with an implementation available to the public in
source code form), and must require no special password or key for
unpacking, reading or copying.

  7. Additional Terms.

  "Additional permissions" are terms that supplement the terms of this
License by making exceptions from one or more of its conditions.
Additional permissions that are applicable to the entire Program shall
be treated as though they were included in this License, to the extent
that they are valid under applicable law.  If additional permissions
apply only to part of the Program, that part may be used separately
under those permissions, but the entire Program remains governed by
this License without regard to the additional permissions.

  When you convey a copy of a covered work, you may at your option
remove any additional permissions from that copy, or from any part of
it.  (Additional permissions may be written to require their own
removal in certain cases when you modify the work.)  You may place
additional permissions on material, added by you to a covered work,
for which you have or can give appropriate copyright permission.

  Notwithstanding any other provision of this License, for material you
add to a covered work, you may (if authorized by the copyright holders of
that material) supplement the terms of this License with terms:

    a) Disclaiming warranty or limiting liability differently from the
    terms of sections 15 and 16 of this License; or

    b) Requiring preservation of specified reasonable legal notices or
    author attributions in that material or in the Appropriate Legal
    Notices displayed by works containing it; or

    c) Prohibiting misrepresentation of the origin of that material, or
    requiring that modified versions of such material be marked in
    reasonable ways as different from the original version; or

    d) Limiting the use for publicity purposes of names of licensors or
    authors of the material; or

    e) Declining to grant rights under trademark law for use of some
    trade names, trademarks, or service marks; or

    f) Requiring indemnification of licensors and authors of that
    material by anyone who conveys the material (or modified versions of
    it) with contractual assumptions of liability to the recipient, for
    any liability that these contractual assumptions directly impose on
    those licensors and authors.

  All other non-permissive additional terms are considered "further
restrictions" within the meaning of section 10.  If the Program as you
received it, or any part of it, contains a notice stating that it is
governed by this License along with a term that is a further
restriction, you may remove that term.  If a license document contains
a further restriction but permits relicensing or conveying under this
License, you may add to a covered work material governed by the terms
of that license document, provided that the further restriction does
not survive such relicensing or conveying.

  If you add terms to a covered work in accord with this section, you
must place, in the relevant source files, a statement of the
additional terms that apply to those files, or a notice indicating
where to find the applicable terms.

  Additional terms, permissive or non-permissive, may be stated in the
form of a separately written license, or stated as exceptions;
the above requirements apply either way.

  8. Termination.

  You may not propagate or modify a covered work except as expressly
provided under this License.  Any attempt otherwise to propagate or
modify it is void, and will automatically terminate your rights under
this License (including any patent licenses granted under the third
paragraph of section 11).

  However, if you cease all violation of this License, then your
license from a particular copyright holder is reinstated (a)
provisionally, unless and until the copyright holder explicitly and
finally terminates your license, and (b) permanently, if the copyright
holder fails to notify you of the violation by some reasonable means
prior to 60 days after the cessation.

  Moreover, your license from a particular copyright holder is
reinstated permanently if the copyright holder notifies you of the
violation by some reasonable means, this is the first time you have
received notice of violation of this License (for any work) from that
copyright holder, and you cure the violation prior to 30 days after
your receipt of the notice.

  Termination of your rights under this section does not terminate the
licenses of parties who have received copies or rights from you under
this License.  If your rights have been terminated and not permanently
reinstated, you do not qualify to receive new licenses for the same
material under section 10.

  9. Acceptance Not Required for Having Copies.

  You are not required to accept this License in order to receive or
run a copy of the Program.  Ancillary propagation of a covered work
occurring solely as a consequence of using peer-to-peer transmission
to receive a copy likewise does not require acceptance.  However,
nothing other than this License grants you permission to propagate or
modify any covered work.  These actions infringe copyright if you do
not accept this License.  Therefore, by modifying or propagating a
covered work, you indicate your acceptance of this License to do so.

  10. Automatic Licensing of Downstream Recipients.

  Each time you convey a covered work, the recipient automatically
receives a license from the original licensors, to run, modify and
propagate that work, subject to this License.  You are not responsible
for enforcing compliance by third parties with this License.

  An "entity transaction" is a transaction transferring control of an
organization, or substantially all assets of one, or subdividing an
organization, or merging organizations.  If propagation of a covered
work results from an entity transaction, each party to that
transaction who receives a copy of the work also receives whatever
licenses to the work the party's predecessor in interest had or could
give under the previous paragraph, plus a right to possession of the
Corresponding Source of the work from the predecessor in interest, if
the predecessor has it or can get it with reasonable efforts.

  You may not impose any further restrictions on the exercise of the
rights granted or affirmed under this License.  For example, you may
not impose a license fee, royalty, or other charge for exercise of
rights granted under this License, and you may not initiate litigation
(including a cross-claim or counterclaim in a lawsuit) alleging that
any patent claim is infringed by making, using, selling, offering for
sale, or importing the Program or any portion of it.

  11. Patents.

  A "contributor" is a copyright holder who authorizes use under this
License of the Program or a work on which the Program is based.  The
work thus licensed is called the contributor's "contributor version".

  A contributor's "essential patent claims" are all patent claims
owned or controlled by the contributor, whether already acquired or
hereafter acquired, that would be infringed by some manner, permitted
by this License, of making, using, or selling its contributor version,
but do not include claims that would be infringed only as a
consequence of further modification of the contributor version.  For
purposes of this definition, "control" includes the right to grant
patent sublicenses in a manner consistent with the requirements of
this License.

  Each contributor grants you a non-exclusive, worldwide, royalty-free
patent license under the contributor's essential patent claims, to
make, use, sell, offer for sale, import and otherwise run, modify and
propagate the contents of its contributor version.

  In the following three paragraphs, a "patent license" is any express
agreement or commitment, however denominated, not to enforce a patent
(such as an express permission to practice a patent or covenant not to
sue for patent infringement).  To "grant" such a patent license to a
party means to make such an agreement or commitment not to enforce a
patent against the party.

  If you convey a covered work, knowingly relying on a patent license,
and the Corresponding Source of the work is not available for anyone
to copy, free of charge and under the terms of this License, through a
publicly available network server or other readily accessible means,
then you must either (1) cause the Corresponding Source to be so
available, or (2) arrange to deprive yourself of the benefit of the
patent license for this particular work, or (3) arrange, in a manner
consistent with the requirements of this License, to extend the patent
license to downstream recipients.  "Knowingly relying" means you have
actual knowledge that, but for the patent license, your conveying the
covered work in a country, or your recipient's use of the covered work
in a country, would infringe one or more identifiable patents in that
country that you have reason to believe are valid.

  If, pursuant to or in connection with a single transaction or
arrangement, you convey, or propagate by procuring conveyance of, a
covered work, and grant a patent license to some of the parties
receiving the covered work authorizing them to use, propagate, modify
or convey a specific copy of the covered work, then the patent license
you grant is automatically extended to all recipients of the covered
work and works based on it.

  A patent license is "discriminatory" if it does not include within
the scope of its coverage, prohibits the exercise of, or is
conditioned on the non-exercise of one or more of the rights that are
specifically granted under this License.  You may not convey a covered
work if you are a party to an arrangement with a third party that is
in the business of distributing software, under which you make payment
to the third party based on the extent of your activity of conveying
the work, and under which the third party grants, to any of the
parties who would receive the covered work from you, a discriminatory
patent license (a) in connection with copies of the covered work
conveyed by you (or copies made from those copies), or (b) primarily
for and in connection with specific products or compilations that
contain the covered work, unless you entered into that arrangement,
or that patent license was granted, prior to 28 March 2007.

  Nothing in this License shall be construed as excluding or limiting
any implied license or other defenses to infringement that may
otherwise be available to you under applicable patent law.

  12. No Surrender of Others' Freedom.

  If conditions are imposed on you (whether by court order, agreement or
otherwise) that contradict the conditions of this License, they do not
excuse you from the conditions of this License.  If you cannot convey a
covered work so as to satisfy simultaneously your obligations under this
License and any other pertinent obligations, then as a consequence you may
not convey it at all.  For example, if you agree to terms that obligate you
to collect a royalty for further conveying from those to whom you convey
the Program, the only way you could satisfy both those terms and this
License would be to refrain entirely from conveying the Program.

  13. Use with the GNU Affero General Public License.

  Notwithstanding any other provision of this License, you have
permission to link or combine any covered work with a work licensed
under version 3 of the GNU Affero General Public License into a single
combined work, and to convey the resulting work.  The terms of this
License will continue to apply to the part which is the covered work,
but the special requirements of the GNU Affero General Public License,
section 13, concerning interaction through a network will apply to the
combination as such.

  14. Revised Versions of this License.

  The Free Software Foundation may publish revised and/or new versions of
the GNU General Public License from time to time.  Such new versions will
be similar in spirit to the present version, but may differ in detail to
address new problems or concerns.

  Each version is given a distinguishing version number.  If the
Program specifies that a certain numbered version of the GNU General
Public License "or any later version" applies to it, you have the
option of following the terms and conditions either of that numbered
version or of any later version published by the Free Software
Foundation.  If the Program does not specify a version number of the
GNU General Public License, you may choose any version ever published
by the Free Software Foundation.

  If the Program specifies that a proxy can decide which future
versions of the GNU General Public License can be used, that proxy's
public statement of acceptance of a version permanently authorizes you
to choose that version for the Program.

  Later license versions may give you additional or different
permissions.  However, no additional obligations are imposed on any
author or copyright holder as a result of your choosing to follow a
later version.

  15. Disclaimer of Warranty.

  THERE IS NO WARRANTY FOR THE PROGRAM, TO THE EXTENT PERMITTED BY
APPLICABLE LAW.  EXCEPT WHEN OTHERWISE STATED IN WRITING THE COPYRIGHT
HOLDERS AND/OR OTHER PARTIES PROVIDE THE PROGRAM "AS IS" WITHOUT WARRANTY
OF ANY KIND, EITHER EXPRESSED OR IMPLIED, INCLUDING, BUT NOT LIMITED TO,
THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR
PURPOSE.  THE ENTIRE RISK AS TO THE QUALITY AND PERFORMANCE OF THE PROGRAM
IS WITH YOU.  SHOULD THE PROGRAM PROVE DEFECTIVE, YOU ASSUME THE COST OF
ALL NECESSARY SERVICING, REPAIR OR CORRECTION.

  16. Limitation of Liability.

  IN NO EVENT UNLESS REQUIRED BY APPLICABLE LAW OR AGREED TO IN WRITING
WILL ANY COPYRIGHT HOLDER, OR ANY OTHER PARTY WHO MODIFIES AND/OR CONVEYS
THE PROGRAM AS PERMITTED ABOVE, BE LIABLE TO YOU FOR DAMAGES, INCLUDING ANY
GENERAL, SPECIAL, INCIDENTAL OR CONSEQUENTIAL DAMAGES ARISING OUT OF THE
USE OR INABILITY TO USE THE PROGRAM (INCLUDING BUT NOT LIMITED TO LOSS OF
DATA OR DATA BEING RENDERED INACCURATE OR LOSSES SUSTAINED BY YOU OR THIRD
PARTIES OR A FAILURE OF THE PROGRAM TO OPERATE WITH ANY OTHER PROGRAMS),
EVEN IF SUCH HOLDER OR OTHER PARTY HAS BEEN ADVISED OF THE POSSIBILITY OF
SUCH DAMAGES.

  17. Interpretation of Sections 15 and 16.

  If the disclaimer of warranty and limitation of liability provided
above cannot be given local legal effect according to their terms,
reviewing courts shall apply local law that most closely approximates
an absolute waiver of all civil liability in connection with the
Program, unless a warranty or assumption of liability accompanies a
copy of the Program in return for a fee.

                     END OF TERMS AND CONDITIONS

            How to Apply These Terms to Your New Programs

  If you develop a new program, and you want it to be of the greatest
possible use to the public, the best way to achieve this is to make it
free software which everyone can redistribute and change under these terms.

  To do so, attach the following notices to the program.  It is safest
to attach them to the start of each source file to most effectively
state the exclusion of warranty; and each file should have at least
the "copyright" line and a pointer to where the full notice is found.

    <one line to give the program's name and a brief idea of what it does.>
    Copyright (C) <year>  <name of author>

    This program is free software: you can redistribute it and/or modify
    it under the terms of the GNU General Public License as published by
    the Free Software Foundation, either version 3 of the License, or
    (at your option) any later version.

    This program is distributed in the hope that it will be useful,
    but WITHOUT ANY WARRANTY; without even the implied warranty of
    MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
    GNU General Public License for more details.

    You should have received a copy of the GNU General Public License
    along with this program.  If not, see <http://www.gnu.org/licenses/>.

Also add information on how to contact you by electronic and paper mail.

  If the program does terminal interaction, make it output a short
notice like this when it starts in an interactive mode:

    <program>  Copyright (C) <year>  <name of author>
    This program comes with ABSOLUTELY NO WARRANTY; for details type `show w'.
    This is free software, and you are welcome to redistribute it
    under certain conditions; type `show c' for details.

The hypothetical commands `show w' and `show c' should show the appropriate
parts of the General Public License.  Of course, your program's commands
might be different; for a GUI interface, you would use an "about box".

  You should also get your employer (if you work as a programmer) or school,
if any, to sign a "copyright disclaimer" for the program, if necessary.
For more information on this, and how to apply and follow the GNU GPL, see
<http://www.gnu.org/licenses/>.

  The GNU General Public License does not permit incorporating your program
into proprietary programs.  If your program is a subroutine library, you
may consider it more useful to permit linking proprietary applications with
the library.  If this is what you want to do, use the GNU Lesser General
Public License instead of this License.  But first, please read
<http://www.gnu.org/philosophy/why-not-lgpl.html>.
"""
EDT_COPYING_LESSER_TEXT = """\
GNU LESSER GENERAL PUBLIC LICENSE

Version 3, 29 June 2007

Copyright © 2007 Free Software Foundation, Inc. <https://fsf.org/>

Everyone is permitted to copy and distribute verbatim copies of this license document, but changing it is not allowed.

This version of the GNU Lesser General Public License incorporates the terms and conditions of version 3 of the GNU General Public License, supplemented by the additional permissions listed below.
0. Additional Definitions.

As used herein, “this License” refers to version 3 of the GNU Lesser General Public License, and the “GNU GPL” refers to version 3 of the GNU General Public License.

“The Library” refers to a covered work governed by this License, other than an Application or a Combined Work as defined below.

An “Application” is any work that makes use of an interface provided by the Library, but which is not otherwise based on the Library. Defining a subclass of a class defined by the Library is deemed a mode of using an interface provided by the Library.

A “Combined Work” is a work produced by combining or linking an Application with the Library. The particular version of the Library with which the Combined Work was made is also called the “Linked Version”.

The “Minimal Corresponding Source” for a Combined Work means the Corresponding Source for the Combined Work, excluding any source code for portions of the Combined Work that, considered in isolation, are based on the Application, and not on the Linked Version.

The “Corresponding Application Code” for a Combined Work means the object code and/or source code for the Application, including any data and utility programs needed for reproducing the Combined Work from the Application, but excluding the System Libraries of the Combined Work.
1. Exception to Section 3 of the GNU GPL.

You may convey a covered work under sections 3 and 4 of this License without being bound by section 3 of the GNU GPL.
2. Conveying Modified Versions.

If you modify a copy of the Library, and, in your modifications, a facility refers to a function or data to be supplied by an Application that uses the facility (other than as an argument passed when the facility is invoked), then you may convey a copy of the modified version:

    a) under this License, provided that you make a good faith effort to ensure that, in the event an Application does not supply the function or data, the facility still operates, and performs whatever part of its purpose remains meaningful, or
    b) under the GNU GPL, with none of the additional permissions of this License applicable to that copy.

3. Object Code Incorporating Material from Library Header Files.

The object code form of an Application may incorporate material from a header file that is part of the Library. You may convey such object code under terms of your choice, provided that, if the incorporated material is not limited to numerical parameters, data structure layouts and accessors, or small macros, inline functions and templates (ten or fewer lines in length), you do both of the following:

    a) Give prominent notice with each copy of the object code that the Library is used in it and that the Library and its use are covered by this License.
    b) Accompany the object code with a copy of the GNU GPL and this license document.

4. Combined Works.

You may convey a Combined Work under terms of your choice that, taken together, effectively do not restrict modification of the portions of the Library contained in the Combined Work and reverse engineering for debugging such modifications, if you also do each of the following:

    a) Give prominent notice with each copy of the Combined Work that the Library is used in it and that the Library and its use are covered by this License.
    b) Accompany the Combined Work with a copy of the GNU GPL and this license document.
    c) For a Combined Work that displays copyright notices during execution, include the copyright notice for the Library among these notices, as well as a reference directing the user to the copies of the GNU GPL and this license document.
    d) Do one of the following:
        0) Convey the Minimal Corresponding Source under the terms of this License, and the Corresponding Application Code in a form suitable for, and under terms that permit, the user to recombine or relink the Application with a modified version of the Linked Version to produce a modified Combined Work, in the manner specified by section 6 of the GNU GPL for conveying Corresponding Source.
        1) Use a suitable shared library mechanism for linking with the Library. A suitable mechanism is one that (a) uses at run time a copy of the Library already present on the user's computer system, and (b) will operate properly with a modified version of the Library that is interface-compatible with the Linked Version.
    e) Provide Installation Information, but only if you would otherwise be required to provide such information under section 6 of the GNU GPL, and only to the extent that such information is necessary to install and execute a modified version of the Combined Work produced by recombining or relinking the Application with a modified version of the Linked Version. (If you use option 4d0, the Installation Information must accompany the Minimal Corresponding Source and Corresponding Application Code. If you use option 4d1, you must provide the Installation Information in the manner specified by section 6 of the GNU GPL for conveying Corresponding Source.)

5. Combined Libraries.

You may place library facilities that are a work based on the Library side by side in a single library together with other library facilities that are not Applications and are not covered by this License, and convey such a combined library under terms of your choice, if you do both of the following:

    a) Accompany the combined library with a copy of the same work based on the Library, uncombined with any other library facilities, conveyed under the terms of this License.
    b) Give prominent notice with the combined library that part of it is a work based on the Library, and explaining where to find the accompanying uncombined form of the same work.

6. Revised Versions of the GNU Lesser General Public License.

The Free Software Foundation may publish revised and/or new versions of the GNU Lesser General Public License from time to time. Such new versions will be similar in spirit to the present version, but may differ in detail to address new problems or concerns.

Each version is given a distinguishing version number. If the Library as you received it specifies that a certain numbered version of the GNU Lesser General Public License “or any later version” applies to it, you have the option of following the terms and conditions either of that published version or of any later version published by the Free Software Foundation. If the Library as you received it does not specify a version number of the GNU Lesser General Public License, you may choose any version of the GNU Lesser General Public License ever published by the Free Software Foundation.

If the Library as you received it specifies that a proxy can decide whether future versions of the GNU Lesser General Public License shall apply, that proxy's public statement of acceptance of any version is permanent authorization for you to choose that version for the Library.
"""  # noqa: E501

# (canonical distribution name, exact version) -> license files used ONLY when the installed
# distribution ships none itself. A different version of the package gets no override: the
# text has to be checked against that version's tag first.
EDT_CHECKED_VERSION = "3.1.2"  # the tag of the texts above and of the source address below
PACKAGE_LICENSE_OVERRIDES: dict[tuple[str, str], tuple[tuple[str, str], ...]] = {
    ("edt", EDT_CHECKED_VERSION): (
        ("COPYING", EDT_COPYING_TEXT),
        ("COPYING.LESSER", EDT_COPYING_LESSER_TEXT),
    ),
}


def _override_license_files(name: str, version: str) -> list[LicenseFile]:
    pairs = PACKAGE_LICENSE_OVERRIDES.get((canonicalize_name(name), version), ())
    return [LicenseFile(file_name, text.encode("utf-8")) for file_name, text in pairs]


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
    license_files = _license_files(dist) or _override_license_files(meta["Name"], meta["Version"])
    note = None
    if not license_files:
        # The OCP bindings ship no license file; notices_ocp.py has the upstream one.
        binding = _sibling_module("notices_ocp").binding_package(meta["Name"], meta["Version"])
        if binding is not None:
            license_files = [LicenseFile(f.name, f.content) for f in binding.files]
            note = binding.note
    return PackageNotice(
        name=meta["Name"],
        version=meta["Version"],
        license_expression=meta.get("License-Expression"),
        license_field=(meta.get("License") or "").strip() or None,
        classifiers=classifiers,
        home_page=home_page or None,
        license_files=license_files,
        note=note,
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
# Checked on 2026-12-07 (issue #30, F14): the page above (ms.date 2026-04-13, source commit
# 64d64c38a91851deeb0838da6163005e25a15159 of MicrosoftDocs/cpp-docs-pr) contains no license
# text. It says the Microsoft Software License Terms can be found through the "License Terms"
# link in the Visual Studio IDE or downloaded from the License Directory, and it links a
# "REDIST list" per Visual Studio release. The License Directory itself was not read, so which
# terms (edition and release) govern the vcruntime140/msvcp140/vcomp140 copies that reach the
# bundle through the CPython and conda-forge runtime packages is not established here; that is
# a legal decision (ADR 0002), so no text is copied.
# TODO(source): the page is about the DLLs. Which terms cover the code of the static libraries
# that is linked into the compiled module of mrf-native (#1775) is not established either.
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
    "Their text is not included in this file. "
    "Code of the same runtime is also linked into the compiled module of mrf-native."
)


# --- Native libraries that ship with the CPython Windows runtime --------------------------
#
# The CPython LICENSE.txt does not contain the OpenSSL or libffi license texts (checked on
# the python.org/uv 3.13 Windows interpreter: no mention of either), so they are embedded
# here, copied verbatim from the upstream projects. The bundle contains libcrypto-3.dll and
# libssl-3.dll (OpenSSL 3.5.9) and libffi-8.dll (libffi), copied from the interpreter's DLLs
# folder (C:\hostedtoolcache\windows\Python\3.13.17\x64\DLLs, Analysis/COLLECT toc source;
# libcrypto-3.dll 6,021,880 bytes, libssl-3.dll 1,308,920 bytes; imported by _ssl.pyd and
# _hashlib.pyd). Source: CI diagnostics of draft PR #164, runs 47696240829 and 47697757220.
# The -x64 pair (libcrypto-3-x64.dll, libssl-3-x64.dll) is NOT CPython's: PyInstaller's
# QtNetwork hook copies it from the MySQL Server on the CI runner. It must not be in the
# bundle; a pending PR (branch fix/bundle-no-stray-openssl) removes it, and it is not covered
# by this notice.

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
# The file list of the bundle was compared with this list file by file on 2026-12-07 (backlog
# H9): CPYTHON_BUNDLE_FILES below assigns every ownerless native file of the bundle (Build
# Windows run 47891108738, artifact native-binaries-inventory: 23 files with no owning
# distribution plus the two VCRUNTIME140 files) to its entries, and
# cpython_bundle_file_problems() reports a file without an assignment (the Build Windows
# workflow runs it with --native-inventory right after the inventory step, so such a file fails
# the build). The inventory lists
# only .dll/.pyd files; the pure Python modules of the standard library are inside the PYZ
# archive and are not compared (TODO(source): no per-module list of the PYZ was checked; the
# pure Python sections of Doc/license.rst have entries above regardless).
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

# Native file name inside _internal (lowercase) -> names of the notices that cover it. "CPython"
# is the PSF license entry; the other names are the entries of runtime_notices(). Basis:
# PCbuild/<module>.vcxproj of the tag v3.13.17 (which sources are compiled and which libraries
# are linked) and Doc/license.rst of the same tag.
_PYTHON_DLL_NOTICES = (
    "CPython",
    "zlib",
    "mimalloc",
    "SipHash24",
    "strtod and dtoa (David M. Gay)",
    "Mersenne Twister",
    "cfuhash",
    "Global Unbounded Sequences (GUS)",
    "Unicode Character Database",
)
CPYTHON_BUNDLE_FILES: dict[str, tuple[str, ...]] = {
    "python313.dll": _PYTHON_DLL_NOTICES,  # pythoncore.vcxproj
    "python3.dll": ("CPython",),  # PC/python3dll.c, forwards to python313.dll
    "unicodedata.pyd": ("Unicode Character Database",),
    "pyexpat.pyd": ("expat",),  # compiles Modules/expat
    "_elementtree.pyd": ("expat",),  # compiles Modules/expat
    "_decimal.pyd": ("mpdecimal",),  # compiles libmpdec
    "_lzma.pyd": ("xz (liblzma)",),  # links liblzma.lib
    "_bz2.pyd": ("bzip2 (libbzip2)",),  # compiles the bzip2 sources
    "_ssl.pyd": ("OpenSSL",),
    "_hashlib.pyd": ("OpenSSL",),
    "libssl-3.dll": ("OpenSSL",),
    "libcrypto-3.dll": ("OpenSSL",),
    "_ctypes.pyd": ("libffi",),  # libffi.props
    "libffi-8.dll": ("libffi",),
    # CPython's own sources only (the vcxproj compiles no third-party file):
    "_asyncio.pyd": ("CPython",),
    "_multiprocessing.pyd": ("CPython",),
    "_overlapped.pyd": ("CPython",),
    "_queue.pyd": ("CPython",),
    "_socket.pyd": ("CPython",),  # socketmodule.c only; getaddrinfo.c is not compiled
    "_uuid.pyd": ("CPython",),
    "_wmi.pyd": ("CPython",),
    "_zoneinfo.pyd": ("CPython",),  # tzdata is not shipped
    "select.pyd": ("CPython",),  # the kqueue notice is BSD and macOS only
    "vcruntime140.dll": ("Microsoft Visual C++ Runtime",),
    "vcruntime140_1.dll": ("Microsoft Visual C++ Runtime",),
}
CPYTHON_BUNDLE_OWNERS = ("(none)", "(ambiguous)")


def read_native_inventory(path: Path) -> dict[str, Any]:
    """Parse ``native-binaries.json`` for ``cpython_bundle_file_problems``.

    Raises ``ValueError`` (with the reason, not the path) for a file that cannot be read, is not
    UTF-8 JSON, or is not an object with a ``groups`` list of objects whose ``files`` are objects
    with a ``path`` string.
    """
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError as error:
        raise ValueError(error.strerror or str(error)) from error
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError(f"not UTF-8 JSON: {error}") from error
    if not isinstance(data, dict) or not isinstance(data.get("groups"), list):
        raise ValueError('not a JSON object with a "groups" list')
    for i, group in enumerate(data["groups"]):
        if not isinstance(group, dict) or not isinstance(group.get("files", []), list):
            raise ValueError(f'groups[{i}] is not an object with a "files" list')
        for j, entry in enumerate(group.get("files", [])):
            if not isinstance(entry, dict) or not isinstance(entry.get("path"), str):
                raise ValueError(f'groups[{i}].files[{j}] is not an object with a "path" string')
    return data


def cpython_bundle_file_problems(inventory: dict[str, Any]) -> list[str]:
    """Compare the ownerless files of a native binaries inventory with CPYTHON_BUNDLE_FILES.

    ``inventory`` is the parsed ``native-binaries.json``. Returns a problem for every file
    directly in ``_internal`` without an assignment (shipped without a notice), for every
    assigned notice name that does not exist, and for every assigned file that the inventory
    does not contain (a notice for something not shipped).
    """
    found: set[str] = set()
    problems: list[str] = []
    for group in inventory.get("groups", []):
        if group.get("owner") not in CPYTHON_BUNDLE_OWNERS:
            continue
        for entry in group.get("files", []):
            parts = str(entry["path"]).split("/")
            if len(parts) != 2 or parts[0] != "_internal":
                problems.append(f"{entry['path']}: ownerless file outside _internal")
                continue
            name = parts[1].lower()
            found.add(name)
            if name not in CPYTHON_BUNDLE_FILES:
                problems.append(f"{parts[1]}: in the bundle, no notice assigned (TODO(source))")
    for name in sorted(set(CPYTHON_BUNDLE_FILES) - found):
        problems.append(f"{name}: assigned a notice but not in the bundle inventory")
    known = {"CPython", "Microsoft Visual C++ Runtime", "OpenSSL", "libffi", "expat"}
    known |= {"mpdecimal", "zlib", "xz (liblzma)", "bzip2 (libbzip2)"}
    known |= {component[0] for component in CPYTHON_INTERNAL_COMPONENTS}
    for name, entries in sorted(CPYTHON_BUNDLE_FILES.items()):
        problems.extend(f"{name}: unknown notice {e!r}" for e in entries if e not in known)
    return problems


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
                license_files=[LicenseFile(name, _fs(path).read_bytes(), path)],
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
    """The notice for the bundled OpenSSL (libcrypto-3.dll, libssl-3.dll).

    Both files come from the CPython DLLs folder (PR #164, CI runs 47696240829, 47697757220).
    """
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
    name: str,
    version: str,
    expression: str,
    home_page: str,
    file_name: str,
    text: str,
    directory_label: str | None = None,
) -> PackageNotice:
    return PackageNotice(
        name=name,
        version=version,
        license_expression=expression,
        license_field=None,
        classifiers=[],
        home_page=home_page,
        license_files=[LicenseFile(file_name, text.encode("utf-8"))],
        directory_label=directory_label,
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
        directory_label=f"xz (liblzma)-{XZ_PINNED_VERSION}",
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
        directory_label=f"bzip2 (libbzip2)-{BZIP2_VERSION}",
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
            directory_label=f"{name}-{CPYTHON_NOTICES_FOR_PYTHON}",
        )
        for name, expression, field, file_name, text, _where in CPYTHON_INTERNAL_COMPONENTS
    ]


def _sibling_module(name: str) -> ModuleType:
    """Load ``tools/<name>.py``: the tools folder is not a package."""
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(f"{name}.py"))
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {name}.py next to {__file__}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module  # dataclasses looks the module up
    spec.loader.exec_module(module)
    return module


def installed_version(name: str) -> str | None:
    """The version of the installed distribution ``name``, or None."""
    try:
        return distribution(name).version
    except PackageNotFoundError:
        return None


def vtk_notices(installed_vtk: str | None = None) -> list[PackageNotice]:
    """Notices for the libraries in ``vtk.libs`` of the vtk wheel (texts in notices_vtk.py).

    The texts and versions are those of the VTK version named in ``notices_vtk``; when the
    installed vtk differs, every note says so with a TODO (not the version: it is part of a
    directory name).
    """
    vtk = _sibling_module("notices_vtk")
    installed = installed_version("vtk") if installed_vtk is None else installed_vtk
    found: list[PackageNotice] = []
    for lib in vtk.LIBRARIES:
        note = ""
        if installed != vtk.VTK_VERSION:
            note = (
                f"TODO(source): the installed vtk is {installed}, not {vtk.VTK_VERSION}; the "
                f"version and the texts below are those of VTK {vtk.VTK_VERSION}. "
            )
        if lib.dlls:
            note += f"Bundled in vtk.libs of the vtk wheel as {', '.join(lib.dlls)}"
        else:
            note += (
                f"Header-only, no DLL of its own: compiled into {', '.join(lib.compiled_into)} "
                f"in vtk.libs of the vtk wheel (the bundled VTK modules that depend on it; "
                f"evidence: {lib.evidence})"
            )
        note += f" (DLL names without the version or hash suffix). Version: {lib.version_source}."
        if lib.text_paths:
            note += (
                f" The license files are copied verbatim from the VTK source tree at the tag "
                f"v{vtk.VTK_VERSION}"
            )
            note += "." if not lib.upstream_texts else ", except:"
        for key in lib.upstream_texts:
            source = vtk.UPSTREAM_SOURCES[key]
            note += (
                f" {source.path}, named in a license file but not in the VTK source tree, is "
                f"copied verbatim from {source.url} (the repository and tag of its update.sh; "
                f"commit {source.commit}; {source.cross_check})."
            )
        for key in lib.openxr_texts:
            github = vtk.OPENXR_SOURCES[key]
            note += (
                f" {github.path} is copied verbatim from {github.url} (commit {github.commit}; "
                f"{github.cross_check})."
            )
        if lib.todo:
            note += f" TODO(source): {lib.todo}."
        prefix = f"{lib.folder}/"
        files = [
            LicenseFile(path.removeprefix(prefix), vtk.TEXTS[path].encode("utf-8"))
            for path in lib.text_paths
        ]
        files += [
            LicenseFile(vtk.UPSTREAM_SOURCES[key].path, vtk.UPSTREAM_TEXTS[key].encode("utf-8"))
            for key in lib.upstream_texts
        ]
        files += [
            LicenseFile(vtk.OPENXR_SOURCES[key].path, vtk.OPENXR_TEXTS[key].encode("utf-8"))
            for key in lib.openxr_texts
        ]
        found.append(
            PackageNotice(
                name=lib.name,
                version=lib.version,
                license_expression=None,
                license_field=lib.license_name,
                classifiers=[],
                home_page=lib.home_page,
                license_files=files,
                note=note,
            )
        )
    return found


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
        found += [expat_notice(), mpdecimal_notice(), zlib_notice(), xz_notice()]
        found.append(bzip2_notice())
        found += cpython_internal_notices()
        found += vtk_notices()
        found += _sibling_module("notices_ocp").ocp_notices(sys.modules[__name__])
        found += _sibling_module("notices_qt").qt_notices(PackageNotice, LicenseFile)
        found += _sibling_module("notices_native").native_notices(sys.modules[__name__])
    else:
        problems = []  # the notices only ship in the Windows bundle; other builds may lack it
    return found, problems


def collect_notices(root: str = ROOT_DISTRIBUTION) -> tuple[list[PackageNotice], list[str]]:
    """Notices of the runtime closure of ``root``, sorted by name, and the problems found.

    For the real application (``mrf-app``) the bundled CPython and VC++ runtime entries are
    included as well, and the distributions in ``NOT_IN_BUNDLE`` are left out.
    """
    dists, problems = runtime_closure(root)
    if root == ROOT_DISTRIBUTION:
        dists = [d for d in dists if canonicalize_name(d.metadata["Name"]) not in NOT_IN_BUNDLE]
    notices = [collect_notice(d) for d in dists]
    if root == ROOT_DISTRIBUTION:
        extra, extra_problems = runtime_notices()
        notices += extra
        for dist in dists:
            if canonicalize_name(dist.metadata["Name"]) == "h5py":
                notices += _sibling_module("notices_h5py").h5py_notices(
                    sys.modules[__name__], dist.version, windows=sys.platform == "win32"
                )
        problems += extra_problems
    return sorted(notices, key=lambda n: n.name.lower()), problems


# Statements that licenses of bundled libraries require in the documentation of a binary
# distribution: (statement, who and which clause requires it). Only clauses whose text is
# embedded in these notices are listed; docs/third-party-credits.md repeats them (a test
# checks that it does). Listing a statement does not choose a license where a library
# offers a choice (FreeType: FTL or GPL-2.0-or-later; issue #30, ADR 0002).
DOCUMENTATION_CREDITS: tuple[tuple[str, str], ...] = (
    (
        "This software is based in part on the work of the FreeType Team.",
        "FreeType, under the FreeType License (FTL.TXT, section 2: a binary "
        "distribution must state this in the distribution documentation)",
    ),
    (
        "Portions of this software are copyright © 2022 The FreeType Project "
        "(www.freetype.org). All rights reserved.",
        "FreeType 2.12.1 in cadquery-ocp-novtk: the credit text that FTL.TXT encourages, "
        "with the year from the copyright line of include/freetype/freetype.h at the tag "
        "VER-2-12-1 (1996-2022)",
    ),
    (
        "Portions of this software are copyright © 2026 The FreeType Project "
        "(www.freetype.org). All rights reserved.",
        "FreeType 2.14.3 vendored by VTK and FreeType 2.15.0 in Qt: the same credit text, with "
        "the year from the copyright line of "
        "ThirdParty/freetype/vtkfreetype/include/freetype/freetype.h in VTK 9.7.2 (1996-2026) "
        "and of src/3rdparty/freetype/include/freetype/freetype.h in qtbase at the tag v6.12.1 "
        "(1996-2026; version 2.15.0 as in tools/notices_qt.py)",
    ),
    (
        "This software is based in part on the work of the Independent JPEG Group.",
        "libjpeg-turbo (in cadquery-ocp-novtk, VTK and Pillow): condition (2) of the IJG "
        "license in README.ijg, for distributions of executable code only",
    ),
    (
        "This software makes use of facilities provided by the Open CASCADE Technology software.",
        "Open CASCADE Technology: OCCT_LGPL_EXCEPTION.txt, for object code that incorporates "
        "material from OCCT header files (the OCP bindings in cadquery-ocp-novtk)",
    ),
)
# TODO(source): the FreeType copies in Pillow and matplotlib have no
# "Portions of this software are copyright" line here: their FreeType versions are not
# established in these notices yet. The required statement above covers every copy.


def render_credits() -> list[str]:
    """The acknowledgements section at the top of the notices file."""
    out = [
        "ACKNOWLEDGEMENTS",
        "",
        "The licenses of some bundled libraries require these statements in the documentation",
        "of a binary distribution (the clause is named under each one). Where a library offers",
        "a choice of licenses, listing a statement does not choose one.",
        "",
    ]
    for statement, required_by in DOCUMENTATION_CREDITS:
        out += [f"  {statement}", f"    Required by: {required_by}.", ""]
    return out


# --- The LGPL libraries: replacement and source (issue #1708, #245 point 6) ---------------
#
# Each sentence of the section rests on a license text that these notices include:
# "covered by this License", the notice and the copies of the texts: LGPL-3.0 section 4 a) and
# b), LGPL-2.1 section 6 (second paragraph). Replacement by an interface-compatible version
# through a shared library mechanism: LGPL-3.0 section 4 d) 1), LGPL-2.1 section 6 b).
# Modification of the combined work and reverse engineering to debug the changes: the first
# paragraph of LGPL-3.0 section 4 and of LGPL-2.1 section 6. Headers of OCCT in the OCP module:
# OCCT_LGPL_EXCEPTION.txt (its acknowledgement is in DOCUMENTATION_CREDITS).
# The section holds no written offer and names no copy of the sources hosted by the project.
# Open question for the maintainers (issue #1708): whether upstream addresses are enough for
# distributing the libraries themselves (LGPL-2.1 section 4; GPL-3.0 section 6 d), through
# LGPL-3.0).
#
# The source addresses were opened on 2026-12-22 for the versions that lgpl_libraries() treats
# as checked; another version gets LGPL_SOURCE_NOT_CHECKED instead of a guessed address. The
# repositories at github.com/qt and github.com/pyside are the GitHub mirrors of code.qt.io
# (tools/notices_qt.py cites the former too).
LGPL_HEADING = "LGPL LIBRARIES: REPLACING THEM AND GETTING THEIR SOURCE"
LGPL_SOURCE_NOT_CHECKED = "TODO(source): no source address was checked for this version"
LGPL_QT_VERSION_UNKNOWN = "TODO(source): not checked for this PySide6"
LGPL_QT_SOURCE_REPOSITORIES = ("qtbase", "qtsvg", "qttranslations")


@dataclass(frozen=True)
class LgplLibrary:
    """One entry of the LGPL section.

    ``files`` are paths relative to the install folder, with ``/`` and ``*``; every pattern must
    match a file that a Build Windows step checks in the bundle (``lgpl_bundle_file_problems``).
    """

    title: str
    version: str
    license: str
    files: tuple[str, ...]
    sources: tuple[str, ...]
    remark: tuple[str, ...] = ()


def _declared_license(name: str) -> str:
    try:
        meta = distribution(name).metadata
    except PackageNotFoundError:
        return "TODO(source): the package is not installed"
    declared = meta.get("License-Expression") or meta.get("License")
    return declared or "TODO(source): not declared in package metadata"


def lgpl_libraries() -> tuple[LgplLibrary, ...]:
    """The entries of the LGPL section, with the versions of this environment."""
    qt = _sibling_module("notices_qt")
    ocp = _sibling_module("notices_ocp")
    missing = "TODO(source): not installed"

    pyside = installed_version("PySide6") or missing
    shiboken = installed_version("shiboken6") or missing
    qt_checked = pyside == shiboken == qt.PYSIDE6_VERSION
    qt_sources = (
        *(
            f"https://github.com/qt/{repo}/tree/v{qt.QT_VERSION}"
            for repo in LGPL_QT_SOURCE_REPOSITORIES
        ),
        f"https://github.com/pyside/pyside-setup/tree/v{pyside}",
    )

    occt = next(c for c in ocp.COMPONENTS if c.name == "Open CASCADE Technology")
    wheel = installed_version(ocp.WHEEL)
    occt_sources = (
        f"https://github.com/Open-Cascade-SAS/OCCT/tree/V{occt.version.replace('.', '_')}",
        f"https://github.com/CadQuery/ocp-build-system/blob/v{ocp.WHEEL_VERSION}/patches/"
        f"occt-{occt.version}/switch-vtk-freetype-cmake-order.patch",
        ocp.BUILD_RECIPE_URL,
    )

    edt = installed_version("edt") or missing

    return (
        LgplLibrary(
            title="Qt, PySide6 and shiboken6",
            version=(
                f"Qt {qt.QT_VERSION if qt_checked else LGPL_QT_VERSION_UNKNOWN}, "
                f"PySide6 {pyside}, shiboken6 {shiboken}"
            ),
            license=_declared_license("PySide6"),
            files=(
                "_internal/PySide6/Qt6*.dll",
                "_internal/PySide6/Qt*.pyd",
                "_internal/PySide6/pyside6.abi3.dll",
                "_internal/PySide6/plugins/*/*.dll",
                "_internal/PySide6/translations/*.qm",
                "_internal/PySide6/*.py",
                "_internal/PySide6/support/*.py",
                "_internal/shiboken6/shiboken6.abi3.dll",
                "_internal/shiboken6/Shiboken.pyd",
                "_internal/shiboken6/*.py",
            ),
            sources=qt_sources if qt_checked else (LGPL_SOURCE_NOT_CHECKED,),
            remark=(
                "Other files in the PySide6 and shiboken6 folders have their own entries in this",
                "file.",
            ),
        ),
        LgplLibrary(
            title="Open CASCADE Technology (OCCT)",
            version=ocp.version_label(occt, wheel),
            license=occt.license_expression,
            files=(f"_internal/{ocp.LIBS_DIRNAME}/TK*.dll",),
            sources=occt_sources if wheel == ocp.WHEEL_VERSION else (LGPL_SOURCE_NOT_CHECKED,),
            remark=(
                "The second address is a patch that the build of these files applies to OCCT,",
                "the third the build scripts.",
            ),
        ),
        LgplLibrary(
            title="edt",
            version=edt,
            license=_declared_license("edt"),
            files=("_internal/edt.*.pyd",),
            sources=(
                (f"https://github.com/seung-lab/euclidean-distance-transform-3d/tree/{edt}",)
                if edt == EDT_CHECKED_VERSION
                else (LGPL_SOURCE_NOT_CHECKED,)
            ),
        ),
    )


def render_lgpl_section() -> list[str]:
    """The section of the notices file about the LGPL libraries."""
    out = [
        LGPL_HEADING,
        "",
        "The application uses the libraries listed below. The libraries and their use are",
        "covered by the GNU Lesser General Public License (LGPL), in the version named for",
        "each. The license texts are further down in this file and in the",
        f"{PACKAGES_DIRNAME}/ folder next to it. Other entries of this file may name the LGPL",
        "among the licenses they offer.",
        "",
        "You may replace these libraries with modified versions that are interface-compatible",
        "with the ones shipped. For the files listed below, put your file in the place of the",
        "shipped one, under the same name. You may also modify the combined work (mrFOUNDRY",
        "together with these libraries) for your own use, and you may reverse engineer it for",
        "debugging such modifications.",
        "",
    ]
    for lib in lgpl_libraries():
        out += [lib.title, f"  Version: {lib.version}", f"  License: {lib.license}"]
        out.append("  Files in the install folder (Windows):")
        out += [f"    {pattern.replace('/', chr(92))}" for pattern in lib.files]
        out.append("  Source of this version:")
        out += [f"    {address}" for address in lib.sources]
        out += [f"  {line}" for line in lib.remark]
        out.append("")
    return out


def lgpl_bundle_file_problems(inventory: dict[str, Any]) -> list[str]:
    """Every file pattern of the LGPL section must match a file known to be in the bundle.

    The inventory lists native files and ``.qm`` files only. The ``.py`` patterns are compared
    with ``REQUIRED_FILES`` of ``tools/check_bundle_loose_modules.py``; the Build Windows
    workflow runs that tool, which fails when one of those files is not in the bundle.
    """
    names = [
        str(entry["path"])
        for group in inventory.get("groups", [])
        for entry in group.get("files", [])
    ]
    loose = _sibling_module("check_bundle_loose_modules")
    names += [f"_internal/{name}" for name in loose.REQUIRED_FILES]
    paths = [PurePosixPath(name.lower()) for name in names]
    return [
        f"{pattern}: named in the LGPL section but not in the bundle inventory or among the "
        "required files of check_bundle_loose_modules.py"
        for lib in lgpl_libraries()
        for pattern in lib.files
        if not any(path.match(pattern.lower()) for path in paths)
    ]


def render_notices(notices: list[PackageNotice]) -> str:
    """Render the notices file: acknowledgements, the LGPL libraries, an index, the texts."""
    rule = "=" * 78
    out: list[str] = [
        "THIRD-PARTY NOTICES",
        "",
        *render_credits(),
        *render_lgpl_section(),
        "ABOUT THIS FILE",
        "",
        "This file lists the third-party Python distributions that the application depends",
        "on at run time, generated from the metadata of the installed packages. For each one",
        "it gives the name, the version, the license as declared in the package metadata,",
        "the home page and the license files shipped inside the package itself, copied",
        "verbatim. Where a package ships no license file the entry says:",
        f"{NO_LICENSE_FILE_NOTE}. It also lists the runtime components bundled with the",
        "application that are not Python packages: CPython (license text from the",
        "interpreter's own LICENSE file) and, on Windows, the Microsoft Visual C++ runtime,",
        "OpenSSL, libffi and the libraries linked into",
        "CPython (expat, mpdecimal, zlib, xz, bzip2) and the third-party components inside CPython",
        "(mimalloc, SipHash24, dtoa, Unicode database and others, texts from CPython's",
        "Doc/license.rst), and the libraries compiled into the application's own extension",
        "module (nanobind, robin-map).",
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
            heading = f"--- {lf.relative_path} ---"
            if lf.encoding != "utf-8":
                heading += f" (file is {lf.encoding}-encoded, shown here as UTF-8)"
            out += ["", heading, "", lf.text.rstrip(), ""]
        if n.license_field and _is_license_text(n.license_field):
            out += [
                "",
                "--- text of the License field of the package metadata ---",
                "",
                _normalize_newlines(n.license_field),
                "",
            ]
    return "\n".join(out).rstrip() + "\n"


_EXTENDED_PREFIX = "\\\\?\\"


def _fs(path: Path) -> Path:
    """``path`` made safe for file system calls whatever its length.

    On Windows a path of 260 characters or more fails (MAX_PATH) unless it has the
    extended-length prefix, which needs an absolute path with backslashes only. A deep checkout
    plus the ``packages/<name>/<file>`` part of a notice passes that limit. Other platforms get
    the path unchanged.
    """
    if sys.platform != "win32":
        return path
    full = os.path.abspath(path)
    if full.startswith(_EXTENDED_PREFIX):
        return Path(full)
    if full.startswith("\\\\"):  # UNC share
        return Path(_EXTENDED_PREFIX + "UNC\\" + full[2:])
    return Path(_EXTENDED_PREFIX + full)


def write_output(notices: list[PackageNotice], output_dir: Path) -> None:
    """Write the notices file and the verbatim license file copies into ``output_dir``.

    Every file system call goes through ``_fs``, so the depth of ``output_dir`` does not matter.
    A copy that still cannot be written raises ``OSError`` naming the path; none is skipped.
    """
    if _fs(output_dir).exists():
        if not _fs(output_dir).is_dir():
            raise ValueError(f"{output_dir} exists and is not a directory")
        foreign = sorted(p.name for p in _fs(output_dir).iterdir() if p.name not in OWN_OUTPUTS)
        if foreign:
            raise ValueError(
                f"refusing to delete {output_dir}: it contains files that are not output of "
                f"this tool ({', '.join(foreign[:5])}); pass an empty or new directory"
            )
        shutil.rmtree(_fs(output_dir))
    _fs(output_dir).mkdir(parents=True)
    _fs(output_dir / NOTICES_NAME).write_text(
        render_notices(notices), encoding="utf-8", newline="\n"
    )
    for n in notices:
        for lf in n.license_files:
            target = output_dir / PACKAGES_DIRNAME / n.directory / lf.relative_path
            _fs(target.parent).mkdir(parents=True, exist_ok=True)
            _fs(target).write_bytes(lf.content)


def check_output(notices: list[PackageNotice], output_dir: Path) -> list[str]:
    """Verify a written output directory against ``notices``; return the problems."""
    problems: list[str] = []
    notices_file = output_dir / NOTICES_NAME
    if not _fs(notices_file).is_file() or _fs(notices_file).stat().st_size == 0:
        return [f"{notices_file}: missing or empty"]
    text = _fs(notices_file).read_bytes().decode("utf-8")  # no newline translation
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
            reference = _fs(lf.source).read_bytes() if lf.source is not None else lf.content
            if not _fs(copy).is_file() or hashlib.sha256(_fs(copy).read_bytes()).digest() != (
                hashlib.sha256(reference).digest()
            ):
                problems.append(f"{copy}: missing or differs from the package's file")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("output_dir", type=Path)
    parser.add_argument("--check", action="store_true", help="verify the written output")
    parser.add_argument(
        "--native-inventory",
        type=Path,
        help="native-binaries.json: also compare the bundle's files with the notices",
    )
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    inventory: dict[str, Any] | None = None
    if args.native_inventory is not None:
        # Read before anything is written: a bad argument leaves no output behind.
        try:
            inventory = read_native_inventory(args.native_inventory)
        except ValueError as error:
            print(f"error: {args.native_inventory}: {error}", file=sys.stderr)
            return 1
    notices, problems = collect_notices()
    try:
        write_output(notices, args.output_dir)
    except (ValueError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    running = platform.python_version()
    if running != CPYTHON_NOTICES_FOR_PYTHON:
        print(
            f"warning: running CPython {running}, but the CPython, xz, bzip2 and CPython-internal "
            f"notices were written for {CPYTHON_NOTICES_FOR_PYTHON}; their entries carry a "
            "TODO(source) label (no entry is dropped)",
            file=sys.stderr,
        )
    if args.check:
        problems += check_output(notices, args.output_dir)
    if inventory is not None:
        problems += cpython_bundle_file_problems(inventory)
        problems += lgpl_bundle_file_problems(inventory)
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
