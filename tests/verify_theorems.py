"""Compare declared theorem counters, headings, labels and proofs with pdfLaTeX."""

import argparse
import json
from pathlib import Path
import shutil
import tempfile
import unicodedata

import pymupdf as mu

from tex_oracle import DEFAULT_EXE, compile_tex, require_engines


def cases():
    common = r"""\documentclass[11pt]{article}
\usepackage{amsthm}
LINKS
\newtheorem{claim}{Claim}[section]
\newtheorem{lem}[claim]{Helper}
\theoremstyle{definition}
\newtheorem{defn}{Definition}
\theoremstyle{remark}
\newtheorem*{aside}{Note}
\begin{document}
\section{First}
\begin{claim}[Boundedness]\label{cl:first}
Alpha begins with $f(x)$.
\end{claim}
\begin{lem}\label{le:second}Beta follows.\end{lem}
\begin{proof}[Direct proof]We can see it.\end{proof}
\begin{defn}[A name]\label{df:one}Gamma text is upright.\end{defn}
\begin{aside}Delta text.\end{aside}
\section{Next}
\begin{lem}[Iteration]\label{le:next}Epsilon in the next section.\end{lem}
\begin{defn}\label{df:two}Zeta definition text.\end{defn}
\noindent Records \ref{cl:first}, \ref{le:second}, \ref{df:one}, \ref{le:next}, \ref{df:two}.NAMES
\end{document}"""
    kernel = r"""\documentclass[11pt]{article}
\newtheorem{fact}{Result}
\newtheorem{obs}[fact]{Observation}
\begin{document}
\setcounter{fact}{4}
\begin{fact}\label{f}Alpha in a result.\end{fact}
\begin{obs}[Quick]\label{o}Beta observation.\end{obs}
\section{Second}
\addtocounter{fact}{2}
\begin{fact}\label{v}Gamma result.\end{fact}
\noindent Records \ref{f}, \ref{o}, \ref{v}.
\end{document}"""
    chapters = r"""\documentclass[11pt,oneside]{report}
\usepackage{amsthm}
\usepackage{hyperref}
\newtheorem{theorem}{Theorem}[chapter]
\newtheorem{result}[theorem]{Consequence}
\newtheorem{exercise}{Exercise}[section]
\newtheorem*{note}{Note}
\begin{document}
\chapter{One}
\begin{theorem}\label{t:one}Alpha in chapter one.\end{theorem}
\section{A}
\begin{exercise}[Exercise A]\label{e:a}Beta exercise text.\end{exercise}
\begin{result}\label{r:one}Gamma follows.\end{result}
\section{B}
\begin{exercise}\label{e:b}Delta proof.\end{exercise}
\chapter{Two}
\begin{result}[Special]\label{r:two}Epsilon in chapter two.\end{result}
\begin{note}Zeta is unnumbered.\end{note}
\appendix\chapter{More}
\begin{theorem}\label{t:three}Theta in the appendix.\end{theorem}
\noindent Records \autoref{t:one}, \autoref{r:one}, \ref{e:a}, \ref{e:b}, \ref{r:two}, \ref{t:three}.
\end{document}"""
    mixed = r"""\documentclass[11pt]{article}
\usepackage{amsmath,amsthm,hyperref}
\swapnumbers
\newtheorem{prop}{Proposition}[section]
\newtheorem{claim}[prop]{Claim}
\swapnumbers
\theoremstyle{definition}
\newtheorem{sample}[prop]{Example}
\begin{document}
\section{Overview}
\begin{prop}[For $x^2$]\label{x}Alpha in a proposition.\end{prop}
\begin{claim}\label{y}Beta follows.\end{claim}
\begin{proof}
Gamma with a calculation.
\[ f(x)=\frac{3}{x^2+1}.\qedhere \]
\end{proof}
\begin{sample}Delta upright.\end{sample}
\begin{proof}[By inspection]Epsilon with a square.\qedhere\end{proof}
\noindent Records \ref{x}, \ref{y}.
\end{document}"""
    return {
        "shared": common.replace("LINKS", "").replace("NAMES", ""),
        "linked": common.replace("LINKS", r"\usepackage{hyperref}").replace(
            "NAMES", r" Names \nameref{cl:first}, \nameref{le:next}."
        ),
        "kernel": kernel,
        "kernel-linked": kernel.replace(
            r"\newtheorem{fact}", r"\usepackage{hyperref}\newtheorem{fact}"
        ),
        "chapters": chapters,
        "mixed": mixed,
    }


def read_document(path):
    labels = [line for line in path.with_suffix(".aux").read_text(encoding="utf-8").splitlines()
              if line.startswith(r"\newlabel")]
    pages = []
    with mu.open(path) as doc:
        for page in doc:
            chars = [(c["c"], c["origin"], span["font"].split("+")[-1])
                     for block in page.get_text("rawdict", flags=0)["blocks"]
                     for line in block.get("lines", []) for span in line["spans"]
                     for c in span["chars"] if not c["c"].isspace()]
            content = "".join(c[0] for c in chars)
            anchors = {}
            for key in ["Alpha", "Beta", "Gamma", "Delta", "Epsilon", "Zeta", "Theta", "Records",
                        "Direct", "Proof", "Byinspection", "Definition", "Helper", "Note", "Observation"]:
                start = content.find(key)
                if start >= 0:
                    _, origin, font = chars[start]
                    anchors[key] = [round(origin[0], 2), round(origin[1], 2), font]
            # amsthm draws four edges. BloodTex emits one stroked rectangle.
            # Compare the left and bottom edges of the resulting squares.
            squares = []
            for item in page.get_drawings():
                box = item["rect"]
                if 474 < box.x0 < 480 and 5 < box.height < 9:
                    squares.append([round(box.x0, 2), round(box.y1, 2)])
            pages.append({
                # Compare text independently of the PDF ActualText encoding of superscripts.
                "words": unicodedata.normalize("NFKC", content), "positions": anchors, "squares": squares,
                "links": [l.get("page") for l in page.get_links()],
            })
    return {"labels": labels, "pages": pages}


def compare(a, b):
    errors = []
    if a["labels"] != b["labels"]:
        errors.append(f"label records {a['labels']} vs {b['labels']}")
    if len(a["pages"]) != len(b["pages"]):
        errors.append("page counts differ")
    for i, (actual, ref) in enumerate(zip(a["pages"], b["pages"]), 1):
        for key in ["words", "links"]:
            if actual[key] != ref[key]:
                errors.append(f"page {i} {key} {actual[key]} vs {ref[key]}")
        for word, (x, y, font) in ref["positions"].items():
            ax, ay, af = actual["positions"].get(word, [0, 0, "missing"])
            if abs(ax - x) > 3 or abs(ay - y) > 4 or font != af:
                errors.append(f"page {i} {word} {(ax, ay, af)} vs {(x, y, font)}")
        squares, target = actual["squares"], ref["squares"]
        if len(squares) != len(target) or any(
            abs(x - a) > 2 or abs(y - b) > 4 for (x, y), (a, b) in zip(squares, target)
        ):
            errors.append(f"page {i} proof marks {squares} vs {target}")
    return errors


def run(args, root):
    results = []
    for name, source in cases().items():
        folder = root / name
        doc = compile_tex(args.bloodtex, folder / "blood", source)
        ref = compile_tex(args.pdflatex, folder / "reference", source, reference=True, passes=2)
        a, b = read_document(doc), read_document(ref)
        if not b["labels"] or not b["pages"][0]["positions"]:
            raise ValueError(f"empty reference for {name}")
        if name in {"shared", "linked", "mixed"} and not b["pages"][0]["squares"]:
            raise ValueError(f"missing proof mark for {name}")
        issues = compare(a, b)
        results.append({"name": name, "issues": issues, "actual": a, "reference": b})
        if issues:
            print(name, *issues[:5], sep="\n    ")
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(results, indent=2), encoding="utf-8")
    failed = sum(bool(x["issues"]) for x in results)
    print(f"Theorems passed={len(results) - failed} failed={failed}")
    return int(bool(failed))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bloodtex", type=Path, default=DEFAULT_EXE)
    parser.add_argument("--pdflatex", default=shutil.which("pdflatex"))
    parser.add_argument("--report", type=Path)
    parser.add_argument("--keep", type=Path, help="Keep generated comparisons in a new directory")
    args = parser.parse_args()
    require_engines(parser, args)
    if args.keep:
        args.keep.mkdir(parents=True, exist_ok=False)
        raise SystemExit(run(args, args.keep))
    with tempfile.TemporaryDirectory(prefix="bloodtex-theorems-") as tmp:
        raise SystemExit(run(args, Path(tmp)))


if __name__ == "__main__":
    main()

