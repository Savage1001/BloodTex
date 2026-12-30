"""Exercise hyperref hit areas and page breaks against a real LaTeX engine."""

import argparse
from collections import Counter
import json
from pathlib import Path
import shutil
import tempfile

import pymupdf as pdf

from tex_oracle import DEFAULT_EXE, compile_tex, require_engines


def navigation_document(options, setup):
    return r"""\documentclass[11pt]{article}
\usepackage[OPTIONS]{hyperref}
SETUP
\begin{document}
\tableofcontents
\listoffigures
\listoftables
\clearpage
\section[OpeningWord]{OpeningWord}
\begin{figure}[htbp]
\centering Diagram
\caption{FirstWord A description of the data that spans more than a single line
and retains its destination on the second line LastWord}
\end{figure}
\begin{table}[htbp]
\caption{TableWord}
\centering Value
\end{table}
\clearpage
\section{ClosingWord}
See~\cite[chapter 3]{first,second} and~\cite{first}.
\nocite{silent}
\clearpage
\begin{thebibliography}{9}
\bibitem[Code]{first} First record.
\bibitem{second} Another record.
\bibitem{silent} Silent record.
\end{thebibliography}
\end{document}
""".replace("OPTIONS", options).replace("SETUP", setup)


def heading_document():
    rows = r"\\ ".join(["CellWord & BodyWord"] * 12)
    return r"""\documentclass[12pt]{article}
\usepackage{hyperref}
\pagestyle{headings}
\begin{document}
\noindent FirstPage\par
\vspace{360pt}
\section{SectionWord}\label{sec:test}
\subsection{HeadingWord}\label{sub:test}
\begin{center}
\begin{tabular}{ll}
ROWS
\end{tabular}
\end{center}
\clearpage
See~\pageref{sec:test} and~\pageref{sub:test}.
\end{document}
""".replace("ROWS", rows)


def inspect(path):
    words = ("OpeningWord", "FirstWord", "LastWord", "TableWord", "ClosingWord")
    markers = {}
    targets = []
    numbers = []
    citations = []
    with pdf.open(path) as doc:
        for p in doc:
            links = p.get_links()
            for link in links:
                rect = link["from"]
                dest = link.get("page", -1) + 1
                assert 1 <= dest <= len(doc) and not rect.is_empty and p.rect.contains(rect), (path, link)
                targets.append((p.number + 1, dest))
                if p.number == 2:
                    citations.append((dest, round(link["to"].y, 1)))
            if p.number == 0:
                for x0, y0, x1, y1, word, *_ in p.get_text("words"):
                    point = pdf.Point((x0 + x1) / 2, (y0 + y1) / 2)
                    hits = [l["page"] + 1 for l in links if l["from"].contains(point)]
                    if word in words:
                        markers[word] = hits
                    elif word.isdigit() and x0 > 430 and y1 < 700:
                        numbers.append((word, hits))
        return dict(pages=len(doc), targets=sorted(targets), markers=markers,
                    numbers=sorted(numbers), outline=doc.get_toc(),
                    citation_counts=sorted(Counter(citations).values()))


def inspect_headings(path):
    with pdf.open(path) as doc:
        return dict(pages=len(doc), outline=doc.get_toc(),
                    headings=[(p.number + 1, word) for p in doc for *_, word, b, l, i in p.get_text("words")
                              if word in ("SectionWord", "HeadingWord", "CellWord")],
                    destinations=[l["page"] + 1 for l in doc[-1].get_links()])


def run(args, root):
    cases = [
        ("default", "", ""),
        ("none", "linktoc=none", ""),
        ("page", "linktoc=page", ""),
        ("section", "linktoc=section", ""),
        ("all", "linktoc=all", ""),
        ("setup", "linktoc=none", r"\hypersetup{linktoc=all}"),
        ("boolean", "linktocpage", ""),
        ("reset", "linktocpage", r"\hypersetup{linktocpage=false}"),
    ]
    examples = [(name, navigation_document(opts, setup), inspect) for name, opts, setup in cases]
    examples.append(("heading-table", heading_document(), inspect_headings))
    records = []
    for name, tex, read in examples:
        job = root / name
        a = read(compile_tex(args.bloodtex, job / "blood", tex))
        b = read(compile_tex(args.pdflatex, job / "reference", tex, reference=True, passes=3))
        if read is inspect:
            if len(b["markers"]) != 5 or len(b["numbers"]) != 4 or b["citation_counts"] != [1, 2]:
                raise RuntimeError(f"Unusable reference {name} {b}")
        else:
            if len(b["headings"]) != 14 or b["destinations"] != [2, 2]:
                raise RuntimeError(f"Unusable reference {name} {b}")
        issues = [key for key in a if a[key] != b[key]]
        if issues:
            print(name, *[f"{k} {a[k]} vs {b[k]}" for k in issues], sep="\n    ")
        records.append(dict(name=name, actual=a, reference=b, issues=issues))
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(records, indent=2), encoding="utf-8")
    failed = sum(bool(r["issues"]) for r in records)
    print(f"Navigation passed={len(records) - failed} failed={failed}")
    return int(bool(failed))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bloodtex", type=Path, default=DEFAULT_EXE)
    parser.add_argument("--pdflatex", default=shutil.which("pdflatex"))
    parser.add_argument("--report", type=Path)
    parser.add_argument("--keep", type=Path)
    args = parser.parse_args()
    require_engines(parser, args)
    if args.keep:
        args.keep.mkdir(parents=True, exist_ok=False)
        return run(args, args.keep)
    with tempfile.TemporaryDirectory(prefix="bt-navigation-") as tmp:
        return run(args, Path(tmp))


if __name__ == "__main__":
    raise SystemExit(main())
