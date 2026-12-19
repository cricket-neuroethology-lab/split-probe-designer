# Companion application source

Probe Plate Layout Designer 0.4.0 is provided as a companion to Split Probe
Designer. The applications remain independent:

- SPD package and GUI: repository root, `split-probe-designer`
- PPLD package and GUI: `components/ppld`, `probe-plate-layout-designer`

SPD uses a PyQt5 environment, while PPLD uses a separate PyQt6 environment and
history store. No PPLD installer or combined binary distribution is included
in the SPD v2.0.0 release.
