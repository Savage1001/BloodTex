"""Check editor-style builds in an isolated, multi-file project."""

import argparse
import os
from pathlib import Path
import subprocess
import tempfile

import pymupdf as pdf

from tex_oracle import DEFAULT_EXE
from verify_graphics import gradient


def verify(exe, root, portable=False):
    job = root / "drafts" / "résumé v2.tex"
    output = root / ".refract-build"
    result = output / "main.pdf"
    output.mkdir()
    original = {}

    def source(rel, data):
        path = root / rel
        path.parent.mkdir(exist_ok=True, parents=True)
        if isinstance(data, str):
            data = data.encode("utf-8")
        path.write_bytes(data)
        original[path] = data

    env = os.environ.copy()
    for key in ("BLOODTEX_FONTS_DIR", "BLOODTEX_UNICODE_FONT", "BLOODTEX_CM_FONT_DIR",
                "TEXMF", "TEXMFDIST", "TEXINPUTS", "HOME", "USERPROFILE", "LOCALAPPDATA"):
        env.pop(key, None)
    env["PATH"] = str(root / "empty")
    count = 0

    def run(*args, error=""):
        nonlocal count
        proc = subprocess.run([exe, *args], cwd=root, env=env, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=15)
        text = proc.stdout.decode("utf-8")
        if error:
            assert proc.returncode != 0 and error in text, (args, text)
        elif proc.returncode:
            raise AssertionError(f"{args} failed with {proc.returncode}\n{text}")
        for path, body in original.items():
            assert path.read_bytes() == body, f"modified source {path}"
        extras = [p for p in root.rglob("*") if p.is_file() and p not in original
                  and not p.is_relative_to(output)]
        assert not extras, extras
        count += 1
        return text

    if portable:
        assert "SIL OPEN FONT LICENSE" in run("--font-license").upper()
    relative = job.relative_to(root)
    source("shared/intro.tex", "% project input\nProjectRoot.\n")
    source("drafts/shared/intro.tex", "Shadowed.")
    source("drafts/local section.tex", "BesideRoot.")
    source("chapter tools.sty", r"\ProvidesPackage{chapter tools}\newcommand{\term}{StyleFile.}")
    source("figures here/curve.png", gradient(48, 32))
    source("drafts/other.png", gradient(32, 16))
    source("references.bib", "@article{paper, author={Newton}, title={Gravitation}, year={1687}}")
    content = r"""\documentclass{article}
\usepackage{graphicx,amsmath,amssymb}
\usepackage{chapter tools}
\graphicspath{{missing/}{figures here/}}
\DeclareGraphicsExtensions{.jpg,.png}
\begin{document}
\input{shared/intro}
\input "local section.tex"
\term\quad $x^2+\alpha+\mathbb{R}$.
\includegraphics*[width=48bp]{curve}
\includegraphics[width=36bp]{"other.png"}
\cite{paper}
\bibliographystyle{plain}
\bibliography{references}
\end{document}
"""
    source(relative, content)
    run(relative, "-o", result)
    assert result.read_bytes()[:5] == b"%PDF-"
    with pdf.open(result) as doc:
        text = " ".join(p.get_text() for p in doc)
        assert all(key in text for key in ("ProjectRoot", "BesideRoot", "StyleFile", "Newton")), text
        assert "Shadowed" not in text
        images = [im for page in doc for im in page.get_image_info()]
        assert [(im["width"], im["height"]) for im in images] == [(48, 32), (32, 16)], images
        if portable:
            faces = {f[3]: f[0] for page in doc for f in page.get_fonts() if f[3].startswith(("CM", "MS"))}
            for family in ("CMR", "CMMI", "MSBM"):
                names = [n for n in faces if n.startswith(family)]
                assert names and all(doc.extract_font(faces[n])[3] for n in names), faces
    run("-recorder", "-output-directory=" + str(output), "-jobname=main", relative)
    record = (output / "main.fls").read_text(encoding="utf8").replace("\\", "/")
    for path in ("shared/intro.tex", "drafts/local section.tex", "chapter tools.sty",
                 "figures here/curve.png", "drafts/other.png", "references.bib"):
        assert "INPUT " + path in record or "INPUT ./" + path in record, record
        run(relative, "-o", root / path, error="refusing to overwrite input")
    source(relative, content.replace("{curve}", "{absent}"))
    log = run(relative, "-o", result, error="graphic 'absent' not found")
    assert f"{relative}:10:" in log, log
    source(relative, content.replace("{curve}", "{damaged.png}"))
    source("damaged.png", b"not an image")
    run(relative, "-o", result, error="unsupported or invalid image")
    source(relative, r"""\documentclass{article}
\usepackage[demo]{graphicx}
\begin{document}\includegraphics{absent}\end{document}""")
    run(relative, "-o", result)
    # Draw a single compressed asset several times. Its PDF object is shared
    # even when different pages have independent positions and scales.
    source(relative, r"""\documentclass{article}
\usepackage{graphicx}
\graphicspath{{figures here/}}
\begin{document}
\includegraphics[width=60bp]{curve}
\includegraphics[width=80bp]{curve}
\newpage
\includegraphics[width=120bp]{curve}
\end{document}""")
    run(relative, "-o", result)
    with pdf.open(result) as doc:
        assert len(doc) == 2
        refs = {ref[0] for pg in doc for ref in pg.get_images()}
        assert len(refs) == 1, refs
        images = [im for pg in doc for im in pg.get_image_info()]
        assert [round(im["bbox"][2] - im["bbox"][0]) for im in images] == [60, 80, 120]
    # Overlap enough independent reads to cross a batch boundary. The
    # recorder, resource slots and the first error must stay in source order.
    paths = []
    commands = [r"\documentclass{article}", r"\usepackage{graphicx}", r"\begin{document}"]
    for i in range(57):
        group = "group %d" % (i // 19)
        suffix = [".one", ".two", ".three"][i // 19]
        if i % 19 == 0:
            commands += [r"\graphicspath{{" + group + "/}}",
                         r"\DeclareGraphicsExtensions{" + suffix + "}"]
        name = f"plot{(i * 31) % 57:02d}"
        paths.append(f"{group}/{name}{suffix}")
        source(paths[-1], gradient(10 + i, 8))
        commands.append(r"\includegraphics[width=10bp]{" + name + "}")
    commands += [commands[-1], r"\end{document}"]
    source(relative, "\n".join(commands))
    run("-recorder", relative, "-o", result)
    record = (output / "main.fls").read_text(encoding="utf8").replace("\\", "/")
    assert [line[6:].removeprefix("./") for line in record.splitlines()
            if line.startswith("INPUT ") and "group " in line] == paths, record
    with pdf.open(result) as doc:
        images = [im["width"] for pg in doc for im in pg.get_image_info()]
        assert images == [*range(10, 67), 66], images
    previous = result.read_bytes()
    run(relative, "-o", result)
    assert result.read_bytes() == previous, "unstable PDF resource order"
    for index, bad, reason in [
        (7, r"\includegraphics{absent}", "graphic 'absent' not found"),
        (14, r"\includegraphics{damaged.png}", "unsupported or invalid image"),
        (53, r"\includegraphics[page=0]{invalid}", "invalid graphic page number"),
    ]:
        invalid = commands.copy()
        invalid[index] = bad
        invalid[index + 1] = r"\includegraphics{later-error}"
        source(relative, "\n".join(invalid))
        log = run(relative, "-o", result, error=reason)
        assert f"{relative}:{index + 1}:" in log and "later-error" not in log, log
        assert result.read_bytes() == previous
    # Search declarations are local to their TeX groups. All these
    # placements use the same source name, including the one in a table.
    source("alpha/plot.png", gradient(16, 8))
    source("beta/plot.png", gradient(24, 8))
    source("beta/plot.alt", gradient(32, 8))
    source(relative, r"""\documentclass{article}
\usepackage{graphicx}
\graphicspath{{alpha/}}
\setkeys{Gin}{width=42bp,draft=false}
\begin{document}
\includegraphics{plot}
\begingroup
\graphicspath{{beta/}}
\includegraphics{plot}
{\DeclareGraphicsExtensions{.alt,.png}\setkeys{Gin}{width=66bp}\includegraphics{plot}}
\begin{tabular}{l}\includegraphics[width=35bp]{plot}\end{tabular}
\endgroup
\includegraphics{plot}
\begin{center}\graphicspath{{beta/}}\includegraphics{plot}\end{center}
\includegraphics{plot}
\end{document}""")
    run("-recorder", relative, "-o", result)
    with pdf.open(result) as doc:
        images = [im for pg in doc for im in pg.get_image_info(xrefs=True)]
        assert [im["width"] for im in images] == [16, 24, 32, 24, 16, 24, 16], images
        assert [round(im["bbox"][2] - im["bbox"][0]) for im in images] == [
            42, 42, 66, 35, 42, 42, 42], images
        assert len({im["xref"] for im in images}) == 3
        assert "bloodscope" not in "".join(page.get_text() for page in doc)
    record = (output / "main.fls").read_text(encoding="utf8").replace("\\", "/")
    for path in ["alpha/plot.png", "beta/plot.png", "beta/plot.alt"]:
        assert record.count(path) == 1, record
        run(relative, "-o", root / path, error="refusing to overwrite input")
    source(relative, r"""\documentclass{article}\usepackage[draft]{graphicx}
\begin{document}
\includegraphics{absent}
\includegraphics[draft=false]{alpha/plot.png}
\includegraphics[draft=true]{alpha/plot.png}
\end{document}""")
    run(relative, "-o", result)
    with pdf.open(result) as doc:
        assert [im["width"] for pg in doc for im in pg.get_image_info()] == [16]
    source(relative, r"""\documentclass[draft]{article}\usepackage[final]{graphicx}
\begin{document}\includegraphics{beta/plot.png}\end{document}""")
    run(relative, "-o", result)
    with pdf.open(result) as doc:
        assert [im["width"] for pg in doc for im in pg.get_image_info()] == [24]
    # Inline verbatim text is literal even before includes, packages and
    # reference lookup. Unicode delimiters must not split UTF-8 code points.
    source(relative, r"""\documentclass{article}
\begin{document}
\verb§\usepackage{missing}§ \verb|%| \input{shared/literal}
\verb+\label{literal}+ \ref{literal}
\begin{verbatim}
\input{absent} \verb|\label{raw}|
\end{verbatim}
\verb*+a  b+ \verb|a  b~_#&$--|
\end{document}""")
    source("shared/literal.tex", r"\verb🧪\input{absent}🧪 Included. \verb|\jobname|" + "\n")
    log = run("-recorder", relative, "-o", result)
    assert "Reference " in log and "literal' on page" in log, log
    record = (output / "main.fls").read_text(encoding="utf8").replace("\\", "/")
    assert "shared/literal.tex" in record and "absent" not in record, record
    with pdf.open(result) as doc:
        text = "".join(page.get_text() for page in doc)
        for literal in [r"\usepackage{missing}", r"\input{absent}", "Included.",
                        r"\jobname", r"\label{literal}", "??", "a  b~_#&$--"]:
            assert literal in text, (literal, text)
        if portable:
            assert "a␣␣b" in text, text
            assert any("CMTT" in font[3] for pg in doc for font in pg.get_fonts())
    source("shared/literal.tex", "\\verb§one  two§ \\BadInlineControl\n")
    log = run(relative, "-o", result, error="undefined control sequence")
    assert "shared/literal.tex:1:17:" in log.replace("\\", "/"), log
    source("shared/literal.tex", "\\verb§unterminated\n§\n")
    log = run(relative, "-o", result, error=r"unclosed \verb delimiter")
    assert "shared/literal.tex:1:1:" in log.replace("\\", "/"), log
    # Diagnostics must be resolvable by the editor after TeX expansion.
    source(relative, r"""\documentclass{article}
\newcommand{\wide}{expansion is deliberately longer than the invocation}
\begin{document}
\input{shared/outer}
\end{document}""")
    source("shared/outer.tex", "Child.\n\\input{shared/inner}\nLast.\n")
    source("shared/inner.tex", "\ufeff% comment\r\né \\wide \\BadControlXYZ{a} \\wide\r\n")
    text = run(relative, "-o", result, error="undefined control sequence")
    assert "shared/inner.tex:2:9:" in text.replace("\\", "/"), text
    assert r"é \wide \BadControlXYZ{a} \wide" in text, text
    source("shared/inner.tex", "Title.\n\\begin{center}Test\\end{itemize}\n")
    text = run(relative, "-o", result, error="error:")
    assert "shared/inner.tex:2:" in text.replace("\\", "/"), text
    source("shared/inner.tex", "Title.\nSee \\input{other-missing}.\n")
    text = run(relative, "-o", result, error="not found")
    assert "shared/inner.tex:2:5:" in text.replace("\\", "/"), text
    source("shared/inner.tex", r"Title. \\input{other-missing} % \input{ignore}")
    run(relative, "-o", result)
    source("shared/inner.tex", "é } Missing.\n")
    text = run(relative, "-o", result, error="unmatched closing brace")
    assert "shared/inner.tex:1:3:" in text.replace("\\", "/"), text
    source("shared/inner.tex", "Title.\nBroken $\\frac{1}$\n")
    text = run(relative, "-o", result, error="error:")
    assert "shared/inner.tex:2:" in text.replace("\\", "/"), text
    source(relative, "\\documentclass{article}\n\\input{shared/older}\n\\begin{document}Body.\\end{document}\n")
    source("shared/older.tex", "% available packages\n\\usepackage{bloodmissingpackagename}\n")
    text = run(relative, "-o", result, error="not found")
    assert "shared/older.tex:2:" in text.replace("\\", "/"), text
    # Selection precedes package loading, file reads and diagnostics.
    source("shared/plain.tex", "Joined")
    source("shared/silent.tex", "Inline% trailing comment")
    source("shared/summary.tex", "Summary")
    source("shared/endline.tex", "Middle\n")
    source("shared/blank.tex", "Retain\n\n")
    source("shared/command.tex", r"\bfseries")
    source("drafts/checks.tex", r"""\IfFileExists{shared/plain}{%
\IfFileExists{no.tex}{\input{missing}}{\input{shared/plain}}%
}{\badcontrol}""")
    source(relative, r"""\documentclass{article}
\IfFileExists{graphicx.sty}{\usepackage{graphicx}}{\usepackage{missing}}
\begin{document}
\noindent Left\input{checks}Right\par
\noindent Start\input{shared/silent}End\par
\noindent \InputIfFileExists{shared/summary.tex}{Before }{Absent}After\par
\noindent \InputIfFileExists{missing.tex}{\input{bad}}{Optional}\par
\noindent \IfFileExists{other.png}{Present}{\Missing}\par
\noindent First\relax Last\par
\noindent Head\input{shared/endline}
Tail\par
\noindent \input{shared/blank}Paragraph\par
\noindent Keep\input{shared/command}Strong\par
\noindent Join\IfFileExists{shared/plain.tex}{\itshape}{}Letters\par
\noindent Next\input{shared/command}
Word\par
\noindent \verb|\IfFileExists{x}{y}{z}|
\begin{verbatim}
\IfFileExists{shared/plain.tex}{ignored}{ignored}
\end{verbatim}
\end{document}""")
    run(relative, "-recorder", "-o", result)
    with pdf.open(result) as doc:
        text = " ".join(doc[0].get_text().split())
        for phrase in ["LeftJoined Right", "StartInlineEnd", "Before Summary After",
                       "Optional", "Present", "FirstLast", "KeepStrong", "JoinLetters",
                       "Next Word", r"\IfFileExists{x}{y}{z}",
                       r"\IfFileExists{shared/plain.tex}{ignored}{ignored}"]:
            assert phrase in text, (phrase, text)
        words = {w[4]: w[1] for w in doc[0].get_text("words")}
        assert abs(words["HeadMiddle"] - words["Tail"]) < 1, words
        assert words["Paragraph"] > words["Retain"] + 8, words
    record = result.with_suffix(".fls").read_text(encoding="utf8").replace("\\", "/")
    assert "INPUT shared/summary.tex" in record and "missing" not in record, record
    run(relative, "-o", root / "shared/summary.tex", error="refusing to overwrite input")
    source("drafts/checks.tex", r"""\IfFileExists{no.tex}{\input{bad}}{
\IfFileExists{shared/plain.tex}{
  \BadSelectedBranch
}{No}}""")
    log = run(relative, "-o", result, error="undefined control sequence")
    assert "drafts/checks.tex:3:3:" in log.replace("\\", "/"), log
    source("drafts/checks.tex", r"\IfFileExists{shared/plain.tex}{yes}")
    run(relative, "-o", result, error="expected a name and two branches")
    print(f"Project integration passed={count} failed=0")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bloodtex", type=Path, default=DEFAULT_EXE)
    parser.add_argument("--portable", action="store_true", help="require the embedded AMS font bundle")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="bloodtex project ") as tmp:
        verify(args.bloodtex.resolve(strict=True), Path(tmp), args.portable)

