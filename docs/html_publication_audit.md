# HTML publication audit for GitHub Pages

## Scope

Audited files (current v2.0.0 release tree, commit `d37161d15112d9f16bc5d0a6b90fbab12bb5c132`, tag `v2.0.0`):

- `docs/index.html`
- `docs/algorithm_description_for_experimental_researchers_en.html`

Both files are **English-only** and currently byte-identical: `index.html` serves as the site's landing/entry page and mirrors the English algorithm description document exactly.

> **Correction note (P320):** an earlier draft of this audit also listed a Japanese-language page (`algorithm_description_for_experimental_researchers_ja.html`). That file does not exist anywhere in the current working tree or release commit (`git log`/`find` confirm no `_ja.html` was ever committed to `v2.0.0`). This document has been corrected to describe the actual, English-only two-file publication set. No Japanese-language HTML page is part of this release's publication scope.

Source basis:

- canonical English Markdown (`docs/algorithm_description_for_experimental_researchers.md`)
- Algorithm Audit v2 / P316 / P317 contracts already reflected in that document

## 1. HTML publication readiness

- [x] `docs/index.html` exists
- [x] English-only (no other-language content page in the current set)
- [x] self-contained: no external JavaScript, no external stylesheet dependency; CSS is inlined in each document, so the pages do not depend on third-party CDNs for layout or behavior
- [x] required algorithm terminology present in both pages: `selection_score`, `structure_adjusted_score`, `weighted_score_v1`, Bowtie2 representative full-tile screening, legacy-run handling, P316 validation provenance
- [x] `docs/index.html` and `docs/algorithm_description_for_experimental_researchers_en.html` are content-synchronized (currently byte-identical -- confirmed via `diff`)
- [x] structural audit: **PASS** (see "Structural/content checks" below)

**Readiness result: PASS.** The HTML documentation itself is publication-ready.

## 2. Current deployment status

- GitHub Pages deployment: **DEFERRED**
- HTML readiness: **PASS**
- Pages publication: **NOT YET ENABLED**

**Reason:** this is not a documentation or content failure. Attempting to enable GitHub Pages for this repository (`cricket-neuroethology-lab/split-probe-designer`, currently **PRIVATE**) returned:

```
HTTP 422: "Your current plan does not support GitHub Pages for this repository."
```

This is a GitHub plan + private-repository restriction, unrelated to the readiness of the HTML documentation itself. The documentation passed every structural and content check above; only the hosting step is currently blocked.

## 3. Explicit policy

- The `split-probe-designer` repository remains **PRIVATE** at this time.
- The repository will **not** be made public solely to enable GitHub Pages.
- Repository ownership will **not** be changed solely to enable GitHub Pages.
- GitHub Pages publication is deferred and becomes a publication-checklist item for any future, separately-made decision to make the repository public.

## 4. Future public-release activation procedure

If and when a separate decision is made to make the repository public, perform the following:

**a. Publication safety audit** -- before changing visibility, check for:
   - secrets
   - credentials/tokens
   - personal/local file paths
   - private/internal data
   - unintended binary/generated assets
   - commit-history exposure of any of the above

**b.** Change repository visibility to public.

**c.** Configure GitHub Pages source: branch = `main`, path = `/docs`.

**d.** Re-audit the published URL:
   - HTTP 200
   - `docs/index.html`-equivalent page renders
   - English-only
   - table of contents / navigation present
   - `selection_score`
   - `structure_adjusted_score`
   - `weighted_score_v1`
   - responsive layout
   - no broken internal anchors
   - no unintended Japanese-page links
   - no external-dependency regression

**e.** Update release notes / README / documentation with the Pages URL as needed.

## 5. Status wording

Use:

> "GitHub Pages publication is intentionally deferred while the repository remains private under the current GitHub plan. The English HTML documentation is publication-ready and will be reconsidered when the repository is made public."

Do **not** describe this as "Pages failed" -- the deployment attempt correctly identified a plan/visibility restriction, not a defect in the documentation.

---

## Structural/content checks (from the original HTML audit pass, still applicable)

### HTML structure

- HTML5 doctype present
- UTF-8 charset declared
- responsive viewport declared
- exactly one top-level `<h1>`
- heading IDs generated without duplicates
- semantic `<main>` and table-of-contents `<nav>` present
- skip-to-content link present
- tables rendered as HTML tables inside horizontally scrollable wrappers
- code blocks preserved
- print CSS included

### Navigation

- `index.html` and the English algorithm description page are the same content (index.html mirrors it as the landing page)
- no broken relative links detected in the two-file set

### Dependency audit

- no external JavaScript
- no external stylesheet dependency
- CSS is self-contained in each HTML document

### Content contract checks

The page(s) contain the key current implementation contracts:

- `selection_score`
- `structure_adjusted_score`
- `weighted_score_v1`
- Bowtie2 representative full-tile screening
- legacy-run handling
- P316 validation provenance

### GitHub publication note

These files are suitable as static pages for **GitHub Pages** or another static web host once hosting is enabled (see Section 4 above for the activation procedure). If they are merely committed to a normal GitHub repository and opened through the repository file browser, the Markdown source (`docs/algorithm_description_for_experimental_researchers.md`) remains the better human-readable documentation format; the HTML files are intended to be published through a static-site path such as GitHub Pages.

## Remaining manual review recommended before publication

Automated structural/content-contract checks passed. Before public release, perform one browser visual review of:

- desktop layout
- mobile-width layout
- long tables
- long code blocks
- print/PDF appearance if that is an intended use

No application code, schemas, tests, or runtime configuration were changed when generating these HTML files or when producing this status update. This document reflects documentation-readiness and deployment/process status only.
