# Split Probe Designer 2.0.0-rc3 — macOS prerelease

Split Probe Designer (SPD) designs paired target-binding DNA arms, screens returned genomic search evidence, scores candidates, selects nonoverlapping intervals, and evaluates full oligonucleotide structure. The rc3 scientific package contains 90 source files with digest `ab1f1242794ea3d6fb3c27630b6a9acf9364e9aa50bc126e1cb02df71936c929`.

## Supported release scope

Mac is the qualification target. The declared runtime is Python 3.11 with PyQt5. Python >=3.10 in package metadata expresses an installation requirement; Python 3.10 and Ubuntu are not qualified by this campaign. Portable Snapshot Tier B/C are deferred, remain fail-closed, and are not supported production workflows. Strict RN02, public verification APIs, receipts and historical compatibility remain required. No biological sensitivity, specificity or clinical performance is claimed.

## Start with the source GUI

Use the candidate source directory and an already configured `split-probe-designer` Conda environment. From the source root:

```sh
conda run -n split-probe-designer python scripts/launch_app.py
```

The launcher script explicitly adds this source tree and calls the GUI main function. A wheel provides the headless and Plate Export commands below, but no GUI console entry point. `python -m split_probe_designer.app` is not a GUI launch command.

On Apple Silicon, `scripts/install_macos_launcher.sh` prepares a native `.app` after auditing the existing runtime. The published rc3 application carries its own runtime source and can be moved without retaining the build checkout; it still uses the existing `split-probe-designer` Conda environment and external scientific tools. It is unsigned and not notarized. Source users can reproduce the relocatable form with `--bundle-source`. The default destination is `~/Applications/Split Probe Designer.app`.

## Scientific workflow

Register the genomic FASTA and build Bowtie2 and BLAST indexes. Import valid 5p/3p DNA adaptor assets, form an enabled pair, load target FASTA, choose resources and parameters, run design, inspect results, and export FASTA with Export Provenance. Preserve the effective run snapshot and tool/reference identities.

Current new-run arm defaults are 23–27 nt per side, gap2 nt, step1 nt. Left and right lengths are enumerated independently. Fixed lengths remain possible through equal bounds; no symmetric-only UI is provided. The manuscript full-set plan uses variable-length design only. Current Tm min/preferred/max are61.5/64.0/66.5 °C, distinct from retained legacy S1 values. Bowtie2 uses a longest combined tile and default `-k 2`, accepting at most one returned tile alignment; BLAST counts qualifying returned loci per arm. These heuristic searches do not prove exhaustive absence of off-targets.

The stored `primer3_penalty` is the sum of eight arm dimer/hairpin thermodynamic Tm terms, not Primer3's native penalty. The150.0 denominator scales its quality component rather than imposing a hard rejection cutoff. Selection rank follows the saved score/selection contract, not that field alone. Structure QC choices are ViennaRNA, RNAstructure or explicit none; full oligonucleotide structure rejection and reselection remain separate from arm scoring.

New adaptor capture checks enabled registry membership, distinct correctly sided assets, canonical DNA and exactly one terminal lowercase2-nt spacer on each side, plus typed snapshot and live-record agreement. P1/P2 use the selected adaptor sequences. Legacy captures retain A161 semantics. No adaptor family or biological suitability is qualified by registration alone. Genuine completed prior execution identifies A161. The owner additionally supplied S23, S45, S41, S73 and S72 sequences for new registered/native cases; native structural qualification for those sequences is still pending. Other positive synthetic unit fixtures remain explicitly synthetic. Additional genuine adaptor and current-candidate native science acceptance remain pending.

## Installed CLI

Install a verified candidate wheel in a private Python environment, then check identity before executing an identity-bound request:

```sh
split-probe-headless --identity
split-probe-headless --request /absolute/path/request.json --workspace /absolute/path/fresh-workspace --attempt-id unique-attempt --timeout 600
split-probe-headless --verify-status /absolute/path/fresh-workspace/complete_status.json
```

A request is a complete `SPD_HEADLESS_REQUEST_V1` snapshot binding source, selected resources, tools and hashes; it is not a FASTA path alone. Do not reuse the GEN29 digest for a changed candidate. Use a fresh owned workspace, inspect actual status and publicly verify the receipt. An exit code alone does not establish scientific completion.

## Plate Export

```sh
split-probe-plate-export probes.fasta --format csv --output FreshPlate --dry-run
split-probe-plate-export probes.fasta --format csv --output FreshPlate
split-probe-plate-export probes.fasta --format xlsx --output FreshWorkbook
split-probe-plate-export --verify /absolute/path/FreshPlate.provenance.json
```

CSV/TSV write `<output>_Plate_NN.<format>`, XLSX writes `<output>.xlsx`, and all formats produce `<output>_manifest.csv` (Export Manifest) with `<output>.provenance.json` (Export Provenance). XLSX needs openpyxl>=3.1; CSV/TSV do not. Existing-output collisions and invalid source linkage are refused. Do not combine `--verify` with export input/output options or rewrite sidecars to bypass verification.

## Dependencies and limitations

The environment declares Bowtie2 2.5.5, primer3_core2.6.1, primer3-py2.3.0, Python3.11 and PyQt5.15; actual executed versions must be recorded. BLAST+ is required. The strict structure contract requires RNAfold2.7.2 or Fold/efn2 6.6 with matching RNAstructure tables; RNAstructure is optional and separately provisioned. See `environment.yml`, `pyproject.toml` and the final dependency manifest. Package installation does not provide every external scientific executable. This repository is distributed under its `LICENSE`.

Native source/installed scientific canaries, full GUI design/export/history reopening, fresh launcher installation and independent Claude follow-up are acceptance gates, not results established by this README. Historical preservation `FAIL_INHERITED`, the original strict comparison FAIL and39 incomplete historical scopes remain disclosed separately. The owner approved only the specifically evidenced RNAstructure375-table /10path /5derived-key environmental comparison policy; it is not a general normalization waiver.

Editable manuals and scientific Methods accompany the prerelease. This rc3 distribution is a prerelease and does not authorize a stable release or manuscript production.

## Fixed chemistry display and legacy-profile handling

Chemistry is visible read-only in Design Parameters; custom chemistry editing is unsupported. Standard Primer3 values remain50mM monovalent salt,1.5mM divalent salt,0.6mM dNTP,50nM DNA and method enums1/1. GUI-only missing-field normalization records `primer3.chemistry_origin` inside the existing effective snapshot and does not write an old profile until explicit Apply/Save. Explicit custom/malformed values are preserved and block Apply/Run instead of silently resetting. The Strict CLI/scientific contracts are unchanged. Other saved settings still take precedence (N05); GUI tests require clean/isolated application state (N07). This is a new implementation candidate whose actual qualification and independent review must be read from its campaign reports; prior release acceptance is not inherited.
