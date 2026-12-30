"""Check page counters, running heads, title pages and stretchable spaces.

Each job is compiled natively by BloodTex once and by pdfLaTeX twice. Check
the text and the sheet of every line, with extra position checks for running
material and vertical glue. Requires PyMuPDF and the two compilers.
"""

import argparse
import json
from pathlib import Path
import re
import shutil
import tempfile
from unicodedata import normalize

import pymupdf as mu

from tex_oracle import DEFAULT_EXE, compile_tex, require_engines



def class_page(cls, option):
    title = r"""\title{Test document}
\author{Author}
\date{Date}"""
    first = r"\section{First}" if cls == "article" else r"\chapter{First}"
    return rf"""\documentclass[{option},11pt]{{{cls}}}
{title}
\begin{{document}}
\pagenumbering{{roman}}
\maketitle
{first}\label{{a}}
Reading~\thepage, on page~\pageref{{a}}.
\clearpage
Continuing~\thepage.
\end{{document}}
"""


def custom_title(cls, option):
    return rf"""\documentclass[{option},11pt]{{{cls}}}
\begin{{document}}
\begin{{titlepage}}
\centering TopWord \par
\vfill CenterWord\par
\vfill EndWord
\end{{titlepage}}
\section{{Opening}}\label{{opening}}
Text~\thepage.
\clearpage
Continued~\thepage.
\end{{document}}
"""


def counted_pages():
    return r"""\documentclass[11pt]{article}
\begin{document}
\pagenumbering{roman}
\section{A}\label{a}
Alpha~\thepage.
\newpage
\thispagestyle{empty}
\section{B}\label{b}
Beta~\thepage.
\newpage
\addtocounter{page}{5}
\section{C}\label{c}
Gamma~\thepage.
\clearpage
\pagenumbering{Alph}
\pagestyle{empty}
\section{D}\label{d}
Delta~\thepage.
\clearpage
\thispagestyle{plain}
\section{E}\label{e}
Epsilon~\thepage.
\newpage
\section{F}\label{f}
Phi~\thepage.
\newpage
\pagenumbering{arabic}
\pagestyle{plain}
\setcounter{page}{11}
\addtocounter{page}{-3}
\section{G}\label{g}
Gamma~\thepage.
Column~\pageref{a}, \pageref{c}, \pageref{e} and~\pageref{g}.
\end{document}
"""


def fancy_pages():
    return r"""\documentclass[11pt,twoside]{article}
\usepackage[headheight=15pt,margin=1in]{geometry}
\usepackage{fancyhdr}
\pagestyle{fancy}
\fancyhf{}
\fancyhead[LE,RO]{OuterWord}
\fancyhead[LO,RE]{InnerWord}
\fancyfoot[C]{Leaf~\thepage}
\begin{document}
\pagenumbering{roman}
TextWord
\newpage
PageWord
\newpage
\thispagestyle{empty}
HiddenWord
\newpage
\thispagestyle{plain}
PlainWord
\clearpage
\pagenumbering{arabic}
ContinuedWord
\newpage
\pagestyle{empty}
BareWord
\end{document}
"""


def book_marks():
    return r"""\documentclass[11pt,twoside,openany]{book}
\begin{document}
\chapter{Start}
FirstWord
\clearpage
SecondWord
\clearpage
\section{SectionWord}
ThirdWord
\newpage
FourthWord
\newpage
FifthWord
\clearpage
\chapter{Final}
SixthWord
\end{document}
"""


def page_cases():
    result = {"counts":counted_pages(), "fancy":fancy_pages(), "headings":book_marks()}
    for cls in ("article", "report", "book"):
        for opt in ("oneside", "twoside"):
            result[f"{cls}-{opt}-title"] = class_page(cls, opt)
            result[f"{cls}-{opt}-custom"] = custom_title(cls, opt)
    return result


def verticals():
    return {
        "star":r"""\vspace*{36pt}
\noindent AlphaWord\par
\vspace{26pt}
\noindent BetaWord\par
\vspace{-5pt}
\noindent GammaWord\par
\smallskip
\noindent DeltaWord\par
\medskip
\noindent EpsilonWord\par
\bigskip
\noindent ZetaWord\par
\vspace{2in}
\noindent TailWord""",
        "weight":r"""\noindent AlphaWord\par
\vspace{\stretch{1}}
\noindent BetaWord\par
\vspace{\stretch{2}}
\noindent GammaWord""",
        "center":r"""\vspace*{\fill}
\noindent AlphaWord\par
\vfill""",
        "discard":r"""\vspace{40pt}
\noindent AlphaWord\par
\vfil
\noindent BetaWord\par
\vfill
\noindent GammaWord""",
        "multicol":r"""\noindent AlphaWord\par
\vfill
\noindent BetaWord\newpage
\noindent GammaWord\par
\vfill
\noindent LastWord\clearpage
\noindent EndWord""",
    }

def vertical_documents():
    for key, body in verticals().items():
        opts="11pt,twocolumn" if key=='multicol' else '11pt'
        yield key, r"\documentclass["+opts+r"]{article}"+"\n"+r"\begin{document}"+"\n"+body+"\n"+r"\end{document}"


def inspect_pdf(path):
    pages = []
    with mu.open(path) as pdf:
        for page in pdf:
            spans = []
            for block in page.get_text("dict", flags=0)["blocks"]:
                for line in block["lines"]:
                    for span in line["spans"]:
                        text = normalize("NFKC", span["text"]).strip()
                        if text:
                            x, y = span["origin"]
                            spans.append((round(x, 2), round(y, 2), text))
            rows = []
            for x, y, text in sorted(spans, key=lambda s: (s[1], s[0])):
                if not rows or abs(rows[-1]["y"] - y) > 1.5:
                    rows.append({"y": y, "words": []})
                rows[-1]["words"].append((x, text))
            for row in rows:
                row["words"].sort()
                row["text"] = " ".join(" ".join(s for x, s in row["words"]).split())
                row["x"] = row["words"][0][0]
                del row["words"]
            markers = {}
            for x, y, _, _, text, *_ in page.get_text("words"):
                if re.fullmatch("[A-Z][a-z]+Word", text):
                    markers[text] = [round(x, 2), round(y, 2)]
            pages.append({"rows": rows, "markers": markers})
    aux = path.with_suffix(".aux").read_text(encoding="utf-8")
    labels = re.findall(r"\\newlabel\{([^}]+)\}\{\{([^}]*)\}\{([^}]*)\}", aux)
    return {"pages": pages, "labels": labels}


def compare(actual, reference):
    errors = []
    if actual["labels"] != reference["labels"]:
        errors.append(f'labels {actual["labels"]} vs {reference["labels"]}')
    if len(actual["pages"]) != len(reference["pages"]):
        errors.append(f'page count {len(actual["pages"])} vs {len(reference["pages"])}')
    for i, (a, b) in enumerate(zip(actual["pages"], reference["pages"]), 1):
        ours = [r["text"] for r in a["rows"]]
        theirs = [r["text"] for r in b["rows"]]
        if ours != theirs:
            errors.append(f"page {i} text {ours!r} vs {theirs!r}")
        else:
            for l, r in zip(a["rows"], b["rows"]):
                if r["y"] < 120 or r["y"] > 680:
                    if abs(l["x"] - r["x"]) > 5 or abs(l["y"] - r["y"]) > 2:
                        errors.append(f"page {i} running text {l!r} vs {r!r}")
        for word, xy in b["markers"].items():
            if word not in a["markers"]:
                errors.append(f"page {i} missing {word}")
                continue
            pos = a["markers"][word]
            if abs(xy[0] - pos[0]) > 3 or abs(xy[1] - pos[1]) > 3:
                errors.append(f"page {i} {word} {pos} vs {xy}")
    return errors


def run(args, root):
    results = []
    cases = page_cases()
    cases.update(vertical_documents())
    for name, tex in cases.items():
        folder = root / name
        blood = compile_tex(args.bloodtex, folder / "blood", tex)
        oracle = compile_tex(args.pdflatex, folder / "reference", tex, reference=True, passes=2)
        a, b = inspect_pdf(blood), inspect_pdf(oracle)
        issues = compare(a, b)
        results.append({"name": name, "issues": issues, "actual": a, "reference": b})
        if issues:
            print(name, *issues[:5], sep="\n    ")
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(results, indent=2), encoding="utf-8")
    failed = sum(bool(x["issues"]) for x in results)
    print(f"Page flow passed={len(results) - failed} failed={failed}")
    return int(bool(failed))



def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bloodtex", type=Path, default=DEFAULT_EXE)
    parser.add_argument("--pdflatex", default=shutil.which("pdflatex"))
    parser.add_argument("--report", type=Path)
    parser.add_argument("--keep", type=Path, help="Keep generated comparison files in a new directory")
    args = parser.parse_args()
    require_engines(parser, args)
    if args.keep:
        args.keep.mkdir(parents=True, exist_ok=False)
        raise SystemExit(run(args, args.keep))
    with tempfile.TemporaryDirectory(prefix="bloodtex-flow-") as tmp:
        raise SystemExit(run(args, Path(tmp)))


if __name__ == "__main__":
    main()
