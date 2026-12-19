# Companion application source

Probe Plate Layout Designer 0.4.0 is provided as a companion to Split Probe
Designer. The applications remain independent:

- SPD package and GUI: repository root, `split-probe-designer`
- PPLD package and GUI: `components/ppld`, `probe-plate-layout-designer`

SPD and PPLD use PyQt6 environments while retaining independent application
identities, dependency definitions, and history stores. No PPLD installer or
combined binary distribution is included in the SPD v2.1.0 source
distribution.
