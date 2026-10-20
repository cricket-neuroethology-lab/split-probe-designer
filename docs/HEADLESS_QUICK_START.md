# Headless Quick Start

Use `split-probe-headless` to run one or more FASTA files after configuring and testing tools, a genome resource, and an adaptor pair in the SPD GUI.

## Locate the command

The macOS unified installer creates:

```text
~/Applications/Split Probe Designer 2.1.0/bin/split-probe-headless
```

Manual wheel installations expose the same command in that Python environment. The macOS application bundle itself is not a shell command.

## Export a verified configuration

In SPD Run Setup, select the Genome Resource and Adaptor Pair and review **Design Parameters...**. Choose **CLI Batch Design → Export Settings...** and save `spd_config.json`. The JSON contains settings and absolute resource paths; update paths when moving it to another computer. It does not embed external tools, references, indexes, or adaptor databases.

You can create a template with:

```sh
split-probe-headless init --output spd_config.json
```

Complete all required fields before using a template.

## Run a batch

```sh
split-probe-headless design \
  --config spd_config.json \
  --fasta target_a.fa target_b.fa \
  --output results \
  --timeout 600
```

`--fasta` accepts one or more FASTA files; each may contain multiple records. Records run sequentially. `--timeout` is per record and defaults to 600 seconds. Use `--debug` only when diagnostic output is needed. The output directory must not already contain conflicting results.

## Read the output

The command writes per-record result directories and `batch_summary.json` using schema `SPD_BATCH_SUMMARY_V1`. Each summary record contains:

- `input_fasta`
- `record_identifier`
- `execution_identity`
- `status`
- `final_selected_probe_pairs`
- `output_location`
- `error_message`

Exit 0 means the batch completed without record failures. Exit 13 means the configuration or batch setup was refused. Exit 15 means at least one record failed. For every nonzero result, inspect stderr and `batch_summary.json` before using any partial output.

## Reproduce a design

Retain the input FASTA, `spd_config.json`, tool and reference versions, resource files and indexes, output tree, and summary. Re-run into a new output directory. Headless results are not automatically registered in the GUI SQLite history.

## Limitations

Headless operation uses the same design implementation and scientific settings as the GUI, but it does not provide GUI setup dialogs or a stable public Python API. Configure and verify genome assets as described in [User Manual Chapter 3](USER_MANUAL.md#chapter-3-initial-setup). External tools and reference files must remain available at the configured paths.
