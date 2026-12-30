"""Check source navigation in staged projects, with an optional external SyncTeX reader."""

import argparse
import gzip
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

import pymupdf as pdf

from tex_oracle import DEFAULT_EXE
from verify_graphics import gradient


def read_map(path):
    data = path.read_bytes()
    if path.name.endswith(".gz"):
        data = gzip.decompress(data)
    assert data.startswith(b"SyncTeX Version:1\n")
    assert data.endswith(b"Post scriptum:\n")
    anchor = 0
    for m in re.finditer(rb"^!(\d+)$", data, re.M):
        assert int(m[1]) == m.start() - anchor
        anchor = m.start()
    records = {}
    sources = {}
    page = 0
    for text in data.decode("utf-8").splitlines():
        if text.startswith("Input:"):
            _, tag, name = text.split(":", 2)
            sources[int(tag)] = Path(name).resolve()
        elif text.startswith("{"):
            page = int(text[1:])
        elif text.startswith(("x", "r", "$")):
            where, pos, *_ = text[1:].split(":")
            tag, line = map(int, where.split(","))
            x, y = [int(value) / 65536 * (72 / 72.27) for value in pos.split(",")]
            assert page > 0 and line > 0 and 0 <= x <= 620 and 0 <= y <= 800, text
            key = sources[tag], line
            records.setdefault(key, []).append((page, x, y))
    return data, records


def check_reader(exe, root, file, line, output, position):
    def query(*args):
        check = subprocess.run([exe, *args], cwd=root, timeout=15, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, check=True)
        result = check.stdout.decode("utf-8", "replace")
        assert "SyncTeX result begin" in result, result
        return dict(re.findall(r"^([^:\r\n]+):([^\r\n]*)", result, re.M))

    page, x, y = position
    forwards = query("view", "-i", f"{line}:1:{file}", "-o", output.name)
    assert int(forwards["Page"]) == page and abs(float(forwards["y"]) - y) < 3, forwards
    reverse = query("edit", "-o", f"{page}:{x + 3:.2f}:{y - 2:.2f}:{output.name}")
    assert int(reverse["Line"]) == line and Path(reverse["Input"]).resolve() == file, reverse


def verify(binary, root, editor, reader):
    main = root / "main.tex"
    sub = root / "parts" / "body.tex"
    sub.parent.mkdir()
    main.write_text(r"""\documentclass{article}
\usepackage{hyperref,graphicx,tikz}
\begin{document}
\tableofcontents
\newpage
\section{Body}\label{body}
\noindent Alpha phrase.\par
\input{parts/body}
\newpage
\noindent Omega phrase.\par
\setkeys{Gin}{width=1in}\includegraphics{tile.png}\hfill
{\graphicspath{{figures/}}\includegraphics{other.png}}
\begin{tikzpicture}
\foreach \x/\n in {1/1,2/2}
    \node at (\x,1) {\n};
\foreach \x/\n in {1/3,2/4}
    \node at (\x,0) {\n};
\end{tikzpicture}
\par Return to page \pageref{body}.
\end{document}
""", encoding="utf-8")
    sub.write_text(r"""% Comment
\noindent Second phrase.
Next word.\par
\IfFileExists{tile.png}{
\noindent Selected branch.
}{
\noindent Unselected branch.
}
""", encoding="utf-8")
    (root / "tile.png").write_bytes(gradient())
    other = root / "figures" / "other.png"
    other.parent.mkdir()
    other.write_bytes(gradient())
    saved = {file: file.read_bytes() for file in (main, sub, root / "tile.png", other)}

    def build(stem, *args, fail=False):
        output = root / (stem + ".pdf")
        proc = subprocess.run([binary, *args, "-recorder", "main.tex", "-o", output.name],
                              cwd=root, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=20)
        assert (proc.returncode != 0) == fail, (args, proc.stdout)
        assert all(p.read_bytes() == before for p, before in saved.items())
        return output

    default = build("default")
    assert default.with_suffix(".synctex.gz").exists() == editor
    no_map = build("disabled", "-synctex=0")
    assert not no_map.with_suffix(".synctex.gz").exists()
    assert not no_map.with_suffix(".synctex").exists()
    plain = build("plain", "--synctex", "-1")
    zipped = build("zipped", "-synctex=1")
    raw, records = read_map(plain.with_suffix(".synctex"))
    assert read_map(zipped.with_suffix(".synctex.gz"))[0] == raw
    assert "OUTPUT zipped.synctex.gz" in zipped.with_suffix(".fls").read_text(encoding="utf-8")
    for out in [default, no_map, zipped]:
        assert out.read_bytes() == plain.read_bytes(), "source maps changed the PDF"
    with pdf.open(plain) as doc:
        assert len(doc) == 3
        for file, n, page, word in [(main, 7, 2, "Alpha"), (sub, 2, 2, "Second"),
                                    (sub, 3, 2, "Next"), (sub, 5, 2, "Selected"),
                                    (main, 10, 3, "Omega")]:
            first = records[file, n][0]
            rect = doc[page - 1].search_for(word)[0]
            assert first[0] == page and abs(first[1] - rect.x0) < 3 and rect.y0 < first[2] < rect.y1, (
                n, first, rect)
            if reader:
                for output in [plain, zipped]:
                    check_reader(reader, root, file, n, output, first)
        assert not doc[1].search_for("Unselected")
        assert (sub, 7) not in records
        images = doc[2].get_image_info()
        assert len(images) == 2
        left, right = [item["bbox"] for item in images]
        assert abs(left[1] - right[1]) < .01 and right[0] - left[2] > 150, (left, right)
        for n, rect in zip([11, 12], [left, right]):
            first = records[main, n][0]
            assert first[0] == 3 and abs(first[1] - rect[0]) < .1 and abs(first[2] - rect[3]) < .1, (n, first, rect)
            if reader:
                for output in [plain, zipped]:
                    check_reader(reader, root, main, n, output, first)
    assert records[main, 4][0][0] == 1
    assert records[main, 6][0][0] == 2
    assert records[main, 11][0][1] < records[main, 12][0][1]
    assert records[main, 15][0][2] < records[main, 17][0][2]
    assert records[main, 19][0][0] == 3
    build("bad", "--synctex=hello", fail=True)
    assert not (root / "bad.pdf").exists()
    draft = build("draft", "-draftmode", "-synctex=1")
    assert not draft.exists() and draft.with_suffix(".synctex.gz").is_file()
    try:
        os.link(sub, root / "conflict.synctex.gz")
    except OSError:
        print("Source alias check skipped on this filesystem")
    else:
        build("conflict", "-synctex=1", fail=True)
        assert not (root / "conflict.pdf").exists()
    print("SyncTeX passed for CLI options, input protection, includes, lists, graphics and loops")
    if reader:
        print("External reader passed 14 forward and 14 reverse searches")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bloodtex", type=Path, default=DEFAULT_EXE)
    parser.add_argument("--editor", action="store_true", help="expect source maps by default")
    parser.add_argument("--reader", action="store_true", help="test with the installed synctex CLI")
    args = parser.parse_args()
    program = shutil.which("synctex") if args.reader else None
    if args.reader and not program:
        parser.error("synctex not found in PATH")
    with tempfile.TemporaryDirectory(prefix="bloodtex navigation ") as temp:
        verify(args.bloodtex.resolve(strict=True), Path(temp).resolve(), args.editor, program)

