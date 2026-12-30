"""Check vector paths, image overlays and font choice against a local XeLaTeX.

Uses synthetic content and creates its own PNG, so there is no input project to download.
Requires PyMuPDF, XeLaTeX and TikZ. Pass --fontspec for installed Times New Roman.
"""

import argparse
import json
from pathlib import Path
import shutil
import struct
import tempfile
import zlib

import pymupdf as pdf

from tex_oracle import DEFAULT_EXE, compile_tex


TIPS = (
    "->", ">=Stealth,->", "-{Stealth}", "-{Stealth[length=3mm,width=2mm]}",
    "-{Latex[length=3mm,width=2mm]}", "-{Triangle[length=3mm,width=2mm]}",
    "-{Circle[length=3mm]}", "-{Bar[width=2mm]}",
    "{Stealth[length=3mm,width=2mm]}-{Latex[length=2mm,width=2mm]}",
    "{Latex[open]}-", "<->,>=Latex", "-{Straight Barb[length=5pt,width=4pt]}",
    "-Stealth", "-{Stealth[scale=1.5]}", "-{Stealth[reversed]}",
    "-Latex,shorten >=3pt,shorten <=5pt",
)

PREAMBLE = r"""\documentclass[12pt,letterpaper]{article}
\usepackage[margin=1in]{geometry}
\usepackage{graphicx,xcolor,tikz}
\usetikzlibrary{arrows.meta}
\pagestyle{empty}
"""

PICTURE = r"""\begin{tikzpicture}[x=0.025cm,y=0.025cm]
  \node[anchor=south west,inner sep=0] at (0,0)
      {\includegraphics[width=10cm]{plots/gradient.png}};
  \foreach \x/\n in {85/1,165/2,290/3}
      \node[draw=sky,circle,inner sep=1pt,text=ink,fill=white,font=\scriptsize] at (\x,213) {\n};
  \foreach \x/\n in {85/4,165/5,290/6} {
      \node[draw=sky,circle,inner sep=1pt,text=ink,fill=white,font=\scriptsize] at (\x,30) {\n};
  }
\end{tikzpicture}"""

SETUP = r"""\definecolor{sky}{HTML}{21638E}
\definecolor{ink}{HTML}{123456}
\setlength{\parindent}{0pt}
"""

TEXT = r"""Plain \textbf{Bold} \textit{Italic} \textbf{\textit{Both}}. En – em —.
"""

ARROW_SETUP = r"""\tikzset{>={Stealth[length=3mm,width=2mm]},myline/.style={thick,red,->}}
"""

STYLE_PATHS = r"""\begin{tikzpicture}[remember picture,overlay]
\draw[myline] ([xshift=1in,yshift=-2in]current page.north west)
 -- ([xshift=3in,yshift=-3in]current page.north west);
\draw[blue,thick,<-] ([xshift=3in,yshift=1in]current page.south west)
 -- ([xshift=3in,yshift=2in]current page.south west);
\draw[blue,thick,-Latex] ([xshift=1in,yshift=-4in]current page.north west)
 .. controls ([xshift=1in,yshift=-3in]current page.north west)
 and ([xshift=3in,yshift=-5in]current page.north west)
 .. ([xshift=4in,yshift=-4in]current page.north west);
\end{tikzpicture}"""


def gradient(w=400, h=250):
    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data)))

    pixels = bytearray()
    for y in range(h):
        pixels.append(0)
        for x in range(w):
            pixels.extend((x * 255 // w, 255 - y * 255 // h, 192))
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(pixels)) + chunk(b"IEND", b""))


def arrows():
    body = [r"\begin{tikzpicture}[remember picture,overlay]"]
    for i, opts in enumerate(TIPS):
        y = 80 + i * 37
        body.append(rf"\draw[red,line width=0.8pt,{opts}] "
                    rf"([xshift=90bp,yshift=-{y}bp]current page.north west) -- "
                    rf"([xshift=230bp,yshift=-{y}bp]current page.north west);")
    return "\n".join(body + [r"\end{tikzpicture}"])


def documents(fontspec):
    yield "arrows", "", arrows()
    yield "styles", ARROW_SETUP, STYLE_PATHS
    yield "markers", SETUP, "\\centering\n" + PICTURE
    if fontspec:
        times = "\\usepackage{fontspec}\n\\setmainfont{Times New Roman}\n"
        yield "fontspec", times + SETUP, "\\centering\n" + PICTURE + "\n\\par\n" + TEXT


def inspect(path):
    with pdf.open(path) as doc:
        page = doc[0]
        spans = [s for b in page.get_text("dict", flags=0)["blocks"] if b["type"] == 0
                 for line in b["lines"] for s in line["spans"]]
        return {
            "pages": len(doc),
            "paths": [
                dict(box=list(d["rect"]), fill=d["fill"], color=d["color"],
                     width=d["width"], curves=sum(p[0] == "c" for p in d["items"]))
                for d in page.get_drawings()
            ],
            "images": [dict(box=i["bbox"], pixels=[i["width"], i["height"]],
                            digest=i["digest"].hex()) for i in page.get_image_info(hashes=True)],
            "labels": {s["text"].strip(): dict(origin=s["origin"], color=s["color"],
                                                 face=s["font"], size=s["size"])
                       for s in spans if s["text"].strip() in list("123456")},
            "faces": {key: s["font"] for key in ("Plain", "Bold", "Italic", "Both")
                      for s in spans if key in s["text"]},
            "text": page.get_text(),
        }



def compare(a, b, name):
    errors = []

    def close(field, actual, expected, tolerance):
        if actual == expected:
            return
        if (actual is None or expected is None or len(actual) != len(expected)
                or any(abs(x - y) > tolerance for x, y in zip(actual, expected))):
            errors.append(f"{field} {actual} vs {expected}")

    if a["pages"] != 1 or b["pages"] != 1:
        errors.append(f"expected one page, got {a['pages']} vs {b['pages']}")
    if len(a["images"]) != len(b["images"]):
        errors.append(f"images {len(a['images'])} vs {len(b['images'])}")
    for i, (l, r) in enumerate(zip(a["images"], b["images"])):
        if l["digest"] != r["digest"] or l["pixels"] != r["pixels"]:
            errors.append(f"image {i} pixels differ")
        close(f"image {i} bounds", l["box"], r["box"], .05)
    if len(a["paths"]) != len(b["paths"]):
        errors.append(f"paths {len(a['paths'])} vs {len(b['paths'])}")
    markers = name in {"markers", "fontspec"}
    for i, (l, r) in enumerate(zip(a["paths"], b["paths"])):
        label = f"path {i}"
        if name == "arrows":
            label += " " + TIPS[round((r["box"][1] - 80) / 37)]
        close(label, l["box"], r["box"], .5 if markers else .16)
        for attribute in ("color", "fill"):
            close(label + " " + attribute, l[attribute], r[attribute], .003)
        if l["curves"] != r["curves"]:
            errors.append(f"{label} curves {l['curves']} vs {r['curves']}")
        if l["color"] and r["color"]:
            close(label + " width", [l["width"]], [r["width"]], .02)
    if markers:
        if set(a["labels"]) != set("123456") or set(b["labels"]) != set("123456"):
            errors.append(f"expected six labels, got {list(a['labels'])} vs {list(b['labels'])}")
        for key in a["labels"].keys() & b["labels"].keys():
            l, r = a["labels"][key], b["labels"][key]
            close(f"label {key}", l["origin"], r["origin"], .4)
            if l["color"] != r["color"]:
                errors.append(f"label {key} color {l['color']} vs {r['color']}")
            close(f"label {key} size", [l["size"]], [r["size"]], .05)
    if name == "fontspec":
        if len(a["faces"]) != 4 or a["faces"] != b["faces"]:
            errors.append(f"faces {a['faces']} vs {b['faces']}")
        if any(c not in a["text"] for c in "–—"):
            errors.append("missing Unicode punctuation")
    return errors


def run(args, root):
    files = {"plots/gradient.png": gradient()}
    results = []
    for name, setup, body in documents(args.fontspec):
        tex = PREAMBLE + setup + "\\begin{document}\n" + body + "\n\\end{document}\n"
        folder = root / name
        a = inspect(compile_tex(args.bloodtex, folder / "blood", tex, files=files))
        b = inspect(compile_tex(args.xelatex, folder / "reference", tex, reference=True,
                                passes=2, files=files))
        issues = compare(a, b, name)
        results.append(dict(name=name, issues=issues, actual=a, reference=b))
        if issues:
            print(name, *issues[:8], sep="\n    ")
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(results, indent=2), encoding="utf-8")
    failed = sum(bool(x["issues"]) for x in results)
    print(f"Graphics passed={len(results) - failed} failed={failed}")
    return int(bool(failed))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bloodtex", type=Path, default=DEFAULT_EXE)
    parser.add_argument("--xelatex", default=shutil.which("xelatex"))
    parser.add_argument("--fontspec", action="store_true", help="Also test Times New Roman")
    parser.add_argument("--report", type=Path)
    parser.add_argument("--keep", type=Path, help="Keep generated files in a new directory")
    args = parser.parse_args()
    args.bloodtex = args.bloodtex.resolve()
    if not args.bloodtex.is_file() or not args.xelatex or not shutil.which(args.xelatex):
        parser.error("build BloodTex and install XeLaTeX or pass --bloodtex and --xelatex")
    if args.keep:
        args.keep.mkdir(parents=True, exist_ok=False)
        return run(args, args.keep)
    with tempfile.TemporaryDirectory(prefix="bloodtex-graphics-") as tmp:
        return run(args, Path(tmp))


if __name__ == "__main__":
    raise SystemExit(main())

