<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="logos/bloodtex-dark.svg">
    <img alt="BloodTex" src="logos/bloodtex.svg" width="400">
  </picture>

**LaTeX documents, compiled to PDF in Blood.**

[Build](#build) · [Compile](#compile-a-document) · [Examples](#examples) · [Status](GOAL.md) · [Docs](docs/)

</p>

> [!WARNING]
> **BloodTex is experimental and does not yet claim full LaTeX2e/TeX Live parity.**
> It targets Windows x86-64 and pins Blood `0.0.23`. Current verification results and remaining gaps are tracked in [GOAL.md](GOAL.md).

BloodTex reads UTF-8 `.tex` documents and writes PDF output using a Blood implementation of the lexer, parser, layout engine, and PDF writer.

- **Documents and layout.** Classes, metadata, title pages, sectioning, tables of contents, footnotes, page geometry, and headers and footers.
- **Typography.** Text styles, font sizes, colors, rules, paragraph breaking, and inline flow.
- **Mathematics.** Inline and display math, fractions, matrices, alignment environments, and equation tags.
- **Environments.** Lists, tables, floats, minipages, verbatim text, theorems, and local style files.
- **References.** Labels, cross-references, citations, bibliographies, and clickable PDF links.
- **Unicode.** UTF-8 input, CID fonts, multilingual scripts, and right-to-left visual ordering.
- **Vector graphics.** Drawing primitives for TikZ-style lines, connectors, arrowheads, circles, and ellipses.

## Build

From the repository root, with Blood `0.0.23` available on `PATH`:

```powershell
blood check
blood lint
blood test
blood build
```

[package.blood](package.blood) selects `bloodtex.main` and declares the filesystem, environment, and stdio capabilities required by the CLI. The build produces `bloodtex.exe`.

## Compile a document

```powershell
.\bloodtex.exe --help
.\bloodtex.exe -o out/minimal_article.pdf tests/parity/01_document_commands/minimal_article.tex
```

The CLI contract is:

```text
bloodtex [options] <input.tex>

Options:
  -o, --output <path>  Write PDF output to <path>
  -h, --help           Show this help message
```

Without `-o` or `--output`, BloodTex replaces the input's `.tex` suffix with `.pdf` and writes beside the source file. Parse and I/O failures exit with status `1`; usage errors exit with status `2`. Diagnostics include the source path, line, and column whenever available.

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

## Status and roadmap

The documented gaps to full traditional LaTeX2e/TeX Live parity include embedded TrueType font subsetting, Liang-based automatic hyphenation, complete catcode and register support, and advanced TikZ/`pgfplots` features. See [GOAL.md](GOAL.md) for the current verification gates and progress log rather than treating the included corpus as a complete compatibility claim.

## License

BloodTex is released under the [MIT License](LICENSE). External tools and fonts remain subject to their own licenses.
