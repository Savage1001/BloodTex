"""Compare fixed figures, caption baselines and minipage rows with LaTeX.

The reference engine needs graphicx, geometry and float. Pass --float-sty
to stage a local float.sty only in the reference directory. XeLaTeX uses
fontspec and the installed Times New Roman family.
"""

import argparse
import json
from pathlib import Path
import shutil
import statistics
import tempfile
import unicodedata

import pymupdf

from tex_oracle import DEFAULT_EXE, compile_tex
from verify_graphics import gradient


def picture(height, width=70):
    return rf"\includegraphics[height={height}bp,width={width}bp]{{color.png}}"


def pair(content):
    return content + "\\hfill\n" + content


def figure(body, caption="Example caption."):
    text = f"\\caption{{{caption}}}\n" if caption else ""
    return "\\begin{figure}[H]\n\\centering\n" + body + "\n" + text + "\\end{figure}"


def flow_cases():
    image = picture(60, 100)
    parts = {
        "F": figure(image),
        "I": figure(image, None),
        "W": figure(image, "Model study for the first group of data and the second group "
                    "of samples with a longer caption. Closing remark."),
        "S": r"\section{Heading}",
        "U": r"\subsection{Subtitle}",
        "P": "Paragraph with a descender.",
        "Q": "Line with no low letters.",
    }
    patterns = (
        "FF FSF FUF FWF UF SF PF FU FUP FSP FPU FP PUF FUFUF FIF IUF PFP IFI "
        "WW WUW WUF QF FQ QUF SUF FSUF FSUP IIF FFU"
    )
    return {key: "\n\n".join(parts[ch] for ch in key) for key in patterns.split()}


def minipage(content, position, width, height=""):
    extra = f"[{height}][c]" if height else ""
    return (rf"\begin{{minipage}}[{position}]{extra}{{{width}\linewidth}}" +
            "\n\\centering\n" + content + "\n\\end{minipage}")


def row_cases():
    cases = {}
    images = pair(picture(56.5, 76))
    for name, separator in {
        "medium": r"\par\medskip", "paragraph": r"\par", "big": r"\par\bigskip",
        "blank": "\n\n", "positive": r"\\[3pt]", "negative": r"\\[-.2em]",
    }.items():
        cases[name] = figure(images + separator + "\n" + images)
    for pos in ("t", "c", "b"):
        label = "Descriptive label."
        ordinary = picture(65) + "\\\\[0pt]\n" + label
        spaced = picture(91.4) + "\\\\[0.4em]\n" + label
        compact = picture(74) + "\\\\[-0.2em]\n" + label
        left = r"\fbox{" + minipage(compact, pos, "0.87", "1.4in") + "}"
        outer = pair(minipage(left, "t", ".46"))
        framed = r"\fbox{" + minipage(compact, pos, "0.42", "1.4in") + "}"
        cases[f"{pos}-label"] = figure(pair(minipage(ordinary, pos, ".42")))
        cases[f"{pos}-spaced"] = figure(pair(minipage(spaced, pos, ".42")))
        cases[f"{pos}-plain"] = figure(pair(minipage(picture(76), pos, ".42")))
        cases[f"{pos}-no-caption"] = figure(pair(minipage(spaced, pos, ".42")), None)
        cases[f"{pos}-nested"] = figure(outer)
        cases[f"{pos}-framed"] = figure(pair(framed))
        cases[f"{pos}-two-rows"] = figure(outer + "\n\\par\\medskip\n" + outer)
    return {key: body + "\n\n\\subsection{Subtitle}\n\nParagraph." for key, body in cases.items()}


def document(size, gap, xelatex, cases):
    family = r"\usepackage{fontspec}\setmainfont{Times New Roman}" if xelatex else ""
    contents = "\n\\clearpage\n".join(cases.values())
    return rf"""\documentclass[{size}pt,letterpaper]{{article}}
\usepackage[margin=1in]{{geometry}}
\usepackage{{graphicx,float}}
{family}
\setlength{{\parindent}}{{0pt}}
\setlength{{\parskip}}{{{gap}pt plus 1pt minus 1pt}}
\pagestyle{{empty}}
\begin{{document}}
{contents}
\end{{document}}
"""


def read_pages(path):
    pages = []
    with pymupdf.open(path) as doc:
        for page in doc:
            lines = {}
            for block in page.get_text("dict", flags=0)["blocks"]:
                for line in block["lines"]:
                    for span in line["spans"]:
                        text = "".join(unicodedata.normalize("NFKC", span["text"]).split())
                        if text:
                            x, y = span["origin"]
                            lines.setdefault(round(y, 2), []).append((x, text))
            images = sorted((row["bbox"] for row in page.get_image_info()), key=lambda r: (r[1], r[0]))
            pages.append({
                "text": ["".join(s for _, s in sorted(lines[y])) for y in sorted(lines)],
                "baselines": sorted(lines),
                "images": images,
            })
    return pages


def compare(actual, expected):
    issues = []
    if actual["text"] != expected["text"]:
        issues.append(f"line content: {actual['text']} vs {expected['text']}")
    if len(actual["images"]) != len(expected["images"]):
        issues.append("image count differs")
    vertical = [abs(a - b) for a, b in zip(actual["baselines"], expected["baselines"])]
    horizontal = []
    for box, ref in zip(actual["images"], expected["images"]):
        horizontal.extend(abs(box[n] - ref[n]) for n in (0, 2))
        vertical.extend(abs(box[n] - ref[n]) for n in (1, 3))
    dx, dy = max(horizontal, default=0), max(vertical, default=0)
    if dx > 0.65 or dy > 1.25:
        issues.append(f"maximum differences of {dx:.2f} bp horizontally, {dy:.2f} bp vertically")
    return issues, vertical


def run(args, root):
    results = []
    errors = []
    files = {"color.png": gradient(30, 18)}
    reference_files = dict(files)
    if args.float_sty:
        reference_files["float.sty"] = args.float_sty.read_bytes()
    for size in (10, 11, 12):
        for group, gap, cases in (("flow", 0, flow_cases()), ("flow", 6, flow_cases()),
                                  ("rows", 6, row_cases())):
            folder = root / f"{group}-{size}-{gap}"
            source = document(size, gap, args.reference == "xelatex", cases)
            actual = read_pages(compile_tex(args.bloodtex, folder / "blood", source, files=files))
            expected = read_pages(compile_tex(args.engine, folder / "reference", source,
                                              files=reference_files, reference=True))
            if len(expected) != len(cases) or len(actual) != len(cases):
                raise AssertionError(f"{folder.name} expected {len(cases)} pages, "
                                     f"got {len(actual)} from BloodTex and {len(expected)} from LaTeX")
            for name, a, b in zip(cases, actual, expected):
                issues, deviations = compare(a, b)
                errors.extend(deviations)
                results.append({"case": f"{folder.name}/{name}", "issues": issues, "actual": a, "reference": b})
                if issues:
                    print(results[-1]["case"], *issues)
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(results, indent=2), encoding="utf-8")
    failures = sum(bool(case["issues"]) for case in results)
    print(f"Fixed figures vs {args.reference} passed={len(results) - failures} failed={failures} "
          f"vertical error mean={statistics.mean(errors):.3f} max={max(errors):.3f} bp")
    return int(failures > 0)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bloodtex", type=Path, default=DEFAULT_EXE)
    parser.add_argument("--reference", choices=("pdflatex", "xelatex"), default="pdflatex")
    parser.add_argument("--engine", help="Path to the selected LaTeX executable")
    parser.add_argument("--float-sty", type=Path)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--keep", type=Path, help="Keep generated jobs in a new directory")
    args = parser.parse_args()
    args.bloodtex = args.bloodtex.resolve()
    args.engine = shutil.which(args.engine or args.reference)
    if not args.bloodtex.is_file() or not args.engine:
        parser.error("build BloodTex and install the selected reference engine")
    if args.keep:
        args.keep.mkdir(parents=True, exist_ok=False)
        return run(args, args.keep)
    with tempfile.TemporaryDirectory(prefix="bloodtex-figures-") as temp:
        return run(args, Path(temp))


if __name__ == "__main__":
    raise SystemExit(main())

