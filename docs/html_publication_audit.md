# HTML publication audit for GitHub Pages

## Scope

Audited files:

- `index.html`
- `algorithm_description_for_experimental_researchers_en.html`
- `algorithm_description_for_experimental_researchers_ja.html`

Source basis:

- canonical English Markdown
- corresponding Japanese Markdown
- Algorithm Audit v2 / P316 / P317 contracts already reflected in those documents

## Result

**PASS for GitHub Pages-style static hosting.**

## Checks performed

### HTML structure

- HTML5 doctype present
- UTF-8 charset declared
- responsive viewport declared
- exactly one top-level `<h1>` in each language page
- heading IDs generated without duplicates
- semantic `<main>` and table-of-contents `<nav>` present
- skip-to-content link present on both language pages
- tables rendered as HTML tables inside horizontally scrollable wrappers
- code blocks preserved
- print CSS included

### Navigation

- English ↔ Japanese relative links resolve
- both language pages link back to `index.html`
- `index.html` links to both language pages
- no broken relative links detected in the generated three-file set

### Dependency audit

- no external JavaScript
- no external stylesheet dependency
- CSS is self-contained in each HTML document
- therefore the pages do not depend on third-party CDNs for layout or behavior

### Cross-language contract checks

Both language pages contain the key current implementation contracts:

- `selection_score`
- `structure_adjusted_score`
- `weighted_score_v1`
- Bowtie2 representative full-tile screening
- legacy-run handling
- P316 validation provenance

### GitHub publication note

These files are suitable as static pages for **GitHub Pages** or another static web host.

If they are merely committed to a normal GitHub repository and opened through the repository file browser, the Markdown files remain the better human-readable documentation format. The HTML files should be published through a static-site path such as GitHub Pages if the intent is to present them as web pages.

## Remaining manual review recommended before publication

Automated structural/content-contract checks passed. Before public release, perform one browser visual review of:

- desktop layout
- mobile-width layout
- long tables
- long code blocks
- Japanese line wrapping
- language-switch navigation
- print/PDF appearance if that is an intended use

No application code, schemas, tests, or runtime configuration were changed when generating these HTML files.
