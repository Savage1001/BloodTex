"""Check TeX expansion, grouping and register values against pdfLaTeX."""

import argparse
import json
from pathlib import Path
import re
import shutil
import tempfile

import pymupdf as mu

from tex_oracle import DEFAULT_EXE, compile_tex, require_engines


def example(body, setup="", size=10):
    return (rf"\documentclass[{size}pt]{{article}}" + "\n" + setup + "\n"
            + r"\pagestyle{empty}\begin{document}" + "\n" + body + "\n" + r"\end{document}")


def cases():
    tests = {}
    for size in (10, 11, 12):
        units = ["1em", "1ex", "1in", "1bp", "1cm", "1mm", "1pc", "1sp", "1dd",
                 "1cc", "1nd", "1nc", "1.5cm", "-1.5pt", "1.99sp", ".5in", "1.5em", "3.2ex"]
        body = "\n".join(r"\dimen100=" + x + r"\noindent " + x
                         + r"=\number\dimen100,\the\dimen100.\par" for x in units)
        tests[f"units-{size}"] = example(body, size=size)
    tests["numbers"] = example(r"""
\newcount\amount \amount=9
\advance\amount-4 \multiply\amount 3 \divide\amount by 2
\noindent Value=\the\amount, half=\the\numexpr\amount/2\relax.\par
\noindent Product=\number\numexpr (7-2)*(12+3)/4\relax.\par
\noindent Quotient=\number\numexpr -7/2\relax.\par
\noindent Scaled=\the\numexpr 2000000000*3/4\relax.\par
\noindent Base=\number'77,\number"FF,\number`A.\par
\noindent Roman=\romannumeral 2026.\par
""")
    tests["dimensions"] = example(r"""
\newdimen\mywidth \newdimen\mysize
\mywidth=12.5pt \mysize=.5\mywidth
\noindent First=\the\mysize.\par
\advance\mywidth -1pt \multiply\mywidth by 3 \divide\mywidth 2
\noindent Next=\the\mywidth.\par
\mysize=\dimexpr(\mywidth+1cm)*3/2 - 1sp\relax
\noindent Sum=\the\mysize.\par
\noindent Ratio=\the\dimexpr 1pt + 2.5\mywidth/2\relax.\par
""")
    tests["lengths"] = example(r"""
\setlength{\mywidth}{1.5cm}
\setlength{\mysize}{.5\mywidth}
\addtolength{\mysize}{2pt}
\noindent Width=\the\mywidth, size=\the\mysize.\par
\setlength{\mywidth}{\dimexpr 2\mysize+1pt\relax}
\noindent Changed=\the\mywidth.\par
""", r"\newlength{\mywidth}\newlength{\mysize}")
    tests["glue"] = example(r"""
\newskip\amount \newskip\another
\amount=1pt plus 1fill minus .5pt
\another=\amount \advance\another by 2pt plus 2fil minus .25pt
\noindent First=\the\amount.\par
\noindent Second=\the\another.\par
\multiply\another by 2
\noindent Double=\the\another.\par
\divide\another by 3
\noindent Third=\the\another.\par
""")
    tests["numbered"] = example(r"""
\countdef\total=116 \dimendef\widthvalue=117 \toksdef\words=118
\count116=45 \dimen117=3.5pt \toks118={blue}
\noindent First=\the\total,\the\widthvalue,\the\words.\par
\advance\total by 3 \multiply\widthvalue 2 \words={yellow}
\noindent Second=\the\count116,\the\dimen117,\the\toks118.\par
\chardef\marker=65 \noindent Character=\marker,\number\marker.\par
""")
    tests["token-copy"] = example(r"""
\newtoks\firstlist\newtoks\secondlist
\def\word{red}\firstlist={A \word}\secondlist=\firstlist
\def\word{green}\firstlist={B}
\noindent Old=\the\secondlist. New=\the\firstlist.\par
\secondlist=\expandafter{\the\secondlist\space bird}
\noindent Appended=\the\secondlist.\par
""")
    tests["scope"] = example(r"""
\newcount\amount \amount=1 \def\name{outer}
\noindent A=\the\amount,\name.\par
{\amount=2 \def\name{inner}B=\the\amount,\name.}\par
\noindent C=\the\amount,\name.\par
\begingroup \amount=3 \begingroup\global\amount=4 \gdef\name{global}\endgroup
\noindent D=\the\amount,\name.\par \endgroup
\noindent E=\the\amount,\name.\par
""")
    tests["macros"] = example(r"""
\def\pair#1,#2;{[#2:#1]}
\def\apply#1{\pair #1,second;}
\def\colour{blue}\edef\frozen{\colour}\let\saved=\colour
\def\colour{red}\def\dynamic{\colour}
\noindent Values=\frozen,\saved,\dynamic.\par
\noindent Pair=\pair {a,b},c;.\par
\noindent Nested=\apply{bird}.\par
\def\ending{bird}\expandafter\def\csname blue\ending\endcsname{nest}
\noindent Name=\bluebird,\csname bluebird\endcsname.\par
""")
    tests["conditionals"] = example(r"""
\newcount\amount \amount=5
\ifnum\amount>4\advance\amount by 1\else\divide\amount by 0\fi
\noindent A=\ifnum\amount=6 YES\else NO\fi.\par
\noindent B=\ifodd\amount odd\else even\fi.\par
\noindent C=\ifdim1cm<1in YES\else NO\fi.\par
\noindent D=\ifcase2 A\or B\or C\else X\fi.\par
\noindent E=\ifcase9 A\or B\else X\fi.\par
\noindent F=\unless\ifnum2<1 YES\else NO\fi.\par
\noindent G=\iffalse\undefined\else\iftrue true\else false\fi\fi.\par
""")
    tests["definitions"] = example(r"""
\def\foo{words}\let\saved=\foo\def\other{words}
\noindent A=\ifdefined\foo yes\else no\fi.\par
\noindent B=\ifdefined\missingvalue no\else yes\fi.\par
\noindent C=\ifcsname foo\endcsname yes\else no\fi.\par
\noindent D=\ifx\other\saved yes\else no\fi.\par
\def\foo{changes}
\noindent E=\ifx\foo\saved no\else yes\fi.\par
\noindent F=\ifcat AB yes\else no\fi.\par
\noindent G=\if AA yes\else no\fi.\par
""")
    tests["categories"] = example(r"""
\noindent Default=\the\catcode`\@.\par
\begingroup
\catcode`\@=11 \def\my@value{inside}
\noindent Local=\the\catcode`\@,\my@value.\par
\endgroup
\noindent Restored=\the\catcode`\@.\par
\begingroup\catcode`\!=13 \def!{bang}
\noindent A!B.\par\endgroup
\begingroup\catcode`\%=12
\noindent Rate=50% done.\par
\endgroup
\begingroup\catcode`\$=12 \noindent Price=$5.\par\endgroup
""")
    tests["flags"] = example(r"""
\noindent First=\ifshown YES\else NO\fi.\par
\showntrue
\noindent Second=\ifshown YES\else NO\fi.\par
{\shownfalse Third=\ifshown YES\else NO\fi.}\par
\noindent Last=\ifshown\ifnum 2>1 correct\else wrong\fi\fi.\par
""", r"\newif\ifshown")
    tests["counter-resets"] = example(r"""
\stepcounter{parent}\stepcounter{child}
\noindent First=\theparent,\thechild.\par
\stepcounter{parent}\noindent Next=\theparent,\thechild.\par
\setcounter{child}{\numexpr 2*\value{parent}+1\relax}
\noindent Last=\arabic{child},\Roman{child},\alph{child}.\par
""", r"\newcounter{parent}\newcounter{child}[parent]")
    tests["environments"] = example(r"""
\newcount\amount \amount=8
\begin{quote}\advance\amount by 1 Inside=\the\amount.\end{quote}
Outside=\the\amount.\par
""")
    return tests



def read_pdf(path):
    import unicodedata

    with mu.open(path) as file:
        return [unicodedata.normalize("NFKC", page.get_text()).strip() for page in file]


def tokens(pages):
    # Ignore indentation and PDF word grouping. Preserve signs, units,
    # punctuation, the order of all glyphs and page boundaries.
    return [re.sub(r"\s+", "", page) for page in pages]


def run(args, root):
    results = []
    for name, source in cases().items():
        folder = root / name
        issues = []
        actual, expected = [], []
        try:
            expected = read_pdf(compile_tex(args.pdflatex, folder / "reference", source, reference=True))
            actual = read_pdf(compile_tex(args.bloodtex, folder / "blood", source))
            if not any(expected) or tokens(actual) != tokens(expected):
                issues.append(f"output {actual} vs {expected}")
        except RuntimeError as exc:
            issues.append(str(exc))
        results.append({"name": name, "actual": actual, "reference": expected, "issues": issues})

    invalid = {
        "zero-divisor": (r"\newcount\amount\amount=2\divide\amount by 0", "Arithmetic overflow"),
        "expression-overflow": (r"\the\numexpr 2147483647+1\relax", "Arithmetic overflow"),
        "dimension-overflow": (r"\newdimen\sizeval\sizeval=16384pt", "Dimension too large"),
        "invalid-unit": (r"\newdimen\sizeval\sizeval=1zz", "Illegal unit of measure"),
        "unfinished-condition": (r"\iffalse Text.", "Incomplete"),
        "category-breaks-command": (r"\catcode`a=12 Direct \the\catcode`a.", "You can't use"),
    }
    for name, (body, diagnostic) in invalid.items():
        issues = []
        for engine, role in [(args.pdflatex, "reference"), (args.bloodtex, "blood")]:
            target = root / name / role
            try:
                compile_tex(engine, target, example(body), reference=role == "reference")
            except RuntimeError as exc:
                log = target / "body.log"
                text = str(exc) + (log.read_text(encoding="utf8", errors="replace") if log.exists() else "")
                if diagnostic.lower() not in text.lower():
                    issues.append(f"{role} expected diagnostic {diagnostic!r}, got {str(exc)[-250:]}")
            else:
                issues.append(f"{role} accepted invalid input")
        results.append({"name": name, "issues": issues})
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    for case in results:
        if case["issues"]:
            print(case["name"], *[s[:600] for s in case["issues"]], sep="\n    ")
    failed = sum(bool(case["issues"]) for case in results)
    print(f"Primitives passed={len(results) - failed} failed={failed}")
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
        return run(args, args.keep)
    with tempfile.TemporaryDirectory(prefix="bloodtex-primitives-") as tmp:
        return run(args, Path(tmp))


if __name__ == "__main__":
    raise SystemExit(main())

