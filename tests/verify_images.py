"""Check lossless PNG decoding, transparency, image reuse, and CMYK JPEGs."""

import argparse
from io import BytesIO
from pathlib import Path
import struct
import subprocess
import tempfile
import zlib

from PIL import Image
import pymupdf as pdf

from tex_oracle import DEFAULT_EXE


PASSES = [(0, 0, 8, 8), (4, 0, 8, 8), (0, 4, 4, 8), (2, 0, 4, 4),
          (0, 2, 2, 4), (1, 0, 2, 2), (0, 1, 1, 2)]
DEPTHS = {0: (1, 2, 4, 8, 16), 2: (8, 16), 3: (1, 2, 4, 8), 4: (8, 16), 6: (8, 16)}


def chunk(tag, data):
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))


def samples(values, bits):
    if bits == 16:
        return b"".join(struct.pack(">H", n) for n in values)
    if bits == 8:
        return bytes(values)
    row = bytearray((len(values) * bits + 7) // 8)
    for i, n in enumerate(values):
        row[i * bits // 8] |= n << (8 - bits - i * bits % 8)
    return bytes(row)


def filtered(row, previous, width, mode):
    result = bytearray([mode])
    for i, value in enumerate(row):
        a = row[i - width] if i >= width else 0
        b = previous[i] if previous else 0
        c = previous[i - width] if previous and i >= width else 0
        paeth = min((a, b, c), key=lambda n: abs((a + b - c) - n))
        predictor = (0, a, b, (a + b) // 2, paeth)[mode]
        result.append((value - predictor) % 256)
    return result


def make_png(kind, bits, interlace, trns=False, w=19, h=13, bad=b""):
    """Generate an independently encoded fixture and expected PDF channels."""
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[kind]
    maximum = (1 << bits) - 1
    palette = [(i * 19 % 256, 255 - i, i * 31 % 256) for i in range(min(256, 1 << bits))]
    opacity = bytes(i * 43 % 256 for i in range(max(1, len(palette) - 1)))

    def pixel(x, y):
        return [(x * 5 + y * 17 + x * y + i * 13 + i * 347 * x) & maximum for i in range(channels)]

    key = pixel(1, 1)
    raw = bytearray()
    for x, y, dx, dy in (PASSES if interlace else [(0, 0, 1, 1)]):
        if x >= w or y >= h:
            continue
        previous = b""
        for k, j in enumerate(range(y, h, dy)):
            row = samples([s for col in range(x, w, dx) for s in pixel(col, j)], bits)
            raw.extend(filtered(row, previous, (channels * bits + 7) // 8, (k + 3) % 5))
            previous = row
    if bad == b"filter":
        raw[0] = 5
    if bad == b"overrun":
        raw.append(0)
    if bad == b"truncated":
        raw.pop()
    compressed = zlib.compress(raw, level=9)
    data = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, bits, kind, 0, 0, int(interlace)))
    if kind == 3:
        entries = palette[:1] if bad == b"palette" else palette
        data += chunk(b"PLTE", bytes(v for color in entries for v in color))
    if trns:
        data += chunk(b"tRNS", opacity if kind == 3 else samples(key, 16))
    data += chunk(b"IDAT", compressed[:3]) + chunk(b"IDAT", compressed[3:]) + chunk(b"IEND", b"")
    colors, alpha = bytearray(), bytearray()
    depth = bits if kind == 0 and not trns and not interlace else max(8, bits)
    for y in range(h):
        row, mask = [], []
        for x in range(w):
            p = pixel(x, y)
            if kind in (4, 6):
                row.extend(p[:-1])
                mask.append(p[-1])
            elif kind == 3:
                row.extend(palette[p[0]])
                if trns:
                    mask.append(opacity[p[0]] if p[0] < len(opacity) else 255)
            else:
                row.extend(n * ((1 << depth) - 1) // maximum for n in p)
                if trns:
                    mask.append(0 if p == key else (1 << depth) - 1)
        colors.extend(samples(row, depth))
        alpha.extend(samples(mask, depth))
    return data, bytes(colors), bytes(alpha), depth


def verify(exe, root, qpdf=None):
    def build(source, fail=False):
        (root / "main.tex").write_text(
            r"\documentclass{article}\usepackage{graphicx}\pagestyle{empty}\begin{document}"
            + source + r"\end{document}", encoding="utf-8")
        proc = subprocess.run([exe, "main.tex"], cwd=root, capture_output=True, timeout=40)
        assert (proc.returncode != 0) == fail, (proc.stdout, proc.stderr)
        if fail:
            assert b"invalid image" in proc.stderr + proc.stdout
            return
        output = root / "main.pdf"
        if qpdf:
            subprocess.run([qpdf, "--check", output], check=True, capture_output=True, timeout=20)
        return output

    fixtures = {}
    for kind, depths in DEPTHS.items():
        for bits in depths:
            for interlace in (False, True):
                for key in ([False, True] if kind in (0, 2, 3) else [False]):
                    name = f"color{kind}-{bits}-{int(interlace)}-{int(key)}.png"
                    fixtures[name] = make_png(kind, bits, interlace, key)
    for w, h in [(1, 1), (1, 5), (3, 1), (5, 7)]:
        fixtures[f"narrow-{w}-{h}.png"] = make_png(6, 8, True, w=w, h=h)
    pages = []
    for name, (data, *_) in fixtures.items():
        (root / name).write_bytes(data)
        pages.append(rf"\noindent\includegraphics[width=1in]{{{name}}}\hfill\includegraphics[width=1in]{{{name}}}")
    output = build("\\newpage\n".join(pages))
    with pdf.open(output) as doc:
        assert len(doc) == len(fixtures), len(doc)
        for page, (name, (data, color, alpha, bits)) in zip(doc, fixtures.items()):
            refs = {tuple(info[:2]) for info in page.get_images()}
            assert len(refs) == 1, (name, refs)
            obj, mask = refs.pop()
            assert len(page.get_image_info()) == 2, name
            assert doc.xref_get_key(obj, "BitsPerComponent")[1] == str(bits), name
            assert doc.xref_stream(obj) == color, (name, doc.xref_stream(obj)[:18], color[:18])
            assert bool(mask) == bool(alpha), name
            if mask:
                assert doc.xref_get_key(mask, "ColorSpace")[1] == "/DeviceGray"
                assert doc.xref_stream(mask) == alpha, name
            page.get_pixmap()
        assert sum(doc.xref_get_key(i, "Subtype")[1] == "/Image" for i in range(1, doc.xref_length())) == (
            len(fixtures) + sum(bool(item[2]) for item in fixtures.values()))
    for malformed in [b"filter", b"overrun", b"truncated", b"palette"]:
        (root / "malformed.png").write_bytes(make_png(3, 4, True, bad=malformed)[0])
        build(r"\includegraphics{malformed.png}", fail=True)
    jpeg = BytesIO()
    Image.new("CMYK", (20, 10), (0, 255, 255, 0)).save(jpeg, "JPEG", quality=98)
    (root / "red.jpg").write_bytes(jpeg.getvalue())
    output = build(r"\noindent\includegraphics[width=2in]{red.jpg}")
    with pdf.open(output) as doc:
        xref = doc[0].get_images()[0][0]
        assert doc.xref_get_key(xref, "ColorSpace")[1] == "/DeviceCMYK"
        assert doc.xref_stream_raw(xref) == jpeg.getvalue()
        rect = doc[0].get_image_info()[0]["bbox"]
        r, g, b = doc[0].get_pixmap().pixel(int(rect[0]) + 10, int(rect[1]) + 10)
        assert r > 170 and g < 85 and b < 85, (r, g, b)
    print(f"Passed {len(fixtures)} PNG layouts, four rejection cases and Adobe CMYK JPEG")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bloodtex", type=Path, default=DEFAULT_EXE)
    parser.add_argument("--qpdf", type=Path, help="optional qpdf executable")
    options = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="bloodtex png ") as tmp:
        verify(options.bloodtex.resolve(strict=True), Path(tmp), options.qpdf)

