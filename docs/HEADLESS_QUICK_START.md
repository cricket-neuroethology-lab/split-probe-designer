# Headless Quick Start

## 1. Install and check the commands

Install the verified wheel or sdist in the prepared environment:

```sh
split-probe-headless --help
split-probe-headless init --help
split-probe-headless design --help
split-probe-headless --identity
```

Identity must succeed before scientific execution. The Finder `.app` does not install shell commands.

## 2. Export or initialize a configuration

The preferred path is **Run Setup → Run Configuration → CLI Batch Design → Export Settings...** in the GUI. It writes the current effective design parameters, selected adaptor sequences, reference/index paths, and external-tool paths.

To start from approved portable defaults:

```sh
split-probe-headless init --output spd_config.json
```

Open the JSON and complete every blank resource, adaptor, and tool field. The CLI reports missing fields before creating outputs. The configuration is user-editable; generated run IDs, hashes, timestamps, and provenance are added later by SPD.

## 3. Run FASTA input

Single file:

```sh
split-probe-headless design --config spd_config.json   --fasta targets.fa --output results/
```

Multiple files, including multi-record FASTA:

```sh
split-probe-headless design --config spd_config.json   --fasta gene1.fa gene2.fa gene3.fa --output results/
```

Inputs run sequentially in the supplied file order and FASTA record order. SPD preserves each original header and sequence, creates a unique execution identity, separates every record's results, sanitizes output names, and refuses an existing output root.

## 4. Read results

Open `results/batch_summary.json`. Each row reports:

- input FASTA;
- original record identifier;
- execution identity;
- status;
- final selected probe-pair count;
- output location;
- error message.

Completed results remain available if another record fails, and the command returns nonzero. A shared configuration error stops before scientific jobs begin. Use a new output directory for a rerun. Headless results are written to files and are not automatically registered in SPD's SQLite Saved Results history.

Inside successful record directories, review `native.fa`, its sidecars, Plate CSV, Export Manifest, Export Provenance, status files, and worker log together.

## 5. Move a configuration between systems

The schema and scientific settings are shared across macOS and Ubuntu. Update absolute paths for the asset database, genome FASTA, Bowtie2 index, BLAST database, and executables on the destination system. Do not edit hashes in an internal request; the `design` command calculates them from the configured files and passes the result through the existing integrity validator.

External reference files and scientific executables are not bundled. Prepare them with the approved resource workflow. No stable Python API, parallel scheduler, automatic genome download, or automatic index construction is provided.
