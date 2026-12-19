# PPLD Third-Party Notices

PPLD directly imports PyQt6 (`>=6.6,<7`) and openpyxl (`>=3.1,<4`). It uses
Python's standard-library `sqlite3` module. The dependencies are installed from
their normal external distribution sources and are not embedded in the PPLD
source distribution or wheel.

| Component | Relationship | License | GPL-3.0-only assessment |
|---|---|---|---|
| PyQt6 | direct runtime | GPL-3.0-only or commercial | compatible through GPLv3 route |
| Qt6 | transitive GUI runtime | LGPL-3.0/GPL-3.0/commercial, module-specific | compatible; actual conveyed modules must be checked |
| PyQt6-sip | transitive runtime | selected Conda package metadata: GPL-3.0-only; current upstream project metadata: BSD-2-Clause | compatible under either recorded expression; discrepancy retained |
| SIP | build/transitive tooling when resolved | BSD-2-Clause for current upstream releases | compatible |
| openpyxl | direct runtime | MIT | compatible; retain notice if redistributed |
| et-xmlfile | transitive runtime | MIT | compatible; retain notice if redistributed |
| Python | runtime | PSF License | compatible |
| SQLite | Python runtime component | public domain | compatible |

The PPLD icon files (`assets/PPLD.svg`, `.png`, and `.icns`) are tracked as
Owner-provided application assets. The SVG embeds raster content; Owner must
confirm the rights to the complete design and embedded image before public
distribution. No standalone font file is included in PPLD.

The preserved `THIRD_PARTY_SPD_LICENSE.txt` records the earlier MIT permission
associated with the Owner-authored SPD reuse baseline. It does not overwrite
the current GPL-3.0-only license and does not represent a third-party package.

The selected Conda Qt stack also resolves `qt6-multimedia`, which in turn
resolves FFmpeg and its codec/runtime graph even though PPLD does not directly
import multimedia APIs. These are transitive external dependencies, not PPLD
payload files. They must not be deleted from a solved environment merely
because PPLD has no direct FFmpeg call, and they must not be bundled in a thin
installer.
