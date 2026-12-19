# Troubleshooting

## The application does not launch

Run `bash scripts/ensure_runtime_environment.sh` from the verified source tree.
If the source tree moved, reinstall the thin launcher. Review the launcher log
without uploading private paths or sequences to a public issue.

## FASTA is refused

Use UTF-8 FASTA with a nonempty unique identifier for every record and only
supported nucleotide characters. PPLD additionally requires exactly one P1
and one P2 record for each pair identity and refuses malformed or incomplete
pairs.

## No genome is available in Run Setup

Register the intended genome FASTA, build both its Bowtie2 index and BLAST
database, enable the genome, and refresh. Do not mix indexes with a changed
FASTA.

## External-tool test fails

Confirm the Conda executable and environment name in **Assets / Settings**.
Use **Auto Detect**, **Test All**, then **Save**. RNAstructure is optional and
must be configured separately when selected.

## Too few probes are selected

Inspect sequence, Tm, specificity, and structure rejections. Short, very AT-
rich, very GC-rich, repetitive, or incompletely represented targets can yield
few candidates. SPD does not automatically weaken specificity filters.

## Export fails

Choose a writable new destination, keep adequate free space, and avoid an
existing owned export directory. A failed or partial export is not a verified
success. Reopen a verified saved result and use its supported re-export action.

## An update or uninstall is interrupted

Do not delete research directories. Re-run the verified installer; normal
uninstall touches launcher-owned files only. Confirm that saved histories and
SQLite databases remain readable before manually removing any environment.

## Reporting a problem

Include the product version, operating system, source commit, external-tool
versions, error text, and a minimal redistributable example. Never post private
genomes, unpublished probes, credentials, or personal filesystem paths.
