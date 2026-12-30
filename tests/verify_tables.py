"""Compare table columns, rules, styled cells and longtable page breaks with pdfLaTeX."""

import argparse
import json
from pathlib import Path
import re
import shutil
import tempfile

import pymupdf as pdf

from tex_oracle import DEFAULT_EXE, compile_tex, require_engines


def document(body, packages="", size=12, setup=""):
    return (rf"\documentclass[{size}pt,letterpaper]{{article}}" + "\n" +
            r"""\usepackage[margin=1in]{geometry}
\usepackage{array}
\setlength{\parindent}{0pt}
\pagestyle{empty}
""" + (rf"\usepackage{{{packages}}}" if packages else "") + "\n" + setup +
            "\n\\begin{document}\n" + body + "\n\\end{document}\n")


def longtable(n, caption=True):
    start = r"""\begin{longtable}{@{}p{.5\linewidth}p{.4\linewidth}@{}}
"""
    if caption:
        start += r"""\caption{Annual inventory.}\label{tab:inventory}\\
"""
    start += r"""\hline
FirstHeader & FirstValue\\
\hline
\endfirsthead
\multicolumn{2}{l}{ContinuedHeader}\\
\hline
\endhead
\hline
\multicolumn{2}{r}{MoreRows}\\
\endfoot
\hline
LastMarker & FinalValue\\
\endlastfoot
"""
    data = [rf"Item{i:03d} & Entry{i:03d}\\" for i in range(1, n + 1)]
    return document(start + "\n".join(data) + "\n\\end{longtable}", "longtable,hyperref")


def examples(booktabs):
    yield "columns", document(r"""\centering
\begin{tabular}{|l|c|r|}
\hline
\textbf{Title} & \multicolumn{2}{c|}{\textbf{Features}}\\
\cline{2-3}
Sample & Score & Rank\\
\hline
R\&D & Nine & Third\\
\textit{Delta} & Five & First\\[4pt]
End & Eight & Second\\
\hline
\end{tabular}""")
    yield "relative", document(r"""\centering
\begin{tabular}{@{}>{\raggedright\arraybackslash}p{.40\linewidth}p{.50\linewidth}@{}}
\hline
Item & Value\\
\hline
Speed, $v_i$ & $25~\mathrm{m/s}$\\
Formula & $\frac{a+b}{c}$\\
After & Last\\
\hline
\end{tabular}""")
    yield "multiple", document(r"""\centering
\begin{tabular}{*{2}{lc}r}
Column & Beta & Gamma & Omega & Last\\
First & \textbf{Black} & Third & Fourth & Tail\\
\end{tabular}""", size=10)
    yield "wrapped", document(r"""\centering
\begin{tabular}{p{.27\linewidth}p{.4\linewidth}}
Name & Status\\
A longer phrase that needs more than one line in this narrow column & Short\\
Next & End\\
\end{tabular}""")
    yield "tabularx", document(r"""\begin{tabularx}{\linewidth}{@{}lXr@{}}
\hline
Letter & Flexible & Amount\\
\hline
Key & A single line stretches in this field & Total\\
\hline
\end{tabularx}""", "tabularx")
    yield "wide", document(r"""\begin{tabular*}{\textwidth}{@{\extracolsep{\fill}}lccr@{}}
Left & Center & Middle & Right \\
\end{tabular*}""")
    if booktabs:
        yield "booktabs", document(r"""\centering
\begin{tabular}{@{}p{0.4\linewidth}p{0.5\linewidth}@{}}
\toprule
Item & Result\\
\midrule
Start & Active\\
Stop & Finished\\
\bottomrule
\end{tabular}""", "booktabs")
    yield "single", longtable(8)
    yield "multipage", longtable(120)
    yield "uncaptioned", longtable(95, caption=False)


def inspect(path):
    with pdf.open(path) as doc:
        rows = []
        for page in doc:
            # Use painted glyphs for geometry. A replacement string spanning
            # a multi-line fraction can affect adjacent extracted word boxes.
            words = [dict(word=w[4], x=w[0], y=w[1])
                     for w in page.get_text("words", flags=pdf.TEXT_IGNORE_ACTUALTEXT)]
            lines = [s for b in page.get_text("dict", flags=pdf.TEXT_IGNORE_ACTUALTEXT)["blocks"]
                     if b["type"] == 0
                     for line in b["lines"] for s in line["spans"]]
            points = {w["word"]: [round(w["x"], 2), round(w["y"], 2)] for w in words
                      if re.fullmatch(r"[A-Z][a-zA-Z0-9]{2,}", w["word"])}
            faces = {s["text"].strip(): s["font"] for s in lines if s["text"].strip()}
            # longtable draws coincident hlines on both sides of a possible
            # page break. Compare their visible positions and stroke weights.
            rules = []
            for drawing in page.get_drawings():
                rect = drawing["rect"]
                if rect.width < 35 or rect.height >= 2:
                    continue
                thickness = rect.height or drawing["width"]
                rule = [round(x, 2) for x in (rect.x0, (rect.y0 + rect.y1) / 2,
                                               rect.x1, thickness)]
                if rule not in rules:
                    rules.append(rule)
            rows.append(dict(points=points, rules=rules, text=page.get_text(), faces=faces))
        return dict(pages=rows, labels=[s for s in path.with_suffix(".aux").read_text(
            encoding="utf8").splitlines() if s.startswith(r"\newlabel{tab:")])


def compare(name, a, b):
    issues = []
    if len(a["pages"]) != len(b["pages"]):
        issues.append(f"pages {len(a['pages'])} vs {len(b['pages'])}")
    if a["labels"] != b["labels"]:
        issues.append(f"labels {a['labels']} vs {b['labels']}")
    for i, (l, r) in enumerate(zip(a["pages"], b["pages"]), 1):
        actual, expected = l["points"], r["points"]
        if actual.keys() != expected.keys():
            issues.append(f"page {i} extra {sorted(actual.keys()-expected.keys())[:4]}, "
                          f"missing {sorted(expected.keys()-actual.keys())[:4]}")
        if any(c in l["text"] for c in ("~", "$", "◁", r"\endhead", r"\multicolumn")):
            issues.append(f"markup leaked into page {i}")
        if name == "columns":
            if "R&D" not in l["text"]:
                issues.append("escaped ampersand was lost")
            for key in ("Title", "Features", "Delta"):
                if l["faces"].get(key) != r["faces"].get(key):
                    issues.append(f"font mismatch for {key}")
        if name == "relative" and "/" not in l["text"]:
            issues.append("missing division slash")
        if not expected:
            issues.append(f"empty reference on page {i}")
            continue
        for marker in sorted(actual.keys() & expected.keys()):
            x, y = actual[marker]
            rx, ry = expected[marker]
            if abs(rx - x) > 2 or abs(ry - y) > 3:
                issues.append(f"page {i} {marker} ({x}, {y}) vs ({rx}, {ry})")
        if len(l["rules"]) != len(r["rules"]):
            issues.append(f"page {i} rule count {len(l['rules'])} vs {len(r['rules'])}")
        for lr, rr in zip(l["rules"], r["rules"]):
            if any(abs(u-v) > tol for u, v, tol in zip(lr, rr, [2, 3, 2, .05])):
                issues.append(f"page {i} rule {lr} vs {rr}")
    return issues


def run(args, root):
    results = []
    for name, tex in examples(args.booktabs):
        folder = root / name
        a = inspect(compile_tex(args.bloodtex, folder / "blood", tex))
        b = inspect(compile_tex(args.pdflatex, folder / "reference", tex, reference=True, passes=3))
        issues = compare(name, a, b)
        results.append(dict(name=name, issues=issues, actual=a, reference=b))
        if issues:
            print(name, *issues[:4], sep="\n    ")
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(results, indent=2), encoding="utf-8")
    failed = sum(bool(x["issues"]) for x in results)
    print(f"Tables passed={len(results) - failed} failed={failed}")
    return int(bool(failed))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bloodtex", type=Path, default=DEFAULT_EXE)
    parser.add_argument("--pdflatex", default=shutil.which("pdflatex"))
    parser.add_argument("--booktabs", action="store_true", help="Also compare booktabs rules")
    parser.add_argument("--keep", type=Path, help="Keep generated files in a new directory")
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    require_engines(parser, args)
    if args.keep:
        args.keep.mkdir(parents=True, exist_ok=False)
        return run(args, args.keep)
    with tempfile.TemporaryDirectory(prefix="bloodtex-tables-") as tmp:
        return run(args, Path(tmp))


if __name__ == "__main__":
    raise SystemExit(main())

