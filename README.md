<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="logos/bloodtex-dark.svg">
    <img alt="BloodTex" src="logos/bloodtex.svg" width="400">
  </picture>

**LaTeX documents, compiled to PDF in Blood.**

[0.0.17 release notes](docs/releases/v0.0.17.md) · [Build](#build) · [Compile](#compile-a-document) · [Refract](docs/REFRACT.md) · [Tests](docs/VERIFY.md)

</p>

BloodTex compiles UTF-8 LaTeX to PDF using a native Blood lexer, parser, layout engine and PDF writer. The Windows portable builds include Computer Modern font programs and can run without an installed TeX distribution.

> [!NOTE]
> BloodTex is experimental. Read the [compatibility notes](docs/SPEC.md) for supported features and limitations. Important documents should be checked against the intended reference engine.

## Compile a document

[Build from source](#build) or extract a Windows portable archive if you have one. Use `bloodtex.exe` for the command line or `refract\bloodtex.exe` for an editor that should generate a compressed SyncTeX map by default. Run from the project directory.

```powershell
.\bloodtex.exe --version
.\bloodtex.exe main.tex
.\bloodtex.exe -synctex=1 -recorder chapters\paper.tex -o preview.pdf
.\bloodtex.exe --help
```

By default, outputs use the input stem beside the source file. `-o` selects an explicit PDF path. `-jobname` and `-output-directory` select a different stem and an existing output directory. `-draftmode` runs layout without writing a PDF. `-synctex=1`, `-synctex=-1` and `-synctex=0` select gzip, plain or disabled source maps. Shell escape is disabled.

Successful jobs exit with status 0. Compilation failures exit with status 1 and invalid invocations exit with status 2. Source-aware diagnostics include a path, line and column. The [editor integration guide](docs/REFRACT.md) describes supported launch options, output files, and native preview tests.

### Font and graphics example

This example needs an installed Times New Roman family. To try the Times-style fallback, replace the two `fontspec` lines with `\usepackage{mathptmx}`.

```tex
\documentclass{article}
\usepackage{fontspec}
\setmainfont{Times New Roman}
\usepackage{tikz}
\usetikzlibrary{arrows.meta}
\begin{document}
A labelled vector diagram.
\begin{tikzpicture}
  \draw[blue,thick,-{Stealth[length=3mm]}] (0,0) -- (3,0);
  \node[above] at (1.5,0) {Flow};
\end{tikzpicture}
\end{document}
```

`graphicx` supports PNG, JPEG and static PDF figures. Common TikZ overlays, image annotations, arrow tips, and image scaling and clipping are covered by [reference tests](docs/PARITY.md). The portable build includes the AMS font license. Run `bloodtex --font-license` to view it. Windows fonts are resolved locally.

## Build

The target is Windows x86-64 with [Blood 0.0.26](https://github.com/anomalyco/blood/releases/tag/v0.0.26). From the checkout root with the pinned compiler on `PATH`, run the following commands.

```powershell
blood check --all-errors
blood lint
blood test
blood build --release -o .\bloodtex.exe
.\bloodtex.exe tests/parity/01_document_commands/minimal_article.tex -o minimal.pdf
```

The [toolchain guide](docs/TOOLCHAIN.md) covers building without changing `PATH`. To ship a single executable, see [portable packaging](docs/REFRACT.md#packaging-the-compiler).

## Examples

The [42-case parity corpus](tests/parity/manifest.json) covers 34 positive cases and 8 error cases:

| Directory | Coverage |
| --- | --- |
| [`01_document_commands/`](tests/parity/01_document_commands/) | Classes, metadata, inputs, macros, footnotes, boxes, and spacing |
| [`02_sectioning/`](tests/parity/02_sectioning/) | Section hierarchy, counters, contents, and appendices |
| [`03_text_styles/`](tests/parity/03_text_styles/) | Font styles, sizes, grouping, spacing, and breaks |
| [`04_environments/`](tests/parity/04_environments/) | Lists, tables, floats, verbatim text, and theorems |
| [`05_math/`](tests/parity/05_math/) | Math delimiters, symbols, matrices, alignment, and theorems |
| [`06_labels_references/`](tests/parity/06_labels_references/) | References, citations, hyperlinks, and undefined labels |
| [`07_packages/`](tests/parity/07_packages/) | Geometry, headers, tables, colors, graphics, and listings |
| [`08_unicode/`](tests/parity/08_unicode/) | Diacritics, punctuation, multilingual scripts, and UTF-8 columns |
| [`09_errors/`](tests/parity/09_errors/) | Source-aware diagnostics for malformed documents |

The PowerShell runners in [tests/parity/](tests/parity/) execute the corpus, capture diagnostics, and inspect PDF structure, text, geometry, and rendered pages.

## Repository map

| Path | Contents |
| --- | --- |
| [`lexer.blood`](lexer.blood), [`parser.blood`](parser.blood) | Scanning and parsing |
| [`layout.blood`](layout.blood), [`pdf.blood`](pdf.blood) | Typesetting and PDF output |
| [`cli.blood`](cli.blood), [`main.blood`](main.blood) | Command-line entry point |
| [`logos/`](logos/) | Light and dark SVG wordmarks and icon |
| [`docs/`](docs/) | Specification and verification notes |
| [GOAL.md](GOAL.md) | Objective, checkpoints, and current project status |

## Verification and benchmarks

[Verification instructions](docs/VERIFY.md) cover the unit and integration suites, the 42-case corpus, comparisons with pdfLaTeX and XeLaTeX, and end-to-end performance measurements. [GOAL.md](GOAL.md) records compiler milestones. Passing the corpus establishes compatibility with those fixtures only.

## License

BloodTex is released under the [MIT License](LICENSE). The [English hyphenation patterns](englishpatterns.blood) retain their original redistribution terms. Third-party tools and fonts remain under their own licenses.
