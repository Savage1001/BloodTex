"""Verify embedded PDF font programs with PyMuPDF and fontTools.

Usage: python tests/verify_fonts.py out/parity [additional PDFs or directories]
"""

import argparse
import io
import re
import struct
from pathlib import Path

import pymupdf
from fontTools.ttLib import TTFont


def check(condition, description):
    if not condition:
        raise ValueError(description)


def check_truetype(program, font_name):
    check(len(program) % 4 == 0, "unaligned font program")
    total = sum(word for (word,) in struct.iter_unpack(">I", program))
    check((total & 0xFFFFFFFF) == 0xB1B0AFBA, "incorrect checksum adjustment")
    with TTFont(io.BytesIO(program), checkChecksums=2) as font:
        check(re.fullmatch(r"[A-Z]{6}\+[\w-]+", font_name), "invalid subset name")
        check(font["name"].getDebugName(6) == font_name, "PostScript name differs")
        check(font.getBestCmap(), "empty Unicode cmap")
        order = font.getGlyphOrder()
        check(len(order) == font["maxp"].numGlyphs, "inconsistent glyph count")
        check(len(font["loca"].locations) == len(order) + 1, "missing loca entries")
        for tag in font.reader.tables:
            font.reader[tag]  # Trigger checksum verification for unused tables too.
        for glyph in order:
            outline = font["glyf"][glyph]
            if outline.isComposite():
                for component in outline.components:
                    check(component.glyphName in order, "invalid composite glyph reference")
                outline.getCoordinates(font["glyf"])
            check(glyph in font["hmtx"].metrics, "missing advance width")
        return len(order)


def verify(path):
    type1 = subsets = missing = 0
    with pymupdf.open(path) as doc:
        def ref(xref, key):
            kind, value = doc.xref_get_key(xref, key)
            check(kind == "xref", f"missing indirect {key} in object {xref}")
            return int(value.split()[0])

        for xref in range(1, doc.xref_length()):
            subtype = doc.xref_get_key(xref, "Subtype")[1]
            if subtype == "/CIDFontType2":
                descriptor = ref(xref, "FontDescriptor")
                font = ref(descriptor, "FontFile2")
                name = doc.xref_get_key(xref, "BaseFont")[1].lstrip("/")
                check(doc.xref_get_key(descriptor, "FontName")[1] == "/" + name,
                      "descriptor font name differs")
                program = doc.xref_stream(font)
                check(len(program) == int(doc.xref_get_key(font, "Length1")[1]),
                      "wrong FontFile2 stream length")
                count = check_truetype(program, name)
                gids = doc.xref_stream(ref(xref, "CIDToGIDMap"))
                check(len(gids) >= 4 and gids[:2] == b"\0\0", "bad .notdef record")
                for (gid,) in struct.iter_unpack(">H", gids[2:]):
                    if gid == 0:
                        missing += 1
                    check(gid < count, f"invalid glyph index {gid}")
                subsets += 1
            elif doc.xref_get_key(xref, "Length3")[0] == "int":
                lengths = [int(doc.xref_get_key(xref, f"Length{i}")[1]) for i in (1, 2, 3)]
                data = doc.xref_stream(xref)
                check(len(data) == sum(lengths), "wrong Type 1 stream lengths")
                check(data.startswith(b"%!PS-"), "Type 1 stream includes PFB headers")
                check(b"eexec" in data[:lengths[0]], "missing Type 1 encryption boundary")
                if lengths[2]:
                    check(b"cleartomark" in data[sum(lengths[:2]):], "missing Type 1 trailer")
                type1 += 1
    return type1, subsets, missing


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", nargs="+", type=Path)
    args = parser.parse_args()
    files = [p for root in args.paths for p in (root.rglob("*.pdf") if root.is_dir() else [root])]
    check(files, "no PDF files selected")
    type1 = subsets = missing = 0
    failures = []
    for path in files:
        try:
            t1, tt, absent = verify(path)
            type1 += t1
            subsets += tt
            missing += absent
            if absent:
                failures.append(f"{path}: {absent} CID mappings to .notdef")
        except Exception as exc:
            failures.append(f"{path}: {exc}")
    print(f"PDFs={len(files)} Type1={type1} TrueType={subsets} unmapped={missing}")
    if failures:
        raise SystemExit("\n".join(failures))


if __name__ == "__main__":
    main()
