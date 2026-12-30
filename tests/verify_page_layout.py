"""Compare BloodTex and pdfLaTeX body positions on controlled class probes.

Requires PyMuPDF, a built BloodTex executable and pdfLaTeX. The probes use
the actual installed class files, with shell escape and package installs off.
"""

import argparse
import json
from pathlib import Path
import shutil
import subprocess
import tempfile

import pymupdf

ROOT = Path(__file__).resolve().parents[1]
CASES = (
    ("letterpaper", ""),
    ("letterpaper,twoside", ""),
    ("a4paper", ""),
    ("a4paper,twoside", ""),
    ("a5paper", ""),
    ("legalpaper", ""),
    ("letterpaper,landscape", ""),
    ("b5paper", ""),
    ("executivepaper", ""),
    ("a4paper,landscape", ""),
    ("letterpaper,twocolumn", ""),
    ("a4paper,twocolumn", ""),
)
CUSTOM_CASES = (
    ("letterpaper", "margin=1in"),
    ("a4paper", "left=20mm,right=3cm,top=1in,bottom=4cm"),
    ("letterpaper,twoside", "inner=1in,outer=2in,top=1in,bottom=1in"),
)


def build_document(cls, size, options, geometry):
    preamble = rf"\documentclass[{size}pt,{options}]{{{cls}}}" + "\n"
    if geometry:
        preamble += rf"\usepackage[{geometry}]{{geometry}}" + "\n"
    # A hard column break is deliberately separate from \clearpage.
    columns = "\\newpage\n\\noindent Column\\par\n" if "twocolumn" in options else ""
    return preamble + (
        "\\begin{document}\n"
        "Indented\\par\n"
        "\\noindent Start\\hfill End\\par\n"
        "\\noindent Next\\par\n"
        + columns +
        "\\clearpage\n"
        "\\noindent Verso\\par\n"
        "\\end{document}\n"
    )


def compile_and_read(engine, root, tex, reference):
    root.mkdir()
    if reference:
        # Some MiKTeX profiles force an A4 media box, clipping landscape text.
        # Keep the requested sheet size independent of that driver setting.
        tex = tex.replace(r"\begin{document}", r"\begin{document}"
                          r"\pdfpagewidth=\paperwidth\pdfpageheight=\paperheight" + "\\relax")
    (root / "body.tex").write_text(tex, encoding="utf-8")
    command = [engine]
    if reference:
        command += ["-interaction=nonstopmode", "-halt-on-error", "-disable-installer",
                    "-disable-write18"]
    result = subprocess.run(command + ["body.tex"], cwd=root, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, timeout=30, stdin=subprocess.DEVNULL)
    if result.returncode:
        raise RuntimeError(result.stdout.decode(errors="replace")[-800:])
    positions = {}
    with pymupdf.open(root / "body.pdf") as doc:
        for i, page in enumerate(doc):
            for block in page.get_text("dict", flags=0)["blocks"]:
                for line in block["lines"]:
                    for span in line["spans"]:
                        for key in ("Indented", "Start", "Next", "Verso", "Column", "End"):
                            if key == span["text"].strip():
                                x, y = span["origin"]
                                if key == "End":
                                    x = span["bbox"][2]
                                positions[key] = [i + 1, round(x, 2), round(y, 2)]
        return {"pages": len(doc), "positions": positions,
                "sheet": [round(doc[0].rect.width, 2), round(doc[0].rect.height, 2)]}


def compare(actual, expected, columns):
    errors = []
    if max(abs(a - b) for a, b in zip(actual["sheet"], expected["sheet"])) > 1:
        errors.append(f"sheet {actual['sheet']} vs {expected['sheet']}")
    if expected["pages"] != actual["pages"]:
        errors.append(f"pages {actual['pages']} vs {expected['pages']}")
    keys = ["Indented", "Start", "Next", "End", "Verso"] + (["Column"] if columns else [])
    for key in keys:
        a = actual["positions"].get(key)
        b = expected["positions"].get(key)
        if a is None or b is None or a[0] != b[0] or max(abs(a[1] - b[1]), abs(a[2] - b[2])) > 2.0:
            errors.append(f"{key} {a} vs {b}")
    return errors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bloodtex", type=Path, default=ROOT / "bloodtex.exe")
    parser.add_argument("--pdflatex", default=shutil.which("pdflatex"))
    parser.add_argument("--full", action="store_true", help="Run all class, size and paper combinations")
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    if not args.pdflatex or not args.bloodtex.is_file():
        parser.error("pdfLaTeX and BloodTex are required")
    runs = []
    if args.full:
        for cls in ("article", "report", "book"):
            for size in (10, 11, 12):
                runs.extend((cls, size, opts, geom) for opts, geom in CASES)
    else:
        for i, (opts, geom) in enumerate(CASES):
            runs.append((("article", "report", "book")[i % 3], 10 + i % 3, opts, geom))
    runs.extend(("article", 11, opts, geom) for opts, geom in CUSTOM_CASES)
    records = []
    with tempfile.TemporaryDirectory(prefix="bloodtex-layout-") as temp:
        for i, (cls, size, opts, geom) in enumerate(runs):
            case = f"{cls} {size}pt {opts} {geom}".strip()
            tex = build_document(cls, size, opts, geom)
            actual = compile_and_read(args.bloodtex.resolve(), Path(temp) / f"blood-{i}", tex, False)
            expected = compile_and_read(args.pdflatex, Path(temp) / f"reference-{i}", tex, True)
            errors = compare(actual, expected, "twocolumn" in opts)
            records.append(dict(case=case, bloodtex=actual, pdflatex=expected, errors=errors))
            if errors:
                print(case, " | ".join(errors))
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(records, indent=2), encoding="utf-8")
    failed = sum(bool(record["errors"]) for record in records)
    print(f"Page layout passed={len(records)-failed} failed={failed} tolerance=2pt")
    raise SystemExit(int(bool(failed)))


if __name__ == "__main__":
    main()
