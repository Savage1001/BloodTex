"""Compare before/after PDF output across internal compiler optimizations.

This is deliberately strict. Check page geometry, text, logical structure,
link targets and rasterization, independent of serialization and object IDs.
"""

import argparse
import math
from pathlib import Path

import pymupdf as pdf


def links(page):
    def normalize(value):
        # PDF XYZ permits a null coordinate to preserve the current viewport.
        # PyMuPDF decodes that valid value as NaN, which is unequal to itself.
        if isinstance(value, pdf.Point):
            return tuple(None if math.isnan(c) else c for c in value)
        return value

    # PyMuPDF gives direct destinations in top-down coordinates but
    # returns named /XYZ destinations in PDF coordinates with null values
    # coerced to zero. Compare their actual destination arrays instead.
    doc = page.parent
    result = []
    for item in page.get_links():
        if item["kind"] in (pdf.LINK_GOTO, pdf.LINK_NAMED) and item.get("page", -1) >= 0:
            xref = item["xref"]
            assert doc.xref_get_key(xref, "A/S") == ("name", "/GoTo")
            kind, dest = doc.xref_get_key(xref, "A/D")
            if kind == "name":
                kind, dest = doc.xref_get_key(doc.pdf_catalog(), "Dests" + dest)
            page_ref = f"[{doc.page_xref(item['page'])} 0 R"
            assert kind == "array" and dest.startswith(page_ref), dest
            result.append((item["from"], item["page"], dest[len(page_ref):]))
        else:
            result.append({k: normalize(v) for k, v in item.items() if k not in ("xref", "id")})
    return result


def compare(before, after, dpi):
    with pdf.open(before) as a, pdf.open(after) as b:
        assert len(a) == len(b), f"{after}: page count {len(a)} -> {len(b)}"
        assert a.get_toc() == b.get_toc(), f"{after}: outline"
        assert a.get_page_labels() == b.get_page_labels(), f"{after}: page labels"
        count = 0
        for i in range(len(a)):
            left, right = a[i], b[i]
            label = f"{after} page {i + 1}"
            assert left.rect == right.rect, f"{label}: dimensions"
            assert left.get_text() == right.get_text(), f"{label}: selectable text"
            assert links(left) == links(right), f"{label}: links"
            count += len(links(right))
            x = left.get_pixmap(dpi=dpi, alpha=False)
            y = right.get_pixmap(dpi=dpi, alpha=False)
            assert x.samples_mv == y.samples_mv, f"{label}: raster at {dpi} dpi"
        return len(a), count


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reference", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--dpi", type=int, default=144)
    args = parser.parse_args()
    pages, annotations = compare(args.reference, args.output, args.dpi)
    print(f"{args.output.name} matched {pages} pages at {args.dpi} dpi, text and {annotations} links")

