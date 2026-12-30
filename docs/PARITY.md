# BloodTex Parity Corpus and Verification Plan

Status: **NOT AT PARITY — UNVERIFIED**. Zero corpus cases have been executed against BloodTex or a reference LaTeX engine in this task. Do not claim parity until every case in [manifest.json](../tests/parity/manifest.json) passes end-to-end verification and the resulting PDF artifacts and diagnostics are inspected.

## Scope and relationship to `GOAL.md` and `docs/SPEC.md`

- [GOAL.md](../GOAL.md) records the initial project checkpoint and notes that the first milestone does not claim complete TeX Live compatibility.
- [docs/SPEC.md](./SPEC.md) divides implementation into three milestones:
  1. Core document commands, sectioning, basic text styling, labels/references, and simple page layout.
  2. Environments, math parsing, and package handling.
  3. Broader LaTeX/TeX Live compatibility, with each added feature covered by tests.
- This document defines the representative parity corpus under `tests/parity/` covering the nine normal LaTeX compiler feature categories: document commands, sectioning, text styles, environments, math, labels/references, packages, Unicode, and errors.
- Passing all 42 corpus cases establishes parity across the representative feature matrix below. True TeX Live / LaTeX2e compatibility beyond these cases (e.g., full TeX macro expansion/catcodes, BibTeX/Biber engines, MakeIndex, TikZ/PGF, raster/vector image decoders, OpenType shaping, full `babel`/`polyglossia` hyphenation and RTL bidi) must continue to expand this corpus before claiming complete TeX Live compatibility.

## Observed BloodTex baseline (preliminary isolated verification)

- [package.blood](../package.blood) still pins `anomalyco/blood 0.0.22`; that toolchain remains unverified.
- Parent-verified isolated Blood 0.0.21 scratch results across all current `.blood` files: `blood check --all-errors` passed, all 62 tests passed, and `blood build` produced `bloodtex.exe`.
- Parent-verified CLI smoke produced an 800-byte PDF with `PROCESS_EXIT=0` and `SMOKE_OK`; `(Intro) Tj` and `(Hello world.) Tj` were present, `%%EOF`/`startxref` were present, and the comment token did not leak.
- Full lint still exits `1` because environment/math/package/Unicode APIs are not wired into production code; integration is required before lint can pass.
- All 42 corpus cases remain `pending_unverified`; no corpus case or reference LaTeX run has occurred, and parity is not claimed.

## Corpus overview

Manifest: [tests/parity/manifest.json](../tests/parity/manifest.json) (42 primary `.tex` cases plus 2 local auxiliary fixtures: `included_fragment.tex` and `bloodtexdemo.sty`).

| Category | Directory | Cases | Expected exit | Focus |
| --- | --- | ---: | --- | --- |
| Document commands | `tests/parity/01_document_commands/` | 5 (+1 helper) | 0 | Class options, metadata, comments, escapes, `\input`, macros, footnotes, boxes, spacing |
| Sectioning | `tests/parity/02_sectioning/` | 4 | 0 | Full hierarchy, counters, short/starred titles, TOC depth, `\appendix`, `book` divisions |
| Text styles | `tests/parity/03_text_styles/` | 4 | 0 | Series/shape/family, nested `\emph`, group scoping, sizes, ligatures, punctuation, symbols |
| Environments | `tests/parity/04_environments/` | 5 | 0 | Nested lists, `tabular`/`\multicolumn`/`\cline`, `verbatim`/`\verb`, floats, `minipage`, `thebibliography`, custom env |
| Math | `tests/parity/05_math/` | 5 | 0 | Inline/display delimiters, fractions/roots/delimiters, Greek/operators/fonts/accents, `amsmath` alignment/matrices, `amsthm` |
| Labels & references | `tests/parity/06_labels_references/` | 3 | 0 | Forward/backward `\ref`/`\pageref`/`\eqref`, `\cite` & `hyperref`, undefined/duplicate label warnings |
| Packages | `tests/parity/07_packages/` | 4 (+1 `.sty`) | 0 | `geometry`, `fancyhdr`, `booktabs`, `enumitem`, `multirow`, `xcolor`, `graphicx` (draft + transforms), `listings`, local `.sty` |
| Unicode | `tests/parity/08_unicode/` | 4 | 0 | Latin diacritics & accent macros, smart punctuation/currency, multilingual scripts (Greek/Cyrillic/Hebrew/Arabic/Devanagari/CJK), UTF-8 columns |
| Errors | `tests/parity/09_errors/` | 8 | nonzero | Unclosed/stray braces, unmatched `$`, mismatched env, undefined macro, missing `.sty`, missing `\begin{document}`, missing `\input` |

**Total: 42 primary corpus cases (34 positive, 8 negative).**

### Deferred asset & edge-case coverage to add next

These areas are explicitly noted as follow-on corpus additions beyond the initial 42-case manifest:

- Real embedded raster and vector images via `\includegraphics` (PNG, JPEG, PDF XObject embedding) without `[draft]`.
- External bibliography toolchains (`.bib` with BibTeX / Biber) and index generation (`makeindex`).
- Vector drawing packages (`tikz`, `pgfplots`).
- UTF-8 BOM stripping and CRLF (`\r\n`) line-ending normalization tests (kept separate from LF `.tex` fixtures to avoid editor rewriting).
- Mismatched math delimiter pairs (`\[ x + y \)` and `$x + y\]`), unclosed `\verb`, malformed `tabular` column specs, and cyclic `\input` / package dependency detection.

## Exact verification plan

Every command below is **planned and not yet executed**. Never record a case as passing without capturing actual stdout, stderr, exit code, and PDF inspection output.

### Stage 1 — Blood toolchain and unit/lint checks

Wait for the verified Windows Blood `0.0.22` extraction under `$env:TEMP\opencode\bloodtex-tools` to complete, then run from the repository root (PowerShell):

```powershell
$Blood = "$env:TEMP\opencode\bloodtex-tools\blood.exe" # adjust to actual extracted path
& $Blood --version
& $Blood check
& $Blood lint
& $Blood test
& $Blood build
```

All five commands must exit `0` and `$Blood --version` must confirm `0.0.22`. Record the exact executable path produced by `blood build` (referred to below as `$BloodTex`).

### Stage 2 — Run BloodTex over every corpus case

For each entry in `tests/parity/manifest.json`:

1. Create a clean scratch output directory (e.g., `out/parity/<case-id>/`) so auxiliary files (`.aux`, `.toc`, `.lof`, `.lot`) never leak between cases.
2. Run `$BloodTex` with working directory set to the `.tex` file's parent directory (so `included_fragment.tex` and `bloodtexdemo.sty` resolve naturally as in standard LaTeX), passing the input filename and explicit output PDF path (adjust CLI flags to match the final `bloodtex.main` CLI contract once implemented):
   - Multi-pass cases (`passes_required: 2`): invoke `$BloodTex` twice (or confirm `$BloodTex` internally converges across passes) and verify the second pass produces zero unresolved reference warnings (except `ref-03-undefined-and-duplicate`, which intentionally retains `??`/`[?]` warnings).
3. Assert process exit status:
   - `expected_exit: "zero"` -> exit code `0`, output PDF file exists and is non-empty.
   - `expected_exit: "nonzero"` -> exit code `!= 0`, stderr/stdout includes source filename, expected line number (and column where specified in `assertions.expected_line`/`expected_column`), and every token in `assertions.required_diagnostics`; no corrupt final PDF left behind.
4. For positive cases, validate the produced PDF artifact:
   - Structural validity: starts with `%PDF-`, ends with `%%EOF`, xref/trailer parses cleanly with `pdfinfo` / `qpdf --check` (when available).
   - Page count and paper size match `assertions.min_pages` and `assertions.page_size` (where specified).
   - Extracted text (e.g., via `pdftotext <out.pdf> -` or equivalent PDF text extractor) contains every string in `assertions.required_text` and contains zero strings from `assertions.absent_text` (ensuring raw unexpanded macros, comment bodies, and unresolved placeholders do not leak).
   - Layout spot check: visually inspect rendered page images (e.g., via `pdftoppm -png`) for typography, bold/italic/mono/size differentiation, math layout, tables, headers/footers, float placement, and Unicode glyph rendering.

### Stage 3 — Reference LaTeX oracle comparison (when TeX Live / MiKTeX is available)

If a standard TeX distribution is installed on the verification machine, run each corpus case into a separate `out/reference/<case-id>/` directory:

- For `reference_engine: "pdflatex"`:
  ```powershell
  pdflatex -interaction=nonstopmode -halt-on-error -output-directory <out_dir> <file.tex>
  ```
  Run twice when `passes_required` is `2`.
- For `reference_engine: "xelatex"` (Unicode cases `uni-01`..`uni-04`):
  ```powershell
  xelatex -interaction=nonstopmode -halt-on-error -output-directory <out_dir> <file.tex>
  ```
  Note: `uni-03-multilingual-scripts.tex` uses raw UTF-8 across Greek, Cyrillic, Hebrew, Arabic, Devanagari, and CJK. With default Latin Modern fonts, `xelatex` alone will log missing-glyph warnings unless appropriate Unicode fonts (via `fontspec`/script fonts) are installed and selected in a reference wrapper; BloodTex itself must ingest UTF-8 natively without dropping code points.
- Compare BloodTex against the reference oracle on:
  - exit status agreement (pass vs nonzero fail; warning-only exit 0 for `ref-03-undefined-and-duplicate`),
  - page count (exact or justified layout difference documented),
  - normalized extracted text parity (headings, numbering, cross-references, citations, table cells, math tokens, Unicode strings),
  - rendered PDF layout fidelity (side-by-side PNG inspection).

### Stage 4 — Manifest self-validation (does not test BloodTex)

To check that `tests/parity/manifest.json` stays structurally consistent with the files on disk:

```powershell
$m = Get-Content .\tests\parity\manifest.json -Raw | ConvertFrom-Json
$m.cases.Count -eq $m.total_cases
($m.cases.id | Sort-Object -Unique).Count -eq $m.total_cases
$m.cases | ForEach-Object { if (-not (Test-Path (Join-Path . $_.file))) { "MISSING: $($_.file)" } }
```

## Acceptance criteria for declaring parity

Parity may be marked achieved **only** when:

1. `blood --version` (`0.0.22`), `blood check`, `blood lint`, `blood test`, and `blood build` all pass with captured command output.
2. Every one of the 42 cases in `tests/parity/manifest.json` passes Stage 2 (exit code, PDF validity, text/negative-text assertions, diagnostic line checks, and visual rendering inspection).
3. Any cases where BloodTex differs from Stage 3 reference LaTeX output are either fixed or explicitly resolved in the specification before updating `status` fields or setting `parity_claimed: true`.
