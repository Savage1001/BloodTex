"""Compare image scale, crop, rotation and option ordering with real TeX engines."""

import argparse
from io import BytesIO
from pathlib import Path
import tempfile

from PIL import Image, ImageDraw
import pymupdf as pdf

from tex_oracle import DEFAULT_EXE, compile_tex


SIZES = [("tile.png", None), ("dense.png", 144), ("photo.jpg", 150),
         ("wide.png", 96), ("small.jpg", 72)]
OPTIONS = [
    "scale=.5", "angle=90", "width=90bp,angle=90", "angle=90,width=90bp",
    "width=120bp,angle=45", "angle=-30,width=128bp",
    "viewport=20 10 150 90,clip", "trim=10bp 20bp 30bp 0bp,clip,width=7cm",
    "trim={20 5 20 15},width=140bp", "width=80bp,height=120bp,keepaspectratio",
    "width=80bp,height=120bp,angle=90", "angle=90,width=80bp,height=120bp",
    "angle=180,origin=c,scale=0.8", "angle=270,origin=c,width=108bp",
    # A scale factor composes with other factors. Explicit bounds size the
    # current TeX box, even if a scale key came later in the same group.
    "scale=.125", "scale=.333333", "scale=1.23456", "scale=.75,scale=.5",
    "scale=.7,width=72bp", "width=72bp,scale=.7", "width=120bp,scale=.7,height=63bp",
    "height=63bp,scale=.7,width=125bp", "width=90bp,width=135bp", "scale=0.001",
    "width=3bp", "height=1bp", "width=1.25in,height=1.25in,keepaspectratio=false",
    # Successive rotations use the outer bounding box, including empty
    # corners. Height is measured above the baseline, totalheight includes depth.
    "angle=30,angle=60", "angle=45,width=60bp,angle=45", "scale=.125,angle=30",
    "width=80bp,angle=45,scale=.7111", "angle=13.3333,width=100bp",
    "angle=90,totalheight=144bp", "origin=c,angle=45,height=120bp",
    "origin=br,angle=270,totalheight=110bp", "angle=90,height=80bp",
    "angle=90,origin=c,height=80bp", "height=90bp,angle=30,width=90bp",
    "angle=45,scale=-.6", "angle=90,scale=.375", "angle=33,origin=tr,scale=.9",
    "angle=20,scale=.5,angle=45", "origin=tc,angle=90,totalheight=72bp",
    "angle=-7.5,width=101bp,angle=22.5,scale=.85", "angle=180,angle=180",
    "angle=90,angle=90,angle=90,angle=90", "width=1.33333in,angle=-90",
    # Relative dimensions and expressions exercise the active page registers.
    r"width=.333333333\linewidth", r"angle=-15,width=.5\linewidth",
    r"width=.321\textwidth", r"width=0.2\columnwidth", r"height=.1\textheight",
    r"width=.2\hsize", r"height=.1\paperheight", r"width=.456789\columnwidth",
    r"width=\dimexpr\linewidth-2cm\relax", r"width=\dimexpr(\linewidth-8pt)/2\relax",
    r"height=\dimexpr\textheight/7\relax", "width=11em", "width=15ex",
    "width=10pc", "width=62.5mm", "height=63.21pt", "width=4.25cm,angle=-22.5",
    # Paint outside the viewport only when clipping is disabled.
    "bb=0 0 135 120,clip", "bb=10 10 90 90,clip,width=80bp",
    "trim=-15 -5 -20 -10,clip,scale=.85", "viewport=10 10 140 110,clip,scale=.625",
    "clip=true,trim=12.5bp 5 0 0,angle=90", "viewport=10 20 130 100,clip=false",
    "trim=8.5bp 16.5bp 4.25bp 0bp,angle=45,width=96bp,clip",
    "trim=0.125in 0.25cm 0.5pt 11bp,clip,scale=.5",
    "viewport=0 0 100 100,angle=60,origin=c,height=72bp,clip",
]

# The pdfTeX driver rejects the legacy natural-size keys. A standalone
# negative scale also places the image one image width farther right in
# pdfTeX, whose horizontal placement BloodTex follows.
ENGINE_OPTIONS = {
    "pdflatex": ["scale=-.5"],
    "xelatex": [
        "natwidth=200bp,natheight=180bp", "bbllx=10,bblly=10,bburx=160,bbury=100,clip",
        "natwidth=110bp,natheight=70bp,width=55bp",
        "natwidth=200bp,natheight=140bp,trim=10 0 0 10,clip,width=60bp",
    ],
}


# Exercise wrappers independently of includegraphics options. A missing
# image, a text placeholder or a flattened rotation must all fail here.
WRAPPERS = [
    r'\resizebox{96bp}{!}{IMAGE}',
    r'\resizebox{!}{60bp}{IMAGE}',
    r'\resizebox{1in}{.75in}{IMAGE}',
    r'\resizebox{.375\linewidth}{!}{IMAGE}',
    r'\scalebox{.375}{IMAGE}',
    r'\scalebox{.65}[.32]{IMAGE}',
    r'\scalebox{-1}[1]{IMAGE}',
    r'\scalebox{1}[-.5]{IMAGE}',
    r'\reflectbox{IMAGE}',
    r'\rotatebox{35}{IMAGE}',
    r'\rotatebox{-90}{IMAGE}',
    r'\rotatebox[origin=c]{-90}{IMAGE}',
    r'\rotatebox[origin=tr]{33.3}{IMAGE}',
    r'\rotatebox[origin=bl]{90}{\resizebox{130bp}{!}{IMAGE}}',
    r'\resizebox{60bp}{!}{\rotatebox{-30}{IMAGE}}',
    r'\resizebox*{!}{110bp}{\rotatebox[origin=c]{-30}{IMAGE}}',
    r'\resizebox{!}{110bp}{\rotatebox[origin=c]{-30}{IMAGE}}',
    r'\scalebox{.7}{\rotatebox[origin=rb]{90}{IMAGE}}',
    r'\rotatebox{45}{\reflectbox{\rotatebox{45}{IMAGE}}}',
    r'\resizebox{.3\textwidth}{!}{\includegraphics[angle=17,width=60bp,trim=20 30 0 10,clip]{tile.png}}',
    r'\rotatebox[units=6.283185,origin=c]{1.570796}{IMAGE}',
    r'\rotatebox[units=4]{1}{IMAGE}',
    r'\scalebox{.3}[.7]{\rotatebox[origin=c]{30}{IMAGE}}',
    r'\resizebox{175bp}{!}{\includegraphics[viewport=10 0 100 100,clip,angle=90]{tile.png}}',
]


def examples(compiler=None):
    image = Image.new("RGB", (180, 120), (20, 80, 120))
    ink = ImageDraw.Draw(image)
    ink.rectangle((20, 10, 70, 35), fill=(245, 90, 30))
    ink.rectangle((145, 75, 170, 112), fill=(50, 180, 120))
    files = {}
    for name, dpi in SIZES:
        stream = BytesIO()
        image.save(stream, "PNG" if name.endswith(".png") else "JPEG",
                   **({"dpi": (dpi, dpi)} if dpi else {}))
        files[name] = stream.getvalue()
    cases = [(name, "") for name in files] + [("tile.png", opts) for opts in OPTIONS + ENGINE_OPTIONS.get(compiler, [])]
    text = "\\newpage\n".join(rf"\noindent\includegraphics[{opts}]{{{name}}}" for name, opts in cases)
    for wrapper in WRAPPERS:
        content = wrapper.replace("IMAGE", r"\includegraphics{tile.png}")
        text += "\\newpage\n\\noindent" + content
        cases.append(("tile.png", content))
    source = (r"\documentclass{article}\usepackage{graphicx}\pagestyle{empty}\begin{document}"
              + text + r"\end{document}")
    return source, files, cases


def visible_bounds(page):
    # The image continues outside the clip rectangle. Measure painted pixels
    # separately from the full image matrix to catch ignored W operators.
    raster = page.get_pixmap(matrix=pdf.Matrix(2, 2), alpha=True)
    image = Image.frombytes("RGBA", (raster.width, raster.height), raster.samples)
    return [n / 2 for n in image.getchannel("A").getbbox()]


def verify(engine, root, references):
    for compiler in references:
        source, files, cases = examples(compiler)
        target = compile_tex(engine, root / ("actual-" + compiler), source, files=files)
        oracle = compile_tex(compiler, root / compiler, source, reference=True, files=files)
        with pdf.open(target) as doc, pdf.open(oracle) as ref:
            assert len(doc) == len(ref) == len(cases)
            worst = 0
            for actual, expected, case in zip(doc, ref, cases):
                info, = actual.get_image_info()
                reference, = expected.get_image_info()
                a, b = info["transform"], reference["transform"]
                err = max(abs(x - y) for x, y in zip(a[:4], b[:4]))
                assert err <= 0.1, (case, "matrix", a, b)
                worst = max(worst, err)
                assert max(abs(x - y) for x, y in zip(a[4:], b[4:])) < .8, (case, "origin", a, b)
                if any(key in case[1] for key in ("trim", "viewport", "clip", "bb=")):
                    left, right = visible_bounds(actual), visible_bounds(expected)
                    assert max(abs(x - y) for x, y in zip(left, right)) < 1, (case, left, right)
            print(f"Matched {len(cases)} {compiler} image transforms, maximum axis error {worst:.3f} bp")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bloodtex", type=Path, default=DEFAULT_EXE)
    parser.add_argument("--reference", choices=["pdflatex", "xelatex"], action="append")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="bloodtex transform ") as tmp:
        verify(args.bloodtex.resolve(strict=True), Path(tmp), args.reference or ["pdflatex", "xelatex"])

