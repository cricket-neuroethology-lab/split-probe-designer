# Third-Party Notices

This release is a source-based thin distribution. The source archive and
launcher assets do not embed Conda, Python, Qt, PyQt, scientific executables,
or their package caches. Users acquire those dependencies from their normal
channels. See `DEPENDENCY_LICENSE_INVENTORY.tsv` for the observed qualification
versions, integration methods, official license sources, and obligations.

PyQt5 and PyQt6 are used under GPLv3-compatible terms. Their wheels may carry
separately licensed Qt libraries; Qt notices and relinking/replacement rights
remain applicable. primer3-py source headers state GPL-2.0-or-later even though
some package metadata abbreviates the license as GPLv2. Bowtie2 is invoked
as an external GPL-3.0-or-later executable. NCBI BLAST+ is public-domain
software. ViennaRNA is invoked as a separately acquired external executable
and retains its upstream credit and redistribution restrictions. RNAstructure
is optional, separately installed, and is not redistributed by this release.

Third-party software is not relicensed as SPD or PPLD. When a package manager
supplies a dependency, its accompanying license files and source-offer terms
are authoritative for those bytes.

This file describes the dependency model for Split Probe Designer v2.0.0. It
does not replace any third-party license. Exact validated build identities are
listed in `DEPENDENCY_BUILD_MANIFEST.tsv`.

## Distribution categories

- **SPD original source:** application code; distributed under GPL-3.0-only.
- **Existing MIT-licensed source:** prior permission retained verbatim in
  `LICENSES/MIT.txt`.
- **Bundled third-party material:** none of the scientific dependencies listed
  below is bundled in the inspected source distribution or wheel.
- **External required dependencies:** installed by the user through Conda/pip.
- **Optional external tools:** installed separately and selected by the user.

## External dependencies

| Component | Validated/declaration version | Use | License evidence | Redistribution status |
|---|---:|---|---|---|
| PyQt6 | 6.11.0; declaration `>=6.11,<7` | GUI Python binding | GPLv3 or Riverbank commercial license | External; not bundled |
| Qt6 | 6.11.0 in the qualified development environment | GUI framework | LGPLv3/GPLv3/commercial, module-specific | External; not bundled |
| primer3-py | macOS 2.3.0; Ubuntu definition 2.2.0 | Direct Python binding | Source headers: GPL-2.0-or-later; package metadata discrepancy documented by upstream PR #176 | External; not bundled |
| Primer3 | 2.6.1 | `primer3_core` subprocess | GPL-2.0-or-later | External; not bundled |
| Bowtie2 | 2.5.5 | Alignment subprocess | GPLv3 | External; not bundled |
| NCBI BLAST+ | macOS 2.16.0 validated; Ubuntu definition 2.17.0 | Similarity-search subprocess | NCBI public-domain notice | External; not bundled |
| ViennaRNA / RNAfold | 2.7.2 validated | Optional structure subprocess | ViennaRNA upstream custom license and attribution terms | External; not bundled |
| RNAstructure | 6.6 qualification target | Optional `Fold`/`efn2` subprocess | GNU GPL version 2 per upstream distribution | Separately installed; not bundled |
| openpyxl | 3.1.5 validated; declaration `>=3.1` | XLSX read/write | MIT | External; not bundled |
| Python | 3.11.15 validated | Interpreter | PSF License | External; not bundled |

The environment definition also resolves transitive packages. Users and
redistributors must consult the package records and upstream license files for
the exact platform build they install.

## primer3-py metadata caveat

Upstream primer3-py source headers grant GPL version 2 or, at the
recipient's option, any later version. Upstream PR #176 later corrected package
metadata to `GPL-2.0-or-later` to match those existing headers. Some Bioconda
metadata continues to display `GPL-2.0-only`. SPD records the discrepancy and
does not edit or replace upstream metadata.

## Acquisition and original terms

- PyQt: https://www.riverbankcomputing.com/software/
- Qt open-source obligations: https://www.qt.io/development/open-source-lgpl-obligations
- primer3-py: https://github.com/libnano/primer3-py
- primer3-py PR #176: https://github.com/libnano/primer3-py/pull/176
- Primer3: https://github.com/primer3-org/primer3
- Bowtie2: https://github.com/BenLangmead/bowtie2
- NCBI BLAST+: https://blast.ncbi.nlm.nih.gov/doc/blast-help/developerinfo.html
- ViennaRNA: https://www.tbi.univie.ac.at/RNA/ViennaRNA/doc/html/license.html
- RNAstructure: https://rna.urmc.rochester.edu/RNAstructureDownload.html
- openpyxl: https://pypi.org/project/openpyxl/

If a future release embeds any dependency, its redistribution obligations must
be assessed again from the actual artifact contents.
