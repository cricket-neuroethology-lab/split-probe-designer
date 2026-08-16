# P323R -- Native macOS Launcher Architecture Correction

Status: implemented. This document records the P323R-0 baseline
architecture audit and the root-cause determination that motivated
replacing the P323 shell-script `CFBundleExecutable` with a native
Mach-O launcher stub (`launcher/macos/native_launcher.c`).

## 1. Problem

The P323 `.app` bundle used
`scripts/launch_split_probe_designer.sh` directly as
`Contents/MacOS/<CFBundleExecutable>`. On real-device testing (Apple
Silicon), launching the bundle via Finder/`open` risked a Rosetta 2
install prompt: LaunchServices determines a bundle's supported
architectures by inspecting the Mach-O load commands of
`CFBundleExecutable`. A `#!/bin/bash` shell script has no Mach-O load
commands at all, so LaunchServices cannot positively identify it as
arm64-only and can fall back to offering Rosetta.

## 2. Baseline architecture audit (host + real runtime dependencies)

Audited directly against the live, unmodified `split-probe-designer`
conda environment (`/opt/anaconda3/envs/split-probe-designer`) -- no
env recreation, no rebuild:

| Component | Path | `file` result |
|---|---|---|
| Host | -- | `uname -m` = `arm64` |
| conda env Python | `bin/python` | Mach-O 64-bit executable **arm64** |
| Bowtie2 wrapper | `bin/bowtie2` | Perl script (dispatches to native binaries below) |
| Bowtie2 native binaries | `bin/bowtie2-align-s`, `bin/bowtie2-align-l`, `bin/bowtie2-build-s` | Mach-O 64-bit executable **arm64** |
| BLAST | `bin/blastn` | Mach-O 64-bit executable **arm64** |
| Primer3 | `bin/primer3_core` | Mach-O 64-bit executable **arm64** |
| RNAfold | `bin/RNAfold` | Mach-O 64-bit executable **arm64** |

`conda run -n split-probe-designer python -c "import platform;
print(platform.machine())"` -> `arm64`.

**Conclusion: every real runtime dependency the app actually
executes is already native arm64.** Nothing in the conda environment
needed to change. The only non-native-identifiable executable in the
entire launch chain was the shell script sitting directly at
`CFBundleExecutable`, which is therefore isolated as the sole
plausible cause of a Rosetta prompt.

## 3. Fix: native Mach-O launcher stub

`launcher/macos/native_launcher.c` is a minimal C program, compiled at
install time with `clang -arch arm64` (see
`scripts/install_macos_launcher.sh`), installed as
`Contents/MacOS/split-probe-designer`. Its only job is to resolve its
own bundle location and `execv()` `/bin/bash` on the bundled copy of
`scripts/launch_split_probe_designer.sh` at
`Contents/Resources/launch_split_probe_designer.sh`. All real launcher
logic (conda discovery, environment audit, `conda run`, application
launch, logging) remains solely in that shell script -- it is not
duplicated in the native stub. Because `execv()` replaces the process
image, the shell script's exit code becomes the native launcher's exit
code with no extra handling required.

This gives LaunchServices a real Mach-O binary with explicit arm64
load commands to inspect, while leaving 100% of the existing,
already-tested shell-launcher behavior unchanged.

## 4. Explicitly out of scope for P323R

- Code signing / notarization. The bundle remains unsigned; Gatekeeper
  may still reject it (`spctl -a -vvv` -> "no usable signature"). That
  is a separate failure mode from the Rosetta/architecture issue this
  document addresses, and is deferred to a future ticket.
- x86_64 / Universal 2 builds, or any Rosetta-installation workaround.
  This release only supports arm64 hosts; `scripts/install_macos_launcher.sh`
  explicitly checks `uname -m` and stops with "Intel macOS is not
  validated by this release." rather than building for or coaxing
  Rosetta onto an Intel host.
