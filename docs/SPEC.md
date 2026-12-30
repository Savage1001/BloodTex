# BloodTex compiler specification

Target: a locally runnable LaTeX-to-PDF compiler written in Blood (anomalyco/blood), built for Windows x86-64.

## Input and output
- Input: UTF-8 `.tex` documents supplied on the local CLI.
- Output: a valid PDF file written beside the input or at an explicit CLI path.
- Diagnostics: source-aware parse errors and nonzero exit status for failures.

## Feature milestones
1. Core document commands, sectioning, basic text styling, labels/references, and simple page layout.
2. Environments, math parsing, and package handling.
3. Broader LaTeX/TeX Live compatibility, with each added feature covered by tests.

The first milestone is only an implementation checkpoint; it is not a claim of complete TeX Live compatibility.

## Verification gate
- `blood check` and `blood lint` on changed Blood files.
- `blood test` for the complete test suite.
- `blood build` for the CLI executable.
- Run the executable on a representative `.tex` file and inspect the resulting PDF artifact.

## Current implementation state
- All current Blood source slices exist: core lexer/parser/CLI/layout/PDF plus environment, math, packages, and Unicode modules.
- Parent-verified isolated Blood 0.0.21 scratch results: `blood check --all-errors` passed, all 62 tests passed, and `blood build` produced `bloodtex.exe`.
- Parent-verified CLI smoke produced an 800-byte PDF with `PROCESS_EXIT=0` and `SMOKE_OK`; header, text operators, `%%EOF`, and `startxref` were inspected, and the comment token did not leak.
- Full lint still exits `1` for unwired environment/math/package/Unicode exports and struct-parameter advice; production integration is the next checkpoint.
- Blood 0.0.22 remains unverified, and no full-parity claim is made.
