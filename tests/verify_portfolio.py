"""Check portfolio-style headings, sized text, boxes, and deferred graphics."""

import argparse
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

import pymupdf as pdf

from tex_oracle import DEFAULT_EXE, compile_tex, require_engines


SOURCE = r"""
\documentclass[11pt,letterpaper]{article}
\usepackage[margin=1in]{geometry}
\usepackage{titlesec,graphicx,xcolor,fancyhdr,tabularx,enumitem}
\usepackage[T1]{fontenc}
\usepackage{lmodern,microtype}
\titleformat{\section}[block]{\Large\bfseries\color{teal}}{\thesection.}{0.5em}{}[\vspace{-0.45em}\color{teal}\rule{\linewidth}{1.2pt}]
\titlespacing*{\section}{0pt}{8pt}{6pt}
\pagestyle{fancy}
\fancyhf{}
\lfoot{Portfolio sample}
\rfoot{\thepage}
\newcolumntype{Y}{>{\raggedright\arraybackslash}X}
\newcolumntype{R}[1]{>{\raggedleft\arraybackslash}p{#1}}
\newcommand{\unusedfigure}[1]{\includegraphics{missing-#1.pdf}}
\newcommand{\projectpage}[1]{%
  \hbadness=10000
  \noindent\colorbox{gray!20}{\parbox[c][155pt][c]{\dimexpr\linewidth-2\fboxsep\relax}{%
     \centering\includegraphics[page=2,trim=10bp 20bp 30bp 40bp,clip,keepaspectratio,width=150bp,height=110bp]{#1}\par
  }}\par
}
\begin{document}
{\fontsize{32}{36}\selectfont Cover title\\Second line\par}
\noindent Default padding: \the\fboxsep.\par
\section{Project overview}
\begingroup\setlength{\fboxsep}{8pt}\projectpage{illustration.pdf}\endgroup
\noindent Restored padding: \the\fboxsep.\par
\noindent\begin{tabularx}{\linewidth}{@{}Y R{0.27\linewidth}@{}}
Left column & Right column\\
Project summary & February\\
\end{tabularx}
\begin{itemize}[leftmargin=28pt,itemsep=8pt,topsep=11pt]
\item First item
\item Second item
\end{itemize}
\vfill
\noindent Tools \& Methods: test fixture.
\end{document}
""".lstrip()


STYLED = r"""
\documentclass{article}
\usepackage[margin=1in]{geometry}
\usepackage{graphicx,xcolor,tabularx,fancyhdr,hyperref}
\definecolor{brand}{RGB}{20,50,100}
\pagestyle{fancy}\fancyhf{}
\lfoot{{\small\color{brand}Running title} \textcolor{teal}{|} Portfolio}
\rfoot{\textcolor{brand}{\thepage}}
\newcommand{\renderimage}[1]{\includegraphics[page=2,trim=10bp 20bp 30bp 40bp,clip,width=90bp]{#1}}
\newcommand{\imagecell}[1]{{\centering\renderimage{#1}\par\small Photo caption\par}}
\begin{document}
{\color{brand}\noindent Cover name\par}
\noindent\begin{tabularx}{\linewidth}{@{}Xr@{}}
{\LARGE\bfseries\color{brand}\href{https://example.org}{Project title}} &
{\small\bfseries\color{blue}January}\\
\imagecell{illustration.pdf} & Right cell
\end{tabularx}\par
\colorbox{gray!15}{\textbf{\color{brand}Outcome} Normal text}
\end{document}
""".lstrip()


def verify_styled(bloodtex, pdflatex, root, files):
    actual = compile_tex(bloodtex, root / "bloodtex", STYLED, name="styled", files=files)
    reference = compile_tex(pdflatex, root / "pdflatex", STYLED, name="styled", files=files, reference=True)
    for path in (actual, reference):
        with pdf.open(path) as doc:
            assert len(doc) == 1
            page = doc[0]
            text = page.get_text()
            for leaked in ("brand", "illustration.pdf", "\\color", "\\LARGE", "https://"):
                assert leaked not in text, (path, leaked, text)
            for visible in ("Cover name", "Running title", "Selected page", "Photo caption", "Outcome", "January"):
                assert visible in text, (path, visible, text)
            assert "Wrong page" not in text
            title, size = span_origin(page, "Project")
            image, _ = span_origin(page, "Selected page")
            caption, _ = span_origin(page, "Photo")
            assert size > 15 and title[1] < image[1] < caption[1]
            assert any(link.get("uri") == "https://example.org" for link in page.get_links())


def illustration():
    with pdf.open() as doc:
        for label, color in (("Wrong page", (0.8, 0.1, 0.1)),
                             ("Selected page", (0.05, 0.45, 0.55))):
            page = doc.new_page(width=240, height=160)
            page.draw_rect(page.rect, fill=(0.8, 0.7, 0.3), color=None)
            page.draw_rect(pdf.Rect(10, 40, 210, 140), fill=color, color=None)
            page.insert_text((68, 98), label, fontsize=12, color=(1, 1, 1))
        return doc.tobytes()


def span_origin(page, text):
    for block in page.get_text("dict")["blocks"]:
        for line in block.get("lines", []):
            for span in line["spans"]:
                if text in span["text"]:
                    return span["origin"], span["size"]
    raise AssertionError(f"Missing span {text!r}")


def verify(bloodtex, pdflatex, root):
    files = {"illustration.pdf": illustration()}
    verify_styled(bloodtex, pdflatex, root, files)
    compiled = compile_tex(bloodtex, root / "bloodtex", SOURCE, files=files)
    reference = compile_tex(pdflatex, root / "pdflatex", SOURCE, files=files, reference=True)
    compact = compile_tex(bloodtex, root / "bloodtex", SOURCE.replace("topsep=11pt", "topsep=0pt"),
                          name="compact-list", files=files)
    with pdf.open(compiled) as actual, pdf.open(reference) as expected, pdf.open(compact) as packed:
        assert len(actual) == len(expected) == 1
        page = actual[0]
        reference_page = expected[0]
        text = page.get_text()
        assert "Selected page" in text and "Wrong page" not in text
        assert "Default padding: 3.0pt." in text and "Restored padding: 3.0pt." in text
        cover, size = span_origin(page, "Cover")
        second, _ = span_origin(page, "Second")
        assert abs(size - 32) < 0.5 and abs(second[1] - cover[1] - 36) < 1
        heading, _ = span_origin(page, "Project overview")
        rule = next(d["rect"] for d in page.get_drawings()
                    if d.get("fill") == (0, 0.5, 0.5))
        assert rule.y0 > heading[1] and abs(rule.width - 468) < 1
        shade = next(d["rect"] for d in page.get_drawings()
                     if d.get("fill") and d["rect"].height > 150)
        assert abs(shade.height - (155 + 16) * 72 / 72.27) < 1
        assert abs(shade.width - 468) < 1
        # Check that the selected page is visibly above the fill and clipped.
        pix = page.get_pixmap()
        ink_y = round(shade.y0 + shade.height / 2)
        assert pix.pixel(245, ink_y)[0] < 30
        assert pix.pixel(226, ink_y)[0] > 180
        assert page.search_for("Right column")[0].x1 > 530
        first_item, _ = span_origin(page, "First item")
        compact_item, _ = span_origin(packed[0], "First item")
        assert abs(first_item[1] - compact_item[1] - 11) < 1
        for label in ("Tools", "Portfolio"):
            actual_pos, _ = span_origin(page, label)
            expected_pos, _ = span_origin(reference_page, label)
            assert abs(actual_pos[1] - expected_pos[1]) < 2


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bloodtex", type=Path, default=DEFAULT_EXE)
    parser.add_argument("--pdflatex", default=shutil.which("pdflatex"))
    parser.add_argument("--output", type=Path, help="keep both compiled PDFs for inspection")
    args = parser.parse_args()
    require_engines(parser, args)
    if args.output:
        verify(args.bloodtex, args.pdflatex, args.output)
    else:
        with TemporaryDirectory(prefix="bloodtex-portfolio-") as folder:
            verify(args.bloodtex, args.pdflatex, Path(folder))
    print("Portfolio compatibility checks passed")


if __name__ == "__main__":
    main()
