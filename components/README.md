# Bundled companion application

Split Probe Designer v2.1.0 is released with Probe Plate Layout Designer 0.4.0. The applications remain independent:

- SPD package and GUI: repository root, `split-probe-designer`
- PPLD package and GUI: `components/ppld`, `probe-plate-layout-designer`

Release builds produce separate wheel/sdist artifacts and separate macOS `.app` bundles, then place both applications in one macOS ZIP. This preserves the approved Qt5 SPD and Qt6 PPLD environments, icons, workflows, layout algorithms, and history stores.
