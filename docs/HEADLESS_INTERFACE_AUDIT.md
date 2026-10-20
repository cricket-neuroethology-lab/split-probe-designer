# Headless Interface Audit

## Public interfaces

The qualified RC4 wheel declares two supported command-line entry points:

| Command | Status | Purpose |
|---|---|---|
| `split-probe-headless` | Public, supported | Identity-bound noninteractive probe design, verified result export, and completion-receipt verification |
| `split-probe-plate-export` | Public, supported | Convert one or more compatible SPD FASTA exports into vendor-neutral Plate CSV/TSV/XLSX and verify Export Provenance |

The v2.1.0 wheel retains both commands and adds the GUI entry point separately. The headless command now also provides `init --output` for the shared template and `design --config --fasta --output` for one or more FASTA files. The `.app` bundle is a Finder launcher and does not expose these commands in the user's shell; install the wheel for command-line use.

## Python API status

No stable public Python API is declared. The package is a namespace package without a public export surface or API-version contract. Modules such as `split_probe_designer.headless`, `application.*`, `jobs.*`, `provenance`, database helpers, and export implementation modules are internal. Examples use installed console commands, not imports.

The historical `split_probe_designer.export.idt_plate` module path and IDT schema/file aliases are compatibility-only internals. The public name is Plate Export through `split-probe-plate-export`.

## User configuration and compatibility contract

`SPD_USER_CONFIG_V1` is the supported user-editable bridge. It contains normalized existing design settings plus selected adaptor, asset database, genome/index, and tool paths. It excludes targets, run IDs, timestamps, generated hashes, qualification identity, and provenance bookkeeping.

Public command forms are:

- `split-probe-headless init --output spd_config.json`
- `split-probe-headless design --config spd_config.json --fasta FILE [FILE ...] --output NEW_DIRECTORY`
- `split-probe-headless --identity`
- `split-probe-headless --verify-status complete_status.json`

The prior `--request REQUEST.json --workspace NEW_PATH --attempt-id ID` form remains supported. It uses the internal `SPD_HEADLESS_REQUEST_V1` compatibility contract. The new design command resolves paths and hashes, constructs that existing request, and invokes the same validator and engine.

## Input, output, batch, and exit behavior

One file, multiple files, and multiple records per file are supported sequentially. File and record order, original headers, and exact canonical-DNA sequences are preserved. Unique execution identities include a sequence number and sanitized file/record components, preventing collisions from duplicate basenames, duplicate identifiers, unsafe filename characters, and repeated batches. An existing output root is refused.

`batch_summary.json` records input FASTA, original identifier, execution identity, status, selected-pair count, output location, and error. A per-record failure is retained and safe later records continue; overall exit is 15. Shared preflight errors return 13 before output allocation. Successful batches return 0. Legacy execution retains exit codes 0, 10, 11, 12, 13, and 14; parser misuse exits 2.

The configuration template is valid JSON and contains current approved portable scientific defaults. Machine paths and adaptor sequences remain empty. GUI export is available before the first run and reads the same effective snapshot used by Run Design without mutating profiles, adaptors, tools, history, or defaults.

## External tools

Every required executable must be an absolute executable file whose SHA256 matches the request. All designs require Bowtie2, BLASTN, and `primer3_core`. ViennaRNA mode additionally requires `RNAfold`; RNAstructure mode requires `Fold` and `efn2`; explicit structure mode `none` adds no structure executable. Reference FASTA, all Bowtie2 index components, and all BLAST database components must be present and hashed in `reference_files`.

## Validation outcome

RC4 generation 38 was independently installed from its qualified wheel. Command identity and help passed. A 279-nt non-sensitive single-record FASTA was inserted into a validated request snapshot and completed natively with four selected pairs, `native.fa`, Plate CSV, Export Manifest, and verified provenance. Receipt verification exited 0; an invalid schema exited 13 with `BLOCKED/INVALID_REQUEST_SCHEMA`. Seventeen focused headless tests passed.

The bridge candidate exposes all documented entry points and help. Until its new source digest is admitted, `--identity` emits a structured `blocked_identity` event and exits 13. The bridge-generated request was field-identical to the qualified RC4 request for the verified example; running that generated request through the qualified RC4 engine completed with four selected pairs. The modified v2.1.0 candidate still requires source qualification before its own scientific execution.
