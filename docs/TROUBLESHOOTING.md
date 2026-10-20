# Split Probe Designer 2.1.0 Troubleshooting

## Installer does not start

Verify the ZIP checksum, extract the archive fully, and open **Install Split Probe Designer.command** from Finder. If macOS blocks the downloaded file, use the normal Finder or System Settings approval for that file only. Do not disable Gatekeeper.

## Conda is not found

The installer searches `PATH`, `/opt/anaconda3`, `/opt/miniconda3`, `~/anaconda3`, and `~/miniconda3`. For another location, use Terminal:

```sh
python3 installer/install.py install \
  --conda /absolute/path/to/conda \
  --prefix "$HOME/Applications/Split Probe Designer 2.1.0"
```

## Destination exists or installation stopped

The installer does not overwrite an existing destination. Preserve the directory and log. Use a new empty prefix:

```sh
SPD_INSTALL_PREFIX="$HOME/Applications/Split Probe Designer 2.1.0 retry 2" \
  "/path/to/Install Split Probe Designer.command"
```

An installation containing `PARTIAL_FAILED` is incomplete. Do not launch from it or delete it until you have retained the diagnostic log.

## Application does not open

Open the application from `<prefix>/Applications` and do not move it away from the installed directory. Check that `<prefix>/READY` exists. The applications depend on their adjacent managed environments and launch metadata.

## External tools are not ready

In SPD, open **Assets / Settings → External Tools / Environment**, click **Test All**, and inspect each status and executable path. Save only after the required tools are usable. RNAstructure is optional and not bundled. If a Conda installation moved, reinstall into a new prefix instead of editing installer-managed launch files.

For RNAstructure, **Test All** proves only that configured files exist. Independently run `Fold --version`, `efn2 --version`, and `bifold --version`; SPD accepts version 6.6 only. Confirm `DATAPATH` or the sibling `data_tables` directory contains the required DNA tables. Finder launches may not inherit a Terminal `DATAPATH`. See [Adaptor and RNAstructure setup](ADAPTOR_AND_RNASTRUCTURE_SETUP.md).

## Adaptor pair is refused at run start

Imported records start as Kind **Other**. Set the 5′ and 3′ roles manually with **Apply Kind** or **Save Selected**. A 5′ adaptor must end in exactly two lowercase DNA bases, and a 3′ adaptor must begin with exactly two lowercase DNA bases. Registration can retain incompatible spacer placement; run start performs the stricter check.

## Genome resource cannot be selected

Register the genome FASTA under **2. Genome Assets**, build both the Bowtie2 index and BLAST database, and enable the resource. Confirm that all files describe the same reference.

## Headless command is missing

The installer puts it at `<prefix>/bin/split-probe-headless`. Call it by full path or add `<prefix>/bin` to `PATH`. If `--identity` says the installed build is not verified, reinstall from the official v2.1.0 release and do not use the affected installation for design.

## Headless batch fails

Run `split-probe-headless design --help`, verify all absolute paths in `spd_config.json`, and use a new output directory. Put every FASTA file after a single `--fasta`; repeated occurrences keep only the final group. Exit 13 means setup was refused. Exit 15 means one or more records failed, but later records may still have run. Inspect stderr, `batch_summary.json`, and each per-record worker log. Increase `--timeout` if a valid record exceeds the default 600 seconds.

## PPLD import is refused

Every probe pair must have exactly one P1 and one P2 record. P2-first and same-gene interleave are supported; arm interleave across different genes is refused. Sequences must contain nonempty A/C/G/T text and headers must carry the required identity fields.

## PPLD export is refused

Choose a new output directory. PPLD never overwrites an existing export. Resolve empty or duplicate output names. Use XLSX when explicit spreadsheet string typing is important.

## PPLD history is unavailable

Quit all PPLD instances before handling the history database. Do not copy an open SQLite database without its WAL/SHM state. Use **Backup history...** and **Storage Management...**. The default database is `~/Library/Application Support/Probe Plate Layout Designer/history.sqlite3`; `PPLD_HISTORY_DB` may select another absolute path for advanced isolated use.

## Reporting a problem

Include the exact application version, macOS version and architecture, install prefix, Conda path, relevant tool versions, command and exit code, stderr, and a minimal non-sensitive input. Do not attach private genomes, probe sequences, or user databases unless you intend to share them.
