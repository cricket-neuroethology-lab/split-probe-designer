# Scientific Design Guide

SPD designs adjacent DNA target-binding arms for split-initiator HCR probes.
It predicts and filters candidate sequences; it does not perform HCR and does
not measure experimental DNA/RNA duplex melting temperature, sensitivity, or
staining performance.

## Candidate geometry

Equal minimum and maximum arm lengths give a fixed-length search. Different
bounds allow the left and right arms to vary independently across the complete
cross-product. The gap and scan step control candidate placement. Sequence
filters remove candidates outside the GC bounds or with disallowed
homopolymers, tandem repeats, or low dinucleotide entropy.

## Predicted Tm

Primer3 evaluates DNA/DNA target-binding-arm thermodynamics with the fixed
chemistry recorded in the run context. The displayed Tm is a computational
prediction, not a direct experimental DNA/RNA measurement. Narrower Tm ranges
can reduce yield; widening a range changes the design question and should be
documented with the experiment.

## Genomic specificity

Bowtie2 screens combined candidate tiles and BLASTN evaluates returned arm
matches against the selected reference. A unique normal result may pass;
excess qualifying loci are rejected. When normal BLAST output contains
overlapping, nonidentical genomic intervals and uniqueness cannot be
guaranteed, SPD conservatively rejects that candidate. Exact duplicate
intervals retain their established handling. Execution failures, incomplete
output, and other indeterminate states are not silently converted to a
scientific rejection.

Specificity is limited by reference completeness, index identity, tool
versions, and settings. SPD does not automatically relax specificity when too
few candidates remain.

## Scoring and non-overlap

Eligible candidates receive a weighted quality score. Weighted interval
scheduling selects an overlap-free set over the candidate footprints. A high
candidate score cannot override a hard scientific filter.

## Secondary structure and reselection

When enabled, ViennaRNA or separately installed RNAstructure evaluates the
actual full P1/P2 oligonucleotides. A structure-incompatible pair is removed
and the non-overlapping selection is recomputed until stable. The final
integrity check binds the selected identities, sequences, scores, scientific
settings, and provenance.

## Interpreting yield

Low yield can result from target length, composition, repeats, Tm bounds,
reference similarity, or full-probe structure. Review rejection information
and the registered reference before changing parameters. Any relaxation should
be scientifically justified and recorded; experimental validation remains
required.
