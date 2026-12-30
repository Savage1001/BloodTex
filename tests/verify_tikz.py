"""Compare synthetic TikZ overlays, coordinates, paths and colors with LaTeX.

Requires PyMuPDF and a local reference engine with graphicx and TikZ.
The source and a generated test image are copied into separate job folders.
"""

import argparse
import json
from pathlib import Path
import re
import tempfile

import pymupdf as pdf

from tex_oracle import DEFAULT_EXE, compile_tex
from verify_graphics import gradient


SOURCE = Path(__file__).with_name("tikz_cases.tex").read_text(encoding="utf-8")
CASES = re.findall(r"^%% case (.+)$", SOURCE, flags=re.MULTILINE)


def commands(drawing):
    """Canonicalize rectangle operators, leaving ordered curve controls intact."""
    items = drawing["items"]
    if len(items) == 1 and items[0][0] == "re":
        return "rectangle", []
    if len(items) == 4 and all(i[0] == "l" for i in items):
        if (items[0][1] == items[-1][2]
                and all(a.x == b.x or a.y == b.y for _, a, b in items)):
            return "rectangle", []
    types, coords = [], []
    for kind, *points in items:
        types.append(kind)
        for point in points:
            if isinstance(point, pdf.Point):
                coords.extend(point)
            elif isinstance(point, pdf.Quad):
                for corner in point:
                    coords.extend(corner)
    return "".join(types), coords


def inspect(page):
    images = page.get_image_info(hashes=True)
    if len(images) != 1:
        raise AssertionError(f"expected one image on page {page.number + 1}, found {len(images)}")
    pic = images[0]
    paths = []
    for drawing in page.get_drawings():
        kind, coords = commands(drawing)
        path = dict(kind=kind, coords=coords, box=list(drawing["rect"]), paint=drawing["type"],
                    stroke=drawing["color"], fill=drawing["fill"])
        if drawing["color"] is not None:
            lengths = re.findall(r"-?(?:\d+\.\d*|\.\d+|\d+)", drawing["dashes"])
            path.update(width=drawing["width"], dash=[float(x) for x in lengths],
                        cap=drawing["lineCap"], join=drawing["lineJoin"])
        paths.append(path)
    labels = [(span["text"], span["origin"]) for block in page.get_text("dict", flags=0)["blocks"]
              for line in block.get("lines", []) for span in line["spans"] if span["text"].strip()]
    return dict(image=list(pic["bbox"]), pixels=pic["digest"].hex(), paths=paths, labels=labels)


def compare(case, actual, expected):
    # Coordinates are in PDF points, including the position on the page.
    # The text case includes font-dependent spacing between connected boxes.
    tolerance = .25 if case == "text-nodes" else .06
    errors = []
    largest = 0

    def close(label, a, b, limit=None):
        nonlocal largest
        if a is None or b is None:
            if a != b:
                errors.append(f"{label} {a} vs {b}")
            return
        if len(a) != len(b):
            errors.append(f"{label} {len(a)} entries vs {len(b)}")
            return
        delta = max((abs(v - w) for v, w in zip(a, b)), default=0)
        if limit is None:
            largest = max(largest, delta)
            limit = tolerance
        if delta > limit:
            errors.append(f"{label} differs by {delta:.4f}, limit {limit}")

    if actual["pixels"] != expected["pixels"]:
        errors.append("image content differs")
    close("image bounds", actual["image"], expected["image"])
    for key in ("paths", "labels"):
        if len(actual[key]) != len(expected[key]):
            errors.append(f"{key} {len(actual[key])} vs {len(expected[key])}")
    for i, (a, b) in enumerate(zip(actual["paths"], expected["paths"])):
        for key in ("kind", "paint", "cap", "join"):
            if a.get(key) != b.get(key):
                errors.append(f"path {i} {key} {a.get(key)} vs {b.get(key)}")
        for key in ("box", "coords"):
            close(f"path {i} {key}", a[key], b[key])
        for key in ("stroke", "fill"):
            close(f"path {i} {key}", a[key], b[key], .005)
        if "width" in a and "width" in b:
            close(f"path {i} width", [a["width"]], [b["width"]], .002)
            close(f"path {i} dash pattern and phase", a["dash"], b["dash"], .002)
    for i, ((t, p), (u, q)) in enumerate(zip(actual["labels"], expected["labels"])):
        if t != u:
            errors.append(f"label {i} {t!r} vs {u!r}")
        close(f"label {i} baseline", p, q)
    return dict(case=case, paths=len(actual["paths"]), max_geometry_error_bp=round(largest, 5),
                errors=errors)


def inspect_document(path):
    with pdf.open(path) as doc:
        if len(doc) != len(CASES):
            raise AssertionError(f"{path.name} has {len(doc)} pages, expected {len(CASES)}")
        return [inspect(page) for page in doc]


def run(args, root):
    def render(exe, name, reference):
        return inspect_document(compile_tex(exe, root / name, SOURCE, reference=reference,
                                            files={"tile.png": gradient()}))

    actual = render(args.bloodtex, "bloodtex", False)
    expected = render(args.reference, "latex", True)
    checks = [compare(case, a, b) for case, a, b in zip(CASES, actual, expected)]
    failed = [row for row in checks if row["errors"]]
    for row in failed:
        print(row["case"], *row["errors"][:5], sep="\n  ")
    if args.report:
        args.report.write_text(json.dumps(checks, indent=2) + "\n", encoding="utf-8")
    paths = sum(row["paths"] for row in checks)
    maximum = max(row["max_geometry_error_bp"] for row in checks)
    print(f"TikZ {args.reference} passed={len(checks) - len(failed)} failed={len(failed)} "
          f"paths={paths} max geometry error={maximum:.4f} bp")
    return int(bool(failed))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bloodtex", type=Path, default=DEFAULT_EXE)
    parser.add_argument("--reference", default="pdflatex", help="pdfLaTeX or XeLaTeX executable")
    parser.add_argument("--keep", type=Path, help="Keep the jobs in a new directory")
    parser.add_argument("--report", type=Path, help="Write per-case results to JSON")
    args = parser.parse_args()
    args.bloodtex = args.bloodtex.resolve(strict=True)
    if args.keep:
        args.keep.mkdir(parents=True, exist_ok=False)
        return run(args, args.keep)
    with tempfile.TemporaryDirectory(prefix="bloodtex-tikz-") as tmp:
        return run(args, Path(tmp))


if __name__ == "__main__":
    raise SystemExit(main())
