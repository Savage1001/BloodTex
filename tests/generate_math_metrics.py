"""Generate mathmetrics.blood from the installed AMSFonts AFM tree.

Pass the cm directory used by generate_cm_metrics.py. Only numerical
measurements and identifiers are needed in the compiler. Font programs
are resolved separately at runtime.
"""

import argparse
from pathlib import Path
import re
import string
import struct

ROOT = Path(__file__).resolve().parents[1]
FAMILIES = [
    ("cmmi", "FONT_MATH_ITALIC", "cm", (5, 6, 7, 8, 9, 10, 12), 72),
    ("cmsy", "FONT_MATH_SYMBOL", "cm", (5, 6, 7, 8, 9, 10), 72),
    ("cmex", "FONT_MATH_EXTENSION", "cm", (10,), 72),
    ("msbm", "FONT_BLACKBOARD", "symbols", (5, 6, 7, 8, 9, 10), 74),
    ("eufm", "FONT_FRAKTUR", "euler", (5, 7, 10), 80),
    ("msam", "FONT_AMS_SYMBOL", "symbols", (5, 6, 7, 8, 9, 10), 74),
    ("cmmib", "FONT_MATH_BOLD", "cm", (10,), 108),
    ("cmbsy", "FONT_MATH_BOLD_SYMBOL", "cm", (10,), 108),
]


def blocks(*parts):
    codes = [0] * 128
    for pos, chars in parts:
        for i, ch in enumerate(chars):
            assert pos + i < 128 and not codes[pos + i], (i, pos, chars)
            codes[pos + i] = 0 if ch == " " else ord(ch)
    return codes


def slot_maps():
    upper = string.ascii_uppercase
    lower = string.ascii_lowercase
    greek = "ΓΔΘΛΞΠΣΥΦΨΩ"
    mi = blocks(
        (0, greek + "αβγδϵζηθικλμνξπρστυϕχψωεϑϖϱςφ"),
        (40, "↼↽⇀⇁  ▷◁0123456789.,</>⋆∂"),
        (65, upper + "♭♮♯⌣⌢ℓ" + lower + "ıȷ℘⃗⏜"),
    )
    sy = blocks(
        (0, "−·×∗÷⋄±∓⊕⊖⊗⊘⊙◯∘∙≍≡⊆⊇≤≥≼≽∼≈⊂⊃≪≫≺≻"),
        (32, "←→↑↓↔↗↘≃⇐⇒⇑⇓⇔↖↙∝′∞∈∋△▽̸↦∀∃¬∅ℜℑ⊤⊥ℵ"),
        (65, upper + "∪∩⊎∧∨⊢⊣⌊⌋⌈⌉{}⟨⟩|‖↕⇕∖≀√∐∇∫⊔⊓⊑⊒§†‡¶♣♢♡♠"),
    )
    ex = blocks(
        (0, "()[]⌊⌋⌈⌉{}⟨⟩|‖/∖"),
        (16, "()()[]⌊⌋⌈⌉{}⟨⟩/∖"),
        (32, "()[]⌊⌋⌈⌉{}⟨⟩/∖/∖"),
        (48, "()[][][]{}{}{}⎪|()()⟨⟩"),
        (70, "⊔⊔∮∮⨀⨀⨁⨁⨂⨂"),
        (80, "∑∏∫⋃⋂⨄⋀⋁" * 2),
        (96, "∐∐^^^~~~[]⌊⌋⌈⌉{}√√√√√√√‖↑↓"),
    )
    bb = "".join(dict(C="ℂ", H="ℍ", N="ℕ", P="ℙ", Q="ℚ", R="ℝ", Z="ℤ").get(c, chr(0x1D538 + i))
                 for i, c in enumerate(upper))
    frak = blocks((65, upper), (97, lower))
    ams = blocks(
        (0, "⊡⊞⊠□■▪◇◆↻↺⇋⇌⊟⊩⊪⊨"),
        (16, "↠↞⇇⇉⇈⇊↾⇂↿⇃↣↢⇆⇄↰↱"),
        (32, "⇝↭↶↷≗≿≳≧⊸∴∵≑≜≾≲≦"),
        (48, "⋜⋝⋞⋟≼≦⩽≶‵ ⩦⩧≽≧⩾≷"),
        (64, "⊏⊐▷◁⊵⊴★≬▼▶◀ ▵▲▽≖"),
        (80, "⋚⋛⪋⪌¥⇛⇚✓⊻⊼⩞∠∡∢∝⌣"),
        (97, "⋐⋑⋓⋒"), (104, "⋋⋌⫅⫆∖≏⋘⋙"),
        (112, "⌜⌝®Ⓢ⋔∔∽⋍⌞⌟✠∁⊺⊚⊛⊝"),
    )
    return {"cmr": blocks((0, greek)), "cmmi": mi, "cmsy": sy, "cmex": ex,
            "msbm": blocks((64, "∄" + bb), (125, "ℏℏ")), "eufm": frak, "msam": ams}


def read(path, stem):
    text = path.read_text(encoding="ascii")
    info = dict(re.findall(r"^(\w+) (.+)$", text.partition("StartCharMetrics")[0], re.M))
    bbox = info["FontBBox"].split()
    desc = (f" /FontBBox [{info['FontBBox']}] /ItalicAngle {info['ItalicAngle']}"
            f" /Ascent {info.get('Ascender', bbox[3])} /Descent {info.get('Descender', bbox[1])}"
            f" /CapHeight {info.get('CapHeight', '683')} /StemV {stem} /XHeight {info.get('XHeight', '431')}")
    if info["FontName"].lower() != path.stem:
        raise ValueError(f"unexpected PostScript name in {path}")
    entries = re.findall(r"^C (\d+) ; WX (-?\d+) ; N \S+ ; B (-?\d+) (-?\d+) (-?\d+) (-?\d+)", text, re.M)
    glyphs = {int(k): tuple(map(int, fields)) for k, *fields in entries}
    widths = [max(0, glyphs.get(code, [0])[0]) for code in range(128)]
    return desc, widths, glyphs


def array(name, typ, data):
    lines = [f"priv const {name}: [{typ}; {len(data)}] = ["]
    for i in range(0, len(data), 12):
        lines.append("    " + ", ".join(map(str, data[i:i+12])) + ",")
    return lines + ["]", ""]


def tex_metrics(filename):
    """Return per-character TeX dimensions and font parameters, in 1/1000 em."""
    data = filename.read_bytes()
    length, header, first, last, nw, nh, nd, ni, _, _, _, np = struct.unpack_from(">12H", data)
    if len(data) != length * 4 or not (first <= last < 256):
        raise ValueError(f"invalid TFM layout in {filename}")
    start = 4 * (6 + header)
    table = start + (last - first + 1 + nw) * 4
    def measure(offset, count):
        values = struct.unpack_from(f">{count}i", data, offset)
        return [max(0, round(v * 1000 / (1 << 20))) for v in values]
    heights = measure(table, nh)
    depths = measure(table + 4 * nh, nd)
    italics = measure(table + 4 * (nh + nd), ni)
    dims = [(0, 0, 0)] * 128
    for c in range(first, min(128, last + 1)):
        _, packed, it, _ = struct.unpack_from(">4B", data, start + 4 * (c - first))
        dims[c] = heights[packed >> 4], depths[packed & 15], italics[it >> 2]
    return dims, measure(4 * (length - np), np)


def generate(root, tfm=None):
    if tfm is None:
        folders = [root.parents[3] / "tfm" / "public" / sub for sub in ("cm", "amsfonts/cm")]
        tfm = next((d for d in folders if (d / "cmsy10.tfm").is_file()), None)
    if not tfm:
        raise FileNotFoundError("pass --tfm with the directory containing cmsy10.tfm")
    lines = ["namespace bloodtex", "",
             "// Generated by tests/generate_math_metrics.py from AMSFonts AFM and TFM measurements.",
             "// Native Type 1 codes 0 to 127. Lengths are in thousandths of an em.", ""]
    faces = {}
    for name, style, directory, sizes, stem in FAMILIES:
        for size in sizes:
            face = f"{name}{size}"
            id_ = style if size == 10 else f"FACE_{face.upper()}"
            access = "pub" if size == 10 else "priv"
            path = root.parent / directory / (face + ".afm")
            lines.append(f"{access} const {id_}: u64 = CM_TEXT_FACE_COUNT + {len(faces)}")
            file = ("" if directory == "cm" else "../" + directory + "/") + face + ".pfb"
            faces[face] = (id_, style, file, *read(path, stem))
    lines += [f"pub const CM_FACE_COUNT: u64 = CM_TEXT_FACE_COUNT + {len(faces)}", ""]
    for name, data in slot_maps().items():
        lines.extend(array(name.upper() + "_UNICODE", "u32", data))
    for name, (_, _, _, _, widths, _) in faces.items():
        lines.extend(array(name.upper() + "_ADVANCES", "u16", widths))
    for name in ("cmmi10", "cmsy10", "cmex10", "msbm10", "eufm10", "msam10", "cmmib10", "cmbsy10"):
        glyphs = faces[name][-1]
        data = [glyphs.get(i, (0, 0, 0, 0, 0)) for i in range(128)]
        if name.startswith("cm"):
            dims, _ = tex_metrics(tfm / (name + ".tfm"))
            lines.extend(array(name.upper() + "_ITALIC", "u16", [d[2] for d in dims]))
        else:
            dims = [(max(0, record[4]), max(0, -record[2])) for record in data]
        lines.extend(array(name.upper() + "_HEIGHT", "u16", [d[0] for d in dims]))
        lines.extend(array(name.upper() + "_DEPTH", "u16", [d[1] for d in dims]))
    for size in (5, 6, 7, 8, 9, 10):
        _, params = tex_metrics(tfm / f"cmsy{size}.tfm")
        lines.extend(array(f"CMSY{size}_DIMEN", "u16", params))
    for size in (5, 6, 7, 8, 9, 10, 12, 17):
        _, widths, _ = read(root / f"cmr{size}.afm", 69)
        lines.extend(array(f"CMR{size}_GREEK", "u16", widths[:11]))
    lines.append("pub fn cm_math_face(style: u64, size: u64) -> u64 {")
    for name, style, _, sizes, _ in FAMILIES:
        if len(sizes) == 1:
            continue
        lines.append(f"    if style == {style} {{")
        for i, size in enumerate(sizes):
            id_ = faces[f"{name}{size}"][0]
            if i + 1 < len(sizes):
                lines.append(f"        if size < {sizes[i + 1]} {{ return {id_} }}")
            else:
                lines.append(f"        return {id_}")
        lines.append("    }")
    lines += ["    style", "}", "", "pub fn cm_math_style(face: u64) -> u64 {"]
    for id_, style, *_ in faces.values():
        if id_ != style:
            lines.append(f"    if face == {id_} {{ return {style} }}")
    lines += ["    face", "}", "", "pub fn cm_math_face_info(face: u64) -> (str, str, str) {"]
    for name, (id_, _, file, desc, *_) in faces.items():
        lines += [f"    if face == {id_} {{", f'        return ("/{name.upper()}", "{file}", "{desc}")', "    }"]
    lines += ['    ("", "", "")', "}", "", "pub fn cm_math_unicode(face: u64, code: u64) -> u64 {",
              "    if code >= 128 { return 0 }", "    let style = cm_math_style(face)"]
    for name, style, *_ in FAMILIES:
        key = {"cmmib": "cmmi", "cmbsy": "cmsy"}.get(name, name).upper()
        lines.append(f"    if style == {style} {{ return {key}_UNICODE[code].to_u64() }}")
    lines += ["    CMR_UNICODE[code].to_u64()", "}", "",
              "pub fn cm_math_advance(face: u64, code: u64) -> u64 {",
              "    if code >= 128 { return 0 }"]
    for name, (id_, *_) in faces.items():
        lines.append(f"    if face == {id_} {{ return {name.upper()}_ADVANCES[code].to_u64() }}")
    lines += ["    if code > 10 { return 0 }"]
    for size in (5, 6, 7, 8, 9, 12, 17):
        lines.append(f"    if face == cm_face(FONT_BODY, {size}) {{ return CMR{size}_GREEK[code].to_u64() }}")
    lines += ["    CMR10_GREEK[code].to_u64()", "}", "",
              "pub fn cm_math_extents(face: u64, code: u64) -> (u64, u64) {",
              "    if code >= 128 { return (0, 0) }", "    let style = cm_math_style(face)"]
    for name, style, *_ in FAMILIES:
        key = name.upper() + "10"
        lines.append(f"    if style == {style} {{ return ({key}_HEIGHT[code].to_u64(), {key}_DEPTH[code].to_u64()) }}")
    lines += ["    (683, 0)", "}", ""]
    lines += ["pub fn cm_math_italic(face: u64, code: u64) -> u64 {",
              "    if code >= 128 { return 0 }", "    let style = cm_math_style(face)"]
    for name, style, directory, *_ in FAMILIES:
        if directory == "cm":
            lines.append(f"    if style == {style} {{ return {name.upper()}10_ITALIC[code].to_u64() }}")
    lines += ["    0", "}", "",
              "// The public fontdimen indices are one-based, as in TeX.",
              "pub fn cm_math_dimen(size: u64, index: u64) -> u64 {",
              "    if index == 0 || index > 22 { return 0 }", "    let i = index - 1"]
    for size in (5, 6, 7, 8, 9):
        lines.append(f"    if size <= {size} {{ return (CMSY{size}_DIMEN[i].to_u64() * size + 5) / 10 }}")
    lines += ["    (CMSY10_DIMEN[i].to_u64() * size + 5) / 10", "}", ""]
    return "\n".join(lines)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("afm", type=Path)
    parser.add_argument("--tfm", type=Path)
    parser.add_argument("--output", type=Path, default=ROOT / "mathmetrics.blood")
    opts = parser.parse_args()
    opts.output.write_text(generate(opts.afm, opts.tfm), encoding="utf-8", newline="\n")

