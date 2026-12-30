"""Compare equation numbering, math baselines and display spacing with pdfLaTeX."""

import argparse
import json
from pathlib import Path
import re
import shutil
import tempfile

import pymupdf as mu

from tex_oracle import DEFAULT_EXE, compile_tex, require_engines


def row_document(options="", links=False):
    packages = "amsmath,hyperref" if links else "amsmath"
    return (r"""\documentclass[11ptOPT]{article}
\usepackage{PACKAGES}
\begin{document}
\begin{align}
 a &= b + c \label{a}\\
 d &= e + f \notag\\
 g &= h + i \label{g}\\[5pt]
 j &= k + l \tag{X}\label{x}\\
 m &= n + o \tag*{Note}\label{note}\\
 p &= q + r \label{p}
\end{align}
\begin{gather}
 u + v = w\label{u}\\
 r + s = t\nonumber\\
 a + b = c\label{z}
\end{gather}
\begin{multline}
 A + B + C + D\\
 + E + F + G \label{m}
\end{multline}
\begin{equation}
 \begin{split} x &= y + 1 \\ &= z + 2 \end{split}\label{sp}
\end{equation}
\begin{equation*}x=1\tag{Test}\label{manual}\end{equation*}
\noindent Values~\eqref{a}, \eqref{g}, \eqref{x}, \ref{note},
\eqref{p}, \eqref{u}, \eqref{z}, \eqref{m}, \eqref{sp} and~\eqref{manual}.
\end{document}
""".replace("OPT", "," + options if options else "").replace("PACKAGES", packages))


def grouped_document():
    return r"""\documentclass[11pt]{article}
\usepackage{amsmath}
\numberwithin{equation}{section}
\begin{document}
\section{First}
\begin{equation} x=1\label{one}\end{equation}
\begin{subequations}\label{family}
\begin{align}
a &= b \label{suba}\\
c &= d \label{subb}
\end{align}
\begin{equation} e=f \label{subc}\end{equation}
\end{subequations}
\begin{equation} y=2\label{two}\end{equation}
\section{Next}
\begin{alignat}{2}
 a &= b &\quad c &= d \label{a}\\
 e &= f & g &= h \label{b}
\end{alignat}
\setcounter{equation}{9}
\begin{equation}x = z\label{ten}\end{equation}
\noindent Family~\eqref{family} includes~\eqref{suba}, \eqref{subb} and~\eqref{subc}.
\par\noindent Also~\eqref{one}, \eqref{two}, \eqref{a}, \eqref{b}, \eqref{ten}.
\end{document}
"""


def chapter_document():
    return r"""\documentclass[11pt,oneside]{report}
\usepackage{amsmath}
\begin{document}
\chapter{Start}
\begin{equation} x = 1 \label{a}\end{equation}
\begin{align}
 a &= z \label{b}\\
   &= t \nonumber \\
 b &= y \label{c}
\end{align}
\chapter{Proceed}
\begin{gather}
 z = a\label{d}\\
 y = 3\label{e}
\end{gather}
\begin{align*} w&=3\tag{Y}\label{f}\\ x&=2\end{align*}
\appendix
\chapter{Tables}
\begin{equation}a = 0\label{h}\end{equation}
\noindent Values~\eqref{a}, \eqref{b}, \eqref{c}, \eqref{d}, \eqref{e}, \eqref{f} and~\eqref{h}.
\end{document}
"""


def equations():
    return {
        "rows": row_document(),
        "left": row_document("leqno"),
        "fleqn": row_document("fleqn"),
        "links": row_document(links=True),
        "linked-groups": grouped_document().replace("amsmath", "amsmath,hyperref"),
        "linked-chapters": chapter_document().replace("amsmath", "amsmath,hyperref"),
        "groups": grouped_document(),
        "chapters": chapter_document(),
    }



def spacing(size, style):
    if style == "brackets":
        display = r"\[x=1\]"
    else:
        display = rf"\begin{{{style}}}x=1\end{{{style}}}"
    return (
        rf"\documentclass[{size}pt]{{article}}\usepackage{{amsmath}}\begin{{document}}"
        + display + "Start text\n" + display + "After short\n\n"
        + "A sentence that reaches far enough into the middle of the line."
        + display + "End.\n" + display + display + "Here\n\n"
        + display + "\n\n" + display + "\n\nLast." + r"\end{document}"
    )


def inspect(path):
    labels = [row.rstrip() for row in path.with_suffix(".aux").read_text(encoding="utf-8").splitlines()
              if row.startswith(r"\newlabel{")]
    pages = []
    with mu.open(path) as doc:
        for page in doc:
            tags, equals, refs = [], [], []
            for block in page.get_text("rawdict", flags=0)["blocks"]:
                for line in block["lines"]:
                    chars = [c for s in line["spans"] for c in s["chars"] if c["c"].strip()]
                    if not chars:
                        continue
                    text = "".join(c["c"] for c in chars)
                    if text.startswith(("Family", "Values", "Also")):
                        refs.append(text)
                    for c in chars:
                        if c["c"] == "=":
                            equals.append([round(v, 2) for v in c["origin"]])
                    for m in re.finditer(r"\([A-Za-z0-9.]+\)|Note", text):
                        x, y = chars[m.start()]["origin"]
                        if (x < 146 and m.start() == 0 or x > 436 and m.end() == len(chars)) and y < 680:
                            tags.append([m.group(), round(x, 2), round(y, 2)])
            tags.sort(key=lambda row: (row[2], row[1]))
            equals.sort(key=lambda p: (p[1], p[0]))
            pages.append({"tags": tags, "equals": equals, "refs": refs})
    return {"labels": labels, "pages": pages}


def compare(a, b):
    errors = []
    if a["labels"] != b["labels"]:
        errors.append(f"label records {a['labels']} vs {b['labels']}")
    if len(a["pages"]) != len(b["pages"]):
        errors.append(f"page counts {len(a['pages'])} vs {len(b['pages'])}")
    for i, (page, expected) in enumerate(zip(a["pages"], b["pages"]), 1):
        if page["refs"] != expected["refs"]:
            errors.append(f"page {i} references {page['refs']} vs {expected['refs']}")
        for key in ["tags", "equals"]:
            actual = page[key]
            ref = expected[key]
            if [v[:-2] for v in actual] != [v[:-2] for v in ref]:
                errors.append(f"page {i} {key} {actual} vs {ref}")
                continue
            for j, (left, right) in enumerate(zip(actual, ref)):
                dx = abs(left[-2] - right[-2])
                dy = abs(left[-1] - right[-1])
                if dx > (2 if key == "tags" else 4) or dy > 3:
                    errors.append(f"page {i} {key} #{j + 1} {left} vs {right}")
            if key == "tags":
                for text, x, y in ref:
                    if any(abs(eq_y - y) < .1 for _, eq_y in expected["equals"]):
                        actual_tag = next((t for t in actual if t[0] == text), None)
                        if actual_tag and not any(abs(ey - actual_tag[2]) < .1 for _, ey in page["equals"]):
                            errors.append(f"tag {text} and its equation have different baselines")
    return errors


def shape_cases():
    return {
        "adorn": r"""\documentclass[11pt]{article}\usepackage{amsmath,amssymb}
\DeclareMathOperator{\rank}{rank}
\DeclareMathOperator*{\argmin}{arg\,min}
\begin{document}
\begin{align*}
A&=\rank M+\operatorname{tr}(M)+\argmin_{u \in V}Q(u)\\
B&=\sum_{\substack{1\le i\le n\\i\ne k}}i^2+\operatorname*{Max}_{y} f(y)\\
C&=\boxed{\frac{x+1}{z+2}}\quad D\overset{a}{=}E\underset{b}{\to}F\stackrel{c}{\sim}G\\
H&=j\phantom{QQ}k\hphantom{QQ}l\vphantom{Q}m\quad\smash{q_p + f^2}\\
R&=x\mathrel{*}y\mathbin{+}z\mathop{P}_{u}x
\end{align*}
\end{document}""",
        "symbols": r"""\documentclass[11pt]{article}\usepackage{amsmath,amssymb}
\begin{document}
\begin{align*}
A&=\ell +\hbar + \wp + \aleph_0 + \Re z + \Im z + \nexists Y\\
B&=\bigcup_{i=1}^n A_i \quad \bigcap_{x\in X} B_x \quad \coprod_{k\ge0}X_k\\
C&=a\notin S\quad x\ne y\quad x\mapsto a\circ f(x)\quad \alpha\sim\beta\\
D&=\arcsin x+\sinh x+\ker T+\gcd(a,b)+\limsup_{j\to\infty}u_j\\
F&=a_0,\ldots,a_n\quad 1+\cdots+k\quad \sum_{i=1}^n i
\end{align*}
\end{document}""",
        "fences": r"""\documentclass[11pt]{article}\usepackage{amsmath}
\begin{document}
\[
\left( \begin{matrix}x\\y\\z\\u\\t\end{matrix}\right)
\quad \left[ \begin{matrix}x\\y\\z\\u\\t\end{matrix}\right]
\quad \left\{\begin{array}{ll}x & y\\y & z\\z & u\\u & t\\t & q\end{array}\right.
\quad \left\Vert\begin{matrix}x\\y\\z\\u\\t\end{matrix}\right\Vert
\]
\[
\sqrt{\frac{\frac{A}{B}}{\frac{C}{D}}} \qquad
\sqrt[3]{x+y} \quad \sqrt{a+b} \quad \sqrt{\frac{a}{b}}
\]
\end{document}""",
        "spacing": r"""\documentclass[11pt]{article}\usepackage{amsmath,amssymb}
\begin{document}
\begin{align*}
a&=b+c-d\cdot e\qquad g\!h\,i\;j\\
-b&=-a+3\cdot x^2\quad y_i+z_{i+1}\\
x&=\alpha\beta\gamma\Delta\quad f'(x) + g''(z)\\
A&=\sum_{k=0}^n x^k \quad \int_a^b x^2\,dx \quad \lim_{x\to0}f(x)\\
y&=\frac{x+1}{1+\frac{1}{x}}\quad \binom{n}{r} \quad \prod_{i=1}^n i\\
z&=\dfrac{a}{b}\quad\tfrac{a}{b}\quad\sqrt{a^2+b^2}
\end{align*}
\noindent Example inline $f'(x) = x^2$, $\sin x + \cos y$, and $x \in \mathbb{R}$.

\noindent Test limits $\sum\limits_{i=1}^n x_i$ and $\int\limits_a^b dA$.
\end{document}""",
        "breaks": r"""\documentclass[11pt]{article}\usepackage{amsmath,amssymb}
\begin{document}
\noindent Before a long sequence $a_0+a_1+a_2+a_3+a_4+a_5+a_6+a_7+a_8+a_9+a_{10}+a_{11}+a_{12}+a_{13}+a_{14}+a_{15}+a_{16}+a_{17}+a_{18}+a_{19}+a_{20}+a_{21}+a_{22}=R$ ends here.

\noindent The next paragraph includes chained relations $x_1\leq x_2\leq x_3\leq x_4\leq x_5\leq x_6\leq x_7\leq x_8\leq x_9\leq x_{10}$.
\end{document}""",
    }


def trace_pdf(pdf):
    with mu.open(pdf) as doc:
        if len(doc) != 1:
            raise ValueError(f"expected one sheet for {pdf}")
        page = doc[0]
        glyphs = []
        for span in page.get_texttrace():
            for cp, _, (x, y), box in span["chars"]:
                if y < 600 and not chr(cp).isspace():
                    glyphs.append([chr(cp), round(x, 2), round(y, 2), round(box[2], 2),
                                   round(span["size"], 2), span["font"].split("+")[-1]])
        return {"glyphs": glyphs, "text": page.get_text(), "rules": len(page.get_drawings())}


def compare_shapes(name, a, b):
    errors = []
    ours, oracle = a["glyphs"], b["glyphs"]
    def trace(items):
        return "".join(g[0] for g in items)
    def points(items, ch, size=0):
        return sorted((x, y) for c, x, y, right, pt, face in items if c == ch and pt >= size)
    if not ours or not oracle:
        return ["empty glyph trace"]
    if any(g[1] < 124 or g[3] > 489 for g in ours):
        errors.append("math exceeds the article text area")
    if name == "breaks":
        if trace(ours) != trace(oracle):
            errors.append("lost, reordered or substituted terms in inline formulas")
        for op in ("+", "≤"):
            line_counts = []
            for items in (ours, oracle):
                coords = points(items, op)
                line_counts.append(len({round(y) for _, y in coords}))
            if line_counts[0] != line_counts[1] or line_counts[0] < 2:
                errors.append(f"{op} line count {line_counts}")
    elif name == "spacing":
        for face in ("CMEX10", "CMMI10", "CMMI8", "CMSY10", "MSBM10"):
            if not any(g[-1] == face for g in ours):
                errors.append(f"missing embedded face {face}")
        for c in "αβγΔ′∑∫∏√ℝ":
            if c not in trace(ours):
                errors.append(f"missing math glyph {c!r}")
        for ch, limit in (("=", 10), ("g", 10), ("h", 10), ("b", 7), ("n", 7)):
            xs, ys = points(ours, ch, limit), points(oracle, ch, limit)
            if len(xs) != len(ys):
                errors.append(f"wrong count for {ch}: {len(xs)} vs {len(ys)}")
                continue
            for x, y in ys:
                if not any(abs(px - x) <= 4 and abs(py - y) <= 5 for px, py in xs):
                    errors.append(f"{ch} missing near ({x}, {y})")
    elif name in ("adorn", "symbols"):
        text = "".join(a["text"].split())
        if name == "adorn":
            if "QQ" in text or "rank" not in text or "argmin" not in text or "Max" not in text:
                errors.append("wrong declared operator or painted phantom")
            if a["rules"] != b["rules"] or a["rules"] != 5:
                errors.append("a framed fraction must have four sides and a bar")
            keys = "ABCDEFGHRabcklnpq"
        else:
            for ch in "ℓℏ℘ℵℜℑ∄⋃⋂∐∉≠↦∘…⋯":
                if text.count(ch) != 1:
                    errors.append(f"copy text for {ch!r} lost or duplicated")
            if any(not g[-1].startswith(("CM", "MS")) for g in ours):
                errors.append("unexpected symbol fallback font")
            keys = "ABCDFXij"
        for ch in keys:
            got, want = points(ours, ch), points(oracle, ch)
            if len(got) != len(want) or not all(
                any(abs(px - x) <= 4 and abs(py - y) <= 5 for px, py in got) for x, y in want
            ):
                errors.append(f"misaligned {ch} at {got} vs {want}")
    elif name == "fences":
        for c, expected in {"(": 1, ")": 1, "[": 1, "]": 1, "{": 1, "}": 0, "‖": 2, "√": 4}.items():
            count = a["text"].count(c)
            if count != expected:
                errors.append(f"copied {count} instances of {c} instead of {expected}")
        for ch in "xyzutq":
            xs, ys = points(ours, ch), points(oracle, ch)
            if len(xs) != len(ys) or not all(
                any(abs(px - x) <= 3 and abs(py - y) <= 5 for px, py in xs) for x, y in ys
            ):
                errors.append(f"misaligned matrix character {ch}")
    return errors


def run(args, root):
    results = []
    cases = equations()
    for size in [10, 11, 12]:
        for style in ["brackets", "equation", "align", "gather", "multline"]:
            cases[f"{style}-{size}"] = spacing(size, style)
    for name, tex in cases.items():
        folder = root / name
        blood = compile_tex(args.bloodtex, folder / "blood", tex)
        oracle = compile_tex(args.pdflatex, folder / "reference", tex, reference=True, passes=2)
        a, b = inspect(blood), inspect(oracle)
        if not any(p["equals"] for p in b["pages"]):
            raise AssertionError(f"{name} had no measurable reference equations")
        issues = compare(a, b)
        results.append({"name": name, "issues": issues, "actual": a, "reference": b})
        if issues:
            print(name, *issues[:3], sep="\n    ")
    for name, tex in shape_cases().items():
        folder = root / name
        blood = compile_tex(args.bloodtex, folder / "blood", tex)
        oracle = compile_tex(args.pdflatex, folder / "reference", tex, reference=True, passes=2)
        a, b = trace_pdf(blood), trace_pdf(oracle)
        issues = compare_shapes(name, a, b)
        results.append({"name": name, "issues": issues, "actual": a, "reference": b})
        if issues:
            print(name, *issues[:4], sep="\n    ")
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(results, indent=2), encoding="utf-8")
    failed = sum(bool(x["issues"]) for x in results)
    print(f"Math passed={len(results) - failed} failed={failed}")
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
    with tempfile.TemporaryDirectory(prefix="bloodtex-math-") as tmp:
        raise SystemExit(run(args, Path(tmp)))


if __name__ == "__main__":
    main()

