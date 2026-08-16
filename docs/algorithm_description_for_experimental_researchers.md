# split-probe-designer: Algorithm description for experimental researchers

**Scope:** this document describes the split-probe candidate design algorithm as implemented in the current codebase (post-P317). Every substantive claim below was checked directly against the source code in this repository, and the scoring/ranking/Structure QC/annotation-exclusion/legacy-run claims were additionally confirmed by executing a real Design Run (real Bowtie2, BLAST, Primer3, RNAfold subprocesses) and inspecting the resulting database — see Section 18 for the evidence split between "read from code" and "observed in a real run."

---

## 1. Purpose and scope

`split-probe-designer` designs **split probes**: pairs of short, target-complementary oligonucleotide arms separated by a small gap, intended for split-probe / HCR-style in situ hybridization assays. Each candidate consists of a **left arm** and a **right arm**, both antisense to the target sequence, flanking a short **gap** region that is not itself part of either arm.

For each target sequence you provide, the application:

1. **generates** every geometrically possible arm-pair candidate within your configured length/gap constraints,
2. **filters** candidates using hard pass/fail rules (sequence composition, off-target hits, annotation exclusions, Primer3 validity, Tm range),
3. **evaluates** the surviving candidates with a continuous, weighted quality score, and
4. **selects** a small, non-overlapping subset of top-scoring candidates per target, optionally followed by a post-selection structural-stability check.

This is a **generate → filter → evaluate → select** pipeline, not a single predictive model. There is no machine-learning component and no step that predicts experimental hybridization success. Every number the application produces is a deterministic function of your input sequence, your configured parameters, and (for off-target/thermodynamic steps) the output of external, purpose-built bioinformatics tools (Bowtie2, BLAST, Primer3, and optionally RNAfold/RNAstructure).

**Implementation:** `src/split_probe_designer/jobs/design_run_stub.py`, `main()`.

---

## 2. Input data and design configuration

| Input | What it is | Required for |
|---|---|---|
| Target FASTA / target list | The sequence(s) you want probes designed against | Candidate generation (arms are cut directly from these sequences) |
| Genome/reference resource (Bowtie2 index + BLAST database) | A sequence database representing "everything a probe arm might unintentionally bind" | Off-target screening only |
| Sequence Assets / adaptor pair | 5′ and 3′ adaptor (overhang) sequences appended to each arm | Primer3 template construction (adaptors flank the arms, not the target-complementary core) |
| Annotation (with `exclude_design`) | User-supplied genomic intervals per target, optionally flagged "exclude from design" | Candidate-level exclusion before off-target/Primer3 stages |
| Design Parameters (candidate generation) | Arm length range, gap length, GC range, homopolymer/repeat/complexity limits | Candidate generation and hard filtering |
| Design Parameters (Tm / off-target) | Tm min/preferred/max, BLAST/Bowtie2 thresholds | Hard filtering |
| Scoring weights | Per-component weights for Tm/Primer3/Repeat/Structure quality | Weighted scoring only (does not affect which candidates are *generated*) |
| Structure QC engine setting | `none` / `viennarna` / `rnastructure` | Post-selection structural evaluation only |

All of the above are captured once, at the moment you launch a Design Run, into a frozen `run_context.json` snapshot in that run's output directory. The pipeline (`design_run_stub.py`) reads only from this snapshot and from the target FASTA it wrote alongside it — it never re-queries your live application settings or asset database while running. This means: editing an annotation, a preset, or a Design Parameter *after* a run has started has no effect on that run (see Section 13, Reproducibility).

**Distinction that matters for troubleshooting:** target sequence, arm-length/gap/GC/homopolymer/repeat parameters, and `exclude_design` annotations affect which candidates exist *at all*. Tm range, off-target results, and Primer3 validity determine whether a generated candidate survives to scoring. Scoring weights and the Structure QC engine only affect the *evaluation* of candidates that already survived filtering — they can never resurrect a candidate that was hard-filtered out.

**Implementation:** `src/split_probe_designer/ui/tabs/run_setup_tab.py`, `_write_design_run_files()`; `src/split_probe_designer/jobs/design_run_stub.py`, `_load_run_context()`.

---

## 3. Candidate enumeration

For each target, the application performs an **exhaustive sweep**, not a fixed-size sliding window. Two nested things vary independently:

1. **Gap position** — where along the target the gap sits.
2. **Arm lengths** — for each gap position, every left-arm length and every right-arm length in your configured range is tried independently (all `(left_length, right_length)` combinations, not just matched pairs).

### 3.1 Coordinates and gap sweep

Internally, positions are 0-based; 1-based coordinates (as reported in the database and Results table) are produced by adding 1 at the point each row is built — there is no separate coordinate-conversion function to reason about.

For a target of length `L`, with your configured `gap_nt` (gap length) and `half_len_min_nt` (minimum arm length), the gap's start position sweeps:

```
gap_start ∈ { half_len_min_nt, half_len_min_nt + anchor_step_nt, half_len_min_nt + 2·anchor_step_nt, ... }
            up to  L − gap_nt − half_len_min_nt
```

`anchor_step_nt` is the step size between consecutive gap positions (default 1 nt, i.e. every possible position is tried). Each gap position is called an **anchor**.

### 3.2 Arm-length sweep

At each anchor, **every** left-arm length in `[half_len_min_nt, half_len_max_nt]` is combined with **every** right-arm length in the same range — a full cross product, not a single preferred length. There is no "preferred arm length" bias in the current implementation: a Design Parameters field for this existed in an earlier version but was removed because it was never read by the candidate-generation code (see Section 15).

### 3.3 Arm construction and orientation

Both arms are **antisense** to the target: the application takes the target-strand slice immediately flanking the gap and reverse-complements it to produce the probe arm sequence. The left arm sits immediately 5′ of the gap (on the target), the right arm immediately 3′ of the gap; after reverse-complementation, both arm sequences point "inward" toward the gap, which is the standard split-probe/HCR geometry.

### 3.4 Candidate identity

- Anchor ID: `{target_id}__A{anchor_index:06d}`
- Candidate ID: `{anchor_id}__L{left_len}_R{right_len}`

A target of length 600 nt with the default settings (`half_len_min_nt=18`, `half_len_max_nt=23`, `gap_nt=2`, `anchor_step_nt=1`) produces on the order of `(600 − 2·18 − 2) × 6 × 6 ≈ 20,000` raw candidate rows before any filtering — most targets in practice generate tens of thousands of raw candidates, of which a small fraction survive the full filtering pipeline (see the worked real-run numbers in Section 18).

**A minor pre-generation filter** exists at the anchor level: if you have an adaptor pair configured, the application checks whether the gap sequence would collide with the adaptor's spacer sequence; if so, the *entire anchor* (all arm-length combinations at that gap position) is skipped before any arm-level work happens. This only applies when an adaptor pair is selected; without one, it is a no-op.

**Implementation:** `_generate_split_probe_candidates()`, `_candidate_generation_config()`, `_reverse_complement()`, `_gap_spacer_filter_result()`.

---

## 4. Hard-filtering pipeline

A **hard filter** is a pass/fail rule: a candidate that fails is either never generated, or generated but permanently excluded from ranking — it never receives a continuous quality score for the failed property, and it can never be pulled back in by scoring weights. This is a deliberate design choice confirmed across the codebase: GC content and off-target hit counts, in particular, are **not** continuous score components (see Section 15) — they are exclusively pass/fail gates applied before scoring.

The filters run in this order, on each arm independently unless noted:

1. **Canonical-base check** — the arm must consist only of A/C/G/T (no ambiguity codes).
2. **GC content** — the arm's GC fraction must fall within `[gc_min_fraction, gc_max_fraction]` (default 0.35–0.65, i.e. 35–65%).
3. **Homopolymer run** — the longest run of a single repeated base must not exceed `max_homopolymer_nt` (default 4).
4. **Low-complexity (Shannon dinucleotide entropy)** — see Section 7.3 for the exact formula; the arm's entropy must be at least `low_complexity_entropy_min` (default 1.50 bits).
5. **Repeat motif** — the arm must not contain a 2-, 3-, or 4-mer motif repeated at least `repeat_motif_min_repeats_{2,3,4}mer` times (defaults 4/3/3 copies).
6. **Annotation exclusion** — see Section 5.
7. **Off-target screening (Bowtie2, then BLAST)** — see Section 6.
8. **Primer3 metric validity (sentinel/non-finite protection)** — see Section 7.4.
9. **Tm range** — the arm's melting temperature must fall within `[tm_min, tm_max]` (default 58–64 °C).

A candidate whose **either** arm fails filters 1–5 is never even written out for downstream steps (it is never included in the FASTA sent to off-target screening). Filters 6–9 act on candidates that did pass 1–5.

| Stage | Quantity evaluated | Pass criterion | Failure consequence | Continuous score component? |
|---|---|---|---|---|
| Canonical bases | A/C/G/T only | all bases canonical | candidate not generated | No |
| GC content | GC fraction of arm | `gc_min_fraction ≤ GC ≤ gc_max_fraction` | candidate not generated | **No** |
| Homopolymer | longest single-base run | `≤ max_homopolymer_nt` | candidate not generated | No |
| Low complexity | dinucleotide Shannon entropy | `≥ low_complexity_entropy_min` | candidate not generated | No (hard cutoff only; see Section 8.3 for the *separate* continuous complexity quality) |
| Repeat motif | 2/3/4-mer copy count | below configured min-repeats | candidate not generated | No |
| Annotation exclusion | overlap with `exclude_design` interval | no overlap | row kept, `reject_reason="excluded_annotation"`, never sent downstream | No |
| Off-target (Bowtie2 tile screen) | one representative full-tile's alignment hit count *(one query per anchor, not per candidate — see Section 6.1)* | `hit_count ≤ 1` | entire anchor (every candidate sharing it) excluded from ranking | **No** |
| Off-target (BLAST half-arm screen) | each candidate's own arm length vs. its anchor+side's tested-safe maximum length *(shortest/longest/backoff ladder — see Section 6.2)* | `arm length ≤ safe_max_len_nt` | that candidate excluded from ranking | **No** |
| Primer3 metric validity | 8 structural metrics + left/right Tm | finite and `|value| ≤ 1×10⁶` | `eval_status="invalid_primer3_metric"` / `"invalid_primer3_tm"`, excluded from ranking | N/A (gate, not a quality) |
| Tm range | left/right Tm | `tm_min ≤ Tm ≤ tm_max` | excluded from ranking | No (hard cutoff; the *distance to tm_pref* is the separate continuous Tm quality — Section 8.1) |

**Implementation:** `_generate_split_probe_candidates()` (filters 1–5), `_exclude_design_intervals_by_target()` / `_overlaps_any_interval()` (filter 6), `_run_bowtie2()` / `_run_blast_short()` (filter 7), `_is_valid_primer3_metric()` (filter 8), `_apply_tm_filters_and_preference()` (filter 9).

---

## 5. Annotation-based exclusion

This section exists separately because it is the one hard filter you configure per-target, per-experiment, rather than as a global Design Parameter.

**What it is:** for each target, you can supply a list of genomic intervals (1-based, `start_1based`/`end_1based`) with an `exclude_design` flag. Only intervals with `exclude_design = true` affect design; other annotations are stored but not read by the candidate-generation code at all (they are purely descriptive, e.g. a `label` or `annotation_type` field with no algorithmic effect).

**The overlap rule:** a candidate is excluded if **any part** of its full genomic span — from the start of the left arm to the end of the right arm, i.e. the entire probe footprint including the gap — overlaps **any** excluded interval, even partially. This is a standard closed-interval overlap test (`start ≤ interval_end AND end ≥ interval_start`), not an exact-containment or center-point test. A candidate whose gap sits just outside an excluded region but whose right arm dips into it is still excluded.

**Timing:** the check happens after the cheap sequence-quality filters (GC, homopolymer, complexity, repeat motif) but *before* the candidate is written into the FASTA file that feeds Bowtie2/BLAST/Primer3. An excluded candidate therefore never reaches those expensive downstream stages — it does not consume off-target screening or Primer3 time. The row is still recorded (with `reject_reason="excluded_annotation"`, `pass_pair=0`), so you can see in the raw data that the exclusion happened and why.

**Scope:** exclusion is entirely user/configuration-driven. The application does not infer "bad" regions automatically from sequence content, from a transcript model, or from any biological database — it only excludes what you explicitly flagged. If you don't supply any annotations, or none are flagged `exclude_design`, this stage has no effect.

**Reproducibility caveat:** annotations are read from your asset database once, at the moment you launch the run, and frozen into that run's `run_context.json`. Editing annotations afterward (even for the same target) does not retroactively change an already-launched run.

**Example uses:** excluding a repetitive genomic region annotated in advance, excluding an alternative splice/UTR region you don't want probes in, or excluding a region you know cross-reacts with another assay component.

**Implementation:** `_exclude_design_intervals_by_target()`, `_overlaps_any_interval()`, `src/split_probe_designer/ui/tabs/run_setup_tab.py` (annotation snapshotting).

---

## 6. Off-target screening

Off-target screening asks: "does this arm sequence match somewhere in the reference other than where it's supposed to?" It runs in two sequential stages against the reference genome/database you selected — not a separate audit feature, but two stages of the same pipeline run. **Bowtie2 and BLAST query different things**, and it matters for interpreting a rejection: Bowtie2 screens a single representative full-tile sequence per anchor (gap position), shared by every candidate at that anchor, while BLAST separately screens each candidate's own individual arm lengths.

```
anchor (one gap position, all its left/right arm-length candidates)
  │
  ├─→ representative candidate at this anchor (longest combined arm length)
  │     tile = left_seq + N×gap_nt + right_seq
  │     ───────────────────────────────────────→  Bowtie2   (1 query per anchor;
  │                                                           result applies to every
  │                                                           candidate at this anchor)
  │
  └─→ every distinct left-arm length, and every distinct right-arm length,
        that occurs among this anchor's candidates
        ───────────────────────────────────────→  BLAST, shortest → longest → backoff
                                                    (per anchor, per side; each candidate's
                                                     own arm length is checked against the
                                                     result individually)
```

### 6.1 Stage 1 — Bowtie2 tile screen

Bowtie2 does **not** receive every surviving arm sequence. For each anchor, the application selects one **representative candidate** — the one with the greatest combined arm length (`left_len_nt + right_len_nt`) among all candidates generated at that anchor, tie-broken by left length, then right length, then candidate ID — and builds a single query from it: `left_seq + N×gap_nt + right_seq` (the full probe tile, gap masked as `N`s; not an individual arm, and not literally "left arm concatenated with right arm"). **Exactly one Bowtie2 query is created per anchor**, never one per candidate and never one per arm.

The resulting pass/fail (`hit_count ≤ 1`, using the bounded `-k` contract described below) is then applied identically to **every candidate that shares that anchor**, regardless of each candidate's own individual arm lengths. In other words, the unit of a Bowtie2 rejection is the anchor/tile, not the arm and not the individual candidate — if the representative tile fails, no candidate at that anchor survives to BLAST, even ones this stage never directly tested.

The command itself is built with a bounded `-k` (report-at-most-N-alignments) contract, not `-a` (report all alignments): the application only ever needs to tell "at most 1 hit" from "2 or more hits," so it asks Bowtie2 for at most `max_alignments_for_tile_screen` alignments per read — a value with an enforced floor of 2, since asking for fewer than 2 would make it impossible to distinguish those two cases. There is currently no Design Parameters field exposing this value for you to change from its default; the `-a` option was intentionally removed from the configurable UI, since it does not change the screening result and can substantially increase runtime/output size for sequences with many genomic copies.

### 6.2 Stage 2 — BLAST half-arm screen

Only candidates belonging to an anchor whose representative tile passed the Bowtie2 screen proceed to BLAST. Unlike Bowtie2, BLAST **does** query individual arm sequences — but still grouped per anchor per side (left/right) rather than per individual candidate, since multiple candidates at the same anchor commonly share the same arm sequence at a given length. For each anchor+side, BLAST (`blastn-short` task, exact-match hit definition: `query_start=1`, `query_end=query_length`, `alignment_length=query_length`, `mismatch_count=0`, `gapopen_count=0`) is run in up to three stages:

1. **Shortest** — the shortest arm length present at that anchor+side is queried first. If it already has more than 1 hit, the entire anchor+side is rejected outright (a longer, more specific sequence could not do better).
2. **Longest** — if the shortest length passed, the longest arm length present at that anchor+side is queried. If it also has at most 1 hit, the whole length range from shortest to longest is considered safe.
3. **Backoff** — if the longest length failed, every intermediate length strictly between shortest and longest is individually queried to find the actual maximum arm length that still has at most 1 hit.

This produces a per-anchor-per-side "safe maximum length." An individual candidate's arm then passes the BLAST screen if that specific candidate's own arm length is at or below its anchor+side's safe maximum — so, unlike the shared Bowtie2 result, **BLAST outcomes can differ between candidates that share the same anchor** if they use different arm lengths.

### 6.3 Pass criterion and consequence

Both stages use the same underlying pass rule, **at most 1 hit** (`hit_count ≤ 1`), but at different granularities: one shared hit-count test per anchor for Bowtie2, versus a per-anchor-per-side safe-length determination (from which each candidate's own arm length is individually checked) for BLAST. Either stage failing excludes the affected candidate(s) from ranking — off-target results are **not** folded into the continuous weighted score; they are exclusively pass/fail gates (see Section 8, and Section 15 for why).

**What this does and does not establish:** passing both stages means the anchor's representative tile (Bowtie2) and this specific candidate's own arm lengths (BLAST), under the alignment stringency configured (percent identity, query coverage, dust/soft-masking, sensitivity preset — all Design Parameters that reach the actual Bowtie2/BLAST commands), did not produce more than one hit against your chosen reference. It does **not** guarantee zero off-target binding in a real hybridization experiment, it is only as good as the reference database you provided, and — because Bowtie2 tests only one representative tile per anchor — a non-representative candidate's own exact tile sequence is never itself submitted to Bowtie2.

**Implementation:** `_collect_tile_screen_rows()`, `_run_bowtie2()`, `_collect_half_screen_groups()`, `_representative_blast_screen()`, `_run_blast_short()`, `_build_candidate_eval_rows()` (per-candidate propagation of both screens' results).

**Implementation:** `_run_bowtie2()`, `_run_blast_short()`, `_is_full_length_exact_half_screen_hit()`, `_resolved_max_alignments_for_tile_screen()`.

---

## 7. Primer3-based sequence evaluation

Primer3 (`primer3_core`, `check_primers` task) is run once per candidate on the two arm sequences (with adaptor sequences flanking them for template construction), producing thermodynamic metrics.

### 7.1 Metrics used

- Left-arm and right-arm melting temperature (`PRIMER_LEFT_0_TM`, `PRIMER_RIGHT_0_TM`)
- Eight structural/self-complementarity thresholds: left/right self-any, left/right self-end, left/right hairpin, and pair complementarity-any/complementarity-end (all `*_TH` values from Primer3).

### 7.2 `primer3_penalty`

The eight structural metrics are summed into a single `primer3_penalty` value per candidate. This is an **intermediate quantitative metric** — it is not itself the candidate's Rank or final score; it is one of three inputs into the weighted `selection_score` (Section 8.2).

### 7.3 Validity checking (both Tm and structural metrics)

Primer3 has a known behavior (confirmed by a read-only audit of real production data, prior to this release) of occasionally emitting a sentinel/placeholder value (`-1.7976931348623157e+308`, i.e. `-sys.float_info.max`) in place of a real thermodynamic value. **Both** the eight structural metrics and the two Tm values are explicitly validated through the same helper before any of them can enter arithmetic: a value must be finite and have magnitude at most `1×10⁶`, or the candidate is marked invalid and excluded rather than having the bad value silently summed or replaced with zero.

- Structural metric failure → `eval_status = "invalid_primer3_metric"`, `primer3_metrics_valid = False`.
- Tm failure → `eval_status = "invalid_primer3_tm"`, `primer3_tm_valid = False` — a distinct diagnostic from "Tm was a real value outside your configured range" (which instead produces the ordinary Tm-range-filter rejection described in Section 4).

Either failure sets `eval_status` to something other than `"completed"`, which excludes the candidate from the ranking/scoring stage entirely (see Section 4's table and Section 9). No invalid value is ever converted to zero, averaged in, or otherwise allowed to affect `primer3_penalty` or any downstream score.

**Implementation:** `_build_candidate_primer3_rows()`, `_is_valid_primer3_metric()`.

---

## 8. Weighted candidate scoring

Every quality component below is normalized to the range **[0, 1]**, where 1.0 is best. All equations are transcribed directly from the current implementation.

### 8.1 Tm quality

```
tm_quality(arm) =
    1.0                                  if the span to that side is 0
    1 − (tm_pref − Tm) / (tm_pref − tm_min)     if Tm ≤ tm_pref
    1 − (Tm − tm_pref) / (tm_max − tm_pref)     if Tm > tm_pref
```
clamped to [0, 1]. The candidate's Tm quality is the average of its left-arm and right-arm values (`None` if either arm's Tm is missing).

`tm_min`, `tm_pref`, and `tm_max` are exactly the Design Parameters values used for the hard Tm-range filter in Section 4 — quality is 1.0 exactly at the preferred Tm and decays linearly to 0.0 at the same boundaries that would have hard-filtered the candidate out. This means a candidate that just barely survives the Tm range filter will have a Tm quality near 0, not a "passing" mid-range value.

### 8.2 Primer3 quality

```
primer3_quality = clamp(1 − primer3_penalty / primer3_penalty_reference_max, 0, 1)
```

`primer3_penalty_reference_max` defaults to **150.0**. Its provenance is recorded explicitly and is not itself a biological threshold: it is an *empirical multi-run 95th-percentile reference*, derived from a read-only audit of 132 real historical runs (clean, sentinel-excluded per-run p95 ranged 127.3–157.3 across the runs' largest populations, averaging ~148). A fixed reference (rather than normalizing each run against its own min/max) was deliberately chosen because run-relative min-max normalization was shown, in the same audit, to badly distort scores in the presence of even a single sentinel-corrupted candidate. This value is user-editable in Design Parameters, and the run snapshot records `primer3_normalization_method="fixed_reference"` and `primer3_reference_basis="empirical_multi_run_p95_v1"` alongside it, so every run's provenance is self-documenting.

**This reference is not a pass/fail biological threshold.** A candidate with `primer3_penalty` above 150 is not rejected — its `primer3_quality` simply clamps to 0 and it competes on its other components (unless its weight is zero, per Section 8.4's missing/zero-weight rules).

### 8.3 Repeat/complexity quality

The raw quantity is **Shannon entropy of the arm's dinucleotide distribution** (base-2 log, over all 15 overlapping dinucleotide windows in an 18–23 nt arm):

```
entropy = −Σ p(dinuc) · log2(p(dinuc))     over observed dinucleotides
```

normalized against the mathematical maximum for 16 possible dinucleotides:

```
repeat_quality(arm) = clamp((entropy − low_complexity_entropy_min) / (4.0 − low_complexity_entropy_min), 0, 1)
```

(`4.0 = log2(16)` is a mathematical fact, not a tuned constant.) The candidate's value is the average of its two arms.

This is deliberately a **separate operation** from the hard low-complexity/repeat-motif filters in Section 4: a candidate that clears the entropy-minimum hard cutoff and the repeat-motif hard cutoff still receives a continuous quality score reflecting *how far above* the minimum its complexity is, rather than a flat pass value.

### 8.4 Selection score

```
selection_score = 100 × Σ(weight_i × quality_i) / Σ(weight_i)      [over active components]
```

Before selection, the active components are exactly **Tm, Primer3, and Repeat/complexity quality** (Structure QC quality is not part of this sum — see Section 10). All three are currently **mandatory**: if any one of them is `None` for a candidate (e.g., a missing Tm because Primer3 failed to return one), the candidate is marked ineligible for ranking (`eligible_for_ranking = 0`) rather than being scored with a substituted zero. If the weight total for all active components is ≤ 0 (e.g. all relevant weights set to 0), the candidate is likewise ineligible. Each of the four weights (Tm, Primer3, Repeat, Structure) defaults to **1.0** and is independently user-editable; the Design Parameters dialog requires at least one weight to be greater than 0 before it will let you save.

**Numerical example:** a candidate with `tm_quality=0.80`, `primer3_quality=0.90`, `repeat_quality=0.70`, and default weights of 1.0 each:
```
selection_score = 100 × (1.0×0.80 + 1.0×0.90 + 1.0×0.70) / (1.0+1.0+1.0)
                = 100 × 2.40 / 3.0
                = 80.0
```

**Implementation:** `_tm_arm_quality()`, `_tm_component_quality()`, `_primer3_component_quality()`, `_dinucleotide_entropy()`, `_repeat_arm_quality()`, `_repeat_component_quality()`, `_weighted_final_score()`, `_score_contract_config()`.

---

## 9. Candidate subset selection

This is the step most likely to surprise a researcher scanning a spreadsheet of scores: **the application does not simply take the top-N `selection_score` values.**

For each target, eligible candidates (`eligible_for_ranking = 1`) are fed into a **weighted, non-overlapping interval scheduling** optimization — a classical dynamic-programming algorithm that maximizes the *total weight* of a set of non-overlapping genomic intervals (each candidate's footprint is `[min(left_start, right_start), max(left_end, right_end)]`). The weight used for this optimization is derived from each candidate's `selection_score`. The result is the subset (up to `subset_limit`, default 50 candidates per run — a fixed internal value, not currently a Design Parameter) of candidates that:

1. do not overlap each other along the target, and
2. maximizes total selected quality under that non-overlap constraint —

**which is not the same set you would get by simply sorting all eligible candidates by `selection_score` and taking the top N.** A cluster of several adjacent, highly-overlapping high-scoring candidates (e.g., anchors 1 nt apart) can only contribute **one** member to the final subset; the optimization may choose a candidate from that cluster that is *not* the cluster's single highest scorer, if doing so leaves room for another good candidate elsewhere on the target that a naive top-N selection would have missed because it was "beaten" by an overlapping neighbor.

Ties are broken deterministically by `tile_end_1based`, `tile_start_1based`, `subset_penalty`, and `candidate_id`, in that order, so the same input always produces the same selected subset.

`rank_index` (the "Rank" you see in Results) is assigned to this selected subset only, in `selection_score` descending order within each target. `eligible_for_ranking` and `rank_index` are each set in exactly one place in the codebase — there is no second, independent implementation of candidate selection anywhere else that could diverge from this one.

**Implementation:** `_select_qc_candidate_subset()`, `_weighted_interval_schedule_rows()`, `_resolve_subset_candidate_limit()`.

---

## 10. Structure QC

Structure QC (secondary-structure / self-folding stability, via RNAfold [ViennaRNA] or RNAstructure) is the one evaluation stage that runs **after** subset selection, not before.

**Execution order, confirmed by reading the code:**

```
eligible candidates → selection_score → non-overlapping subset selection → Structure QC
```

Structure QC is applied **only** to the up-to-50 already-selected candidates per target, never to the full eligible population. This is a deliberate architectural choice, grounded in a measured cost: running the external folding tool on the full eligible population of a real production run (~1.5 million candidates) was estimated, from an actual measured per-call latency (~15 ms), at roughly 13 hours — versus roughly 1.5 seconds for the ~50-candidate selected subset. Running it before selection was judged computationally infeasible for real-sized targets.

**What is measured:** each selected candidate's arms are folded individually (via RNAfold's minimum free energy, MFE, calculation). The raw quantity is the magnitude of a favorable (negative) fold: `score_raw = |min(0, MFE_kcal_per_mol)|` — larger values mean a stronger, more stable self-structure (undesirable for a probe arm, which should stay single-stranded to hybridize).

**Normalization:**
```
structure_quality = clamp(1 − score_raw / structure_score_reference, 0, 1)
```
`structure_score_reference` defaults to **8.0** kcal/mol and is user-editable. Like the Primer3 reference (Section 8.2), this is a quality-normalization ceiling, **not** a hard pass/fail threshold — Structure QC only ever runs on already-selected candidates, so by the time it runs there is no more selection decision left for it to gate.

**Runtime status contract.** Every selected candidate's `structure_status` is one of three explicit states, so a failure can never be silently mistaken for "not evaluated":

- `not_requested` — the Structure QC engine setting was `none`, or (for non-selected candidates) Structure QC simply never runs on them at all.
- `completed` — the engine ran successfully for both arms.
- `engine_failed` — the engine was requested but did not complete successfully. As of this release, this includes both a per-candidate engine execution failure (e.g. RNAfold errored on that specific sequence) and a run-level configuration problem (a missing/invalid history-database path, which is a runtime/configuration failure rather than anything about the candidate's biology); the latter case is additionally recorded with a machine-readable `structure_status_reason` (e.g. `"history_db_unavailable"`) so it can be distinguished from a candidate-specific engine error. In neither `engine_failed` case is a substitute score fabricated — `structure_component_score` and `structure_adjusted_score` are left as database NULLs rather than being backfilled with a Tm+Primer3+Repeat-only approximation dressed up as a structure result.

**Implementation:** `main()` (stage-2 evaluation loop), `_structure_component_quality()`, `_update_candidate_score_structure_result()`, `src/split_probe_designer/full_probe_qc/viennarna_adapter.py`.

---

## 11. Structure-adjusted score

```
structure_adjusted_score = 100 × Σ(weight_i × quality_i) / Σ(weight_i)
                            over {tm, primer3, repeat, structure}, all four active
```

This is the same weighted-average formula as `selection_score` (Section 8.4), but computed **after** subset selection, over all four components including Structure quality, for the selected subset only.

> **`structure_adjusted_score` does not determine subset membership or Rank in the current implementation.** It is written to a separate database column, computed strictly after `selection_score`/`rank_index`/subset membership are already final, and the code path that updates it (`_update_candidate_score_structure_result`) is not permitted to touch `selection_score`, `rank_index`, or `eligible_for_ranking` — those columns are simply absent from its update statement.

The two-stage architecture (cheap components decide selection; the expensive component only refines an already-fixed set's display value) exists for the computational-cost reason described in Section 10 — folding every eligible candidate before selection was measured as computationally infeasible, so Structure quality cannot be part of the score that decides *which* candidates survive to be evaluated by it. `structure_adjusted_score` is a supplementary, display-only refinement of the already-selected set, not the application's primary selection criterion.

**Implementation:** `_update_candidate_score_structure_result()`, `_select_qc_candidate_subset()` (docstring explicitly documents this contract).

---

## 12. Rank and Results interpretation

The Results table columns, as they actually appear in the application:

| Column | Meaning |
|---|---|
| Rank | `rank_index` — position within the selected, non-overlapping subset for that target, ordered by `selection_score` descending. Rank 1 is the top-scoring member of the *selected subset*, not necessarily the single highest `selection_score` among all eligible candidates for that target (see Section 9). |
| Score | `selection_score` (or the literal text `"Legacy"` for a pre-weighted-score run — see Section 14). This is the pre-Structure-QC weighted quality score. |
| Target | Which target sequence this candidate belongs to. |
| Tile | The candidate's genomic footprint on the target (start–end). |
| Probe Pair | The left/right arm sequences. |
| Metrics | Underlying raw metrics (Tm, GC, `primer3_penalty`, etc.) for inspection. |
| Structure QC | The Structure QC result for this candidate, including `structure_status` and, when available, `structure_adjusted_score` and the raw fold summary (MFE, paired %, stem length). |

> **Interpretation guide:** Rank 1 means "the highest-selection_score candidate within the non-overlapping subset the application chose for this target, under your current scoring weights and hard-filter configuration." It is **not** a predicted experimental success probability, and it is **not** guaranteed to be the single best-scoring candidate that could theoretically have been generated — only the best among those that survived every hard filter and won the non-overlap optimization.

**Implementation:** `src/split_probe_designer/ui/tabs/results_tab.py`, `_TABLE_COLUMNS`, `_prepare_unified_rows()`.

---

## 13. Reproducibility and provenance

Each run's output directory contains:

- **`run_context.json`** — a full, frozen snapshot of every input that affected the run: candidate-generation parameters, Tm/GC settings, scoring weights, Primer3 normalization method/reference/basis, Structure QC engine choice and thresholds, the annotation snapshot (including `exclude_design` flags), adaptor sequences, and the score-contract version (`"weighted_score_v1"`).
- **`run_db.sqlite3`** — every candidate's generation, filtering, evaluation, and scoring outcome, including per-candidate `normalization_params_json` and `component_weights_json` columns in the `candidate_score` table that record the *exact* normalization parameters and weights used for that specific candidate's score.

No use of non-deterministic elements (`random`, `numpy.random`, UUID generation) was found anywhere in the candidate-generation, filtering, or scoring code. Given the same `run_context.json` and the same input target/reference data, the pipeline will recompute the same `selection_score` values and the same selected subset. Floating-point differences arising from the external tools' own environment (Bowtie2/BLAST/Primer3/RNAfold version or platform differences) are outside this application's control.

This reproducibility guarantee applies to **newly generated runs**; it does not retroactively apply to older runs created before this scoring contract existed (Section 14).

**Implementation:** `_write_design_run_files()` (snapshot creation), `_select_qc_candidate_subset()` (`normalization_params_json`/`component_weights_json` construction).

---

## 14. Legacy runs

Runs created with an earlier version of the application (before the `candidate_score` weighted-scoring contract existed) are handled explicitly, not silently:

- The Results view first checks whether that run's database actually has a `candidate_score` table at all — a legacy run simply doesn't have one.
- For a legacy run, Results falls back to the older `primer3_penalty`-ascending display ordering, and every row's Score column displays the literal text **`"Legacy"`** rather than a numeric `selection_score` (because none was ever calculated for that run).
- **No retroactive scoring occurs.** The application does not compute a `weighted_score_v1` value for old candidates after the fact — the historical Design Parameters snapshot for an old run may not even contain the values (weights, normalization reference) that the current contract requires, so a retroactive computation would not be meaningful or faithful to what was actually configured at the time.
- Legacy and current-contract runs can be opened side by side in the same application session without cross-contamination of state.

**Implementation:** `results_tab.py`, `_read_candidate_scores()` (returns a `table_exists` flag), `_prepare_unified_rows()` (branches on it).

---

## 15. What the algorithm does NOT do

- **No automatic transcript-aware biological inference.** The application does not know about exons, introns, splice sites, or any external annotation database unless *you* supply that information as an annotation. `exclude_design` exclusion is entirely user/configuration-driven (Section 5).
- **GC content is a hard filter only, never a continuous score component.** A candidate either falls within your configured GC range or it doesn't exist; there is no "how close to ideal GC" contribution to `selection_score`.
- **Off-target hit count is a hard filter only, never a continuous score component.** Passing off-target screening is binary (≤1 hit); the number of hits does not scale a continuous quality value.
- **Structure QC never reruns or revises subset selection.** It cannot change which candidates were chosen or their Rank (Section 11).
- **`selection_score` is not an experimentally calibrated probability of probe success.** It is a weighted combination of three sequence-property quality metrics (Tm proximity to preference, Primer3 structural-penalty normalization, dinucleotide-complexity normalization), none of which were fit or validated against wet-lab hybridization outcomes.
- **The Primer3 `primer3_penalty_reference_max` (default 150.0) is not a universal biological rejection threshold.** It is an empirical normalization reference derived from this application's own historical run population, used only to scale `primer3_penalty` into a [0,1] quality value; candidates above it are not rejected, only capped at zero quality for that one component.
- **The `structure_score_reference` (default 8.0 kcal/mol) is likewise a normalization ceiling, not a hard reject boundary** — Structure QC only ever evaluates already-selected candidates, so by construction it cannot act as a selection gate.
- **The "arm-length preferred" concept does not exist in the current candidate-generation algorithm.** All lengths in `[half_len_min_nt, half_len_max_nt]` are swept exhaustively with no bias toward any particular length.
- **The software does not guarantee experimental hybridization success, specificity, or signal.** It is a sequence-design and in-silico filtering tool; final validation is the researcher's responsibility.

---

## 16. End-to-end algorithm summary

```
Target sequence
  → exhaustive gap-position × arm-length candidate enumeration     [adds: every geometric candidate]
  → annotation exclusion (exclude_design)                          [removes: candidates overlapping excluded intervals]
  → sequence hard filters (canonical / GC / homopolymer /
    low-complexity / repeat-motif)                                 [removes: poor-composition arms; never generated at all]
  → off-target screening (Bowtie2 representative-tile screen per
    anchor, then BLAST per-arm-length screen per anchor+side)       [removes: every candidate at an anchor whose
                                                                      representative tile has >1 hit, plus any
                                                                      candidate whose own arm length exceeds its
                                                                      anchor+side's BLAST-safe maximum]
  → Primer3 evaluation + Tm/sentinel validation                     [adds: Tm, primer3_penalty, per-metric validity;
                                                                      removes: invalid/out-of-range candidates]
  → eligible candidates (eval_status == "completed")
  → normalized component qualities (Tm, Primer3, Repeat)            [adds: three [0,1] quality values per candidate]
  → weighted selection_score                                        [adds: one combined 0–100 score per candidate]
  → non-overlapping subset selection (weighted interval DP)         [selects: up to 50 non-overlapping candidates/target;
                                                                      assigns: rank_index]
  → Structure QC (selected subset only)                             [adds: structure_status, structure_component_score]
  → structure_adjusted_score                                        [adds: a supplementary, post-hoc combined score;
                                                                      does NOT change rank_index or subset membership]
  → Results / Rank                                                  [displays the above; adds nothing new]
```

---

## 17. Worked conceptual example

*All numeric values below (sequences, Tm, entropy, penalty) are **illustrative**, not measured data. The equations applied to them are the real implementation equations from Sections 7–11.*

Suppose a 600 nt target, default Design Parameters (`half_len_min_nt=18`, `half_len_max_nt=23`, `gap_nt=2`, `tm_min=58`, `tm_pref=60`, `tm_max=64`, `gc_min_fraction=0.35`, `gc_max_fraction=0.65`, all quality weights = 1.0, `primer3_penalty_reference_max=150.0`).

1. **Arm generation:** at anchor position 300, a left arm of length 20 and a right arm of length 20 are cut from the target and reverse-complemented → candidate `T1__A000300__L20_R20`.
2. **Hard-filter pass:** GC = 48% (within 35–65%), no homopolymer run > 4, dinucleotide entropy = 1.8 bits (≥ 1.50), no qualifying repeat motif, no annotation overlap. Off-target: assume this candidate is anchor 300's representative (longest-arm) candidate, so its full tile (`left_seq+NN+right_seq`) is the one Bowtie2 query for this anchor and reports exactly 1 hit (the on-target locus); BLAST then separately reports exactly 1 hit for this candidate's own 20 nt left-arm and 20 nt right-arm lengths → passes off-target screening.
3. **Primer3:** left Tm = 61.2 °C, right Tm = 59.8 °C, both finite and within [58, 64] → passes Tm filter. `primer3_penalty` (sum of 8 structural metrics) = 45.0, all 8 values finite.
4. **Tm quality:** left = `1 − (61.2−60)/(64−60) = 0.70`; right = `1 − (60−59.8)/(60−58) = 0.90`; average = **0.80**.
5. **Primer3 quality:** `1 − 45.0/150.0 = 0.70`.
6. **Complexity quality:** entropy 1.8, min 1.50, max 4.0 → `(1.8−1.5)/(4.0−1.5) = 0.12`.
7. **Selection score:** `100 × (0.80+0.70+0.12)/3 = 54.0`.
8. **Subset-selection consequence:** if a nearby overlapping anchor scores 58.0 but spatially conflicts with this candidate, the non-overlap optimization may still choose *this* 54.0 candidate over the higher-scoring one if doing so allows an additional non-overlapping candidate elsewhere on the target to also be included, maximizing total selected quality (Section 9).
9. **Structure QC (post-selection):** RNAfold reports MFE = −3.2 kcal/mol for the left arm and −1.1 kcal/mol for the right arm → `score_raw` average = `(3.2+1.1)/2 = 2.15`; `structure_quality = 1 − 2.15/8.0 = 0.73`; `structure_status = "completed"`.
10. **Structure-adjusted score:** `100 × (0.80+0.70+0.12+0.73)/4 = 58.75` — a separate, supplementary value; `rank_index` (already assigned in step 8) is unchanged.
11. **Final display:** Results shows this candidate with its assigned Rank, `Score = 54.0`, and a Structure QC cell showing `structure_status="completed"`, `structure_adjusted_score=58.75`, and the underlying MFE/fold summary.

---

## 18. Implementation-validated statements

### A. Verified from current source code

- The candidate-generation sweep is exhaustive over gap position × arm-length combinations, with no arm-length preference bias.
- GC content and off-target hit count are hard filters only, never continuous score components.
- Annotation exclusion uses full-footprint (left-arm-start to right-arm-end) overlap, checked before the BLAST/Bowtie2/Primer3 stages.
- Bowtie2 uses a bounded `-k` contract (never `-a`), with an enforced floor of 2 on the alignment count.
- Bowtie2 queries exactly one representative full-tile sequence per anchor (the candidate with the greatest combined arm length at that anchor), not every arm and not every candidate; its pass/fail result is shared by every candidate at that anchor. BLAST, by contrast, queries each distinct arm length actually present at an anchor+side individually, via a shortest→longest→backoff ladder, so BLAST outcomes can differ between candidates sharing the same anchor.
- Both the eight Primer3 structural metrics and the two Tm values are explicitly validated for finiteness/sentinel values before entering any arithmetic; invalid candidates are excluded, never zero-filled.
- `selection_score` is computed from Tm, Primer3, and Repeat/complexity quality only; Structure quality is excluded from it by construction.
- Non-overlapping subset selection is a weighted-interval dynamic-programming optimization, not a naive top-N sort.
- `eligible_for_ranking` and `rank_index` are each assigned in exactly one place in the codebase.
- Structure QC executes strictly after subset selection, only on the selected subset.
- `structure_adjusted_score` is written by a code path that cannot modify `selection_score`, `rank_index`, or subset membership.
- Legacy runs (no `candidate_score` table) are detected explicitly and never retroactively scored.
- The `structure_status` contract has three explicit states (`not_requested`/`completed`/`engine_failed`), with a machine-readable `structure_status_reason` distinguishing a runtime/configuration failure (e.g. missing history database path) from a per-candidate engine error — no state is left ambiguous between "not requested" and "failed."
- A full UI→engine consistency gate (every editable Design Parameters field traced from the UI widget through the run snapshot to the actual engine reader function or generated external-tool command) currently reports **zero** unconnected parameters.

### B. Verified by P316 real executable end-to-end validation

The following were not just read from code but actually observed by executing a real Design Run (real Bowtie2 2.5.5, BLAST 2.16.0+, Primer3, and RNAfold 2.7.2 subprocess calls) against a synthetic genome/target fixture and inspecting the resulting database:

- Real Bowtie2, BLAST, Primer3, and RNAfold execution all completed successfully within one pipeline run.
- `candidate_score` rows were actually created (843 eligible candidates in the validation run), with `score_contract_version="weighted_score_v1"` on every row.
- The non-overlap subset-selection behavior described in Section 9 was directly observed: the single highest-`selection_score` eligible candidate (77.24) was **not** included in the selected subset, because it belonged to a cluster of mutually overlapping high-scoring candidates from which the optimization could only take one; a different (72.51), non-conflicting candidate was selected instead.
- Rank consistency: `rank_index` was confirmed to be strictly `selection_score`-descending within each target for the selected subset.
- Structure QC was confirmed not to change Rank: the `rank_index`/`selection_score` values recorded at selection time (before Structure QC ran) were compared row-by-row against the same candidates' values after Structure QC completed, for all 12 selected candidates, with zero differences.
- Results GUI values (Rank, Score, Structure QC cell) were confirmed to match the underlying database values exactly for all displayed candidates.
- Legacy/new-run coexistence was confirmed in a single application session: a real historical legacy run displayed `selection_score_display="Legacy"` for all candidates with no retroactive scoring, alongside the new run's numeric scores.
- Annotation exclusion was confirmed against real execution: 3,850 candidates were excluded for overlapping a configured `exclude_design` region, zero of which reached `eligible_for_ranking` or any downstream BLAST/Bowtie2/Primer3 step.
- Primer3 sentinel protection was confirmed against real Primer3 output: 145 candidates in the validation run had a genuine sentinel/invalid metric detected and were correctly excluded (`eval_status="invalid_primer3_metric"`), with zero sentinel-magnitude values found among the `primer3_penalty` values of candidates marked `"completed"`.

Full detail and raw counts: `docs/P316_real_run_validation.md`.

---

## Hard-filter summary table

| Stage | Quantity evaluated | Pass criterion | Failure consequence | Used in continuous score? |
|---|---|---|---|---|
| Canonical bases | base composition | A/C/G/T only | not generated | No |
| GC content | GC fraction | `gc_min_fraction ≤ GC ≤ gc_max_fraction` | not generated | No |
| Homopolymer | longest single-base run | `≤ max_homopolymer_nt` | not generated | No |
| Low complexity | dinucleotide entropy | `≥ low_complexity_entropy_min` | not generated | No (separate continuous version exists, Section 8.3) |
| Repeat motif | 2/3/4-mer copy count | below configured minimum | not generated | No |
| Annotation exclusion | overlap with `exclude_design` interval | no overlap | excluded, `reject_reason="excluded_annotation"` | No |
| Off-target (Bowtie2) | one representative full-tile's alignment hit count, one query per anchor | `≤ 1` | entire anchor (every candidate sharing it) excluded from ranking | No |
| Off-target (BLAST) | each candidate's own arm length vs. its anchor+side's BLAST-tested-safe maximum length | arm length within safe range | that candidate excluded from ranking | No |
| Primer3 validity | 8 structural metrics + 2 Tm | finite, `|value| ≤ 1e6` | excluded from ranking | No (gate only) |
| Tm range | left/right Tm | within `[tm_min, tm_max]` | excluded from ranking | No (separate continuous version exists, Section 8.1) |

## Scoring summary table

| Component | Raw quantity | Normalization | Quality direction | Default weight | Used for selection (`selection_score`)? |
|---|---|---|---|---|---|
| Tm quality | left/right Tm | piecewise-linear distance from `tm_pref` to `tm_min`/`tm_max` | 1.0 at `tm_pref`, 0.0 at boundary | 1.0 | **Yes** |
| Primer3 quality | `primer3_penalty` (sum of 8 structural metrics) | `1 − penalty/150.0`, clamped | lower penalty → higher quality | 1.0 | **Yes** |
| Repeat/complexity quality | dinucleotide Shannon entropy | `(entropy − min)/(4.0 − min)`, clamped | higher entropy → higher quality | 1.0 | **Yes** |
| Structure quality | `|min(0, MFE)|` (RNAfold/RNAstructure) | `1 − score_raw/8.0`, clamped | less stable self-structure → higher quality | 1.0 | **No** — post-selection only, feeds `structure_adjusted_score` |

## Parameter table (scientifically relevant, engine-verified)

Every parameter below was traced UI widget → working-JSON snapshot → `run_context.json` → the actual engine reader function or generated external-tool command, with zero unconnected ("class D") parameters found.

| Parameter | Default | Affects |
|---|---|---|
| Arm length min/max (nt per side) | 18 / 23 | Candidate generation |
| Gap length (nt) | 2 | Candidate generation |
| Sweep step (nt) | 1 | Candidate generation (anchor spacing) |
| GC content min/max | 35% / 65% | Hard filter |
| Max homopolymer (nt) | 4 | Hard filter |
| Low-complexity entropy min | 1.50 bits | Hard filter (+ continuous quality floor) |
| Repeat motif min repeats (2/3/4-mer) | 4 / 3 / 3 | Hard filter |
| Tm min / preferred / max | 58 / 60 / 64 °C | Hard filter + Tm quality |
| Percent identity, query coverage, max HSPs (BLAST) | 85% / 100% / 1 | Off-target screening |
| BLAST dust / soft masking | no / false | Off-target screening |
| Bowtie2 alignment mode, sensitivity preset, suppress-unaligned | end-to-end / very-sensitive / on | Off-target screening |
| Tm / Primer3 / Repeat / Structure quality weight | 1.0 each | Weighted scoring |
| Primer3 penalty reference | 150.0 | Primer3 quality normalization |
| Structure QC engine | none | Enables/disables Structure QC |
| Structure alert threshold | 3.0 kcal/mol | Structure QC display/alerting |
| Structure score reference | 8.0 kcal/mol | Structure quality normalization |
| Annotation `exclude_design` intervals | — | Candidate exclusion |

---

*This document was produced from a fresh, current-code trace performed after P310–P317 and Algorithm Audit v2 (both PASS), and cross-checked against a real executed Design Run (P316). No code, test, schema, configuration, or runtime behavior was modified while producing this document.*
