"""Compare page geometry, layout changes and delayed page material with LaTeX."""

import argparse
import json
from pathlib import Path
import re
import shutil
import tempfile

import pymupdf

from tex_oracle import DEFAULT_EXE, compile_tex
from verify_graphics import gradient

OPTIONS = {
    "defaults": "",
    "margin": "margin=1in",
    "iso-a4": "a4paper,margin=25mm",
    "landscape-a5": "a5paper,landscape,margin=15mm",
    "portrait-legal": "portrait,legalpaper,margin=20mm",
    "scale": "scale=.82",
    "independent-scales": "hscale=.64,vscale=.76",
    "scale-pair": "scale={0.7,0.8}",
    "left": "left=1in",
    "right": "right=42bp",
    "small-margins": "margin=12bp",
    "large-right": "left=1in,right=248bp",
    "custom-paper": "paperwidth=385bp,paperheight=485bp,margin=35bp",
    "paper-pair": "papersize={6in,8in},margin=34pt",
    "paired-margins": "hmargin={27mm,30mm},vmargin={14mm,21mm}",
    "shared-margins": "hmargin=1.5in,vmargin=1.2in",
    "margin-pair": "margin={30pt,50pt}",
    "text-area": "textwidth=360bp,textheight=500bp",
    "total-area": "width=344pt,height=500pt",
    "top-left": "left=50bp,top=35bp,textwidth=387bp,textheight=432bp",
    "bottom-right": "right=50bp,bottom=35bp,textwidth=387bp,textheight=432bp",
    "overdetermined": "left=1in,right=1.5in,textwidth=300bp,top=1in,bottom=1in,textheight=30pt",
    "total": "total={5.5in,8in}",
    "text": "text={410bp,490bp}",
    "margin-ratios": "textwidth=440bp,textheight=505bp,hmarginratio=2:3,vmarginratio=1:1",
    "centering": "centering,textwidth=370pt,textheight=490pt",
    "headfoot": "margin=1in,includeheadfoot",
    "head": "margin=1in,includehead,headheight=17pt,headsep=10pt",
    "foot": "margin=1in,includefoot,footskip=37pt",
    "zero": "margin=0bp,includeheadfoot,nohead,nofoot",
    "two-sided": "twoside,inner=20mm,outer=30mm,top=40mm,bottom=25mm",
    "binding": "twoside,bindingoffset=10mm,inner=20mm,outer=30mm,marginparwidth=10mm",
    "binding-one-side": "bindingoffset=8mm,margin=20mm",
    "binding-ratio": "twoside,bindingoffset=10mm,textwidth=360bp",
    "big-points": "left=1in,right=148bp,top=1in,bottom=1in",
    "pass": "pass,margin=1in",
    "two-columns": "twocolumn,margin=1in,columnsep=16pt",
    "height-rounded": "heightrounded,margin=1in",
    "paper-option": "paper=a4paper,margin=1in",
    "landscape-letter": "paper=letterpaper,landscape,hmargin=0.5in,vmargin=0.75in",
    "divide-axes": "hdivide={25mm,*,27mm},vdivide={*,420pt,30mm}",
    "offset-layout": "margin=22mm,layout=a5paper,layouthoffset=20mm,layoutvoffset=25mm",
    "iso-a6": "a6paper,margin=12mm",
    "jis-b5": "b5j,margin=17mm",
    "ansi-b": "ansibpaper,landscape,margin=22mm",
    "iso-b4": "b4paper,margin=25mm",
    "iso-c5": "c5paper,margin=10mm",
    "screen": "screen,margin=2cm",
    "paired-layout": "papersize={225mm,330mm},layoutsize={180mm,245mm},layoutoffset={15mm,35mm},margin=0.9in",
    "asymmetric": "asymmetric,textwidth=380bp,vmargin=25mm",
    "asymmetric-binding": "asymmetric,bindingoffset=12mm,inner=21mm,outer=32mm,vmargin=25mm",
    "margin-notes": "includemp,marginparwidth=25mm,marginparsep=12pt,margin=22mm",
    "notes-two-sided": "twoside,includemp,textwidth=12cm,marginparwidth=5em,marginparsep=10pt",
    "notes-default-width": "includemp,margin=22mm",
    "notes-reversed": "includemp,twoside,reversemarginpar,margin=1in,marginparwidth=.7in,marginparsep=13pt",
    "include-all": "includeall,margin=20mm,marginparwidth=36pt,marginparsep=6pt",
    "notes-two-columns": "twocolumn,includemp,margin=1in,marginparwidth=20pt,marginparsep=8pt",
    "text-includes-head-foot": "includeheadfoot,text={5in,7in},head=15pt,headsep=14pt,foot=35pt",
    "total-includes-head-foot": "includeheadfoot,total={5in,7in},head=15pt,headsep=14pt,foot=35pt",
    "lines": "lines=32,marginparwidth=0pt",
    "lines-head-foot": "lines=32,includeheadfoot,top=12mm",
    "no-margin-notes": "includeall,nomarginpar,margin=25mm",
    "body-alias": "body={345pt,50pc},centering",
    "offset": "offset={5mm,30bp},margin=1in",
    "negative-offsets": "hoffset=-1em,voffset=-10pt,margin=45bp",
    "inner-outer-names": "twoside,innermargin=30mm,outermargin=20mm,bottom=23mm,top=17mm",
    "ratio-top-left": "top=70bp,left=80bp,ratio={2:3,1:2}",
    "ratio-abbreviations": "width=430bp,height=505bp,hratio=2:1,vratio=3:2",
    "ratio-bottom-right": "right=95bp,ratio=2:3,bottom=90bp",
    "top-only": "top=95bp",
    "scale-top-left": "scale=.68,top=62bp,left=1in",
    "divide": "divide={2in,*,.5in}",
    "divide-wildcards": "vdivide={*,*,25mm},hdivide={*,410bp,*}",
    "em-units": "left=4em,right=3em,top=2em,bottom=4em",
    "registers": r"textwidth=.75\paperwidth,textheight=.8\paperheight",
    "registers-a4": r"a4paper,textwidth=.75\paperwidth,textheight=.8\paperheight",
    "reset-margins": "margin=2in,reset,margin=20mm",
    "reset-text": "margin=2in,reset,textwidth=4in",
    "width-scale": "a4paper,top=3cm,bottom=3cm,hscale=.7",
    "one-column": "twocolumn,onecolumn,margin=1in",
}

# Preamble options and the commands before the second and third samples.
CHANGES = {
    "preamble-save": (
        "margin=1in", r"\loadgeometry{first}", r"\restoregeometry",
    ),
    "preamble-replace": (
        "margin=1in", r"\newgeometry{margin=45bp}", r"\loadgeometry{first}",
    ),
    "restore-columns": (
        "margin=1in", r"\newgeometry{margin=30mm,twocolumn}", r"\restoregeometry",
    ),
    "replace": (
        "margin=1in", r"\newgeometry{left=2in,right=0.75in,top=0.5in,bottom=1in}", r"\restoregeometry",
    ),
    "preamble": (
        "margin=1in", "", "",
    ),
    "named": (
        "margin=1in", r"\savegeometry{normal}\newgeometry{margin=1.5in}", r"\loadgeometry{normal}",
    ),
    "replace-twice": (
        "margin=1in", r"\newgeometry{textwidth=324bp,textheight=400bp}", r"\newgeometry{margin=2in}",
    ),
    "keep-paper": (
        "a4paper,margin=25mm", r"\newgeometry{letterpaper,landscape,margin=18mm}", r"\restoregeometry",
    ),
    "first-page": (
        "margin=1in", r"\newgeometry{margin=30pt}", r"\restoregeometry",
    ),
    "replace-saved": (
        "margin=1in", r"\savegeometry{a}\newgeometry{margin=65bp}\savegeometry{a}", r"\loadgeometry{a}",
    ),
    "no-empty-pages": (
        "margin=1in", r"\clearpage\newgeometry{margin=25pt}\newgeometry{margin=100bp}", r"\restoregeometry",
    ),
    "fresh-defaults": (
        "margin=1in", r"\newgeometry{left=40pt}", r"\restoregeometry",
    ),
    "keep-a4": (
        "paper=a4paper,margin=1in", r"\newgeometry{width=400pt,height=.6\paperheight}", r"\restoregeometry",
    ),
    "keep-custom-paper": (
        "papersize={7in,9in},margin=20mm", r"\newgeometry{margin=1in}", r"\restoregeometry",
    ),
    "save-replacement": (
        "margin=1in", r"\newgeometry{margin=1.5in}\savegeometry{custom}", r"\restoregeometry\loadgeometry{custom}",
    ),
    "restore-two-sided": (
        "twoside,inner=20mm,outer=30mm", r"\newgeometry{inner=25mm,outer=35mm}", r"\restoregeometry",
    ),
}


def sample(label, reference):
    # Read LaTeX's actual dimensions. Tiny raster images can introduce over
    # a point of scale error when graphicx expands them to a page width.
    log = r"\typeout{BTFRAME:\the\linewidth:\the\textheight}" if reference else ""
    return rf"""
{log}
\noindent {label}\hfill End\par
\noindent\includegraphics[width=\linewidth,height=0.1\textheight]{{color.png}}
"""


def document(name, reference, opentype):
    # The XeLaTeX jobs opt in to native fonts in both engines. An em is
    # the current font's quad, which depends on the typeface at 12pt.
    fonts = r"\usepackage{fontspec}" if opentype else ""
    options, mid, end = CHANGES.get(name, (OPTIONS.get(name, ""), "", ""))
    preamble = {
        "preamble": r"\geometry{left=1.75in,right=1.5in}",
        "preamble-save": r"\savegeometry{first}\geometry{margin=110bp}",
        "preamble-replace": r"\geometry{margin=115bp}\savegeometry{first}\geometry{margin=1in}",
    }.get(name, "")
    first = sample("Start", reference) if name != "first-page" else ""
    return r"""\documentclass[12pt,letterpaper]{article}
%s
\usepackage[%s]{geometry}
\usepackage{graphicx}
%s
\setlength{\parindent}{0pt}
\pagestyle{empty}
\begin{document}
%s%s%s%s%s
\end{document}
""" % (fonts, options, preamble, first, mid or r"\clearpage", sample("Verso", reference),
       end or r"\clearpage", sample("Finish", reference))


def page_material(style, pt):
    fancy = r"""\usepackage{fancyhdr}
\pagestyle{fancy}
\fancyhf{}
\fancyhead[L]{Header}
\fancyfoot[L]{Footer}
\renewcommand{\headrulewidth}{%s}
\renewcommand{\footrulewidth}{%s}"""
    preamble = r"\pagestyle{plain}" if style == "plain" else fancy % (
        ("0pt", "0pt") if style == "none" else ("1.2pt", "0.6pt"))
    return r"""\documentclass[%dpt,letterpaper]{article}
\usepackage[margin=1in]{geometry}
%s
\setlength{\parindent}{0pt}
\begin{document}
PageA\footnote{NotesA}
\savegeometry{original}
\newgeometry{top=55bp,bottom=125bp,left=130bp,right=85bp,headsep=14pt,footskip=26pt}
PageB\footnote{NotesB}
\newgeometry{margin=110bp,includeheadfoot}
PageC\footnote{NotesC}
\loadgeometry{original}
PageD\footnote{NotesD}
\newgeometry{top=88bp,bottom=170bp,left=65bp,right=100bp}
PageE\footnote{NotesE}
\end{document}
""" % (pt, preamble)


def spans(page):
    return {span["text"].strip(): span["origin"]
            for block in page.get_text("dict", flags=0)["blocks"]
            for line in block["lines"] for span in line["spans"] if span["text"].strip()}


def frame_pages(path, reference):
    if reference:
        data = path.with_suffix(".log").read_text(encoding="utf-8", errors="replace")
        dimensions = re.findall(r"BTFRAME:([\d.]+)pt:([\d.]+)pt", data)
    pages = []
    with pymupdf.open(path) as doc:
        if reference and len(dimensions) != len(doc):
            raise AssertionError(f"{path.parent.name} missing LaTeX frame dimensions")
        for index, page in enumerate(doc):
            images = page.get_image_info()
            text = spans(page)
            labels = [word for word in ("Start", "Verso", "Finish") if word in text]
            if len(labels) != 1 or len(images) != 1:
                raise AssertionError(f"page {index + 1} found {labels} and {len(images)} images")
            label = labels[0]
            x, y = text[label]
            box = images[0]["bbox"]
            if reference:
                width, height = (float(value) * 72 / 72.27 for value in dimensions[index])
            else:
                width, height = box[2] - box[0], (box[3] - box[1]) * 10
            pages.append({"label": label, "sheet": [page.rect.width, page.rect.height],
                          "origin": [x, y], "body": [width, height]})
    return pages


def material_pages(path, style):
    pages = []
    with pymupdf.open(path) as doc:
        for index, page in enumerate(doc):
            letter = chr(ord("A") + index)
            text = spans(page)
            result = {"label": letter, "body": text["Page" + letter], "notes": text["Notes" + letter]}
            if style == "plain":
                result["footer"] = text[str(index + 1)]
            else:
                result["header"] = text["Header"]
                result["footer"] = text["Footer"]
                # Exclude the shorter rule above the footnotes. Stroked
                # rules use a centerline, filled rules have a full box.
                rules = []
                for drawing in page.get_drawings():
                    rect = drawing["rect"]
                    if rect.width > 250:
                        thickness = drawing["width"] or rect.height
                        rules.append((rect.x0, (rect.y0 + rect.y1) / 2, rect.width, thickness))
                result["rules"] = [v for rule in sorted(rules) for v in rule]
            pages.append(result)
    return pages


def compare(name, actual, expected, material):
    issues = []
    worst = {}
    if len(actual) != len(expected):
        return [f"{name} expected {len(expected)} pages, got {len(actual)}"], worst
    limits = ({"body": 1, "notes": 1, "header": 0.2, "footer": 1, "rules": 0.2}
              if material else {"sheet": 0.03, "origin": 1, "body": 0.2})
    for index, (got, want) in enumerate(zip(actual, expected), 1):
        for key, values in want.items():
            if key == "label":
                if got[key] != values:
                    issues.append(f"{name} page {index} label {got[key]} vs {values}")
                continue
            if len(got[key]) != len(values):
                issues.append(f"{name} page {index} {key} count differs")
                continue
            delta = max((abs(a - b) for a, b in zip(got[key], values)), default=0)
            worst[key] = max(delta, worst.get(key, 0))
            if delta > limits[key]:
                issues.append(f"{name} page {index} {key} differs by {delta:.3f} bp")
    return issues, worst


def run(args, root):
    files = {"color.png": gradient(640, 36)}
    results, errors = [], []
    jobs = [(name, "", 12) for name in (*OPTIONS, *CHANGES)]
    jobs.extend((f"material-{style}-{pt}", style, pt)
                for style in ("plain", "none", "rules") for pt in (10, 11, 12))
    for name, style, pt in jobs:
        def measure(engine, folder, reference):
            tex = page_material(style, pt) if style else document(name, reference, args.reference == "xelatex")
            path = compile_tex(engine, root / name / folder, tex, reference=reference, files=files)
            return material_pages(path, style) if style else frame_pages(path, reference)

        try:
            actual = measure(args.bloodtex, "blood", False)
            expected = measure(args.engine, "reference", True)
            issues, worst = compare(name, actual, expected, bool(style))
            results.append({"name": name, "pages": len(actual), "max_bp": worst, "issues": issues})
            errors.extend(issues)
        except (KeyError, AssertionError, RuntimeError) as exc:
            errors.append(f"{name} {exc}")
    pages = sum(row["pages"] for row in results)
    print(f"Geometry {args.reference} cases={len(jobs)} pages={pages} errors={len(errors)}")
    for message in errors[:20]:
        print(message)
    if args.report:
        args.report.write_text(json.dumps({"results": results, "errors": errors}, indent=2) + "\n",
                               encoding="utf-8")
    return int(bool(errors))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bloodtex", type=Path, default=DEFAULT_EXE)
    parser.add_argument("--reference", choices=("pdflatex", "xelatex"), default="pdflatex")
    parser.add_argument("--engine", help="Path to the selected LaTeX executable")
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
    with tempfile.TemporaryDirectory(prefix="bloodtex-geometry-") as temp:
        return run(args, Path(temp))


if __name__ == "__main__":
    raise SystemExit(main())
