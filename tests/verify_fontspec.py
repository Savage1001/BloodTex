"""Exercise fontspec family resolution, subset permissions, style grouping and widths."""

import argparse
from io import BytesIO
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from unittest.mock import patch

from fontTools.feaLib.builder import addOpenTypeFeaturesFromString
from fontTools.fontBuilder import FontBuilder
from fontTools.pens.ttGlyphPen import TTGlyphPen
from fontTools.ttLib import TTFont, newTable
from fontTools.ttLib.tables._k_e_r_n import KernTable_format_0
import pymupdf as pdf

from tex_oracle import DEFAULT_EXE, compile_tex
from verify_fonts import verify as verify_fonts


def face(family, style, width, rights=0, *, lower=600, upper=600, metrics=None, psname=None,
         extra=()):
    """A tiny redistributable test font with a known advance and quadratic outlines."""
    builder = FontBuilder(1000, isTTF=True)
    cmap = {i: f"u{i:04X}" for i in range(32, 127)}
    for cp in extra:
        cmap[cp] = f"u{cp:04X}"
    names = [".notdef", *cmap.values()]
    builder.setupGlyphOrder(names)
    builder.setupCharacterMap(cmap)
    glyphs = {}
    for name in names:
        pen = TTGlyphPen(None)
        if name not in (".notdef", cmap[32]):
            pen.moveTo((40, 0))
            top = lower if name == cmap[ord("x")] else upper
            pen.lineTo((40, top))
            pen.lineTo((width - 40, top))
            pen.lineTo((width - 40, 0))
            pen.closePath()
        glyphs[name] = pen.glyph()
    builder.setupGlyf(glyphs)
    builder.setupHorizontalMetrics({name: (width, 40) for name in names})
    builder.setupHorizontalHeader(ascent=820, descent=-180)
    postscript = psname or (family + "-" + style).replace(" ", "")
    builder.setupNameTable(dict(familyName=family, styleName=style,
                                fullName=family + " " + style, psName=postscript,
                                uniqueFontIdentifier=postscript + "1"))
    flag = int("Bold" in style) + 2 * int("Italic" in style)
    builder.font["head"].macStyle = flag
    selection = [0x40, 0x20, 1, 0x21][flag]
    builder.setupOS2(sTypoAscender=820, sTypoDescender=-180, usWinAscent=820,
                     usWinDescent=180, fsType=rights, fsSelection=selection)
    if metrics:
        builder.font["OS/2"].sxHeight, builder.font["OS/2"].sCapHeight = metrics
    builder.setupPost()
    builder.setupMaxp()
    target = BytesIO()
    builder.save(target)
    return target.getvalue()


def article(setup, body):
    return (r"\documentclass[12pt]{article}" + "\n" + r"\usepackage{fontspec}" + "\n"
            + setup + "\n" + r"\pagestyle{empty}\begin{document}" + "\n"
            + body + "\n" + r"\end{document}" + "\n")


def inspect(path):
    assert verify_fonts(path)[2] == 0, path
    with pdf.open(path) as doc:
        assert len(doc) == 1, path
        info = doc[0].get_text("dict")
        spans = [(s["text"].strip(), s["font"], s["size"])
                 for b in info["blocks"] for line in b["lines"] for s in line["spans"]
                 if s["text"].strip()]
        return spans, doc[0].get_text("words")


def local_cases(binary, root):
    files = {f"faces/test-{key}.ttf": face("BT Sample", key, width)
             for key, width in [("Regular", 500), ("Bold", 600), ("Italic", 700), ("BoldItalic", 800)]}
    files["faces/other.ttf"] = face("Alternate", "Regular", 900)
    files["faces/private.ttf"] = face("Restricted", "Regular", 500, 2)
    original = dict(files)
    setup = r"""\defaultfontfeatures{Path=faces/}
\setmainfont[Extension=.ttf,UprightFont=*-Regular,BoldFont=*-Bold]{test}[ItalicFont=*-Italic,BoldItalicFont=*-BoldItalic]
\setsansfont{other.ttf}
\setmonofont{BT Sample}
\newfontfamily{\sample}[Scale=1.25]{other.ttf}
\newfontface\accentface{test-Italic.ttf}"""
    body = r"""\noindent Alpha\par
\noindent \textbf{Bravo}\par
\noindent \textit{India}\par
\noindent \textbf{\textit{Delta}}\par
\noindent \textsf{Sigma}\par
\noindent \texttt{\textit{Omega}}\par
\noindent {\sample Gamma}\par
\noindent {\accentface Kappa}\par
\noindent {\fontspec{other.ttf} Theta}\par
\noindent After\par"""
    folder = root / "local project"
    path = compile_tex(binary, folder, article(setup, body), files=files, args=("-recorder",))
    spans, words = inspect(path)
    assert [w[4] for w in words] == "Alpha Bravo India Delta Sigma Omega Gamma Kappa Theta After".split()
    assert len(spans) == len(words)
    styles = ["Regular", "Bold", "Italic", "BoldItalic", "Regular", "Italic",
              "Regular", "Italic", "Regular", "Regular"]
    widths = [500, 600, 700, 800, 900, 700, 900, 700, 900, 500]
    for i, (word, span, style, width) in enumerate(zip(words, spans, styles, widths)):
        family = "Alternate" if i in (4, 6, 8) else "BTSample"
        assert span[1] == family + "-" + style, (i, span)
        wanted = 12 * 72 / 72.27 * (1.25 if i == 6 else 1.)
        assert abs(span[2] - wanted) < .02, span
        assert abs(word[2] - word[0] - wanted * width * 5 / 1000) < .06, (span, word)
    recorder = path.with_suffix(".fls").read_text(encoding="utf-8").replace("\\", "/")
    for name, contents in original.items():
        assert (folder / name).read_bytes() == contents
        if "private" not in name:
            assert recorder.count(f"INPUT {name}\n") == 1, recorder
    for i, (request, expected) in enumerate([
            (r"\setmainfont[Path=faces/]{private.ttf}", "cannot embed"),
            (r"\setmainfont[Path=faces/]{missing.ttf}", "cannot find"),
            (r"\setmainfont[Path=../]{bad.ttf}", "relative to the project"),
            (r"\setmainfont[Path=faces/,Scale=0]{other.ttf}", "invalid font scale"),
            (r"\setmainfont[Path=faces/,Scale=not-a-number]{other.ttf}", "invalid font scale"),
            (r"\setmainfont[Path=faces/,BoldFont=missing.ttf]{other.ttf}", "BoldFont")]):
        name = f"invalid{i}"
        (folder / f"{name}.tex").write_text(article(request, "Hello"), encoding="utf-8")
        result = subprocess.run([binary, f"{name}.tex"], capture_output=True, cwd=folder, timeout=20)
        diagnostic = (result.stderr + result.stdout).decode("utf-8", errors="replace")
        assert result.returncode and f"{name}.tex:3:1: error: fontspec:" in diagnostic, diagnostic
        assert expected in diagnostic and not (folder / f"{name}.pdf").exists(), diagnostic
    print("Verified 10 font selections, advances, source paths and six source-located errors")


def kerning_font(mode):
    """Generate independent horizontal kerning cases without system fonts."""
    font = TTFont(BytesIO(face("Pair " + mode, "Regular", 600)))
    table = font["kern"] = newTable("kern")
    table.version = 0
    subtable = KernTable_format_0()
    subtable.version = 0
    subtable.coverage = 1
    subtable.kernTable = {("u0041", "u0056"): -60, ("u0056", "u0041"): 40}
    table.kernTables = [subtable]
    if mode != "legacy":
        # Deliberately conflict with the legacy and unrelated GPOS values.
        # The first pair rule must precede the class-based fallback.
        addOpenTypeFeaturesFromString(font, """
            languagesystem DFLT dflt;
            languagesystem latn dflt;
            @Left = [u0041 u0059];
            @Right = [u0056 u0057];
            lookup Primary useExtension {
                pos u0041 u0056 -110;
                pos u0054 u006F -90;
            } Primary;
            lookup ClassPairs {
                pos @Left @Right -45;
            } ClassPairs;
            feature kern {
                lookup Primary;
                lookup ClassPairs;
            } kern;
            feature dist { pos u0056 u0041 -120; } dist;
        """)
    if mode == "gpos":
        del font["kern"]
    target = BytesIO()
    font.save(target)
    return target.getvalue()


def glyphs(page):
    return [(c["c"], c["origin"][0], c["origin"][1], span["font"].split("+")[-1],
             span["size"], span["color"])
            for block in page.get_text("rawdict", flags=0)["blocks"]
            for line in block.get("lines", []) for span in line["spans"]
            for c in span["chars"] if not c["c"].isspace()]


def pair_positions(binary, root):
    for mode in ("legacy", "gpos", "both"):
        source = article(r"\setmainfont{local.ttf}", r"""
\noindent AVAYWTo\par
\noindent {\addfontfeatures{Kerning=Off}AVAYWTo}\par
\noindent {\addfontfeatures{RawFeature=-kern}AVAYWTo}\par
\noindent {\addfontfeature{Kerning=Off}\addfontfeatures{Kerning=On}AVAYWTo}\par
\noindent AVAYWTo\par""")
        path = compile_tex(binary, root / mode, source, files={"local.ttf": kerning_font(mode)})
        assert verify_fonts(path)[2] == 0
        with pdf.open(path) as doc:
            items = glyphs(doc[0])
            assert sum(f[2] == 'Type0' for f in doc[0].get_fonts()) == 1
        assert "".join(ch[0] for ch in items) == "AVAYWTo" * 5
        for i in range(5):
            row = items[7 * i:7 * (i + 1)]
            expected = [540, 640, 600, 600, 600, 600] if mode == "legacy" else [445, 600, 600, 555, 600, 510]
            if i in (1, 2):
                expected = [600] * 6
            for a, b, amount in zip(row, row[1:], expected):
                diff = b[1] - a[1] - amount * a[4] / 1000
                assert abs(diff) < .015, (mode, i, a, b, amount, diff)
    print("Verified class, extension and legacy pairs, lookup precedence and scoped kerning")


def local_features(binary, root):
    files = {
        "regular.ttf": face("Scoped", "Regular", 500),
        "bold.ttf": face("Scoped", "Bold", 650),
    }
    setup = r"""\setmainfont[BoldFont=bold.ttf]{regular.ttf}
\newfontface\Single{regular.ttf}
\newfontfamily\Family[BoldFont=bold.ttf]{regular.ttf}"""
    source = article(setup, r"""
\noindent A{\addfontfeatures{Scale=1.5,Color=1248EE,LetterSpace=10}BC{\addfontfeature{ScaleAgain=.5}DE}FG}H\par
\noindent {\Single J\textbf{K}\textit{L}}{\Family M\textbf{N}}O\par
\noindent P Q{\fontspec[WordSpace=2]{regular.ttf}R S}T U\par""")
    where = root / "scoped"
    path = compile_tex(binary, where, source, files=files)
    assert verify_fonts(path)[2] == 0
    with pdf.open(path) as doc:
        chars = glyphs(doc[0])
        assert sum(f[2] == "Type0" for f in doc[0].get_fonts()) == 2
    assert "".join(c[0] for c in chars) == "ABCDEFGHJKLMNOPQRSTU", chars
    data = {c[0]: c[1:] for c in chars}
    for c, (x, y, family, size, color) in data.items():
        assert family == ("Scoped-Bold" if c == "N" else "Scoped-Regular"), (c, family)
        factor = .75 if c in "DE" else 1.5 if c in "BCFG" else 1.
        assert abs(size - factor * 12 * 72 / 72.27) < .001, (c, size)
        assert color == (0x1248EE if c in "BCDEFG" else 0), (c, color)
    for a, b, factor in (("B", "C", .6), ("D", "E", .6), ("F", "G", .6),
                         ("P", "Q", 1.), ("R", "S", 1.5), ("T", "U", 1.)):
        assert abs(data[b][0] - data[a][0] - data[a][3] * factor) < .025, (a, b, data)
    bad = article(setup, r"Before \addfontfeatures{WordSpace=2} After.")
    (where / "invalid.tex").write_text(bad, encoding="utf-8")
    result = subprocess.run([binary, "invalid.tex"], cwd=where, timeout=20, capture_output=True)
    log = (result.stdout + result.stderr).decode("utf-8", errors="replace")
    assert result.returncode and "invalid.tex:7:8: error: fontspec: WordSpace" in log, log
    assert not (where / "invalid.pdf").exists()
    print("Verified nested scale, letter and word spacing, color, face reuse and WordSpace diagnostic")


def partial_coverage(binary, root):
    """Adjacent supported text keeps its face even when a fallback is required."""
    folder = root / "coverage"
    files = {
        "main.ttf": face("Main", "Regular", 500, extra=[ord("é")]),
        "fallback.ttf": face("Backup", "Regular", 500, extra=[ord("é"), ord("Ω"), 0x301]),
    }
    source = article(r"\setmainfont{main.ttf}", r"""
\noindent AVéΩAVA\par
\noindent {\addfontfeatures{Scale=1.25,Color=103090}TéΩÁV}\par""")
    with patch.dict(os.environ, BLOODTEX_UNICODE_FONT=str((folder / "fallback.ttf").resolve())):
        path = compile_tex(binary, folder, source, files=files)
    assert verify_fonts(path)[2] == 0
    with pdf.open(path) as doc:
        items = glyphs(doc[0])
    assert "".join(c[0] for c in items) == "AVéΩAVATéΩA\u0301V", items
    for i, (c, x, y, family, size, color) in enumerate(items):
        expected = "Backup-Regular" if i in (3, 9, 10, 11) else "Main-Regular"
        assert family == expected, (i, c, family, expected)
        assert abs(size - (12 if i < 7 else 15) * 72 / 72.27) < .001, (c, size)
        assert color == (0 if i < 7 else 0x103090), (c, color)
    print("Checked mixed-font selection and fallback of an entire combining sequence")


def feature_oracle(binary, root, xelatex):
    """Check character positions as well as fonts across nested changes."""
    preamble = r"""\documentclass[12pt,letterpaper]{article}
\usepackage[margin=1in]{geometry}
\usepackage{xcolor,fontspec}
\setmainfont{Times New Roman}
\setsansfont{Arial}
\setmonofont{Consolas}
\newfontface\Solo{Arial}
\newfontfamily\Alt{Calibri}
\newfontfamily\LargeFace[Scale=1.25]{Verdana}
\definecolor{ink}{HTML}{1765BB}
\pagestyle{empty}\setlength{\parindent}{0pt}
\begin{document}
"""
    examples = [
        r"Plain {\Solo Face \textbf{Bold} \textit{Italic} \textbf{\textit{Together}}} Normal.",
        r"Plain {\Alt Face \textbf{Bold} \textit{Italic} \textbf{\textit{Together}}} Normal.",
        r"Plain {\addfontfeatures{Scale=1.3} Big \textbf{Bold} {\addfontfeature{Scale=.75} Small} Rest} Normal.",
        r"Alpha {\LargeFace Local {\addfontfeatures{ScaleAgain=.8} Small} Matched} Omega.",
        r"Alpha {\sffamily Sans {\addfontfeature{Scale=1.5} Large \textit{Sloped}} Back} Omega.",
        r"First {\addfontfeatures{Color=CC2244} Rose \textit{Away} {\addfontfeatures{Color=ink} Ink} Rose} Black.",
        r"First {\fontspec[Color=ink]{Arial} Sky \textbf{Bold} \textit{Away} } Black.",
        r"Alpha {\fontspec[WordSpace=2]{Times New Roman} ABCD WXYZ} Tail.",
        r"Normal {\fontspec[WordSpace={2,1,1}]{Times New Roman} One Two Three} Tail.",
        r"Alpha {\addfontfeatures{Scale=1.25} Serif {\sffamily Sans} Serif {\normalfont Normal} Serif} Omega.",
        r"Hello {\bfseries\addfontfeatures{Scale=1.25} Bold \itshape Both \mdseries Italic} End.",
        r"Alpha {\addfontfeatures{Scale=.88,LetterSpace=6,Color=000077} ABCD} End.",
        r"First {\addfontfeatures{LetterSpace=-2} Tight text} Next.",
        r"{\addfontfeatures{Kerning=Off}AV {\addfontfeatures{Kerning=On}AV} AV} AV.",
        r"{\addfontfeatures{RawFeature=-kern}AV {\addfontfeatures{RawFeature=+kern}AV} AV} AV.",
        r"{\Alt ÅV YA Àv ÁV WÁ Lü Vö Töré ÁÉ ÁC Tü.}",
        r"{\fontspec[LetterSpace=6]{Arial} AV Wa To ÅV Tü.}",
        r"\textit{Af}. Box. \textit{Af\nocorr} Box. {\itshape Af\/} Box.",
        r"J. A. Major. Next? ABC\@. Mr.\ Smith. Dr.\@ Jones.",
        r"{\frenchspacing Alpha. Box? Game! Test. End.} Next. Test.",
        r"{\sffamily \textit{d\textbf{d}} Box. \textit{d }\textup{Box.}}",
        r"{\fontspec[Scale=2.5]{Verdana} ÁyÉg} Normal.",
        r"{\fontspec[Scale=3]{Times New Roman} \textit{dyW}} Normal.",
    ]
    tex = preamble + "\n\\newpage\n".join(examples) + "\n\\end{document}\n"
    actual = compile_tex(binary, root / "feature-positions", tex)
    expected = compile_tex(xelatex, root / "feature-reference", tex, reference=True)
    assert verify_fonts(actual)[2] == 0
    worst = 0.
    count = 0
    with pdf.open(actual) as a, pdf.open(expected) as b:
        assert len(a) == len(b) == len(examples)
        for i, source in enumerate(examples):
            got, target = glyphs(a[i]), glyphs(b[i])
            assert [g[0] for g in got] == [g[0] for g in target], source
            for g, t in zip(got, target):
                assert g[3] == t[3] and g[5] == t[5] and abs(g[4] - t[4]) < .002, (source, g, t)
                error = max(abs(g[1] - t[1]), abs(g[2] - t[2]))
                assert error < .12, (source, g, t)
                worst = max(worst, error)
                count += 1
    print(f"Matched {count} glyphs in {len(examples)} XeLaTeX samples, max position error {worst:.4f} bp")


def scaled_faces(binary, root):
    # Heights are deliberately different from the true outlines in main.
    # The second and third fonts have no recorded heights at all.
    files = {
        "main.ttf": face("Basis", "Regular", 500, metrics=(450, 675)),
        "alt.ttf": face("Other", "Regular", 700, lower=500, upper=720),
        "bold.ttf": face("Other", "Bold", 800, lower=600, upper=750),
    }
    setup = r"""\defaultfontfeatures[\rmfamily,\sffamily]{Scale=.935}
\defaultfontfeatures+[\sffamily]{Scale=MatchLowercase,BoldFont=bold.ttf}
\setmainfont{main.ttf}
\setsansfont{alt.ttf}
\setmonofont[Scale=MatchUppercase]{alt.ttf}
\newfontfamily\combined[Scale=MatchAveragecase]{alt.ttf}
\newfontface\smallface[Scale=.8645]{alt.ttf}"""
    body = r"""\noindent Main\par
\noindent \textsf{Lower}\par
\noindent \textsf{\textbf{Heavy}}\par
\noindent \texttt{Upper}\par
\noindent {\combined Mixed}\par
\noindent {\smallface Local}\par
\noindent {\fontspec[Scale=.9,ScaleAgain=.825]{alt.ttf} Added}\par
\noindent After\par"""
    spans, words = inspect(compile_tex(binary, root / "heights", article(setup, body), files=files))
    assert [word[4] for word in words] == "Main Lower Heavy Upper Mixed Local Added After".split()
    scale = .935
    lower, upper = scale * 450 / 500, scale * 675 / 720
    factors = [scale, lower, scale * 450 / 600, upper, (lower + upper) / 2, .8645, .9 * .825, scale]
    widths = [500, 700, 800, 700, 700, 700, 700, 500]
    assert len(spans) == len(words)
    for span, word, factor, width in zip(spans, words, factors, widths):
        size = 12 * 72 / 72.27 * factor
        assert abs(span[2] - size) < .006, (span, size)
        assert abs(word[2] - word[0] - len(word[4]) * width * size / 1000) < .04, word
    print("Matched eight scaled selections with stored heights and outline fallbacks")


def optional_fonts(binary, root):
    files = {"local face.ttf": face("Available", "Regular", 600),
             "private.ttf": face("Restricted", "Regular", 500, 2),
             "bad.ttf": b"Not a font",
             "fallback.tex": r"""\IfFontExistsTF{private.ttf}{\input{wrong}}{%
\IfFontExistsTF{local face.ttf}{\setmainfont{local face.ttf}}{\input{not-picked}}}"""}
    setup = r"""\IfFontExistsTF{absent.ttf}{\usepackage{nosuchstyle}}{\input{fallback}}"""
    body = r"""\noindent \IfFontExistsTF{bad.ttf}{\input{unselected}}{Fallback}
\IfFontExistsTF{local face.ttf}{Ready}{\BadControl}
\IfFontExistsTF{missing.ttf}{}{Visible}\par
\noindent \verb|\IfFontExistsTF{a}{b}{c}|"""
    path = compile_tex(binary, root / "font probes", article(setup, body), files=files, args=("-recorder",))
    spans, words = inspect(path)
    assert [word[4] for word in words[:3]] == ["Fallback", "Ready", "Visible"], words
    assert spans[0][1] == "Available-Regular", spans
    assert r"\IfFontExistsTF{a}{b}{c}" in "".join(w[4] for w in words), words
    recorder = path.with_suffix(".fls").read_text(encoding="utf8")
    assert "INPUT fallback.tex" in recorder and "INPUT local face.ttf" in recorder, recorder
    assert "unselected" not in recorder and "wrong" not in recorder, recorder
    print("Font availability, nested choices, inactive branches and literal commands passed")


def indexed_faces(binary, root):
    # A large directory takes the parallel scan path. File creation
    # order and worker completion must not affect family resolution.
    files = {f"candidate-{i}.ttf": face(f"Sample {i}", "Regular", 510 + i)
             for i in range(16)}
    files["z.ttf"] = face("Shared", "Regular", 910, psname="SpareFace")
    files["a.ttf"] = face("Shared", "Regular", 520, psname="ChosenFace")
    files["other.ttf"] = face("Accent", "Regular", 610, psname="AlternateFace")
    files["invalid.ttf"] = b"\0" * 30
    setup = r"""\IfFontExistsTF{Shared}{\setmainfont{Shared}}{\Missing}
\IfFontExistsTF{AlternateFace}{\setsansfont{AlternateFace}}{\Missing}
\setmonofont{Sample 11}"""
    body = r"""\noindent Words\par
\noindent \textsf{Label}\par
\noindent \texttt{Glyph}\par
\noindent \IfFontExistsTF{Shared}{Again}{Lost}"""
    directory = root / "directory lookup"
    doc = article(setup, body)
    first = compile_tex(binary, directory, doc, files=files)
    spans, words = inspect(first)
    assert [span[1] for span in spans] == ["ChosenFace", "AlternateFace", "Sample11-Regular", "ChosenFace"], spans
    assert [w[4] for w in words] == ["Words", "Label", "Glyph", "Again"], words
    saved = first.read_bytes()
    assert compile_tex(binary, directory, doc).read_bytes() == saved
    # A subsequent edit observes changes to the project font directory.
    (directory / "a.ttf").unlink()
    spans, _ = inspect(compile_tex(binary, directory, doc))
    assert spans[0][1] == "SpareFace", spans
    print("Parallel family lookup, PostScript names, deterministic ties and edited fonts passed")


def letter_faces(path):
    with pdf.open(path) as doc:
        assert len(doc) == 1
        return [(c["c"], span["font"], span["size"], c["origin"][0])
                for block in doc[0].get_text("rawdict")["blocks"]
                for line in block.get("lines", []) for span in line["spans"]
                for c in span["chars"] if c["c"].isalnum()]


def compare_font_features(binary, root, xelatex):
    body = r"""\noindent Alpha \textbf{Bravo} \textit{Italic}\par
\noindent \textsf{Gamma \textbf{Delta} \textit{India}}\par
\noindent \texttt{Juliet \textbf{Kappa} \textit{Omega}}\par"""
    cases = [
        r"""\setmainfont{Times New Roman}
\setsansfont[Scale=MatchUppercase]{Arial}
\setmonofont[Scale=MatchLowercase]{Consolas}""",
        r"""\setmainfont[Scale=.935]{Times New Roman}
\setsansfont[Scale=MatchLowercase]{Georgia}
\setmonofont[Scale=.8645]{Consolas}""",
        r"""\defaultfontfeatures{Scale=1.2}
\defaultfontfeatures[\sffamily]{Scale=.975}
\defaultfontfeatures[Consolas]{Scale=1.355}
\setmainfont{Georgia}\setsansfont{Arial}\setmonofont{Consolas}""",
        r"""\defaultfontfeatures[\rmfamily,\sffamily]{Scale=1.015}
\defaultfontfeatures+[\sffamily]{Scale=.975}
\setmainfont{Georgia}\setsansfont{Arial}\setmonofont{Consolas}""",
        r"""\setmainfont[Scale=MatchUppercase]{Arial}
\setsansfont[Scale=MatchAveragecase]{Georgia}
\setmonofont[Scale=MatchLowercase]{Consolas}""",
        r"""\setmainfont[UprightFeatures={Scale=1.1},BoldFeatures={Scale=1.175},ItalicFeatures={Scale=.9}]{Georgia}
\setsansfont[Scale=MatchLowercase]{Calibri}
\setmonofont[Scale=MatchUppercase]{Calibri}""",
        r"""\setmainfont{Arial}
\setsansfont[Scale=MatchLowercase,ScaleAgain=.9]{Georgia}
\setmonofont[Scale=.93,ScaleAgain=.85]{Consolas}""",
        r"""\defaultfontfeatures[Georgia]{Scale=.9}
\defaultfontfeatures[Georgia/B]{Scale=.75}
\setmainfont[Scale=1.3]{Georgia}
\setsansfont[Scale=1.05,ItalicFont=Georgia]{Arial}
\setmonofont{Consolas}""",
    ]
    worst = 0.
    for i, features in enumerate(cases):
        folder = root / f"font-options-{i}"
        source = article(features, body)
        got = letter_faces(compile_tex(binary, folder / "actual", source))
        ref = letter_faces(compile_tex(xelatex, folder / "expected", source, reference=True))
        assert got and len(got) == len(ref), (i, got, ref)
        for actual, expected in zip(got, ref):
            assert actual[:2] == expected[:2], (i, actual, expected)
            error = abs(actual[2] - expected[2])
            worst = max(worst, error)
            assert error < .01 and abs(actual[3] - expected[3]) < 1.5, (i, actual, expected)
    print(f"Matched {len(cases)} XeLaTeX feature samples, maximum type size error {worst:.4f} bp")


def compare_installed(binary, root, xelatex):
    setup = r"""\setmainfont{Arial}
\setsansfont{Georgia}
\setmonofont{Consolas}"""
    body = r"""\noindent Alpha \textbf{Heavy} \textit{Sloped} \textbf{\textit{Both}} – café.\par
\noindent\textsf{Bravo \textbf{BoldSans} \textit{SansItalic} \textbf{\textit{SansBoth}}}\par
\noindent\texttt{Charlie \textbf{Strong} \textit{MonoItalic} \textbf{\textit{MonoBoth}}}\par"""
    cases = [article(setup, body)]
    for family in ("Calibri", "Trebuchet MS", "Cambria"):
        cases.append(article(r"\setmainfont{" + family + "}", body.splitlines()[0].replace("café", "cafe")))
    cases.append(article(r"""\setmainfont{Arial}
\newfontfamily\titleface{Georgia}
\newfontfamily{\word}[Scale=1.25]{Consolas}""", r"""
\noindent Start {\titleface Accent \textbf{weight} {\word Focus} Normal} After.\par
\noindent {\fontspec{Calibri} Local {\fontspec[Scale=1.20]{Verdana} Big} Second} Rest.\par
\noindent {\titleface \textnormal{Normalface} \textit{Ending}}."""))
    worst = 0.
    for i, tex in enumerate(cases):
        folder = root / f"installed-{i}"
        actual, words = inspect(compile_tex(binary, folder / "actual", tex))
        expected = compile_tex(xelatex, folder / "expected", tex, reference=True)
        with pdf.open(expected) as doc:
            target = doc[0].get_text("words")
            fonts = {f[3].split("+")[-1] for f in doc[0].get_fonts()}
        assert {s[1] for s in actual} <= fonts, (actual, fonts)
        assert [w[4] for w in target] == [w[4] for w in words], (words, target)
        for a, b in zip(target, words):
            worst = max(worst, abs(a[0] - b[0]))
            assert abs(a[0] - b[0]) < 1.25, (a, b)
    print(f"Matched {len(cases)} XeLaTeX font samples, largest horizontal word difference {worst:.2f} bp")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bloodtex", type=Path, default=DEFAULT_EXE)
    parser.add_argument("--installed", action="store_true", help="use XeLaTeX and installed Windows fonts")
    parser.add_argument("--xelatex", default=shutil.which("xelatex"))
    args = parser.parse_args()
    engine = args.bloodtex.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="bloodtex fontspec ") as tmp:
        local_cases(engine, Path(tmp))
        pair_positions(engine, Path(tmp))
        local_features(engine, Path(tmp))
        partial_coverage(engine, Path(tmp))
        scaled_faces(engine, Path(tmp))
        optional_fonts(engine, Path(tmp))
        indexed_faces(engine, Path(tmp))
        if args.installed:
            compare_installed(engine, Path(tmp), args.xelatex)
            compare_font_features(engine, Path(tmp), args.xelatex)
            feature_oracle(engine, Path(tmp), args.xelatex)

