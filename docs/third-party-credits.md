# Third-party credits

The Windows build of mrFOUNDRY bundles third-party libraries. The licenses of some of them
require the statements below in the documentation of a binary distribution. The same
statements are at the top of `licenses\THIRD-PARTY-NOTICES.txt` in the install folder, which
also holds the full license texts. They are generated from `DOCUMENTATION_CREDITS` in
`tools/third_party_licenses.py`; a test checks that this page matches.

Where a library offers a choice of licenses (FreeType: the FreeType License or the GNU GPL
version 2 or later), listing a statement does not choose one (issue #30, ADR 0002).

## Statements

- This software is based in part on the work of the FreeType Team.
- Portions of this software are copyright © 2022 The FreeType Project (www.freetype.org). All rights reserved.
- Portions of this software are copyright © 2026 The FreeType Project (www.freetype.org). All rights reserved.
- This software is based in part on the work of the Independent JPEG Group.
- This software makes use of facilities provided by the Open CASCADE Technology software.

## Where each requirement comes from

| Statement | Required by |
|---|---|
| Based in part on the work of the FreeType Team | FreeType, under the FreeType License: `FTL.TXT`, section 2 ("Redistribution in binary form must provide a disclaimer ... in the distribution documentation") |
| Portions ... copyright © 2022 The FreeType Project | FreeType 2.12.1 in `cadquery-ocp-novtk`: the credit text that `FTL.TXT` encourages, with the year from `include/freetype/freetype.h` at the tag `VER-2-12-1` (Copyright 1996-2022) |
| Portions ... copyright © 2026 The FreeType Project | FreeType 2.14.3 vendored by VTK 9.7.2 and FreeType 2.15.0 in Qt 6.12.1: the same text, with the year from `ThirdParty/freetype/vtkfreetype/include/freetype/freetype.h` in VTK and `src/3rdparty/freetype/include/freetype/freetype.h` in qtbase at the tag `v6.12.1` (both Copyright 1996-2026) |
| Based in part on the work of the Independent JPEG Group | libjpeg-turbo (in `cadquery-ocp-novtk`, VTK and Pillow): condition (2) of the IJG license in `README.ijg`, when only executable code is distributed |
| Makes use of facilities provided by the Open CASCADE Technology software | Open CASCADE Technology: `OCCT_LGPL_EXCEPTION.txt`, for object code that incorporates material from OCCT header files (the OCP bindings) |

TODO(source): the FreeType copies in Pillow and matplotlib have no "Portions of
this software are copyright" line yet, because their FreeType versions are not established in
the notices. The required FreeType statement above covers every copy.
