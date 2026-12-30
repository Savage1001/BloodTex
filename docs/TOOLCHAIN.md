# Building the compiler

[package.blood](../package.blood) pins [Blood 0.0.26](https://github.com/anomalyco/blood/releases/tag/v0.0.26) and names `bloodtex.main` as the entry point. The tested target is Windows x86-64. Source input, font discovery, diagnostics and `\today` use Blood's filesystem, environment, standard I/O and clock services.

## Build on Windows

Use the official Windows distribution of the pinned toolchain. Keep the compiler and its bundled standard library together. The Windows toolchain needs Clang, `lld-link`, MSVC C++ Build Tools and a Windows SDK. Run these commands in the repository root.

```powershell
$blood = Join-Path $env:LOCALAPPDATA 'Blood\toolchains\v0.0.26\bin\blood.exe'
& $blood --version
& $blood check --all-errors
& $blood lint
& $blood test
& $blood build --release -o .\bloodtex.exe
.\bloodtex.exe --version
```

`blood --version` identifies the language toolchain. `bloodtex --version` identifies the typesetter. They have independent release numbers.

Run the [PowerShell verifier](../tests/verify-blood.ps1) to capture an exact toolchain check, fresh test verdicts, a build and its executable digest.

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tests\verify-blood.ps1 -FreshTests -StopOnFailure -LogDir .\out\toolchain
```

The verifier accepts `-BloodExe` for a specific executable. It checks the requested toolchain version against both the manifest and the actual compiler output. The old `verify-blood-022.ps1` entry point forwards to this verifier.

## Font resources

The plain executable can load Computer Modern font programs from a local font tree. `BLOODTEX_CM_FONT_DIR` selects a directory of Type 1 font programs. `BLOODTEX_FONTS_DIR` adds a directory for TrueType families. `BLOODTEX_UNICODE_FONT` selects an explicit fallback font.

For a portable build, [package the AMS font programs](REFRACT.md#packaging-the-compiler) with the supplied license. The packager verifies the SHA-256 of the original CTAN archive. No reference compiler is used by the resulting executable. Custom fonts such as Times New Roman must still be available to the typesetter.

## Reference tests

The Python tests use PyMuPDF to inspect generated documents. Image and font tests also use Pillow and fontTools. The extended reference checks require a local pdfLaTeX or XeLaTeX installation with the packages used by each test. See [verification](VERIFY.md) for the commands. MiKTeX installation prompts and shell escape are disabled by the Python reference harness.

## Checkpoint release checklist

Every checkpoint release (`vX.Y.Z`) must make clear what changed since the previous checkpoint. Before tagging and publishing:

1. **Bump `version.blood`** to `X.Y.Z` while keeping `blood_toolchain_version()` independent, and leave unrelated edits untouched.
2. **Verify and package** with the pinned Blood toolchain: `blood check --all-errors`, `blood lint`, `blood test`, `blood build --release`, then `tests/package_portable.py` (regular and `--editor`) and `tests/package_release.py` into fresh directories.
3. **Write matching release notes** in `docs/releases/vX.Y.Z.md` and the GitHub release body:
   - Lead with **`Changes since <previous-tag>`** listing concrete new, changed, and fixed items derived from `git diff` (no vague recaps).
   - Include a direct GitHub compare link: `https://github.com/Savage1001/BloodTex/compare/<previous-tag>...vX.Y.Z`.
   - Include benchmark numbers only when measured and verified, with workload, methodology, and caveats clearly labeled (for example, development builds vs. final release binaries).
   - State compatibility changes, remaining limitations (no overclaim of full LaTeX2e / TeX Live parity), and any action needed by Refract users.
   - Omit all personal data, local paths, private document names, reports, test logs, and user files from commits, notes, and uploads.
4. **Publish only the six generated assets** (`BloodTex-X.Y.Z-windows-x64.zip`, `bloodtex.exe`, `bloodtex-refract.exe`, `README.txt`, `SHA256SUMS.txt`, and `OFL.txt`). Never run directory-wide uploads.
5. **Verify the remote release**: confirm non-draft status, tag/version match, working compare link, downloadable `SHA256SUMS.txt`, and matching hashes for both binaries.

