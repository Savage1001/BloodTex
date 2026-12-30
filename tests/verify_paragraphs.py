"""Compare paragraph breaks, glyph positions and fontspec punctuation with XeLaTeX.

Requires PyMuPDF, XeLaTeX and the Windows families Times New Roman,
Arial and Consolas. All inputs are generated in an isolated directory.
"""

import argparse
from pathlib import Path
import shutil
import statistics
import tempfile
import unicodedata

import pymupdf

from tex_oracle import DEFAULT_EXE, compile_tex


PARAGRAPHS = (
    "The library opens at eight in the morning. Before lunch, return your books to the shelf "
    "near the front entrance. Please leave the newspapers on the table for the next reader.",
    "At the entrance: turn right, follow the corridor, and wait for the next tour. The guide "
    "will give each person a map, a pencil, and a ticket.",
    "Water, wind, and sunlight have changed the valley for centuries. A field team recorded the "
    "new shore each spring; in October, they measured the rocks at the old landing.",
    "This is a short paragraph with an unusually repetitive ending. The last word is important.",
    "Peter made an exceptional discovery last night. It was an old violin, complete with a "
    "case, a spare set of strings, and a letter from the original owner.",
    "Figure 19: Comparison of vertical positions for the individual samples, as recorded at the "
    "end of the experiment.",
    "Conventional typesetting separates the measurement of a paragraph from its final "
    "appearance. Some combinations of letters are slightly closer together than others.",
    "We knew the answer: the first line, by itself, gave enough information. The rest of the "
    "page contained comments from the committee.",
    "A train leaves at midnight, another at two, and the last one at three. Will Fred arrive in "
    "time? We hope so!",
    "The signal passed through two filters; the first was red, the second was green. After the "
    "test, the students moved the prism to the right and read the scale again.",
    r"Here we use \textit{italic type} and \textbf{bold type} with punctuation. A paragraph may "
    "need more than one line to show how a word fits when the style changes.",
    r"Uniform spacing can be useful. \frenchspacing Some places, however, need a wider space "
    "after each period. Look at these sentences. Can you see where it changes?",
    "We are planning, designing, implementing, and testing a system for mathematical "
    "communication. This will involve carefully measuring the widths of many varieties of type.",
    "The temperature rose gradually throughout the afternoon. Our observations were consistent "
    "with previous measurements of atmospheric conditions during the summer.",
    "This study compares the effects of different arrangements of the metal plates. The "
    "resulting map shows how the position of the source influences the readings.",
)

QUOTES = "`Solo' ``Pair'' Isn't it? A--B---C '' << >> !` ?`"
PUNCTUATION = (
    QUOTES,
    r"{\sffamily " + QUOTES + "}",
    r"\texttt{" + QUOTES + "}",
    r"{\fontspec{Times New Roman}" + QUOTES + "}",
    r"{\addfontfeatures{Ligatures=TeX}" + QUOTES + "}",
    r"{\addfontfeatures{Ligatures=TeXReset}" + QUOTES + "}",
    r"{\addfontfeatures{Mapping=tex-text}" + QUOTES + "}",
    r"{\ttfamily\addfontfeatures{Ligatures=TeX}" + QUOTES + "}",
    r"\verb|" + QUOTES + "|",
    r"\textquotesingle{} \textasciigrave{} \textquotedbl{} \textquoteleft{} "
    r"\textquoteright{} \textendash{} \textemdash{}",
    r"\textquotedblleft{} \textquotedblright{} \textless{} \textgreater{} \textasciitilde{}",
    "He said \"yes\". It`s `his' ,,note''.",
    r"{\itshape " + QUOTES + "}",
)


def cases():
    result = {}
    for width in (468, 392, 320, 280, 248):
        for index, paragraph in enumerate(PARAGRAPHS):
            result[f"{width}bp-{index + 1}"] = (
                rf"\begin{{minipage}}[t]{{{width}bp}}" + "\n" + paragraph + "\n" + r"\end{minipage}"
            )
    for index, text in enumerate(PUNCTUATION):
        result[f"punctuation-{index + 1}"] = text
    return result


def document(inputs):
    return r"""\documentclass[12pt,letterpaper]{article}
\usepackage[margin=1in]{geometry}
\usepackage{fontspec}
\setmainfont{Times New Roman}
\setsansfont{Arial}
\setmonofont{Consolas}
\setlength{\parindent}{0pt}
\pagestyle{empty}
\begin{document}
""" + "\n\\newpage\n".join(inputs.values()) + "\n\\end{document}\n"


def read(path):
    pages = []
    with pymupdf.open(path) as doc:
        for page in doc:
            rows = {}
            for block in page.get_text("rawdict", flags=0)["blocks"]:
                for line in block["lines"]:
                    for span in line["spans"]:
                        for glyph in span["chars"]:
                            if glyph["c"].isspace():
                                continue
                            x, y = glyph["origin"]
                            # Consolas maps both hyphen codes to the same glyph.
                            text = unicodedata.normalize("NFKC", glyph["c"]).replace("\u2010", "-")
                            rows.setdefault(round(y, 1), []).append((text, x))
            pages.append([("".join(c for c, _ in rows[y]), [x for _, x in rows[y]]) for y in sorted(rows)])
    return pages


def run(args, root):
    inputs = cases()
    tex = document(inputs)
    actual = read(compile_tex(args.bloodtex, root / "blood", tex))
    reference = read(compile_tex(args.xelatex, root / "reference", tex, reference=True))
    if len(actual) != len(inputs) or len(reference) != len(inputs):
        raise AssertionError(f"Expected {len(inputs)} pages, got {len(actual)} vs {len(reference)}")
    errors = []
    failed = 0
    for name, a, b in zip(inputs, actual, reference):
        if not b or [row[0] for row in a] != [row[0] for row in b]:
            print(name, "line text differs", [r[0] for r in a], "vs", [r[0] for r in b])
            failed += 1
            continue
        if any(len(x) != len(y) for (_, x), (_, y) in zip(a, b)):
            print(name, "glyph counts differ")
            failed += 1
            continue
        delta = [abs(x - y) for (_, xs), (_, ys) in zip(a, b) for x, y in zip(xs, ys)]
        errors.extend(delta)
        if max(delta) > 0.4:
            print(name, f"maximum horizontal difference of {max(delta):.3f} bp")
            failed += 1
    print(f"Paragraphs and punctuation passed={len(inputs) - failed} failed={failed}")
    if errors:
        print(f"Compared {len(errors)} glyph positions, median error {statistics.median(errors):.3f} bp, "
              f"maximum {max(errors):.3f} bp")
    return int(failed > 0)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bloodtex", type=Path, default=DEFAULT_EXE)
    parser.add_argument("--xelatex", default=shutil.which("xelatex"))
    parser.add_argument("--keep", type=Path, help="Keep generated jobs in a new directory")
    args = parser.parse_args()
    args.bloodtex = args.bloodtex.resolve()
    if not args.bloodtex.is_file() or not args.xelatex or not shutil.which(args.xelatex):
        parser.error("build BloodTex and install XeLaTeX or pass --bloodtex and --xelatex")
    if args.keep:
        args.keep.mkdir(parents=True, exist_ok=False)
        return run(args, args.keep)
    with tempfile.TemporaryDirectory(prefix="bloodtex-paragraphs-") as temp:
        return run(args, Path(temp))


if __name__ == "__main__":
    raise SystemExit(main())
