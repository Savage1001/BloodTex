# BloodTex Reference LaTeX and PDF Tool Discovery

Run discovery on your machine before running the [reference tests](REFERENCE_RUNS.md).

## Discovery script

Script: [tests/find-reference-tools.ps1](../tests/find-reference-tools.ps1)

- **Compatibility**: Pure ASCII (`non_ascii_bytes=0`), Windows PowerShell `5.1` AST-clean (`4198` tokens, `0` errors), `Set-StrictMode -Version Latest`.
- **Safety properties**:
  - Read-only discovery only; does **not** install software, modify `PATH`/registry/system state, run corpus cases, run git commands, or claim parity.
  - Searches `PATH` (applications only via `Get-Command -CommandType Application -All`) and bounded shallow checks across common local Windows program locations: fixed-drive roots (`texlive\*\bin\*`, `MiKTeX*`, `TinyTeX`, `qpdf*`, `poppler*`, `xpdf*`, `msys64`, `cygwin64`, `tools`), `Program Files`, `Program Files (x86)`, `LOCALAPPDATA` (including `Programs` and `Microsoft\WinGet`), `APPDATA`, `USERPROFILE`, `Scoop`, `Chocolatey`, Conda/Miniforge, optional env vars (`TEXLIVE_BIN`, `MIKTEX_BIN`, `POPPLER_PATH`, `QPDF_HOME`), and user-supplied `-AdditionalSearchPaths`.
  - Never executes non-`.exe` wrappers/scripts (marks them `SKIPPED_NON_EXE`). For discovered `.exe` files, runs only a hardcoded read-only version flag (`--version` or `-v`) with closed `stdin`, redirected `stdout`/`stderr`, and a bounded timeout (`-TimeoutSeconds`, default `10`).
  - Handles Poppler's `-v` quirk (version string printed to `stderr`, exit code may vary) by inspecting `stdout` then `stderr` and recording both `version_exit_code` and `version_stream`.

### Usage

```powershell
# Default human-readable report (exits 0 even if tools are NOT_FOUND)
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tests\find-reference-tools.ps1

# Machine-readable JSON report
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tests\find-reference-tools.ps1 -Format Json

# Probe extra portable installation directories (read-only)
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tests\find-reference-tools.ps1 -AdditionalSearchPaths 'D:\texlive\2025\bin\windows','D:\poppler\Library\bin'

# Skip version subprocess execution or exit 1 when any tool is missing
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tests\find-reference-tools.ps1 -SkipVersionProbe -FailIfMissing
```

## Reference commands

Aligned with [docs/PARITY.md](./PARITY.md) and [docs/VERIFY.md](./VERIFY.md), writing into isolated `out/reference/<case-id>/` directories:

```powershell
# Reference LaTeX (run twice when passes_required is 2)
pdflatex -interaction=nonstopmode -halt-on-error -output-directory <out_dir> <file.tex>
xelatex  -interaction=nonstopmode -halt-on-error -output-directory <out_dir> <file.tex>

# Independent PDF inspection and rendering
pdfinfo   <out.pdf>
qpdf      --check <out.pdf>
pdftotext -enc UTF-8 <out.pdf> -
pdftoppm  -png <out.pdf> <out_prefix>
```

Notes:

- `uni-03-multilingual-scripts.tex` uses raw UTF-8 across Greek, Cyrillic, Hebrew, Arabic, Devanagari, and CJK; as noted in [docs/PARITY.md](./PARITY.md), `xelatex` alone with default Latin Modern fonts will report missing glyphs unless suitable Unicode fonts are installed and selected in a reference wrapper.
- This document records tool discovery and reference-oracle status. A 42-case reference run completed (28 passed; 14 non-passed); Blood `0.0.22` full-project verification and BloodTex corpus execution/parity remain pending and unverified (`parity_claimed: false`).
