# Interpreting the compatibility tests

BloodTex has several complementary test suites. The [fixed manifest](../tests/parity/manifest.json) is a regression baseline. Its cases include positive documents and expected failures. The [verification guide](VERIFY.md) explains the local tools and commands.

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

## What the checks establish

1. Compile each corpus case with the specified input files, options and pass count. Check the requested status code. Negative cases exercise diagnostics, source locations and the absence of new PDF output.
2. Inspect successful PDFs using the runner's structural checks and external validators. The expected text, missing text, page count and paper dimensions are properties of a case. A matching page count alone cannot establish correct page content.
3. Generate independent reference documents with pdfLaTeX or XeLaTeX. Compare words, formula pieces, coordinates, paragraph breaks, labels, navigation, and graphical primitives using the relevant `tests/verify_*.py` script. Each script states its tolerance or checks an exact discrete value.
4. For optimizations with no intended rendering change, compare the previous and new BloodTex PDFs at the same date and with identical fonts. `verify_pdf_equivalence.py` checks every page's text, page size, annotations, actual destination coordinates and rasterized pixels, plus the document outline and page labels.
5. Verify the editor contract separately. Use the [temporary Refract host](REFRACT.md#test-an-integration-without-editing-the-host) for native rendering, retained text, links, diagnostics, rebuilds and SyncTeX jumps.

## Font selection and spacing

The [font tests](../tests/verify_fontspec.py) use FontTools to build small TrueType faces with known advances, pair adjustments and embedding permissions. The default run checks scoped features, conflicting OpenType and legacy kerning values, PDF font reuse, edited files and diagnostics. The installed-font run also compares character positions, type sizes, colors and face names against XeLaTeX on Windows. It requires Times New Roman, Arial, Calibri, Consolas, Verdana, Georgia, Trebuchet MS and Cambria.

```powershell
python tests/verify_fontspec.py --bloodtex .\bloodtex.exe
python tests/verify_fontspec.py --bloodtex .\bloodtex.exe --installed
```

## Page geometry

[Geometry comparisons](../tests/verify_geometry.py) run 105 documents covering 332 pages against each selected engine. The tests read the PDF sheet size, text origin, and image bounds. They compare the image dimensions with the reference engine's logged line width and text height, avoiding scaling error from the reference image. XeLaTeX jobs with font-relative geometry load `fontspec` in both compilers.

```powershell
python tests/verify_geometry.py --bloodtex .\bloodtex.exe
python tests/verify_geometry.py --bloodtex .\bloodtex.exe --reference xelatex
```

These jobs need PyMuPDF, `geometry`, `graphicx`, and `fancyhdr`. Use `--keep` with a new directory to retain the source, PDFs and engine logs. The tests cover paired and inferred margins, named and custom paper sizes, mirrored pages, binding offsets, columns, layout rectangles, and changes to a document in progress. They also check that headers, footers, rules, and footnotes retain the correct positions when a saved layout is restored.

The checks allow 0.03 PDF points of error in sheet dimensions, 0.2 in text-block dimensions, and one point in the text origin. Reserving room for margin notes does not test the placement of `\marginpar` content. The suite does not cover the entire `geometry` package.

## Paragraphs and fixed figures

[Paragraph comparisons](../tests/verify_paragraphs.py) use XeLaTeX with Times New Roman, Arial and Consolas on Windows. They check line breaks, character order and horizontal glyph positions at five widths. The punctuation samples cover font selection, explicit symbols, verbatim input, and scoped TeX ligatures. The reader treats a hyphen and a Unicode hyphen from the same Consolas glyph as equivalent.

```powershell
python tests/verify_paragraphs.py --bloodtex .\bloodtex.exe
```

[Fixed-figure comparisons](../tests/verify_fixed_floats.py) cover the `[H]` placement option in the `float` package for standard 10, 11 and 12 pt articles. Each engine runs 255 generated pages with captions, consecutive figures, headings, paragraph breaks and framed or nested minipages. The checks compare normalized line text, baselines and image bounds. The tolerances are 0.65 PDF point horizontally for images and 1.25 points vertically. Passing these cases leaves general deferred float placement and output routines in other classes open.

```powershell
python tests/verify_fixed_floats.py --bloodtex .\bloodtex.exe
python tests/verify_fixed_floats.py --bloodtex .\bloodtex.exe --reference xelatex
```

Both reference engines need `graphicx`, `geometry` and `float`. To use a local copy of `float.sty`, add `--float-sty path\to\float.sty`. Only the reference job receives that file. The XeLaTeX comparison uses `fontspec` and Times New Roman. Use `--report results.json` for the measured positions and `--keep <new-directory>` to retain the sources and PDFs.

## TikZ and image overlays

The [diagram suite](../tests/verify_tikz.py) generates a PNG and compiles the [same pictures](../tests/tikz_cases.tex) with each engine in separate temporary directories. It requires PyMuPDF and a TeX installation with TikZ. Run both commands from the repository root.

```powershell
python tests/verify_tikz.py --bloodtex .\bloodtex.exe
python tests/verify_tikz.py --bloodtex .\bloodtex.exe --reference xelatex
```

The comparison checks each page's image digest and position, ordered drawing operations, line endpoints, cubic control points, stroke patterns, paint colors and text origins. The geometry tolerance is 0.06 PDF points for diagrams and 0.25 for the text-node case, where glyph measurements also affect placement. Use `--keep` with a new directory to inspect both PDFs and `--report` with a JSON filename to see per-case differences. The separate `verify_graphics.py --fontspec` comparison checks arrow tips, loop-generated markers and Times New Roman.

## How to read failures

- Keep the reference job's log and report missing TeX packages or fonts. The reference runner disables shell escape and automatic package installation.
- When comparing output from separate days, rerun both compilers on the same day if the source contains `\today`. A correct date change alters both the selected text and the rendered pixels.
- Check the full set of requested fonts and their actual embedded programs. A PDF reader may use a substitute that hides a packaging issue.
- A clean structural check does not validate typography. Targeted reference comparisons and inspection of rendered pages remain important.

See the [implementation scope](SPEC.md) for features that can still differ from a full TeX distribution. The runner keeps `parity_claimed` false.
