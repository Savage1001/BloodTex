# BloodTex compiler scope

BloodTex reads a UTF-8 LaTeX root document and writes a PDF. The lexer, package handling, expansion, layout engine, font processing, graphics decoders and PDF writer are implemented in Blood. Reference TeX programs are used in the [test suite](VERIFY.md).

## Document model

- Article, report and book documents support common paper sizes, one or two columns, geometry, page styles, front and main matter, heading hierarchies, title pages, counters and lists of contents.
- Paragraphs support inline styles, font selection, text decorations, discretionary breaks, English hyphenation, interword adjustment and line breaking. Layout accounts for boxes, footnotes, tabular material and common float placements.
- Cross-references and citations are collected before layout. Page-sensitive references can trigger additional internal layout passes. The command writes auxiliary data and PDF links with named or direct destinations.
- The native math implementation covers common inline and display formulas, scripts, fractions, roots, matrices, accents, delimiters, alignment, numbering and labels. Several AMS environments and theorem styles are available.
- Local style files can define macros and environments using supported TeX primitives. The engine implements a subset of assignments, token registers, dimensions, conditionals, scoping and category codes.

### Optional inputs

Use `\IfFileExists{file}{yes}{no}` for project files and built-in packages. `\InputIfFileExists{file}{before}{otherwise}` runs the success code before reading the file. A name without an extension can resolve to a `.tex` file. Literal choices are evaluated before expanding input files. Only the chosen argument contributes text, file reads and source links. Macro-generated filenames and arbitrary expansion in a condition can differ from TeX.

## Fonts and images

`fontspec` supports main, sans and mono families, inline font switches, named families and faces, and local TrueType fonts. You can select fonts by family, PostScript name or relative filename.

```tex
\usepackage{fontspec}
\IfFontExistsTF{Times New Roman}
  {\setmainfont{Times New Roman}}
  {\setmainfont{Liberation Serif}}
\setsansfont[Scale=MatchLowercase]{Arial}
```

This example needs Arial and one of the two serif families. `\IfFontExistsTF` checks for readable font metrics and permission to subset the font. A restricted font or an unsupported outline format can select the fallback even when the operating system lists the family. Font lookups are shared within a compilation. Subsequent builds see font changes.

`\defaultfontfeatures` sets global defaults or targets family commands and font names. Its `+` form appends features. Numeric `Scale`, `ScaleAgain`, `MatchLowercase`, `MatchUppercase` and `MatchAveragecase` affect text measurement and PDF output. Matching uses the font's recorded metrics or its lowercase and capital outlines. A `\newfontfamily` can select the family's bold and italic variants. A `\newfontface` keeps its selected face through shape changes unless you supply explicit variants.

Use `\addfontfeatures` or `\addfontfeature` inside a group to change the current selection. A local change can set a scale, a color (`Color` or `Colour`), tracking (`LetterSpace` in percent of an em) and horizontal kerning. Scaling, tracking, kerning and color changes share the underlying PDF font subset.

```tex
\newfontfamily\LabelFont[WordSpace=1.25]{Arial}
\begin{document}
Normal {\LabelFont An {\addfontfeatures{ScaleAgain=1.2,Color=1248EE,LetterSpace=4}AV label} here.}
{\addfontfeatures{Kerning=Off}AV} AV
\end{document}
```

Set `WordSpace` on a font declaration or `\fontspec`. The first value sets the normal interword width. Custom stretch and shrink factors are not implemented. Using `WordSpace` in `\addfontfeatures` produces a source-located diagnostic. Embedded text supports italic correction (`\/` and `\nocorr`), sentence spacing, `\@`, `\frenchspacing` and `\nonfrenchspacing`.

For TrueType text, BloodTex reads horizontal advance adjustments from the Latin or default OpenType `kern` feature. It handles explicit pairs, glyph classes and extension lookups, with legacy horizontal format 0 `kern` tables as a fallback. `Kerning=On`, `Kerning=Off` and `RawFeature=+kern` or `-kern` control these adjustments. This is a subset of OpenType. Other script-specific positioning, glyph substitution, variable font axes and complex shaping can differ from XeLaTeX.

For Times-style documents, `mathptmx` uses Times-style text and selected math characters alongside Computer Modern symbols. It does not reproduce every mathematical glyph or metric from a traditional TeX installation.

`graphicx` can place PNG, JPEG and selected pages of static PDF figures. It supports common dimensions, scaling, rotation, crop rectangles, clipping, page boxes and aspect constraints. PNG support includes indexed color, transparency, packed samples, 16-bit channels and Adam7. Static PDF imports retain text and vectors using Form XObjects, handle inherited resources and page rotation, and accept plain or Flate-compressed page contents. Encrypted documents, interactive actions and some PDF filters are unsupported. Page annotations are omitted.

TikZ support includes a subset of `arrows.meta`, `calc` and `positioning`. A named image node can provide the axes of an overlay. For example, place the image at the origin with `anchor=south west,inner sep=0pt,outer sep=0pt` and set `x={(photo.south east)},y={(photo.north west)}` in a scope. Then `(0.5,0.5)` denotes the middle of the image.

The [diagram tests](PARITY.md#tikz-and-image-overlays) exercise named anchors, interpolation and projection, ordered transforms, relative coordinates, arcs and curves, smooth plots, connected boxes, line styles and color mixes. The compiler implements these operations directly. Arbitrary PGF code, custom shapes and library handlers remain outside this subset.

## Compatibility limits

BloodTex is an experimental implementation of common LaTeX behavior. Arbitrary TeX programs, complete LaTeX2e or expl3 package execution, every class and style, exact font shaping, full PGF/TikZ and pgfplots, and exact float/page placement across all documents remain outside verified coverage. Some unsupported options may have no effect. Documents that depend on external tools or shell commands require a separate workflow. Compare important output with the intended reference engine.

The [test methodology](PARITY.md) distinguishes matching content, dimensions, annotations and selected rendering checks from complete visual equivalence.

