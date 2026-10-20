# Headless Example Validation

## Scope

Focused validation only; no broad scientific benchmark was repeated. Scientific source is byte-identical to qualified RC4.

## Results

| Check | Result | Evidence |
|---|---|---|
| v2.1.0 wheel command discovery | PASS | wheel entry points contain `split-probe-headless`; the retired standalone plate-export entry point is absent |
| v2.1.0 help | PASS | exit 0; documented options match parser |
| RC4 installed identity | PASS | digest `a8482d85...6598`, generation 38 |
| Configuration loading | PASS | validated `SPD_HEADLESS_REQUEST_V1` accepted |
| Small FASTA input | PASS | 279-nt single canonical-DNA record converted to one target |
| Native headless E2E | PASS on RC4 | `COMPLETE_VERIFIED`, four selected pairs, exit 0 |
| Output integrity | PASS | `--verify-status` emitted `verified_receipt`, exit 0 |
| Invalid request | PASS | invalid schema emitted `BLOCKED/INVALID_REQUEST_SCHEMA`, exit 13 |
| Focused tests | PASS | 17 passed |
| v2.1.0 scientific admission | PASS | source digest `96a8e36d...b0b6c7`, `SOURCE_VERIFIED`, registry generation 43 |

The first sandboxed native attempt was blocked because macOS process-ownership checking could not invoke `/bin/ps` inside the sandbox. The authorized native rerun succeeded. This was an execution-environment boundary, not a product retry after a scientific failure.

Outputs and logs are under `evidence/headless/demo/`. General documentation contains no machine-specific reference paths; the complete audit request is retained only as evidence.
