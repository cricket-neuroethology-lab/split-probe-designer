# Adaptor and RNAstructure Setup

## Registering an adaptor pair

Adaptor FASTA import preserves letter case, but every imported record initially has Kind **Other**. SPD does not reliably infer the role from the header or sequence. After import:

1. Open **Assets / Settings → 3. Sequence Assets / Adaptor Pairs**.
2. Select the 5′ record, choose Kind / Role **5' adaptor**, and click **Apply Kind**. **Save Selected** also saves the selected record after its Kind has been set.
3. Select the 3′ record, choose Kind / Role **3' adaptor**, and click **Apply Kind** or **Save Selected**.
4. Review the **Validation** column.
5. Create the pair from one distinct 5′ asset and one distinct 3′ asset, save it, and enable it.

Do not rely on **Auto Guess**. Registration-time validation checks sequence syntax and a lowercase spacer block, but it does not fully enforce the side-specific terminal position. The final run-start check does.

### Spacer contract

- Use DNA bases A, C, G, and T only.
- The spacer is exactly two lowercase bases. Any two DNA bases are accepted.
- In a 5′ adaptor, the lowercase block is the final two bases.
- In a 3′ adaptor, the lowercase block is the first two bases.
- Uppercase spacer bases, a one- or three-base spacer, two lowercase blocks, an interior spacer, or a spacer on the wrong end is refused when the run captures the adaptor pair.

These synthetic records demonstrate format only. They are not experimentally validated reagents and are deliberately different in sequence and length from the product examples:

```fasta
>synthetic_format_demo_5p
TACGCTAGCATGCaa
>synthetic_format_demo_3p
aaCGATTCGAGTACCGTA
```

The native design FASTA contains the complete oligo sequence and retains the spacer nucleotides, but writes sequence lines in uppercase. Lowercase is a registration/display convention used to identify the spacer.

An invalid asset can still be present in the registry or selected while making a pair. A green registration status alone does not prove that a pair can start a run; verify terminal placement yourself and run a small non-production check before experimental use.

## RNAstructure 6.6

RNAstructure is optional, is not bundled with SPD, and is installed separately from the SPD and PPLD Conda environments. SPD v2.1.0 accepts RNAstructure **6.6 only**.

SPD uses:

- `Fold` and `efn2` for single-oligonucleotide structure evaluation;
- `bifold` and `efn2` when pairwise evaluation is used;
- the DNA thermodynamic parameter tables in `data_tables`.

The required table inventory includes `dna.specification.dat`, `dna.stack.dg`, `dna.loop.dg`, and `dna.miscloop.dg`. SPD records the complete parameter-table inventory for a run.

### Obtain the official 6.6 distribution

Use the [Mathews Lab RNAstructure download page](https://rna.urmc.rochester.edu/RNAstructureDownload.html) and confirm that the page identifies version 6.6 before downloading. The project supplies official text-interface archives for macOS and Linux and an official Linux/macOS source archive. Checksums are linked from the same page.

This SPD release does not use or recommend Conda/Bioconda to install RNAstructure.

### macOS on Apple Silicon

The official macOS text-interface archive inspected for this release contained Intel `x86_64` executables and was not used for native Apple Silicon validation. A native `arm64` build from the official 6.6 source archive was exercised successfully.

The official build documentation requires a current C++ compiler and gives this Unix/macOS/Linux build command from the extracted RNAstructure source directory:

```sh
make all
```

It places the command-line programs in `RNAstructure/exe` and the supplied parameter tables in `RNAstructure/data_tables`. The exact source-build process depends on the local compiler and was not rebuilt as part of the documentation update; consult the [official build instructions](https://rna.urmc.rochester.edu/Text/Building.html) and [build requirements](https://rna.urmc.rochester.edu/Overview/Building_Requirements.html).

Verify the actual native files before configuring SPD:

```sh
RNASTRUCTURE_HOME="/absolute/path/to/RNAstructure"
file "$RNASTRUCTURE_HOME/exe/Fold" "$RNASTRUCTURE_HOME/exe/efn2" "$RNASTRUCTURE_HOME/exe/bifold"
"$RNASTRUCTURE_HOME/exe/Fold" --version
"$RNASTRUCTURE_HOME/exe/efn2" --version
"$RNASTRUCTURE_HOME/exe/bifold" --version
test -f "$RNASTRUCTURE_HOME/data_tables/dna.specification.dat"
test -f "$RNASTRUCTURE_HOME/data_tables/dna.stack.dg"
test -f "$RNASTRUCTURE_HOME/data_tables/dna.loop.dg"
test -f "$RNASTRUCTURE_HOME/data_tables/dna.miscloop.dg"
```

All three commands must identify version 6.6. In SPD, open **Assets / Settings → External Tools / Environment**. In the **RNAstructure** block, keep **Install Mode** set to **External Tool Paths**, set **Executable Directory** to the absolute `RNAstructure/exe` directory, confirm the **Fold**, **efn2**, and **bifold** rows, click **Test All**, and click **Save**. Then choose **Run Setup → Design Parameters... → Structure QC → Engine → RNAstructure**.

For this source-style layout, SPD's fallback searches for `data_tables` beside `exe`. This makes the parameter tables available even when Finder does not inherit a Terminal environment. Do not move `exe` away from its sibling `data_tables` directory.

### Ubuntu

Ubuntu native execution was not tested for SPD v2.1.0. The official project supplies a Linux 64-bit text-interface archive and instructions to extract it; the programs are under `RNAstructure/exe`. Download from the official 6.6 page, verify the published checksum, extract it into a user-owned tool directory, and verify `Fold`, `efn2`, `bifold`, and the four DNA tables as shown above.

If the archive layout keeps `exe` and `data_tables` as siblings, SPD can use its fallback. Otherwise export the actual parameter directory in the same interactive shell or job script that launches the CLI:

```sh
export DATAPATH="/absolute/path/to/RNAstructure/data_tables"
export PATH="/absolute/path/to/RNAstructure/exe:$PATH"
Fold --version
efn2 --version
bifold --version
```

Do not depend on `.bashrc` or another startup file in a noninteractive scheduler job. Set `DATAPATH` inside the job, or keep the verified sibling-directory layout.

### What Test All proves

For RNAstructure, **Test All** checks that the configured paths exist as files. It does not run the commands, enforce version 6.6, check executable permission, or validate `DATAPATH` and the DNA tables. Those checks occur when a design reaches structure evaluation.

Before a real run, perform the version and table checks above. A missing executable, wrong version, invalid `DATAPATH`, missing DNA table, timeout, or changed tool/table bytes is a fatal structure-evaluation error. ViennaRNA and RNAstructure use different thermodynamic models; do not compare their scores as though they were interchangeable.

An explicitly set but invalid `DATAPATH` is refused and does not fall back to another directory. `/usr/bin/Fold` on macOS is the system text-folding utility and is rejected because it is not RNAstructure.
