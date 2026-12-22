"""Third-party notices for the C++ code compiled into our own extension module (mrf-native).

``packages/mrf-native`` builds ``mrfoundry/native/_native.*.pyd``. No Python distribution of
its build tools is installed with the app, so ``tools/third_party_licenses.py`` cannot read
these licenses from package metadata. nanobind is linked statically into the module
(``NB_STATIC`` in ``packages/mrf-native/CMakeLists.txt``) and brings robin-map with it.
``packages/mrf-native/README.md`` has the full list of the build tools and of what each one
leaves in the module.

Where the facts come from (checked on 2026-12-22):

* The nanobind version is the exact pin in ``packages/mrf-native/pyproject.toml``
  (``build-system.requires``); ``tools/tests/test_notices_native.py`` compares the two. After
  a version bump, read the license files of the new tag again and update the texts here.
* The texts are the ``LICENSE`` files at the upstream tags named below, copied byte for byte.
  Both are the same bytes as in the nanobind 3.1.0 source distribution on PyPI (``LICENSE`` and
  ``ext/robin_map/LICENSE``).
* The robin-map version: ``ext/robin_map`` of nanobind 3.1.0 is the submodule commit 4ec1bf1,
  which is the tag v1.4.0 (``packages/mrf-native/README.md``).

This module states facts only and draws no license conclusion.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

NANOBIND_VERSION = "3.1.0"
ROBIN_MAP_VERSION = "1.4.0"

# The compiled module inside the bundle, as tools/native_binaries_inventory.py lists it
# (".cp313-win_amd64.pyd" on Windows, ".cpython-313-x86_64-linux-gnu.so" on Linux).
MODULE_LABEL = "_internal/mrfoundry/native/_native.*.pyd"
MODULE_PATH = re.compile(
    r"_internal/mrfoundry/native/_native(?:\.[^/]+)?\.(?:pyd|so)", re.IGNORECASE
)


@dataclass(frozen=True)
class CompiledIn:
    """A library whose code is compiled into the extension module."""

    name: str
    version: str
    license_expression: str
    home_page: str
    license_url: str
    license_sha256: str
    license_text: str
    remark: str


NANOBIND_LICENSE_TEXT = """\
Copyright (c) 2022 Wenzel Jakob <wenzel.jakob@epfl.ch>, All rights reserved.

Redistribution and use in source and binary forms, with or without
modification, are permitted provided that the following conditions are met:

1. Redistributions of source code must retain the above copyright notice, this
   list of conditions and the following disclaimer.

2. Redistributions in binary form must reproduce the above copyright notice,
   this list of conditions and the following disclaimer in the documentation
   and/or other materials provided with the distribution.

3. Neither the name of the copyright holder nor the names of its contributors
   may be used to endorse or promote products derived from this software
   without specific prior written permission.

THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS" AND
ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE IMPLIED
WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE ARE
DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT HOLDER OR CONTRIBUTORS BE LIABLE
FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL
DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR
SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER
CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY,
OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE
OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.
"""

ROBIN_MAP_LICENSE_TEXT = """\
MIT License

Copyright (c) 2017 Thibaut Goetghebuer-Planchon <tessil@gmx.com>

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

COMPONENTS: tuple[CompiledIn, ...] = (
    CompiledIn(
        name="nanobind",
        version=NANOBIND_VERSION,
        license_expression="BSD-3-Clause",
        home_page="https://github.com/wjakob/nanobind",
        license_url=f"https://github.com/wjakob/nanobind/blob/v{NANOBIND_VERSION}/LICENSE",
        license_sha256="f305091a4e57805870b217a28ea4b1f16610eece8457d2370f822a9696b75836",
        license_text=NANOBIND_LICENSE_TEXT,
        remark=(
            "Its headers and C++ sources are linked statically into the module. "
            "src/nb_datetime.cpp, one of these sources, names a second copyright holder under "
            'the same license: "Copyright (c) 2023 Hudson River Trading LLC '
            '<opensource@hudson-trading.com>". src/hash.h is adapted from MurmurHash3, which '
            'its header comment describes as "originally by Austin Appleby, in the public '
            'domain".'
        ),
    ),
    CompiledIn(
        name="robin-map",
        version=ROBIN_MAP_VERSION,
        license_expression="MIT",
        home_page="https://github.com/Tessil/robin-map",
        license_url=f"https://github.com/Tessil/robin-map/blob/v{ROBIN_MAP_VERSION}/LICENSE",
        license_sha256="11f2c685ba565a31aef1219f63a7a8845602c97bff70016b9e3278dfe51a2ec5",
        license_text=ROBIN_MAP_LICENSE_TEXT,
        remark="Header-only; nanobind includes it (ext/robin_map in its source tree).",
    ),
)


def native_notices(tool: Any) -> list[Any]:
    """The notice entries of ``COMPONENTS``.

    ``tool`` is the loaded ``tools/third_party_licenses.py`` module (passed in, because that
    tool also runs as ``__main__``).
    """
    return [
        tool.PackageNotice(
            name=c.name,
            version=c.version,
            license_expression=c.license_expression,
            license_field=None,
            classifiers=[],
            home_page=c.home_page,
            license_files=[tool.LicenseFile("LICENSE", c.license_text.encode("utf-8"))],
            note=(
                f"Compiled into {MODULE_LABEL}, the application's own extension module. "
                f"{c.remark} The license file is copied verbatim from {c.license_url}."
            ),
        )
        for c in COMPONENTS
    ]
