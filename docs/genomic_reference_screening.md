# Genomic Reference Screening in 2.1.0

Use a genomic nucleotide FASTA to build both the Bowtie2 index and BLAST
database. Registering a FASTA and building its indexes are separate GUI
actions. The application does not classify genome versus transcriptome from
sequence letters.

This workflow is heuristic sequence-similarity screening. It is not exhaustive
genome-wide off-target detection, exact on-target identification, or
experimental validation.

## User Controls

`Design Parameters...` provides:

- `BLAST minimum identity (%)`, default 85.0
- `BLAST minimum query coverage (%)`, default 100.0
- `Maximum qualifying genomic loci`, default 1 and always at least 1
- Bowtie2 alignment mode, sensitivity, and unaligned-record controls

A returned BLAST HSP qualifies only when identity and query coverage both meet
their configured minimum, including equality. Query coverage is the aligned
query span divided by the arm query length.

Lower identity or query-coverage minima generally allow more returned HSPs to
qualify and may reject more candidates. Higher minima generally allow fewer
returned HSPs to qualify. An arm passes when its distinct qualifying-locus
count is at or below the configured maximum and rejects when the count is
greater.

No presumed self hit is subtracted. A single passing locus is not proof that it
is the intended target, and genomic annotation is not used to assign an
on-target locus.

## Two Screening Stages

Bowtie2 first screens the longest representative combined tile for each
anchor. The tile is built from the two arms with gap bases between them. The
selected alignment mode and sensitivity affect Bowtie2 acceptance; this gate
is not a fixed mismatch-percentage test.

BLAST then uses short-query search for every distinct surviving arm
sequence/length. Both actual arm decisions must pass for a candidate to
continue. BLAST locus decisions do not infer safety for intermediate arm
lengths from only the shortest or longest arm.

## Locus Counting and Search Limits

A locus is identified by reference sequence, inclusive genomic interval, and
strand. Identical locus identities are deduplicated. Separate intervals and
opposite strands remain distinct. If ambiguous returned intervals could change
pass versus reject, the run reports an indeterminate failure instead of a
false pass.

BLAST is invoked with a finite recorded target-reporting limit. When a
saturated result cannot establish rejection, the run fails visibly rather
than treating the result as safe. Malformed search output is also a visible
error.

Most importantly, a pass is conditional on BLAST-returned HSPs. BLAST can miss
an alignment that would satisfy the displayed identity and coverage values
because it uses heuristic seeding and scoring. Adjusting the reporting limit
does not make the search exhaustive.

## Evidence and Historical Results

Successful current runs retain deterministic gzip-compressed Bowtie2 SAM and
BLAST TSV output, commands, tool and reference identities, checksums, decision
metadata, and candidate linkage. The saved material supports independent
recalculation of the recorded decisions from the alignments/HSPs that were
returned. It cannot prove the absence of alignments that the tools did not
return.

Failed or interrupted runs may contain partial evidence or may not have reached
the search stage. Their failed/incomplete status remains part of the record.

Historical ranks, candidate IDs, scores, sequences, and exports are not
recalculated. Old settings that are no longer active can remain in legacy
records without becoming controls for a new run.

Suggested methods wording:

> We applied the recorded Bowtie2 tile gate and counted distinct
> BLAST-returned genomic alignment loci per half-probe that met the configured
> minimum identity and query coverage. Counts above the configured maximum
> were rejected without self-hit subtraction. Results are conditional on
> heuristic search output.
