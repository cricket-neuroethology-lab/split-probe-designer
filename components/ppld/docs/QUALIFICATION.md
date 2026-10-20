# v0.4 implementation qualification

The v0.4 implementation adds schema-v2 migration, explicit immutable layout
save, separate Layouts and Exports views, Edit as New copy-on-write lineage,
soft delete/restore, dependency-guarded permanent deletion, storage metrics,
verified-backup compaction, and saved-layout export without placement
recomputation. The authoritative commands, expected/observed matrices, package
tests, native GUI evidence, and final verdict are maintained in the external
`PPLD_V04_IMPLEMENTATION_20261016` bundle. This implementation session does not
constitute the independent acceptance audit.

Physical Finder drag/drop and physical mouse row reorder remain explicit native
pre-release gates unless the external closeout records actual native interaction.

# v0.2 viewer qualification

The authoritative v0.2 result and visual evidence are maintained in the external
PPLD_V02_VIEWER_QUALIFICATION_20261015 bundle. The v0.2 scope adds circular wells,
P1/P2 markers, deterministic source-scoped target colors, target portion
outlines, source selection dimming, paired-well hover and complete hover/click
summaries. Placement, parsing, naming and export contracts remain unchanged.

The following text records the inherited v0.1 qualification boundary.

PROBE_PLATE_LAYOUT_V01_PARTIAL_WITH_BLOCKERS

Core implementation, GUI/controller, all eight placement modes, SPD naming
parity, export semantic verification and wheel/sdist installation are tested.
The test suite contains 31 methods, 72 count/mode combinations and 128 actual
SPD formatter oracle cases. Actual SPD-produced native FASTA and an interleaved
multi-target synthetic fixture were exercised in the macOS cocoa GUI, with
verified CSV/TSV/XLSX output and independent naming/placement checks.

The installed native Mach-O launcher was observed opening the correct GUI.
Its Import button opened the macOS native multiselect file panel. Subsequent
accessibility interaction with the OS file-panel service stalled; completing
selection/import through that panel was not verified. Cross-application Finder
file drag and physical mouse row dragging are not claimed as accepted; file-URL
Qt drop events, distinct internal move MIME/model flow, selection preservation
and recomputation are covered by tests. Those native integration gates require
completion before COMPLETE_PENDING_INDEPENDENT_AUDIT.

Fresh app wheel and sdist installations used dedicated venvs with an existing
host PyQt6 dependency (system-site-packages); openpyxl and et_xmlfile were
installed offline from locally repacked existing distributions. No existing
environment was changed. Fully isolated online dependency provisioning could
not be demonstrated because package-index DNS/network access was unavailable.
The app is independently packaged and does not import SPD. The generated .app
is an unsigned native launcher referencing the dedicated Python environment,
not a standalone or notarized redistributable binary.

The initial SPD baseline is 5fc16e46 / 6cfbd4bf. During qualification that
reference checkout advanced independently to 6f7b2dc1 / 5c4ae88f. This task made
no writes/commits in SPD. Frozen naming source files and copied scientific
input bytes remain unchanged. Full before/after records and changed-path logs
are retained externally; whole-SPD-byte equality is not claimed.

The authoritative closeout bundle is the sibling
PPLD_V01_IMPLEMENTATION_20261015 directory. No release or RC4 acceptance claim.
