# XLSX determinism contract

Plate Export XLSX exports are byte-deterministic for identical ordered well assignments
when produced by the same supported application/runtime. Sheet order, cells,
types, formulas, styles, relationships and package member order remain ordinary
OOXML content. The writer normalizes only two volatile package properties:

- `docProps/core.xml` creation and modification timestamps;
- ZIP member timestamps.

The canonical timestamp is `1980-01-01T00:00:00Z`, the earliest date representable
by the ZIP format. Each generated artifact still has its own SHA256 identity;
checksum verification must reject modified, truncated, deleted or mismatched
artifacts. Byte determinism does not replace per-artifact integrity validation.
