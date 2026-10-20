# Split Probe Designer 2.1.0 Troubleshooting

## External tools are not detected

Confirm the selected mode, click **Auto Detect**, inspect the Tool/Version/Status/Executable Path table, and run **Test All**. A detected path can still be unusable if the executable version or its data files are wrong.

## Conda environment is not found

Check **Conda Executable** and **Conda Environment Name**. Select the installation that actually contains the intended environment. Avoid machine-specific paths copied from another computer.

## Executable paths are incorrect

Switch to **External Tool Paths**, select the actual binaries, run **Test All**, and click **Save** only after successful checks. Retest whenever tools are upgraded or moved.

## Settings are not restored

Confirm you used **Save**, the application has a writable user-data location, and you launched under the same user/profile. Scientific tool profiles are separate from presentation settings such as table column widths.

## FASTA import fails

Use UTF-8 plain text with a `>` header and DNA sequence records. Remove malformed or empty records. For PPLD, every candidate must have exactly one P1 and one P2, and arms from different genes must not be interleaved.

## No valid probe pairs

Inspect the run log and design summary. Confirm target length, arm/Tm/GC bounds, reference indexes, specificity evidence, structure tool, and adaptor selection. Zero results can be a valid outcome under the active constraints.

## Analysis runs for a long time

Large targets and external searches can take time. Check progress and external-tool activity. Use **Stop Run** or **Stop Batch** when necessary, and distinguish cancelled work from completed results.

## Export fails

Choose a new destination, check directory permissions and free space, and keep provenance/manifest sidecars with the main output. Existing-output collisions are intentionally refused. Do not edit sidecars to bypass verification.

## PPLD validation or layout fails

Check complete P1/P2 pairs, header identity, record ordering, and allocation settings. PPLD preserves FASTA order and does not provide manual well placement. A layout needing more than 48 pairs automatically spans multiple 96-well plates.

## The application does not launch

On macOS, confirm Apple Silicon compatibility, artifact hash, the selected Conda environment, and normal Gatekeeper approval for the ad-hoc signed, non-notarized app. On Linux, confirm a graphical display and Qt dependencies. Launch from a terminal to retain error text. Do not disable operating-system security controls.
## Headless command is not found

Install the wheel or sdist into the active environment and confirm its `bin` directory is on `PATH`. The macOS `.app` does not add `split-probe-headless` to the shell.

## Headless run is blocked

Run `split-probe-headless --identity` first. A qualified package emits identity JSON and exits 0. The current candidate emits `blocked_identity` and exits 13 when qualification is absent; `SOURCE_MISMATCH` or `SOURCE_UNKNOWN` means the installed package is not admitted for scientific execution. Other common causes are a stale package digest, changed asset database, missing or changed reference/index files, changed tool binaries, invalid DNA, a reused workspace, or an unsupported settings override. Do not edit hashes to bypass the check; provision a new validated request snapshot.

## Headless timeout, cancellation, or incomplete export

Inspect the final JSON event and `worker_stdout.log`. Exit 11 is a deferred timeout, 12 is cancellation, and 14 means scientific work completed but export did not. Use a new workspace for a rerun. Verify only a `COMPLETE_VERIFIED` or `COMPLETE_ZERO` receipt with `--verify-status`.


## Configuration export or `init` is incomplete

An exported configuration from **CLI Batch Design → Export Settings...** must have a selected Adaptor Pair, ready Genome Resource, resolved indexes, and required external tools. The `init` template intentionally leaves machine-specific paths and adaptor sequences blank. Complete the named fields; do not invent hashes or internal request fields.

## A batch stops before the first record

The shared configuration or an input path failed validation. Correct the reported JSON type, design mode, adaptor sequence, resource path, or executable path. SPD creates no output directory when shared preflight fails.

## One batch record fails

Review `batch_summary.json` and that record's worker log. Safe later records continue, completed outputs remain intact, and the overall exit status is nonzero. Use a new output directory after correcting the input because existing batch roots are collision-protected.
