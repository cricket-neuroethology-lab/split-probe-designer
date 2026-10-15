# GUI engine and Tm precision contract

Structure QC Engine remains selectable in ViennaRNA, RNAstructure and none modes. None disables only the inactive warning/rejection controls; it preserves their stored values. Selecting an active engine restores those controls. Engine admission and scientific behavior are unchanged.

Tm configuration uses Python binary64 floats and JSON numeric values. The GUI and the existing scientific-identity verifier accept finite values in the existing 0..120 C interval, ordered minimum <= preferred <= maximum. There is no decimal-place limit such as three or six decimals. The broader worker snapshot preflight has a -273.15 lower bound, but that does not expand the existing GUI/F5 qualification contract.

TmValueSpinBox displays repr(float) and parses float(text), preserving every supported unchanged binary64 value through load, Update, Apply, JSON serialization and reopening. Explicit text edits use the same binary64 contract; decimal strings with more precision than binary64 are interpreted as the nearest representable float rather than arbitrary-precision decimal numbers. Scientific thermodynamic calculations are unchanged. Arrow steps retain the original QDoubleSpinBox increment of 1.0 C and remain bounded by the existing GUI range.

Profile loading blocks the triplet guard: loading is not a user edit and must not clamp or normalize stored values. Invalid stored ordering and invalid/incomplete edits remain visible and are rejected before Apply/Update without overwriting the saved profile. New finite/range validation mirrors the existing GUI/F5 bounds. Invalid text is represented as NaN internally solely to reach explicit validation; it is never saved as a new effective request.

Native requalification includes both engine reversibility and a high-precision profile scientific run through native FASTA export. Source-byte qualification registry generation 17 identifies the repaired bytes; independent acceptance remains a separate task.
