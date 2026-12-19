# Split Probe Designer Troubleshooting

## Source archive or environment setup fails

Verify the v2.0.0 source-archive SHA-256 against the matching Release manifest entry. Confirm that
Conda and network access are available, then run `conda env create -f environment.yml` from the
extracted source directory. Do not use `--no-deps` or continue after a solver error.

## Conda is not found

Confirm that the intended Conda installation is on `PATH`:

```sh
command -v conda
conda --version
```

## Application does not open

Activate the intended environment and start SPD from the extracted source directory:

```sh
conda activate split-probe-designer
python3 scripts/launch_app.py
```

Record any terminal error. Confirm that PyQt5 imports from the same environment.

## External tools are not ready

In SPD, open **Assets / Settings → External Tools / Environment**, click **Test All**, and inspect
each status and executable path. Save only after the required tools are usable. RNAstructure is
optional and must be installed separately.

For RNAstructure, **Test All** proves only that configured files exist. Independently run `Fold --version`, `efn2 --version`, and `bifold --version`; SPD accepts version 6.6 only. Confirm `DATAPATH` or the sibling `data_tables` directory contains the required DNA tables. Finder launches may not inherit a Terminal `DATAPATH`. See [Adaptor and RNAstructure setup](ADAPTOR_AND_RNASTRUCTURE_SETUP.md).

## Adaptor pair is refused at run start

Imported records start as Kind **Other**. Set the 5′ and 3′ roles manually with **Apply Kind** or **Save Selected**. A 5′ adaptor must end in exactly two lowercase DNA bases, and a 3′ adaptor must begin with exactly two lowercase DNA bases. Registration can retain incompatible spacer placement; run start performs the stricter check.

## Genome resource cannot be selected

Register the genome FASTA under **2. Genome Assets**, build both the Bowtie2 index and BLAST database, and enable the resource. Confirm that all files describe the same reference.

## Headless command is missing

Activate the SPD environment and install the supplied v2.0.0 wheel if necessary. Confirm that the
command belongs to that environment with `command -v split-probe-headless`. Do not use an
unidentified installation for research design.

## Headless batch fails

Run `split-probe-headless design --help`, verify all absolute paths in `spd_config.json`, and use a new output directory. Put every FASTA file after a single `--fasta`; repeated occurrences keep only the final group. Exit 13 means setup was refused. Exit 15 means one or more records failed, but later records may still have run. Inspect stderr, `batch_summary.json`, and each per-record worker log. Increase `--timeout` if a valid record exceeds the default 600 seconds.

## PPLD import is refused

Every probe pair must have exactly one P1 and one P2 record. P2-first and same-gene interleave are supported; arm interleave across different genes is refused. Sequences must contain nonempty A/C/G/T text and headers must carry the required identity fields.

## PPLD export is refused

Choose a new output directory. PPLD never overwrites an existing export. Resolve empty or duplicate output names. Use XLSX when explicit spreadsheet string typing is important.

## PPLD history is unavailable

Quit all PPLD instances before handling the history database. Do not copy an open SQLite database without its WAL/SHM state. Use **Backup history...** and **Storage Management...**. The default database is `~/Library/Application Support/Probe Plate Layout Designer/history.sqlite3`; `PPLD_HISTORY_DB` may select another absolute path for advanced isolated use.

## Reporting a problem

Include the exact application version, operating system and architecture, Conda environment,
relevant tool versions, command and exit code, stderr, and a minimal non-sensitive input. Do not
attach private genomes, probe sequences, or user databases unless you intend to share them.
