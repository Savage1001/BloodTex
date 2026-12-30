"""Exercise vector PDF imports, including object streams and inherited page boxes."""

import argparse
from pathlib import Path
import re
import subprocess
import tempfile

from PIL import Image, ImageChops, ImageStat
import pymupdf as pdf

from tex_oracle import DEFAULT_EXE, compile_tex


def sample():
    """Distinct page corners expose mirroring and incorrect rotation origins."""
    with pdf.open() as source, pdf.open() as nested:
        p = nested.new_page(width=90, height=28)
        p.insert_text((6, 21), "Vector chart", fontsize=12)
        p.draw_line((6, 24), (83, 24), color=(0.1, 0.8, 0.34), width=2)
        icon = pdf.Pixmap(pdf.csRGB, pdf.IRect(0, 0, 20, 32), False)
        icon.set_rect(icon.irect, (208, 168, 60))
        for i in range(4):
            page = source.new_page(width=244, height=154)
            page.draw_rect((0, 0, 244, 154), color=None, fill=(0.91, 0.93, 0.94))
            page.draw_rect((32, 24, 87, 49), color=None, fill=(0.8, 0.16, 0.28))
            page.draw_circle((168, 62), 29, fill=(0.1, 0.34, 0.8), fill_opacity=0.64)
            page.show_pdf_page(pdf.Rect(42, 50, 132, 78), nested, 0)
            page.insert_image((177, 84, 197, 116), pixmap=icon)
            page.insert_text((51, 105), f"Corner {i + 1}", fontsize=15)
            page.insert_link({"kind": pdf.LINK_URI, "from": pdf.Rect(28, 18, 104, 70),
                              "uri": "https://example.org/page-action"})
            page.set_cropbox(pdf.Rect(20, 16, 220, 136))
            page.set_trimbox(pdf.Rect(28, 20, 208, 128))
            page.set_rotation(i * 90)
        # Make the first page rely on its parent for resources and dimensions.
        first = source[0].xref
        parent = int(source.xref_get_key(first, "Parent")[1].split()[0])
        for key in ("Resources", "MediaBox", "CropBox"):
            value = source.xref_get_key(first, key)[1]
            source.xref_set_key(parent, key, value)
            source.xref_set_key(first, key, "null")
        return source.tobytes(garbage=4, deflate=True, use_objstms=1)


def render(page, clip):
    image = page.get_pixmap(matrix=pdf.Matrix(2, 2), clip=clip, alpha=False, annots=False)
    return Image.frombytes("RGB", (image.width, image.height), image.samples)


def placements(page):
    for match in re.finditer(rb"q\s+([\d.]+) 0 0 ([\d.]+) ([\d.]+) ([\d.]+) cm\s+/Im\d+ Do",
                             page.read_contents()):
        w, h, x, y = map(float, match.groups())
        top = page.rect.height - y - h
        yield pdf.Rect(x, top, x + w, top + h)


def compare_page(source, result):
    expected = render(source, source.rect)
    area, = placements(result)
    assert abs(area.width - source.rect.width) < 0.05, (area, source.rect)
    assert abs(area.height - source.rect.height) < 0.05, (area, source.rect)
    actual = render(result, area)
    assert actual.size == expected.size, (actual.size, expected.size)
    difference = max(ImageStat.Stat(ImageChops.difference(actual, expected)).mean)
    assert difference < 0.25, f"Mean channel error {difference:.3f}"
    assert result.get_links() == []
    assert "Vector chart" in result.get_text()
    assert len(result.get_images(full=True)) == 1
    return difference


def check(path, qpdf):
    if qpdf:
        subprocess.run([qpdf, "--check", path], stdout=subprocess.DEVNULL, check=True)


PREAMBLE = (r"\documentclass{article}\usepackage{graphicx}"
            r"\graphicspath{{plots/}}\pagestyle{empty}\begin{document}" + "\n")


def reject(engine, root, figure, option, message):
    (root / "plots/bad.pdf").write_bytes(figure)
    (root / "fail.tex").write_text(
        PREAMBLE + r"\includegraphics[" + option + r"]{bad.pdf}\end{document}", encoding="utf-8")
    proc = subprocess.run([engine, "fail.tex"], cwd=root, capture_output=True, timeout=8)
    output = (proc.stdout + proc.stderr).decode(errors="replace")
    assert proc.returncode and message in output and "fail.tex:2:" in output, output
    assert not (root / "fail.pdf").exists()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bloodtex", type=Path, default=DEFAULT_EXE)
    parser.add_argument("--qpdf")
    parser.add_argument("--latex", action="store_true", help="also import pdfLaTeX and XeLaTeX outputs")
    args = parser.parse_args()
    engine = args.bloodtex.resolve()
    data = sample()
    with tempfile.TemporaryDirectory(prefix="vector figures ") as folder:
        root = Path(folder)
        body = "\\newpage\n".join([
            r"\includegraphics[page=" + str(i + 1) + "]{chart}" for i in range(4)
        ] + [r"\includegraphics[page=2,pagebox=mediabox]{chart}",
             r"\includegraphics[page=3,pagebox=trimbox]{chart}",
             r"\includegraphics[width=90bp]{chart}\quad\includegraphics[height=54bp]{chart}"])
        path = compile_tex(engine, root, PREAMBLE + body + r"\end{document}",
                           files={"plots/chart.pdf": data})
        check(path, args.qpdf)
        with pdf.open(stream=data, filetype="pdf") as source, pdf.open(path) as result:
            assert len(result) == 7, len(result)
            max_error = 0
            for i in range(6):
                page = source[[0, 1, 2, 3, 1, 2][i]]
                if i == 4:
                    page.set_cropbox(page.mediabox)
                elif i == 5:
                    page.set_cropbox(page.trimbox)
                max_error = max(max_error, compare_page(page, result[i]))
            forms = {xref for xref, _, parent, _ in result[-1].get_xobjects() if not parent}
            assert forms == {result[0].get_xobjects()[0][0]}, forms
            assert len(list(placements(result[-1]))) == 2
            assert "page-action" not in path.read_bytes().decode("latin1")
            print(f"PDF pages, nested forms, rotation, page boxes and reuse passed, max mean error {max_error:.3f}/255")
        # Wrapping a PDF must transform the form, including any nested
        # vector resources. It must not flatten the page into a raster.
        wrapped = compile_tex(engine, root, PREAMBLE + r"""
\rotatebox[origin=c]{90}{\resizebox{120bp}{!}{\includegraphics{chart}}}
\newpage
\reflectbox{\includegraphics[width=100bp]{chart}}
\end{document}""", name="wrapped")
        check(wrapped, args.qpdf)
        with pdf.open(wrapped) as result:
            assert len(result) == 2
            for page in result:
                assert "Vector chart" in page.get_text()
                assert len(page.get_images(full=True)) == 1
                assert page.get_drawings() and page.get_xobjects()
            assert result[0].get_xobjects()[0][0] == result[1].get_xobjects()[0][0]
            # XObject bounds are always the unit square. Check the
            # transform of the 20 by 32 bp icon painted inside the form.
            rotated = result[0].get_image_info()[0]["transform"]
            reflected = result[1].get_image_info()[0]["transform"]
            for actual, expected in [(rotated, (0, -12, 19.2, 0)),
                                     (reflected, (-10, 0, 0, 16))]:
                assert all(abs(x - y) < .02 for x, y in zip(actual[:4], expected)), actual
        reject(engine, root, data, "page=9", "PDF page 9 not found")
        reject(engine, root, data, "page=two", "invalid graphic page number")
        reject(engine, root, b"%PDF-1.7\ntrailer << /Encrypt 1 0 R >>", "", "encrypted")
        reject(engine, root, b"%PDF-1.4\n1 0 obj << /Length 999 >> stream\nx", "", "truncated")
        reject(engine, root, b"%PDF-1.4\n1 0 obj << /Type /Catalog /Pages 5 0 R >> endobj", "", "page tree")
        if args.latex:
            for latex in ("pdflatex", "xelatex"):
                chart = compile_tex(latex, root / latex, r"""\documentclass{article}
\pagestyle{empty}\begin{document}
\textbf{Vector} sample with $\int_0^\infty e^{-x} dx = 1$. \rule{40pt}{5pt}
\end{document}""", reference=True)
                pdf_path = compile_tex(engine, root / (latex + "-figure"),
                                       PREAMBLE + r"\includegraphics[width=280bp]{plot}\end{document}",
                                       files={"plots/plot.pdf": chart.read_bytes()})
                check(pdf_path, args.qpdf)
                with pdf.open(pdf_path) as result:
                    assert "Vector" in result[0].get_text() and result[0].get_drawings()
                    assert result[0].get_xobjects() and not result[0].get_images()
                print(f"{latex} text, rules and math imported as vectors")


if __name__ == "__main__":
    main()

