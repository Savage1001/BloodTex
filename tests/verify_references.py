"""Compare auxiliary records, rendered references and PDF links with pdfLaTeX.

Requires PyMuPDF, a BloodTex build and a local current pdfLaTeX installation.
"""

import argparse
from collections import Counter
from difflib import unified_diff
import json
from pathlib import Path
import re
import shutil
import tempfile

import pymupdf as mu

from tex_oracle import DEFAULT_EXE, compile_tex, require_engines


def float_document(cls, hyperref=False):
    pre = r"\chapter{First}" if cls != "article" else r"\section{First}"
    post = r"\chapter{Second}" if cls != "article" else r"\section{Second}"
    end = r"\chapter{Charts}" if cls != "article" else r"\section{Charts}"
    pkg = r"\usepackage{hyperref}" if hyperref else ""
    return rf"""\documentclass[oneside,openany,11pt]{{{cls}}}
{pkg}
\begin{{document}}
\pagenumbering{{roman}}
\listoffigures
\listoftables
See figures~\ref{{fig:first}}, \ref{{fig:third}} and~\ref{{fig:app}}.
Table~\ref{{tab:first}} on page~\pageref{{tab:first}}.
\clearpage
\pagenumbering{{arabic}}
{pre}
\begin{{figure}}[htbp]
\centering BoxWord
\caption[RepeatedWord]{{Full FirstWord}}\label{{fig:first}}
\caption{{OtherWord}}
\end{{figure}}
\begin{{table}}[htbp]
\caption[CompactWord]{{Long TableWord}}\label{{tab:first}}
\centering TableText
\end{{table}}
\clearpage
{post}
\begin{{figure}}[htbp]
\centering AnotherBox
\caption[RepeatedWord]{{Full ThirdWord}}\label{{fig:third}}
\end{{figure}}
\clearpage
\appendix
{end}
\begin{{figure}}[htbp]
\caption{{AppendixWord}}\label{{fig:app}}
\end{{figure}}
\end{{document}}
"""


def reference_document():
    return r"""\documentclass{article}
\usepackage{hyperref}
\begin{document}
\tableofcontents
\section[Compact]{Long heading}\label{intro}
\subsection{Nested}\label{nested}
\begin{enumerate}
\item Main \label{first}
\begin{enumerate}
\item Sub \label{inner}
\item Last \label{inner2}
\end{enumerate}
\item Outer \label{second}
\end{enumerate}
Refs~\ref{first}, \ref{inner}, \ref{inner2}, \ref{second}.
\section*{Extra}
\addcontentsline{toc}{section}{Extra}
\label{extra}
\appendix
\section{Tables}\label{app}
\subsection{Details}\label{details}
\end{document}
"""


def citation_document():
    return r"""\documentclass{article}
\begin{document}
See~\cite[page 4]{first,basic}.
Other~\cite{extra}.
See~\cite{basic,first}.
\nocite{ignored}
\begin{thebibliography}{99}
\bibitem[Key98]{first} An optional label.
\bibitem{basic} A numeric label.
\bibitem{extra} A second numeric label.
\bibitem{ignored} A silent citation.
\end{thebibliography}
\end{document}
"""


def named_document():
    return r"""\documentclass[11pt]{article}
\usepackage{amsmath,hyperref}
\begin{document}
\tableofcontents
\noindent See \autoref{sec:first}, on page~\pageref{sec:first}.
Its title is \nameref{sec:first}.
Plain \ref*{sec:first} on \pageref*{sec:first}.
\clearpage
\section[Short]{First section}\label{sec:first}
\subsection{Heading}\label{sub:heading}
\begin{enumerate}
\item Start\label{itm:first}
\end{enumerate}
\begin{equation}
x=5\label{eq:example}
\end{equation}
\noindent See \autoref{sub:heading}, \autoref{itm:first},
\autoref{eq:example}, \eqref{eq:example}.
\par \noindent Another \hyperref[sec:first]{jump to \ref*{sec:first}}.
\clearpage
\appendix
\section{Paperwork}\label{app}
See \autoref{app}, \nameref*{app}.
\end{document}
"""


def formatted_document():
    return r"""\documentclass{article}
\usepackage{hyperref}
\begin{document}
\tableofcontents
\listoffigures
\part{Foundations}
\section{Using \textit{Italic} \& \texttt{Code}}\label{one}
\subsection{Some \textbf{bold} and \emph{strong}, \% on $x_1$}\label{two}
\section{A \LaTeX{} Title \label{inside}}
\section[The \emph{short} title]{The long title}\label{three}
\section{Symbols \# \_ \{ \} \$ \% \&}\label{symbols}
\begin{figure}[h]\caption{A \textit{figure} caption}\label{fig}\end{figure}
\end{document}
"""


def metadata_document():
    return r"""\documentclass[11pt,oneside]{article}
\usepackage[bookmarksopen,bookmarksnumbered]{hyperref}
\hypersetup{pdftitle={Café — Ελληνικά 漢字},pdfauthor={Zoë \& José},
pdfkeywords={spacing, layout},pdfsubject={Chapter series},
pdfcreator={Test writer},pdfdisplaydoctitle=true,bookmarksdepth=2}
\begin{document}
\pagenumbering{roman}
\tableofcontents
\section*{Préface}\addcontentsline{toc}{section}{Préface}
\clearpage
\pagenumbering{arabic}
\section[Short]{École \textit{main}} \label{s}
\subsection{Résumé}\label{a}
\subsubsection{Not in the outline}
\subsection{Supplement}\label{b}
\clearpage
\setcounter{page}{9}
\section{Final}\label{e}
\clearpage
\pagenumbering{Alph}
Testing labels.
\end{document}
"""


def aux_lines(path):
    return path.read_text(encoding="utf-8").splitlines() if path.is_file() else []


def read_document(pdf):
    with mu.open(pdf) as doc:
        go_to = []
        for page in doc:
            for link in page.get_links():
                if link["kind"] in (mu.LINK_GOTO, mu.LINK_NAMED) and link.get("page", -1) >= 0:
                    go_to.append([page.number + 1, link["page"] + 1, round(link["to"].y)])
        return {
            "pages": len(doc), "bookmarks": doc.get_toc(), "links": sorted(go_to),
            "texts": [" ".join(page.get_text().split()).replace("ﬁ", "fi") for page in doc],
        }


def compare(actual_pdf, reference_pdf, name):
    issues = []
    for ext in (".aux", ".toc", ".lof", ".lot"):
        actual = aux_lines(actual_pdf.with_suffix(ext))
        reference = aux_lines(reference_pdf.with_suffix(ext))
        if not reference and ext == ".aux":
            raise RuntimeError("pdfLaTeX produced no reference auxiliary data")
        if actual != reference:
            diff = list(unified_diff(reference, actual, n=0, lineterm=""))
            issues.append(f"{ext} mismatch\n" + "\n".join(diff[2:9]))
    a, b = read_document(actual_pdf), read_document(reference_pdf)
    if a["pages"] != b["pages"]:
        issues.append(f'page count {a["pages"]} vs {b["pages"]}')
    if name in {"refs", "names"} or name.endswith("-links"):
        if not b["links"] or not b["bookmarks"]:
            raise RuntimeError("No internal links or bookmarks in the reference file")
        for key in ("links", "bookmarks"):
            left, right = a[key], b[key]
            if key == "links":
                # Different PDF engines expose named vs explicit target locations
                # in different reference frames. Compare the page pairs and
                # require distinct landing positions for separate headings.
                left = Counter((src, dst) for src, dst, _ in left)
                right = Counter((src, dst) for src, dst, _ in right)
            if left != right:
                issues.append(f"{key} {left} vs {right}")
        if name == "names":
            destinations = Counter(y for src, dst, y in a["links"] if src == 1 and dst == 2)
            if len(destinations) != 2 or sorted(destinations.values()) != [1, 4]:
                issues.append(f"expected one target for each of two headings on page 2: {destinations}")
    if name == "markup":
        if not all(s in a["texts"][0] for s in ("Italic", "Code", "strong", "Symbols", "caption")):
            issues.append("missing formatted heading or caption")
        if any(c in a["texts"][0] for c in ("\ue000", "\\label", "\\textit", "\\textbf")):
            issues.append("internal token or formatting command leaked into the PDF")
    elif name in {"refs", "cites", "names"}:
        for index, (got, want) in enumerate(zip(a["texts"], b["texts"])):
            # Isolate the running text from the contents page and its leaders.
            start = {"refs": "1 Long heading", "names": "See section 1"}.get(name)
            if index == 0 and start:
                if start not in want:
                    raise RuntimeError(f"missing anchor in reference {start}")
                want = want[want.index(start):]
            if want not in got:
                issues.append(f"missing text on page {index + 1}: {want!r}")
    else:
        first = b["pages"] - 3
        for page in range(first):
            for token in ("RepeatedWord", "OtherWord", "CompactWord", "AppendixWord", "Full", "Long"):
                if a["texts"][page].count(token) != b["texts"][page].count(token):
                    issues.append(f"{token} occurrence count differs on page {page + 1}")
        for i in range(first, min(b["pages"], a["pages"])):
            if a["texts"][i] != b["texts"][i]:
                issues.append(f"caption text on page {i + 1}: {a['texts'][i]!r} vs {b['texts'][i]!r}")
        phrase = re.search(r"See figures.*?on page 1\.", b["texts"][first-1])
        if not phrase or phrase.group() not in a["texts"][first-1]:
            issues.append("forward caption references do not match")
    return {"name": name, "issues": issues, "actual": a, "reference": b}


def check_metadata(pdf):
    expected = {
        "title": "Café — Ελληνικά 漢字", "author": "Zoë & José", "subject": "Chapter series",
        "keywords": "spacing, layout", "creator": "Test writer",
    }
    bookmarks = [[1, "Préface", 1], [1, "1 Short", 2], [2, "1.1 Résumé", 2],
                 [2, "1.2 Supplement", 2], [1, "2 Final", 3]]
    issues = []
    with mu.open(pdf) as doc:
        for field, value in expected.items():
            if doc.metadata.get(field) != value:
                issues.append(f"incorrect {field}: {doc.metadata.get(field)!r}")
        if doc.get_toc() != bookmarks:
            issues.append(f"incorrect bookmark tree: {doc.get_toc()}")
        page_labels = [page.get_label() for page in doc]
        if page_labels != ["i", "1", "9", "A"]:
            issues.append(f"logical page ranges {page_labels}")
        if doc.xref_get_key(doc.pdf_catalog(), "ViewerPreferences/DisplayDocTitle") != ("bool", "true"):
            issues.append("viewer title preference missing")
        if doc.is_repaired:
            issues.append("PDF reader had to repair the document")
    return {"name": "metadata", "issues": issues}


def compare_corpus(actual_dir, reference_dir):
    """Compare every successful corpus job, including missing or extra files."""
    manifest = json.loads((Path(__file__).parent / "parity" / "manifest.json").read_text(encoding="utf-8"))
    issues = []
    compared = Counter()
    for case in manifest["cases"]:
        if case["expected_exit"] != "zero":
            continue
        name = Path(case["file"]).stem
        for ext in (".aux", ".toc", ".lot", ".lof"):
            a, b = [folder / case["id"] / (name + ext) for folder in (actual_dir, reference_dir)]
            if ext != ".aux" and not a.is_file() and not b.is_file():
                continue
            compared[ext] += 1
            if not a.is_file() or not b.is_file():
                issues.append(f"missing {a if not a.is_file() else b}")
            elif a.read_text(encoding="utf-8") != b.read_text(encoding="utf-8"):
                issues.append(f"{case['id']} {ext} differs")
    if not compared[".aux"]:
        raise RuntimeError("No positive cases in corpus")
    print("Compared sidecars", dict(compared))
    return {"name": "sidecars", "compared": compared, "issues": issues}


def run(args, root):
    cases = {"refs": reference_document(), "cites": citation_document(), "names": named_document()}
    cases["markup"] = formatted_document()
    for cls in ("article", "report", "book"):
        for links in (False, True):
            cases[f"{cls}-" + ("links" if links else "plain")] = float_document(cls, links)
    results = []
    for name, tex in cases.items():
        folder = root / name
        actual = compile_tex(args.bloodtex, folder / "blood", tex)
        reference = compile_tex(args.pdflatex, folder / "reference", tex, reference=True, passes=2)
        result = compare(actual, reference, name)
        if result["issues"]:
            print(name, *result["issues"][:4], sep="\n    ")
        results.append(result)
    metadata = check_metadata(compile_tex(args.bloodtex, root / "metadata", metadata_document()))
    if metadata["issues"]:
        print("metadata", *metadata["issues"], sep="\n    ")
    results.append(metadata)
    if args.corpus:
        comparison = compare_corpus(*args.corpus)
        if comparison["issues"]:
            print(*comparison["issues"], sep="\n")
        results.append(comparison)
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(results, indent=2), encoding="utf-8")
    failed = sum(bool(result["issues"]) for result in results)
    print(f"Reference checks passed={len(results) - failed} failed={failed}")
    return int(bool(failed))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bloodtex", type=Path, default=DEFAULT_EXE)
    parser.add_argument("--pdflatex", default=shutil.which("pdflatex"))
    parser.add_argument("--report", type=Path)
    parser.add_argument("--corpus", nargs=2, type=Path, metavar=("BLOOD", "REFERENCE"),
                        help="Also compare all positive parity jobs in two existing result directories")
    parser.add_argument("--keep", type=Path, help="Keep jobs and logs in a new directory")
    args = parser.parse_args()
    require_engines(parser, args)
    if args.keep:
        args.keep.mkdir(parents=True, exist_ok=False)
        raise SystemExit(run(args, args.keep))
    with tempfile.TemporaryDirectory(prefix="bloodtex-references-") as tmp:
        raise SystemExit(run(args, Path(tmp)))


if __name__ == "__main__":
    main()
