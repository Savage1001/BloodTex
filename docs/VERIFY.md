# Verifying BloodTex

Follow the [toolchain guide](TOOLCHAIN.md) to build with the version pinned in [package.blood](../package.blood). Run these commands from the repository root.

```powershell
blood check
blood lint
blood test
blood build
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tests\verify_extended_features.ps1
```

The [42-case manifest](../tests/parity/manifest.json) covers successful compilations and expected failures. For measured layout comparisons, see [fonts, page geometry, paragraph breaks, fixed figures and TikZ](PARITY.md). The [Refract checks](REFRACT.md#test-an-integration-without-editing-the-host) compile a temporary host and exercise its preview, selection and navigation paths, including pages with changed and restored margins.

## Parity runner usage

Runner script: [tests/parity/run_parity.ps1](../tests/parity/run_parity.ps1) (pure ASCII, compatible with Windows PowerShell 5.1 and PowerShell 7+). It never modifies [manifest.json](../tests/parity/manifest.json), corpus `.tex`/`.sty` fixtures, Blood sources, or git state, and always writes `parity_claimed: false` in its reports.

### 1. Validate manifest integrity only

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tests\parity\run_parity.ps1 -ValidateManifestOnly
```

Checks `total_cases` (42), unique safe IDs, `expected_exit`, `passes_required`, category totals, primary `.tex` files, declared `auxiliary_files`/`auxiliary_fixtures`, and external tool availability.

### 2. Dry run (inspect planned commands without executing BloodTex)

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tests\parity\run_parity.ps1 -DryRun
# Optional filters:
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tests\parity\run_parity.ps1 -DryRun -Milestone 1
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tests\parity\run_parity.ps1 -DryRun -Category errors
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tests\parity\run_parity.ps1 -DryRun -CaseId doc-01-minimal-article,err-01-unclosed-brace
```

### 3. Execute against a built BloodTex binary

Run the corpus against the executable from the current build.

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tests\parity\run_parity.ps1 -BloodTexPath .\bloodtex.exe
```

Useful flags:

| Flag | Default | Purpose |
| --- | --- | --- |
| `-BloodTexPath` | *(required to execute)* | Path to built `bloodtex` CLI executable. |
| `-OutputRoot` | `.\out\parity` | Root directory for per-case isolated artifacts and reports. |
| `-CaseId` / `-Category` / `-Milestone` | *(all 42 cases)* | Filter subset of cases to execute. |
| `-UseSourceWorkingDir` | `false` | Run with cwd set to the source `.tex` parent directory instead of the staged `out/parity/<id>/work/` directory (output PDF still goes to `out/parity/<id>/`). |
| `-NoExternalTools` | `false` | Force built-in PowerShell PDF validation and stream text extraction even if `pdftotext`/`pdfinfo`/`qpdf` are installed. |
| `-QpdfPath` | `""` | Explicit existing `qpdf.exe` path; validated without PATH fallback, recorded as `qpdf_source=explicit`, and ignored with a warning when `-NoExternalTools` is set. |
| `-TimeoutSeconds` | `60` | Per-pass process timeout before killing and failing the case. |
| `-ReportPath` / `-MarkdownReportPath` | `<OutputRoot>\results.json` / `results.md` | Explicit output paths for structured JSON and Markdown summary reports. |

Per-case artifacts written under `<OutputRoot>\<case-id>\`:

- `work\` (when staged): isolated copy of the case `.tex` file and its declared `auxiliary_files` so relative `\input` / `.sty` resolve and generated `.aux`/`.toc`/`.lof`/`.lot` files persist across passes without polluting `tests/parity/`.
- `pass<N>.stdout.txt`, `pass<N>.stderr.txt`: captured UTF-8 streams for each pass.
- `<stem>.pdf` (positive cases): output PDF artifact.
- `extracted_text.txt` (positive cases): text extracted by `pdftotext` or the built-in content-stream extractor.

## What `run_parity.ps1` verifies

1. **Exit status and pass handling**:
   - `expected_exit: "zero"`: every pass (`passes_required`: 1 or 2) must exit `0` without timing out.
   - `expected_exit: "nonzero"`: exit code must be nonzero and no output PDF may remain at the target path.
2. **Diagnostics and source locations**:
   - Checks every string in `assertions.required_diagnostics` (on both error cases and warning-only exit-`0` case `ref-03-undefined-and-duplicate`).
   - Checks `assertions.expected_line` and `assertions.expected_column` when specified (matching `:<line>:<column>` or `line <line> ... col[umn] <column>`).
3. **PDF markers and `xref` structure** (positive cases):
   - Non-empty file starting with `%PDF-<x.y>` and ending with `%%EOF`.
   - Parses the final `startxref <offset>` and validates traditional `xref` tables: subsection headers, exact 20-byte entry format, `n`/`f` flag, in-use byte offsets pointing directly to `<obj> <gen> obj`, `trailer` `/Size` and `/Root`, and `/Type /Catalog` -> `/Pages` `/Count` consistency with traversed `/Page` objects.
   - Detects PDF 1.5+ `/Type /XRef` streams and marks structural xref validation incomplete unless `qpdf --check` is available and exits `0`.
   - Runs `qpdf --check` and `pdfinfo` automatically when found on `PATH`.
   - Records informational `has_link_annotations` (`/Subtype /Link`) and `has_outlines` (`/Type /Outlines`) flags (useful when reviewing `ref-02-citations-and-hyperref`).
4. **Page geometry and text assertions**:
   - Checks `assertions.min_pages` against traversed `/Page` count (or `/Count` / `pdfinfo`).
   - Checks `assertions.page_size` against `/MediaBox` (`letter`: 612 x 792 pt, `a4`: 595.28 x 841.89 pt, tolerance ±2 pt).
   - Extracts text via `pdftotext -enc UTF-8 <pdf> -` when available, otherwise via the built-in PDF content-stream tokenizer (`BT`/`ET`, case-sensitive `Tf`/`Tm`/`Td`/`TD`/`T*`/`Tj`/`TJ`/`'`/`"`, nested literal parens, octal/escape decoding, hex strings including UTF-16BE BOM, single `/FlateDecode` zlib decompression, and WinAnsi single-byte decoding).
   - Checks every string in `assertions.required_text` (exact match; notes whitespace-collapsed matches as failures with explanation) and rejects any string in `assertions.absent_text`.

## Interpreting results

The runner records outcomes for the selected executable and test sources. Keep the toolchain version, the report files, and any failed case directories together. The manifest tracks fixtures, so its status fields alone do not describe a current build. Passing the corpus still leaves typography, package semantics and application integration to the separate comparisons above.

## LaTeX2e upstream-test harness

[tests/verify_latex2e.py](../tests/verify_latex2e.py) discovers `.lvt` files in a trusted, complete latex3/latex2e checkout. Each eligible case has two isolated workspaces. The reference engine uses the checkout's regression-test.tex and configuration. BloodTex uses [its compatibility shim](../tests/latex2e_shim.py) for the regression macros. The runner records source changes made to place the closing log marker. It leaves prior workspaces intact and records the workspace used by each run in results.json.

```powershell
python tests/verify_latex2e.py --self-test
python tests/verify_latex2e.py --upstream <path\to\latex2e> --bloodtex .\bloodtex.exe --output .\out\latex2e --jobs 8
python tests/verify_latex2e.py --upstream <path\to\latex2e> --upstream-format --format-cache .\out\format-cache --bloodtex .\bloodtex.exe --output .\out\matched --jobs 8
```

Provide PyMuPDF and a local TeX distribution in the test environment. By default, the runner selects pdfLaTeX, LuaLaTeX or XeLaTeX according to category and availability. Use `--reference` for a specific installed engine. On systems with an older LaTeX kernel, `--upstream-format` unpacks the kernel and required bundles in a dedicated directory and builds matching reference formats from the checkout. This mode needs pdfTeX for unpacking and the raw engines for the selected cases. The format cache lives under the output directory unless `--format-cache` is supplied. Both modes disable shell escape and automatic MiKTeX package installation. Use a trusted checkout and cache. These controls do not sandbox arbitrary TeX code.

Use `--list` or `--dry-run` to inspect selection, `--case`, `--category` and `--limit` to filter, and `--passes` to override automatic upstream pass counts. Output includes results.json, results.md, per-pass terminal logs and workspaces. Timeouts terminate the process tree. Disabled, broken, unused, non-standalone and legacy test2e cases have explicit skip reasons.

A pass requires both engines to complete and the marked BloodTex log to match the engine-specific upstream `.tlg`, falling back to the generic expectation. Comparison normalizes paths, line numbers, wrapping and whitespace and respects omitted regions. Missing expectations or markers leave a case unscored. A reference process exiting with status 1 for an expected diagnostic such as `\show` is reported separately and accepted only with a matching complete transcript and no additional errors outside the markers. Whenever the reference writes a PDF, its page count and normalized text must also match. A reference job without a PDF is a log-only comparison.

`bloodtex_compile_rate` and `full_parity_rate` use executed cases. Skips, failed comparisons, reference failures and unscored cases are reported separately. Any failure or unscored case gives the runner a nonzero exit status. The shim implements only part of the regression harness and the PDF checks do not establish visual equivalence.

## Historical LaTeX2e baseline before log comparison

The combined report in `out/latex2e-combined` uses pdfLaTeX for the main run and engine-specific LuaLaTeX/XeLaTeX reruns. At upstream commit `f8c92e1fff43980d57d4dfb27278b8cfc2f013d1`, 1,597 `.lvt` files were discovered; 616 were executable and 981 were skipped. BloodTex 0.0.11 produced **0 passes**: 61 failed, 555 reference-failed, and `not_comparable=0`. BloodTex compiled 1 of 616 cases (0.16%); full parity was 0.00% and comparable parity was 0.00% (0 of 1 comparable case). LuaLaTeX reference cases timed out with empty logs, so they are not evidence of parity. `parity_claimed` remains false.

## Historical runner notes for Blood 0.0.21 and 0.0.22

- **Prior isolated Blood `0.0.21` findings (not `0.0.22` verification)**:
  - An initial isolated Blood `0.0.21` scratch check reported duplicate `bloodtex.is_ascii_ws` in [cli.blood](../cli.blood) and [layout.blood](../layout.blood), and an unterminated string at [parser.blood](../parser.blood#L321).
  - After renaming the helpers (`cli_is_ascii_ws` in [cli.blood](../cli.blood), `layout_is_ascii_ws` in [layout.blood](../layout.blood)) and changing line 321 in [parser.blood](../parser.blood#L321) to `r"${x"`, the next isolated `0.0.21` check reported a `syntax_error` at [parser.blood](../parser.blood#L316) for `"${x$}"`.
  - Do **not** claim Blood `0.0.22` verification from any `0.0.21` result.
- **Observed CLI contract** (static inspection of [cli.blood](../cli.blood)):
  - `bloodtex [options] <input.tex>`
  - Options: `-o, --output <path>`, `-h, --help`, and `--` end-of-options marker.
  - Exit codes: `0` on success/help, `1` on parse or I/O error, `2` on CLI usage error.
  - Parse diagnostics format: `<path>:<line>:<column>: error: <message>` followed by the source line and caret line when available.
- **Observed PDF writer behavior** (static inspection of [pdf.blood](../pdf.blood)):
  - Emits PDF 1.4 (`%PDF-1.4\n` ... `%%EOF\n`), uncompressed content streams, Type1 `/Helvetica` and `/Helvetica-Bold` with `/Encoding /WinAnsiEncoding`, and a traditional 20-byte `xref` table.
  - Note for Unicode cases (`uni-01`..`uni-04`): `pdf.blood` currently octal-escapes raw UTF-8 bytes inside `/WinAnsiEncoding` literal strings. Under PDF WinAnsiEncoding (Windows-1252), multi-byte UTF-8 sequences (e.g., `caf\303\251`) decode as mojibake (`cafÃ©`) rather than `é`. [run_parity.ps1](../tests/parity/run_parity.ps1) intentionally decodes single-byte PDF strings strictly as WinAnsi (unless UTF-16BE BOM or `pdftotext` is used) so this encoding gap is exposed instead of masked.
- **Observed host environment**:
  - Windows PowerShell `5.1.26100.10248`
  - Python 3.11
  - `pdftotext`, `pdfinfo`, `qpdf`, `pdftoppm`, `pdflatex`, `xelatex`: all `NOT_FOUND` on `PATH` during runner authoring.

## Historical verification log

Runner validation and synthetic self-tests were delegate-reported; the parent independently parsed the PowerShell scripts and ran manifest/dry-run validation. The parent also ran isolated Blood 0.0.21 scratch checks and a CLI smoke compilation; these are preliminary only and do not verify Blood 0.0.22. The 42-case reference LaTeX oracle run has now completed with real output (28 passed; 14 non-passed), and the parent independently validated its runner/report and all 31 PDFs/55 PNGs with Poppler and byte checks. **No BloodTex corpus execution or parity claim occurred; direct visual inspection remains pending because vision is disabled.**

| Command / Check | Result | Notes |
| --- | --- | --- |
| ASCII check on `tests/parity/run_parity.ps1` | `non_ascii_bytes=0` | Safe on Windows PowerShell 5.1 without BOM. |
| `run_parity.ps1 -ValidateManifestOnly` | Exit `0` (`MANIFEST_OK`) | 42 cases, 0 warnings, `parity_claimed=false`; all 6 external PDF/TeX tools reported `NOT_FOUND`. |
| `run_parity.ps1 -DryRun` | Exit `0` (`DRY_RUN_OK`) | `selected=42/42`, `executed=0`, `pending_unverified=42`, `parity_claimed=false`. |
| `run_parity.ps1 -DryRun -Milestone 1` | Exit `0` (`DRY_RUN_OK`) | `selected=15/42`, `executed=0`, `pending_unverified=15`, `parity_claimed=false`. |
| Scratch self-test (`stub_bloodtex.exe` in agent scratch dir) | `SELF_TEST_ALL_PASSED` (12/12 expected outcomes, runner exit `1` due to intentional `fail-*` cases) | Verified Letter 3-page PDF, `TJ` kerning spacing, UTF-16BE hex string, A4 `/FlateDecode` PDF, 2-pass `.aux` staging without source-dir leakage, warning-only exit-`0` case, WinAnsi rejection of raw UTF-8 `\303\251`, corrupt `xref` offset detection, leaked `absent_text` detection, missing `%%EOF`, PDF 1.5 XRef stream flagging, `:4:16:` match/mismatch, leftover-PDF rejection on negative case, and unchanged `manifest.json` SHA-256. Caught and fixed two PowerShell 5.1 bugs during self-testing (`@($genericList)` inside `[PSCustomObject]` and case-insensitive `-eq` colliding `Tj`/`TJ`). |
| Parent AST parse of `run_parity.ps1` and `verify-blood-022.ps1` | `PARSE_OK`, `errors=0` | `run_parity.ps1`: 12,706 tokens; `verify-blood-022.ps1`: 2,378 tokens. |
| Parent `run_parity.ps1 -ValidateManifestOnly` | Exit `0`, `MANIFEST_OK` | 42 cases, 0 warnings, `parity_claimed=false`; all six external PDF/TeX tools remained `NOT_FOUND`. |
| Parent `run_parity.ps1 -DryRun` with temporary output/report paths | Exit `0`, `DRY_RUN_OK` | `selected=42/42`, `executed=0`, `pending_unverified=42`, `parity_claimed=false`; no case was executed. |
| Parent full isolated Blood 0.0.21 `check`/`test`/`build` | `ok: check`; `passed=62 failed=0`; build succeeded | All current `.blood` files were copied to an isolated scratch package; preliminary only. |
| Parent full isolated Blood 0.0.21 `lint --all-errors` | Exit `1` | `unwired_export` findings for environment/math/package/Unicode APIs plus `large_copy_struct` and `swappable_str_params` advice; production integration is required. |
| Parent CLI smoke on `inspect.tex` | `PROCESS_EXIT=0`, `SMOKE_OK` | Inspected an 800-byte PDF: `%PDF-1.4`, `(Intro) Tj`, `(Hello world.) Tj`, `%%EOF`, and `startxref` present; no comment-token leak. |
| Parent `verify-blood-022.ps1` negative version test with explicit Blood 0.0.21 | `VERIFIER_PROCESS_EXIT=3` | `summary.json` recorded `status=failed` and `version_matched=false`; it aborted before `check`/`lint`/`test`/`build` and did not poll the extraction. |
| Parent safe per-user QPDF extraction and explicit verifier | `SAFE_EXTRACTION_OK`; `qpdf version 12.4.4`, exit `0`; discovery `FOUND=6/6` | 243 files and nine companion DLLs extracted with path checks; archive and executable hashes recorded; no PATH/registry/machine-scope changes. |
| Parent `qpdf --check` across reference PDFs | `QPDF_REFERENCE_CHECKS_OK`: `passed=31 warnings=0 failures=0` | Syntactic structure only; no content, visual, Blood 0.0.22 full-project, or parity claim. |
| Parent reference diagnostic hardening self-test | `SELFTEST_SUMMARY: passed=37 failed=0`; both scripts AST-clean and ASCII-only | Bare numeric tokens now require expected line/column context; conservative 79-column wrap handling prevents unrelated-line joins. |
| Parent hardened three-case reference subset | `selected=3 executed=3 passed=0 assertion_mismatch=2 unexpected_exit=1`; runner exit `1` expected | `err-01` unexpected exit; `err-03`/`err-06` each emit one line/column mismatch without duplicate bare-digit errors; manifest unchanged and no parity claim. |
| Parent parity-runner explicit QPDF path self-test | `SELFTEST_SUMMARY: passed=40 failed=0`; both scripts AST-clean and ASCII-only | Explicit path validation, `-NoExternalTools` precedence, report source metadata, manifest/dry-run behavior, and missing-path process exit `2` verified; no Blood binary or corpus executed. |
| Parent QPDF-path correctness hardening | `SELFTEST_SUMMARY: passed=87 failed=0`; both scripts AST-clean and ASCII-only; direct CLI/dry-run checks passed | Root-relative/extended-path rejection, application-only command discovery, single resolution with exit `2`, report metadata, and the case-insensitive variable collision were repaired; explicit override, disabled tools, missing-path exit `2`, and no dry-run output root verified; no Blood binary or corpus executed. |
| Parent explicit-path full 42-case reference rerun | `selected=42 executed=42 passed=28 assertion_mismatch=9 missing_package=4 unexpected_exit=1`; runner exit `1` expected | Explicit MiKTeX/Poppler paths and isolated temp output; independent `qpdf --check` passed 31/31 PDFs and PNG signature/IHDR checks passed 55/55; manifest hash unchanged; no installs, visual inspection, Blood 0.0.22 full verification, or parity claim. |
| Parent reference tool-path self-test | `SELFTEST_SUMMARY: passed=22 failed=0`; both scripts AST-clean and ASCII-only | Explicit path/candidate/PATH discovery, application-only shadowing, QPDF-disabled policy, missing-explicit exit `2` with stderr, dry-run side-effect checks, and unchanged manifest verified; real `sty-03` subset compiled with QPDF/PNG checks passing; no parity claim. |
