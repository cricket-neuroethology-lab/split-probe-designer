# Third-Party Notices

This notice does not replace any third-party license. It records the dependency
boundary for the current SPD/PPLD source tree.

## Distribution boundary

The source tree and qualified thin installer contain application-owned source,
configuration, installation/validation scripts, application-owned assets, and
license documents. They do not contain Python/Conda runtimes, Conda package
archives, third-party wheel caches, Qt/PyQt runtimes, scientific executables,
or prebuilt third-party environments.

## Direct external Python dependencies

| Application | Component | Declared range | Purpose | Upstream license |
|---|---|---:|---|---|
| SPD | PyQt5 | `>=5.15` | GUI binding | GPLv3 or Riverbank commercial |
| SPD | primer3-py | `>=2.3,<3` (qualified: 2.3.0) | scientific binding | source notices GPL-2.0-or-later; metadata discrepancy documented upstream |
| SPD/PPLD | openpyxl | `>=3.1` / `>=3.1,<4` | XLSX I/O | MIT |
| PPLD | PyQt6 | `>=6.6,<7` | GUI binding | GPL-3.0-only or Riverbank commercial |

Python's standard-library `sqlite3` module is used by PPLD. SQLite is public
domain. Qt, SIP, et-xmlfile, and platform libraries are resolved transitively
by the user's package manager and retain their own terms.

PyQt is GPLv3/commercial and Qt is available under LGPLv3/GPLv3/commercial
terms with module-specific exceptions. GPL-3.0-only application distribution
is compatible with the open-source GPLv3 route. Redistributors must still
evaluate the actual modules and artifacts they convey.

## primer3-py distinction

The qualified SPD v2.0.0 source, wheel, and thin installer do not bundle
primer3-py. It is obtained externally at install time and v2.3.0 is retained
for scientific reproducibility. Its v2.3.0 source headers state GPL-2.0-or-later
and upstream PR #176 corrected metadata to that expression. A conflicting
downstream metadata field alone is not treated as a scientific dependency
change request. If an artifact embeds its wheel, source, binary, or Conda
package, redistribution obligations apply separately.

## External tools

Primer3, Bowtie2, NCBI BLAST+, ViennaRNA/RNAfold, and RNAstructure are external
tools for SPD. They are not part of PPLD and are not embedded in qualified thin
installer artifacts. Their licenses and installation terms remain upstream.

## Assets and historical reuse

The PPLD icon files are tracked as Owner-provided application assets. The SVG
contains an embedded raster image and therefore requires Owner confirmation of
all underlying rights before public distribution. PPLD's
`THIRD_PARTY_SPD_LICENSE.txt` preserves provenance of earlier reuse from the
Owner-authored SPD code; it is not a license override for the current combined
GPL-3.0-only distribution.
