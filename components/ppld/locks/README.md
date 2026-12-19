# PPLD platform lock revision r1

These TSV files record the complete solver-selected Conda package identities,
SHA-256 checksums, license metadata, and dependency constraints for the PPLD
0.4.0 thin-installation profile.

Direct resolution inputs:

- Python 3.11.16;
- PyQt6 6.11.0;
- PyQt6-SIP 13.10.0;
- Qt6 main `>=6.11,<6.11.2`;
- openpyxl 3.1.5;
- libsqlite 3.53.4.

The original bundled-installer lock selected `qt6-main 6.11.2`, but the
selected PyQt6 build explicitly requires `qt6-main <6.11.2`. Revision r1 uses
the nearest compatible solver result, Qt 6.11.1, while preserving PyQt6,
Python, openpyxl, and SQLite identities. The package files listed here are not
part of the public installer or source archive; the thin installer retrieves
them from the recorded channel and verifies identity/checksum.

The macOS arm64 profile was constructed from an empty isolated package cache,
tested natively, and passed the PPLD regression suite. The Linux profile was
solved and downloaded from an empty isolated package cache using a glibc 2.35
virtual-package target. It still requires native qualification on
behavioris-ubuntu before an Ubuntu installer may be labeled qualified.
