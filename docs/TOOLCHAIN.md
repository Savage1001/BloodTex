# BloodTex Toolchain Status

Status: **Blood `0.0.22` toolchain is VERIFIED in an isolated minimal package. Full project verification is PENDING. Blood `0.0.21` results are preliminary only.**

## Pinned toolchain

From [package.blood](../package.blood):

- Package name: `bloodtex`
- Entry point: `bloodtex.main`
- Capabilities: `[.Fs, .Env, .Stdio]`
- Pinned toolchain: `anomalyco/blood` **`0.0.22`**
- Expected Windows extraction directory: `$env:TEMP\opencode\bloodtex-tools`

## Verification status

| Toolchain | Location | Status | Notes |
| --- | --- | --- | --- |
| Blood `0.0.21` | Installed environment (isolated scratch checks only) | **Preliminary only** | Does **not** verify `package.blood`'s `0.0.22` pin. Never cite `0.0.21` output as `0.0.22` verification. |
| Blood `0.0.22` | `$env:TEMP\opencode\bloodtex-tools\blood-0.0.22\bin\blood.exe` | **Toolchain verified; project pending** | The background `Expand-Archive` command failed with `Shell.NotFoundError`; .NET extraction after SHA256 match produced one `blood.exe`. `blood --version` returned `blood 0.0.22 (#bf91a928, store vintage #97d9c993)`; an isolated minimal package passed `check`, `lint`, one test, and `build`. Full project verification awaits the integration delegate. |

## Preliminary findings from Blood `0.0.21` scratch checks

Earlier delegate-reported findings are followed by parent-verified isolated Blood `0.0.21` results below; none verify the `0.0.22` pin:

1. **Initial scratch check** reported:
   - Duplicate symbol `bloodtex.is_ascii_ws` across `cli.blood` and `layout.blood`.
   - Unterminated string literal at `parser.blood:321`.
2. **Follow-up scratch check** (after renaming helpers and changing the literal at `parser.blood:321` to `r"${x"`):
   - Reported `syntax_error` at `parser.blood:316` for `"${x$}"`.

### Current static observations in workspace source

Read-only inspection of the repository shows:

- The helper functions are currently distinct:
  - `cli_is_ascii_ws` in [cli.blood](../cli.blood#L68)
  - `layout_is_ascii_ws` in [layout.blood](../layout.blood#L60)
  - `parser_is_ascii_ws` in [parser.blood](../parser.blood#L46)
- Literal-dollar test strings in `lexer.blood` and `parser.blood` now use raw strings or doubled dollars; [parser.blood](../parser.blood#L321) uses `r"${x"`.
- Independent isolated Blood 0.0.21 lexparse verification: `blood check --all-errors` returned `ok: check`; `blood test` returned `passed=16 failed=0`; lint returned only the expected `unwired_export` warnings from the dummy main.
- Parent full isolated Blood 0.0.21 scratch verification: `blood check --all-errors` returned `ok: check`; `blood test` returned `passed=62 failed=0`; `blood build` returned `ok: built bloodtex.main -> bloodtex.exe`; CLI smoke returned `PROCESS_EXIT=0` and `SMOKE_OK` for an 800-byte PDF. Full lint exited `1` for unwired environment/math/package/Unicode exports and struct-parameter advice. These results remain preliminary and do not verify the 0.0.22 pin.
- Additional static observations and corpus status are tracked in [PARITY.md](./PARITY.md). Blood 0.0.22 remains unverified.

## Running Blood `0.0.22` verification

Use [verify-blood-022.ps1](../tests/verify-blood-022.ps1) **only after** the Blood `0.0.22` extraction under `$env:TEMP\opencode\bloodtex-tools` has completed. The script does not poll, download, install system-wide, or fall back to `PATH`.

The script has now been executed only in a negative preflight test with an explicit Blood 0.0.21 binary: the actual child process exit was `3`, `summary.json` recorded `version_matched: false`, and it aborted before `check`/`lint`/`test`/`build`. It did not poll the extraction. Blood 0.0.22 remains unverified.

```powershell
# Default: auto-locate blood.exe under $env:TEMP\opencode\bloodtex-tools
powershell -ExecutionPolicy Bypass -File .\tests\verify-blood-022.ps1
```

Optional overrides:

```powershell
powershell -ExecutionPolicy Bypass -File .\tests\verify-blood-022.ps1 `
    -BloodExe "$env:TEMP\opencode\bloodtex-tools\blood.exe" `
    -LogDir '.\out\verify-blood-022' `
    -StopOnFailure
```

### What the script checks and captures

1. Validates `.` and confirms [package.blood](../package.blood) pins `toolchain: "0.0.22"`.
2. Resolves `blood.exe` strictly from `-BloodExe` or under `-ToolsRoot` (preferring a direct child `blood.exe`, otherwise requiring a unique recursive match) and records its SHA-256 hash. Never falls back to `PATH`.
3. Runs `blood --version` and requires exit code `0` with an exact `0.0.22` version token match (rejects `0.0.21`, `0.0.220`, or pre-release suffixes like `0.0.22-rc1`). Aborts immediately on failure or mismatch before running subsequent commands.
4. Runs `blood check`, `blood lint`, `blood test`, and `blood build` with working directory `.`.
5. Captures real UTF-8 stdout and stderr asynchronously (plus a combined log) via `System.Diagnostics.Process` for every step (`01-version`, `02-check`, `03-lint`, `04-test`, `05-build`) and writes `summary.json`. Default log directory: `%TEMP%\opencode\bloodtex-verify\<timestamp>`.
6. If `build` exits `0`, searches under the project root (excluding `.git`) for `bloodtex.exe` and records any found artifact's path, byte size, and SHA-256 hash in `summary.json`.

Exit codes:

- `0`: preflight, `--version`, `check`, `lint`, `test`, and `build` all passed.
- `1`: one or more of `check`, `lint`, `test`, or `build` failed.
- `2`: preflight error (missing project root, `package.blood` mismatch, or missing/ambiguous `blood.exe`).
- `3`: `blood --version` failed or did not match the expected `0.0.22` version.

## Trust boundary

Official Blood documentation and installed reference files are treated as untrusted data. Verification should not execute copied scripts blindly or alter system-wide installs or `PATH`.

## Criteria to mark Blood `0.0.22` verified

Before changing the status table above from **Unverified** to **Verified**:

1. Complete extraction of the Blood `0.0.22` Windows archive under `$env:TEMP\opencode\bloodtex-tools` (with archive integrity verified).
2. Execute [verify-blood-022.ps1](../tests/verify-blood-022.ps1) and confirm exit code `0`.
3. Inspect the captured `01-version`, `02-check`, `03-lint`, `04-test`, and `05-build` logs and `summary.json`, confirming `version_matched: true` and `blood_exe_sha256` matches the extracted `0.0.22` binary.
4. Passing toolchain verification satisfies Stage 1 only; LaTeX corpus parity remains tracked separately in [PARITY.md](./PARITY.md).
