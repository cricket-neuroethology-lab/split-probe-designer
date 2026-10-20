# Reuse and provenance

Read-only SPD reference HEAD 5fc16e46b090b7b9b6d2279c4507253d19166194,
TREE 6cfbd4bf8b816ad6899b6eca8c886c6970c30944.

naming.py derives the six optional field ordering and R5 percent escaping from
src/split_probe_designer/application/native_export.py and
jobs/annotation_integrity.py. It operates on available imported metadata, not
scientific run rows. Missing fields are omitted rather than reconstructed.
The shared independent function is used by every new-app naming path; SPD
itself was not changed to import this module. Actual adoption by SPD remains a
separate future compatibility change.

exporting._canonical_xlsx adapts idt_workbook's canonical OOXML timestamps/ZIP
mechanism. Geometry follows the audited vertical formula and the owner's
horizontal contract; existing rank sorting, ASCII renaming and uppercase
normalization are intentionally excluded to satisfy the explicit new contract.

Historical SPD MIT license is retained in THIRD_PARTY_SPD_LICENSE.txt. New
package contains no SPD database, provenance publication or production runtime
imports. Generic exports use Plate, Well, Name, Sequence.
