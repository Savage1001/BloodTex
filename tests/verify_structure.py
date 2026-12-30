"""Compare standard class headings and navigation with pdfLaTeX.

Requires PyMuPDF, a BloodTex build and a local pdfLaTeX. Each job is isolated.
The reference runs twice to resolve forward labels, BloodTex once.
"""

import argparse
import json
from pathlib import Path
import re
import shutil
import tempfile

import pymupdf as mu

from tex_oracle import DEFAULT_EXE, compile_tex, require_engines


def title_document(cls, size):
    abstract = r"""\begin{abstract}
SummaryWord in the test.
\end{abstract}""" if cls == "article" else r"""\tableofcontents
\chapter{ChapterWord}"""
    return rf"""\documentclass[{size}pt,letterpaper]{{{cls}}}
\title{{TitleWord}}
\author{{LeadWord\thanks{{ThanksWord}}\and SecondWord}}
\date{{DateWord}}
\begin{{document}}
\maketitle
{abstract}
\section{{SectionWord}}
BeginWord on the new line.
\end{{document}}
"""


def label_document(cls):
    before = r"\chapter{Start}\label{chapter}" if cls != "article" else ""
    after = r"\chapter{Proofs}\label{appendix}" if cls != "article" else ""
    return rf"""\documentclass[11pt,oneside,openany]{{{cls}}}
\setcounter{{secnumdepth}}{{5}}
\setcounter{{tocdepth}}{{2}}
\begin{{document}}
\pagenumbering{{roman}}
\tableofcontents
\section*{{PreambleWord}}
\addcontentsline{{toc}}{{section}}{{PreambleWord}}
See page~\pageref{{deep}} and page~\pageref{{end}}.
\clearpage
\pagenumbering{{arabic}}
{before}
\section[CompactWord]{{ExpandedWord}}\label{{sec}}
\subsection{{DuplicateWord}}\label{{sub}}
\subsubsection{{DetailWord}}\label{{deep}}
\paragraph{{RunWord}}\label{{run}} Example text.
\subparagraph{{MoreWord}}\label{{more}} Other text.
\clearpage
\section{{AfterWord}}\label{{after}}
\subsection{{DuplicateWord}}\label{{repeat}}
\appendix
{after}
\section{{AppendixWord}}\label{{end}}
\subsection{{AuxiliaryWord}}\label{{auxiliary}}
\end{{document}}
"""


def note_document(columns):
    opts = "11pt,twocolumn" if columns else "11pt"
    lines = [r"\documentclass[" + opts + r"]{article}", r"\begin{document}"]
    for n in range(1, 155):
        suffix = ""
        if n in (4, 47, 92, 151):
            suffix = rf"Marker{n}X\footnote{{Note{n}X in \textit{{italic}} text.}}"
        lines.append(rf"\noindent Row{n}X {suffix}\par")
    lines.append(r"\end{document}")
    return "\n".join(lines)


def words(pdf):
    found = {}
    with mu.open(pdf) as doc:
        for page in doc:
            for block in page.get_text("rawdict", flags=0)["blocks"]:
                for line in block["lines"]:
                    for span in line["spans"]:
                        chars = span["chars"]
                        text = "".join(c["c"] for c in chars)
                        for match in re.finditer(r"(?:[A-Z][a-z]+Word|Abstract|Contents|Chapter|(?:Marker|Note|Row)\d+X)", text):
                            x, y = chars[match.start()]["origin"]
                            key = match.group()
                            found.setdefault(key, []).append([
                                page.number + 1, round(x, 2), round(y, 2), round(span["size"], 2)
                            ])
        return {"pages": len(doc), "words": found}


def check_title(actual, reference, cls):
    issues = []
    keys = ["TitleWord", "LeadWord", "SecondWord", "DateWord", "ThanksWord", "SectionWord", "BeginWord"]
    keys.extend(["Abstract", "SummaryWord"] if cls == "article" else ["Contents", "ChapterWord", "Chapter"])
    if actual["pages"] != reference["pages"]:
        issues.append(f"page count {actual['pages']} vs {reference['pages']}")
    for key in keys:
        a, b = [m["words"].get(key, []) for m in (actual, reference)]
        if not a or not b or len(a) != len(b):
            issues.append(f"{key} occurrence count {len(a)} vs {len(b)}")
            continue
        for ca, cb in zip(a, b):
            if (ca[0] != cb[0] or abs(ca[1] - cb[1]) > 3 or
                    abs(ca[2] - cb[2]) > 3 or abs(ca[3] - cb[3]) > 0.55):
                issues.append(f"{key} {ca} vs {cb}")
    return issues


def labels(pdf):
    aux = pdf.with_suffix(".aux").read_text(encoding="utf-8")
    return {key: [number, page] for key, number, page in
            re.findall(r"\\newlabel\{([^}]+)\}\{\{([^}]*)\}\{([^}]*)\}", aux)}


def contents(pdf):
    toc = pdf.with_suffix(".toc").read_text(encoding="utf-8")
    return [" ".join(row.strip().split()) for row in toc.splitlines()
            if row.lstrip().startswith(r"\contentsline")]


def check_navigation(actual_pdf, reference_pdf):
    issues = []
    actual, reference = labels(actual_pdf), labels(reference_pdf)
    if not reference:
        raise RuntimeError("reference returned no labels")
    for key in sorted(set(actual) | set(reference)):
        if actual.get(key) != reference.get(key):
            issues.append(f"{key} {actual.get(key)} vs {reference.get(key)}")
    a, b = contents(actual_pdf), contents(reference_pdf)
    if a != b:
        issues.append(f"contents differences {sorted(set(a) ^ set(b))}")
    with mu.open(actual_pdf) as doc:
        text = " ".join(doc[0].get_text().split())
        for word, count in (("DuplicateWord", 2), ("PreambleWord", 2), ("CompactWord", 1),
                            ("ExpandedWord", 0), ("DetailWord", 0), ("RunWord", 0)):
            if text.count(word) != count:
                issues.append(f"{word} expected {count} occurrences on page 1")
        links = [link["page"] for link in doc[0].get_links() if link["kind"] in (mu.LINK_GOTO, mu.LINK_NAMED) and link.get("page", -1) >= 0]
        if len(links) < 6 or len(set(links)) < 3:
            issues.append(f"missing or collapsed destinations {links}")
        expected = f"See page {reference['deep'][1]} and page {reference['end'][1]}."
        if expected not in text:
            issues.append(f"missing printed forward reference {expected!r}")
    return issues


def check_notes(actual, expected):
    issues = []
    if actual["pages"] != expected["pages"]:
        issues.append(f"page count {actual['pages']} vs {expected['pages']}")
    for n in (4, 47, 92, 151):
        marker = actual["words"].get(f"Marker{n}X", [])
        note = actual["words"].get(f"Note{n}X", [])
        ref = expected["words"].get(f"Note{n}X", [])
        if len(marker) != 1 or len(note) != 1 or len(ref) != 1:
            issues.append(f"note {n} missing or duplicated")
            continue
        a, b, c = marker[0], note[0], ref[0]
        if a[0] != b[0] or (a[1] > 300) != (b[1] > 300) or b[2] <= a[2]:
            issues.append(f"marker and note separated {a} -> {b}")
        if b[0] != c[0] or abs(b[1] - c[1]) > 3 or abs(b[2] - c[2]) > 3:
            issues.append(f"footnote {n} {b} vs {c}")
    return issues


def spacing_document(size, gap):
    return rf"""\documentclass[{size}pt,letterpaper]{{article}}
\usepackage[margin=1in]{{geometry}}
\setlength{{\parindent}}{{0pt}}
\setlength{{\parskip}}{{{gap}pt}}
\pagestyle{{empty}}
\begin{{document}}
StartWord
\section{{FirstWord}}
BodyWord

SecondWord
\subsection{{SubWord}}
NextWord

\section{{ThirdWord}}
\subsection{{FourthWord}}
AfterWord
\begin{{thebibliography}}{{99}}
\bibitem{{one}} SourceWord.
\bibitem{{two}} OtherWord.
\end{{thebibliography}}
\end{{document}}
"""


def check_spacing(actual, reference):
    issues = []
    if actual["pages"] != reference["pages"]:
        issues.append(f"page count {actual['pages']} vs {reference['pages']}")
    for key in ("StartWord", "FirstWord", "BodyWord", "SecondWord", "SubWord", "NextWord",
                "ThirdWord", "FourthWord", "AfterWord", "SourceWord", "OtherWord"):
        a, b = (doc["words"].get(key, []) for doc in (actual, reference))
        if len(a) != 1 or len(b) != 1:
            issues.append(f"{key} occurrence count {len(a)} vs {len(b)}")
        elif (a[0][0] != b[0][0] or abs(a[0][1] - b[0][1]) > 3 or
              abs(a[0][2] - b[0][2]) > 3 or abs(a[0][3] - b[0][3]) > .55):
            issues.append(f"{key} {a[0]} vs {b[0]}")
    return issues



def run(args, root):
    records = []
    cases = []
    for cls in ("article", "report", "book"):
        for size in (10, 11, 12):
            cases.append((cls, f"{cls}-{size}", "title", title_document(cls, size)))
        cases.append((cls, f"{cls}-navigation", "navigation", label_document(cls)))
    for size in (10, 11, 12):
        for gap in (0, 6):
            cases.append(("article", f"sections-{size}-{gap}", "spacing", spacing_document(size, gap)))
    for columns in (False, True):
        cases.append(("article", f"notes-{1 + int(columns)}col", "notes", note_document(columns)))
    for cls, name, kind, tex in cases:
        folder = root / name
        actual_pdf = compile_tex(args.bloodtex, folder / "blood", tex)
        reference_pdf = compile_tex(args.pdflatex, folder / "reference", tex, reference=True, passes=2)
        actual, reference = words(actual_pdf), words(reference_pdf)
        if kind == "title":
            issues = check_title(actual, reference, cls)
        elif kind == "spacing":
            issues = check_spacing(actual, reference)
        elif kind == "navigation":
            issues = check_navigation(actual_pdf, reference_pdf)
        else:
            issues = check_notes(actual, reference)
        records.append({"name": name, "issues": issues, "actual": actual, "reference": reference})
        if issues:
            print(name, *issues[:5], sep="\n    ")
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(records, indent=2), encoding="utf-8")
    failed = sum(bool(r["issues"]) for r in records)
    print(f"Structure passed={len(cases) - failed} failed={failed}")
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
    with tempfile.TemporaryDirectory(prefix="bloodtex-structure-") as tmp:
        raise SystemExit(run(args, Path(tmp)))


if __name__ == "__main__":
    main()
