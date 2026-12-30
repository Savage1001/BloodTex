# Manual Per-User QPDF 12.4.4 Review and Verification Contract

The verification script checks a user-supplied QPDF installation. See [reference runs](REFERENCE_RUNS.md) for test results.

## Official release asset review (`v12.4.4`)

Source metadata checked read-only on `2026-12-24` (host PowerShell `5.1.26100.10248`):

- GitHub Release API: `https://api.github.com/repos/qpdf/qpdf/releases/tags/v12.4.4`
- Release page: `https://github.com/qpdf/qpdf/releases/tag/v12.4.4`
- Release tag / name: `v12.4.4` (`qpdf version 12.4.4`)
- Published: `2026-12-20T23:36:39Z` (`prerelease: false`, `draft: false`, asset count: `24`, uploader: `jberkenbilt`)
- Release notes summary (untrusted data): states that `12.4.4` consists of fixes to multiple security vulnerabilities plus small low-risk fixes, links to `https://qpdf.readthedocs.io/en/stable/release-notes.html`, and states `This release was signed by ejb@ql.org.`

| Artifact | Size (bytes) | Updated (UTC) | SHA-256 (GitHub API `digest`) | Listed in `qpdf-12.4.4.sha256` |
| --- | ---: | --- | --- | --- |
| `qpdf-12.4.4-msvc64.zip` | `18505209` | `2026-12-20T23:36:32Z` | `1923ff288877af3ed67dcf3cfa2ef17eebb7e7b230f6775beeb2aa85dbd6cdad` | Yes (exact match) |
| `qpdf-12.4.4-msvc64.exe` | `11509591` | `2026-12-20T23:36:30Z` | `2fa9858ddf0eef242e5bf49aab926a89f306faf375fe0ff7e69a97b39dbdf11a` | Yes (exact match; prior winget installer asset) |
| `qpdf-12.4.4.sha256` | `2906` | n/a | `96e75ecd6fbba83727de87a19138163a5247d3f9ad83d13f6003644890278e52` | Manifest itself (computed raw-byte SHA-256 matched API `digest`) |
| `qpdf-12.4.4.sha256.sigstore` | `6323` | n/a | `23fcfccccfe8cca234233bb34ca19d22a1c082a11c910fcf927bb137279b4855` | Sigstore bundle (not verified in this session) |

Target asset URL:

`https://github.com/qpdf/qpdf/releases/download/v12.4.4/qpdf-12.4.4-msvc64.zip`

Expected checksum line observed in `qpdf-12.4.4.sha256`:

```text
1923ff288877af3ed67dcf3cfa2ef17eebb7e7b230f6775beeb2aa85dbd6cdad  qpdf-12.4.4-msvc64.zip
```

### Cryptographic verification boundaries

- **Confirmed (remote metadata only)**: the SHA-256 `1923ff288877af3ed67dcf3cfa2ef17eebb7e7b230f6775beeb2aa85dbd6cdad` matches both the GitHub Releases API `digest` field for `qpdf-12.4.4-msvc64.zip` and the entry inside `qpdf-12.4.4.sha256`. The computed SHA-256 of the downloaded `qpdf-12.4.4.sha256` bytes (`2906` bytes) also matches its GitHub Releases API `digest` (`96e75ecd6fbba83727de87a19138163a5247d3f9ad83d13f6003644890278e52`).
- **Not verified in this turn**:
  - Local downloaded `qpdf-12.4.4-msvc64.zip` size and SHA-256 (the archive was not downloaded here).
  - OpenPGP clearsign signature verification on `qpdf-12.4.4.sha256` (`-----BEGIN PGP SIGNED MESSAGE-----`, `Hash: SHA256`, claimed signer `ejb@ql.org`).
  - Sigstore bundle verification on `qpdf-12.4.4.sha256.sigstore`.

## Official documentation findings (tag `v12.4.4`, untrusted data)

Reviewed read-only from the `v12.4.4` tag:

- `https://raw.githubusercontent.com/qpdf/qpdf/v12.4.4/README-what-to-download.md`
  - Confirms Windows users may choose either the `.exe` installer or the `.zip` archive to unzip to any location.
  - Notes that the MSVC Windows binaries are statically linked with qpdf's external dependencies and use the OpenSSL crypto provider.
  - Notes (when contrasting MinGW with MSVC dynamic library usage) that MSVC builds require the Visual C++ runtime DLL, unlike MinGW. If `qpdf.exe` exits with `-1073741515` (`0xC0000135` / `STATUS_DLL_NOT_FOUND`), check companion DLLs in the same `bin\` directory and Microsoft Visual C++ runtime availability before troubleshooting BloodTex.
- `https://raw.githubusercontent.com/qpdf/qpdf/v12.4.4/manual/cli.rst`
  - `--version`: displays the version compiled into the qpdf library. The manual warns that an unexpected version number indicates multiple qpdf versions or a mismatched library search path.
  - `--check`: checks PDF syntactic structure, encryption, linearization, and stream encoding, writing details to `stdout` and nothing to `stderr` when valid. The manual explicitly states that `--check` does **not** validate PDF page content or semantic correctness.
  - Exit status codes:
    - `0`: no errors or warnings found (or warnings suppressed into exit `0` only if `--warning-exit-0` is passed; `tests/verify-qpdf-manual.ps1` does **not** pass `--warning-exit-0`).
    - `1`: not used by `qpdf` itself; may be produced by the shell or host if `qpdf` could not be invoked.
    - `2`: errors detected (also used when both errors and warnings occur).
    - `3`: warnings detected without errors (recoverable conditions).

## Verification script contract (`tests/verify-qpdf-manual.ps1`)

Script: [tests/verify-qpdf-manual.ps1](../tests/verify-qpdf-manual.ps1)

- **Compatibility**: Windows PowerShell `5.1`, pure ASCII (`non_ascii_bytes=0`), `Set-StrictMode -Version Latest`, `$ErrorActionPreference = 'Stop'`.
- **Safety properties**:
  - Requires an explicit `-QpdfExe` path; never falls back to `PATH`, never scans or polls `$env:LOCALAPPDATA\Programs\QPDF\12.4.4`, never installs software, never modifies `PATH`/registry/system state, and never executes git commands.
  - Rejects missing files, directories, and non-`.exe` paths before spawning a process.
  - Invokes only `qpdf.exe --version` and (when `-PdfPath` is supplied) `qpdf.exe --check <absolute-pdf-path>` via `System.Diagnostics.ProcessStartInfo` with `UseShellExecute = $false`, `CreateNoWindow = $true`, closed `stdin`, redirected UTF-8 `stdout`/`stderr`, temp working directory, MSVCRT-safe argument quoting, and bounded timeout (`-TimeoutSeconds`, default `30`).
  - Records the SHA-256 of the supplied `qpdf.exe` and flags whether it resides under `-ExpectedInstallRoot` (`$env:LOCALAPPDATA\Programs\QPDF\12.4.4`, enforced when `-RequireUnderInstallRoot` is passed).
  - Supports optional `-ArchivePath` SHA-256 verification against `-ExpectedArchiveSha256` (default `1923ff288877af3ed67dcf3cfa2ef17eebb7e7b230f6775beeb2aa85dbd6cdad`); marks it `skipped_not_provided` if omitted.
  - Aborts before any `--check` invocation if `--version` fails or does not match `qpdf version <ExpectedVersion>`.
  - Never claims parity or Blood `0.0.22` verification; every Text and JSON report sets `parity_claimed=false`, `blood_022_verified=false`, `corpus_parity_verified=false`, `pgp_signature_verified=false`, `sigstore_verified=false`, and `qpdf_check_scope=syntactic_structure_only_not_semantics_or_parity`.
  - Read-only unless `-LogDir` is explicitly supplied (when supplied, writes `summary.json` plus per-step `.stdout.txt`, `.stderr.txt`, and `.combined.txt` logs).

### Parameters

| Parameter | Default | Purpose |
| --- | --- | --- |
| `-QpdfExe` | *(required at runtime)* | Explicit path to `qpdf.exe`. Missing/blank exits `2` without prompting or falling back to `PATH`. |
| `-ExpectedVersion` | `12.4.4` | Expected version matched against `^\s*qpdf\s+version\s+<ver>(?![0-9.A-Za-z-])`. |
| `-PdfPath` | `@()` | Optional PDF file(s) to validate later with `qpdf --check`. |
| `-ArchivePath` | `''` | Optional local `qpdf-12.4.4-msvc64.zip` path for SHA-256 verification. |
| `-ExpectedArchiveSha256` | `1923ff28...dbd6cdad` | Expected 64-hex-char SHA-256 for `-ArchivePath`. |
| `-ExpectedInstallRoot` | `$env:LOCALAPPDATA\Programs\QPDF\12.4.4` | Per-user install root reported in `under_expected_install_root`. |
| `-RequireUnderInstallRoot` | `false` | Reject `-QpdfExe` paths outside `-ExpectedInstallRoot`. |
| `-AllowWarnings` | `false` | Return exit `0` when `--check` returns warnings only (qpdf exit `3`), while still reporting `status=passed_with_warnings` and `clean_checks_only=false`. |
| `-Format` | `Text` | `Text` or `Json` output on `stdout`. |
| `-LogDir` | `''` | Optional output directory for `summary.json` and captured stdout/stderr logs. |
| `-TimeoutSeconds` | `30` | Per-invocation timeout (range `1..300`). |

### Exit codes

| Exit code | Meaning |
| ---: | --- |
| `0` | `--version` matched `$ExpectedVersion`, optional `-ArchivePath` SHA-256 matched, and all requested `-PdfPath` checks returned qpdf exit `0` (or exit `3` only when `-AllowWarnings` is set). |
| `1` | One or more `qpdf --check` runs failed with qpdf error exit `2`, unexpected exit code (including `1`), timeout, or launch error. |
| `2` | Preflight / input validation failure (missing or invalid `-QpdfExe`, non-`.exe`, outside `-ExpectedInstallRoot` with `-RequireUnderInstallRoot`, invalid `-ExpectedArchiveSha256`, missing or mismatched `-ArchivePath`, missing/invalid `-PdfPath`, or `-LogDir` creation failure). |
| `3` | `qpdf --version` failed, timed out, or did not match `qpdf version <ExpectedVersion>` (aborts before any `--check` run). |
| `4` | `--version` passed and no hard errors occurred, but at least one `qpdf --check` returned warnings only (qpdf exit `3`) without `-AllowWarnings`. |

### Intended usage (NOT executed in this turn)

```powershell
# 1. Verify extracted qpdf.exe --version (and optionally the downloaded zip SHA-256)
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tests\verify-qpdf-manual.ps1 `
    -QpdfExe "$env:LOCALAPPDATA\Programs\QPDF\12.4.4\<actual-subpath>\bin\qpdf.exe" `
    -ArchivePath '<path\to\qpdf-12.4.4-msvc64.zip>' `
    -RequireUnderInstallRoot

# 2. Later validate one PDF with qpdf --check and save logs
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tests\verify-qpdf-manual.ps1 `
    -QpdfExe "$env:LOCALAPPDATA\Programs\QPDF\12.4.4\<actual-subpath>\bin\qpdf.exe" `
    -PdfPath '.\out\parity\<case-id>\<stem>.pdf' `
    -Format Json `
    -LogDir '.\out\qpdf-check'

# 3. Validate multiple PDFs in one invocation (PowerShell array)
& '.\tests\verify-qpdf-manual.ps1' -QpdfExe "$env:LOCALAPPDATA\Programs\QPDF\12.4.4\<actual-subpath>\bin\qpdf.exe" -PdfPath @('E:\path\a.pdf','E:\path\b.pdf')
```

Note: `qpdf.exe --check` exiting `0` confirms syntactic PDF structure only. It does **not** prove valid page content streams, text encoding correctness, visual layout, or LaTeX parity.
