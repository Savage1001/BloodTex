# Refract integration

BloodTex builds a PDF in one process. A host can run it directly from the project root, pass a relative path to the root document, and choose the PDF name with `-o`. Both the standalone build and the editor bundle accept this command.

```powershell
$compiler = 'C:\Tools\BloodTex\bloodtex.exe'
$project = 'C:\Documents\sample'
$build = Join-Path $project '.refract-build'
New-Item -ItemType Directory -Force -Path $build | Out-Null
Push-Location -LiteralPath $project
try {
    & $compiler 'drafts\paper.tex' -o (Join-Path $build 'main.pdf')
    if ($LASTEXITCODE -ne 0) { throw 'Typesetting failed' }
} finally {
    Pop-Location
}
```

The build directory must already exist. Treat the process exit status as authoritative. Consume the PDF only after a successful exit. Run with a unique output stem per concurrent build or serialize builds of a given project.

## Packaging the compiler

For Refract's streaming integration, place the editor bundle at `resources/bloodtex/bloodtex-refract.exe` and update the expected version and SHA-256 in `native/src/tex.rs`. The Windows installer puts the compiler beside Refract. Run `cargo test --locked --manifest-path native/Cargo.toml --lib bloodtex` in the host checkout to verify the bundle, PDF bytes, SyncTeX and failure handling.

From the BloodTex checkout, with the pinned [Blood toolchain](TOOLCHAIN.md) and an original [CTAN AMSFonts archive](https://mirrors.ctan.org/fonts/amsfonts.zip) available locally, build both variants into a fresh directory.

```powershell
$blood = Join-Path $env:LOCALAPPDATA 'Blood\toolchains\v0.0.26\bin\blood.exe'
$fonts = 'C:\Downloads\amsfonts.zip'
$artifacts = Join-Path $PWD 'out\build'
New-Item -ItemType Directory -Path $artifacts -Force | Out-Null
& $blood build --release -o "$artifacts\plain.exe"
if ($LASTEXITCODE -ne 0) { throw 'Blood build failed' }
python tests/package_portable.py --bloodtex "$artifacts\plain.exe" --amsfonts $fonts --output "$artifacts\standalone\bloodtex.exe"
python tests/package_portable.py --bloodtex "$artifacts\plain.exe" --amsfonts $fonts --editor --output "$artifacts\editor\bloodtex.exe"
& "$artifacts\editor\bloodtex.exe" --font-license
```

The packager checks the archive digest, extracts only the font files named by the compiler's metrics plus the OFL license, and appends them to a fresh executable. It refuses to overwrite an existing output. The compiler validates the stored entries and reads them from its own binary. Embed or distribute the complete file. Tools that strip overlays from executables also strip this font bundle.

Times New Roman is resolved on the target machine. The bundle contains no proprietary Windows fonts. For explicit `fontspec` selection, provide the installed TrueType fonts, project font files, or a font directory in `BLOODTEX_FONTS_DIR`. Use `\usepackage{mathptmx}` for the built-in Times-style text and math path. Some mathematical glyphs still use Computer Modern. Other font and script limitations are listed in [the compatibility notes](SPEC.md).

## Host contract

- The editor bundle defaults to compressed source maps. `-synctex=1` writes `main.synctex.gz`, `-synctex=-1` writes `main.synctex` and `-synctex=0` disables generation. An explicit flag overrides either bundle's default.
- Auxiliary files use the PDF stem. A job can create `.aux`, `.log`, `.toc`, `.lof`, `.lot`, a source map and, with `-recorder`, `.fls`. Keep these files outside watched source paths. Only use the source map for the most recent successful compile and the requested mode.
- Setting `REFRACT_PDF_STDOUT=1` streams raw PDF bytes directly to stdout on a normal compile and suppresses the stdout completion or draft summary line. Diagnostics and warnings remain on stderr (unless suppressed by `-interaction=batchmode`). `-o`, `-jobname`, and `-output-directory` still name the stem and directory for auxiliary files, `.fls`, and SyncTeX output (`.synctex` / `.synctex.gz`). With `-draftmode`, no PDF is written or streamed and stdout remains empty while sidecars are still written. Hosts should drain stdout and stderr concurrently and accept streamed bytes only on exit status 0. When unset, empty, or set to any value other than `1`, the CLI retains its normal file-output behavior.
- Sources and graphic assets are resolved relative to the project and root document. Nested paths, spaces, UTF-8 names, `\graphicspath`, and repeated placements are covered by the integration tests. Avoid custom path rewrites before invoking the compiler.
- A diagnostic such as `shared/intro.tex:3:8: error: undefined control sequence` is suitable for source navigation. Locations are one-based. The error message may include the original source line and a caret. Read both output streams. `-interaction=batchmode` suppresses terminal output.
- Native PDF text, embedded fonts, links and named destinations are available to the retained preview. An imported PDF figure contributes static page content. Page annotations and navigation from the original PDF are omitted.
- Shell escape is disabled. Run untrusted documents in a host-controlled sandbox with access restricted to the intended project and font resources. The CLI itself can read local files supplied as document inputs.

## Test an integration without editing the host

The legacy `verify_refract.py` harness requires a checkout containing the older `native/src/tex/bloodtex.rs` adapter. For current streaming builds, use the host tests above. `verify_refract.py` reads the checkout and makes a temporary copy of the relevant files. It inserts a test binary and additional Rust tests into that copy. It never replaces the source checkout's resource. Cargo uses the existing offline dependency cache. Both the temporary directory and Cargo target directory must be outside the checkout.

```powershell
python tests/verify_project.py --bloodtex "$artifacts\editor\bloodtex.exe" --portable
python tests/verify_synctex.py --bloodtex "$artifacts\editor\bloodtex.exe" --editor --reader
python tests/verify_refract.py --bloodtex "$artifacts\editor\bloodtex.exe" --editor --refract-source 'C:\Source\Refract' --target-dir 'C:\BuildCache\refract'
```

For an additional end-to-end project test supply `--project C:\Documents\sample\main.tex --pages 3` with the expected page count. The test copies the sample, runs the host's real compiler invocation, opens the retained PDF, extracts text, resolves links, and renders the result. On Windows it exercises the native Windows PDF renderer. No UI session is required.


## Preview worker

Set both `REFRACT_PREVIEW_WORKER=1` and `REFRACT_PDF_STDOUT=1`. Start the editor build with `main.tex -synctex=0 -o path/to/main.pdf` in the project directory. Use an isolated output directory for auxiliary reads. Draft and recorder flags are unsupported.

Send eight ASCII decimal digits giving the UTF-8 byte count (1 through 33554432), followed by the root source. Read a decimal length terminated by LF and that many PDF bytes before sending the next request. Close stdin to stop. Discard incomplete replies and restart on errors or EOF. Run `python tests/preview_worker.py path/to/bloodtex-refract.exe` with pdftotext available to check the protocol.

For a private snapshot that remains immutable throughout the life of the process, the host can set `REFRACT_IMMUTABLE_INPUTS=1` to cache relative input files and decoded graphics in the worker. Restart the worker whenever the snapshot changes, including when a file is added or removed. Leave this off when compiling in a mutable working directory.

When `REFRACT_IMMUTABLE_INPUTS=1` is active, the host may also set `REFRACT_PDF_DELTA=1`. Eligible single-line standalone paragraph edits in top-level `/CMR10` `/F1` (10pt or 11pt) body text that remain within the line width are answered with a delta frame instead of a full PDF: `D<new_total> <str_start> <old_len> <new_len> <len_pos> <new_stream_len> <obj_id> <delta>\n` followed by `<new_len>` raw replacement bytes. The `/Length` slot at `len_pos` is 10 bytes right-aligned space-padded ASCII. Edits moving to a different line after a delta, changing `startxref` digit count, containing sentence-ending punctuation followed by a space, or otherwise non-eligible fall back to the normal `<pdf_bytes>\n<pdf>` response. Incoming preview frames normalize CRLF/CR line endings before diffing and caching.
