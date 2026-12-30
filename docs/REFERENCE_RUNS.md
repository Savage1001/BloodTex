# BloodTex Reference LaTeX Oracle Runs

Status: **UNVERIFIED — NOT AT PARITY**. All 42 parity cases in [manifest.json](../tests/parity/manifest.json) remain unmodified (`parity_claimed: false`, `corpus_verified: false`). Blood `0.0.22` minimal toolchain verification passed prior to this run, while **full Blood `0.0.22` project verification and corpus parity remain pending and unverified**. `qpdf` was **not** discovered, probed, or executed.

## Runner Script

- Script: [tests/run_reference.ps1](../tests/run_reference.ps1)
- Compatibility: Windows PowerShell `5.1`, `Set-StrictMode -Version Latest`, pure ASCII (`NON_ASCII_BYTES=0`). Parent hardening recheck: `run_reference.ps1` AST tokens `12328`, errors `0`; `reference_runner_diagnostics_selftest.ps1` AST tokens `2072`, errors `0`; both have `NON_ASCII_BYTES=0`.
- Engine routing: `pdflatex` for ordinary cases (38 cases) and `xelatex` for `uni-01` through `uni-04` (4 cases), verified against `manifest.json` `reference_engine`.
- Isolation: stages each case and any declared `auxiliary_files` (`included_fragment.tex`, `bloodtexdemo.sty`) into `out/reference/<case-id>/work/`, runs with `WorkingDirectory = out/reference/<case-id>/work/`, and writes outputs to `out/reference/<case-id>/`. Source directories under `tests/parity/` remain clean (`STRAY_COUNT=0`).
- Safety flags passed to MiKTeX on every pass:
  - `-interaction=nonstopmode`
  - `-halt-on-error`
  - `-disable-installer` (prevents automatic package installation and interactive GUI prompts; `[MPM]AutoInstall` is `2` on this host, and an earlier read-only `kpsewhich amsthm.sty` check stalled until canceled)
  - `-disable-write18` (disables shell escapes)
  - `-output-directory=<out\reference\<case-id>>`
  - Closed `stdin`, redirected UTF-8 `stdout`/`stderr`, bounded per-pass timeout (`-TimeoutSeconds`, default `60`, run with `45`).
- PDF inspection (no `qpdf`):
  - Built-in checks: non-empty file, `%PDF-x.y` header, `%%EOF` marker, `startxref`, traditional 20-byte `xref` table validation (including `/Root` and `/Pages` `/Count`), PDF 1.5+ `/Type /XRef` stream and `/Type /ObjStm` detection, `/Subtype /Link` and `/Type /Outlines` markers, and PNG signature + `IHDR` dimensions for rasterized pages.
  - Poppler `26.09.0`: `pdfinfo`, `pdftotext -enc UTF-8`, and `pdftoppm -png -r 100`.
  - `qpdf`: recorded as `DISABLED_NOT_EXECUTED` (`qpdf_used: false`).

### Usage

```powershell
# Manifest integrity and tool discovery check (never probes qpdf)
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tests\run_reference.ps1 -ValidateManifestOnly

# Dry run across all 42 cases
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tests\run_reference.ps1 -DryRun

# Execute all 42 reference cases into isolated out/reference/
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tests\run_reference.ps1 -TimeoutSeconds 45

# Optional subset filters (comma-separated lists supported under -File)
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tests\run_reference.ps1 -CaseId doc-01-minimal-article,uni-01-latin-diacritics
```

## Tools Executed

| Tool | Path | Version |
| --- | --- | --- |
| `pdflatex` | `$env:LOCALAPPDATA\Programs\MiKTeX\miktex\bin\x64\pdflatex.exe` | `MiKTeX-pdfTeX 4.23 (MiKTeX 25.12)` |
| `xelatex` | `$env:LOCALAPPDATA\Programs\MiKTeX\miktex\bin\x64\xelatex.exe` | `MiKTeX-XeTeX 4.16 (MiKTeX 25.12)` |
| `pdfinfo` | `$env:LOCALAPPDATA\Microsoft\WinGet\Packages\oschwartz10612.Poppler_Microsoft.Winget.Source_8wekyb3d8bbwe\poppler-26.09.0\Library\bin\pdfinfo.exe` | `pdfinfo version 26.09.0` |
| `pdftotext` | `$env:LOCALAPPDATA\Microsoft\WinGet\Packages\oschwartz10612.Poppler_Microsoft.Winget.Source_8wekyb3d8bbwe\poppler-26.09.0\Library\bin\pdftotext.exe` | `pdftotext version 26.09.0` |
| `pdftoppm` | `$env:LOCALAPPDATA\Microsoft\WinGet\Packages\oschwartz10612.Poppler_Microsoft.Winget.Source_8wekyb3d8bbwe\poppler-26.09.0\Library\bin\pdftoppm.exe` | `pdftoppm version 26.09.0` |
| `qpdf` | `DISABLED_NOT_EXECUTED` | `SKIPPED_BY_POLICY` |

## Pre-run MiKTeX Package Check (Read-Only Filesystem Lookup)

Under `$env:LOCALAPPDATA\Programs\MiKTeX\tex`:

- Present: `amsmath.sty`, `amssymb.sty`, `hyperref.sty`, `xcolor.sty`, `graphicx.sty`, `listings.sty`, `fontspec.sty`.
- Absent on disk: `amsthm.sty`, `booktabs.sty`, `enumitem.sty`, `multirow.sty`, `geometry.sty`, `fancyhdr.sty` (and during compilation `hyperref.sty` also hit missing `kvsetkeys.sty`).

## Executed Run Summary (All 42 Cases)

- Generated (UTC): `2026-12-25T02:09:12.1113251Z`
- Mode: `execute` (`FULL_RUN_EXIT=1` due to non-`passed` oracle buckets below)
- Duration: `34s`
- Reports: `out/reference/results.json`, `out/reference/results.md`
- Manifest SHA-256 (before and after): `60b252ece2e4caa1e72f793a0546168531f1906b5dab22143e677d9b4ce4a485` (`manifest_unchanged=True`)
- Flags: `parity_claimed=false`, `corpus_verified=false`, `blood_022_full_project_verified=false`, `qpdf_used=false`

| Bucket | Count |
| --- | ---: |
| `manifest_total` / `selected` / `executed` | `42` / `42` / `42` |
| `passed` | `28` |
| `assertion_mismatch` | `9` |
| `missing_package` | `4` |
| `compile_failed` | `0` |
| `pdf_check_failed` | `0` |
| `unexpected_exit` | `1` |

### Artifact Integrity Verification

- Stray generated files under `tests/parity/`: `0` (`.aux`, `.log`, `.pdf`, `.toc`, `.lof`, `.lot`, `.out`, `.png`).
- Isolated artifacts under `out/reference/`:
  - PDFs: `31` (`30` from positive cases + `1` emitted by `err-01-unclosed-brace` because `pdflatex` exited `0`).
  - `pdfinfo.txt`: `30` (all `30` positive PDFs passed `pdfinfo`).
  - `extracted_text.txt`: `30` (all `30` positive PDFs passed `pdftotext -enc UTF-8`).
  - Rendered PNGs (`pdftoppm -png -r 100`): `55` valid PNGs across all `30` positive PDFs (every PNG passed signature and `IHDR` checks and matched PDF page counts).
  - Built-in XRef validation: `26/26` `pdflatex` PDFs used traditional `xref` tables and passed validation; `4/4` `xelatex` PDFs (`uni-01`..`uni-04`) used PDF 1.5 `/Type /XRef` streams (unverified by `qpdf` because `qpdf` is disabled).
  - Negative cases `err-02` through `err-08`: `0` PDFs produced.

### Visual Spot Checks (`pdftoppm` PNGs)

Direct visual inspection is **PENDING**: vision capabilities are disabled in the parent harness, so the delegate's earlier visual descriptions are not treated as independently verified. The PNGs remain available for later inspection:

- `pkg-03-listings-xcolor/pages/page-1.png`
- `uni-01-latin-diacritics/pages/page-1.png`

Parent-independent validation instead confirmed `pdfinfo` and `pdftotext` exit `0` for all 31 PDFs and PNG signature/IHDR checks for all 55 PNGs; these are structural/text checks, not visual inspection.

## Analysis of Non-`passed` Cases (14 of 42)

### Missing MiKTeX Packages Under `-disable-installer` (4 cases)

| Case | Missing `.sty` | Detail |
| --- | --- | --- |
| `math-05-theorem-proof-math` | `amsthm.sty` | Pass 1/2 exited `1`; pass 2 skipped. |
| `ref-02-citations-and-hyperref` | `kvsetkeys.sty` | `hyperref.sty` is installed, but `\RequirePackage{kvsetkeys}[2007/09/29]` failed on pass 1/2 (exit `1`); pass 2 skipped. |
| `pkg-01-geometry-fancyhdr` | `geometry.sty` | Pass 1/1 exited `1` (`fancyhdr.sty` is also absent on disk). |
| `pkg-02-booktabs-enumitem` | `booktabs.sty` | Pass 1/1 exited `1` (`enumitem.sty` and `multirow.sty` are also absent on disk). |

### Reference Engine / Default Font / Extractor Differences (9 `assertion_mismatch` + 1 `unexpected_exit`)

| Case | Status | Observed Real Behavior |
| --- | --- | --- |
| `doc-01-minimal-article` | `assertion_mismatch` | Compiled 3 pages cleanly (`table` xref valid), but MiKTeX 25.12 produced A4 (`595.276x841.89 pt`) instead of `letter` (`612x792 pt`) because `article.cls` alone does not set pdfTeX `\pdfpagewidth`/`\pdfpageheight` (contrast `pkg-03` and `pkg-04`, which output `612x792 pt`). Also, under default OT1 `cmr10`, `\_` is drawn as a rule rather than a glyph, so `pdftotext` extracted `% $ & # { }` without `_`. |
| `sty-01-font-series-shape-family` | `assertion_mismatch` | `pdftotext` wrapped `"outer inner outer\nagain."` across a line break; matched after whitespace normalization. |
| `sty-03-spacing-ligatures-breaks` | `assertion_mismatch` | `pdftotext` extracted `f ilament` (space introduced at italic correction `\/` in `\textit{f\/}ilament`) instead of `filament`. |
| `pkg-03-listings-xcolor` | `assertion_mismatch` | Visual PNG is accurate, but `pdftotext` split `\rotatebox` text (`ted` / `, Rota .`) and inserted monospace spacing in listings (`def greet ( name ):`). |
| `uni-02-punctuation-and-symbols` | `assertion_mismatch` | `xelatex` default Latin Modern logged `1` missing character: `₹` (`[lmroman10-regular]`). |
| `uni-03-multilingual-scripts` | `assertion_mismatch` | `xelatex` default Latin Modern logged `71` missing characters across Greek (except `Ε`), Cyrillic, Hebrew, Arabic, Devanagari, and CJK; `pdftotext` returned replacement characters. Matches the font caveat noted in `docs/PARITY.md` and `docs/REFERENCE.md`. |
| `uni-04-utf8-columns-and-identifiers` | `assertion_mismatch` | `xelatex` ran 2/2 passes and exited `0`, logging `7` missing characters: `概`, `要` (`lmroman12-bold`), `α`, `β` (`cmmi10`), and `日`, `本`, `語` (`lmroman10-regular`). `café`, `résumé`, `Section 1`, and comment suppression worked. |
| `err-01-unclosed-brace` | `unexpected_exit` | Standard `pdflatex` exited **`0`**, emitted a 1-page PDF (`14,707` bytes), and logged `(\end occurred inside a group at level 1)` plus `### simple group (level 1) entered at line 4 ({)` rather than halting with nonzero exit. |
| `err-03-unmatched-math-delimiter` | `assertion_mismatch` | `pdflatex` exited `1` with no PDF, reporting `! Missing $ inserted.` at `l.5 \end{document}` rather than opener line `4` col `22`. |
| `err-06-missing-package` | `assertion_mismatch` | `pdflatex` exited `1` with no PDF, reporting `! LaTeX Error: File 'bloodtex_nonexistent_package.sty' not found.` and halting at `l.3 ^^M` rather than line `2` col `1`. |

Notable `passed` cases:

- `ref-03-undefined-and-duplicate`: exited `0` across 2/2 passes and emitted all 4 expected warnings (`dup:id` multiply defined, `missing:label`, `missing:page`, `missing:key`).
- `pkg-04-local-sty-package`: resolved staged `bloodtexdemo.sty` from `work/` and produced a valid 1-page `612x792 pt` PDF.
- `err-02`, `err-04`, `err-05`, `err-07`, `err-08`: exited `1`, produced no PDF, matched all required diagnostic tokens, and reported the expected line via TeX's `l.<line>` syntax (without column numbers).

## Full 42-Case Reference Table

| ID | Engine | Expected Exit | Passes (run/req) | Exit Codes | Status | Pages | Size (pt) | XRef | PNGs | Missing Chars | Details |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | ---: | --- |
| `doc-01-minimal-article` | pdflatex | zero | 1/1 | 0 | assertion_mismatch | 3 | 595.276x841.89 | table | 3/ok | 0 | Expected page_size 'letter' (~612x792 pt), got 595.276x841.89 pt.; Missing required_text: '% $ & # _ { }' |
| `doc-02-title-metadata` | pdflatex | zero | 2/2 | 0,0 | passed | 1 | 595.276x841.89 | table | 1/ok | 0 | |
| `doc-03-report-class` | pdflatex | zero | 2/2 | 0,0 | passed | 12 | 595.276x841.89 | table | 12/ok | 0 | |
| `doc-04-input-and-include` | pdflatex | zero | 1/1 | 0 | passed | 1 | 595.276x841.89 | table | 1/ok | 0 | |
| `doc-05-footnotes-and-margins` | pdflatex | zero | 1/1 | 0 | passed | 1 | 595.276x841.89 | table | 1/ok | 0 | |
| `sec-01-article-hierarchy` | pdflatex | zero | 2/2 | 0,0 | passed | 1 | 595.276x841.89 | table | 1/ok | 0 | |
| `sec-02-unnumbered-and-toc` | pdflatex | zero | 2/2 | 0,0 | passed | 1 | 595.276x841.89 | table | 1/ok | 0 | |
| `sec-03-appendix-numbering` | pdflatex | zero | 2/2 | 0,0 | passed | 1 | 595.276x841.89 | table | 1/ok | 0 | |
| `sec-04-book-divisions` | pdflatex | zero | 2/2 | 0,0 | passed | 11 | 595.276x841.89 | table | 11/ok | 0 | |
| `sty-01-font-series-shape-family` | pdflatex | zero | 1/1 | 0 | assertion_mismatch | 1 | 595.276x841.89 | table | 1/ok | 0 | Missing exact required_text: 'outer inner outer again' (matched only after ligature/NBSP/whitespace normalization). |
| `sty-02-font-sizes` | pdflatex | zero | 1/1 | 0 | passed | 1 | 595.276x841.89 | table | 1/ok | 0 | |
| `sty-03-spacing-ligatures-breaks` | pdflatex | zero | 1/1 | 0 | assertion_mismatch | 1 | 595.276x841.89 | table | 1/ok | 0 | Missing required_text: 'filament' (`f ilament` extracted) |
| `sty-04-nesting-and-grouping` | pdflatex | zero | 1/1 | 0 | passed | 1 | 595.276x841.89 | table | 1/ok | 0 | |
| `env-01-lists` | pdflatex | zero | 1/1 | 0 | passed | 1 | 595.276x841.89 | table | 1/ok | 0 | |
| `env-02-tabular` | pdflatex | zero | 1/1 | 0 | passed | 1 | 595.276x841.89 | table | 1/ok | 0 | |
| `env-03-verbatim-and-quotes` | pdflatex | zero | 1/1 | 0 | passed | 1 | 595.276x841.89 | table | 1/ok | 0 | |
| `env-04-floats` | pdflatex | zero | 2/2 | 0,0 | passed | 1 | 595.276x841.89 | table | 1/ok | 0 | |
| `env-05-theorems-and-custom` | pdflatex | zero | 2/2 | 0,0 | passed | 2 | 595.276x841.89 | table | 2/ok | 0 | |
| `math-01-inline-and-display` | pdflatex | zero | 1/1 | 0 | passed | 1 | 595.276x841.89 | table | 1/ok | 0 | |
| `math-02-fractions-roots-delims` | pdflatex | zero | 1/1 | 0 | passed | 1 | 595.276x841.89 | table | 1/ok | 0 | |
| `math-03-symbols-greek-operators` | pdflatex | zero | 1/1 | 0 | passed | 1 | 595.276x841.89 | table | 1/ok | 0 | |
| `math-04-matrices-and-alignment` | pdflatex | zero | 1/1 | 0 | passed | 1 | 595.276x841.89 | table | 1/ok | 0 | |
| `math-05-theorem-proof-math` | pdflatex | zero | 1/2 | 1 | missing_package | - | - | - | - | 0 | Missing `amsthm.sty` under `-disable-installer`; pass 2 skipped. |
| `ref-01-forward-and-backward` | pdflatex | zero | 2/2 | 0,0 | passed | 2 | 595.276x841.89 | table | 2/ok | 0 | |
| `ref-02-citations-and-hyperref` | pdflatex | zero | 1/2 | 1 | missing_package | - | - | - | - | 0 | Missing `kvsetkeys.sty` under `-disable-installer`; pass 2 skipped. |
| `ref-03-undefined-and-duplicate` | pdflatex | zero | 2/2 | 0,0 | passed | 1 | 595.276x841.89 | table | 1/ok | 0 | |
| `pkg-01-geometry-fancyhdr` | pdflatex | zero | 1/1 | 1 | missing_package | - | - | - | - | 0 | Missing `geometry.sty` under `-disable-installer`. |
| `pkg-02-booktabs-enumitem` | pdflatex | zero | 1/1 | 1 | missing_package | - | - | - | - | 0 | Missing `booktabs.sty` under `-disable-installer`. |
| `pkg-03-listings-xcolor` | pdflatex | zero | 1/1 | 0 | assertion_mismatch | 1 | 612x792 | table | 1/ok | 0 | `pdftotext` split rotated/listing text (`Rotated`, `def greet(name):`). |
| `pkg-04-local-sty-package` | pdflatex | zero | 1/1 | 0 | passed | 1 | 612x792 | table | 1/ok | 0 | |
| `uni-01-latin-diacritics` | xelatex | zero | 1/1 | 0 | passed | 1 | 595.28x841.89 | stream | 1/ok | 0 | XRef stream check skipped (`qpdf` not run). |
| `uni-02-punctuation-and-symbols` | xelatex | zero | 1/1 | 0 | assertion_mismatch | 1 | 595.28x841.89 | stream | 1/ok | 1 | Missing `₹` in default Latin Modern; XRef stream check skipped (`qpdf` not run). |
| `uni-03-multilingual-scripts` | xelatex | zero | 1/1 | 0 | assertion_mismatch | 1 | 595.28x841.89 | stream | 1/ok | 71 | Missing 71 glyphs in default Latin Modern; XRef stream check skipped (`qpdf` not run). |
| `uni-04-utf8-columns-and-identifiers` | xelatex | zero | 2/2 | 0,0 | assertion_mismatch | 1 | 595.28x841.89 | stream | 1/ok | 7 | Missing `概`, `要`, `α`, `β`, `日`, `本`, `語`; XRef stream check skipped (`qpdf` not run). |
| `err-01-unclosed-brace` | pdflatex | nonzero | 1/1 | 0 | unexpected_exit | - | - | - | - | 0 | Exited `0`, left `unclosed_brace.pdf`, logged group opened at line 4. |
| `err-02-unexpected-close-brace` | pdflatex | nonzero | 1/1 | 1 | passed | - | - | - | - | 0 | NOTE: TeX reported `l.4` (no column 19). |
| `err-03-unmatched-math-delimiter` | pdflatex | nonzero | 1/1 | 1 | assertion_mismatch | - | - | - | - | 0 | Halted at `l.5 \end{document}` (not opener line 4 col 22). |
| `err-04-mismatched-environment` | pdflatex | nonzero | 1/1 | 1 | passed | - | - | - | - | 0 | NOTE: TeX reported `l.6` (no column 1). |
| `err-05-undefined-control-sequence` | pdflatex | nonzero | 1/1 | 1 | passed | - | - | - | - | 0 | NOTE: TeX reported `l.4` (no column 11). |
| `err-06-missing-package` | pdflatex | nonzero | 1/1 | 1 | assertion_mismatch | - | - | - | - | 0 | Halted at `l.3 ^^M` (not line 2 col 1). |
| `err-07-missing-begin-document` | pdflatex | nonzero | 1/1 | 1 | passed | - | - | - | - | 0 | NOTE: TeX reported `l.3` (no column 1). |
| `err-08-missing-input-file` | pdflatex | nonzero | 1/1 | 1 | passed | - | - | - | - | 0 | NOTE: TeX reported `l.4` (no column 1). |

## Remaining Gates Before Any Parity Claim

1. Full Blood `0.0.22` project verification (`check`, `lint`, `test`, `build`) and BloodTex execution against all 42 corpus cases remain pending.
2. Re-run `math-05`, `ref-02`, `pkg-01`, and `pkg-02` only after explicit approval to install missing MiKTeX packages (`amscls`/`amsthm`, `kvsetkeys`, `geometry`, `fancyhdr`, `booktabs`, `enumitem`, `multirow`).
3. For `uni-02`..`uni-04`, an optional reference wrapper selecting Unicode/math fonts via `fontspec`/`unicode-math` is needed if visual/text reference coverage for `₹`, Greek/Cyrillic/Hebrew/Arabic/Devanagari/CJK, and math `α`/`β` is desired without altering the unmodified corpus fixtures.
4. Reference-runner XRef-stream/qpdf policy classification remains deferred; parent `qpdf --check` structural checks are recorded separately and do not alter `qpdf_used=false` or claim visual/parity verification.
5. `tests/parity/manifest.json` must keep `parity_claimed: false` and `pending_unverified` case statuses until full BloodTex vs. reference comparisons pass.

## Diagnostic hardening update (parent verified)

- [tests/run_reference.ps1](../tests/run_reference.ps1) now requires expected line/column context for bare numeric diagnostic tokens and uses conservative 79-column TeX wrap joining instead of stripping every newline.
- [tests/reference_runner_diagnostics_selftest.ps1](../tests/reference_runner_diagnostics_selftest.ps1) passed `37/37` synthetic cases; parent AST checks reported zero errors and zero non-ASCII bytes for both scripts. Manifest validation and the three-case dry run also passed.
- The parent real subset reproduced `err-01-unclosed-brace` as `unexpected_exit`, and `err-03-unmatched-math-delimiter`/`err-06-missing-package` as single line/column `assertion_mismatch` results. The runner exit `1` is expected because these reference behaviors do not match the manifest; `parity_claimed=false` and `corpus_verified=false` remain unchanged.
- Deferred: XRef-stream/qpdf policy classification, other runner hardening items, Blood 0.0.22 full-project verification, and BloodTex parity. The parent full 42-case explicit-path rerun is recorded below.

## Parent explicit-path full 42-case rerun

- Explicit MiKTeX and Poppler paths passed read-only `-ValidateManifestOnly`; the hardened runner executed all 42 cases into `$env:TEMP\bloodtex-reference-explicit-parent\run-01` with `-TimeoutSeconds 45`. Runner exit `1` is expected for the non-passed oracle buckets.
- Results matched the baseline: `selected=42 executed=42 passed=28 assertion_mismatch=9 missing_package=4 compile_failed=0 pdf_check_failed=0 unexpected_exit=1`; `parity_claimed=false`, `corpus_verified=false`, `blood_022_full_project_verified=false`, and `qpdf_used=false` remained unchanged.
- Reports: `$env:TEMP\bloodtex-reference-explicit-parent\run-01\results.json` and `$env:TEMP\bloodtex-reference-explicit-parent\run-01\results.md`.
- Manifest SHA-256 before/after and the current file remained `60b252ece2e4caa1e72f793a0546168531f1906b5dab22143e677d9b4ce4a485`.
- Independent parent verification passed `qpdf --check` for all 31 PDFs and PNG signature/IHDR validation for all 55 PNGs. These are structural checks only; direct visual inspection remains pending.
- Missing MiKTeX packages were not installed or rerun. Full Blood 0.0.22 project verification and BloodTex corpus parity remain pending.

## Reference tool-path self-test (parent verified)

- [tests/reference_runner_tools_selftest.ps1](../tests/reference_runner_tools_selftest.ps1) passed `22/22` synthetic cases after the runner error-handling repair; both scripts have zero AST errors and zero non-ASCII bytes.
- [tests/run_reference.ps1](../tests/run_reference.ps1) now catches `Get-ReferenceTools` failures, writes `ERROR:` to stderr, and exits `2`; an invalid explicit path does not fall back to candidate directories or PATH.
- The real `sty-03-spacing-ligatures-breaks` subset reproduced `selected=1 executed=1 assertion_mismatch=1`; its PDF passed `qpdf --check` with process exit `0`, its PNG passed signature/IHDR validation, and the manifest hash remained unchanged. No visual or parity claim is made.
