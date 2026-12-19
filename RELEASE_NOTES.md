# Split Probe Designer v2.1.0

Split Probe Designer designs paired DNA probes for split-initiator HCR using
fixed or independently variable target-binding arm lengths, predicted Tm,
sequence-quality filters, genomic specificity screening, secondary-structure
evaluation, and weighted non-overlapping selection.

This distribution includes:

- the PyQt6 SPD desktop application and qualified JSON-request CLI;
- Probe Plate Layout Designer v0.4.0 as a separate companion application;
- source-based thin installers and environment definitions;
- English user, installation, CLI, scientific, troubleshooting, and example
  documentation.

The desktop interface provides persistent Light and Dark themes, a
three-stage research workflow, responsive result workspaces, and collapsible
configuration cards. Interface theme changes do not rerun scientific work or
alter publication exports.

Apple Silicon macOS 14 or newer is the qualified desktop target. An Ubuntu
x86_64 thin installer is supplied with a pinned, solver-checked dependency
definition; native Ubuntu execution was not performed for this release. Intel
macOS and Windows are not supported.

Normal update, reinstall, and uninstall operations retain research history,
registered assets, databases, results, exports, and unrelated user files.
Back up research stores before manual deletion or migration.

Known limitations: results depend on the supplied reference and external-tool
versions; computational specificity is not proof of exhaustive off-target
exclusion; RNAstructure is optional and separately installed; experimental
validation remains required.

SPD and PPLD application source are GPL-3.0-only. Third-party software retains
its original license. Verify every release asset with `SHA256SUMS.txt`.
